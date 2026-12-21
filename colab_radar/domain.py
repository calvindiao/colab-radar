"""Small, serializable values shared by offline and Google adapters."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional, Protocol

CLAIM_SECONDS = 600
MAX_ATTEMPTS = 12
MAX_WAIT = 7200
MIN_INTERVAL = 600
PENDING = {"watching", "waiting", "creating", "checking", "deleting"}
ACTIVE = {"waiting", "creating", "ready", "checking", "deleting", "review", "watching"}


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
    endpoint: Optional[str] = field(default=None, repr=False, compare=False)

    @property
    def ref(self) -> str:
        """A local comparison key. A reference never authorizes a remote action."""
        return hashlib.sha256(self.name.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Inventory:
    total: int
    gpus: tuple[Runtime, ...]
    tpus: tuple[Runtime, ...] = ()

    def __post_init__(self):
        all_devices = self.gpus + self.tpus
        if self.total < len(all_devices) or len({r.ref for r in all_devices}) != len(all_devices):
            raise Fault("invalid_response")

    def match(self, requested: list[str], ref: Optional[str] = None, *, variant="GPU") -> Optional[Runtime]:
        devices = self.tpus if variant == "TPU" else self.gpus
        for gpu in requested:
            options = [
                r
                for r in devices
                if r.spec.variant == variant and r.spec.gpu == gpu and (not ref or ref == r.ref)
            ]
            if len(options) > 1:
                raise Fault("multiple_matches")
            if options:
                return options[0]
        return None


@dataclass(frozen=True)
class Allocation:
    runtime: Optional[Runtime] = None
    operation: Optional[str] = None


@dataclass
class Account:
    tier: str
    specs: dict[Spec, bool]
    manage: bool

    def validate(self, requested: list[str], variant="GPU") -> None:
        if not self.manage:
            raise Fault("manage_required")
        for gpu in requested:
            spec = Spec(gpu, variant=variant)
            if spec not in self.specs:
                raise Fault("unknown_gpu")
            if not self.specs[spec]:
                raise Fault("ineligible")


class Reader(Protocol):
    binding: str

    def inventory(self) -> Inventory: ...


@dataclass(frozen=True, repr=False)
class Route:
    via: str
    destination: str = ""
    transport: str = ""


class Provider(Reader, Protocol):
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
    # Optional fields keep records from 0.1 readable by the current worker.
    kind: str = "wait"
    source: str = "api"
    cli_path: Optional[str] = None
    cli_public_api: Optional[bool] = None
    filter_ref: Optional[str] = None
    external_ref: Optional[str] = None
    shape: Optional[str] = None
    confirmed_at: Optional[float] = None
    memory_mib: Optional[int] = None
    report_notified: Optional[bool] = None
    # The original gpu column holds the accelerator code, also for TPU records.
    variant: str = "GPU"
    return_to: Optional[str] = None
    return_status: Optional[str] = None
    # Private Jupyter continuity values. Never put either in a public view.
    agent_kernel: Optional[str] = None
    agent_session: Optional[str] = None
    agent_owner: Optional[str] = None
    agent_operation: Optional[str] = None
    agent_result: Optional[str] = None

    @property
    def attached(self) -> bool:
        return self.state == "connected" and bool(self.agent_kernel and self.agent_session)

    def awaiting_result(self, now: float) -> bool:
        # After wake, an expired ready record is waiting for cleanup, not a claim.
        return self.state in PENDING or (
            self.state == "ready" and (self.claim_by is None or now >= self.claim_by)
        )

    @property
    def active(self) -> bool:
        return self.attached or self.state in ACTIVE or (self.state == "found" and self.next_at is not None)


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
