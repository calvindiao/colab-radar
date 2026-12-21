"""Local transactions. No network calls while a SQLite transaction is open."""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from .domain import Attempt, Fault, Route, Task, iso


def data_root() -> Path:
    return Path.home() / "Library" / "Application Support" / "Colab Radar"


class Store:
    def __init__(self, root: Path, simulate: bool, clock=None):
        self.root = root / ("simulation" if simulate else "google")
        self.simulate = simulate
        self.clock = clock or time.time
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.root / "radar.sqlite3"
        if (
            self.root.is_symlink()
            or self.root.stat().st_uid != os.getuid()
            or path.is_symlink()
            or self.root.stat().st_mode & 0o077
        ):
            raise Fault("unsafe_storage")
        self.db = sqlite3.connect(path, timeout=3)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, active INTEGER NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL
          );
          CREATE UNIQUE INDEX IF NOT EXISTS single_job ON tasks(active) WHERE active=1;
          CREATE TABLE IF NOT EXISTS returns (
            task_id TEXT PRIMARY KEY, destination TEXT NOT NULL, transport TEXT NOT NULL,
            queued_at REAL, outcome TEXT
          );
          CREATE TABLE IF NOT EXISTS attempts (
            request_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, data TEXT NOT NULL
          );
          CREATE INDEX IF NOT EXISTS task_attempts ON attempts(task_id);
          CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY, task_id TEXT NOT NULL, at REAL NOT NULL,
            state TEXT NOT NULL, code TEXT NOT NULL, gpu TEXT
          );
        """)
        if simulate:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS simulation (
                    name TEXT PRIMARY KEY, gpu TEXT NOT NULL, removed INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS virtual_clock (offset INTEGER NOT NULL);
                INSERT INTO virtual_clock SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM virtual_clock);
            """)

            if clock is None:
                # Reopening a simulation must not consume its claim window.
                self.db.execute("CREATE TABLE IF NOT EXISTS anchor (epoch INTEGER NOT NULL)")
                with self.db:
                    self.db.execute(
                        "INSERT INTO anchor SELECT ? WHERE NOT EXISTS (SELECT 1 FROM anchor)",
                        (int(time.time()),),
                    )
                self.clock = self._simulated_epoch

    def _simulated_epoch(self):
        return self.db.execute("SELECT epoch FROM anchor").fetchone()[0]

    def close(self):
        self.db.close()

    def now(self) -> float:
        if self.simulate:
            return self.clock() + self.db.execute("SELECT offset FROM virtual_clock").fetchone()[0]
        return self.clock()

    def advance(self, seconds: int):
        if not self.simulate or not 0 < seconds <= 86400:
            raise Fault("invalid_advance")
        with self.db:
            self.db.execute("UPDATE virtual_clock SET offset=offset+?", (seconds,))

    def writer(self):
        """Serialize workers and CLI writers even between durable transitions."""
        return self.lock("writer.lock")

    @contextmanager
    def lock(self, name):
        fd = os.open(self.root / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Fault("busy") from None
            yield
        finally:
            os.close(fd)

    def task(self, task_id: Optional[str] = None) -> Task:
        if task_id:
            row = self.db.execute("SELECT data FROM tasks WHERE id=?", (task_id,)).fetchone()
        else:
            row = self.db.execute("SELECT data FROM tasks ORDER BY rowid DESC LIMIT 1").fetchone()
        if not row:
            raise Fault("task_not_found")
        return Task(**json.loads(row[0]))

    def current(self) -> Optional[Task]:
        row = self.db.execute("SELECT data FROM tasks WHERE active=1").fetchone()
        return Task(**json.loads(row[0])) if row else None

    def attempt(self, task: Task) -> Attempt:
        row = self.db.execute(
            "SELECT data FROM attempts WHERE task_id=? ORDER BY rowid DESC LIMIT 1", (task.task_id,)
        ).fetchone()
        if not row:
            raise Fault("missing_proof")
        return Attempt(**json.loads(row[0]))

    def save(
        self,
        task: Task,
        event: str,
        attempt: Optional[Attempt] = None,
        *,
        route: Optional[Route] = None,
        consume: bool = False,
    ):
        """Compare-and-swap the task and append an event in the same transaction."""
        at = self.now()
        if route:
            if task.revision:
                raise Fault("invalid_route")
            task.return_to = route.via
            task.return_status = "waiting"
        # An unreserved notice may outlive the claim window while the Mac sleeps.
        # Defer it until verification completes. Never rearm a reserved send.
        defer = task.return_status == "queued" and task.awaiting_result(at)
        if defer:
            task.return_status = "waiting"
        queue = task.return_status == "waiting" and not task.awaiting_result(at)
        if queue:
            task.return_status = "available" if task.return_to == "caller" else "queued"
        data = asdict(task)
        data["revision"] += 1
        args = (int(task.active), data["revision"], json.dumps(data), task.task_id)
        try:
            with self.db:
                if task.revision == 0:
                    self.db.execute("INSERT INTO tasks(active,revision,data,id) VALUES(?,?,?,?)", args)
                else:
                    changed = self.db.execute(
                        "UPDATE tasks SET active=?, revision=?, data=? WHERE id=? AND revision=?",
                        (*args, task.revision),
                    ).rowcount
                    if changed != 1:
                        raise Fault("stale_state")
                if attempt:
                    self.db.execute(
                        "INSERT INTO attempts VALUES(?,?,?) ON CONFLICT(request_id) "
                        "DO UPDATE SET data=excluded.data",
                        (attempt.request_id, task.task_id, json.dumps(asdict(attempt))),
                    )
                if route and route.via != "caller":
                    self.db.execute(
                        "INSERT INTO returns(task_id,destination,transport) VALUES(?,?,?)",
                        (task.task_id, route.destination, route.transport),
                    )
                if defer:
                    self.db.execute(
                        "UPDATE returns SET queued_at=NULL,outcome=NULL WHERE task_id=?", (task.task_id,)
                    )
                if queue and task.return_status == "queued":
                    self.db.execute(
                        "UPDATE returns SET queued_at=?,outcome=? WHERE task_id=?",
                        (at, task.state, task.task_id),
                    )
                elif task.return_status == "queued" and task.state in {"protected", "review", "released"}:
                    # Login failures can move ready straight to review before a send.
                    self.db.execute(
                        "UPDATE returns SET queued_at=?,outcome=? WHERE task_id=? AND outcome='ready'",
                        (at, task.state, task.task_id),
                    )
                if consume:
                    self.db.execute("DELETE FROM returns WHERE task_id=?", (task.task_id,))
                self.db.execute(
                    "INSERT INTO events(task_id, at, state, code, gpu) VALUES(?,?,?,?,?)",
                    (task.task_id, at, task.state, event, task.gpu),
                )
        except sqlite3.IntegrityError:
            raise Fault("already_running") from None
        task.revision += 1

    def events(self, after: int = 0, task_id: Optional[str] = None) -> list[dict]:
        rows = self.db.execute(
            "SELECT e.*, COALESCE(json_extract(t.data, '$.variant'), 'GPU') AS variant "
            "FROM events e JOIN tasks t ON e.task_id=t.id "
            "WHERE e.seq>? AND (? IS NULL OR e.task_id=?) ORDER BY e.seq LIMIT 500",
            (after, task_id, task_id),
        )
        return [
            dict(
                dict(r),
                at=iso(r["at"]),
                accelerator=r["gpu"],
                gpu=r["gpu"] if r["variant"] == "GPU" else None,
                tpu=r["gpu"] if r["variant"] == "TPU" else None,
            )
            for r in rows
        ]
