"""One worker owns remote mutations. Each call progresses one due task."""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime
from typing import Callable, Optional

from . import observe
from .domain import (
    CLAIM_SECONDS,
    MAX_ATTEMPTS,
    MAX_WAIT,
    MIN_INTERVAL,
    Allocation,
    Attempt,
    Fault,
    Provider,
    Spec,
    Task,
    targets,
    validate_limits,
)
from .store import Store

CHECK_DELAY = 60
CHECK_LIMIT = 3


class Radar:
    """Mutating entry points must be called inside Store.writer()."""

    def __init__(self, store: Store, provider: Provider, notify: Callable[[str, str], bool]):
        self.db = store
        self.provider = provider
        self.notify = notify

    def start(
        self,
        gpu: str = "A100",
        *,
        attempts=MAX_ATTEMPTS,
        interval=MIN_INTERVAL,
        duration=MAX_WAIT,
        scenario: Optional[str] = None,
        defer: bool = False,
        variant: str = "GPU",
        route=None,
    ) -> Task:
        if self.db.current():
            raise Fault("already_running")
        validate_limits(attempts, interval, duration)
        items = targets(gpu)
        now = self.db.now()
        task = Task(
            secrets.token_hex(5),
            self.provider.binding,
            items,
            now + duration,
            interval,
            attempts,
            now,
            scenario,
            variant=variant,
        )
        self.db.save(task, "started", route=route)
        # Live POSTs belong to the worker, never to a terminal that may close mid-request.
        if defer:
            return task
        return self.tick(task)

    def _change(self, task, state, code, *, error=None, due=None, attempt=None):
        task.state, task.error, task.next_at = state, error, due
        self.db.save(task, code, attempt)
        if state in {"review", "protected"}:
            self._message(
                "Check Colab", f"Task {task.task_id}: {code}. No further allocation. Check usage."
            )
        elif state in {"stopped", "expired"}:
            self._message("Wait stopped", f"Task {task.task_id}: {code}")
        elif state == "released":
            self._message("Runtime released", f"Task {task.task_id}: confirmed absent.")
        return task

    def _message(self, heading, body):
        try:
            return self.notify(heading, body)
        except Exception:
            return False

    def _alert(self, task):
        now = self.db.now()
        if now >= task.claim_by:
            return self._cleanup(task, "expired_unclaimed")
        end = datetime.fromtimestamp(task.claim_by).astimezone().strftime("%H:%M:%S %Z")
        task.notify_attempts += 1
        task.notified = self._message(
            f"{task.gpu} ready", f"Claim by {end} in Colab Radar (G → 4). Task {task.task_id}"
        )
        task.next_at = task.claim_by
        if not task.notified and task.notify_attempts < 3:
            task.next_at = min(task.claim_by, now + CHECK_DELAY)
        self.db.save(task, "notification_sent" if task.notified else "notification_failed")
        return task

    def _review(self, task, code):
        return self._change(task, "review", code, error=code)

    def _retry_check(self, task, code):
        task.checks += 1
        if task.checks >= CHECK_LIMIT:
            return self._review(task, code)
        return self._change(task, task.state, code, error=code, due=self.db.now() + CHECK_DELAY)

    def tick(self, task: Task) -> Task:
        now = self.db.now()
        if task.next_at is None or task.next_at > now:
            return task
        if task.state == "found":
            return observe.alert_found(self.db, task, self.notify)
        if task.kind == "watch":
            return observe.scan(self.db, task, self.provider, self.notify)
        if task.binding != self.provider.binding:
            return self._review(task, "account_changed")
        if task.state == "waiting":
            return self._apply(task)
        if task.state == "creating":
            return self._reconcile(task)
        if task.state == "ready":
            return self._alert(task)
        if task.state in {"checking", "deleting"}:
            return self._cleanup(task, "recovered")
        return task

    def _apply(self, task):
        now = self.db.now()
        if task.attempts >= task.limit or now >= task.deadline:
            return self._change(task, "expired", "wait_limit")
        try:
            self.provider.account().validate(task.targets, task.variant)
            inventory = self.provider.inventory()
            if inventory.total:
                match = inventory.match(task.targets, variant=task.variant)
                if match:
                    return observe.found(self.db, task, match, self.notify)
                return self._change(task, "stopped", "existing_runtime", error="existing_runtime")
        except Fault as exc:
            return self._change(task, "stopped", exc.code, error=exc.code)
        now = self.db.now()
        if now >= task.deadline:
            return self._change(task, "expired", "wait_limit")
        # A rate limit is not a capacity refusal. Only switch models after the latter.
        if task.gpu is None:
            task.gpu = task.targets[0]
        elif not task.rate_limits:
            task.gpu = task.targets[(task.targets.index(task.gpu) + 1) % len(task.targets)]
        task.attempts += 1
        task.checks = 0
        attempt = Attempt(task.task_id, str(uuid.uuid4()), "runtimes/cr-" + uuid.uuid4().hex, task.gpu, now)
        self._change(task, "creating", "create_intent", due=now, attempt=attempt)
        try:
            result = self.provider.create(
                Spec(task.gpu, variant=task.variant), attempt.request_id, attempt.name.split("/")[1]
            )
        except Fault as exc:
            return self._create_error(task, exc)
        return self._accept(task, attempt, result)

    def _create_error(self, task, exc):
        if exc.code in {"capacity", "rate_limit"}:
            if task.cancelling:
                return self._change(task, "cancelled", "cancelled")
            if exc.code == "rate_limit":
                task.rate_limits += 1
                if task.rate_limits >= 3:
                    return self._change(task, "stopped", "rate_limit", error="rate_limit")
            else:
                task.rate_limits = 0
            delay = max(task.interval * (2**task.rate_limits), exc.retry_after)
            due = self.db.now() + delay
            if task.attempts >= task.limit or due >= task.deadline:
                return self._change(task, "expired", "wait_limit", error=exc.code)
            return self._change(task, "waiting", exc.code, error=exc.code, due=due)
        if exc.code in {"refused", "quota", "access_denied", "ineligible"}:
            return self._change(task, "stopped", exc.code, error=exc.code)
        # A timeout or a 5xx is not proof the POST failed. Never submit a second create.
        return self._retry_check(task, "allocation_unknown")

    def _accept(self, task, attempt, result: Allocation, *, recovered=False):
        now = self.db.now()
        if result.runtime is None:
            if not result.operation or (attempt.operation and result.operation != attempt.operation):
                return self._review(task, "operation_mismatch")
            attempt.operation = result.operation
            if now >= task.deadline + CLAIM_SECONDS:
                return self._review(task, "operation_timeout")
            return self._change(
                task, "creating", "operation_pending", due=now + CHECK_DELAY, attempt=attempt
            )
        rt = result.runtime
        if rt.name != attempt.name:
            return self._review(task, "unproven_owner")
        if rt.spec.variant != task.variant:
            return self._review(task, "unexpected_runtime")
        attempt.actual_gpu, attempt.actual_shape, attempt.actual_variant = (
            rt.spec.gpu,
            rt.spec.shape,
            rt.spec.variant,
        )
        task.checks = 0
        task.shape = rt.spec.shape
        if task.cancelling or rt.spec != Spec(attempt.gpu, variant=task.variant):
            reason = "cancelled_in_flight" if task.cancelling else "unexpected_gpu"
            task.gpu = rt.spec.gpu
            self._change(task, "checking", reason, due=now, attempt=attempt)
            return self._cleanup(task, reason)
        # A delayed recovery must never grant another full handoff window.
        task.claim_by = (attempt.started if recovered else now) + CLAIM_SECONDS
        if now >= task.claim_by:
            self._change(task, "checking", "expired_unclaimed", due=now, attempt=attempt)
            return self._cleanup(task, "expired_unclaimed")
        self._change(task, "ready", "allocated", due=now, attempt=attempt)
        return self._alert(task)

    def _reconcile(self, task):
        attempt = self.db.attempt(task)
        if attempt.operation:
            try:
                result = self.provider.poll(attempt.operation)
            except Fault as exc:
                return self._create_error(task, exc)
            late = self.db.now() > task.next_at + CHECK_DELAY or task.checks > 0
            return self._accept(task, attempt, result, recovered=late)
        # An exact name alone is not a creation receipt. The POST might still be pending.
        try:
            existing = self.provider.get(attempt.name)
        except Fault:
            return self._retry_check(task, "allocation_unknown")
        if existing:
            return self._review(task, "unproven_owner")
        return self._retry_check(task, "allocation_unknown")

    @staticmethod
    def claim(db: Store, task: Task) -> Task:
        if task.external_ref or task.kind == "watch":
            raise Fault("external_runtime")
        if task.state in ("claimed", "connected"):
            return task
        if task.state != "ready" or db.now() >= task.claim_by:
            raise Fault("claim_closed")
        task.state, task.next_at = "claimed", None
        db.save(task, "claimed")
        return task

    @staticmethod
    def cancel(db: Store, task: Task) -> Task:
        if task.state == "cancelled" or (task.state == "creating" and task.cancelling):
            return task
        if task.state not in {"watching", "waiting", "creating"}:
            raise Fault("cannot_cancel")
        task.cancelling = True
        if task.state in {"watching", "waiting"}:
            task.state, task.next_at, task.error = "cancelled", None, None
        db.save(task, "stop_requested" if task.state == "creating" else "cancelled")
        return task

    def release(self, task: Task) -> Task:
        if task.external_ref or task.kind == "watch":
            raise Fault("external_runtime")
        if task.state == "released":
            return task
        if task.state != "ready":
            raise Fault("cannot_release")
        if task.binding != self.provider.binding:
            return self._review(task, "account_changed")
        return self._cleanup(task, "declined")

    def _cleanup(self, task, reason):
        if task.external_ref or task.kind == "watch":
            raise Fault("external_runtime")
        # Commit a claim barrier BEFORE touching the network, including after restart.
        if task.state == "ready":
            self._change(task, "checking", reason, due=self.db.now())
        if task.state not in {"checking", "deleting"}:
            raise Fault("cannot_release")
        try:
            attempt = self.db.attempt(task)
            if not attempt.actual_gpu or task.binding != self.provider.binding:
                return self._review(task, "missing_proof")
            current = self.provider.get(attempt.name)
            if current is None:
                return self._change(task, "released", "confirmed_absent")
            if not attempt.proven(current):
                return self._review(task, "unproven_owner")
            if attempt.delete_sent:
                # A name could have been reused after a lost delete response.
                # Never repeat DELETE against a possibly different resource.
                return self._retry_check(task, "release_unconfirmed")
            if self.provider.idle(current) is not True:
                return self._change(task, "protected", "activity_detected", error="activity_detected")
            attempt.delete_sent = True
            task.checks = 0
            self._change(task, "deleting", "delete_intent", due=self.db.now(), attempt=attempt)
            self.provider.delete(attempt.name)
            if self.provider.get(attempt.name) is not None:
                return self._retry_check(task, "release_unconfirmed")
            return self._change(task, "released", "confirmed_absent")
        except Fault as exc:
            if exc.code in {"missing_proof", "unproven_owner", "account_changed", "stale_state"}:
                return self._review(task, exc.code)
            code = "release_unconfirmed" if task.state == "deleting" else "activity_unknown"
            return self._retry_check(task, code)

    def resolve(self, task: Task) -> Task:
        """User has inspected Colab. This operation can only close a record, never delete."""
        if task.state != "review":
            raise Fault("no_review")
        if self.provider.has_instances():
            raise Fault("existing_runtime")
        if task.attempts and self.provider.get(self.db.attempt(task).name) is not None:
            raise Fault("existing_runtime")
        return self._change(task, "closed", "user_checked")
