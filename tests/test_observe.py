"""Human, agent and background worker acceptance tests with synthetic assignments."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from colab_radar import cli
from colab_radar.colab_cli import parse_sessions
from colab_radar.domain import Fault, Inventory, Runtime, Spec
from colab_radar.google import Colab, Reply
from colab_radar.store import Store

ENDPOINT = "synthetic-private-device"
CLI_LINE = f"[?] {ENDPOINT} | Hardware: A100 | Shape: Standard | Variant: GPU"
ONE = parse_sessions(CLI_LINE)
NONE = Inventory(0, ())
REPORT = {"runtime_name": ENDPOINT, "gpu": "A100", "memory_mib": 40960}
EXTERNAL = {
    "name": "runtimes/" + ENDPOINT,
    "runtimeSpec": {"variant": "VARIANT_GPU", "accelerator": "A100", "shape": "SHAPE_STANDARD"},
    "connectionInfo": {"token": "private-proxy", "url": "https://private-host.invalid/"},
}


class DiscoveryFlow(unittest.TestCase):
    def use(self, ctx):
        self.addCleanup(ctx.stop)
        return ctx.start()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.use(patch.dict(os.environ, {"HOME": tmp.name}))
        self.use(patch("socket.socket.connect", side_effect=AssertionError("Unexpected network")))
        self.clock = self.use(patch("time.time", return_value=1700000000))
        self.alert = self.use(patch.object(cli.macos, "notify", return_value=True))
        self.health = self.use(patch.object(cli, "_worker_status", return_value={"healthy": True}))
        self.wake = self.use(patch.object(cli.macos, "wake_agent"))
        self.auth = self.use(
            patch.object(cli.auth, "GoogleSession", side_effect=AssertionError("Unexpected login"))
        )
        self.reader = SimpleNamespace(
            path="/bin/colab", binding="colab-cli", inventory=Mock(return_value=ONE)
        )
        self.adapter = self.use(patch.object(cli, "ColabCLI", return_value=self.reader))

    def invoke(self, *args, rc=0, report=None):
        output, err = io.StringIO(), io.StringIO()
        data = report if isinstance(report, str) else json.dumps(report) if report else ""
        with redirect_stdout(output), redirect_stderr(err), patch("sys.stdin", io.StringIO(data)):
            actual = cli.main([*args, "--json"])
        self.assertEqual(actual, rc, output.getvalue()[:180])
        self.assertEqual(err.getvalue(), "")
        if args[0] != "handoff":
            self.assertNotIn(ENDPOINT, output.getvalue())
        for marker in ("private-proxy", "private-host", "/bin/colab", "private-garbage"):
            self.assertNotIn(marker, output.getvalue())
        return json.loads(output.getvalue())

    def tick(self, seconds=0):
        self.clock.return_value += seconds
        self.assertEqual(cli.main(["_tick"]), 0)
        return self.invoke("status")

    def test_default_discovery_never_touches_radar_login_or_worker(self):
        data = self.invoke("discover")
        self.assertEqual(data["source"], "cli")
        self.assertEqual(data["assigned_count"], 1)
        self.assertTrue(data["gpus"][0]["matches"])
        self.assertFalse(self.invoke("discover", "--gpu", "L4")["gpus"][0]["matches"])
        self.assertFalse(data["creates_runtime"])
        self.assertFalse(cli.data_root().exists())

    def test_open_only_after_exact_refresh_does_not_claim_or_report_connection(self):
        record = self.invoke("watch", "--once", "--return-to", "caller")
        self.assertFalse(record["receive_timed_out"])
        key = record["task_id"]
        with patch.object(cli.notebook, "launch") as launch:
            opened = self.invoke("open", key)
            self.assertTrue(opened["browser_requested"])
            self.assertEqual(self.invoke("status")["state"], "found")
            self.reader.inventory.return_value = NONE
            self.assertEqual(self.invoke("open", key, rc=2)["error_code"], "runtime_changed")
            launch.assert_called_once_with(ENDPOINT)

    def test_connect_reads_once_without_a_job_or_notification(self):
        with patch.object(cli.notebook, "launch") as launch:
            data = self.invoke("connect")
            self.assertEqual(data["state"], "found")
            self.assertEqual((data["source"], data["variant"], data["accelerator"]), ("cli", "GPU", "A100"))
            self.assertTrue(data["browser_requested"])
            self.assertFalse(data["creates_runtime"])
            self.assertNotIn("task_id", data)
            launch.assert_called_once_with(ENDPOINT)
        self.reader.inventory.assert_called_once()
        self.assertEqual(self.invoke("status")["state"], "idle")
        self.alert.assert_not_called()
        self.wake.assert_not_called()

    def test_connect_fails_closed_and_supports_explicit_reference(self):
        self.reader.inventory.return_value = parse_sessions(
            CLI_LINE + "\n" + CLI_LINE.replace(ENDPOINT, "another")
        )
        with patch.object(cli.notebook, "launch") as launch:
            self.assertEqual(self.invoke("connect", "--ref", "bad", rc=2)["error_code"], "invalid_ref")
            self.reader.inventory.assert_not_called()
            self.assertEqual(self.invoke("connect", rc=2)["error_code"], "multiple_matches")
            self.assertEqual(self.invoke("connect", "--gpu", "L4")["state"], "unassigned")
            launch.assert_not_called()
            self.invoke("connect", "--ref", ONE.gpus[0].ref)
            launch.assert_called_once_with(ENDPOINT)

    def test_connect_simulated_tpu_does_not_open_or_touch_an_account(self):
        with patch.object(cli.notebook, "launch") as launch:
            result = self.invoke("connect", "--simulate", "--tpu", "V6E1")
            self.assertEqual((result["variant"], result["accelerator"]), ("TPU", "V6E1"))
            self.assertFalse(result["browser_requested"])
            launch.assert_not_called()
            self.reader.inventory.assert_not_called()
            self.auth.assert_not_called()

    def test_tpu_discovery_and_verified_client_report(self):
        second = "[?] device-two | Hardware: V6E1 | Shape: Standard | Variant: TPU"
        self.reader.inventory.return_value = parse_sessions(CLI_LINE + "\n" + second)
        data = self.invoke("discover", "--tpu", "V6E1")
        self.assertEqual(data["assigned_count"], 2)
        self.assertFalse(data["gpus"][0]["matches"])
        self.assertTrue(data["tpus"][0]["matches"])
        task = self.invoke("watch", "--once", "--tpu", "V6E1")
        key = task["task_id"]
        self.assertEqual(task["tpu"], "V6E1")
        self.assertIsNone(task["gpu"])
        self.assertEqual(self.invoke("release", key, rc=2)["error_code"], "external_runtime")
        bad = {"runtime_name": "device-two", "gpu": "V6E1", "memory_mib": 1}
        self.assertEqual(self.invoke("confirm", key, report=bad, rc=2)["error_code"], "receipt_mismatch")
        report = {"runtime_name": "device-two", "tpu": "V6E1"}
        result = self.invoke("confirm", key, report=report)
        self.assertEqual(result["state"], "connected")
        self.assertIsNone(result["client_memory_mib"])
        event = self.invoke("events")["events"][-1]
        self.assertIsNone(event["gpu"])
        self.assertEqual(event["tpu"], "V6E1")

    def test_tpu_and_gpu_are_mutually_exclusive(self):
        data = self.invoke("watch", "--tpu", "V6E1", "--gpu", "A100", rc=2)
        self.assertEqual(data["error_code"], "invalid_args")
        self.reader.inventory.assert_not_called()

    def test_background_returns_to_origin_once_keep_mac_notification(self):
        route = cli.relay.Route("codex", "synthetic-origin", "synthetic-transport")
        with (
            patch.object(cli.relay, "route_for", return_value=route),
            patch.object(cli.relay, "contact") as send,
        ):
            task = self.invoke("watch", "--return-to", "codex")
            send.assert_called_once_with(route)
            self.assertEqual(self.tick()["return_status"], "submitted")
            self.tick(60)
            self.assertEqual(send.call_count, 2)
            self.assertIn(task["task_id"], send.call_args.args[1])
            self.assertNotIn(ENDPOINT, send.call_args.args[1])
            self.alert.assert_called_once()

    def test_simulated_returns_cannot_open_browser_or_contact_agents(self):
        with patch.object(cli.relay, "contact") as send, patch.object(cli.notebook, "launch") as launch:
            result = self.invoke("watch", "--once", "--simulate", "--return-to", "claude-cloud")
            self.assertEqual(result["return_status"], "simulated")
            self.assertFalse(self.invoke("open", result["task_id"], "--simulate")["browser_requested"])
            send.assert_not_called()
            launch.assert_not_called()
        self.health.assert_not_called()
        self.alert.assert_not_called()
        self.auth.assert_not_called()

    def test_wait_for_an_external_gpu_while_training_client_prepares(self):
        self.reader.inventory.side_effect = [NONE, ONE, ONE, ONE]
        task = self.invoke("watch")
        self.assertEqual((task["state"], task["scan_limit"], task["attempt_limit"]), ("watching", 60, 0))
        self.wake.assert_called_once()
        self.reader.inventory.assert_not_called()
        self.assertEqual(self.tick()["scans"], 1)
        self.assertEqual(self.tick(299)["scans"], 1)
        self.assertEqual(self.reader.inventory.call_count, 1)
        task = self.tick(1)
        self.adapter.assert_called_with("/bin/colab", public_api=None)
        self.assertEqual((task["state"], task["gpu"], task["attempts"]), ("found", "A100", 0))
        self.assertFalse(task["claimable"])
        self.assertIsNone(task["claim_by"])
        self.assertTrue(task["external"])
        self.alert.assert_called_once()
        self.assertNotIn(ENDPOINT, str(self.alert.call_args))
        key = task["task_id"]
        for cmd in ("release", "claim", "resolve"):
            flags = ["--confirmed-gone"] if cmd == "resolve" else []
            self.assertEqual(self.invoke(cmd, key, *flags, rc=2)["error_code"], "external_runtime")
        self.assertEqual(self.tick(7200)["state"], "found")
        self.assertEqual(self.reader.inventory.call_count, 2)
        self.assertEqual(self.invoke("handoff", key)["runtime_name"], ENDPOINT)
        after = self.invoke("confirm", key, report=REPORT)
        self.assertEqual((after["state"], after["client_memory_mib"]), ("connected", 40960))
        self.assertEqual(self.tick(7200)["state"], "connected")
        self.assertEqual(self.reader.inventory.call_count, 4)
        events = self.invoke("events")["events"]
        self.assertEqual(
            [e["code"] for e in events[-2:]], ["connection_reported", "connection_notification_sent"]
        )
        self.assertTrue(after["connection_notification_submitted"])
        self.assertEqual(self.alert.call_count, 2)
        self.assertNotIn(ENDPOINT, str(self.alert.call_args))
        self.auth.assert_not_called()
        with closing(Store(cli.data_root(), False)) as db:
            self.assertIsNone(db.current())
            with self.assertRaisesRegex(Fault, "missing_proof"):
                db.attempt(db.task())
            self.assertNotIn(ENDPOINT, db.db.execute("SELECT data FROM tasks").fetchone()[0])

    def test_watch_cannot_overlap_existing_wait_or_other_watch(self):
        key = self.invoke("watch")["task_id"]
        self.assertEqual(self.invoke("watch", rc=2)["error_code"], "already_running")
        self.assertEqual(self.invoke("wait", "--live", "--yes", rc=2)["error_code"], "already_running")
        self.assertEqual(self.invoke("cancel", key)["state"], "cancelled")
        self.assertEqual(self.tick(600)["state"], "cancelled")
        self.reader.inventory.assert_not_called()
        self.auth.assert_not_called()

    def test_sleep_and_deadline_never_cause_a_burst(self):
        self.reader.inventory.return_value = NONE
        self.invoke("watch", "--max-minutes", "20")
        self.tick()
        self.assertEqual(self.tick(1060)["scans"], 2)
        self.tick(1)
        self.assertEqual(self.tick(139)["state"], "expired")
        self.assertEqual(self.reader.inventory.call_count, 2)
        self.tick(1200)
        self.assertEqual(self.reader.inventory.call_count, 2)

    def test_watch_once_without_worker_and_no_assignment(self):
        self.reader.inventory.return_value = NONE
        self.health.return_value = {"healthy": False}
        t = self.invoke("watch", "--once", rc=1)
        self.assertEqual((t["state"], t["scans"], t["attempts"]), ("expired", 1, 0))
        self.health.assert_not_called()
        self.wake.assert_not_called()
        self.assertEqual(self.invoke("watch", rc=2)["error_code"], "agent_required")

    def test_crash_after_starting_single_read_cannot_repeat_it(self):
        self.reader.inventory.side_effect = KeyboardInterrupt()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["watch", "--once", "--json"]), 130)
        self.assertEqual(self.invoke("status")["scans"], 1)
        self.adapter.reset_mock()
        self.assertEqual(self.tick(300)["state"], "expired")
        self.reader.inventory.assert_called_once()
        self.adapter.assert_not_called()

    def test_worker_uses_persisted_backend_choice_until_handoff(self):
        self.reader.public_api = True
        task = self.invoke("watch")
        self.assertEqual(self.tick()["state"], "found")
        self.adapter.assert_called_with("/bin/colab", public_api=True)
        self.invoke("handoff", task["task_id"])
        self.adapter.assert_called_with("/bin/colab", public_api=True)

    def test_expiry_does_not_need_cli_or_login(self):
        self.invoke("watch", "--max-minutes", "5")
        self.adapter.reset_mock()
        self.assertEqual(self.tick(300)["state"], "expired")
        self.adapter.assert_not_called()
        self.reader.inventory.assert_not_called()

    def test_read_only_api_login_cannot_list_runtimes(self):
        self.auth.side_effect = None
        self.auth.return_value = SimpleNamespace(binding="test", manage=False)
        self.assertEqual(self.invoke("discover", "--source", "api", rc=2)["error_code"], "manage_required")
        task = self.invoke("watch", "--source", "api", "--once", rc=2)
        self.assertEqual(task["error_code"], "manage_required")
        self.assertEqual(self.invoke("status")["state"], "idle")
        self.adapter.assert_not_called()

    def test_connection_report_is_durable_when_notification_fails(self):
        key = self.invoke("watch", "--once")["task_id"]
        self.alert.side_effect = OSError("private-garbage")
        saved = self.invoke("confirm", key, report=REPORT)
        self.assertEqual(saved["state"], "connected")
        self.assertFalse(saved["connection_notification_submitted"])
        self.assertTrue(saved["notification_submitted"])
        self.assertEqual(self.invoke("status", key), saved)
        self.assertEqual(self.invoke("confirm", key, report=REPORT), saved)
        self.assertEqual(self.alert.call_count, 2)
        self.assertEqual(self.invoke("events")["events"][-1]["code"], "connection_notification_failed")

    def test_old_wait_record_uses_api_and_retains_its_claim_window(self):
        initial = self.invoke("wait", "--simulate")
        with closing(Store(cli.data_root(), True)) as db, db.writer(), db.db:
            row = json.loads(db.db.execute("SELECT data FROM tasks").fetchone()[0])
            for field in (
                "kind",
                "source",
                "cli_path",
                "cli_public_api",
                "filter_ref",
                "external_ref",
                "shape",
                "confirmed_at",
                "memory_mib",
                "report_notified",
            ):
                row.pop(field)
            db.db.execute("UPDATE tasks SET data=?", (json.dumps(row),))
        legacy = self.invoke("status", "--simulate")
        self.assertEqual((legacy["kind"], legacy["source"]), ("wait", "api"))
        self.assertEqual(legacy["claim_by"], initial["claim_by"])
        self.assertEqual(self.invoke("advance", "599", "--simulate")["state"], "ready")
        self.assertEqual(self.invoke("advance", "1", "--simulate")["state"], "released")
        self.adapter.assert_not_called()
        self.auth.assert_not_called()

    def test_notification_retries_do_not_repeat_discovery(self):
        self.alert.return_value = False
        self.invoke("watch")
        self.assertEqual(self.tick()["state"], "found")
        self.tick(60)
        self.tick(60)
        self.assertIsNone(self.tick(3600)["next_check_at"])
        self.assertEqual(self.alert.call_count, 3)
        self.reader.inventory.assert_called_once()

    def test_disappeared_or_changed_runtime_cannot_be_substituted(self):
        key = self.invoke("watch", "--once")["task_id"]
        for runtime in (
            Runtime("other", Spec("A100")),
            Runtime(ENDPOINT, Spec("L4")),
            Runtime(ENDPOINT, Spec("A100", "HIGHMEM")),
        ):
            self.reader.inventory.return_value = Inventory(1, (runtime,))
            self.assertEqual(self.invoke("handoff", key, rc=2)["error_code"], "runtime_changed")
            self.assertEqual(
                self.invoke("confirm", key, report=REPORT, rc=2)["error_code"], "runtime_changed"
            )
        self.reader.inventory.return_value = NONE
        self.assertEqual(self.invoke("handoff", key, rc=2)["error_code"], "runtime_changed")
        self.assertEqual(self.invoke("status")["state"], "found")

    def test_bad_receipt_cannot_mark_connected_or_leak_data(self):
        key = self.invoke("watch", "--once")["task_id"]
        for bad in (
            "",
            "private-garbage",
            "x" * 2049,
            '{"gpu":1}',
            dict(REPORT, token="private-garbage"),
            dict(REPORT, memory_mib=True),
            dict(REPORT, memory_mib=-10),
        ):
            self.assertEqual(self.invoke("confirm", key, report=bad, rc=2)["error_code"], "invalid_receipt")
        self.reader.inventory.assert_called_once()
        for bad in (dict(REPORT, runtime_name="another"), dict(REPORT, gpu="T4")):
            self.assertEqual(
                self.invoke("confirm", key, report=bad, rc=2)["error_code"], "receipt_mismatch"
            )
        self.assertIsNone(self.invoke("status")["connection_reported_at"])
        first = self.invoke("confirm", key, report=REPORT)
        self.assertEqual(self.invoke("confirm", key, report=REPORT), first)
        self.assertEqual(
            self.invoke("confirm", key, report=dict(REPORT, memory_mib=81920), rc=2)["error_code"],
            "receipt_mismatch",
        )
        self.assertEqual(
            [e["code"] for e in self.invoke("events")["events"]].count("connection_reported"), 1
        )

    def test_multiple_matches_need_specific_reference(self):
        self.reader.inventory.return_value = Inventory(2, ONE.gpus + (Runtime("another", Spec("A100")),))
        item = self.invoke("discover")["gpus"][1]
        ambiguous = self.invoke("watch", "--once", rc=1)
        self.assertEqual(ambiguous["error_code"], "multiple_matches")
        self.assertIsNone(ambiguous["ref"])
        picked = self.invoke("watch", "--once", "--ref", item["ref"])
        self.assertEqual(self.invoke("handoff", picked["task_id"])["runtime_name"], "another")

    def test_invalid_watch_is_rejected_before_login(self):
        for flags in (
            ["--max-minutes", "301"],
            ["--interval-minutes", "4"],
            ["--ref", "bogus"],
            ["--gpu", ""],
            ["--scenario", "external"],
            ["--live"],
            ["--yes"],
        ):
            self.invoke("watch", *flags, rc=2)
        self.invoke("discover", "--scenario", "external", rc=2)
        self.invoke("discover", "--gpu", "A100,A100", rc=2)
        self.adapter.assert_not_called()
        self.auth.assert_not_called()
        self.wake.assert_not_called()

    def test_failure_signals_stop_polling_and_never_start_allocating(self):
        self.reader.inventory.side_effect = Fault("cli_timeout")
        self.invoke("watch")
        self.assertEqual(self.tick()["error_code"], "cli_timeout")
        self.assertEqual(self.tick(600)["state"], "stopped")
        self.reader.inventory.assert_called_once()
        self.auth.assert_not_called()

    def test_api_list_binding_and_fresh_matching(self):
        session = SimpleNamespace(binding="test", manage=True, headers=lambda: {})
        self.auth.side_effect = None
        self.auth.return_value = session
        send = Mock(return_value=Reply(200, {"runtimes": [EXTERNAL]}))
        with patch.object(cli, "Colab", side_effect=lambda s: Colab(s, send)):
            self.assertEqual(self.invoke("discover", "--source", "api")["assigned_count"], 1)
            t = self.invoke("watch", "--source", "api", "--once")
            self.assertEqual(t["state"], "found")
            key = t["task_id"]
            self.assertEqual(self.invoke("handoff", key)["runtime_name"], EXTERNAL["name"])
            self.assertEqual(
                self.invoke("confirm", key, report=dict(REPORT, runtime_name=EXTERNAL["name"]))["state"],
                "connected",
            )
            session.binding = "changed"
            self.assertEqual(self.invoke("handoff", key, rc=2)["error_code"], "account_changed")
            session.manage = False
            self.assertEqual(
                self.invoke("discover", "--source", "api", rc=2)["error_code"], "manage_required"
            )
        self.assertTrue(
            all(c.args[0] == "GET" and c.args[1].endswith("/runtimes") for c in send.call_args_list)
        )
        self.adapter.assert_not_called()

    def test_wait_recognizes_a_preexisting_tpu_in_the_offline_preview(self):
        task = self.invoke("wait", "--simulate", "--scenario", "external", "--tpu", "V5E1")
        self.assertEqual((task["state"], task["tpu"], task["attempts"]), ("found", "V5E1", 0))
        self.assertTrue(task["external"])
        key = task["task_id"]
        self.assertEqual(self.invoke("handoff", key, "--simulate")["ref"], task["ref"])
        self.assertEqual(self.invoke("release", key, "--simulate", rc=2)["error_code"], "external_runtime")
        self.alert.assert_not_called()
        self.adapter.assert_not_called()
        self.auth.assert_not_called()

    def test_simulated_external_and_managed_tasks_are_distinct(self):
        self.invoke("watch", "--simulate", "--scenario", "appears")
        ext = self.invoke("advance", "300", "--simulate")
        self.assertTrue(ext["external"])
        self.assertEqual(
            self.invoke("release", ext["task_id"], "--simulate", rc=2)["error_code"], "external_runtime"
        )
        t = self.invoke("wait", "--simulate")
        key = t["task_id"]
        self.assertFalse(t["external"])
        self.assertEqual(
            self.invoke("confirm", key, "--simulate", report=REPORT, rc=2)["error_code"], "not_claimed"
        )
        self.invoke("claim", key, "--simulate")
        handle = self.invoke("handoff", key, "--simulate")
        self.assertEqual(handle["state"], "claimed")
        report = dict(REPORT, runtime_name=handle["runtime_name"])
        self.assertEqual(self.invoke("confirm", key, "--simulate", report=report)["state"], "connected")
        self.assertEqual(self.invoke("advance", "600", "--simulate")["state"], "connected")
        self.assertEqual(self.invoke("release", key, "--simulate", rc=2)["error_code"], "cannot_release")
        self.adapter.assert_not_called()
        self.auth.assert_not_called()
        self.alert.assert_not_called()

    def test_finder_menu_uses_safe_defaults(self):
        from colab_radar.menu import menu

        actions = []
        with (
            patch("builtins.input", side_effect=["D", "W", "", "G", "D", "W", "A100,L4", "Q"]),
            redirect_stdout(io.StringIO()),
        ):
            menu(actions.append)
        self.assertEqual(
            actions,
            [
                ["discover", "--simulate"],
                ["watch", "--gpu", "A100", "--simulate", "--scenario", "appears"],
                ["discover"],
                ["watch", "--gpu", "A100,L4"],
            ],
        )
        self.auth.assert_not_called()
