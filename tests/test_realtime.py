#!/usr/bin/env python3
"""Stage 6 server tests: key loading, client-secret minting, HTTP surface.

Offline: Sign-Speak is a local stub and every key is made up. The key saved on
this computer is never read, because each test passes its own key source.

    python -m unittest harness.test_stage6
"""

import json
import shutil
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
ROOT = HERE.parent
STAGE6 = ROOT / "stage-6"


def load(name):
    """Import a stage-6 module without shadowing other stages' server.py."""
    import importlib.util
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, STAGE6 / (name.replace("stage6_", "") + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


signspeak = load("signspeak")
server = load("stage6_server")

FAKE_KEY = "s8k_" + "sk_" + "fake0test0value"
CLIENT_SECRET = "s8k_cs_" + "stub"
SESSION = {"modalities": ["slr", "slg"], "slr": {"model": "iris.5.glance"},
           "slg": {"model": "slg.3.md", "discourse_management": False}}


def no_user_env(_name):
    raise AssertionError("the Windows User environment must not be read here")


class Stub:
    """A local Sign-Speak. `replies` are (status, headers, body), last repeats."""

    def __init__(self, *replies):
        self.requests = []
        self.replies = list(replies)
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                stub.requests.append((self.path, dict(self.headers), json.loads(body)))
                n = len(stub.requests)
                if stub.replies:
                    status, headers, data = stub.replies[min(n, len(stub.replies)) - 1]
                else:
                    status, headers, data = 201, {}, stub.secret(n)
                raw = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = "http://127.0.0.1:%d/v1" % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()

    @staticmethod
    def secret(n):
        return {"id": "cs_%d" % n, "object": "realtime.client_secret", "internal": "do-not-forward",
                "client_secret": {"value": "%s%d" % (CLIENT_SECRET, n), "expires_at": 1796161130},
                "session": {"modalities": ["slr"]},
                "ice_servers": [{"urls": "stun:stun.example:3478", "extra": 1},
                                {"urls": ["turn:turn.example:3478", "http://bad.example"],
                                 "username": "u", "credential": "c"}, "junk"]}

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def serve(handler):
    """A server on a free port. Browsers refuse some ports up to 10080."""
    refused = []
    while True:
        httpd = server.Server(("127.0.0.1", 0), handler)
        if httpd.server_address[1] > 10080:
            break
        refused.append(httpd)  # held until a usable one is found
    for unused in refused:
        unused.server_close()
    threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
    return httpd


class App:
    """The Stage 6 service on a free port, with explicit settings."""

    def __init__(self, environ, user_env_reader=no_user_env):
        self.settings = server.Settings(environ, user_env_reader)
        self.httpd = serve(server.make_handler(server.Service(self.settings)))
        self.port = self.httpd.server_address[1]

    def request(self, method, path, body=None, headers=None):
        hdrs = {"Origin": "http://127.0.0.1:%d" % self.port} if method == "POST" else {}
        hdrs.update(headers or {})
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=body,
                                     method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                return res.status, res.headers, res.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.headers, err.read()

    def mint(self, **kwargs):
        status, _h, raw = self.request("POST", "/realtime/session", kwargs.pop("body", b""), **kwargs)
        return status, json.loads(raw)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Case(unittest.TestCase):
    def app(self, environ, *args):
        app = App(environ, *args)
        self.addCleanup(app.close)
        return app

    def stub(self, *replies):
        stub = Stub(*replies)
        self.addCleanup(stub.close)
        return stub

    def live(self, stub, **extra):
        env = {"KOEHASHI_REALTIME_MODE": "live", "SIGN_SPEAK_BASE_URL": stub.base,
               signspeak.KEY_NAME: FAKE_KEY}
        env.update(extra)
        return self.app(env)


class KeyLoaderTests(unittest.TestCase):
    def test_process_environment_wins_and_user_env_is_not_read(self):
        self.assertEqual(signspeak.load_api_key({signspeak.KEY_NAME: " a-key\n"}, no_user_env), "a-key")

    def test_user_environment_is_the_fallback(self):
        asked = []
        key = signspeak.load_api_key({}, lambda name: asked.append(name) or "from-user-env")
        self.assertEqual((key, asked), ("from-user-env", [signspeak.KEY_NAME]))

    def test_missing_blank_or_unusable_is_none(self):
        for value in (None, "", "  ", "has space", "line\nbreak", "caf\u00e9"):
            self.assertIsNone(signspeak.load_api_key({}, lambda _n, v=value: v))

    def test_fallback_can_be_turned_off(self):
        self.assertIsNone(signspeak.load_api_key({}, no_user_env, allow_user_env=False))

    def test_user_env_key_reaches_the_authorization_header_only(self):
        sent = {}

        def post(url, headers, body, timeout):
            sent.update(url=url, headers=headers, body=body)
            return 201, {}, json.dumps(Stub.secret(1)).encode()

        settings = server.Settings({"KOEHASHI_REALTIME_MODE": "live"}, lambda _n: FAKE_KEY)
        settings.minter._post = post
        result = settings.minter.mint()
        self.assertEqual(sent["url"], "https://api.sign-speak.com/v1/realtime/client_secrets")
        self.assertEqual(sent["headers"]["Authorization"], "Bearer " + FAKE_KEY)
        self.assertNotIn(FAKE_KEY, sent["body"].decode() + json.dumps(result) + json.dumps(settings.public()))

    def test_user_env_key_is_never_used_with_a_stub_address(self):
        settings = server.Settings({"KOEHASHI_REALTIME_MODE": "live",
                                    "SIGN_SPEAK_BASE_URL": "http://127.0.0.1:9/v1"}, no_user_env)
        self.assertFalse(settings.minter.configured)

    def test_key_source_process_disables_the_fallback(self):
        settings = server.Settings({"KOEHASHI_REALTIME_MODE": "live", "KOEHASHI_KEY_SOURCE": "process"}, no_user_env)
        self.assertFalse(settings.minter.configured)


class SettingsTests(unittest.TestCase):
    def test_default_is_offline_mock_on_loopback(self):
        settings = server.Settings({}, no_user_env)
        self.assertEqual((settings.mode, settings.host), ("mock", "127.0.0.1"))
        self.assertIsInstance(settings.minter, signspeak.MockMinter)

    def test_unsafe_or_unknown_settings_are_refused(self):
        for env in ({"KOEHASHI_REALTIME_MODE": "on"}, {"KOEHASHI_REALTIME_MODEL": "other"},
                    {"SIGN_SPEAK_BASE_URL": "https://evil.example/v1"},
                    {"SIGN_SPEAK_BASE_URL": "http://api.sign-speak.com/v1"},
                    {"SIGN_SPEAK_BASE_URL": "http://127.0.0.1@evil.example/v1"},
                    {"KOEHASHI_STAGE5_URL": "javascript:alert(1)"}):
            with self.assertRaises(ValueError, msg=env):
                server.Settings(env, no_user_env)


class MintTests(Case):
    def test_reply_has_only_what_the_page_needs(self):
        stub = self.stub()
        status, body = self.live(stub).mint()
        self.assertEqual(status, 200)
        self.assertEqual(body, {
            "client_secret": {"value": CLIENT_SECRET + "1", "expires_at": 1796161130},
            "session": SESSION,
            "ice_servers": [{"urls": ["stun:stun.example:3478"]},
                            {"urls": ["turn:turn.example:3478"], "username": "u", "credential": "c"}]})

    def test_request_sent_to_the_vendor(self):
        stub = self.stub()
        self.live(stub).mint(body=b'{"model":"evil","session":{"asr":{}},"url":"http://evil.example"}')
        path, headers, body = stub.requests[0]
        self.assertEqual(path, "/v1/realtime/client_secrets")
        self.assertEqual(headers["Authorization"], "Bearer " + FAKE_KEY)
        self.assertNotIn("sign-speak-beta", {h.lower() for h in headers})
        self.assertEqual(body, {"expires_after_seconds": 60,
                                "session": SESSION})

    def test_avatar_can_be_turned_off(self):
        stub = self.stub()
        app = self.live(stub, KOEHASHI_AVATAR="off")
        plain = {"modalities": ["slr"], "slr": {"model": "iris.5.glance"}}
        self.assertEqual(app.mint()[1]["session"], plain)
        self.assertEqual(stub.requests[0][2]["session"], plain)
        self.assertIs(app.settings.public()["avatar"], False)
        with self.assertRaises(ValueError):
            server.Settings({"KOEHASHI_AVATAR": "maybe"}, no_user_env)

    def test_log_counts_authorized_sessions_without_secrets(self):
        stub = self.stub((401, {}, {}), (201, {}, Stub.secret(1)))
        app = self.live(stub, KOEHASHI_MAX_LIVE_SESSIONS="2")
        with redirect_stderr(StringIO()) as log:
            self.assertEqual([app.mint()[0] for _ in range(4)], [502, 200, 200, 429])
        counted = [line for line in log.getvalue().splitlines() if "authorized" in line]
        self.assertEqual(len(counted), 2, log.getvalue())
        for n, line in enumerate(counted, 1):
            self.assertRegex(line, r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\S* live session %d of at most 2 authorized$" % n)
        for secret in (FAKE_KEY, "s8k_", "credential", "Bearer", signspeak.KEY_NAME):
            self.assertNotIn(secret, log.getvalue())

    def test_each_session_gets_its_own_secret(self):
        app = self.live(self.stub())
        self.assertNotEqual(app.mint()[1]["client_secret"]["value"], app.mint()[1]["client_secret"]["value"])

    def test_not_configured(self):
        stub = self.stub()
        app = self.live(stub, **{signspeak.KEY_NAME: ""})
        status, body = app.mint()
        self.assertEqual((status, body["error"]["code"]), (503, "not_configured"))
        self.assertNotIn(signspeak.KEY_NAME, json.dumps(body))
        self.assertEqual(stub.requests, [])
        self.assertIs(json.loads(app.request("GET", "/realtime/config")[2])["configured"], False)

    def test_vendor_errors_and_retries(self):
        def err(code):
            return {"error": {"code": code, "message": "vendor text " + FAKE_KEY}}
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
                stub = self.stub((status, headers, err(vendor_code)))
                log = StringIO()
                with redirect_stderr(log):
                    _status, body = self.live(stub).mint()
                self.assertEqual(body["error"]["code"], code)
                self.assertEqual(len(stub.requests), calls)
                self.assertNotIn(FAKE_KEY, json.dumps(body) + log.getvalue())
                self.assertNotIn("vendor text", json.dumps(body) + log.getvalue())

    def test_recovers_after_a_transient_error(self):
        stub = self.stub((503, {"Retry-After": "0"}, {}), (201, {}, Stub.secret(2)))
        self.assertEqual(self.live(stub).mint()[0], 200)

    def test_backoff_grows_without_retry_after(self):
        waits = []
        minter = signspeak.LiveMinter(FAKE_KEY, post=lambda *a: (503, {}, b""), sleep=waits.append)
        with self.assertRaises(signspeak.SignSpeakError):
            minter.mint()
        self.assertEqual(waits, [0.5, 1.0])

    def test_unknown_outcome_is_not_repeated(self):
        calls = []

        def post(*args):
            calls.append(1)
            raise TimeoutError()
        with self.assertRaises(signspeak.SignSpeakError):
            signspeak.LiveMinter(FAKE_KEY, post=post).mint()
        self.assertEqual(len(calls), 1)

    def test_unusable_vendor_replies(self):
        bad = [b"not json", {}, {"client_secret": {"value": "", "expires_at": 1}},
               {"client_secret": {"value": FAKE_KEY, "expires_at": 1}},  # a secret key must never pass
               {"client_secret": {"value": CLIENT_SECRET, "expires_at": "soon"}}]
        for reply in bad:
            with self.subTest(reply=reply), redirect_stderr(StringIO()):
                _s, body = self.live(self.stub((201, {}, reply))).mint()
                self.assertEqual(body["error"]["code"], "bad_vendor_response")

    def test_live_sessions_are_limited_and_failures_do_not_count(self):
        stub = self.stub((401, {}, {}), (201, {}, Stub.secret(1)))
        app = self.live(stub, KOEHASHI_MAX_LIVE_SESSIONS="2")
        with redirect_stderr(StringIO()):
            self.assertEqual([app.mint()[0] for _ in range(4)], [502, 200, 200, 429])
        self.assertEqual(len(stub.requests), 3)

    def test_limit_holds_under_concurrency(self):
        stub = self.stub()
        app = self.live(stub, KOEHASHI_MAX_LIVE_SESSIONS="3")
        results = []
        threads = [threading.Thread(target=lambda: results.append(app.mint()[0])) for _ in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((results.count(200), results.count(429), len(stub.requests)), (3, 9, 3))


class HttpTests(Case):
    def test_other_websites_cannot_open_a_session(self):
        stub = self.stub()
        app = self.live(stub)
        port = app.port
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"},
                        {"Origin": "http://localhost:1"},
                        {"Origin": "http://evil.example:%d" % port, "Host": "evil.example:%d" % port}):
            self.assertEqual(app.mint(headers=headers)[0], 403, headers)
        self.assertEqual(stub.requests, [])
        self.assertEqual(app.mint(headers={"Origin": "http://localhost:%d" % port,
                                           "Host": "localhost:%d" % port})[0], 200)

    def test_get_does_not_open_a_session(self):
        stub = self.stub()
        self.assertEqual(self.live(stub).request("GET", "/realtime/session")[0], 404)
        self.assertEqual(stub.requests, [])

    def test_large_and_malformed_bodies(self):
        app = self.app({})
        self.assertEqual(app.request("POST", "/realtime/session", b"x" * 5000)[0], 413)
        self.assertEqual(app.mint(body=b"\xff not json")[0], 200)

    def test_only_listed_files_are_served(self):
        app = self.app({})
        for path in ("/server.py", "/../signspeak.py", "/%2e%2e/signspeak.py", "/static/index.html"):
            self.assertEqual(app.request("GET", path)[0], 404, path)
        for path in server.STATIC_FILES:
            self.assertEqual(app.request("GET", path)[0], 200, path)

    def test_mock_code_is_not_served_in_live_mode(self):
        self.assertEqual(self.live(self.stub()).request("GET", "/mock_peer.js")[0], 404)

    def test_security_headers(self):
        mock, live = self.app({}), self.live(self.stub())
        headers = mock.request("GET", "/")[1]
        self.assertIn("microphone=()", headers["Permissions-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("connect-src 'self';", headers["Content-Security-Policy"])
        self.assertIn(live.settings.base_url[:-len("/v1")], live.request("GET", "/")[1]["Content-Security-Policy"])

    def test_no_key_or_key_name_in_anything_served(self):
        app = self.live(self.stub())
        served = b"".join(app.request("GET", p)[2] for p in list(server.STATIC_FILES) + ["/realtime/config", "/health"])
        served += json.dumps(app.mint()[1]).encode()
        for needle in (FAKE_KEY, signspeak.KEY_NAME, "s8k_" + "sk_"):
            self.assertNotIn(needle.encode(), served)


class RepositoryTests(unittest.TestCase):
    def files(self):
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "stage-6"],
                             cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.split("\n")
        return [ROOT / f for f in out if f]

    def test_no_media_and_no_key_material(self):
        import stage1
        for path in self.files():
            self.assertIn(path.suffix, (".py", ".js", ".html", ".css", ".md"), path)
            for line in path.read_text(encoding="utf-8").splitlines():
                self.assertNotIn("s8k_" + "sk_", line, path)
                if signspeak.KEY_NAME in line:
                    allowed, why = stage1.name_mention_allowed(
                        signspeak.KEY_NAME, path.relative_to(ROOT).as_posix(), str(path), line)
                    self.assertTrue(allowed, "%s: %s: %s" % (path, why, line))

    def test_no_accuracy_or_interpreter_claims(self):
        for path in self.files():
            text = path.read_text(encoding="utf-8").lower()
            for claim in ("bleu", "certified", "% accura", "accuracy of", "instant translation"):
                self.assertNotIn(claim, text, path)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ConversationTests(unittest.TestCase):
    def test_conversation_rules(self):
        proc = subprocess.run(["node", "--test", str(HERE / "test_conversation.mjs")],
                              capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


class BrowserTests(unittest.TestCase):
    def test_browser_harness(self):
        import stage4
        if not stage4.find_browser():
            self.skipTest("no Chrome or Edge")
        proc = subprocess.run([sys.executable, "-B", str(HERE / "stage6.py")],
                              capture_output=True, text=True, encoding="utf-8", timeout=400)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
