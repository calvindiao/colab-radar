"""Contract tests with scripted HTTP responses only."""

import json
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from colab_radar import auth
from colab_radar.domain import Fault, Runtime, Spec
from colab_radar.engine import Radar
from colab_radar.google import BASE, ROOT, Colab, Reply, _delay
from colab_radar.store import Store

EXAMPLE = "synthetic_private_marker"
RID = "cr-" + "1" * 32
NAME = "runtimes/" + RID
KEY = {"accelerator": "A100", "variant": "VARIANT_GPU", "shape": "SHAPE_STANDARD"}
ORIGIN = "https://runtime.example.googleusercontent.com/"
INFO = {"token": EXAMPLE, "url": ORIGIN}
DETAIL = {"name": NAME, "runtimeSpec": KEY, "connectionInfo": INFO}
RUNTIME = Runtime(NAME, Spec("A100"))
SPEC_RESPONSE = {"runtimeSpecs": [{"key": KEY, "eligible": True}]}
NOT_FOUND = {"error": {"code": 404, "status": "NOT_FOUND"}}


def session():
    return SimpleNamespace(binding="a", manage=True, headers=lambda: {"Authorization": "Bearer " + EXAMPLE})


class GoogleTests(unittest.TestCase):
    def setUp(self):
        self.send = Mock()
        self.s = session()
        self.c = Colab(self.s, self.send)

    def test_api_endpoint_not_a_token_url_or_resource_name(self):
        key = {"accelerator": "V5E1", "shape": "SHAPE_STANDARD", "variant": "VARIANT_TPU"}
        info = {"endpoint": "device-one", "token": "secret", "url": "https://private.invalid"}
        record = {"name": NAME, "runtimeSpec": key, "connectionInfo": info}
        transport = Mock(
            side_effect=[
                Reply(200, {"tier": "SUBSCRIPTION_TIER_PRO"}),
                Reply(200, {"runtimeSpecs": [{"key": key, "eligible": True}]}),
                Reply(200, {"runtimes": [record]}),
                Reply(200, {"done": True, "response": record}),
                Reply(200, record),
            ]
        )
        provider = Colab(session(), transport)
        spec = Spec("V5E1", variant="TPU")
        self.assertTrue(provider.account().specs[spec])
        inventory = provider.inventory()
        self.assertIsNone(inventory.match(["V5E1"]))
        runtime = inventory.match(["V5E1"], variant="TPU")
        self.assertEqual(runtime.endpoint, "device-one")
        created = provider.create(spec, str(uuid.uuid4()), RID)
        self.assertEqual(transport.call_args.args[3], {"runtimeSpec": key})
        self.assertEqual(created.runtime.spec, spec)
        remote = provider.get(NAME)
        self.assertEqual(remote.endpoint, "device-one")
        self.assertNotIn("device-one", repr(remote))
        self.assertNotIn("secret", repr(remote))

    def test_read_only(self):
        self.s.manage = False
        self.send.side_effect = [
            Reply(200, {"tier": "SUBSCRIPTION_TIER_PRO_PLUS"}),
            Reply(
                200,
                {
                    "runtimeSpecs": [
                        {"key": KEY, "eligible": True},
                        {"key": dict(KEY, shape="SHAPE_HIGHMEM")},
                        {"key": {"variant": "VARIANT_CPU", "accelerator": "NONE"}},
                    ]
                },
            ),
        ]
        account = self.c.account()
        self.assertEqual(account.tier, "Pro+")
        self.assertEqual(account.specs, {Spec("A100"): True, Spec("A100", "HIGHMEM"): False})
        self.assertEqual(
            [call.args[:2] for call in self.send.call_args_list],
            [("GET", BASE + "/subscription"), ("GET", BASE + "/runtimespecs")],
        )
        for call in (
            self.c.has_instances,
            lambda: self.c.get(NAME),
            lambda: self.c.delete(NAME),
            lambda: self.c.create(Spec("A100"), str(uuid.uuid4()), RID),
        ):
            with self.assertRaisesRegex(Fault, "manage_required"):
                call()
        self.assertEqual(self.send.call_count, 2)

    def test_pending_and_success(self):
        req = str(uuid.uuid4())
        op = "operations/test-1"
        self.send.side_effect = [
            Reply(200, {"name": op}),
            Reply(200, {"name": op, "done": True, "response": DETAIL}),
        ]
        allocation = self.c.create(Spec("A100"), req, RID)
        self.assertIsNone(allocation.runtime)
        self.assertEqual(
            self.send.call_args.args[1], BASE + "/runtimes?requestId=" + req + "&runtimeId=" + RID
        )
        self.assertEqual(self.send.call_args.args[3], {"runtimeSpec": KEY})
        self.assertEqual(self.c.poll(op).runtime, RUNTIME)
        self.assertEqual(self.send.call_args.args[1], ROOT + "/v1/" + op)

    def test_different_failures(self):
        for reason, expected in [
            ("NO_CAPACITY", "capacity"),
            ("UNKNOWN", "refused"),
            ("QUOTA_EXCEEDED", "quota"),
            ("TOO_MANY_RUNTIMES", "quota"),
        ]:
            error = {
                "code": 9,
                "message": EXAMPLE,
                "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}],
            }
            self.send.return_value = Reply(200, {"done": True, "error": error})
            with self.assertRaisesRegex(Fault, expected):
                self.c.create(Spec("A100"), str(uuid.uuid4()), RID)
        self.send.return_value = Reply(503, {"error": {"message": "no available GPU"}})
        with self.assertRaisesRegex(Fault, "uncertain"):
            self.c.create(Spec("A100"), str(uuid.uuid4()), RID)

    def test_poll_429_does_not_allow_another_create(self):
        self.send.return_value = Reply(429, {}, 1200)
        with self.assertRaisesRegex(Fault, "uncertain"):
            self.c.poll("operations/1")

    def test_post_429(self):
        self.send.return_value = Reply(429, None, 1800)
        with self.assertRaisesRegex(Fault, "rate_limit") as cm:
            self.c.create(Spec("A100"), str(uuid.uuid4()), RID)
        self.assertEqual(cm.exception.retry_after, 1800)
        self.assertEqual(_delay("600"), 600)
        self.assertEqual(_delay("not a date"), 0)

    def test_proxy_headers_never_include_oauth(self):
        self.send.side_effect = [Reply(200, DETAIL), Reply(200, []), Reply(200, [])]
        self.assertTrue(self.c.idle(RUNTIME))
        self.assertEqual(
            [call.args[1] for call in self.send.call_args_list[1:]],
            [ORIGIN + "api/sessions", ORIGIN + "api/kernels"],
        )
        for call in self.send.call_args_list[1:]:
            self.assertEqual(call.args[2], {"X-Colab-Runtime-Proxy-Token": EXAMPLE})

    def test_active_session_prevents_any_further_access(self):
        self.send.side_effect = [Reply(200, DETAIL), Reply(200, [{"name": EXAMPLE}])]
        self.assertFalse(self.c.idle(RUNTIME))
        self.assertEqual(self.send.call_count, 2)

    def test_proxy_404_refresh(self):
        new = dict(DETAIL, connectionInfo=dict(INFO, token="renewed"))
        self.send.side_effect = [
            Reply(200, DETAIL),
            Reply(404, NOT_FOUND),
            Reply(200, new),
            Reply(200, []),
            Reply(200, []),
        ]
        self.assertTrue(self.c.idle(RUNTIME))
        self.assertEqual(self.send.call_args.args[2]["X-Colab-Runtime-Proxy-Token"], "renewed")

    def test_persistent_proxy_404_is_not_absence(self):
        self.send.side_effect = [Reply(200, DETAIL), Reply(404, NOT_FOUND)] * 2
        with self.assertRaisesRegex(Fault, "activity_unknown"):
            self.c.idle(RUNTIME)

    def test_missing_malformed_or_false_empty_is_unknown(self):
        for data in (None, {}, {"sessions": []}, False):
            self.send.side_effect = [Reply(200, DETAIL), Reply(200, data)]
            with self.assertRaisesRegex(Fault, "activity_unknown"):
                self.c.idle(RUNTIME)

    def test_untrusted_proxy_never_receives_token(self):
        for url in (
            "http://test.googleusercontent.com",
            "https://example.invalid",
            "https://test.googleusercontent.com@example.invalid",
            "https://test.googleusercontent.com:8888",
            "https://a.googleapis.com.invalid/",
            "https://test.googleusercontent.com/?q=1",
        ):
            self.send.reset_mock()
            self.send.return_value = Reply(200, dict(DETAIL, connectionInfo=dict(INFO, url=url)))
            with self.assertRaisesRegex(Fault, "activity_unknown"):
                self.c.idle(RUNTIME)
            self.send.assert_called_once()

    def test_arbitrary_name_rejected_even_before_network(self):
        for name in ("runtimes/other", NAME + "/../t", NAME + "?a", NAME + "%00", ""):
            with self.assertRaisesRegex(Fault, "invalid_request"):
                self.c.delete(name)
        with self.assertRaisesRegex(Fault, "invalid_request"):
            self.c.poll("operations/../other")
        self.send.assert_not_called()

    def test_absence_requires_control_plane(self):
        self.send.side_effect = [
            Reply(404, NOT_FOUND),
            Reply(404, None),
            Reply(404, {}),
            Reply(403, NOT_FOUND),
        ]
        self.assertIsNone(self.c.get(NAME))
        for _ in range(3):
            with self.assertRaises(Fault):
                self.c.get(NAME)

    def test_malformed_list_is_not_empty(self):
        for data in (
            {"runtimes": None},
            {"runtimes": [], "nextPageToken": "more"},
            {"runtimes": [DETAIL, DETAIL]},
            {"runtimes": [None]},
            {"runtimes": [dict(DETAIL, name="runtimes/../untrusted")]},
            {"runtimes": [dict(DETAIL, runtimeSpec=None)]},
            {"runtimes": [dict(DETAIL, runtimeSpec=dict(KEY, shape="UNKNOWN"))]},
            {"runtimes": [dict(DETAIL, runtimeSpec=dict(KEY, accelerator=None))]},
            {"error": {"code": 500}},
        ):
            self.send.return_value = Reply(200, data)
            with self.assertRaises(Fault):
                self.c.has_instances()

    def test_inventory_lists_external_hardware_without_widening_management_permissions(self):
        name = "runtimes/external-example"
        self.send.return_value = Reply(
            200,
            {
                "runtimes": [
                    {"name": "runtimes/cpu", "runtimeSpec": {"variant": "VARIANT_CPU"}},
                    dict(DETAIL, name=name, runtimeSpec=dict(KEY, shape="SHAPE_HIGHMEM")),
                ]
            },
        )
        inventory = self.c.inventory()
        self.assertEqual(inventory.total, 2)
        self.assertEqual(inventory.gpus, (Runtime(name, Spec("A100", "HIGHMEM")),))
        self.assertNotIn(EXAMPLE, repr(inventory))
        for action in (self.c.get, self.c.delete):
            with self.assertRaises(Fault):
                action(name)
        self.send.assert_called_once()

    def test_contract_from_account_to_cleanup_no_secrets_on_disk(self):
        now = [1000]
        calls = []

        def serve(method, url, headers, body):
            calls.append((method, url))
            if url.endswith("/subscription"):
                return Reply(200, {"tier": "SUBSCRIPTION_TIER_PRO"})
            if url.endswith("/runtimespecs"):
                return Reply(200, SPEC_RESPONSE)
            if url.endswith("/runtimes"):
                return Reply(200, {})
            if method == "POST":
                nonlocal rid
                rid = url.split("runtimeId=")[1]
                return Reply(200, {"name": "operations/task"})
            if method == "DELETE":
                self.assertEqual(url, BASE + "/runtimes/" + rid)
                return Reply(200, {})
            if url.startswith(ORIGIN):
                return Reply(200, [])
            item = dict(DETAIL, name="runtimes/" + rid)
            if "/v1/operations/" in url:
                return Reply(200, {"done": True, "response": item})
            if ("DELETE", url) in calls:
                return Reply(404, NOT_FOUND)
            return Reply(200, item)

        rid = ""
        notice = Mock(return_value=True)
        with tempfile.TemporaryDirectory() as temp:
            db = Store(Path(temp), False, clock=lambda: now[0])
            radar = Radar(db, Colab(self.s, serve), notice)
            t = radar.start()
            self.assertEqual(t.state, "creating")
            now[0] += 60
            self.assertEqual(radar.tick(t).state, "ready")
            self.assertEqual(t.claim_by, 1660)
            now[0] += 600
            self.assertEqual(radar.tick(t).state, "released")
            db.close()
            self.assertEqual([m for m, u in calls].count("POST"), 1)
            self.assertEqual([m for m, u in calls].count("DELETE"), 1)
            self.assertNotIn(EXAMPLE, str(notice.call_args_list))
            for file in db.root.iterdir():
                self.assertNotIn(EXAMPLE.encode(), file.read_bytes())
                self.assertNotIn(ORIGIN.encode(), file.read_bytes())


class AuthTests(unittest.TestCase):
    def test_client_endpoints_pinned(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config"
            path.write_text(
                json.dumps(
                    {
                        "installed": {
                            "client_id": "test.apps.googleusercontent.com",
                            "client_secret": "synthetic",
                            "token_uri": "https://invalid.example",
                            "auth_uri": "https://invalid.example",
                        }
                    }
                )
            )
            client = auth._client(path)
            self.assertEqual(client["token_uri"], auth.TOKEN_URL)
            self.assertEqual(client["auth_uri"], auth.AUTH_URL)
            path.write_text("bad")
            with self.assertRaisesRegex(Fault, "invalid_client"):
                auth._client(path)

    def test_missing_login_no_network(self):
        with patch.object(auth, "_vault") as vault:
            vault.return_value.get_password.return_value = None
            with self.assertRaisesRegex(Fault, "login_required"):
                auth.GoogleSession()

    def test_optional_oauth_client_pkce_and_scope(self):
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError:
            self.skipTest("optional authentication extra")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "desktop"
            path.write_text(
                json.dumps(
                    {
                        "installed": {
                            "client_id": "test.apps.googleusercontent.com",
                            "client_secret": "synthetic",
                        }
                    }
                )
            )

            def callback(flow, **kwargs):
                self.assertEqual(kwargs["host"], "127.0.0.1")
                self.assertEqual(kwargs["port"], 0)
                self.assertIsNone(kwargs["authorization_prompt_message"])
                url, state = flow.authorization_url()
                self.assertIn("code_challenge_method=S256", url)
                self.assertTrue(state)
                return SimpleNamespace(granted_scopes=[auth.READ], refresh_token=EXAMPLE)

            with (
                patch.object(auth, "_vault") as vault,
                patch.object(InstalledAppFlow, "run_local_server", callback),
            ):
                auth.login(path, False, None)
                value = vault.return_value.set_password.call_args.args[2]
                self.assertEqual(json.loads(value)["scope"], auth.READ)
                vault.return_value.get_password.return_value = value
                self.assertFalse(auth.GoogleSession().manage)
                with self.assertRaisesRegex(Fault, "scope_denied"):
                    auth.login(path, True, None)
                with patch.object(InstalledAppFlow, "run_local_server") as extra:
                    extra.return_value = SimpleNamespace(
                        granted_scopes=[auth.READ, auth.MANAGE], refresh_token=EXAMPLE
                    )
                    with self.assertRaisesRegex(Fault, "scope_denied"):
                        auth.login(path, False, None)
                vault.return_value.set_password.assert_called_once()
