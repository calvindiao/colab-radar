"""All Apple subprocesses are intercepted here, including on a real Mac."""

import os
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from colab_radar import macos


class MacTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "LaunchAgents" / (macos.LABEL + ".plist")
        self.mock(macos, "_plist_path", return_value=self.path)
        self.mock(macos.sys, "platform", new="darwin")
        self.mock(macos.os, "geteuid", return_value=501)
        self.mock(macos.os, "access", return_value=True)
        self.mock(macos.time, "sleep")
        self.spawn = self.mock(subprocess, "run", side_effect=AssertionError("Unexpected process"))
        self.run = self.mock(macos, "_run", return_value=0)

    def mock(self, obj, name, **options):
        p = patch.object(obj, name, **options)
        self.addCleanup(p.stop)
        return p.start()


class NotifyTests(MacTestCase):
    def test_argv_not_interpolated(self):
        message = 'Test "quoted" & $(unused)'
        self.assertTrue(macos.notify("Test", message))
        argv = self.run.call_args.args[0]
        self.assertEqual(argv[3:], ["colab-radar", "Test", message])
        self.assertNotIn(message, argv[2])

    def test_leading_dash(self):
        macos.notify("-e", "-l JavaScript")
        self.assertEqual(self.run.call_args.args[0][3:], ["colab-radar", "-e", "-l JavaScript"])

    def test_control_characters(self):
        macos.notify("abc\x00", "a\tb\x7f")
        self.assertEqual(self.run.call_args.args[0][-2:], ["abc", "a b"])

    def test_truncation(self):
        macos.notify("a" * 300, "b" * 1200)
        self.assertEqual([len(a) for a in self.run.call_args.args[0][-2:]], [200, 1000])

    def test_default_title(self):
        macos.notify("", "text")
        self.assertEqual(self.run.call_args.args[0][-2], "Colab Radar")

    def test_nonzero_exit(self):
        self.run.return_value = 1
        self.assertFalse(macos.notify("a", "b"))

    def test_timeout(self):
        self.run.side_effect = subprocess.TimeoutExpired("synthetic", 1)
        self.assertFalse(macos.notify("a", "b"))

    def test_os_error(self):
        self.run.side_effect = OSError("fake")
        self.assertFalse(macos.notify("a", "b"))

    def test_not_macos(self):
        with patch.object(macos.sys, "platform", "linux"):
            self.assertFalse(macos.notify("a", "b"))
            self.run.assert_not_called()

    def test_missing_osascript(self):
        with patch.object(macos.os, "access", return_value=False):
            self.assertFalse(macos.notify("a", "b"))

    def test_invalid_input(self):
        self.assertFalse(macos.notify(None, False))
        self.run.assert_not_called()


class SubprocessTests(unittest.TestCase):
    def test_no_shell_or_captured_output(self):
        with patch.object(subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(macos._run(["test"], 10), 0)
            opts = run.call_args.kwargs
            self.assertFalse(opts["shell"])
            self.assertEqual(opts["timeout"], 10)
            for stream in ("stdin", "stdout", "stderr"):
                self.assertEqual(opts[stream], subprocess.DEVNULL)


class AgentTests(MacTestCase):
    def setUp(self):
        super().setUp()
        self.loaded = False
        self.fail = 0
        self.stop_ok = True
        self.actions = []

        def fake(argv, timeout):
            self.assertEqual(argv[0], macos.LAUNCHCTL)
            self.assertEqual(timeout, 15)
            name = argv[1]
            if name == "print":
                return 0 if self.loaded else 113
            self.actions.append(name)
            if name == "bootout":
                if not self.stop_ok:
                    return 1
                self.loaded = False
                return 0
            self.assertEqual(name, "bootstrap")
            self.assertEqual(argv[-1], str(self.path))
            if self.fail:
                self.fail -= 1
                return 1
            self.loaded = True
            return 0

        self.run.side_effect = fake

    def write(self, data):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_bytes(plistlib.dumps(data))

    def old(self):
        self.write(dict(macos._desired_plist(), WorkingDirectory="/example/previous"))
        self.loaded = True
        return self.path.read_bytes()

    def test_platform(self):
        with patch.object(macos.sys, "platform", "linux"):
            self.assertFalse(macos.agent_status()["supported"])
            with self.assertRaises(RuntimeError):
                macos.install_agent()
            with self.assertRaises(RuntimeError):
                macos.uninstall_agent()

    def test_root_refused(self):
        with patch.object(macos.os, "geteuid", return_value=0):
            self.assertFalse(macos.agent_status()["supported"])
            with self.assertRaises(RuntimeError):
                macos.install_agent()

    def test_not_installed(self):
        self.assertEqual(
            macos.agent_status(),
            dict(supported=True, installed=False, loaded=False, conflict=False, current=False),
        )

    def test_installed_loaded(self):
        macos.install_agent()
        s = macos.agent_status()
        self.assertTrue(s["installed"] and s["loaded"] and s["current"])

    def test_foreign_conflict(self):
        self.write({"Label": "other"})
        self.assertTrue(macos.agent_status()["conflict"])

    def test_query_error_safe(self):
        self.run.side_effect = OSError()
        self.assertFalse(macos.agent_status()["loaded"])
        self.assertTrue(macos.agent_status()["conflict"])

    def test_fresh_install(self):
        macos.install_agent()
        data = plistlib.loads(self.path.read_bytes())
        self.assertEqual(data["ProgramArguments"][1:], ["-m", "colab_radar", "_tick"])
        self.assertTrue(os.path.isabs(data["ProgramArguments"][0]))
        self.assertTrue(data["RunAtLoad"])
        self.assertEqual(data["StartInterval"], 60)
        self.assertNotIn("KeepAlive", data)
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        self.assertEqual(self.actions, ["bootstrap"])

    def test_idempotent_install(self):
        macos.install_agent()
        mtime = self.path.stat().st_mtime_ns
        macos.install_agent()
        self.assertEqual(self.actions, ["bootstrap"])
        self.assertEqual(mtime, self.path.stat().st_mtime_ns)

    def test_reload_unloaded(self):
        self.write(macos._desired_plist())
        macos.install_agent()
        self.assertEqual(self.actions, ["bootstrap"])

    def test_replace_old(self):
        old = self.old()
        macos.install_agent()
        self.assertEqual(self.actions, ["bootout", "bootstrap"])
        self.assertNotEqual(old, self.path.read_bytes())
        self.assertTrue(macos.agent_status()["current"])

    def test_same_label_foreign_executable(self):
        self.write(dict(macos._desired_plist(), ProgramArguments=["/other"]))
        before = self.path.read_bytes()
        for op in (macos.install_agent, macos.uninstall_agent):
            with self.assertRaises(RuntimeError):
                op()
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(self.actions, [])

    def test_different_label(self):
        self.write(dict(macos._desired_plist(), Label="foreign"))
        with self.assertRaises(RuntimeError):
            macos.install_agent()

    def test_extra_command_denied(self):
        self.write(dict(macos._desired_plist(), Program="/other"))
        with self.assertRaises(RuntimeError):
            macos.uninstall_agent()

    def test_garbage_file(self):
        self.path.parent.mkdir()
        self.path.write_text("not a plist")
        with self.assertRaises(RuntimeError):
            macos.install_agent()
        self.assertEqual(self.path.read_text(), "not a plist")

    def test_symlink_denied(self):
        self.path.parent.mkdir()
        self.path.symlink_to(self.path.with_name("target"))
        with self.assertRaises(RuntimeError):
            macos.install_agent()
        self.assertTrue(self.path.is_symlink())

    def test_fresh_install_failed_rollback(self):
        self.fail = 3
        with self.assertRaises(RuntimeError):
            macos.install_agent()
        self.assertFalse(self.path.exists())
        self.assertFalse(self.loaded)

    def test_update_failed_rollback(self):
        old = self.old()
        self.fail = 3
        with self.assertRaises(RuntimeError):
            macos.install_agent()
        self.assertEqual(old, self.path.read_bytes())
        self.assertTrue(self.loaded)

    def test_bootout_failure_preserves_file(self):
        old = self.old()
        self.stop_ok = False
        for op in (macos.install_agent, macos.uninstall_agent):
            with self.assertRaises(RuntimeError):
                op()
            self.assertEqual(old, self.path.read_bytes())

    def test_write_failure_safe(self):
        old = self.old()
        with patch.object(macos, "_atomic_write", side_effect=OSError(str(self.path))):
            with self.assertRaises(RuntimeError) as err:
                macos.install_agent()
        self.assertNotIn(str(self.path), str(err.exception))
        self.assertEqual(old, self.path.read_bytes())
        self.assertTrue(self.loaded)

    def test_missing_python(self):
        with patch.object(macos.sys, "executable", ""):
            with self.assertRaises(RuntimeError):
                macos.install_agent()

    def test_uninstall(self):
        macos.install_agent()
        macos.uninstall_agent()
        self.assertFalse(self.loaded)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.actions, ["bootstrap", "bootout"])

    def test_uninstall_idempotent(self):
        macos.uninstall_agent()
        macos.uninstall_agent()
        self.assertEqual(self.actions, [])

    def test_same_label_loaded_without_file_left_alone(self):
        self.loaded = True
        for op in (macos.install_agent, macos.uninstall_agent):
            with self.assertRaises(RuntimeError):
                op()
        self.assertEqual(self.actions, [])

    def test_unlink_failure_rollback(self):
        macos.install_agent()
        with patch.object(Path, "unlink", side_effect=OSError("test")):
            with self.assertRaises(RuntimeError):
                macos.uninstall_agent()
        self.assertTrue(self.loaded)
        self.assertTrue(self.path.exists())
