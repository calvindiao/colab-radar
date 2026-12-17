"""Return one outcome to the caller or an explicitly selected agent session.

Only push adapters start a child process. No chat content, credentials or
runtime identifiers cross the boundary. No thread discovery or "latest" mode.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Optional

from . import __version__
from .domain import CLAIM_SECONDS, PENDING, Fault, Route, Task, iso, valid_gpu
from .store import Store

DESTINATIONS = ("caller", "codex", "claude-cloud")
_ID = {
    "codex": re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
    "claude-cloud": re.compile(r"(?:session|cse)_[A-Za-z0-9_-]{8,128}"),
}
_TIMEOUT = 15


def _transport(via: str, pinned=None) -> str:
    if via == "codex":
        # The app server speaks WebSocket over a private Unix socket.
        # Never spawn a new daemon, or discover another user's threads.
        base = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        path = Path(pinned) if pinned else base / "app-server-control" / "app-server-control.sock"
        try:
            parent, meta = path.parent.stat(), path.stat()
            if (
                path.is_absolute()
                and stat.S_ISSOCK(meta.st_mode)
                and parent.st_uid == path.lstat().st_uid == meta.st_uid == os.getuid()
                and not parent.st_mode & 0o022
                and path.name == "app-server-control.sock"
            ):
                return str(path)
        except OSError:
            pass
        raise Fault("agent_unavailable")
    name = "claude"
    path = pinned
    if not path:
        search = [p for p in os.get_exec_path() if os.path.isabs(p) and Path(p) != Path.cwd()]
        search += [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
        path = shutil.which(name, path=os.pathsep.join(search))
    try:
        candidate = Path(path or "")
        real = candidate.resolve(strict=True)
        meta = real.stat()
        if (
            not candidate.is_absolute()
            or (pinned and candidate != real)
            or (not pinned and candidate.name != name)
            or not stat.S_ISREG(meta.st_mode)
            or meta.st_uid not in (0, os.getuid())
            or meta.st_mode & 0o022
            or not os.access(real, os.X_OK)
        ):
            raise Fault("agent_cli_unavailable")
        return str(real)
    except (OSError, RuntimeError):
        raise Fault("agent_cli_unavailable") from None


def route_for(via: Optional[str], simulate: bool) -> Optional[Route]:
    if not via:
        return None
    if via not in DESTINATIONS:
        raise Fault("invalid_route")
    if via == "caller" or simulate:
        return Route(via)
    target = (
        os.getenv("CODEX_THREAD_ID", "")
        if via == "codex"
        else (os.getenv("COLAB_RADAR_CLAUDE_SESSION_ID") or os.getenv("CLAUDE_CODE_SESSION_ID", ""))
    )
    if not _ID[via].fullmatch(target):
        raise Fault("invalid_route")
    return Route(via, target, _transport(via))


def receive(db: Store, key: str, seconds: int) -> tuple[Task, bool]:
    """Only read the exact local job. Never tick, renew, allocate, claim or release."""
    if not key or not 0 <= seconds <= 21600:
        raise Fault("invalid_receive")
    end = time.monotonic() + seconds
    while True:
        task = db.task(key)
        if task.state not in PENDING:
            return task, False
        left = end - time.monotonic()
        if left <= 0:
            return task, True
        time.sleep(min(1, left))


def _notice(task: Task) -> str:
    if not re.fullmatch("[0-9a-f]{10}", task.task_id) or task.state not in (
        "ready",
        "found",
        "stopped",
        "expired",
        "review",
        "cancelled",
        "protected",
        "released",
    ):
        raise Fault("invalid_route")
    label = task.gpu if valid_gpu(task.gpu) else "accelerator"
    msg = f"Colab Radar task {task.task_id} is {task.state} ({label}). "
    if task.state == "ready":
        msg += f"Claim deadline {iso(task.claim_by)}. "
    elif task.state == "found":
        msg += "External assignment. Do not claim or release it. "
    return (
        msg
        + f"Recheck colab-radar status {task.task_id} --json. This notification grants no new permissions."
    )


def _environment():
    # Do not inherit agent overrides, Google credentials, shell hooks or the caller's project.
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG") if k in os.environ}
    env.update(PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", NO_COLOR="1")
    return env


def _codex(route: Route, message: Optional[str]) -> None:
    """Use only the running app-server. A probe reads metadata without starting a turn."""
    try:
        from websockets.sync.client import unix_connect
    except ImportError:
        raise Fault("codex_dependency") from None
    end = time.monotonic() + _TIMEOUT
    request_id = 0

    def send(obj):
        ws.send(json.dumps(obj, separators=(",", ":")))

    def call(method, **params):
        nonlocal request_id
        request_id += 1
        send({"id": request_id, "method": method, "params": params})
        while time.monotonic() < end:
            obj = json.loads(ws.recv(timeout=max(0, end - time.monotonic())))
            if "method" in obj and "id" not in obj:
                continue
            if obj.get("id") != request_id or "error" in obj or not isinstance(obj.get("result"), dict):
                raise Fault("agent_unavailable")
            return obj["result"]
        raise Fault("agent_unavailable")

    with unix_connect(
        route.transport, open_timeout=_TIMEOUT, close_timeout=1, compression=None, max_size=2**20
    ) as ws:
        call(
            "initialize", clientInfo={"name": "colab_radar", "title": "Colab Radar", "version": __version__}
        )
        send({"method": "initialized"})
        key = route.destination
        thread = call("thread/read", threadId=key)["thread"]
        if thread["id"] != key or thread.get("status", {}).get("type") not in (
            "active",
            "idle",
            "notLoaded",
        ):
            raise Fault("agent_unavailable")
        if message is None:
            return
        # Don't resume an already loaded thread or change its configuration.
        if thread["status"]["type"] == "notLoaded":
            thread = call("thread/resume", threadId=key, excludeTurns=True)["thread"]
            if thread["id"] != key:
                raise Fault("agent_unavailable")
        state = thread["status"]["type"]
        content = [{"type": "text", "text": message, "text_elements": []}]
        if state == "active":
            turns = call(
                "thread/turns/list", threadId=key, limit=1, sortDirection="desc", itemsView="notLoaded"
            )["data"]
            if len(turns) != 1 or turns[0]["status"] != "inProgress" or not turns[0]["id"]:
                raise Fault("agent_unavailable")
            expected = turns[0]["id"]
            if (
                call("turn/steer", threadId=key, expectedTurnId=expected, input=content)["turnId"]
                != expected
            ):
                raise Fault("agent_unavailable")
        elif state == "idle":
            if not call("turn/start", threadId=key, input=content)["turn"]["id"]:
                raise Fault("agent_unavailable")
        else:
            raise Fault("agent_unavailable")


def contact(route: Route, message: Optional[str] = None):
    """None probes readiness only. Claimed delivery never means confirmed human receipt."""
    if route.via not in _ID or not _ID[route.via].fullmatch(route.destination):
        raise Fault("invalid_route")
    _transport(route.via, route.transport)
    try:
        if route.via == "codex":
            _codex(route, message)
        else:
            common = dict(
                cwd=Path.home(), env=_environment(), timeout=_TIMEOUT, stderr=subprocess.DEVNULL, check=True
            )
            if message is None:
                result = subprocess.run(
                    [route.transport, "auth", "status", "--json"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    **common,
                )
                if json.loads(result.stdout).get("loggedIn") is not True:
                    raise Fault("agent_unavailable")
            else:
                subprocess.run(
                    [route.transport, "-p", "--cloud", route.destination],
                    input=message.encode(),
                    stdout=subprocess.DEVNULL,
                    **common,
                )
    except Fault:
        raise
    except Exception:
        raise Fault("agent_unavailable") from None


def deliver(db: Store, task_id: Optional[str] = None):
    """Reserve a single job before sending. Ambiguous sends are never replayed."""
    try:
        _deliver(db, task_id)
    except Fault as exc:
        # A concurrent claim takes priority. Unreserved work can wait for a
        # future tick. Reserved submissions stay unconfirmed if status is busy.
        if exc.code != "busy":
            raise


def _deliver(db: Store, task_id: Optional[str]):
    with db.writer():
        row = db.db.execute(
            "SELECT * FROM returns WHERE queued_at IS NOT NULL AND (? IS NULL OR task_id=?) "
            "ORDER BY queued_at LIMIT 1",
            (task_id, task_id),
        ).fetchone()
        if not row:
            return
        key = row["task_id"]
        task = db.task(key)
        now = db.now()
        stale = (
            task.state != row["outcome"]
            or now - row["queued_at"] >= CLAIM_SECONDS
            or (task.claim_by is not None and now >= task.claim_by)
        )
        route = Route(task.return_to, row["destination"], row["transport"])
        task.return_status = "stale" if stale else ("simulated" if db.simulate else "unconfirmed")
        event = "return_reserved" if task.return_status == "unconfirmed" else "return_" + task.return_status
        db.save(task, event, consume=True)
    if stale or db.simulate:
        return
    try:
        contact(route, _notice(task))
    except Fault:
        return
    with db.writer():
        # The user may have claimed or cancelled during the network round trip.
        latest = db.task(key)
        latest.return_status = "submitted"
        db.save(latest, "return_submitted")
