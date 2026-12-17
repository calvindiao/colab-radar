"""Offline tests for task-specific, one-shot returns. Never contact a real agent."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

from colab_radar import cli, relay
from colab_radar.domain import Fault, Route, Task
from colab_radar.engine import Radar
from colab_radar.store import Store

KEY = "a" * 10
THREAD = "-".join("1" * n for n in (8, 4, 4, 4, 12))
CLOUD = "session_synthetic_target"
ROUTE = Route("codex", THREAD, "/synthetic/socket")
ENTRY = str(Path(__file__).resolve().parents[1] / "colab_radar_entry.py")


class RelayTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name)
        env = patch.dict(os.environ, {"HOME": root.name, "CODEX_HOME": root.name})
        env.start()
        self.addCleanup(env.stop)
        self.now = 1000
        self.db = Store(self.home, False, clock=lambda: self.now)
        self.addCleanup(self.db.close)
        self.task = Task(KEY, "hidden", ["A100"], 8000, 600, 12, 1000)
        self.db.save(self.task, "started", route=ROUTE)

    def ready(self):
        self.task.state = "ready"
        self.task.gpu = "A100"
        self.task.claim_by = self.now + 600
        self.db.save(self.task, "allocated")

    def test_deliver_once_after_restart_without_publishing_private_values(self):
        self.ready()
        other = Store(self.home, False, clock=lambda: self.now)
        self.addCleanup(other.close)
        with patch.object(relay, "contact") as send:
            relay.deliver(other)
            relay.deliver(self.db)
            send.assert_called_once()
            target, text = send.call_args.args
            self.assertEqual(target, ROUTE)
            self.assertIn(KEY, text)
            self.assertIn("Claim deadline", text)
            task = self.db.task(KEY)
            self.assertEqual((task.state, task.return_status, task.claim_by), ("ready", "submitted", 1600))
            self.assertIsNone(self.db.db.execute("SELECT 1 FROM returns").fetchone())
            public = text + json.dumps(self.db.events()) + json.dumps(cli.snapshot(task, self.now))
            for private in ("hidden", THREAD, "/synthetic/socket"):
                self.assertNotIn(private, public)

    def test_unconfirmed_never_retries_or_changes_claim_deadline(self):
        self.ready()
        with patch.object(relay, "contact", side_effect=Fault("agent_unavailable")) as send:
            relay.deliver(self.db)
            relay.deliver(self.db)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.db.task(KEY).return_status, "unconfirmed")
        self.assertEqual(self.db.task(KEY).claim_by, 1600)

    def test_no_stale_push_at_exact_deadline(self):
        self.ready()
        self.now += 600
        with patch.object(relay, "contact") as send:
            relay.deliver(self.db)
        send.assert_not_called()
        self.assertEqual(self.db.task(KEY).return_status, "waiting")
        self.assertTrue(relay.receive(self.db, KEY, 0)[1])
        task = self.db.task(KEY)
        task.state = "protected"
        self.db.save(task, "activity_detected")
        with patch.object(relay, "contact") as notify:
            relay.deliver(self.db)
            relay.deliver(self.db)
        notify.assert_called_once()
        self.assertIn("protected", notify.call_args.args[1])

    def test_review_supersedes_an_unreserved_ready_after_login_failure(self):
        self.ready()
        self.now += 610
        task = self.db.task(KEY)
        task.state, task.error = "review", "account_changed"
        self.db.save(task, "account_changed")
        with patch.object(relay, "contact") as send:
            relay.deliver(self.db)
            relay.deliver(self.db)
        send.assert_called_once()
        self.assertIn("review", send.call_args.args[1])
        self.assertNotIn("Claim deadline", send.call_args.args[1])

    def test_busy_during_reservation_defers_without_repeating(self):
        self.ready()
        with patch.object(relay, "contact") as send:
            with self.db.writer():
                relay.deliver(self.db)
            send.assert_not_called()
            self.assertEqual(self.db.task(KEY).return_status, "queued")
            relay.deliver(self.db)
            send.assert_called_once()

    def test_claim_during_delivery_wins(self):
        self.ready()

        def claim(*_):
            with self.db.writer():
                Radar.claim(self.db, self.db.task(KEY))

        with patch.object(relay, "contact", side_effect=claim):
            relay.deliver(self.db)
        self.assertEqual(self.db.task(KEY).state, "claimed")
        self.assertEqual(self.db.task(KEY).return_status, "submitted")

    def test_no_delivery_after_claim(self):
        self.ready()
        Radar.claim(self.db, self.db.task(KEY))
        with patch.object(relay, "contact") as send:
            relay.deliver(self.db)
        send.assert_not_called()
        self.assertEqual(self.db.task(KEY).return_status, "stale")

    def test_receive_reads_one_job_without_clock_or_network_side_effects(self):
        self.assertTrue(relay.receive(self.db, KEY, 0)[1])
        self.assertEqual(self.db.task(KEY).revision, 1)
        self.ready()
        self.assertFalse(relay.receive(self.db, KEY, 0)[1])
        for key, seconds in ((KEY, -1), (KEY, 21601), ("", 0), ("other", 0)):
            with self.assertRaises(Fault):
                relay.receive(self.db, key, seconds)

    def test_routes_require_origin_and_never_guess_latest(self):
        for via, name in (("codex", "CODEX_THREAD_ID"), ("claude-cloud", "CLAUDE_CODE_SESSION_ID")):
            with patch.dict(os.environ, {name: "latest"}, clear=True):
                with self.assertRaisesRegex(Fault, "invalid_route"):
                    relay.route_for(via, False)
                self.assertEqual(relay.route_for(via, True), Route(via))
        self.assertEqual(relay.route_for("caller", False), Route("caller"))
        with patch.dict(os.environ, {"CODEX_THREAD_ID": THREAD}):
            with self.assertRaisesRegex(Fault, "agent_unavailable"):
                relay.route_for("codex", False)

    def test_claude_cloud_probe_and_notice_are_distinct(self):
        binary = self.home / "claude"
        binary.write_text("#!/bin/sh\nexit 1\n")
        binary.chmod(0o700)
        env = {"COLAB_RADAR_CLAUDE_SESSION_ID": CLOUD, "PATH": str(self.home), "GOOGLE_API_KEY": "secret"}
        with patch.dict(os.environ, env), patch.object(subprocess, "run") as run:
            target = relay.route_for("claude-cloud", False)
            run.return_value.stdout = b'{"loggedIn":true}'
            relay.contact(target)
            self.assertEqual(run.call_args.args[0][1:], ["auth", "status", "--json"])
            relay.contact(target, "synthetic")
            args = run.call_args
            self.assertEqual(args.args[0][1:], ["-p", "--cloud", CLOUD])
            self.assertEqual(args.kwargs["input"], b"synthetic")
            self.assertNotIn("GOOGLE_API_KEY", args.kwargs["env"])
            run.return_value.stdout = b'{"loggedIn":false}'
            with self.assertRaisesRegex(Fault, "agent_unavailable"):
                relay.contact(target)
            binary.chmod(0o777)
            with self.assertRaisesRegex(Fault, "agent_cli_unavailable"):
                relay.contact(target)

    def test_no_probe_or_task_before_live_consent(self):
        args = cli._parse(["wait", "--return-to", "codex", "--json"])
        with (
            patch.object(relay, "contact") as send,
            self.assertRaisesRegex(Fault, "live_confirmation_required"),
        ):
            cli._dispatch(args)
        send.assert_not_called()

    def test_cross_process_wait_for_same_local_job(self):
        def command(*args):
            return [sys.executable, "-B", ENTRY, *args, "--simulate", "--json"]

        def run(*args):
            return json.loads(subprocess.check_output(command(*args), timeout=15))

        initial = run("watch", "--tpu", "V5E1", "--scenario", "appears", "--return-to", "caller")
        key = initial["task_id"]
        self.assertEqual(initial["state"], "watching")
        with subprocess.Popen(command("receive", key, "--timeout", "10"), stdout=subprocess.PIPE) as proc:
            run("advance", "300")
            result = json.loads(proc.communicate(timeout=15)[0])
        self.assertEqual(result["task_id"], key)
        self.assertEqual(result["state"], "found")
        self.assertFalse(result["receive_timed_out"])
        self.assertEqual(result["return_status"], "available")
        self.assertEqual(result["attempts"], 0)


class CodexTests(unittest.TestCase):
    """A scripted WebSocket, independent of the optional library and user settings."""

    def use_socket(self, state="idle", read=THREAD, resume=THREAD):
        ws = Mock()
        self.sent = []
        responses = {
            "initialize": {},
            "thread/read": {"thread": {"id": read, "status": {"type": state}}},
            "thread/resume": {"thread": {"id": resume, "status": {"type": "idle"}}},
            "thread/turns/list": {"data": [{"id": "current", "status": "inProgress"}]},
            "turn/steer": {"turnId": "current"},
            "turn/start": {"turn": {"id": "new"}},
        }
        ws.send.side_effect = lambda data: self.sent.append(json.loads(data))

        def recv(**_):
            obj = self.sent[-1]
            return json.dumps({"id": obj["id"], "result": responses[obj["method"]]})

        ws.recv.side_effect = recv
        client = ModuleType("websockets.sync.client")
        client.unix_connect = Mock(return_value=nullcontext(ws))
        ctx = patch.dict(sys.modules, {"websockets.sync.client": client})
        ctx.start()
        self.addCleanup(ctx.stop)
        return responses

    def test_probe_never_starts_a_turn(self):
        self.use_socket()
        relay._codex(ROUTE, None)
        self.assertEqual([c["method"] for c in self.sent], ["initialize", "initialized", "thread/read"])

    def test_idle_thread_only(self):
        self.use_socket()
        relay._codex(ROUTE, "test")
        self.assertEqual(self.sent[-1]["method"], "turn/start")
        self.assertEqual(self.sent[-1]["params"]["threadId"], THREAD)

    def test_active_thread_requires_matching_turn(self):
        results = self.use_socket("active")
        relay._codex(ROUTE, "test")
        self.assertEqual(self.sent[-1]["method"], "turn/steer")
        self.assertEqual(self.sent[-1]["params"]["expectedTurnId"], "current")
        results["thread/turns/list"]["data"][0]["status"] = "completed"
        with self.assertRaises(Fault):
            relay._codex(ROUTE, "test")
        self.assertEqual(self.sent[-1]["method"], "thread/turns/list")

    def test_wrong_thread_at_either_stage_gets_no_message(self):
        for read, resume in (("other", THREAD), (THREAD, "other")):
            self.use_socket("notLoaded", read, resume)
            with self.assertRaises(Fault):
                relay._codex(ROUTE, "do not send")
            self.assertNotIn("do not send", str(self.sent))
