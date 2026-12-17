"""Durable synthetic provider for demonstrations. No network, secrets or real VMs."""

from __future__ import annotations

from .domain import Account, Allocation, Fault, Inventory, Runtime, Spec

SCENARIOS = (
    "ready",
    "fallback",
    "pending",
    "capacity",
    "in-use",
    "unknown",
    "downgrade",
    "rate-limit",
    "quota",
    "existing",
    "external",
    "multiple",
    "lost-create",
    "lost-delete",
    "notify-error",
)
WATCH_SCENARIOS = ("external", "empty", "appears", "multiple", "other", "notify-error", "all")


class Simulated:
    binding = "offline"

    def __init__(self, store, scenario="ready", variant="GPU", source="api"):
        if not store.simulate or scenario not in SCENARIOS + WATCH_SCENARIOS:
            raise Fault("invalid_simulation")
        self.store = store
        self.db = store.db
        self.scenario = scenario
        self.variant = variant
        self.source = source

    def account(self):
        return Account(
            "Simulated",
            {Spec(g): True for g in ("A100", "L4", "T4", "H100", "G4")}
            | {Spec("V100"): False}
            | {Spec(t, variant="TPU"): True for t in ("V5E1", "V6E1")},
            True,
        )

    def has_instances(self):
        return self.inventory().total > 0

    def _assignment(self, label: str, spec: Spec):
        endpoint = "demo-" + label
        if self.source == "cli":
            return Runtime(endpoint, spec)
        return Runtime("runtimes/" + endpoint, spec, endpoint)

    def inventory(self):
        if self.scenario == "existing":
            return Inventory(1, ())
        if self.scenario == "other":
            return Inventory(1, (self._assignment("t4", Spec("T4")),))
        if self.scenario == "appears":
            task = self.store.current()
            if task is not None and task.checks == 1:
                return Inventory(0, ())
        elif self.scenario not in ("external", "multiple", "all"):
            return Inventory(0, ())
        if self.variant == "TPU":
            return Inventory(
                2,
                (),
                tuple(self._assignment(m.lower(), Spec(m, variant="TPU")) for m in ("V5E1", "V6E1")),
            )
        instances = [self._assignment("a100", Spec("A100"))]
        if self.scenario in ("appears", "all"):
            instances.extend(
                self._assignment(name.lower(), Spec(name)) for name in ("G4", "H100", "L4", "T4")
            )
        if self.scenario == "multiple":
            instances.append(self._assignment("second", Spec("A100", "HIGHMEM")))
        return Inventory(len(instances), tuple(instances))

    def create(self, spec, request_id, runtime_id):
        if self.scenario == "capacity" or (self.scenario == "fallback" and spec.gpu == "A100"):
            raise Fault("capacity")
        if self.scenario == "rate-limit":
            raise Fault("rate_limit")
        if self.scenario == "quota":
            raise Fault("quota")
        name = "runtimes/" + runtime_id
        gpu = ("T4" if spec.gpu != "T4" else "L4") if self.scenario == "downgrade" else spec.gpu
        with self.db:
            self.db.execute("INSERT INTO simulation(name,gpu) VALUES(?,?)", (name, gpu))
        if self.scenario == "lost-create":
            raise Fault("uncertain")
        if self.scenario == "pending":
            return Allocation(operation="operations/" + runtime_id)
        return Allocation(runtime=self.get(name))

    def poll(self, operation):
        return Allocation(runtime=self.get(operation.replace("operations/", "runtimes/")))

    def get(self, name):
        row = self.db.execute("SELECT gpu FROM simulation WHERE name=? AND removed=0", (name,)).fetchone()
        if not row:
            return None
        return Runtime(name, Spec(row[0], variant="TPU" if row[0] in ("V5E1", "V6E1") else "GPU"))

    def idle(self, runtime):
        if self.scenario == "unknown":
            raise Fault("activity_unknown")
        return self.scenario != "in-use"

    def delete(self, name):
        with self.db:
            self.db.execute("UPDATE simulation SET removed=1 WHERE name=?", (name,))
        if self.scenario == "lost-delete":
            raise Fault("uncertain")
