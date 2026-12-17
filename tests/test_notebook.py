"""One-click connect, fully offline. Fakes stand in for the v0.3 inventory API."""

import hashlib
import inspect
import json
import subprocess
import unittest
from dataclasses import dataclass
from typing import Optional
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from colab_radar import notebook
from colab_radar.domain import Fault, Spec
from colab_radar.notebook import connect, launch, url

OFFICIAL = (
    "https://colab.research.google.com/notebooks/empty.ipynb?dbu=%2Ftun%2Fm%2Fep-XYZ"
    "#datalabBackendUrl=https://colab.research.google.com/tun/m/ep-XYZ"
)
BAD_ENDPOINTS = (
    None,
    "",
    123,
    True,
    b"ep-XYZ",
    "a/b",
    "../etc",
    ".hidden",
    "-flag",
    "_x",
    "a b",
    "a?b",
    "a#b",
    "a%2Fb",
    'a"b',
    "a\\b",
    "a\nb",
    "ép",
    "x" * 193,
    "https://example.invalid/proxy?token=secret",
    "projects/p/locations/us/runtimes/r1",
)


@dataclass(frozen=True)
class FakeRuntime:
    """The v0.3 runtime: a spec with a variant, and an explicit endpoint only from the API."""

    name: str
    spec: Spec
    endpoint: Optional[str] = None

    @property
    def ref(self) -> str:
        return hashlib.sha256(self.name.encode()).hexdigest()[:24]


class FakeInventory:
    def __init__(self, runtime):
        self.runtime = runtime
        self.calls = []

    def match(self, requested, ref=None, *, variant="GPU"):
        self.calls.append((list(requested), ref, variant))
        if isinstance(self.runtime, Exception):
            raise self.runtime
        return self.runtime


class FakeReader:
    """Any create, delete or keep-alive call fails the test."""

    binding = "fake"

    def __init__(self, runtime=None):
        self.inv = FakeInventory(runtime)
        self.reads = 0
        self.create = Mock(side_effect=AssertionError("allocation"))
        self.delete = Mock(side_effect=AssertionError("delete"))
        self.keep_alive = Mock(side_effect=AssertionError("keep-alive"))

    def inventory(self):
        self.reads += 1
        return self.inv

    def assert_read_only(self, test):
        test.assertEqual(self.reads, 1)
        test.assertEqual(len(self.inv.calls), 1)
        for method in (self.create, self.delete, self.keep_alive):
            method.assert_not_called()


CLI_RUNTIME = FakeRuntime("ep-cli-1", Spec("A100"))
API_RUNTIME = FakeRuntime(
    "projects/p/locations/us/runtimes/ep-name", Spec("L4", "HIGHMEM"), endpoint="ep-api-7"
)


def ran(**kw):
    return subprocess.CompletedProcess([notebook.OSASCRIPT], kw.get("code", 0))


class BrowserLink(unittest.TestCase):
    def test_matches_official_colab_url_output(self):
        self.assertEqual(url("ep-XYZ"), OFFICIAL)
        parsed = urlparse(url("ep-XYZ"))
        self.assertEqual((parsed.scheme, parsed.netloc), ("https", "colab.research.google.com"))
        self.assertEqual(parsed.path, "/notebooks/empty.ipynb")
        self.assertEqual(parse_qs(parsed.query), {"dbu": ["/tun/m/ep-XYZ"]})
        self.assertEqual(
            parsed.fragment, "datalabBackendUrl=https://colab.research.google.com/tun/m/ep-XYZ"
        )

    def test_host_is_fixed(self):
        self.assertEqual(list(inspect.signature(url).parameters), ["endpoint"])
        self.assertEqual(list(inspect.signature(launch).parameters), ["endpoint"])
        for endpoint in ("a", "A.b_c-9", "x" * 192):
            with self.subTest(endpoint=endpoint):
                self.assertTrue(url(endpoint).startswith("https://colab.research.google.com/notebooks/"))

    def test_rejects_anything_but_a_plain_endpoint(self):
        for bad in BAD_ENDPOINTS:
            with self.subTest(bad=bad), self.assertRaisesRegex(Fault, "^no_browser_endpoint$"):
                url(bad)


@patch.object(notebook.sys, "platform", "darwin")
@patch.object(notebook.os, "access", return_value=True)
@patch.object(notebook.subprocess, "run", return_value=ran())
class Launch(unittest.TestCase):
    def test_address_only_on_stdin_with_no_shell(self, run, access):
        self.assertIsNone(launch("ep-XYZ"))
        run.assert_called_once()
        args, kw = run.call_args
        self.assertEqual(args, ([notebook.OSASCRIPT],))
        self.assertEqual(notebook.OSASCRIPT, "/usr/bin/osascript")
        self.assertIs(kw["shell"], False)
        self.assertEqual(kw["input"], ('open location "' + OFFICIAL + '"\n').encode())
        self.assertEqual(kw["stdout"], subprocess.DEVNULL)
        self.assertEqual(kw["stderr"], subprocess.DEVNULL)
        self.assertIs(kw["check"], False)
        self.assertGreater(kw["timeout"], 0)
        self.assertNotIn("env", kw)
        argv = " ".join(args[0])
        for secret in ("ep-XYZ", "http", "colab.research", "tun"):
            self.assertNotIn(secret, argv)
        access.assert_called_with(notebook.OSASCRIPT, notebook.os.X_OK)

    def test_invalid_endpoint_never_runs_anything(self, run, access):
        for bad in BAD_ENDPOINTS:
            with self.subTest(bad=bad), self.assertRaisesRegex(Fault, "^no_browser_endpoint$"):
                launch(bad)
        run.assert_not_called()

    def test_failures_are_browser_failed(self, run, access):
        cases = (
            ran(code=1),
            subprocess.TimeoutExpired("osascript", 15),
            OSError("private detail"),
        )
        for outcome in cases:
            run.reset_mock()
            run.side_effect = outcome if isinstance(outcome, Exception) else None
            run.return_value = outcome
            with self.subTest(outcome=outcome), self.assertRaises(Fault) as caught:
                launch("ep-XYZ")
            self.assertEqual(caught.exception.code, "browser_failed")
            self.assertEqual(str(caught.exception), "browser_failed")

    def test_missing_osascript(self, run, access):
        access.return_value = False
        with self.assertRaisesRegex(Fault, "^browser_failed$"):
            launch("ep-XYZ")
        run.assert_not_called()

    def test_not_a_mac(self, run, access):
        with patch.object(notebook.sys, "platform", "linux"):
            with self.assertRaisesRegex(Fault, "^browser_failed$"):
                launch("ep-XYZ")
        run.assert_not_called()


@patch.object(notebook, "launch")
class Connect(unittest.TestCase):
    def assert_private(self, result, *values):
        text = json.dumps(result)
        for value in ("http", "tun", "token", "dbu", *values):
            self.assertNotIn(value, text)

    def test_no_match_is_unassigned(self, opened):
        reader = FakeReader()
        result = connect(reader, ["A100", "L4"], source="cli")
        self.assertEqual(result, {"state": "unassigned", "browser_requested": False})
        self.assertEqual(reader.inv.calls, [(["A100", "L4"], None, "GPU")])
        reader.assert_read_only(self)
        opened.assert_not_called()

    def test_cli_opens_the_session_name(self, opened):
        reader = FakeReader(CLI_RUNTIME)
        result = connect(reader, ["A100"], source="cli")
        opened.assert_called_once_with("ep-cli-1")
        self.assertEqual(
            result,
            {
                "state": "found",
                "browser_requested": True,
                "variant": "GPU",
                "accelerator": "A100",
                "shape": "STANDARD",
                "ref": CLI_RUNTIME.ref,
            },
        )
        reader.assert_read_only(self)
        self.assert_private(result, "ep-cli-1")

    def test_cli_ignores_any_endpoint_attribute(self, opened):
        runtime = FakeRuntime("ep-cli-1", Spec("A100"), endpoint="ep-other")
        connect(FakeReader(runtime), ["A100"], source="cli")
        opened.assert_called_once_with("ep-cli-1")

    def test_api_needs_an_explicit_endpoint(self, opened):
        reader = FakeReader(API_RUNTIME)
        result = connect(reader, ["L4"], source="api")
        opened.assert_called_once_with("ep-api-7")
        self.assertEqual((result["accelerator"], result["shape"]), ("L4", "HIGHMEM"))
        reader.assert_read_only(self)
        self.assert_private(result, "ep-api-7", "ep-name", "projects")

    def test_api_never_infers_an_endpoint(self, opened):
        for runtime in (
            FakeRuntime("ep-valid-name", Spec("L4")),
            FakeRuntime("projects/p/locations/us/runtimes/r1", Spec("L4")),
            FakeRuntime("r1", Spec("L4"), endpoint="https://8080-r1.prod.colab.dev/?token=secret"),
            FakeRuntime("r1", Spec("L4"), endpoint=""),
        ):
            reader = FakeReader(runtime)
            with self.subTest(runtime=runtime), self.assertRaisesRegex(Fault, "^no_browser_endpoint$"):
                connect(reader, ["L4"], source="api")
            reader.assert_read_only(self)
        opened.assert_not_called()

    def test_cli_rejects_a_resource_name(self, opened):
        runtime = FakeRuntime("projects/p/locations/us/runtimes/r1", Spec("A100"))
        with self.assertRaisesRegex(Fault, "^no_browser_endpoint$"):
            connect(FakeReader(runtime), ["A100"], source="cli")
        opened.assert_not_called()

    def test_simulation_never_launches(self, opened):
        with patch.object(notebook.subprocess, "run") as run:
            reader = FakeReader(CLI_RUNTIME)
            result = connect(reader, ["A100"], source="cli", simulate=True)
            self.assertEqual(result["state"], "found")
            self.assertIs(result["browser_requested"], False)
            with self.assertRaisesRegex(Fault, "^no_browser_endpoint$"):
                connect(FakeReader(FakeRuntime("r1", Spec("A100"))), ["A100"], source="api", simulate=True)
        run.assert_not_called()
        opened.assert_not_called()
        reader.assert_read_only(self)

    def test_browser_failure_propagates(self, opened):
        opened.side_effect = Fault("browser_failed")
        reader = FakeReader(CLI_RUNTIME)
        with self.assertRaisesRegex(Fault, "^browser_failed$"):
            connect(reader, ["A100"], source="cli")
        reader.assert_read_only(self)

    def test_variant_and_ref_pass_through(self, opened):
        runtime = FakeRuntime("ep-tpu", Spec("V5E1", "STANDARD", "TPU"))
        reader = FakeReader(runtime)
        result = connect(reader, ["V5E1"], source="cli", variant="TPU", ref=runtime.ref)
        self.assertEqual(reader.inv.calls, [(["V5E1"], runtime.ref, "TPU")])
        self.assertEqual((result["variant"], result["ref"]), ("TPU", runtime.ref))
        opened.assert_called_once_with("ep-tpu")

    def test_reader_faults_propagate(self, opened):
        for code in ("cli_login", "multiple_matches", "rate_limit"):
            reader = FakeReader(Fault(code))
            with self.subTest(code=code), self.assertRaisesRegex(Fault, f"^{code}$"):
                connect(reader, ["A100"], source="cli")
            reader.assert_read_only(self)
        opened.assert_not_called()

    def test_inconsistent_match_fails_closed(self, opened):
        for runtime, kw in (
            (FakeRuntime("ep", Spec("T4")), {}),
            (FakeRuntime("ep", Spec("A100", variant="TPU")), {}),
            (FakeRuntime("ep", Spec("A100")), {"ref": "0" * 24}),
        ):
            with self.subTest(runtime=runtime), self.assertRaisesRegex(Fault, "^invalid_response$"):
                connect(FakeReader(runtime), ["A100"], source="cli", **kw)
        opened.assert_not_called()

    def test_invalid_arguments_read_nothing(self, opened):
        cases = (
            ({"source": "web"}, "invalid_source"),
            ({"source": "cli", "requested": []}, "invalid_gpu"),
            ({"source": "cli", "requested": "A100"}, "invalid_gpu"),
            ({"source": "cli", "requested": ["a100"]}, "invalid_gpu"),
            ({"source": "cli", "variant": "gpu"}, "invalid_variant"),
            ({"source": "cli", "variant": "CPU"}, "invalid_variant"),
            ({"source": "cli", "variant": None}, "invalid_variant"),
            ({"source": "cli", "ref": "ABC"}, "invalid_ref"),
            ({"source": "cli", "ref": "g" * 24}, "invalid_ref"),
        )
        for kw, code in cases:
            reader = FakeReader(CLI_RUNTIME)
            requested = kw.pop("requested", ["A100"])
            with self.subTest(kw=kw), self.assertRaisesRegex(Fault, f"^{code}$"):
                connect(reader, requested, **kw)
            self.assertEqual(reader.reads, 0)
        opened.assert_not_called()

    def test_source_is_keyword_only(self, opened):
        with self.assertRaises(TypeError):
            connect(FakeReader(CLI_RUNTIME), ["A100"], "cli")


if __name__ == "__main__":
    unittest.main()
