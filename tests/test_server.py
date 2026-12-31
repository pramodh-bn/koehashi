"""The server around the pages: options, key, access code, host names, headers, starting and stopping."""

import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from app import keys, server

from . import kit
from .kit import CREATE, FAKE_KEY, KEY_NAME, MOCK_KEY, VIDEO, no_user_env, until

CODE = "open-sesame-42"
STATIC = [*server.PAGES, *server.FILES]


class KeyTests(unittest.TestCase):
    def test_process_environment_wins_and_the_saved_key_is_not_read(self):
        self.assertEqual(keys.load_api_key({KEY_NAME: " a-key\n"}, no_user_env), "a-key")

    def test_saved_key_is_the_fallback(self):
        asked = []
        key = keys.load_api_key({}, lambda name: asked.append(name) or "from-user-env")
        self.assertEqual((key, asked), ("from-user-env", [KEY_NAME]))

    def test_missing_blank_or_unusable_is_none(self):
        for value in (None, "", "  ", "has space", "line\nbreak", "caf\u00e9"):
            self.assertIsNone(keys.load_api_key({}, lambda _n, v=value: v))

    def test_saved_key_goes_only_to_the_official_address(self):
        self.assertEqual(keys.for_live({}, lambda _n: "saved"), (keys.OFFICIAL_BASE_URL, "saved"))
        self.assertEqual(keys.for_live({"SIGN_SPEAK_BASE_URL": "http://127.0.0.1:9/v1"}, no_user_env),
                         ("http://127.0.0.1:9/v1", None))
        self.assertEqual(keys.for_live({"KOEHASHI_KEY_SOURCE": "process"}, no_user_env), (keys.OFFICIAL_BASE_URL, None))

    def test_other_addresses_are_refused(self):
        for url in ("https://evil.example/v1", "http://api.sign-speak.com/v1", "https://api.sign-speak.com.example.com/v1",
                    "http://127.0.0.1@evil.example/v1", "http://127.0.0.1.evil.example/v1", "http://127.0.0.1/v1?x=1", "ftp://127.0.0.1/"):
            with self.assertRaises(ValueError, msg=url):
                keys.check_base_url(url)


class OptionTests(unittest.TestCase):
    def options(self, *argv, **environ):
        return server.read_options(list(argv), environ)[1]

    def refused(self, *argv, **environ):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as stop, \
                mock.patch.object(server, "App", side_effect=AssertionError("the app was started")):
            server.main(list(argv), environ, no_user_env)
        self.assertEqual(stop.exception.code, 2)
        return stderr.getvalue().splitlines()[-1]

    def test_defaults_are_mock_and_this_computer_only(self):
        args = self.options()
        self.assertEqual((args.live, args.host, args.port, args.allowed_host, args.access_code), (False, "127.0.0.1", 8100, [], ""))
        self.assertEqual((args.max_live_turns, args.max_live_sessions, args.max_session_seconds, args.realtime_model, args.avatar),
                         (10, 5, 120, "iris.5.glance", "on"))
        self.assertFalse(self.options(KOEHASHI_MODE="mock").live)
        self.assertFalse(self.options(**{KEY_NAME: FAKE_KEY}).live)  # a key alone does not turn on live mode
        self.assertTrue(self.options("--live").live and self.options(KOEHASHI_MODE="live").live)

    def test_option_then_variable_then_default(self):
        self.assertEqual(self.options(PORT="9001").port, 9001)
        self.assertEqual(self.options("--port", "9002", PORT="9001").port, 9002)
        self.assertEqual(self.options(PORT="").port, 8100)
        self.assertEqual(self.options(KOEHASHI_HOST="0.0.0.0").host, "0.0.0.0")
        self.assertEqual(self.options("--host", "127.0.0.1", KOEHASHI_HOST="0.0.0.0").host, "127.0.0.1")
        for environ, hosts in (({"RAILWAY_PUBLIC_DOMAIN": "a.example"}, ["a.example"]), ({"RAILWAY_PUBLIC_DOMAIN": ""}, []),
                               ({"RAILWAY_PUBLIC_DOMAIN": "a.example", "KOEHASHI_ALLOWED_HOST": "B.example, c.example"},
                                ["b.example", "c.example"])):
            self.assertEqual(self.options(**environ).allowed_host, hosts)

    def test_bad_values_are_named_and_nothing_starts(self):
        for argv, environ, words in (
                ((), {"PORT": "http"}, "--port"), (("--port", "70000"), {}, "0 to 65535"), (("--port", "-1"), {}, "--port"),
                (("--host", "example.com"), {}, "127.0.0.1, 0.0.0.0"), (("--allowed-host", "https://a.example"), {}, "plain host names"),
                (("--allowed-host", "*"), {}, "plain host names"), ((), {"KOEHASHI_MODE": "on"}, "mock or live"),
                (("--max-live-turns", "0"), {}, "1 to 40"), (("--max-live-turns", "41"), {}, "1 to 40"),
                ((), {"KOEHASHI_MAX_LIVE_SESSIONS": "99"}, "1 to 40"), (("--max-session-seconds", "601"), {}, "1 to 600"),
                (("--realtime-model", "other"), {}, "iris.5.glance"), ((), {"KOEHASHI_AVATAR": "maybe"}, "on, off")):
            with self.subTest(argv=argv, environ=environ):
                self.assertIn(words, self.refused(*argv, **environ))

    def test_live_that_others_can_reach_needs_a_code(self):
        for argv, environ in ((("--live", "--host", "0.0.0.0"), {}), (("--live", "--allowed-host", "a.example"), {}),
                              ((), {"KOEHASHI_MODE": "live", "RAILWAY_PUBLIC_DOMAIN": "a.example"})):
            self.assertIn("needs an access code", self.refused(*argv, **environ))
        for code in ("short", "1234567"):
            said = self.refused("--access-code", code)
            self.assertIn("at least 8", said)
            self.assertNotIn(code, said)
        self.options("--live")  # on this computer it does not
        self.options("--live", "--host", "0.0.0.0", "--access-code", CODE)

    def test_live_is_open_to_everyone_only_on_purpose(self):
        public = {"KOEHASHI_MODE": "live", "RAILWAY_PUBLIC_DOMAIN": "a.example"}
        self.assertEqual(self.options().open_live, "no")
        for value in ("", "no"):
            self.assertIn("needs an access code", self.refused(**public, KOEHASHI_OPEN_LIVE=value))
        for value in ("on", "true", "YES"):
            self.assertIn("no, yes", self.refused(**public, KOEHASHI_OPEN_LIVE=value))
        args = self.options(**public, KOEHASHI_OPEN_LIVE="yes")
        self.assertEqual((args.live, args.access_code, args.visitors), (True, "", "separate"))
        self.assertEqual(self.options(**public, KOEHASHI_OPEN_LIVE="yes", KOEHASHI_ACCESS_CODE=CODE).access_code, CODE)  # a code still counts
        self.assertIn("only works on this computer", self.refused("--clip-preview", **public, KOEHASHI_OPEN_LIVE="yes"))

    def test_unreviewed_clips_are_never_shown_to_others(self):
        self.assertFalse(self.options().clip_preview)
        self.assertFalse(self.options(KOEHASHI_CLIP_PREVIEW="on").clip_preview)  # a hosting service cannot turn it on by a variable
        self.assertTrue(self.options("--clip-preview").clip_preview)
        for argv, environ in ((("--host", "0.0.0.0"), {}), (("--allowed-host", "a.example"), {}), ((), {"RAILWAY_PUBLIC_DOMAIN": "a.example"}),
                              ((), {"KOEHASHI_HOST": "0.0.0.0"}), (("--host", "0.0.0.0", "--access-code", CODE), {})):
            self.assertIn("only works on this computer", self.refused("--clip-preview", *argv, **environ))

    def test_live_without_a_key_sends_nothing_and_exits_2(self):
        for environ, reader in (({}, lambda name: None), ({"KOEHASHI_KEY_SOURCE": "process"}, no_user_env),
                                ({"SIGN_SPEAK_BASE_URL": "http://127.0.0.1:9/v1"}, no_user_env)):
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), mock.patch.object(server, "App", side_effect=AssertionError("started")):
                self.assertEqual(server.main(["--live"], environ, reader), 2)
            self.assertIn("not configured", stderr.getvalue())
        said = self.refused("--live", **{"SIGN_SPEAK_BASE_URL": "https://example.com/v1", KEY_NAME: FAKE_KEY})
        self.assertIn("base URL", said)
        self.assertNotIn(FAKE_KEY, said)

    def test_a_port_in_use_is_reported(self):
        app = kit.Running()
        self.addCleanup(app.close)
        with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit) as stop:
            server.main(["--port", app.address.rpartition(":")[2]], {}, no_user_env)
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("is in use", said.getvalue())


class HostTests(kit.Case):
    def test_only_known_host_names_are_answered(self):
        stub = self.stub()
        app = self.app(stub, allowed_hosts=["koehashi.example"], access_code=CODE)
        port = app.address.rpartition(":")[2]
        app.enter(CODE)
        for host in ("koehashi.example", "KOEHASHI.example:443", "localhost:" + port, "127.0.0.1:" + port):
            self.assertEqual(app.request("GET", "/deaf", headers={"Host": host}).status, 200, host)
        for host in ("evil.example", "evil.example:" + port, "koehashi.example.evil.example", "", "[bad"):
            for path in ("/deaf", "/state/deaf", "/config", "/app.css"):
                self.assertEqual(app.request("GET", path, headers={"Host": host}).status, 403, host)
            for path in ("/turns", "/realtime/session", "/login"):
                self.assertEqual(app.post(path, {"side": "deaf"}, headers={"Host": host, "Origin": "https://" + host})[0], 403)
        self.assertEqual(stub.requests, [])

    def test_other_websites_can_do_nothing(self):
        stub = self.stub()
        app = self.app(stub)
        port = app.address.rpartition(":")[2]
        self.assertEqual(app.app.server.server_address[0], "127.0.0.1")
        for origin in ("http://evil.example", "https://evil.example", "null", "", "http://localhost:1"):
            for path in ("/turns", "/realtime/session", "/login"):
                self.assertEqual(app.post(path, {"side": "deaf"}, headers={"Origin": origin})[0], 403, origin)
        self.assertEqual(stub.requests, [])
        self.assertEqual(app.mint(headers={"Origin": "http://127.0.0.1:" + port, "Host": "127.0.0.1:" + port})[0], 200)

    def test_health_answers_the_hosting_service_and_says_nothing(self):
        app = self.app(self.stub(), access_code=CODE)
        answer = app.request("GET", "/health", headers={"Host": "healthcheck.railway.app"})
        self.assertEqual((answer.status, answer.body), (200, b'{"status": "ok"}'))
        self.assertEqual(app.request("HEAD", "/health").body, b"")


class AccessCodeTests(kit.Case):
    def setUp(self):
        self.addCleanup(mock.patch.stopall)
        self.wait = mock.patch.object(server.time, "sleep").start() if self._testMethodName != "test_wrong_codes_take_turns" else None

    def test_nothing_is_reachable_without_the_code(self):
        stub = self.stub()
        app = self.app(stub, access_code=CODE)
        for path in server.PAGES:
            answer = app.request("GET", path)
            self.assertEqual(answer.status, 401)
            self.assertIn(b'id="login"', answer.body)
        for path in [*server.FILES, "/config", "/realtime/config", "/state/deaf", "/state/speaker", "/media/1/avatar.mp4", "/x"]:
            self.assertEqual(app.request("GET", path).status, 200 if path in server.BEFORE_LOGIN else 401, path)
        for path in ("/turns", "/turns/1/recording", "/turns/1/approve", "/turns/1/cancel", "/realtime/session", "/x"):
            status, answer = app.post(path, {"side": "deaf", "text": "x"})
            self.assertEqual((status, answer["error"]["code"]), (401, "code_needed"), path)
        for cookie in ("koehashi_pass=", "koehashi_pass=" + CODE, "koehashi_pass=x", "other=1", "koehashi_pass=\u00e9"):
            self.assertEqual(app.request("GET", "/config", headers={"Cookie": cookie}).status, 401)
        self.assertEqual((stub.requests, app.record()["turns"]), ([], []))

    def test_the_code_opens_everything(self):
        stub = self.stub()
        app = self.app(stub, access_code=CODE)
        for wrong in ("", "wrong", CODE + " ", CODE.upper(), None, 5, ["x"], "\u00e9", "\ud83d"):
            answer = app.enter(wrong)
            self.assertEqual((answer.status, answer.headers["Set-Cookie"]), (403, None))
        self.assertEqual(app.post("/login", raw=b"not json")[0], 400)
        answer = app.enter(CODE)
        self.assertEqual(answer.status, 200)
        self.assertRegex(answer.headers["Set-Cookie"], r"^koehashi_pass=[\w-]{40,}; Path=/; HttpOnly; SameSite=Lax$")
        self.assertEqual(app.mint()[0], 200)
        app.speak()
        self.assertEqual(app.record()["turns"][0]["status"], "completed")

    def test_over_https_the_cookie_stays_on_https(self):
        app = self.app(allowed_hosts=["koehashi.example"], access_code=CODE)
        answer = app.request("POST", "/login", json.dumps({"code": CODE}).encode(),
                             {"Host": "koehashi.example", "Origin": "https://koehashi.example"})
        self.assertTrue(answer.headers["Set-Cookie"].endswith("; Secure"))

    def test_another_server_does_not_accept_the_same_cookie(self):
        first, second = self.app(access_code=CODE), self.app(access_code=CODE)
        first.enter(CODE)
        second.cookie = first.cookie
        self.assertEqual(second.request("GET", "/config").status, 401)

    def test_the_code_is_never_shown_or_kept(self):
        out, stdout, stderr = self.folder(), io.StringIO(), io.StringIO()
        app = self.app(access_code=CODE, save=lambda text: self.saved.append(text))
        self.saved = []
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            answers = [app.enter("wrong"), app.enter(CODE)]
            app.speak()
            answers += [app.request("GET", path) for path in [*STATIC, "/config", "/realtime/config", "/state/deaf"]]
            with mock.patch.object(server.App, "close"), mock.patch.object(server.Server, "serve_forever"):
                started = []
                real = server.App
                with mock.patch.object(server, "App", side_effect=lambda *a: started.append(real(*a)) or started[0]):
                    server.main(["--host", "0.0.0.0", "--port", "0", "--access-code", CODE, "--out", str(out)], {}, no_user_env)
            started[0].server.server_close()
            started[0].stand_in.close()
        self.assertIn("Access code: required", stdout.getvalue())
        seen = stdout.getvalue() + stderr.getvalue() + "".join(self.saved)
        seen += "".join(str(a.headers) + a.body.decode("utf-8") for a in answers)
        self.assertNotIn(CODE, seen)

    def test_wrong_codes_take_turns(self):
        with mock.patch.object(server, "WRONG_CODE_SECONDS", 0.15):
            app = self.app(access_code=CODE)
            started = time.monotonic()
            threads = [threading.Thread(target=app.enter, args=("guess %d" % n,)) for n in range(6)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertGreaterEqual(time.monotonic() - started, 0.9)

    def test_without_a_code_no_login_is_needed(self):
        app = self.app()
        self.assertEqual(app.request("GET", "/config").status, 200)
        self.assertEqual(app.enter("").status, 403)


class ServedTests(kit.Case):
    def test_pages_hold_no_secret_and_each_gets_only_its_device(self):
        stub = self.stub()
        app = self.app(stub)
        paths = [p for p in STATIC if p != "/realtime-mock.js"] + ["/config", "/realtime/config", "/health", "/state/deaf"]
        served = {path: app.request("GET", path) for path in paths}
        for path, answer in served.items():
            self.assertEqual(answer.status, 200, path)
            for needle in (MOCK_KEY, KEY_NAME, "s8k_" + "sk_", "api.sign-speak"):
                self.assertNotIn(needle.encode(), answer.body, path)
            policy = answer.headers["Content-Security-Policy"]
            self.assertIn("default-src 'none'", policy)
            self.assertIn("connect-src 'self' %s;" % stub.origin if path == "/realtime" else "connect-src 'self';", policy)
            devices = {"/deaf": "camera=(self), microphone=()", "/realtime": "camera=(self), microphone=()",
                       "/speaker": "camera=(), microphone=(self)"}.get(path, "camera=(), microphone=()")
            self.assertEqual(answer.headers["Permissions-Policy"], devices, path)
            self.assertEqual((answer.headers["Cache-Control"], answer.headers["X-Content-Type-Options"]), ("no-store", "nosniff"))
            self.assertNotIn("Python", answer.headers["Server"])
        titles = [served[p].body.split(b"<title>")[1].split(b"</title>")[0] for p in server.PAGES]
        self.assertEqual(len(set(titles)), 4)

    def test_mock_code_is_served_only_in_mock_mode(self):
        self.assertEqual(self.app(self.stub()).request("GET", "/realtime-mock.js").status, 404)
        app = self.app()
        self.assertEqual(app.request("GET", "/realtime-mock.js").status, 200)
        self.assertIn("connect-src 'self';", app.request("GET", "/realtime").headers["Content-Security-Policy"])

    def test_only_listed_files_are_served(self):
        app = self.app()
        for path in ("/server.py", "/../server.py", "/%2e%2e/server.py", "/static/index.html", "/index.html", "/login.html",
                     "/runs/record.json", "/realtime/session", "/turns", "/login"):
            self.assertEqual(app.request("GET", path).status, 404, path)
        listed = {name for name in (*server.PAGES.values(), *server.FILES.values(), "login.html")}
        self.assertEqual(listed, {file.name for file in server.STATIC_DIR.iterdir()})

    def test_odd_sizes_are_refused(self):
        app = self.app()
        self.assertEqual(app.post("/realtime/session", raw=b"x" * 20000)[0], 413)
        self.assertEqual(app.mint(b"\xff not json")[0], 200)
        for length in ("-5", "abc", "9" * 30):
            # No body: the server cannot know how much to read, and would close the connection on the rest.
            self.assertIn(app.post("/turns", raw=b"", headers={"Content-Length": length})[0], (400, 413), length)


class ProgramTests(kit.Case):
    def start(self, folder, *args, signal=None, **environ):
        """The real program. It sends itself the signal when its input closes."""
        code = ("import signal, sys, threading; from app import server; "
                "threading.Thread(target=lambda: (sys.stdin.read(), signal.raise_signal(signal.%s)), daemon=True).start(); "
                "sys.exit(server.main())" % signal)
        run = ["-c", code] if signal else ["-m", "app.server"]
        proc = subprocess.Popen([sys.executable, "-B", *run, "--port", "0", "--out", str(folder / "run"), *args],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                                cwd=str(kit.ROOT), env=dict(os.environ, KOEHASHI_KEY_SOURCE="process", **environ))
        for clean in (proc.stdin.close, proc.stdout.close, lambda: proc.wait(10), proc.kill):
            self.addCleanup(clean)
        line = proc.stdout.readline()
        return proc, line, kit.Site(line.split("Open ")[1].strip().rstrip("/"))

    def test_mock_runs_and_saves_only_the_text_record(self):
        folder = self.folder()
        _proc, line, app = self.start(folder)
        self.assertIn("MOCK mode", line)
        app.speak()
        app.sign()
        self.assertEqual([p.name for p in (folder / "run").iterdir()], ["record.json"])
        record = json.loads((folder / "run" / "record.json").read_bytes())
        self.assertEqual((record["mock"], [t["status"] for t in record["turns"]]), (True, ["completed", "review"]))

    def test_stopping_cancels_the_turn_and_deletes_the_upload(self):
        for signal in ("SIGINT", "SIGTERM"):
            with self.subTest(signal=signal):
                stub, folder = self.stub(outcomes={"recognition": ("in_progress", "")}), self.folder()
                proc, line, app = self.start(folder, "--live", signal=signal,
                                             **{KEY_NAME: MOCK_KEY, "SIGN_SPEAK_BASE_URL": stub.base_url})
                self.assertIn("LIVE mode", line)
                app.record_turn("deaf", VIDEO)
                until(lambda: stub.sent(*CREATE["recognition"]))
                proc.stdin.close()
                self.assertEqual(proc.wait(20), 0)
                said = proc.stdout.read()
                self.assertIn("stopping", said)
                self.assertNotIn(MOCK_KEY, said)
                turn = json.loads((folder / "run" / "record.json").read_bytes())["turns"][0]
                self.assertEqual((turn["status"], turn["cleanup"]["complete"]), ("stopped", True))
                self.assertEqual((stub.deleted, len(stub.files)), (list(stub.files), 1))


if __name__ == "__main__":
    unittest.main()
