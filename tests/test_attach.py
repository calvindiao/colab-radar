"""Exercise a browser GPU handoff without Google, a real CLI, files from HOME or a live kernel."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from colab_radar import _web_client as client
from colab_radar import attach, cli
from colab_radar.domain import Runtime, Spec
from colab_radar.store import Store, data_root

ENDPOINT = "synthetic-browser-assignment"
REF = Runtime(ENDPOINT, Spec("A100")).ref
BOUND = {"kernel": "private-kernel", "session": "private-session", "memory": 40536}


class AgentFlow(unittest.TestCase):
    def use(self, obj):
        self.addCleanup(obj.stop)
        return obj.start()

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home = Path(root.name).resolve()
        self.use(
            patch.dict(
                os.environ,
                {"HOME": str(self.home), "CODEX_THREAD_ID": "private-caller", "CLAUDE_CODE_SESSION_ID": ""},
            )
        )
        self.use(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.use(patch.object(cli.macos, "notify", return_value=True))
        self.use(patch.object(cli.auth, "GoogleSession", side_effect=AssertionError("unexpected API")))
        self.invoke_client = self.use(patch.object(attach, "call_client", return_value=BOUND))
        inv = SimpleNamespace(
            path="/fake/colab",
            binding="colab-cli",
            inventory=Mock(return_value=cli.observe.Inventory(1, (Runtime(ENDPOINT, Spec("A100")),))),
        )
        self.use(patch.object(cli, "ColabCLI", return_value=inv))
        self.key = self.run_cli("watch", "--once")["task_id"]

    def run_cli(self, *args, error=None):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main([*map(str, args), "--json"])
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(rc, 2 if error else 0, out.getvalue())
        for secret in (ENDPOINT, "private-", "/fake", str(self.home)):
            self.assertNotIn(secret, out.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data.get("error_code"), error)
        return data

    def test_version_check_is_local_and_cannot_consent_or_change_state(self):
        before = self.run_cli("status", self.key)
        row = self.run_cli("attach", self.key, "--check")
        self.assertEqual(row["operation"], "check")
        self.assertFalse(row["agent_attached"])
        self.assertEqual(self.invoke_client.call_args[0][1], "check")
        self.run_cli("attach", self.key, "--check", "--yes", error="invalid_args")
        self.assertEqual(self.run_cli("status", self.key), before)
        self.invoke_client.assert_called_once()

    def test_agent_steps_cannot_claim_or_release_and_no_remote_detach(self):
        self.run_cli("attach", self.key, error="attach_consent")
        self.invoke_client.assert_not_called()
        data = self.run_cli("attach", self.key, "--yes")
        self.assertTrue(data["external"] and data["agent_attached"])
        self.assertFalse(data["creates_runtime"] or data["releases_runtime"])
        self.assertEqual((data["state"], data["client_memory_mib"]), ("connected", 40536))
        self.run_cli("watch", "--once", error="already_running")
        self.run_cli("attach", self.key, "--yes", error="attach_source")
        for name in ("release", "claim", "resolve"):
            self.run_cli(
                name,
                self.key,
                *(["--confirmed-gone"] if name == "resolve" else []),
                error="external_runtime",
            )
        self.assertEqual(self.run_cli("status")["task_id"], self.key)
        self.assertTrue(self.run_cli("receive", self.key, "--timeout", "0")["agent_attached"])
        self.assertEqual(self.run_cli("detach", self.key)["state"], "closed")
        self.invoke_client.assert_called_once()
        self.run_cli("exec", self.key, "--file", "train.py", "--yes", error="not_attached")
        self.run_cli("watch", "--once")
        self.run_cli("events")

    def test_can_neither_bypass_active_job_nor_attach_reported_client(self):
        other = self.run_cli("watch", "--simulate", "--once")["task_id"]
        self.run_cli("attach", other, "--yes", error="task_not_found")
        with closing(Store(data_root(), False)) as db, db.writer():
            task = db.task(self.key)
            task.task_id = "1111111111"
            task.revision = 0
            task.state = "creating"
            db.save(task, "test")
        self.run_cli("attach", self.key, "--yes", error="already_running")
        self.invoke_client.assert_not_called()

    def test_probe_failure_never_records_a_link(self):
        self.invoke_client.side_effect = cli.Fault("gpu_unverified")
        self.run_cli("attach", self.key, "--yes", error="gpu_unverified")
        self.assertEqual(self.run_cli("status")["state"], "found")
        self.run_cli("upload", self.key, "input", "/content/input", "--yes", error="not_attached")
        self.invoke_client.assert_called_once()

    def test_owner_and_concurrency(self):
        self.run_cli("attach", self.key, "--yes")
        with patch.dict(os.environ, {"CODEX_THREAD_ID": "other"}):
            self.run_cli("exec", self.key, "--file", "x.py", "--yes", error="different_agent")
        with closing(Store(data_root(), False)) as db, db.lock("agent.lock"):
            self.run_cli("detach", self.key, error="busy")
            self.run_cli("exec", self.key, "--file", "x.py", "--yes", error="busy")
        self.invoke_client.assert_called_once()

    def test_unknown_script_preserves_the_link_without_replay(self):
        self.run_cli("attach", self.key, "--yes")
        src = self.home / "tiny.py"
        src.write_text("print(42)")

        def timeout(*args, **kwargs):
            self.assertEqual(self.run_cli("status", self.key)["agent_result"], "pending")
            with closing(Store(data_root(), False)) as db, db.writer():
                self.assertEqual(db.current().task_id, self.key)
            raise cli.Fault("operation_unknown")

        self.invoke_client.side_effect = timeout
        self.run_cli("exec", self.key, "--file", src, "--yes", error="operation_unknown")
        result = self.run_cli("status", self.key)
        self.assertEqual((result["agent_operation"], result["agent_result"]), ("exec", "unknown"))
        self.assertTrue(result["agent_attached"])
        self.assertEqual(self.invoke_client.call_count, 2)
        self.run_cli("detach", self.key)
        self.assertEqual(self.invoke_client.call_count, 2)

    def test_local_files_are_explicit_private_and_do_not_replace_output(self):
        self.run_cli("attach", self.key, "--yes")
        src = self.home / "train.py"
        src.write_text("print(41)")
        dst = self.home / "download.txt"
        self.run_cli("exec", self.key, "--file", src, error="attach_consent")
        self.run_cli("exec", self.key, "--file", src, "--timeout", "0", "--yes", error="invalid_file")
        self.run_cli("upload", self.key, src, "/content/../escape", "--yes", error="invalid_file")
        self.run_cli("upload", self.key, src, "/content/train.py", "--yes")
        result = self.run_cli("exec", self.key, "--file", src, "--yes")
        self.assertEqual(result["agent_result"], "completed")
        self.assertEqual(self.invoke_client.call_args[0][0].agent_kernel, BOUND["kernel"])
        self.invoke_client.side_effect = lambda _, op, t, file, remote: file.write_bytes(b"result")
        self.run_cli("download", self.key, "/content/result", dst, "--yes")
        self.assertEqual(dst.stat().st_mode & 0o777, 0o600)
        self.run_cli("download", self.key, "/content/result", dst, "--yes", error="invalid_file")
        self.assertEqual(dst.read_bytes(), b"result")

    def test_simulation_is_offline_and_separate(self):
        for target in (["--tpu", "V5E1"], ["--source", "api"]):
            key = self.run_cli("watch", "--simulate", "--once", *target)["task_id"]
            self.run_cli("attach", key, "--simulate", error="attach_source")
        key = self.run_cli("watch", "--simulate", "--once")["task_id"]
        self.assertTrue(self.run_cli("attach", key, "--simulate")["agent_attached"])
        self.run_cli("exec", key, "--simulate", "--file", "unused.py", error="simulation_no_io")
        self.run_cli("detach", key, "--simulate")
        self.invoke_client.assert_not_called()

    def test_simulated_selection_required(self):
        args = ["--scenario", "all", "--simulate", "--once"]
        key = self.run_cli("watch", *args)["task_id"]
        self.run_cli("attach", key, "--simulate", error="multiple_matches")
        ref = self.run_cli("discover", "--scenario", "all", "--simulate")["gpus"][0]["ref"]
        key = self.run_cli("watch", *args, "--ref", ref)["task_id"]
        self.run_cli("attach", key, "--simulate")
        self.invoke_client.assert_not_called()


class AdapterContracts(unittest.TestCase):
    def test_requires_one_correct_gpu(self):
        for card, device in [
            ("A100", "NVIDIA A100-SXM4-40GB"),
            ("L4", "NVIDIA L4"),
            ("T4", "Tesla T4"),
            ("G4", "NVIDIA RTX PRO 6000 Blackwell Server Edition"),
            ("H100", "NVIDIA H100 80GB HBM3"),
        ]:
            self.assertEqual(client.memory([{"name": "stdout", "text": device + ", 40536\n"}], card), 40536)
        for output in ["L4, 40536", "A100, 0", "A100, 40 GiB", "A100, 40536\nT4, 16384", "A1000, 40536"]:
            with self.assertRaisesRegex(client.Refused, "gpu_unverified"):
                client.memory([{"name": "stdout", "text": output}], "A100")

    def test_exact_runtime_variant_shape_and_default_session_conflicts(self):
        match = {"ref": REF, "shape": "STANDARD", "gpu": "A100", "selected": False}

        def row(end=ENDPOINT, shape="STANDARD", gpu="A100", kind="GPU"):
            return SimpleNamespace(
                endpoint=end,
                machine_shape=SimpleNamespace(name=shape),
                variant=SimpleNamespace(name=kind),
                accelerator=SimpleNamespace(name=gpu),
            )

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": tmp}):
            for rows in (
                [],
                [row("changed")],
                [row(shape="HIGH_RAM")],
                [row(kind="TPU")],
                [row(gpu="L4")],
                [row(), row()],
            ):
                with self.assertRaisesRegex(client.Refused, "runtime_changed"):
                    client.select(rows, match)
            with self.assertRaisesRegex(client.Refused, "multiple_matches"):
                client.select([row(), row("second")], match)
            self.assertEqual(
                client.select([row(), row("second")], dict(match, selected=True)).endpoint, ENDPOINT
            )
            path = Path(tmp) / ".config/colab-cli/sessions.json"
            path.parent.mkdir(parents=True)
            for body in ("malformed", json.dumps({"other": {"endpoint": ENDPOINT}})):
                path.write_text(body)
                with self.assertRaisesRegex(client.Refused, "session_conflict"):
                    client.select([row()], match)
                self.assertEqual(path.read_text(), body)

    def test_fails_closed_on_private_output_and_timeouts(self):
        task = SimpleNamespace(
            cli_path="/fake/colab",
            task_id="aaaaaaaaaa",
            external_ref=REF,
            filter_ref=None,
            gpu="A100",
            shape="STANDARD",
            cli_public_api=False,
            agent_kernel=None,
            agent_session=None,
        )
        with (
            patch.object(attach, "interpreter", return_value="/fake/python"),
            patch("subprocess.run") as run,
        ):
            for text in (b"private-secret", b'{"error":"private-secret"}', b'{"ok":true}', b"[]"):
                run.return_value = subprocess.CompletedProcess([], 0, text)
                with self.assertRaisesRegex(cli.Fault, "operation_unknown|gpu_unverified"):
                    attach.call_client(task, "attach", 30)
            run.side_effect = subprocess.TimeoutExpired([], 1, stderr=b"private-secret")
            with self.assertRaisesRegex(cli.Fault, "operation_unknown"):
                attach.call_client(task, "attach", 30)
            self.assertNotIn("PYTHONPATH", run.call_args.kwargs["env"])
            self.assertIn("-I", run.call_args.args[0])


class ClientIntegration(unittest.TestCase):
    """Check the isolated client boundary with synthetic Google SDK modules."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.info = SimpleNamespace(
            token="private-token",
            url="https://mock.invalid",
            token_expires_in_seconds=3000,
            expires_at=lambda: None,
        )
        item = SimpleNamespace(
            endpoint=ENDPOINT,
            machine_shape=SimpleNamespace(name="STANDARD"),
            variant=SimpleNamespace(name="GPU"),
            accelerator=SimpleNamespace(name="A100"),
            runtime_proxy_info=self.info,
        )
        self.listing = Mock(return_value=[item])
        self.runtime = Mock()
        self.vm = self.runtime.return_value
        self.vm.kernel_id = self.vm.kernel_client.id = BOUND["kernel"]
        self.vm.session_id = BOUND["session"]
        self.vm.execute_code.return_value = [dict(name="stdout", text="NVIDIA A100-SXM4-40GB, 40536")]
        self.files = Mock()
        self.request = dict(
            task="1234567890",
            ref=REF,
            gpu="A100",
            shape="STANDARD",
            kernel=None,
            session=None,
            selected=False,
            public_api=False,
            op="attach",
            timeout=30,
        )
        fake = {
            "colab_cli": SimpleNamespace(),
            "colab_cli.common": SimpleNamespace(
                State=lambda: SimpleNamespace(client=SimpleNamespace(list_assignments=self.listing))
            ),
            "colab_cli.contents": SimpleNamespace(ContentsClient=self.files),
            "colab_cli.runtime": SimpleNamespace(ColabRuntime=self.runtime),
            "colab_cli.state": SimpleNamespace(SessionState=SimpleNamespace),
        }
        for ctx in (
            patch.dict("sys.modules", fake),
            patch.dict(os.environ, {"HOME": folder.name}),
            patch.object(client, "version", return_value="0.8.1"),
        ):
            self.addCleanup(ctx.stop)
            ctx.start()

    def test_assignment_is_reloaded_before_each_action(self):
        self.assertEqual(client.invoke(self.request), BOUND)
        self.vm.stop.assert_called_once_with(shutdown_kernel=False)
        self.assertIn("nvidia-smi", self.vm.execute_code.call_args[0][0])
        self.info.token = "other-private-token"
        self.request.update(op="exec", kernel=BOUND["kernel"], session=BOUND["session"])
        src = self.root / "tiny.py"
        src.write_text("print(42)")
        log = self.root / "result"
        self.vm.execute_code.return_value = [dict(output_type="stream", text="42\nother-private-token")]
        self.assertEqual(client.invoke(dict(self.request, local=str(src), output=str(log))), {"ok": True})
        self.assertEqual(log.read_text(), "42\n[redacted]")
        self.runtime.assert_called_with(
            self.info.url, self.info.token, kernel_id=BOUND["kernel"], session_id=BOUND["session"]
        )
        self.listing.return_value = []
        with self.assertRaisesRegex(client.Refused, "runtime_changed"):
            client.invoke(dict(self.request, op="upload"))
        self.files.assert_not_called()
        self.assertEqual(self.listing.call_count, 3)

    def test_local_check_does_not_create_a_client(self):
        with patch.dict("sys.modules", {"colab_cli.common": None}):
            self.assertEqual(client.invoke({"op": "check"}), {"ok": True})
            with (
                patch.object(client, "version", return_value="0.8.0"),
                self.assertRaisesRegex(client.Refused, "attach_version"),
            ):
                client.invoke({"op": "check"})
        self.listing.assert_not_called()
        self.runtime.assert_not_called()

    def test_unsupported_version_stops_before_auth(self):
        with (
            patch.object(client, "version", return_value="42.0"),
            self.assertRaisesRegex(client.Refused, "attach_version"),
        ):
            client.invoke(self.request)
        self.listing.assert_not_called()

    def test_kernel_mismatch_does_not_run_script(self):
        with self.assertRaisesRegex(client.Refused, "runtime_changed"):
            client.invoke(dict(self.request, op="exec", kernel="another", session="another"))
        self.vm.execute_code.assert_not_called()
        self.vm.stop.assert_called_once_with(shutdown_kernel=False)

    def test_no_replace_when_remote_file_exists(self):
        req = dict(self.request, op="upload", kernel="a", session="s", remote="content/data", local="file")
        with self.assertRaisesRegex(client.Refused, "remote_exists"):
            client.invoke(req)
        self.files.return_value.upload.assert_not_called()
        self.files.return_value._request.side_effect = FileNotFoundError()
        client.invoke(req)
        self.files.return_value.upload.assert_called_once_with("file", "content/data")

    def test_error_output_and_no_automatic_retry(self):
        src = self.root / "tiny.py"
        src.write_text("raise ValueError()")
        log = self.root / "result"
        self.vm.execute_code.return_value = [
            dict(output_type="stream", text="before error"),
            dict(output_type="error", ename="ValueError", evalue="private-secret"),
        ]

        def invoke_local(command, **kwargs):
            try:
                response = client.invoke(json.loads(kwargs["input"]))
            except client.Refused as exc:
                response = {"error": str(exc)}
            return subprocess.CompletedProcess(command, 0, json.dumps(response).encode())

        task = SimpleNamespace(
            cli_path="/fake/colab",
            task_id="aaaaaaaaaa",
            external_ref=REF,
            filter_ref=None,
            gpu="A100",
            shape="STANDARD",
            cli_public_api=False,
            agent_kernel=BOUND["kernel"],
            agent_session=BOUND["session"],
        )
        with (
            patch.object(attach, "interpreter", return_value="/fake/python"),
            patch("subprocess.run", side_effect=invoke_local),
        ):
            with self.assertRaisesRegex(cli.Fault, "script_failed"):
                with attach.new_file(log) as out:
                    attach.call_client(task, "exec", 30, src, output=out)
        self.assertEqual(log.read_text(), "before error")
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.vm.execute_code.assert_called_once()
