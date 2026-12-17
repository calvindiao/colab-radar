import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock

from colab_radar.domain import Allocation, Fault, Runtime, Spec
from colab_radar.engine import Radar
from colab_radar.sim import Simulated
from colab_radar.store import Store


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.now = 1700000000.0
        self.root = Path(self.dir.name)
        self.db = Store(self.root, True, clock=lambda: self.now)
        self.addCleanup(lambda: self.db.close())
        self.notify = Mock(return_value=True)
        self.wire()

    def wire(self, scenario="ready"):
        self.remote = Mock(wraps=Simulated(self.db, scenario))
        self.remote.binding = "offline"
        self.radar = Radar(self.db, self.remote, self.notify)

    def due(self, seconds=600):
        self.now += seconds
        with self.db.writer():
            return self.radar.tick(self.db.task())

    def restart(self, scenario="ready"):
        self.db.close()
        self.db = Store(self.root, True, clock=lambda: self.now)
        self.wire(scenario)

    def codes(self):
        return [e["code"] for e in self.db.events()]

    def test_default_request_and_persisted_intent(self):
        def create(spec, req, rid):
            t = self.db.task()
            a = self.db.attempt(t)
            self.assertEqual((t.state, a.name, a.request_id), ("creating", "runtimes/" + rid, req))
            self.assertEqual(uuid.UUID(req).version, 4)
            self.assertEqual(spec, Spec("A100"))
            return Allocation(Runtime(a.name, spec))

        self.remote.create.side_effect = create
        t = self.radar.start()
        self.assertEqual(t.state, "ready")
        self.assertEqual(t.claim_by, self.now + 600)
        self.assertEqual(t.targets, ["A100"])
        self.notify.assert_called_once()
        self.assertIn(t.task_id, self.notify.call_args.args[1])
        self.assertNotIn("runtimes/", str(self.notify.call_args))

    def test_double_start_rejected(self):
        self.radar.start()
        with self.assertRaisesRegex(Fault, "already_running"):
            self.radar.start()
        self.remote.create.assert_called_once()

    def test_claim_at_599_survives_restart(self):
        self.radar.start()
        t = self.due(599)
        self.radar.claim(self.db, t)
        self.radar.claim(self.db, t)
        self.assertEqual(self.codes().count("claimed"), 1)
        self.restart()
        self.assertEqual(self.due(100000).state, "claimed")
        self.assertEqual(self.remote.method_calls, [])
        with self.assertRaisesRegex(Fault, "cannot_release"):
            self.radar.release(self.db.task())

    def test_deadline_and_no_more_creation(self):
        t = self.radar.start()
        self.now += 600
        with self.assertRaisesRegex(Fault, "claim_closed"):
            self.radar.claim(self.db, t)
        self.assertEqual(self.due(0).state, "released")
        self.due(7201)
        self.remote.create.assert_called_once()
        self.remote.delete.assert_called_once_with(self.db.attempt(t).name)
        self.assertEqual(self.codes()[-2:], ["delete_intent", "confirmed_absent"])

    def test_stale_timeout_loses_to_claim(self):
        t = self.radar.start()
        self.radar.claim(self.db, self.db.task())
        self.now += 600
        with self.assertRaisesRegex(Fault, "stale_state"):
            self.radar.tick(t)
        self.remote.delete.assert_not_called()
        self.assertEqual(self.db.task().state, "claimed")

    def test_stale_claim_loses_to_release(self):
        t = self.radar.start()
        self.radar.release(self.db.task())
        with self.assertRaisesRegex(Fault, "stale_state"):
            self.radar.claim(self.db, t)
        self.assertEqual(self.db.task().state, "released")

    def test_writer_lock(self):
        with self.db.writer(), self.assertRaisesRegex(Fault, "busy"), self.db.writer():
            self.fail("writer lock should exclude the second writer")

    def test_notify_failed_keeps_deadline(self):
        self.notify.side_effect = RuntimeError("not delivered")
        deadline = self.radar.start().claim_by
        for dt in (60, 60, 60):
            self.assertEqual(self.due(dt).claim_by, deadline)
        self.assertEqual(self.notify.call_count, 3)
        self.assertEqual(self.due(420).state, "released")

    def test_fallback_is_opt_in_and_spaced(self):
        self.wire("fallback")
        self.assertEqual(self.radar.start("a100, L4").state, "waiting")
        self.assertEqual(self.due(599).attempts, 1)
        self.assertEqual(self.due(1).gpu, "L4")
        self.assertEqual([c.args[0].gpu for c in self.remote.create.call_args_list], ["A100", "L4"])
        self.assertEqual(len({c.args[1] for c in self.remote.create.call_args_list}), 2)

    def test_wait_budget_not_multiplied(self):
        self.wire("capacity")
        self.radar.start("A100,L4,T4", attempts=2)
        self.assertEqual(self.due().state, "expired")
        self.due()
        self.assertEqual(self.remote.create.call_count, 2)

    def test_suspend_does_not_trigger_catchup(self):
        self.wire("capacity")
        self.radar.start()
        self.restart("capacity")
        self.assertEqual(self.due(99999).state, "expired")
        self.remote.create.assert_not_called()

    def test_restart_after_ready_no_reset(self):
        self.radar.start()
        self.restart()
        self.assertEqual(self.due(2400).state, "released")
        self.remote.delete.assert_called_once()
        self.remote.create.assert_not_called()

    def test_restart_after_cancel(self):
        self.wire("capacity")
        t = self.radar.start()
        self.radar.cancel(self.db, t)
        self.restart()
        self.assertEqual(self.due().state, "cancelled")
        self.remote.create.assert_not_called()

    def test_pending_cancellation_reconciled(self):
        self.wire("pending")
        t = self.radar.start()
        self.radar.cancel(self.db, t)
        self.restart("pending")
        self.assertEqual(self.due(60).state, "released")
        self.assertNotIn("allocated", self.codes())
        self.remote.poll.assert_called_once()
        self.remote.delete.assert_called_once()
        self.remote.create.assert_not_called()

    def test_long_sleep_during_poll_never_renews(self):
        self.wire("pending")
        self.radar.start()
        self.restart("pending")
        self.assertEqual(self.due(7200).state, "released")
        self.assertNotIn("notification_sent", self.codes())

    def test_no_claim_for_downgrade(self):
        self.wire("downgrade")
        t = self.radar.start()
        self.assertEqual(t.state, "released")
        self.assertIn("unexpected_gpu", self.codes())
        self.assertNotIn("allocated", self.codes())
        self.remote.delete.assert_called_once()

    def test_ineligible_existing_quota(self):
        self.assertEqual(self.radar.start("V100").error, "ineligible")
        self.assertEqual(self.radar.start("UNKNOWN").error, "unknown_gpu")
        self.remote.create.assert_not_called()
        self.wire("existing")
        self.assertEqual(self.radar.start().error, "existing_runtime")
        self.remote.delete.assert_not_called()
        self.remote.create.assert_not_called()
        self.wire("quota")
        self.assertEqual(self.radar.start().error, "quota")
        self.due(600)
        self.remote.create.assert_called_once()

    def test_429_respects_backoff_and_limit(self):
        self.remote.create.side_effect = Fault("rate_limit", retry_after=1250)
        t = self.radar.start()
        self.assertEqual(t.next_at, self.now + 1250)
        self.assertEqual(self.due(1250).next_at, self.now + 2400)
        self.assertEqual(self.due(2400).state, "stopped")
        self.assertEqual(self.remote.create.call_count, 3)

    def test_only_capacity_advances_the_target_list(self):
        self.remote.create.side_effect = [Fault("rate_limit"), Fault("capacity"), Fault("quota")]
        self.assertEqual(self.radar.start("A100,L4").gpu, "A100")
        self.assertEqual(self.due(1200).gpu, "A100")
        self.assertEqual(self.due(600).gpu, "L4")
        self.assertEqual([c.args[0].gpu for c in self.remote.create.call_args_list], ["A100", "A100", "L4"])

    def test_wait_finds_assignment_before_creating(self):
        self.wire("external")
        t = self.radar.start()
        self.assertEqual((t.state, t.gpu, t.attempts), ("found", "A100", 0))
        self.assertTrue(t.external_ref)
        self.assertIsNone(t.claim_by)
        for action in (lambda: self.radar.claim(self.db, t), lambda: self.radar.release(t)):
            with self.assertRaisesRegex(Fault, "external_runtime"):
                action()
        self.assertEqual(self.due(7200).state, "found")
        self.remote.create.assert_not_called()
        self.remote.delete.assert_not_called()

    def test_multiple_existing_matches_stop_before_allocation(self):
        self.wire("multiple")
        task = self.radar.start()
        self.assertEqual((task.state, task.error), ("stopped", "multiple_matches"))
        self.remote.create.assert_not_called()
        self.remote.delete.assert_not_called()

    def test_unverified_creation_and_lost_response(self):
        self.wire("lost-create")
        self.assertEqual(self.radar.start().state, "creating")
        self.assertEqual(self.due(60).state, "review")
        self.due(3600)
        self.remote.create.assert_called_once()
        self.remote.delete.assert_not_called()
        with self.assertRaisesRegex(Fault, "existing_runtime"):
            self.radar.resolve(self.db.task())

    def test_503_then_absence_cannot_authorize_recreate(self):
        self.remote.create.side_effect = Fault("uncertain")
        self.radar.start()
        for _ in range(3):
            self.due(60)
        self.assertEqual(self.db.task().state, "review")
        self.remote.create.assert_called_once()
        self.remote.delete.assert_not_called()
        self.assertEqual(self.radar.resolve(self.db.task()).state, "closed")

    def test_crash_before_response_does_not_retry_create(self):
        self.remote.create.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.radar.start()
        self.assertEqual(self.db.task().state, "creating")
        self.restart()
        for _ in range(4):
            self.due(60)
        self.remote.create.assert_not_called()
        self.remote.delete.assert_not_called()

    def test_unknown_activity_never_forces_release(self):
        self.wire("unknown")
        self.radar.start()
        self.due()
        self.due(60)
        self.assertEqual(self.due(60).state, "review")
        self.due(10000)
        self.remote.delete.assert_not_called()

    def test_activity_ever_seen_protects_even_when_later_idle(self):
        self.wire("in-use")
        self.radar.start()
        self.assertEqual(self.due().state, "protected")
        self.restart()
        self.due(1200)
        self.remote.delete.assert_not_called()

    def test_changed_account_or_missing_proof(self):
        self.radar.start()
        self.remote.binding = "new"
        self.assertEqual(self.due().error, "account_changed")
        self.remote.get.assert_not_called()
        self.remote.delete.assert_not_called()

    def test_same_prefix_different_owner(self):
        self.remote.create.return_value = Allocation(Runtime("runtimes/cr-different", Spec("A100")))
        self.assertEqual(self.radar.start().state, "review")
        self.remote.delete.assert_not_called()

    def test_remote_spec_changed(self):
        t = self.radar.start()
        self.remote.get.return_value = Runtime(self.db.attempt(t).name, Spec("L4"))
        self.assertEqual(self.due().state, "review")
        self.remote.delete.assert_not_called()

    def test_lost_delete_response_reconciles_once(self):
        self.wire("lost-delete")
        self.radar.start()
        self.assertEqual(self.due().state, "deleting")
        self.remote.delete.assert_called_once()
        self.restart()
        self.assertEqual(self.due(60).state, "released")
        self.remote.delete.assert_not_called()

    def test_delete_success_without_absence_is_not_released(self):
        self.remote.delete.return_value = None
        self.radar.start()
        self.due()
        self.due(60)
        self.assertEqual(self.due(60).state, "review")
        self.remote.delete.assert_called_once()
        self.assertNotIn("confirmed_absent", self.codes())
