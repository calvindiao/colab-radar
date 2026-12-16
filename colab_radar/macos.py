"""macOS notifications and explicitly managed per-user launchd service."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LABEL = "dev.colab-radar.worker"
TICK_ARGS = ("-m", "colab_radar", "_tick")
OSASCRIPT = "/usr/bin/osascript"
LAUNCHCTL = "/bin/launchctl"
_NOTIFY_SCRIPT = "on run argv\ndisplay notification (item 3 of argv) with title (item 2 of argv)\nend run"


def _run(argv, timeout):
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        check=False,
        shell=False,
        close_fds=True,
    ).returncode


def _clean(value: str, limit: int) -> str:
    text = "".join(" " if c in "\r\n\t" else c for c in value if c.isprintable() or c in "\r\n\t").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def notify(title: str, body: str) -> bool:
    """An exit code of zero confirms submission only, never delivery."""
    try:
        if sys.platform != "darwin" or not os.access(OSASCRIPT, os.X_OK):
            return False
        if not isinstance(title, str) or not isinstance(body, str):
            return False
        # A fixed non-option argument precedes both values. No text interpolation.
        argv = [
            OSASCRIPT,
            "-e",
            _NOTIFY_SCRIPT,
            "colab-radar",
            _clean(title, 200) or "Colab Radar",
            _clean(body, 1000),
        ]
        return _run(argv, 10) == 0
    except Exception:
        return False


def _plist_path():
    return Path.home() / "Library" / "LaunchAgents" / (LABEL + ".plist")


def _supported():
    return sys.platform == "darwin" and os.geteuid() != 0 and os.access(LAUNCHCTL, os.X_OK)


def _domain():
    return f"gui/{os.getuid()}"


def _service():
    return f"{_domain()}/{LABEL}"


def _desired_plist():
    if not sys.executable or not os.access(sys.executable, os.X_OK):
        raise RuntimeError("Missing Python interpreter")
    root = Path(__file__).resolve().parent.parent
    return {
        "Label": LABEL,
        # Preserve the virtualenv path, even when Python itself is a symlink.
        "ProgramArguments": [os.path.abspath(sys.executable), *TICK_ARGS],
        "WorkingDirectory": str(root),
        "RunAtLoad": True,
        "StartInterval": 60,
    }


def _existing(path):
    """Unrecognized files, malformed plists and symlinks cannot be managed."""
    if path.is_symlink() or path.parent.is_symlink():
        raise RuntimeError("LaunchAgent conflict")
    if not path.exists():
        return None
    try:
        if not path.is_file() or path.stat().st_uid != os.getuid():
            raise ValueError
        raw = path.read_bytes()
        data = plistlib.loads(raw)
        args = data["ProgramArguments"]
        if not (
            data["Label"] == LABEL
            and isinstance(args, list)
            and len(args) == 4
            and os.path.isabs(args[0])
            and tuple(args[1:]) == TICK_ARGS
            and set(data) == {"Label", "ProgramArguments", "WorkingDirectory", "RunAtLoad", "StartInterval"}
        ):
            raise ValueError
        return raw
    except Exception:
        raise RuntimeError("LaunchAgent conflict") from None


def _atomic_write(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix="." + LABEL, delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _launchctl(*args):
    try:
        return _run([LAUNCHCTL, *args], 15)
    except (OSError, subprocess.SubprocessError):
        return -1


def _loaded():
    result = _launchctl("print", _service())
    if result < 0:
        raise RuntimeError("Could not query launchd")
    return result == 0


def agent_status():
    status = dict(supported=False, installed=False, loaded=False, conflict=False, current=False)
    try:
        if not _supported():
            return status
        status["supported"] = True
        raw = _existing(_plist_path())
        status["installed"] = raw is not None
        status["loaded"] = _loaded()
        status["conflict"] = status["loaded"] and not raw
        status["current"] = bool(raw and plistlib.loads(raw) == _desired_plist())
    except Exception:
        status["conflict"] = True
    return status


def _bootout():
    if _launchctl("bootout", _service()) != 0:
        raise RuntimeError("Could not stop the LaunchAgent")
    for _ in range(10):
        if not _loaded():
            return
        time.sleep(0.2)
    raise RuntimeError("LaunchAgent is still running")


def _bootstrap(path):
    for attempt in range(3):
        if _launchctl("bootstrap", _domain(), str(path)) == 0 and _loaded():
            return
        if attempt < 2:
            time.sleep(0.5)
    raise RuntimeError("Could not load the LaunchAgent")


def _configure(install):
    if not _supported():
        raise RuntimeError("A non-root macOS user is required")
    path = _plist_path()
    old, loaded = _existing(path), _loaded()
    if old is None and loaded:
        raise RuntimeError("Unowned launchd service")
    desired = _desired_plist() if install else None
    if old is None and not install:
        return
    if install and old and plistlib.loads(old) == desired and loaded:
        return
    if loaded:
        _bootout()
    try:
        if install:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _atomic_write(path, plistlib.dumps(desired))
            _bootstrap(path)
        else:
            path.unlink()
    except Exception:
        # Roll back our own file and prior loaded state, without masking the error.
        try:
            if old is None:
                if path.exists() and plistlib.loads(_existing(path)) == desired:
                    path.unlink()
            else:
                if not path.exists() or path.read_bytes() != old:
                    _atomic_write(path, old)
                if loaded:
                    _bootstrap(path)
        except Exception:
            pass
        raise RuntimeError("LaunchAgent change failed. Check agent status.") from None


def install_agent():
    _configure(True)


def uninstall_agent():
    _configure(False)


def wake_agent():
    """Best effort. No -k: a worker already running must never be killed."""
    if _supported():
        _launchctl("kickstart", _service())
