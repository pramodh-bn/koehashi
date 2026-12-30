"""Real-time sessions: what is asked of Sign-Speak, what the page gets, and the limits."""

import json
import threading
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest import mock

from app import keys, realtime, vendor

from . import kit
from .kit import CLIENT_SECRET, FAKE_KEY, KEY_NAME, MINT, MOCK_KEY, client_secret, refuse

SESSION = {"modalities": ["slr", "slg"], "slr": {"model": "iris.5.glance"},
           "slg": {"model": "slg.3.md", "discourse_management": False}}
PLAIN = {"modalities": ["slr"], "slr": {"model": "iris.5.glance"}}


class Case(kit.Case):
    def setUp(self):
        self.log = StringIO()
        redirect = redirect_stderr(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def stub(self, *replies, last_repeats=False):
        """Answers with these replies to the session requests first."""
        stub = super().stub({MINT: list(replies) * (9 if last_repeats else 1)})
        return stub


class SessionTests(Case):
    def test_reply_has_only_what_the_page_needs(self):
        status, body = self.app(self.stub()).mint()
        self.assertEqual(status, 200)
        self.assertEqual(body, {
            "client_secret": {"value": CLIENT_SECRET + "1", "expires_at": 1796161130}, "session": SESSION,
            "ice_servers": [{"urls": ["stun:stun.example:3478"]},
                            {"urls": ["turn:turn.example:3478"], "username": "u", "credential": "c"}]})

    def test_the_browser_cannot_change_the_request(self):
        stub = self.stub()
        self.app(stub).mint(b'{"model":"evil","session":{"asr":{}},"url":"http://evil.example"}')
        (_method, path, headers, body), = stub.requests
        self.assertEqual(path, "/v1/realtime/client_secrets")
        self.assertEqual(headers["Authorization"], "Bearer " + MOCK_KEY)
        self.assertNotIn("sign-speak-beta", {h.lower() for h in headers})
        self.assertNotIn("koehashi", json.dumps(headers).lower())
        self.assertEqual(json.loads(body), {"expires_after_seconds": 60, "session": SESSION})

    def test_model_avatar_and_limits_can_be_set(self):
        stub = self.stub()
        app = self.app(stub, avatar=False, model="iris.5.view", max_session_seconds=7)
        wanted = {"modalities": ["slr"], "slr": {"model": "iris.5.view"}}
        self.assertEqual(app.mint()[1]["session"], wanted)
        self.assertEqual(json.loads(stub.requests[0][3])["session"], wanted)
        config = json.loads(app.request("GET", "/realtime/config").body)
        self.assertEqual(config, {"mode": "live", "model": "iris.5.view", "avatar": False, "max_session_seconds": 7,
                                  "calls_url": stub.base_url + "/realtime/calls", "max_utterance_seconds": 30})

    def test_the_key_is_only_in_the_authorization_header(self):
        sent = {}

        def send(_client, method, url, headers, body):
            sent.update(method=method, url=url, headers=headers, body=body)
            return 201, {}, json.dumps(client_secret()).encode()
        with mock.patch.object(vendor.Client, "_send", send):
            sessions = realtime.Sessions(keys.OFFICIAL_BASE_URL, vendor.Client(FAKE_KEY, keys.OFFICIAL_BASE_URL))
            answer = sessions.open()
        self.assertEqual((sent["method"], sent["url"]), ("POST", "https://api.sign-speak.com/v1/realtime/client_secrets"))
        self.assertEqual(sent["headers"].pop("Authorization"), "Bearer " + FAKE_KEY)
        self.assertNotIn(FAKE_KEY, sent["body"].decode() + json.dumps([sent["headers"], answer, sessions.public]) + self.log.getvalue())

    def test_mock_needs_no_vendor(self):
        app = self.app()
        with mock.patch.object(vendor.Client, "_send", side_effect=AssertionError("a request was made")):
            answers = [app.mint()[1] for _ in range(9)]  # not limited: it costs nothing
        self.assertEqual(len({a["client_secret"]["value"] for a in answers}), 9)
        self.assertTrue(all(a["client_secret"]["value"].startswith("s8k_cs_mock_") for a in answers))
        self.assertEqual((answers[0]["session"], answers[0]["ice_servers"]), (SESSION, []))
        self.assertEqual(json.loads(app.request("GET", "/realtime/config").body)["mode"], "mock")


class FailureTests(Case):
    def test_vendor_errors_and_retries(self):
        cases = [(400, "invalid_parameter", {}, "vendor_rejected_request", 1),
                 (401, "invalid_api_key", {}, "vendor_rejected_key", 1),
                 (402, "insufficient_credits", {}, "no_credit", 1),
                 (403, "realtime_disabled", {}, "not_allowed", 1),
                 (429, "quota_exceeded", {}, "quota_exceeded", 1),
                 (429, "rate_limited", {"Retry-After": "0"}, "rate_limited", 3),
                 (429, "rate_limited", {"Retry-After": "60"}, "rate_limited", 1),
                 (500, "internal_error", {"Retry-After": "0"}, "vendor_unavailable", 3),
                 (503, "overloaded", {"Retry-After": "0"}, "vendor_unavailable", 3),
                 (302, "", {"Location": "http://127.0.0.1:9/"}, "vendor_rejected_request", 1)]
        for status, vendor_code, headers, code, calls in cases:
            with self.subTest(status=status, vendor_code=vendor_code, headers=headers):
                error = {"error": {"code": vendor_code, "message": "vendor text " + FAKE_KEY}}
                stub = self.stub((status, error, headers), last_repeats=True)
                _status, body = self.app(stub).mint()
                self.assertEqual(body["error"]["code"], code)
                self.assertEqual(body["error"].get("retry_after_seconds"), 60 if headers.get("Retry-After") == "60" else
                                 0 if "Retry-After" in headers else None)
                self.assertEqual(len(stub.requests), calls)
                for private in (FAKE_KEY, "vendor text"):
                    self.assertNotIn(private, json.dumps(body) + self.log.getvalue())

    def test_recovers_after_a_transient_error(self):
        self.assertEqual(self.app(self.stub((503, {}, {"Retry-After": "0"}))).mint()[0], 200)

    def test_backoff_grows_without_retry_after(self):
        client, waits = mock.Mock(), []
        client.client_secret.return_value = (503, {}, b"")
        with self.assertRaises(realtime.RealtimeError):
            realtime.LiveMinter(client, PLAIN, waits.append).mint()
        self.assertEqual(waits, [0.5, 1.0])

    def test_unknown_outcome_is_not_repeated(self):
        stub = self.stub(None)
        status, body = self.app(stub).mint()
        self.assertEqual((status, body["error"]["code"], len(stub.requests)), (503, "vendor_unavailable", 1))

    def test_unusable_vendor_replies(self):
        for reply in (b"not json", {}, {"client_secret": {"value": "", "expires_at": 1}},
                      {"client_secret": {"value": FAKE_KEY, "expires_at": 1}},  # a secret key must never pass
                      {"client_secret": {"value": CLIENT_SECRET, "expires_at": "soon"}}):
            with self.subTest(reply=reply):
                self.assertEqual(self.app(self.stub((201, reply))).mint()[1]["error"]["code"], "bad_vendor_response")


class LimitTests(Case):
    def test_sessions_are_limited_counted_and_failures_are_free(self):
        stub = self.stub(refuse(401, "invalid_api_key"))
        app = self.app(stub, max_live_sessions=2)
        self.assertEqual([app.mint()[0] for _ in range(4)], [502, 200, 200, 429])
        self.assertEqual(len(stub.requests), 3)
        counted = [line for line in self.log.getvalue().splitlines() if "authorized" in line]
        self.assertEqual(len(counted), 2, self.log.getvalue())
        for n, line in enumerate(counted, 1):
            self.assertRegex(line, r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\S* live session %d of at most 2 authorized$" % n)
        for secret in (MOCK_KEY, "s8k_", "credential", "Bearer", KEY_NAME):
            self.assertNotIn(secret, self.log.getvalue())

    def test_limit_holds_under_concurrency(self):
        stub = self.stub()
        app = self.app(stub, max_live_sessions=3)
        results = []
        threads = [threading.Thread(target=lambda: results.append(app.mint()[0])) for _ in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((results.count(200), results.count(429), len(stub.requests)), (3, 9, 3))


if __name__ == "__main__":
    unittest.main()
