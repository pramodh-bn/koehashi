"""Ready for strangers: events of the running server, one conversation for each visitor, and the request limit."""

import contextlib
import io
import json
import re
import sys
import threading
import unittest
from unittest import mock

from app import clip, events, limits, mock_vendor, server, visitors
from app.conversation import Refused

from . import browser, kit
from .kit import CREATE, FAKE_KEY, HEARD, IRIS_TEXT, KEY_NAME, MINT, MOCK_KEY, VIDEO, no_user_env, refuse, until

CODE = "open-sesame-42"
SAMPLE = mock_vendor.CLIP


class Case(kit.Case):
    def app(self, stub=None, **options):
        self.seen = []
        bus = events.EventBus("live" if stub else "mock")
        bus.subscribe(self.seen.append)
        return super().app(stub, emit=bus.emit, **options)

    def told(self, *names):
        """The events so far, without the parts every event has. With names, only those."""
        return [(e["event"], {k: v for k, v in e.items() if k not in ("schema", "v", "seq", "ts", "run", "mode", "event")})
                for e in list(self.seen) if not names or e["event"] in names]

    def names(self):
        return [name for name, _fields in self.told()]

    def visitor(self, app, **headers):
        """Someone with a browser of their own, who has opened a page."""
        return Visitor(app.address, headers)


class Visitor(kit.Site):
    def __init__(self, address, headers):
        super().__init__(address)
        self.extra = headers
        self.set_cookie = self.open()

    def open(self, path="/deaf"):
        answer = self.request("GET", path)
        for cookie in answer.headers.get_all("Set-Cookie") or []:
            self.cookie = cookie.partition(";")[0]
        return answer.headers["Set-Cookie"]

    def request(self, method, path, body=None, headers=None):
        return super().request(method, path, body, {**self.extra, **(headers or {})})


class ServerEventTests(Case):
    def test_page_views_and_logins(self):
        app = self.app(access_code=CODE)
        with mock.patch.object(server, "WRONG_CODE_SECONDS", 0):
            app.request("GET", "/deaf")
            app.enter("guess-the-code")
            app.enter(CODE)
        for path in ("/", "/realtime", "/app.css", "/config", "/none"):
            app.request("GET", path)
        app.request("HEAD", "/deaf")
        self.assertEqual(self.told(), [("login.fail", {}), ("login.ok", {}), ("page.view", {"path": "/"}),
                                       ("page.view", {"path": "/realtime"})])

    def test_a_whole_exchange(self):
        app = self.app(self.stub())
        app.speak()
        number = app.sign()
        app.post("/turns/%d/approve" % number, {"text": "I corrected this"})
        app.wait("idle")
        app.post("/turns/%d/approve" % app.sign(), {"text": IRIS_TEXT + " "})
        app.wait("idle")
        app.post("/turns/%d/cancel" % app.sign())
        signed = ["turn.received", "cleanup.done", "turn.completed"]
        self.assertEqual(self.names(), ["turn.received", "reply.sent", "cleanup.done", "turn.completed",
                                        *signed, "signer.approved", "turn.spoken", *signed, "signer.approved", "turn.spoken",
                                        *signed, "signer.discarded"])
        told = dict(reversed(self.told()))
        self.assertEqual(told["turn.received"], {"side": "speaker", "bytes": len(kit.wav())})
        self.assertEqual(told["reply.sent"], {"chars": len(HEARD)})
        self.assertEqual(told["cleanup.done"], {"deleted": 1, "failed": 0})
        speaker, deaf = [f for _n, f in self.told("turn.completed")][:2]
        self.assertEqual((speaker["side"], speaker["relative_score"], speaker["billed_seconds"], speaker["cost_usd"]),
                         ("speaker", None, 6.0, 0.0205))
        self.assertEqual({k: v for k, v in deaf.items() if k != "stop_to_final_ms"},
                         {"side": "deaf", "relative_score": 0.64, "billed_seconds": 3.0, "cost_usd": 0.00625, "empty": False})
        self.assertTrue(0 < deaf["stop_to_final_ms"] < 20000)
        self.assertEqual([f["edited"] for _n, f in self.told("signer.approved")], [True, False])
        self.assertGreater(told["turn.spoken"]["billed_seconds"], 0)

    def test_failures_cancellations_and_empty_text(self):
        app = self.app(self.stub({CREATE["avatar"]: [refuse(402, "insufficient_credits")], ("DELETE", ".*"): [refuse(404, "x")]}))
        app.speak()
        self.assertEqual(self.told("turn.failed"), [("turn.failed", {"side": "speaker", "hop": "avatar", "code": "insufficient_credits"})])
        self.assertEqual(self.told("turn.completed"), [])
        self.assertEqual(self.names()[1], "reply.sent")  # its text was shown all the same

        app = self.app(self.stub(outcomes={"recognition": ("completed", " ")}))
        app.sign()
        self.assertTrue(self.told("turn.completed")[0][1]["empty"])

        stub = self.stub(outcomes={"recognition": ("in_progress", "")})
        app = self.app(stub)
        number = app.record_turn("deaf")
        until(lambda: stub.sent(*CREATE["recognition"]))
        app.post("/turns/%d/cancel" % number)
        app.wait("idle")
        app.post("/turns/%d/cancel" % app.post("/turns", {"side": "deaf"})[1]["turn"])
        self.assertEqual(self.told("turn.canceled", "turn.completed", "turn.failed"),
                         [("turn.canceled", {"side": "deaf", "phase": "working"}), ("turn.canceled", {"side": "deaf", "phase": "recording"})])

    def test_real_time_sessions_and_live_limits(self):
        stub = kit.LiveStub({MINT: [refuse(402, "insufficient_credits")]})
        self.addCleanup(stub.close)
        app = self.app(stub, max_live_sessions=1, max_live_turns=1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual([app.mint()[0] for _ in range(3)], [502, 200, 429])
        app.speak()
        self.assertEqual(app.post("/turns", {"side": "deaf"})[0], 429)
        self.assertEqual(self.told("realtime.session_failed", "realtime.session_opened", "limit.reached"),
                         [("realtime.session_failed", {"code": "no_credit"}), ("realtime.session_opened", {}),
                          ("limit.reached", {"limit": "live_sessions"}), ("limit.reached", {"limit": "live_turns"})])


class PageEventTests(Case):
    GOOD = {"event": "record.start", "path": "/deaf"}

    def test_a_page_can_report_and_others_cannot(self):
        app = self.app(access_code=CODE)
        self.assertEqual(app.post("/events", self.GOOD)[0], 401)
        app.enter(CODE)
        self.seen.clear()
        for origin in ("https://evil.example", "null", ""):
            self.assertEqual(app.post("/events", self.GOOD, headers={"Origin": origin})[0], 403)
        for raw, status in ((b"", 400), (b"{", 400), (b'{"event":"login.ok"}', 400), (b'{"event":"x","path":"/deaf"}', 400),
                            (json.dumps({**self.GOOD, "text": "x"}).encode(), 400), (b" " * 600, 413)):
            self.assertEqual(app.post("/events", raw=raw)[0], status, raw)
        self.assertEqual(self.seen, [])
        self.assertEqual(app.post("/events", self.GOOD)[0], 202)
        self.assertEqual(self.told(), [("record.start", {"path": "/deaf"})])


class PrivacyTests(Case):
    def test_no_text_media_code_key_or_link_reaches_an_event(self):
        folder, out, err = self.folder(), io.StringIO(), io.StringIO()
        canaries = ["CANARY-HEARD", "CANARY-IRIS", "CANARY-APPROVED", "CANARY-NOTE", "canary-clip", CODE, MOCK_KEY, FAKE_KEY,
                    "s8k_", "http", "Bearer", "127.0.0.1", "localhost", "file_mock", "CANARY-MEDIA"]
        stub = self.stub(outcomes={"transcription": ("completed", "CANARY-HEARD"), "recognition": ("completed", "CANARY-IRIS")})
        bus = events.EventBus("live")
        printer = events.EventPrinter(out)
        bus.subscribe(events.EventLog(folder))
        bus.subscribe(printer)
        app = kit.Case.app(self, stub, emit=bus.emit, access_code=CODE)
        with mock.patch.object(server, "WRONG_CODE_SECONDS", 0), contextlib.redirect_stderr(err):
            app.enter("CANARY-CODE")
            app.enter(CODE)
            app.request("GET", "/deaf?x=CANARY-QUERY")
            app.speak()
            number = app.record_turn("deaf", VIDEO + b"CANARY-MEDIA")
            app.wait("review")
            app.post("/turns/%d/approve" % number, {"text": "CANARY-APPROVED"})
            app.wait("idle")
            app.mint()
            app.post("/events", {"event": "realtime.session_closed", "path": "/realtime", "reason": "CANARY-REASON"})
            app.post("/events", {"event": "CANARY-NAME", "path": "/realtime"})
        video = self.folder() / "canary-clip.mp4"
        video.write_bytes(SAMPLE.read_bytes())
        with mock.patch.dict("os.environ", KOEHASHI_EVENTS_DIR=str(folder)), contextlib.redirect_stdout(io.StringIO()):
            clip.main([str(video), "--note", "CANARY-NOTE", "--out", str(self.folder() / "run")],
                      {"KOEHASHI_EVENTS_DIR": str(folder)}, no_user_env)
        printer.close()
        written = "".join(p.read_text(encoding="utf-8") for p in folder.glob("*/events.jsonl"))
        self.assertGreater(len(written.splitlines()), 12)
        self.assertIn('"clip.run"', written)
        for text in (written, out.getvalue(), err.getvalue()):
            for canary in canaries:
                self.assertNotIn(canary, text)
            self.assertNotIn("CANARY", text)


class ClipEventTests(kit.Case):
    def run_clip(self, *args, environ=None):
        folder = self.folder()
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            clip.main([str(SAMPLE), "--out", str(self.folder() / "run"), *args],
                      {"KOEHASHI_EVENTS_DIR": str(folder), **(environ or {})}, no_user_env)
        self.assertNotIn("koehashi-event", out.getvalue())  # what a person reads stays readable
        return [json.loads(line) for file in folder.glob("*/events.jsonl") for line in file.read_text().splitlines()]

    def test_a_run_is_one_event(self):
        ran, cleaned = self.run_clip()
        self.assertEqual((ran["event"], ran["mode"], ran["outcome"], ran["billed_seconds"]), ("clip.run", "mock", "completed", 3.0))
        self.assertGreater(ran["cost_usd"], 0)
        self.assertEqual((cleaned["event"], cleaned["deleted"], cleaned["failed"]), ("cleanup.done", 1, 0))

    def test_a_failure_too(self):
        stub = self.stub({CREATE["recognition"]: [refuse(402, "insufficient_credits")]})
        ran, cleaned = self.run_clip("--live", environ={"SIGN_SPEAK_BASE_URL": stub.base_url, KEY_NAME: MOCK_KEY})
        self.assertEqual((ran["mode"], ran["outcome"], ran["relative_score"], ran["cost_usd"]), ("live", "failed", None, None))
        self.assertEqual(cleaned["deleted"], 1)


class VisitorTests(Case):
    def test_strangers_neither_see_nor_block_each_other(self):
        app = self.app(self.stub(), separate=True)
        ann, bo = self.visitor(app), self.visitor(app)
        self.assertNotEqual(ann.cookie, bo.cookie)
        first, second = ann.record_turn("deaf"), bo.record_turn("deaf")  # at the same time
        self.assertEqual((first, second), (1, 1))
        ann.wait("review")
        bo.wait("review")
        self.assertEqual(ann.post("/turns/1/approve", {"text": "ONLY ANN"})[0], 202)
        ann.wait("idle")
        self.assertEqual(bo.state()["phase"], "review")
        for path in ("/state/deaf", "/state/speaker", "/media/1/speech.mp3"):
            self.assertNotIn(b"ONLY ANN", bo.request("GET", path).body)
        self.assertEqual(bo.request("GET", "/media/1/speech.mp3").status, 404)
        self.assertEqual(ann.request("GET", "/media/1/speech.mp3").status, 200)
        self.assertEqual(ann.state("speaker")["turns"][0]["text"], "ONLY ANN")  # her other page

    def test_many_at_once(self):
        app = self.app(self.stub(), separate=True, max_live_turns=40)
        people = [self.visitor(app) for _ in range(8)]

        def talk(n):
            people[n].post("/turns/%d/approve" % people[n].sign(), {"text": "TEXT-%d" % n})
            people[n].wait("idle")
        threads = [threading.Thread(target=talk, args=(n,)) for n in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual([[t["text"] for t in p.state("speaker")["turns"]] for p in people], [["TEXT-%d" % n] for n in range(8)])
        self.assertEqual(len(self.told("turn.completed")), 8)

    def test_a_cookie_is_random_kept_from_the_page_and_made_only_here(self):
        app = self.app(allowed_hosts=["koehashi.example"], separate=True)
        ann = self.visitor(app)
        self.assertRegex(ann.set_cookie, r"^koehashi_visitor=[\w-]{20,}\.[\w-]{40,}; Path=/; HttpOnly; SameSite=Lax$")
        self.assertIsNone(ann.open("/speaker"))  # kept
        ann.speak()
        good = ann.cookie
        name, _, value = good.partition("=")
        for cookie in (None, name + "=", good[:-1], good + "x", name + "=" + value.partition(".")[0], name + "=\u00e9.x", "x=1"):
            ann.cookie = cookie
            self.assertEqual(ann.state()["turns"], [], cookie)
            status, answer = ann.post("/turns", {"side": "deaf"})
            self.assertEqual((status, answer["error"]["code"]), (403, "no_visitor"), cookie)
            self.assertEqual(ann.post("/turns/1/cancel")[0], 409)
        ann.cookie = "other=1; %s; z=2" % good
        self.assertEqual(len(ann.state()["turns"]), 1)
        self.assertEqual(self.app(separate=True).request("GET", "/state/deaf", headers={"Cookie": good}).status, 200)
        secure = Visitor(app.address, {"Host": "koehashi.example", "X-Forwarded-Proto": "https"})
        self.assertTrue(secure.set_cookie.endswith("; Secure"))

    def test_no_cookie_before_the_access_code(self):
        app = self.app(access_code=CODE, separate=True)
        self.assertIsNone(app.request("GET", "/deaf").headers["Set-Cookie"])

    def test_one_shared_conversation_is_still_the_default(self):
        app = self.app()
        ann, bo = self.visitor(app), self.visitor(app)
        self.assertIsNone(ann.set_cookie)
        ann.speak()
        self.assertEqual(len(bo.state()["turns"]), 1)
        self.assertFalse(json.loads(app.request("GET", "/config").body)["separate_visitors"])

    def test_live_turns_are_counted_for_the_whole_server(self):
        app = self.app(self.stub(), separate=True, max_live_turns=2)
        ann, bo = self.visitor(app), self.visitor(app)
        ann.speak()
        self.assertEqual(bo.state()["live_turns_left"], 1)
        bo.speak()
        for who in (ann, bo):
            self.assertEqual((who.post("/turns", {"side": "deaf"})[0], who.state()["live_turns_left"]), (429, 0))

    def test_records_are_kept_apart_and_only_of_live_visitors(self):
        for stub, wanted in ((self.stub(), {"visitor-1", "visitor-2"}), (None, set())):
            kept = {}
            app = self.app(stub, separate=True, save_visitor=lambda visitor, text: kept.update({visitor: json.loads(text)}))
            for _ in range(2):
                self.visitor(app).speak()
            self.assertEqual(set(kept), wanted)
            self.assertTrue(all(len(r["turns"]) == 1 and r["schema"] == "koehashi-conversation-record" for r in kept.values()))


class SeparateTests(unittest.TestCase):
    """The rules without a server."""

    def setUp(self):
        self.clock, self.made, self.told = kit.Clock(), [], []

        def make(_name):
            self.made.append(mock.Mock(**{"view.return_value": {"phase": "idle"}}))
            return self.made[-1]
        self.all = visitors.Separate(make, lambda name, **fields: self.told.append((name, fields)), limit=2, clock=self.clock)
        self.blank = self.made.pop()

    def person(self):
        return self.all.new_cookie(None).partition(";")[0]

    def test_looking_costs_nothing_and_acting_makes_a_conversation(self):
        ann = self.person()
        self.assertIs(self.all.find(ann), self.blank)
        self.assertEqual(self.made, [])
        self.assertIs(self.all.claim(ann), self.made[0])
        self.assertIs(self.all.find(ann), self.made[0])
        self.assertIs(self.all.claim(ann), self.made[0])

    def test_unused_conversations_are_dropped(self):
        ann, bo = self.person(), self.person()
        self.all.claim(ann)
        self.all.claim(bo)
        self.clock.now += visitors.IDLE_SECONDS - 1
        self.all.find(bo)
        self.clock.now += 2
        self.assertIs(self.all.find(ann), self.blank)
        self.made[0].close.assert_called_once_with(0)
        self.assertIs(self.all.find(bo), self.made[1])
        self.all.claim(ann)
        self.assertEqual(len(self.made), 3)

    def test_there_is_a_most_and_nobody_is_pushed_out(self):
        people = [self.person() for _ in range(3)]
        self.all.claim(people[0])
        self.all.claim(people[1])
        with self.assertRaises(Refused) as no:
            self.all.claim(people[2])
        self.assertEqual((no.exception.http_status, no.exception.code), (503, "full"))
        self.assertEqual(self.told, [("limit.reached", {"limit": "conversations"})])
        self.assertIs(self.all.find(people[0]), self.made[0])

    def test_closing_stops_all_before_waiting_for_any(self):
        calls = []
        for person in (self.person(), self.person()):
            self.all.claim(person)
        for n, made in enumerate(self.made):
            made.close.side_effect = lambda wait=90, n=n: calls.append((n, wait > 0))
        self.all.close()
        self.assertEqual(calls, [(0, False), (1, False), (0, True), (1, True)])


class RateLimitTests(Case):
    def test_the_count_is_for_each_address_and_starts_again(self):
        clock = kit.Clock()
        limit = limits.RateLimit(3, clock)
        self.assertEqual([limit.wait("a") for _ in range(3)], [0, 0, 0])
        clock.now += 20
        self.assertEqual((limit.wait("a"), limit.wait("b")), (40, 0))
        clock.now += 40
        self.assertEqual(limit.wait("a"), 0)
        self.assertEqual([limits.RateLimit(0, clock).wait("a") for _ in range(500)], [0] * 500)  # 0 is off

    def test_only_the_first_refusal_is_news(self):
        limit = limits.RateLimit(2, kit.Clock())
        [limit.wait("a") for _ in range(2)]
        news = []
        for _ in range(3):
            limit.wait("a")
            news.append(limit.is_news("a"))
        self.assertEqual(news, [True, False, False])

    def test_parallel_requests_are_all_counted(self):
        limit, waits = limits.RateLimit(50, kit.Clock()), []
        threads = [threading.Thread(target=lambda: [waits.append(limit.wait("a")) for _ in range(20)]) for _ in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(waits.count(0), 50)

    def test_whose_request_it_is(self):
        for peer, header, wanted in (("10.0.0.1", None, "10.0.0.1"), ("10.0.0.1", "203.0.113.9", "203.0.113.9"),
                                     ("10.0.0.1", "junk, 1.2.3.4", "10.0.0.1"), ("10.0.0.1", "", "10.0.0.1"),
                                     ("10.0.0.1", "2001:db8:1:2:3:4:5:6", "2001:db8:1:2::"),  # one home has many of these
                                     ("::ffff:203.0.113.9", None, "203.0.113.9")):
            self.assertEqual(limits.address(peer, header), wanted)

    def test_too_many_requests_are_refused_but_not_the_ones_pages_repeat(self):
        app = self.app(max_requests=6)
        self.assertEqual([app.request("GET", "/config").status for _ in range(6)], [200] * 6)
        for method, path in (("GET", "/"), ("GET", "/app.css"), ("GET", "/none"), ("GET", "/realtime/config"),
                             ("POST", "/turns"), ("POST", "/events"), ("POST", "/login"), ("POST", "/realtime/session")):
            answer = app.request(method, path, b"{}" if method == "POST" else None)
            self.assertEqual((answer.status, json.loads(answer.body)["error"]["code"]), (429, "too_many_requests"), path)
            self.assertTrue(1 <= int(answer.headers["Retry-After"]) <= 60)
        for path in ("/state/deaf", "/state/speaker", "/health"):
            self.assertEqual([app.request("GET", path).status for _ in range(20)], [200] * 20)
        self.assertEqual(self.told("rate_limited"), [("rate_limited", {})])  # said once, or the log would fill up
        self.assertEqual(app.post("/turns/1/recording", raw=VIDEO * 500, kind="video/mp4")[0], 429)  # its body is read

    def test_visitors_behind_a_proxy_are_told_apart_only_if_it_is_named(self):
        for header, wanted in (("X-Real-IP", 200), ("", 429)):
            app = self.app(max_requests=2, client_ip_header=header)
            for _ in range(3):
                app.request("GET", "/config", headers={"X-Real-IP": "203.0.113.1"})
            self.assertEqual(app.request("GET", "/config", headers={"X-Real-IP": "203.0.113.2"}).status, wanted)
            self.assertEqual(app.request("GET", "/config", headers={"X-Real-IP": "203.0.113.1"}).status, 429)


class OptionTests(kit.Case):
    def options(self, *argv, **environ):
        args = server.read_options(list(argv), environ)[1]
        return args.visitors, args.max_requests, args.client_ip_header

    def test_a_server_others_can_reach_keeps_visitors_apart(self):
        self.assertEqual(self.options(), ("shared", 120, ""))
        self.assertEqual(self.options("--host", "0.0.0.0"), ("separate", 120, ""))
        self.assertEqual(self.options("--allowed-host", "a.example"), ("separate", 120, ""))
        self.assertEqual(self.options(RAILWAY_PUBLIC_DOMAIN="a.example"), ("separate", 120, "X-Real-IP"))
        self.assertEqual(self.options("--host", "0.0.0.0", "--visitors", "shared", "--max-requests", "0"), ("shared", 0, ""))
        self.assertEqual(self.options(KOEHASHI_VISITORS="separate", KOEHASHI_MAX_REQUESTS="60", KOEHASHI_CLIENT_IP_HEADER="X-Ip"),
                         ("separate", 60, "X-Ip"))

    def test_the_program_says_how_it_started_and_where_events_go(self):
        folder, out = self.folder(), io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(server.Server, "serve_forever", side_effect=KeyboardInterrupt):
            server.main(["--port", "0", "--host", "0.0.0.0", "--access-code", CODE, "--out", str(self.folder())],
                        {"KOEHASHI_EVENTS_DIR": str(folder)}, no_user_env)
        said = out.getvalue()
        self.assertIn("events", said)
        event = json.loads(next(line for line in said.splitlines() if line.startswith("{")))
        self.assertEqual({k: event[k] for k in ("event", "mode", "access_code", "separate_visitors", "max_live_turns",
                                                "max_live_sessions", "max_session_seconds", "max_requests")},
                         {"event": "server.start", "mode": "mock", "access_code": True, "separate_visitors": True, "max_live_turns": 10,
                          "max_live_sessions": 5, "max_session_seconds": 120, "max_requests": 120})
        file, = folder.glob("*/events.jsonl")
        self.assertRegex(file.parent.name, r"^\d{4}-\d\d-\d\d$")
        self.assertEqual(json.loads(file.read_text()), event)


class BrowserTests(unittest.TestCase):
    @unittest.skipUnless(browser.find_browser(), "no Chrome or Edge")
    def test_events_and_visitors_in_a_browser(self):
        from .test_repository import PageTests
        PageTests.run_suite(self, sys.executable, "-B", "-m", "tests.browser_events")


if __name__ == "__main__":
    unittest.main()
