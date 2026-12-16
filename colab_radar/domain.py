"""Small, serializable values shared by offline and Google adapters."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Protocol

CLAIM_SECONDS = 600
MAX_ATTEMPTS = 12
MAX_WAIT = 7200
MIN_INTERVAL = 600
ACTIVE = {"waiting", "creating", "ready", "checking", "deleting", "review"}


class Fault(Exception):
    """A stable code from our own vocabulary. Never include remote text."""

    def __init__(self, code: str, *, retry_after: float = 0):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def iso(t: Optional[float]) -> Optional[str]:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds") if t is not None else None


def valid_gpu(name: str) -> bool:
    return isinstance(name, str) and bool(re.fullmatch("[A-Z][A-Z0-9_-]{0,23}", name))


def targets(value: str) -> list[str]:
    items = [item.strip().upper() for item in value.split(",")]
    if not items or len(items) > MAX_ATTEMPTS or any(not valid_gpu(i) for i in items):
        raise Fault("invalid_gpu")
    if len(set(items)) != len(items):
        raise Fault("duplicate_gpu")
    return items


def validate_limits(attempts: int, interval: int, duration: int) -> None:
    if not (
        1 <= attempts <= MAX_ATTEMPTS and MIN_INTERVAL <= interval <= MAX_WAIT and 1 <= duration <= MAX_WAIT
    ):
        raise Fault("invalid_limits")


@dataclass(frozen=True)
class Spec:
    gpu: str
    shape: str = "STANDARD"
    variant: str = "GPU"


@dataclass(frozen=True)
class Runtime:
    name: str
    spec: Spec


@dataclass(frozen=True)
class Allocation:
    runtime: Optional[Runtime] = None
    operation: Optional[str] = None


@dataclass
class Account:
    tier: str
    specs: dict[Spec, bool]
    manage: bool

    def validate(self, requested: list[str]) -> None:
        if not self.manage:
            raise Fault("manage_required")
        for gpu in requested:
            if Spec(gpu) not in self.specs:
                raise Fault("unknown_gpu")
            if not self.specs[Spec(gpu)]:
                raise Fault("ineligible")


class Provider(Protocol):
    binding: str

    def account(self) -> Account: ...
    def has_instances(self) -> bool: ...
    def create(self, spec: Spec, request_id: str, runtime_id: str) -> Allocation: ...
    def poll(self, operation: str) -> Allocation: ...
    def get(self, name: str) -> Optional[Runtime]: ...
    def idle(self, runtime: Runtime) -> bool: ...
    def delete(self, name: str) -> None: ...


@dataclass
class Task:
    task_id: str
    binding: str
    targets: list[str]
    deadline: float
    interval: int
    limit: int
    next_at: Optional[float]
    scenario: Optional[str] = None
    state: str = "waiting"
    attempts: int = 0
    gpu: Optional[str] = None
    claim_by: Optional[float] = None
    error: Optional[str] = None
    cancelling: bool = False
    checks: int = 0
    rate_limits: int = 0
    notified: bool = False
    notify_attempts: int = 0
    revision: int = 0

    @property
    def active(self) -> bool:
        return self.state in ACTIVE


@dataclass
class Attempt:
    task_id: str
    request_id: str
    name: str
    gpu: str
    started: float
    operation: Optional[str] = None
    actual_gpu: Optional[str] = None
    actual_shape: Optional[str] = None
    actual_variant: Optional[str] = None
    delete_sent: bool = False

    def proven(self, runtime: Runtime) -> bool:
        return (
            self.name == runtime.name
            and self.actual_gpu == runtime.spec.gpu
            and self.actual_shape == runtime.spec.shape
            and self.actual_variant == runtime.spec.variant
        )
