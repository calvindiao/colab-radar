"""Read-only discovery. An observation is never a creation receipt."""

from __future__ import annotations

import json
import math
import re
import secrets
from typing import Callable, Optional

from .domain import Fault, Inventory, Reader, Runtime, Task, iso, valid_gpu
from .store import Store

MIN_POLL = 300
MAX_WATCH = 5 * 3600
Notify = Callable[[str, str], bool]


def discovery(inventory: Inventory, requested: list[str], source: str, now: float, variant="GPU") -> dict:
    def rows(devices):
        return [
            {
                "ref": r.ref,
                r.spec.variant.lower(): r.spec.gpu,
                "shape": r.spec.shape,
                "matches": r.spec.variant == variant and r.spec.gpu in requested,
            }
            for r in devices
        ]

    return {
        "source": source,
        "checked_at": iso(now),
        "targets": requested,
        "assigned_count": inventory.total,
        "variant": variant,
        "gpus": rows(inventory.gpus),
        "tpus": rows(inventory.tpus),
        "creates_runtime": False,
        "inventory": "unknown",
    }


def validate_watch(interval: int, duration: int, ref: Optional[str]):
    if not MIN_POLL <= interval <= MAX_WATCH or not 0 < duration <= MAX_WATCH:
        raise Fault("invalid_watch")
    validate_ref(ref)


def validate_ref(ref: Optional[str]):
    if ref is not None and not re.fullmatch("[0-9a-f]{24}", ref):
        raise Fault("invalid_ref")


def start_watch(
    db: Store,
    reader: Reader,
    requested: list[str],
    *,
    source: str,
    interval: int,
    duration: int,
    ref: Optional[str],
    once: bool,
    scenario: Optional[str],
    variant="GPU",
    route=None,
) -> Task:
    validate_watch(interval, duration, ref)
    if db.current():
        raise Fault("already_running")
    now = db.now()
    task = Task(
        secrets.token_hex(5),
        reader.binding,
        requested,
        now + duration,
        interval,
        1 if once else math.ceil(duration / interval),
        now,
        scenario,
        state="watching",
        kind="watch",
        variant=variant,
        source=source,
        filter_ref=ref,
        cli_path=getattr(reader, "path", None),
        cli_public_api=getattr(reader, "public_api", None),
    )
    db.save(task, "watch_started", route=route)
    return task


def found(db: Store, task: Task, runtime: Runtime, notify: Notify) -> Task:
    # No Attempt is ever constructed here. Even a matching cr- prefix conveys no ownership.
    task.external_ref = runtime.ref
    task.gpu, task.shape = runtime.spec.gpu, runtime.spec.shape
    task.state, task.error, task.next_at = "found", None, db.now()
    db.save(task, "external_found")
    return alert_found(db, task, notify)


def alert_found(db: Store, task: Task, notify: Notify) -> Task:
    task.notify_attempts += 1
    try:
        task.notified = notify(
            f"{task.gpu} already assigned",
            f"Task {task.task_id}. Verify with handoff. External runtime, no automatic release.",
        )
    except Exception:
        task.notified = False
    task.next_at = None
    if not task.notified and task.notify_attempts < 3 and not (task.kind == "watch" and task.limit == 1):
        task.next_at = db.now() + 60
    db.save(task, "notification_sent" if task.notified else "notification_failed")
    return task


def stop_watch(db: Store, task: Task, notify: Notify, error: Optional[str] = None) -> Task:
    task.state, task.error, task.next_at = ("stopped" if error else "expired"), error, None
    db.save(task, error or "watch_finished")
    if error:
        try:
            notify(
                f"{task.variant} watch stopped", f"Task {task.task_id}: {error}. No runtime was requested."
            )
        except Exception:
            pass
    return task


def scan(db: Store, task: Task, reader: Reader, notify: Notify) -> Task:
    now = db.now()
    if task.state != "watching" or task.next_at is None or now < task.next_at:
        return task
    if now >= task.deadline or task.checks >= task.limit:
        return stop_watch(db, task, notify)
    if task.binding != reader.binding:
        return stop_watch(db, task, notify, "account_changed")
    # Spend the read before invoking the CLI. Even a crash cannot repeat a one-shot scan.
    task.next_at = min(now + task.interval, task.deadline)
    task.checks += 1
    db.save(task, "scan_started")
    try:
        match = reader.inventory().match(task.targets, task.filter_ref, variant=task.variant)
    except Fault as exc:
        return stop_watch(db, task, notify, exc.code)
    if match:
        return found(db, task, match, notify)
    if task.checks >= task.limit or db.now() >= task.deadline:
        return stop_watch(db, task, notify)
    db.save(task, "no_match")
    return task


def external_runtime(task: Task, reader: Reader) -> Runtime:
    if task.binding != reader.binding:
        raise Fault("account_changed")
    if not task.external_ref or not task.gpu:
        raise Fault("unproven_owner")
    current = reader.inventory().match([task.gpu], task.external_ref, variant=task.variant)
    if not current or current.spec.shape != task.shape:
        raise Fault("runtime_changed")
    return current


Receipt = tuple[str, str, Optional[int]]


def read_receipt(data: str) -> Receipt:
    """Only consume a narrowly shaped report from the authorized local client."""
    try:
        obj = json.loads(data)
        if not isinstance(obj, dict) or set(obj) not in (
            {"runtime_name", "gpu", "memory_mib"},
            {"runtime_name", "tpu"},
        ):
            raise ValueError
        name, gpu, memory = obj["runtime_name"], obj.get("gpu", obj.get("tpu")), obj.get("memory_mib")
        if not isinstance(name, str) or not name or len(name) > 256 or not valid_gpu(gpu):
            raise ValueError
        if "gpu" in obj and (type(memory) is not int or not 0 < memory <= 1048576):
            raise ValueError
        return name, gpu, memory
    except (ValueError, RecursionError, TypeError):
        raise Fault("invalid_receipt") from None


def confirm(db: Store, task: Task, current: Runtime, receipt: Receipt, notify: Notify) -> Task:
    name, gpu, memory = receipt
    reported = "TPU" if memory is None else "GPU"
    if (
        name != current.name
        or gpu != current.spec.gpu
        or gpu != task.gpu
        or task.variant != reported
        or current.spec.variant != reported
    ):
        raise Fault("receipt_mismatch")
    if task.state == "connected":
        if memory != task.memory_mib:
            raise Fault("receipt_mismatch")
        return task
    if task.state not in ("claimed", "found"):
        raise Fault("not_claimed")
    task.state, task.next_at = "connected", None
    task.memory_mib, task.confirmed_at = memory, db.now()
    # The receipt must survive notification failure. A replay never rings twice.
    db.save(task, "connection_reported")
    try:
        hardware = f"{memory} MiB" if memory is not None else "a TPU"
        task.report_notified = notify(
            f"{gpu} connection reported",
            f"Task {task.task_id}. The client reported {hardware}. Manage it in the original client.",
        )
    except Exception:
        task.report_notified = False
    db.save(
        task, "connection_notification_sent" if task.report_notified else "connection_notification_failed"
    )
    return task
