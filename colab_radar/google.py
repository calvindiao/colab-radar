"""Strict, narrow client for the public Colab REST surface and two Jupyter reads."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from time import time
from urllib.parse import urlencode, urlsplit

from .domain import Account, Allocation, Fault, Inventory, Runtime, Spec, valid_gpu

ROOT = "https://colaboratory.googleapis.com"
BASE = ROOT + "/v1beta"
NAME = re.compile(r"runtimes/cr-[a-f0-9]{32}")
LISTED_NAME = re.compile(r"runtimes/[A-Za-z0-9][A-Za-z0-9_.:-]{0,191}")
OPERATION = re.compile(r"operations/[A-Za-z0-9_.:-]+(?:/[A-Za-z0-9_.:-]+)*")
# Explicit positive capacity signals only. Generic failed preconditions are ambiguous.
CAPACITY_REASONS = frozenset(
    {
        "NO_CAPACITY",
        "INSUFFICIENT_CAPACITY",
        "ACCELERATOR_UNAVAILABLE",
        "NO_AVAILABLE_ACCELERATOR",
        "ACCELERATOR_OUT_OF_STOCK",
        "OUT_OF_STOCK",
        "INSUFFICIENT_ACCELERATOR_CAPACITY",
        "ACCELERATOR_CAPACITY_UNAVAILABLE",
    }
)


@dataclass(repr=False)
class Reply:
    status: int
    data: object
    retry_after: float = 0


def _delay(value):
    if not value:
        return 0
    try:
        if value.isdigit():
            return min(int(value), 86400)
        return min(max(0, parsedate_to_datetime(value).timestamp() - time()), 86400)
    except (ValueError, TypeError, OverflowError):
        return 0


def request(method, url, headers, payload=None):
    try:
        from requests import Session

        with Session() as session:
            session.trust_env = False
            # Never follow an API redirect with a bearer or runtime proxy token.
            with session.request(
                method, url, headers=headers, json=payload, allow_redirects=False, timeout=(6, 20)
            ) as response:
                try:
                    body = response.json()
                except ValueError:
                    body = None
                return Reply(response.status_code, body, _delay(response.headers.get("Retry-After")))
    except ImportError:
        raise Fault("google_extra_required") from None
    except Exception:
        raise Fault("uncertain") from None


def _spec(data):
    if not isinstance(data, dict) or data.get("variant") not in ("VARIANT_GPU", "VARIANT_TPU"):
        raise Fault("invalid_response")
    gpu, shape = data.get("accelerator"), data.get("shape")
    if not valid_gpu(gpu) or shape not in ("SHAPE_STANDARD", "SHAPE_HIGHMEM"):
        raise Fault("invalid_response")
    return Spec(gpu, shape[6:], data["variant"][8:])


def _endpoint(data):
    info = data.get("connectionInfo")
    value = info.get("endpoint") if isinstance(info, dict) else None
    return value if isinstance(value, str) else None


def _runtime(data):
    if not isinstance(data, dict) or not NAME.fullmatch(str(data.get("name", ""))):
        raise Fault("invalid_response")
    return Runtime(data["name"], _spec(data.get("runtimeSpec")), _endpoint(data))


def _failure(error):
    """Decode google.rpc.Status without persisting arbitrary Google error text."""
    if not isinstance(error, dict):
        return Fault("uncertain")
    code = error.get("code")
    details = error.get("details", [])
    if not isinstance(details, list):
        return Fault("uncertain")
    reasons = [
        d.get("reason")
        for d in details
        if isinstance(d, dict) and d.get("@type") == "type.googleapis.com/google.rpc.ErrorInfo"
    ]
    if code in (9, 400, 412):
        if len(reasons) == 1 and isinstance(reasons[0], str) and reasons[0] in CAPACITY_REASONS:
            return Fault("capacity")
        if any(s in ("QUOTA_EXCEEDED", "INSUFFICIENT_COMPUTE_UNITS", "TOO_MANY_RUNTIMES") for s in reasons):
            return Fault("quota")
        return Fault("refused")
    if code in (7, 16, 401, 403):
        return Fault("access_denied")
    if code in (8, 429):
        return Fault("rate_limit")
    return Fault("uncertain")


def _allocation(data):
    if "error" in data:
        if data.get("done") is not True:
            raise Fault("uncertain")
        raise _failure(data["error"])
    if data.get("done") is True:
        return Allocation(runtime=_runtime(data.get("response")))
    op = data.get("name")
    if (
        isinstance(op, str)
        and OPERATION.fullmatch(op)
        and len(op) <= 384
        and not any(p in (".", "..") for p in op.split("/"))
    ):
        return Allocation(operation=op)
    raise Fault("invalid_response")


class Colab:
    def __init__(self, session, send=request):
        self.session, self.send = session, send
        self.binding = session.binding

    def _call(self, path, method="GET", payload=None, *, allow_missing=False):
        if not self.session.manage and (method != "GET" or path not in ("/subscription", "/runtimespecs")):
            raise Fault("manage_required")
        url = ROOT + path if path.startswith("/v1/operations/") else BASE + path
        reply = self.send(method, url, self.session.headers(), payload)
        data = reply.data if isinstance(reply.data, dict) else None
        err = data.get("error", {}) if data else {}
        err = err if isinstance(err, dict) else {}
        if (
            reply.status == 404
            and allow_missing
            and err.get("status") == "NOT_FOUND"
            and err.get("code") == 404
        ):
            return None
        if reply.status == 429:
            raise Fault("rate_limit", retry_after=reply.retry_after)
        if reply.status in (401, 403):
            raise Fault("access_denied")
        if reply.status in (400, 412) and method == "POST" and err.get("status") == "FAILED_PRECONDITION":
            raise _failure(err)
        if not 200 <= reply.status < 300 or data is None:
            raise Fault("uncertain")
        if "error" in data and method != "POST" and not path.startswith("/v1/operations/"):
            raise Fault("invalid_response")
        return data

    def account(self):
        level = self._call("/subscription").get("tier")
        tier = {
            "SUBSCRIPTION_TIER_FREE": "Free",
            "SUBSCRIPTION_TIER_PRO": "Pro",
            "SUBSCRIPTION_TIER_PRO_PLUS": "Pro+",
        }.get(str(level), "Unknown")
        specs = {}
        records = self._call("/runtimespecs").get("runtimeSpecs")
        if not isinstance(records, list):
            raise Fault("invalid_response")
        for item in records:
            if not isinstance(item, dict) or not isinstance(item.get("key"), dict):
                raise Fault("invalid_response")
            key = item["key"]
            if key.get("variant") not in ("VARIANT_GPU", "VARIANT_TPU"):
                continue
            spec = _spec(key)
            # False proto3 booleans can be omitted from a JSON response.
            eligible = item.get("eligible", False)
            if not isinstance(eligible, bool) or (spec in specs and specs[spec] != eligible):
                raise Fault("invalid_response")
            specs[spec] = eligible
        return Account(tier, specs, self.session.manage)

    def inventory(self):
        data = self._call("/runtimes")
        if not data:  # Empty protobuf message.
            return Inventory(0, ())
        records = data.get("runtimes")
        if not isinstance(records, list) or data.get("nextPageToken"):
            raise Fault("invalid_response")
        gpus = []
        tpus = []
        seen = set()
        for item in records:
            if not isinstance(item, dict) or not isinstance(item.get("runtimeSpec"), dict):
                raise Fault("invalid_response")
            name = item.get("name")
            if not isinstance(name, str) or not LISTED_NAME.fullmatch(name) or name in seen:
                raise Fault("invalid_response")
            seen.add(name)
            spec = item["runtimeSpec"]
            if spec.get("variant") == "VARIANT_GPU":
                gpus.append(Runtime(name, _spec(spec), _endpoint(item)))
            elif spec.get("variant") == "VARIANT_TPU":
                tpus.append(Runtime(name, _spec(spec), _endpoint(item)))
        return Inventory(len(records), tuple(gpus), tuple(tpus))

    def has_instances(self):
        return self.inventory().total > 0

    def create(self, spec, request_id, runtime_id):
        if not NAME.fullmatch("runtimes/" + runtime_id) or uuid.UUID(request_id).version != 4:
            raise Fault("invalid_request")
        params = urlencode({"requestId": request_id, "runtimeId": runtime_id})
        if spec.variant not in ("GPU", "TPU") or not valid_gpu(spec.gpu) or spec.shape != "STANDARD":
            raise Fault("invalid_request")
        key = {
            "accelerator": spec.gpu,
            "variant": "VARIANT_" + spec.variant,
            "shape": "SHAPE_" + spec.shape,
        }
        return _allocation(self._call("/runtimes?" + params, "POST", {"runtimeSpec": key}))

    def poll(self, operation):
        if not OPERATION.fullmatch(operation) or any(s in (".", "..") for s in operation.split("/")):
            raise Fault("invalid_request")
        try:
            result = self._call("/v1/" + operation)
        except Fault:
            # A rejected read says nothing about the already submitted creation.
            raise Fault("uncertain") from None
        if result.get("name", operation) != operation:
            raise Fault("operation_mismatch")
        return _allocation(result)

    def _detail(self, name):
        if not NAME.fullmatch(name):
            raise Fault("invalid_request")
        data = self._call("/" + name, allow_missing=True)
        if data is not None and data.get("name") != name:
            raise Fault("unproven_owner")
        return data

    def get(self, name):
        data = self._detail(name)
        return _runtime(data) if data is not None else None

    def idle(self, runtime):
        # Only use the trusted origin returned by a fresh runtimes.get. No redirects.
        for refresh in range(2):
            data = self._detail(runtime.name)
            if data is None or _runtime(data) != runtime:
                raise Fault("unproven_owner")
            info = data.get("connectionInfo")
            if not isinstance(info, dict):
                raise Fault("activity_unknown")
            base, token = info.get("url"), info.get("token")
            if not isinstance(base, str) or not isinstance(token, str) or not token:
                raise Fault("activity_unknown")
            try:
                u = urlsplit(base)
                if (
                    u.scheme != "https"
                    or u.username is not None
                    or u.port not in (None, 443)
                    or u.query
                    or u.fragment
                    or "\\" in base
                    or not u.hostname
                    or not u.hostname.endswith(
                        (
                            ".googleusercontent.com",
                            ".googleapis.com",
                            ".colab.google.com",
                            ".colab.research.google.com",
                        )
                    )
                ):
                    raise ValueError
            except ValueError:
                raise Fault("activity_unknown") from None
            for endpoint in ("sessions", "kernels"):
                reply = self.send(
                    "GET",
                    base.rstrip("/") + "/api/" + endpoint,
                    {"X-Colab-Runtime-Proxy-Token": token},
                    None,
                )
                if reply.status in (401, 403, 404) and refresh == 0:
                    break  # Proxy 404 can mean an expired token. Fetch a fresh one.
                if reply.status != 200 or not isinstance(reply.data, list):
                    raise Fault("activity_unknown")
                if reply.data:
                    return False
            else:
                return True
        raise Fault("activity_unknown")

    def delete(self, name):
        if not NAME.fullmatch(name):
            raise Fault("invalid_request")
        self._call("/" + name, "DELETE")
