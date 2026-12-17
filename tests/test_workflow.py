"""Exercise the live command path without a real Google connection or launchd."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from colab_radar import cli
from colab_radar.domain import Route
from colab_radar.google import Colab, Reply

ROOT = Path(__file__).resolve().parents[1]
KEY = {"variant": "VARIANT_GPU", "shape": "SHAPE_STANDARD", "accelerator": "A100"}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.use(patch.dict(os.environ, {"HOME": temp.name}))
        self.use(patch("socket.socket.connect", side_effect=AssertionError("Unexpected network access")))
        self.clock = self.use(patch("time.time", return_value=1700000000))
        self.session = SimpleNamespace(binding="synthetic", manage=True, headers=lambda: {})
        self.use(patch.object(cli.auth, "GoogleSession", return_value=self.session))
        self.use(patch.object(cli, "Colab", side_effect=lambda s: Colab(s, self.transport)))
        self.use(
            patch.object(
                cli.macos,
                "agent_status",
                return_value=dict(
                    supported=True, installed=True, loaded=True, conflict=False, current=True
                ),
            )
        )
        self.wake = self.use(patch.object(cli.macos, "wake_agent"))
        self.alert = self.use(patch.object(cli.macos, "notify", return_value=True))
        self.calls = []
        self.removed = False
        self.name = None
        self.busy = False
        self.assigned = []
        self.heartbeat()

    def use(self, ctx):
        self.addCleanup(ctx.stop)
        return ctx.start()

    def heartbeat(self):
        cli.data_root().mkdir(parents=True, exist_ok=True)
        file = cli.data_root() / "worker.ok"
        file.touch()
        os.utime(file, (self.clock.return_value,) * 2)

    def transport(self, method, url, headers, payload):
        self.calls.append((method, url))
        if url.endswith("/subscription"):
            return Reply(200, {"tier": "SUBSCRIPTION_TIER_PRO"})
        if url.endswith("/runtimespecs"):
            return Reply(200, {"runtimeSpecs": [{"key": KEY, "eligible": True}]})
        if url.endswith("/runtimes"):
            return Reply(200, {"runtimes": self.assigned} if self.assigned else {})
        if method == "POST":
            self.assertIsNone(self.name)
            self.name = "runtimes/" + url.split("runtimeId=")[1]
            return Reply(200, {"name": "operations/test"})
        info = {"url": "https://test.googleusercontent.com", "token": "not-real"}
        runtime = {"name": self.name, "runtimeSpec": KEY, "connectionInfo": info}
        if url.endswith("/operations/test"):
            return Reply(200, {"done": True, "response": runtime})
        if method == "DELETE":
            self.assertTrue(url.endswith(self.name))
            self.assertFalse(self.busy)
            self.removed = True
            return Reply(200, {})
        if url.endswith(("/api/sessions", "/api/kernels")):
            return Reply(200, [{"id": "external"}] if self.busy else [])
        if self.removed:
            return Reply(404, {"error": {"code": 404, "status": "NOT_FOUND"}})
        self.assertTrue(url.endswith(self.name))
        return Reply(200, runtime)

    def invoke(self, *args, rc=0):
        out = io.StringIO()
        with redirect_stdout(out):
            ret = cli.main([*args, "--json"])
        self.assertEqual(ret, rc, out.getvalue())
        self.assertNotIn("not-real", out.getvalue())
        self.assertNotIn("googleusercontent", out.getvalue())
        return json.loads(out.getvalue())

    def tick(self, seconds=0):
        self.clock.return_value += seconds
        self.assertEqual(cli.main(["_tick"]), 0)
        return self.invoke("status")

    def start(self):
        t = self.invoke("wait", "--live", "--yes")
        self.assertEqual(t["state"], "waiting")
        self.assertEqual(t["attempts"], 0)
        self.wake.assert_called_once()
        self.assertFalse(self.calls)
        self.assertEqual(self.tick()["state"], "creating")
        self.assertEqual(self.tick(60)["state"], "ready")
        self.assertEqual(self.alert.call_count, 1)
        return t["task_id"]

    def check_recovery_notice(self, outcome, *, sleep=610):
        route = Route("codex", "synthetic", "/synthetic/socket")
        with (
            patch.object(cli.relay, "route_for", return_value=route),
            patch.object(cli.relay, "contact") as send,
        ):
            self.invoke("wait", "--live", "--yes", "--return-to", "codex")
            send.reset_mock()  # Exclude the availability probe.
            self.assertEqual(self.tick()["state"], "creating")
            self.busy = outcome == "protected"
            if outcome == "review":
                self.use(patch.object(Colab, "idle", side_effect=cli.Fault("activity_unknown")))
            result = self.tick(sleep)
            if outcome == "review":
                self.assertEqual(result["state"], "checking")
                send.assert_not_called()
                self.tick(60)
                result = self.tick(60)
            self.assertEqual(result["state"], outcome)
            self.assertEqual(self.removed, outcome == "released")
            self.tick(60)
            send.assert_called_once()
            self.assertIn(outcome, send.call_args.args[1])
            self.assertNotIn("Claim deadline", send.call_args.args[1])
            self.assertEqual(result["return_status"], "submitted")

    def test_sleep_past_claim_window_reports_protected_runtime(self):
        self.check_recovery_notice("protected")

    def test_sleep_past_claim_window_reports_uncertain_cleanup(self):
        self.check_recovery_notice("review")

    def test_exact_deadline_reports_confirmed_release(self):
        self.check_recovery_notice("released", sleep=600)

    def test_first_handoff_and_open_preserve_their_fields_when_a_notice_is_queued(self):
        for command in ("handoff", "open"):
            with self.subTest(command=command):
                with patch.object(cli.relay, "deliver"):
                    row = self.invoke("watch", "--simulate", "--once", "--return-to", "codex")
                    self.assertEqual(row["return_status"], "queued")
                result = self.invoke(command, row["task_id"], "--simulate")
                self.assertEqual(result["return_status"], "simulated")
                if command == "handoff":
                    self.assertEqual(result["runtime_name"], "demo-a100")
                else:
                    self.assertFalse(result["browser_requested"])

    def test_stopping_an_inflight_tpu_wait_is_visible_until_reconciled(self):
        with patch.dict(KEY, {"accelerator": "V5E1", "variant": "VARIANT_TPU"}):
            key = self.invoke("wait", "--tpu", "V5E1", "--live", "--yes")["task_id"]
            self.assertFalse(self.tick()["cancelling"])
            stop = self.invoke("cancel", key)
            self.assertEqual(stop["state"], "creating")
            self.assertTrue(stop["cancelling"])
            self.assertTrue(self.invoke("status", key)["cancelling"])
            self.assertFalse(self.removed)
            result = self.tick(60)
            self.assertFalse(result["cancelling"])
            self.assertEqual(result["state"], "released")
            self.assertTrue(self.removed)

    def test_deferred_worker_with_cli_claim(self):
        key = self.start()
        self.clock.return_value += 599
        self.assertEqual(self.invoke("claim", key)["state"], "claimed")
        before = list(self.calls)
        self.assertEqual(self.tick(1000)["state"], "claimed")
        self.assertEqual(before, self.calls)
        self.assertNotIn("runtime_name", self.invoke("status"))
        self.assertEqual(self.invoke("handoff", key)["runtime_name"], self.name)

    def test_owned_open_requires_claim_and_never_guesses_an_endpoint(self):
        key = self.start()
        with patch("subprocess.run") as run:
            self.assertEqual(self.invoke("connect", rc=2)["error_code"], "already_running")
            self.assertEqual(
                self.invoke("connect", "--source", "api", rc=2)["error_code"], "already_running"
            )
            self.assertEqual(self.invoke("open", key, rc=2)["error_code"], "not_claimed")
            self.invoke("claim", key)
            self.assertEqual(self.invoke("open", key, rc=2)["error_code"], "no_browser_endpoint")
            self.assertEqual(self.invoke("status")["state"], "claimed")
            run.assert_not_called()

    def test_tpu_uses_same_unclaimed_release_deadline(self):
        tpu = {"accelerator": "V5E1", "variant": "VARIANT_TPU"}
        with patch.dict(KEY, tpu):
            self.invoke("wait", "--tpu", "V5E1", "--live", "--yes")
            self.assertEqual(self.tick()["state"], "creating")
            self.assertEqual(self.tick(60)["tpu"], "V5E1")
            self.assertTrue(self.tick(599)["claimable"])
            self.tick(1)
            self.assertTrue(self.removed)

    def test_tpu_request_receiving_gpu_cannot_delete_or_claim(self):
        with patch.dict(KEY, {"accelerator": "V5E1", "variant": "VARIANT_TPU"}):
            self.invoke("wait", "--tpu", "V5E1", "--live", "--yes")
            self.assertEqual(self.tick()["state"], "creating")
        result = self.tick(60)
        self.assertEqual(result["state"], "review")
        self.assertFalse(result["claimable"])
        self.assertFalse(self.removed)

    def test_external_runtime_at_preflight_never_becomes_a_deletion_target(self):
        name = "runtimes/cr-" + "f" * 32
        self.assigned = [{"name": name, "runtimeSpec": KEY}]
        key = self.invoke("wait", "--live", "--yes")["task_id"]
        match = self.tick()
        self.assertEqual((match["kind"], match["state"], match["source"]), ("wait", "found", "api"))
        self.assertTrue(match["external"])
        self.assertIsNone(match["claim_by"])
        self.assertEqual(self.invoke("handoff", key)["runtime_name"], name)
        self.assertNotIn(name, json.dumps(self.invoke("events")))
        self.assertNotIn(name, str(self.alert.call_args))
        for command in ("claim", "release"):
            self.assertEqual(self.invoke(command, key, rc=2)["error_code"], "external_runtime")
        self.assertEqual(self.tick(7200)["state"], "found")
        self.assigned.clear()
        self.assertEqual(self.invoke("handoff", key, rc=2)["error_code"], "runtime_changed")
        self.assertTrue(all(method == "GET" for method, _ in self.calls))

    def test_report_after_claim_does_not_rearm_cleanup(self):
        key = self.start()
        self.invoke("claim", key)
        name = self.invoke("handoff", key)["runtime_name"]
        report = json.dumps({"runtime_name": name, "gpu": "A100", "memory_mib": 40536})
        with patch("sys.stdin", io.StringIO(report)):
            task = self.invoke("confirm", key)
        self.assertEqual((task["state"], task["client_memory_mib"]), ("connected", 40536))
        self.assertNotIn(name, json.dumps(task))
        self.assertEqual(self.tick(7200)["state"], "connected")
        self.assertEqual([m for m, _ in self.calls if m != "GET"], ["POST"])

    def test_deferred_worker_releases_once(self):
        key = self.start()
        self.clock.return_value += 600
        self.assertEqual(self.invoke("claim", key, rc=2)["error_code"], "claim_closed")
        self.assertEqual(self.tick()["state"], "released")
        self.assertEqual(self.tick(9000)["state"], "released")
        self.assertEqual([method for method, _ in self.calls if method != "GET"], ["POST", "DELETE"])

    def test_active_session_is_protected(self):
        self.start()
        self.busy = True
        self.assertEqual(self.tick(660)["state"], "protected")
        self.assertFalse(self.removed)

    def test_cancel_deferred_start_before_worker_runs(self):
        t = self.invoke("wait", "--live", "--yes")
        self.invoke("cancel", t["task_id"])
        self.assertEqual(self.tick()["state"], "cancelled")
        self.assertFalse(self.calls)

    def test_no_live_commands_without_recent_heartbeat(self):
        self.clock.return_value += 180
        self.assertEqual(self.invoke("wait", "--live", "--yes", rc=2)["error_code"], "agent_required")
        self.wake.assert_not_called()
        self.assertFalse(self.calls)

    def test_read_scope_never_arms_worker(self):
        self.session.manage = False
        self.assertEqual(self.invoke("wait", "--live", "--yes", rc=2)["error_code"], "manage_required")
        self.wake.assert_not_called()
        self.assertFalse(self.calls)

    def test_changed_login_after_start(self):
        self.invoke("wait", "--live", "--yes")
        self.session.binding = "different"
        self.assertEqual(self.tick()["error_code"], "account_changed")
        self.assertFalse(self.calls)

    def test_simulation_has_fixed_clock_between_processes(self):
        t = self.invoke("wait", "--simulate")
        self.clock.return_value += 9000
        self.invoke("advance", "599", "--simulate")
        self.assertTrue(self.invoke("status", "--simulate")["claimable"])
        self.assertEqual(self.invoke("claim", t["task_id"], "--simulate")["state"], "claimed")

    def test_interactive_menu_simulation_from_another_directory(self):
        env = {**os.environ, "HOME": str(self.home)}
        result = subprocess.run(
            [str(ROOT / "Colab Radar.command")],
            cwd=self.home,
            env=env,
            input="2\nA100,L4\n2\n6\n600\n4\n6\n600\nq\n",
            capture_output=True,
            text=True,
            timeout=12,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("READY  ·  L4", result.stdout)
        self.assertIn("已接手", result.stdout)
        self.assertFalse((cli.data_root() / "google").exists())

    def test_menu_live_requires_explicit_consent(self):
        # A switch to the Google pane alone must never issue a request.
        fake = io.StringIO("g\n2\nA100\nq\n")
        with patch("sys.stdin", fake), redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["menu"]), 0)
        self.assertFalse(self.calls)
        self.wake.assert_not_called()
