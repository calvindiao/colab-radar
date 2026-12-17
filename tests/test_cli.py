"""User-facing tests. Network calls and Keychain access are never needed."""

import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from colab_radar import cli
from colab_radar.domain import Fault
from colab_radar.store import Store

ROOT = Path(__file__).resolve().parents[1]
MARKER = "synthetic_private_marker"


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.use(patch.dict(os.environ, {"HOME": self.temp.name, "PYTHONDONTWRITEBYTECODE": "1"}))
        self.auth = self.use(
            patch.object(cli.auth, "GoogleSession", side_effect=AssertionError("credential read"))
        )
        self.network = self.use(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.notify = self.use(patch.object(cli.macos, "notify", return_value=True))

    def use(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def cmd(self, *argv, rc=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            actual = cli.main([*argv, "--json"])
        self.assertEqual(actual, rc, (out.getvalue(), err.getvalue()))
        self.assertNotIn(MARKER, out.getvalue() + err.getvalue())
        self.assertNotIn(self.temp.name, out.getvalue() + err.getvalue())
        self.assertFalse(err.getvalue(), err.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["schema_version"], 1)
        return data

    def sim(self, *argv, rc=0):
        result = self.cmd("--simulate", *argv, rc=rc)
        self.assertEqual(result["mode"], "simulation")
        return result

    def test_demo_does_not_touch_credentials_or_leave_data(self):
        result = self.cmd("demo")
        self.assertEqual(len(result["steps"]), 4)
        self.assertFalse(cli.data_root().exists())
        self.network.assert_not_called()
        self.notify.assert_not_called()
        self.auth.assert_not_called()

    def test_read_only_preview(self):
        p = self.cmd("plan")
        self.assertFalse(p["creates_runtime"])
        self.assertEqual(p["claim_seconds"], 600)
        self.assertEqual(p["inventory"], "unknown")
        self.assertFalse(cli.data_root().exists())
        self.sim("account")
        self.assertEqual(self.sim("events")["events"], [])
        self.auth.assert_not_called()
        self.network.assert_not_called()

    def test_safe_defaults(self):
        for options in ([], ["--yes"], ["--live"]):
            self.assertEqual(self.cmd("wait", *options, rc=2)["error_code"], "live_confirmation_required")
        self.auth.assert_not_called()
        self.assertEqual(self.cmd("events")["events"], [])

    def test_worker_required_before_touching_auth(self):
        with patch.object(cli, "_worker_status", return_value={"healthy": False}):
            self.assertEqual(self.cmd("wait", "--live", "--yes", rc=2)["error_code"], "agent_required")
        self.auth.assert_not_called()

    def test_credential_failure_safe(self):
        self.auth.side_effect = OSError(MARKER)
        self.cmd("account", rc=2)
        self.auth.side_effect = RuntimeError(MARKER)
        self.cmd("account", rc=2)
        self.cmd("login", "--client", MARKER, rc=2)
        self.cmd(MARKER, rc=2)

    def test_validation_before_network(self):
        for argv in (
            ["--attempts", "13"],
            ["--interval-minutes", "1"],
            ["--max-minutes", "0"],
            ["--gpu", "a100,A100"],
            ["--gpu", ""],
            ["--gpu", "A100,"],
            ["--gpu", MARKER + ";!"],
        ):
            self.sim("wait", *argv, rc=2)
        self.assertEqual(self.sim("events")["events"], [])
        self.auth.assert_not_called()

    def test_impossible_mode_combinations(self):
        for args in (
            ["wait", "--live"],
            ["agent", "install"],
            ["login", "--client", "foo"],
            ["logout"],
            ["notify-test"],
            ["wait", "--yes"],
        ):
            self.sim(*args, rc=2)
        self.cmd("advance", "600", rc=2)
        self.cmd("reset-demo", rc=2)
        self.cmd("wait", "--scenario", "ready", rc=2)
        self.auth.assert_not_called()

    def test_claim_handoff_and_immutable_status(self):
        t = self.sim("wait")
        key = t["task_id"]
        self.assertTrue(t["claimable"])
        self.assertNotIn("runtimes/", json.dumps(t))
        self.sim("handoff", key, rc=2)
        self.sim("claim", "different", rc=2)
        self.assertEqual(self.sim("claim", key)["state"], "claimed")
        self.sim("release", key, rc=2)
        self.assertIn("runtime_name", self.sim("handoff", key))
        self.assertEqual(self.sim("advance", "3600")["state"], "claimed")
        before = self.sim("events")
        self.sim("status")
        self.sim("status", key)
        self.assertEqual(before, self.sim("events"))
        self.assertNotIn("runtimes/", json.dumps(before))
        self.assertEqual(self.cmd("events")["events"], [])
        self.auth.assert_not_called()

    def test_timeouts_and_fallback(self):
        t = self.sim("wait", "--scenario", "fallback", "--gpu", "a100,l4")
        self.assertEqual(t["targets"], ["A100", "L4"])
        self.assertEqual(t["state"], "waiting")
        self.assertEqual(self.sim("advance", "600")["gpu"], "L4")
        self.assertEqual(self.sim("advance", "600")["state"], "released")
        self.assertEqual(self.sim("advance", "7200")["attempts"], 2)
        self.assertEqual(self.sim("events", "--after", "2")["events"][0]["seq"], 3)

    def test_review_is_sticky(self):
        self.sim("wait", "--scenario", "unknown")
        for seconds in (600, 60, 60, 3600):
            result = self.sim("advance", str(seconds))
        self.assertEqual(result["state"], "review")
        self.sim("wait", rc=2)
        self.sim("reset-demo")
        self.assertEqual(self.sim("wait")["state"], "ready")

    def test_close_during_wait(self):
        key = self.sim("wait", "--scenario", "capacity")["task_id"]
        self.assertEqual(self.sim("cancel", key)["state"], "cancelled")
        self.assertEqual(self.sim("advance", "600")["state"], "cancelled")

    def test_agent_worker_ignores_simulated_tasks(self):
        t = self.sim("wait")
        self.assertEqual(cli.main(["_tick"]), 0)
        self.assertEqual(self.sim("status")["task_id"], t["task_id"])
        self.auth.assert_not_called()
        self.notify.assert_not_called()

    def test_worker_restarts_and_protects_on_credential_failure(self):
        self.auth.side_effect = Fault("keychain_unavailable")
        db = Store(cli.data_root(), False)
        try:
            from colab_radar.domain import Task

            t = Task(
                "demo1",
                "binding",
                ["A100"],
                db.now() + 7200,
                600,
                2,
                0,
                state="ready",
                gpu="A100",
                claim_by=0,
            )
            db.save(t, "allocated")
            for _ in range(3):
                self.assertEqual(cli.main(["_tick"]), 0)
                t = db.task()
                if t.state != "review":
                    t.next_at = 0
                    db.save(t, "time_passed")
            self.assertEqual(t.state, "review")
            self.assertEqual(t.error, "keychain_unavailable")
            self.assertTrue(self.notify.called)
            self.cmd("logout", rc=2)
            self.cmd("agent", "uninstall", rc=2)
        finally:
            db.close()

    def test_human_cli_runs_without_dependencies(self):
        for cmds in (["demo"], ["plan", "--gpu", "A100,L4"], ["status", "--simulate"]):
            if "status" in cmds:
                self.sim("wait")
            result = subprocess.run(
                [sys.executable, "-B", "-S", "-m", "colab_radar", *cmds],
                cwd=ROOT,
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Colab Radar", result.stdout)

    def test_concurrent_start_from_distinct_processes(self):
        def start():
            return subprocess.Popen(
                [sys.executable, "-B", "-m", "colab_radar", "wait", "--simulate", "--json"],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

        jobs = [start() for _ in range(4)]
        results = []
        for child in jobs:
            stdout, stderr = child.communicate(timeout=15)
            self.assertFalse(stderr, stderr)
            results.append(json.loads(stdout))
        self.assertEqual(sum(r.get("state") == "ready" for r in results), 1, results)
        for result in results:
            if result.get("state") != "ready":
                self.assertIn(result["error_code"], ("already_running", "busy"))
        events = self.sim("events")["events"]
        self.assertEqual(sum(row["code"] == "create_intent" for row in events), 1)

    def test_cross_process_claim_and_decline(self):
        t = self.sim("wait")

        def run(action):
            return subprocess.Popen(
                [sys.executable, "-B", "-m", "colab_radar", action, t["task_id"], "--simulate", "--json"],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

        jobs = [run("claim"), run("release")]
        for p in jobs:
            p.communicate(timeout=15)
        self.assertEqual(sorted(p.returncode for p in jobs), [0, 2])
        final = self.sim("status")["state"]
        events = self.sim("events")["events"]
        codes = [e["code"] for e in events]
        self.assertIn(final, ("claimed", "released"))
        self.assertNotEqual("delete_intent" in codes, "claimed" in codes)

    def test_simulation_storage_does_not_expose_credentials(self):
        self.sim("wait")
        root = cli.data_root() / "simulation"
        self.assertEqual(root.stat().st_mode & 0o077, 0)
        with sqlite3.connect(root / "radar.sqlite3") as con:
            rows = con.execute("SELECT data FROM tasks").fetchall()
            self.assertNotIn("access_token", str(rows))
        self.assertFalse((cli.data_root() / "google").exists())

    def test_default_login_uses_only_private_desktop_client(self):
        client = cli.auth.default_client()
        with patch.object(cli.auth, "login") as login:
            self.assertEqual(self.cmd("login", rc=2)["error_code"], "client_required")
            client.write_text("{}")
            client.chmod(0o644)
            self.assertEqual(self.cmd("login", rc=2)["error_code"], "unsafe_storage")
            login.assert_not_called()
            client.chmod(0o600)
            self.assertEqual(self.cmd("login")["scope"], "read-only")
            login.assert_called_once_with(client, False, None)
            self.cmd("login", "--client", "custom", "--manage")
            login.assert_called_with(Path("custom"), True, None)
            client.unlink()
            client.symlink_to(self.home / "other")
            self.assertEqual(self.cmd("login", rc=2)["error_code"], "unsafe_storage")
            self.assertEqual(login.call_count, 2)

    def test_shortcut_checks_account_only_after_sign_in(self):
        from colab_radar.menu import menu

        for rc in (0, 2):
            commands = []

            def run(args, result=rc, log=commands):
                log.append(args)
                return result

            with patch("builtins.input", side_effect=["S", "q"]), redirect_stdout(io.StringIO()):
                self.assertEqual(menu(run), 0)
            self.assertEqual(commands, [["login"], ["account"]] if rc == 0 else [["login"]])

    def test_finder_login_never_requests_a_runtime(self):
        import shutil

        shortcut = self.home / "Sign in with Google.command"
        shutil.copy(ROOT / shortcut.name, shortcut)
        stub = self.home / "colab-radar"
        stub.write_text('#!/bin/sh\necho "$@"\nexit "$RESULT"\n')
        stub.chmod(0o700)
        for rc in (0, 2):
            result = subprocess.run(
                [str(shortcut)],
                input="",
                capture_output=True,
                text=True,
                env={**os.environ, "RESULT": str(rc)},
                timeout=5,
            )
            self.assertEqual(result.stdout.splitlines(), ["login", "account"] if not rc else ["login"])
            self.assertEqual(result.returncode, rc)
