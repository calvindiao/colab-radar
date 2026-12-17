"""Exercise the official sessions command contract without an account or a network."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from colab_radar.colab_cli import ColabCLI, executable, parse_sessions
from colab_radar.domain import Fault, Spec

GPU = "[?] assigned-a | Hardware: A100 | Shape: Standard | Variant: GPU"
HIGH = "[local-alias] assigned-b | Hardware: A100 | Shape: High-RAM | Variant: GPU"
CPU = "[?] assigned-c | Hardware: CPU | Shape: Standard | Variant: DEFAULT"
TPU = "[?] assigned-d | Hardware: V5E1 | Shape: Standard | Variant: TPU"
EMPTY = "[colab] No active sessions found on server."


class SessionsFormat(unittest.TestCase):
    def test_cli_standard_and_high_ram_and_non_gpu(self):
        inv = parse_sessions("\n".join((GPU, HIGH, CPU, TPU)) + "\n")
        self.assertEqual(inv.total, 4)
        self.assertEqual([r.spec for r in inv.gpus], [Spec("A100"), Spec("A100", "HIGHMEM")])
        self.assertIsNone(inv.match(["T4"]))
        self.assertIsNone(inv.match(["L4"], inv.gpus[0].ref))
        self.assertEqual(inv.match(["A100"], inv.gpus[1].ref).name, "assigned-b")
        with self.assertRaisesRegex(Fault, "multiple_matches"):
            inv.match(["A100"])

    def test_empty_signal_must_be_exact(self):
        self.assertEqual(parse_sessions(EMPTY + "\n").total, 0)
        for bad in (
            "",
            "unknown",
            GPU + "\n" + EMPTY,
            EMPTY + "\n" + GPU,
            GPU + "\n" + GPU,
            GPU.replace("assigned-a", "https://example.invalid/secret"),
            GPU.replace("A100", "NONE"),
            GPU.replace("Standard", "Unknown"),
            GPU.replace("A100", "A100\nprivate"),
            GPU + " | extra",
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(Fault, "cli_output"):
                parse_sessions(bad)


class CLIIsolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cli = self.root / "bin/colab"
        self.cli.parent.mkdir()
        self.cli.write_text("#!/bin/sh\nexit 1\n")
        self.cli.chmod(0o700)
        env = patch.dict(
            os.environ,
            {
                "HOME": str(self.root),
                "PATH": str(self.cli.parent),
                "UNRELATED": "private",
                "COLAB_CLI_PUBLIC_API": "",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def test_temporary_config_and_no_credentials_on_the_command_line(self):
        self.cli.write_text(
            "#!/bin/sh\nset -eu\n"
            'test "$#" = 3 && test "$1" = --config && test "$3" = sessions || exit 11\n'
            'test "$2" = "$PWD/sessions.json" && test ! -e "$2" || exit 12\n'
            'test "$COLAB_CLI_ASSIGN_RETRIES" = 0 && test -z "${UNRELATED-}" || exit 13\n'
            'test -z "${PYTHONPATH-}" || exit 14\n'
            "if read -r line; then exit 15; fi\n"
            'printf "%s" "$2" > "$HOME/config-path"\n'
            'printf "temporary" > "$2"\n'
            f"printf '%s\\n' '{GPU}'\n"
        )
        original = self.root / ".config/colab-cli/sessions.json"
        original.parent.mkdir(parents=True)
        original.write_text("untouched")
        reader = ColabCLI()
        self.assertEqual(reader.inventory().gpus[0].spec.gpu, "A100")
        config = Path((self.root / "config-path").read_text())
        self.assertFalse(config.parent.exists())
        self.assertEqual(original.read_text(), "untouched")
        self.assertFalse(hasattr(reader, "delete"))
        self.assertFalse(hasattr(reader, "create"))

    def test_strict_failure_classification(self):
        reader = ColabCLI()
        for rc, stdout, stderr, code in (
            (1, b"", b"authorization code: PRIVATE", "cli_login"),
            (0, EMPTY.encode(), b"oauth failure PRIVATE", "cli_login"),
            (0, GPU.encode(), b"unexpected PRIVATE", "cli_unavailable"),
            (1, b"", b"HTTP 429 PRIVATE", "rate_limit"),
            (1, b"", b"HTTP 403 PRIVATE", "access_denied"),
            (1, b"", b"PERMISSION_DENIED PRIVATE", "access_denied"),
            (1, b"", b"id=1234291 PRIVATE", "cli_unavailable"),
            (0, b"\xff", b"", "cli_output"),
            (0, b"unfamiliar PRIVATE", b"", "cli_output"),
        ):
            result = subprocess.CompletedProcess([], rc, stdout, stderr)
            with self.subTest(code=code), patch("subprocess.run", return_value=result) as run:
                with self.assertRaisesRegex(Fault, "^" + code + "$"):
                    reader.inventory()
                run.assert_called_once()

    def test_backend_preference_survives_launchd_and_is_never_retried_elsewhere(self):
        denied = subprocess.CompletedProcess([], 1, b"", b"403 Forbidden")
        for value, flag in (("true", "--public-api"), ("0", "--no-public-api")):
            with patch.dict(os.environ, {"COLAB_CLI_PUBLIC_API": value}):
                initial = ColabCLI()
            with patch("subprocess.run", return_value=denied) as run:
                with self.assertRaisesRegex(Fault, "access_denied"):
                    ColabCLI(initial.path, public_api=initial.public_api).inventory()
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0][-2:], [flag, "sessions"])
        with patch.dict(os.environ, {"COLAB_CLI_PUBLIC_API": "garbage"}):
            with self.assertRaisesRegex(Fault, "cli_preference"):
                ColabCLI()

    def test_timeout_and_missing_executable_are_not_an_empty_inventory(self):
        for err, code in (
            (subprocess.TimeoutExpired("private", 2), "cli_timeout"),
            (OSError("private"), "cli_unavailable"),
        ):
            with patch("subprocess.run", side_effect=err), self.assertRaisesRegex(Fault, code):
                ColabCLI().inventory()
        with self.assertRaisesRegex(Fault, "cli_missing"):
            executable("colab")
        self.cli.chmod(0o777)
        with self.assertRaisesRegex(Fault, "cli_untrusted"):
            executable()

    def test_resolved_path_survives_launchd_path_change(self):
        resolved = executable()
        with patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            self.assertEqual(executable(str(resolved)), resolved)
        second = self.root / "other" / "colab"
        second.parent.mkdir()
        self.cli.rename(second)
        self.cli.symlink_to(second)
        with self.assertRaisesRegex(Fault, "cli_untrusted"):
            executable(str(resolved))
