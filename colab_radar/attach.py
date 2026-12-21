"""Explicit, local agent access to an existing browser GPU. No VM lifecycle calls."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .colab_cli import executable
from .domain import Fault, Task
from .sim import Simulated

CLIENT_ERRORS = {
    "attach_version",
    "cli_login",
    "cli_unavailable",
    "gpu_unverified",
    "invalid_args",
    "multiple_matches",
    "operation_unknown",
    "remote_exists",
    "runtime_changed",
    "script_failed",
    "session_conflict",
}


def interpreter(pinned):
    # Only use the Python paired with the exact, trusted CLI used by watch.
    if not pinned:
        raise Fault("cli_missing")
    cli = executable(pinned)
    try:
        with cli.open("rb") as stream:
            line = stream.readline(4096).decode("utf-8").rstrip()
        python = Path(line[2:])
        if (
            not line.startswith("#!")
            or python.parent != cli.parent
            or not re.fullmatch(r"python(?:3(?:\.\d+)?)?", python.name)
        ):
            raise Fault("attach_version")
        info = python.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022:
            raise Fault("cli_untrusted")
        return python
    except (OSError, UnicodeError):
        raise Fault("attach_version") from None


def caller():
    # Prevent accidental cross-talk between local sessions, not an OS security boundary.
    for key in ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):
        if os.getenv(key):
            return hashlib.sha256((key + ":" + os.environ[key]).encode()).hexdigest()
    return "local"


def call_client(task: Task, op, timeout, local=None, remote=None, output=None):
    python = interpreter(task.cli_path)
    request = {
        "op": op,
        "task": task.task_id,
        "ref": task.external_ref,
        "selected": task.filter_ref == task.external_ref,
        "gpu": task.gpu,
        "shape": task.shape,
        "public_api": task.cli_public_api,
        "kernel": task.agent_kernel,
        "session": task.agent_session,
        "timeout": timeout,
        "local": str(local) if local else None,
        "remote": remote,
        "output": str(output) if output else None,
    }
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG") if k in os.environ}
    env.update(PATH=os.defpath, COLAB_CLI_ASSIGN_RETRIES="0", COLAB_CLI_REQUEST_TIMEOUT="20")
    try:
        with tempfile.TemporaryDirectory(prefix="radar-client-") as cwd:
            result = subprocess.run(
                [python, "-I", "-B", Path(__file__).with_name("_web_client.py")],
                cwd=cwd,
                env=env,
                input=json.dumps(request).encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=timeout + 40,
                check=True,
            )
        reply = json.loads(result.stdout)
        if not isinstance(reply, dict):
            raise ValueError
        if "error" in reply:
            code = reply["error"]
            raise Fault(code if isinstance(code, str) and code in CLIENT_ERRORS else "operation_unknown")
        if op == "attach":
            if (
                set(reply) != {"kernel", "session", "memory"}
                or type(reply["memory"]) is not int
                or not 0 < reply["memory"] <= 1048576
                or not all(
                    isinstance(reply[k], str) and re.fullmatch("[a-zA-Z0-9_-]{1,128}", reply[k])
                    for k in ("kernel", "session")
                )
            ):
                raise Fault("gpu_unverified")
            return reply
        if reply != {"ok": True}:
            raise ValueError
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        raise Fault("operation_unknown") from None


@contextmanager
def new_file(path):
    if not path:
        yield None
        return
    if not path.parent.is_dir() or path.exists() or path.is_symlink():
        raise Fault("invalid_file")
    # Publish only finished transfers, without a race that can overwrite a file.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        out = Path(tmp).absolute() / "result"
        try:
            yield out
        except Fault as exc:
            if exc.code == "script_failed" and out.is_file():
                out.chmod(0o600)
                os.link(out, path)
            raise
        out.chmod(0o600)
        os.link(out, path)


def _files(args, task):
    local = args.local.absolute()
    if args.command != "download" and (not local.is_file() or local.is_symlink()):
        raise Fault("invalid_file")
    if args.command == "exec":
        if local.suffix != ".py" or not 1 <= args.timeout <= 21600:
            raise Fault("invalid_file")
        with new_file(args.output) as out:
            call_client(task, "exec", args.timeout, local, output=out)
        return
    remote = args.remote.removeprefix("/")
    if (
        not remote.startswith("content/")
        or any(part in ("", ".", "..") for part in remote.split("/"))
        or any(ord(ch) < 32 or ch == chr(92) for ch in remote)
    ):
        raise Fault("invalid_file")
    if args.command == "download":
        with new_file(local) as out:
            call_client(task, "download", 600, out, remote)
    else:
        call_client(task, "upload", 600, local, remote)


def perform(db, args):
    op = args.command
    if not args.task_id:
        raise Fault("task_not_found")
    task = db.task(args.task_id)
    check = op == "attach" and args.check
    if op != "detach" and not db.simulate and not (args.yes or check):
        raise Fault("attach_consent")
    if (
        task.kind != "watch"
        or task.source != "cli"
        or task.variant != "GPU"
        or not task.external_ref
        or not task.gpu
        or task.binding != ("offline" if db.simulate else "colab-cli")
    ):
        raise Fault("attach_source")
    if op == "attach":
        if task.state != "found":
            raise Fault("attach_source")
        current = db.current()
        if current and current.task_id != task.task_id:
            raise Fault("already_running")
        if check:
            if not db.simulate:
                call_client(task, "check", 5)
            return task
        if db.simulate:
            inv = Simulated(db, task.scenario or "external", source="cli").inventory()
            if inv.total > 1 and not task.filter_ref and task.scenario != "appears":
                raise Fault("multiple_matches")
            if not inv.match([task.gpu], task.external_ref):
                raise Fault("runtime_changed")
            memory = {"A100": 40960, "L4": 23034, "T4": 15360, "G4": 97887, "H100": 81559}
            reply = dict(kernel="demo", session="demo", memory=memory[task.gpu])
        else:
            reply = call_client(task, op, 45)
        task.agent_kernel, task.agent_session = reply["kernel"], reply["session"]
        task.agent_owner = caller()
        task.memory_mib, task.confirmed_at = reply["memory"], db.now()
        task.state, task.next_at = "connected", None
        db.save(task, "agent_gpu_verified")
    elif not task.attached:
        raise Fault("not_attached")
    elif op == "detach":
        task.agent_owner = task.agent_kernel = task.agent_session = None
        task.state = "closed"
        db.save(task, "agent_detached")
    elif db.simulate:
        raise Fault("simulation_no_io")
    elif task.agent_owner and task.agent_owner != caller():
        raise Fault("different_agent")
    else:
        # Never hold the allocation lock across a long transfer or training job.
        # An interrupted caller leaves a durable 'pending', not a claim of success.
        with db.writer():
            task.agent_operation, task.agent_result = op, "pending"
            db.save(task, "agent_" + op + "_pending")
        outcome = "unknown"
        try:
            _files(args, task)
            outcome = "completed"
        except Fault as exc:
            if exc.code != "operation_unknown":
                outcome = "failed"
            raise
        except OSError:
            raise Fault("operation_unknown") from None
        finally:
            try:
                with db.writer():
                    task = db.task(args.task_id)
                    task.agent_result = outcome
                    db.save(task, "agent_" + op + "_" + outcome)
            except (Fault, OSError):
                # The operation may have reached the VM. Do not suggest a retry.
                raise Fault("operation_unknown") from None
    return task
