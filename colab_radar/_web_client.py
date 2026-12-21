"""Private JSON pipe to google-colab-cli 0.8.1. Run with its Python in isolated mode.

Only the short-lived client handles proxy credentials. Never invoke a command
that can provision a VM or write to the CLI's default session store or history.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.parse import urlsplit

PROBE = """print(__import__('subprocess').check_output(
    ['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader,nounits'],
    timeout=15, text=True).strip())"""
MODELS = {
    "A100": r"(?:NVIDIA )?A100(?:[- ].*)?",
    "H100": r"(?:NVIDIA )?H100(?:[- ].*)?",
    "L4": r"(?:NVIDIA )?L4",
    "T4": r"(?:NVIDIA )?(?:Tesla )?T4",
    "G4": r"(?:NVIDIA )?RTX PRO 6000 Blackwell(?: Server Edition)?",
}


class Refused(Exception):
    """Only fixed, non-sensitive codes may leave the client."""


def memory(outputs, gpu):
    if len(outputs) != 1 or outputs[0].get("name") != "stdout":
        raise Refused("gpu_unverified")
    row = outputs[0]["text"].strip()
    match = re.fullmatch(r"([^,\r\n]+),\s*([1-9][0-9]{0,6})", row)
    if not match or gpu not in MODELS or not re.fullmatch(MODELS[gpu], match[1]):
        raise Refused("gpu_unverified")
    return int(match[2])


def check_aliases(endpoint):
    # StateStore's constructor changes permissions, and sync_sessions prunes.
    # Inspect the default store read-only here, never in the Radar process.
    path = Path.home() / ".config/colab-cli/sessions.json"
    try:
        if path.is_symlink():
            raise Refused("session_conflict")
        sessions = json.loads(path.read_text(encoding="utf-8"))
        if any(s["endpoint"] == endpoint for s in sessions.values()):
            raise Refused("session_conflict")
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        raise Refused("session_conflict") from None


def select(rows, request):
    matches = [a for a in rows if hashlib.sha256(a.endpoint.encode()).hexdigest()[:24] == request["ref"]]
    if len(matches) != 1:
        raise Refused("runtime_changed")
    if len(rows) > 1 and not request["selected"]:
        raise Refused("multiple_matches")
    item = matches[0]
    expected = {"STANDARD": "STANDARD", "HIGHMEM": "HIGH_RAM"}.get(request["shape"])
    if (
        item.variant.name != "GPU"
        or item.accelerator.name != request["gpu"]
        or item.machine_shape.name != expected
    ):
        raise Refused("runtime_changed")
    check_aliases(item.endpoint)
    return item


def invoke(request):
    try:
        supported = version("google-colab-cli") == "0.8.1"
    except PackageNotFoundError:
        supported = False
    if not supported:
        raise Refused("attach_version")
    if request["op"] == "check":
        # Version metadata only. Never initialize auth or access a runtime here.
        return {"ok": True}
    from colab_cli.common import State
    from colab_cli.contents import ContentsClient
    from colab_cli.runtime import ColabRuntime
    from colab_cli.state import SessionState

    client = State()
    client.use_public_api = request["public_api"]
    try:
        rows = client.client.list_assignments()
    except EOFError:
        raise Refused("cli_login") from None
    except Exception:
        raise Refused("cli_unavailable") from None
    item = select(rows, request)
    info = item.runtime_proxy_info
    if not info.token or info.token_expires_in_seconds <= 0 or urlsplit(info.url).scheme != "https":
        raise Refused("cli_unavailable")
    # Rebuild from this account's fresh assignment on every call. Keep only
    # the Jupyter IDs between commands, never a proxy URL, token or CLI alias.
    session = SessionState(
        name="radar-" + request["task"],
        token=info.token,
        url=info.url,
        token_expires_at=info.expires_at(),
        endpoint=item.endpoint,
        variant=item.variant.name,
        accelerator=item.accelerator.name,
        machine_shape=item.machine_shape.name,
        kernel_id=request["kernel"],
        session_id=request["session"],
    )
    op = request["op"]
    if op == "upload":
        files = ContentsClient(session)
        # Check metadata only. Do not read a large model into RAM to test existence.
        try:
            files._request("GET", request["remote"], params={"content": "0"})
        except FileNotFoundError:
            files.upload(request["local"], request["remote"])
        else:
            raise Refused("remote_exists")
    elif op == "download":
        ContentsClient(session).download(request["remote"], request["local"])
    elif op in ("attach", "exec"):
        runtime = ColabRuntime(
            session.url, session.token, kernel_id=session.kernel_id, session_id=session.session_id
        )
        try:
            if op == "attach":
                mib = memory(runtime.execute_code(PROBE, timeout=30), session.accelerator)
                return {"memory": mib, "kernel": runtime.kernel_id, "session": runtime.session_id}
            if not session.kernel_id or runtime.kernel_client.id != session.kernel_id:
                raise Refused("runtime_changed")
            code = Path(request["local"]).read_text(encoding="utf-8")
            outputs = runtime.execute_code(code, timeout=request["timeout"])
            if request.get("output"):
                log = "".join(o["text"] for o in outputs if o.get("output_type") == "stream")
                for private in (
                    session.token,
                    session.url,
                    session.endpoint,
                    session.kernel_id,
                    session.session_id,
                ):
                    if private:
                        log = log.replace(private, "[redacted]")
                Path(request["output"]).write_text(log, encoding="utf-8")
            if any(o.get("output_type") == "error" for o in outputs):
                raise Refused("script_failed")
        finally:
            runtime.stop(shutdown_kernel=False)
    else:
        raise Refused("invalid_args")
    return {"ok": True}


def main():
    logging.disable(logging.CRITICAL)
    try:
        request = json.load(sys.stdin)
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            response = invoke(request)
    except Refused as exc:
        response = {"error": str(exc)}
    except Exception:
        # No exception strings, proxy diagnostics, remote output or tracebacks.
        response = {"error": "operation_unknown"}
    print(json.dumps(response))


if __name__ == "__main__":
    main()
