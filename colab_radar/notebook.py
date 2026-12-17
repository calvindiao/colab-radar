"""Open an already assigned runtime in Colab. Nothing here allocates, deletes or keeps alive."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import Optional
from urllib.parse import quote

from .domain import Fault, Reader, valid_gpu
from .macos import OSASCRIPT

HOST = "https://colab.research.google.com"
SOURCES = ("cli", "api")
# The endpoint grammar Google's CLI prints in `colab sessions`. No slash, so a resource
# name such as projects/.../runtimes/... or a proxy URL can never pass.
_ENDPOINT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,191}")
_REF = re.compile(r"[0-9a-f]{24}")
# Everything url() can produce. Checked again before the address enters a script.
_ADDRESS = re.compile(r"https://colab\.research\.google\.com/[A-Za-z0-9/._%?=#:-]+")


def _endpoint(value: object) -> str:
    if type(value) is not str or not _ENDPOINT.fullmatch(value):
        raise Fault("no_browser_endpoint")
    return value


def url(endpoint: Optional[str]) -> str:
    """The link `colab url` prints for a session, always on the default Colab host.

    https://colab.research.google.com/notebooks/empty.ipynb?dbu=%2Ftun%2Fm%2F<endpoint>
    #datalabBackendUrl=https://colab.research.google.com/tun/m/<endpoint>
    """
    path = "/tun/m/" + _endpoint(endpoint)
    return f"{HOST}/notebooks/empty.ipynb?dbu={quote(path, safe='')}#datalabBackendUrl={HOST}{path}"


def launch(endpoint: Optional[str]) -> None:
    """Ask the Mac's default browser to open the session. Raises Fault on any failure.

    The address travels on osascript's standard input, never in process arguments,
    so other users cannot read it from the process list. No shell is involved.
    """
    address = url(endpoint)
    if not _ADDRESS.fullmatch(address) or '"' in address or "\\" in address:
        raise Fault("browser_failed")
    try:
        if sys.platform != "darwin" or not os.access(OSASCRIPT, os.X_OK):
            raise Fault("browser_failed")
        result = subprocess.run(
            [OSASCRIPT],
            input=f'open location "{address}"\n'.encode("ascii"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
            shell=False,
            close_fds=True,
        )
    except Fault:
        raise
    except (OSError, subprocess.SubprocessError, ValueError):
        raise Fault("browser_failed") from None
    if result.returncode != 0:
        raise Fault("browser_failed")


def _browser_endpoint(runtime: object, source: str) -> str:
    # The CLI reader stores the endpoint, not a session alias, in runtime.name.
    # The API must supply an explicit endpoint. Never infer it from a proxy address.
    value = getattr(runtime, "name", None) if source == "cli" else getattr(runtime, "endpoint", None)
    return _endpoint(value)


def connect(
    reader: Reader,
    requested: list[str],
    *,
    source: str,
    variant: str = "GPU",
    ref: Optional[str] = None,
    simulate: bool = False,
) -> dict:
    """Read the inventory once and open the matching runtime in the browser.

    The result carries no address, token, endpoint or runtime name. A simulation
    validates everything but never starts a browser.
    """
    if source not in SOURCES:
        raise Fault("invalid_source")
    if (
        not isinstance(requested, (list, tuple))
        or not requested
        or not all(valid_gpu(gpu) for gpu in requested)
    ):
        raise Fault("invalid_gpu")
    if variant not in ("GPU", "TPU"):
        raise Fault("invalid_variant")
    if ref is not None and (type(ref) is not str or not _REF.fullmatch(ref)):
        raise Fault("invalid_ref")
    requested = list(requested)

    runtime = reader.inventory().match(requested, ref, variant=variant)
    if runtime is None:
        return {"state": "unassigned", "browser_requested": False}

    spec = runtime.spec
    # Fail closed if the reader returns something other than what was asked for.
    if spec.gpu not in requested or spec.variant != variant or (ref is not None and runtime.ref != ref):
        raise Fault("invalid_response")

    endpoint = _browser_endpoint(runtime, source)
    if simulate:
        url(endpoint)
    else:
        launch(endpoint)
    return {
        "state": "found",
        "browser_requested": not simulate,
        "variant": spec.variant,
        "accelerator": spec.gpu,
        "shape": spec.shape,
        "ref": runtime.ref,
    }
