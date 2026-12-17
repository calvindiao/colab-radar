"""Read only what Google's installed CLI reports. No CLI tokens or session files."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from .domain import Fault, Inventory, Runtime, Spec

_EMPTY = "[colab] No active sessions found on server."
# The official CLI has no JSON option for sessions. Fail closed on format drift.
_SESSION = re.compile(
    r"\[[^\]\r\n]{1,128}\] (?P<endpoint>[A-Za-z0-9][A-Za-z0-9_.-]{0,191})"
    r" \| Hardware: (?P<hardware>[A-Z][A-Z0-9_-]{0,23})"
    r" \| Shape: (?P<shape>Standard|High-RAM) \| Variant: (?P<variant>GPU|TPU|DEFAULT|CPU)"
)


def executable(pinned: Optional[str] = None) -> Path:
    """launchd does not inherit a terminal's PATH. Never search the working directory."""
    if pinned is not None:
        candidate = Path(pinned)
    else:
        path = os.pathsep.join(
            [p for p in os.get_exec_path() if os.path.isabs(p) and Path(p).resolve() != Path.cwd()]
            + [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
        )
        candidate = Path(shutil.which("colab", path=path) or "")
    try:
        if not candidate.is_absolute() or candidate.name != "colab":
            raise Fault("cli_missing")
        resolved = candidate.resolve(strict=True)
        info = resolved.stat()
        if (
            resolved.name != "colab"
            or not stat.S_ISREG(info.st_mode)
            or info.st_uid not in (0, os.getuid())
            or info.st_mode & 0o022
            or not os.access(resolved, os.X_OK)
            or (pinned is not None and resolved != candidate)
        ):
            raise Fault("cli_untrusted")
        return resolved
    except (OSError, RuntimeError):
        raise Fault("cli_missing") from None


def parse_sessions(text: str) -> Inventory:
    lines = text.strip().splitlines()
    if lines == [_EMPTY]:
        return Inventory(0, ())
    if not lines:
        raise Fault("cli_output")
    gpus = []
    tpus = []
    seen = set()
    for line in lines:
        match = _SESSION.fullmatch(line)
        if not match or match["endpoint"] in seen:
            raise Fault("cli_output")
        seen.add(match["endpoint"])
        if match["variant"] in ("GPU", "TPU"):
            if match["hardware"] in ("CPU", "NONE"):
                raise Fault("cli_output")
            shape = "HIGHMEM" if match["shape"] == "High-RAM" else "STANDARD"
            devices = tpus if match["variant"] == "TPU" else gpus
            devices.append(Runtime(match["endpoint"], Spec(match["hardware"], shape, match["variant"])))
    return Inventory(len(seen), tuple(gpus), tuple(tpus))


class ColabCLI:
    """This reader intentionally has no method for allocation, execution, or deletion."""

    binding = "colab-cli"

    def __init__(self, pinned: Optional[str] = None, *, public_api: Optional[bool] = None):
        self.path = str(executable(pinned))
        # Persist an explicit terminal preference across launchd ticks. Otherwise
        # leave backend selection entirely to the installed CLI and its settings.
        self.public_api = public_api
        if pinned is None and os.environ.get("COLAB_CLI_PUBLIC_API"):
            value = os.environ["COLAB_CLI_PUBLIC_API"].strip().lower()
            if value in ("1", "true", "yes", "on", "y", "t"):
                self.public_api = True
            elif value in ("0", "false", "no", "off", "n", "f"):
                self.public_api = False
            else:
                raise Fault("cli_preference")

    def inventory(self) -> Inventory:
        # An empty, private --config prevents sessions from pruning or refreshing
        # entries in the training client's session store. Authentication stays in colab.
        env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG") if k in os.environ}
        env.update(
            PATH=os.defpath,
            NO_COLOR="1",
            COLUMNS="512",
            PYTHONSAFEPATH="1",
            COLAB_CLI_ASSIGN_RETRIES="0",
            COLAB_CLI_REQUEST_TIMEOUT="20",
        )
        try:
            with tempfile.TemporaryDirectory(prefix="radar-") as tmp:
                directory = Path(tmp).resolve()
                command = [self.path, "--config", str(directory / "sessions.json")]
                if self.public_api is not None:
                    command.append("--public-api" if self.public_api else "--no-public-api")
                result = subprocess.run(
                    [*command, "sessions"],
                    cwd=directory,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=35,
                    check=False,
                    shell=False,
                )
        except subprocess.TimeoutExpired:
            raise Fault("cli_timeout") from None
        except OSError:
            raise Fault("cli_unavailable") from None

        # A login prompt, a traceback or an unexpected diagnostic is never evidence
        # of an empty account. Never reproduce any part of these strings to callers.
        if result.returncode or result.stderr.strip():
            message = (result.stderr + result.stdout).lower()
            if any(key in message for key in (b"authorization code", b"to authorize", b"oauth", b"login")):
                raise Fault("cli_login")
            if re.search(rb"\b429\b", message):
                raise Fault("rate_limit")
            if re.search(rb"\b(401|403|forbidden)\b|permission.denied", message):
                raise Fault("access_denied")
            raise Fault("cli_unavailable")
        try:
            return parse_sessions(result.stdout.decode("utf-8"))
        except UnicodeError:
            raise Fault("cli_output") from None
