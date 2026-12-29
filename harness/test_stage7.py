#!/usr/bin/env python3
"""Stage 7 tests: the Sign-Speak round trip, against a local stand-in.

Offline. Every key is made up, and the key saved on this computer is never read:
each test passes its own key source.

    python -m unittest harness.test_stage7
"""

import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STAGE7 = ROOT / "stage-7"
for folder in (str(HERE), str(STAGE7)):
    if folder not in sys.path:
        sys.path.append(folder)
import mock_signspeak  # noqa: E402
import report  # noqa: E402
import roundtrip  # noqa: E402
import vendor  # noqa: E402

FAKE_KEY = "s8k_" + "sk_" + "fake0test0value"
KEY_NAME = roundtrip.signspeak.KEY_NAME
IRIS_TEXT = "ZZ-IRIS-STUB-ONLY 42"
TEXT = "Good morning. How are you?"


def no_user_env(_name):
    raise AssertionError("the Windows User environment must not be read here")


class Stub(mock_signspeak.MockSignSpeak):
    """The stand-in, with trouble on demand.

    trouble: {(method, path pattern): [reply, ...]}; replies are used up in
    order, then the stand-in answers normally. None means no answer at all.
    """

    def __init__(self, trouble=None, outcomes=None):
        self.trouble = {k: list(v) for k, v in (trouble or {}).items()}
        self.outcomes = outcomes or {}
        super().__init__()

    def reply(self, method, path, headers, body):
        for (wanted, pattern), replies in self.trouble.items():
            if method == wanted and re.fullmatch(pattern, path) and replies:
                answer = replies.pop(0)
                if answer != "normal":
                    return answer
        return super().reply(method, path, headers, body)

    def outcome(self, kind, text):
        return self.outcomes.get(kind) or super().outcome(kind, text)

    def sent(self, method, pattern):
        return [r for r in self.requests if r[0] == method and re.fullmatch(pattern, r[1])]


class Clock:
    def __init__(self):
        self.now, self.waits = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


CREATE = {"speech": ("POST", "/v1/audio/speech"), "transcription": ("POST", "/v1/audio/transcriptions"),
          "avatar": ("POST", "/v1/sign/generations"), "recognition": ("POST", "/v1/sign/translations")}
ORDER = list(CREATE)


class Case(unittest.TestCase):
    def stub(self, trouble=None, outcomes=None):
        stub = Stub(trouble, outcomes)
        self.addCleanup(stub.close)
        return stub

    def go(self, stub, text=TEXT, **client_options):
        self.clock = Clock()
        client = vendor.Client(mock_signspeak.MOCK_KEY, stub.base_url, sleep=self.clock.sleep, clock=self.clock,
                               **client_options)
        trip = roundtrip.RoundTrip(client, text, mock=False)
        record = trip.run()
        self.media = trip.media
        report.page(record, trip.media)  # must cope with every outcome
        report.summary(record)
        return record

    def folder(self):
        folder = tempfile.mkdtemp(prefix="stage7-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        return Path(folder)

    def command(self, *args, environ=None, reader=no_user_env, out=None):
        """(exit code, stdout, stderr, result folder)"""
        out = out or self.folder() / "run"
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = roundtrip.main(["--out", str(out), *args], environ or {}, reader)
            except SystemExit as stop:
                code = stop.code
        return code, stdout.getvalue(), stderr.getvalue(), out

    def assert_stops_at(self, record, name):
        at = ORDER.index(name)
        self.assertEqual([h["status"] for h in record["hops"]],
                         ["completed"] * at + ["failed"] + ["not_run"] * (3 - at))
        self.assertEqual(record["status"], "failed")
        self.assertIsNone(record["recognized_text"])

    def assert_nothing_left(self, stub, record):
        self.assertEqual(sorted(stub.deleted), sorted(stub.files))
        self.assertTrue(record["cleanup"]["complete"])


class ChainTests(Case):
    def test_requests_have_the_documented_shape_and_order(self):
        stub = self.stub()
        record = self.go(stub)
        self.assertEqual(record["status"], "completed")
        self.assertEqual([r[1] for r in stub.requests if r[0] == "POST"],
                         ["/v1/audio/speech", "/v1/files", "/v1/audio/transcriptions", "/v1/sign/generations",
                          "/v1/files", "/v1/sign/translations"])
        bodies = {name: json.loads(stub.sent(*CREATE[name])[0][3]) for name in ORDER}
        self.assertEqual(bodies, {
            "speech": {"input": TEXT, "voice": "default-female"},
            "transcription": {"model": "asr.1", "input": {"file_id": "file_mock1"}, "language": "en"},
            "avatar": {"model": "slg.3.md", "input": {"text": TEXT}, "avatar": "default-female"},
            "recognition": {"model": "iris.5.glance", "input": {"file_id": "file_mock2"}, "response_format": "json"}})
        for _method, path, headers, _body in stub.requests:
            self.assertNotIn("Sign-Speak-Beta", headers)
            self.assertEqual("Authorization" in headers, not path.startswith("/download/"))
            self.assertNotIn("koehashi", json.dumps(headers).lower())

    def test_iris_text_is_shown_exactly_and_iris_never_gets_the_sentence(self):
        stub = self.stub(outcomes={"transcription": ("completed", "HEARD DIFFERENTLY"),
                                   "recognition": ("completed", IRIS_TEXT)})
        record = self.go(stub)
        self.assertEqual((record["original_text"], record["heard_text"], record["recognized_text"]),
                         (TEXT, "HEARD DIFFERENTLY", IRIS_TEXT))
        self.assertEqual(json.loads(stub.sent(*CREATE["avatar"])[0][3])["input"], {"text": "HEARD DIFFERENTLY"})
        create = stub.sent(*CREATE["recognition"])[0]
        upload = stub.sent("POST", "/v1/files")[1]
        around_the_video = upload[3].replace(self.media["avatar.mp4"], b"")
        for sentence in (TEXT, "HEARD DIFFERENTLY"):
            for sent in (create[3], json.dumps(create[2]).encode(), around_the_video, json.dumps(upload[2]).encode()):
                self.assertNotIn(sentence.encode(), sent)
        page = report.page(record, self.media)
        result = page.split("5. What IRIS 5 recognized")[1].split("</section>")[0]
        self.assertIn('<p class="text">%s</p>' % IRIS_TEXT, result)
        self.assertNotIn(TEXT, result)

    def test_the_sentence_travels_only_through_the_media(self):
        stub = self.stub()
        real = stub._speech
        stub._speech = lambda body: (200, mock_signspeak.silent_mp3("OTHER WORDS")[0]) if real(body)[0] == 200 else None
        record = self.go(stub)
        self.assertEqual((record["heard_text"], record["recognized_text"]), ("OTHER WORDS", "[mock] OTHER WORDS"))

    def test_record_has_times_statuses_usage_and_cost(self):
        stub = self.stub()
        record = self.go(stub)
        for hop in record["hops"]:
            self.assertTrue(hop["started_at"] and hop["ended_at"] and hop["calls"], hop["hop"])
            self.assertGreaterEqual(hop["duration_ms"], 0)
            self.assertAlmostEqual(hop["estimated_cost_usd"], hop["billed_seconds"] / 60 * roundtrip.RATES[hop["hop"]], 6)
        for hop in record["hops"][1:]:
            self.assertEqual([s["status"] for s in hop["job"]["statuses"]], ["queued", "in_progress", "completed"])
            self.assertTrue(hop["job"]["id"])
        for name in ("transcription", "recognition"):
            file = next(h for h in record["hops"] if h["hop"] == name)["file"]
            self.assertEqual([s["status"] for s in file["statuses"]], ["processing", "ready"])
        self.assertTrue(record["cost_is_complete"])
        self.assertAlmostEqual(record["estimated_cost_usd"], sum(h["estimated_cost_usd"] for h in record["hops"]), 5)
        self.assert_nothing_left(stub, record)

    def test_empty_answers(self):
        record = self.go(self.stub(outcomes={"recognition": ("completed", "")}))
        self.assertEqual((record["status"], record["recognized_text"]), ("completed", ""))
        self.assertIn("Sign-Speak returned no text", report.page(record, self.media))
        stub = self.stub(outcomes={"transcription": ("completed", "  ")})
        record = self.go(stub)
        self.assert_stops_at(record, "transcription")
        self.assertEqual(record["hops"][1]["error"]["code"], "no_text")
        self.assert_nothing_left(stub, record)

    def test_runaway_transcription_is_not_sent_to_the_avatar(self):
        stub = self.stub(outcomes={"transcription": ("completed", "word " * 200)})
        record = self.go(stub)
        self.assertEqual(record["hops"][1]["error"]["code"], "text_too_long")
        self.assertEqual(stub.sent(*CREATE["avatar"]), [])


class FailureTests(Case):
    def test_refusals_stop_the_chain_and_are_not_repeated(self):
        for name in ORDER:
            for status in (400, 401, 402, 403, 404, 409, 413, 422):
                with self.subTest(hop=name, status=status):
                    stub = self.stub({CREATE[name]: [mock_signspeak.refuse(status, "some_code")] * 9})
                    record = self.go(stub)
                    self.assert_stops_at(record, name)
                    error = record["hops"][ORDER.index(name)]["error"]
                    self.assertEqual((error["code"], error["http_status"]), ("some_code", status))
                    self.assertEqual(len(stub.sent(*CREATE[name])), 1)
                    self.assert_nothing_left(stub, record)

    def test_busy_replies_are_retried_a_few_times(self):
        for name in ORDER:
            for status in (429, 503):
                with self.subTest(hop=name, status=status):
                    busy = mock_signspeak.refuse(status, "busy")
                    self.assertEqual(self.go(self.stub({CREATE[name]: [busy, busy]}))["status"], "completed")
                    stub = self.stub({CREATE[name]: [busy] * 9})
                    self.assert_stops_at(self.go(stub), name)
                    self.assertEqual(len(stub.sent(*CREATE[name])), 3)

    def test_used_up_quota_is_not_retried(self):
        stub = self.stub({CREATE["avatar"]: [mock_signspeak.refuse(429, "quota_exceeded")] * 9})
        self.assert_stops_at(self.go(stub), "avatar")
        self.assertEqual(len(stub.sent(*CREATE["avatar"])), 1)

    def test_retry_after_is_respected_up_to_a_limit(self):
        code, body = mock_signspeak.refuse(429, "rate_limited")
        self.assertEqual(self.go(self.stub({CREATE["avatar"]: [(code, body, {"Retry-After": "17"})]}))["status"], "completed")
        self.assertIn(17.0, self.clock.waits)
        stub = self.stub({CREATE["avatar"]: [(code, body, {"Retry-After": "3600"})]})
        self.assert_stops_at(self.go(stub), "avatar")
        self.assertEqual(len(stub.sent(*CREATE["avatar"])), 1)

    def test_unclear_failures_are_repeated_only_when_they_cannot_bill_twice(self):
        for trouble in (None, mock_signspeak.refuse(500, "internal_error")):
            for name in ORDER[1:]:
                with self.subTest(hop=name, trouble=trouble):
                    stub = self.stub({CREATE[name]: [trouble, trouble]})
                    self.assertEqual(self.go(stub)["status"], "completed")
                    keys = {r[2]["Idempotency-Key"] for r in stub.sent(*CREATE[name])}
                    self.assertEqual((len(stub.sent(*CREATE[name])), len(keys)), (3, 1))
            stub = self.stub({CREATE["speech"]: [trouble] * 9})
            self.assert_stops_at(self.go(stub), "speech")
            self.assertEqual(len(stub.sent(*CREATE["speech"])), 1)

    def test_lost_answer_to_a_job_request_does_not_create_a_second_job(self):
        stub = self.stub()
        answer, lost = stub.reply, []

        def lose_first(method, path, headers, body):
            result = answer(method, path, headers, body)
            if (method, path) == CREATE["avatar"] and not lost:
                lost.append(result)
                return None
            return result
        stub.reply = lose_first
        self.assertEqual(self.go(stub)["status"], "completed")
        self.assertEqual(sum(j["kind"] == "avatar" for j in stub.jobs.values()), 1)

    def test_unusable_replies(self):
        for name in ORDER[1:]:
            for raw in (b"not json", b"[]", b"{}", b'{"id": "../files", "status": "queued"}', b"\xff\xfe"):
                with self.subTest(hop=name, raw=raw):
                    stub = self.stub({CREATE[name]: [(202, raw)]})
                    record = self.go(stub)
                    self.assert_stops_at(record, name)
                    self.assertEqual(record["hops"][ORDER.index(name)]["error"]["code"], "bad_response")
                    self.assert_nothing_left(stub, record)
        self.assert_stops_at(self.go(self.stub({CREATE["speech"]: [(200, b"")]})), "speech")

    def test_failed_and_canceled_jobs(self):
        for name in ORDER[1:]:
            for status, code in (("failed", "processing_failed"), ("canceled", "job_canceled")):
                with self.subTest(hop=name, status=status):
                    stub = self.stub(outcomes={name: (status, "")})
                    record = self.go(stub)
                    self.assert_stops_at(record, name)
                    self.assertEqual(record["hops"][ORDER.index(name)]["error"]["code"], code)
                    self.assertFalse(record["cost_is_complete"])
                    self.assert_nothing_left(stub, record)

    def test_job_that_never_ends_is_canceled(self):
        for name in ORDER[1:]:
            with self.subTest(hop=name):
                stub = self.stub(outcomes={name: ("in_progress", "")})
                record = self.go(stub)
                self.assert_stops_at(record, name)
                hop = record["hops"][ORDER.index(name)]
                self.assertEqual((hop["error"]["code"], hop["job"]["cancel_http_status"]), ("timed_out", 200))
                self.assertLess(self.clock.now, vendor.JOB_SECONDS + 30)
                self.assert_nothing_left(stub, record)

    def test_job_is_canceled_when_polling_breaks(self):
        stub = self.stub({("GET", "/v1/sign/generations/.*"): [mock_signspeak.refuse(401, "invalid_api_key")]})
        record = self.go(stub)
        self.assert_stops_at(record, "avatar")
        self.assertEqual(record["hops"][2]["job"]["cancel_http_status"], 200)

    def test_rejected_and_never_ready_files(self):
        rejected = {"id": "file_mock1", "status": "rejected", "error": {"code": "unsupported_media", "message": "x"}}
        stub = self.stub({("GET", "/v1/files/file_mock1"): [(200, rejected)]})
        record = self.go(stub)
        self.assert_stops_at(record, "transcription")
        self.assertEqual(record["hops"][1]["error"]["code"], "unsupported_media")
        self.assertEqual(stub.sent(*CREATE["transcription"]), [])
        self.assert_nothing_left(stub, record)
        waiting = (200, {"id": "file_mock1", "status": "processing"})
        stub = self.stub({("GET", "/v1/files/file_mock1"): [waiting] * 999})
        record = self.go(stub)
        self.assertEqual(record["hops"][1]["error"]["code"], "timed_out")
        self.assert_nothing_left(stub, record)

    def test_upload_with_no_answer_is_reported_as_possibly_left_behind(self):
        stub = self.stub({("POST", "/v1/files"): [None]})
        record = self.go(stub)
        self.assert_stops_at(record, "transcription")
        self.assertEqual(len(stub.sent("POST", "/v1/files")), 1)
        self.assertFalse(record["cleanup"]["complete"])
        self.assertIn("WARNING", report.summary(record))
        record = self.go(self.stub({("POST", "/v1/files"): [mock_signspeak.refuse(402, "insufficient_credits")]}))
        self.assertTrue(record["cleanup"]["complete"])

    def test_failed_delete_is_retried_then_reported(self):
        busy = mock_signspeak.refuse(503, "overloaded")
        stub = self.stub({("DELETE", "/v1/files/file_mock1"): [busy, None]})
        self.assert_nothing_left(stub, self.go(stub))
        stub = self.stub({("DELETE", "/v1/files/file_mock1"): [mock_signspeak.refuse(403, "no")]})
        record = self.go(stub)
        self.assertEqual(record["status"], "completed")
        self.assertFalse(record["cleanup"]["complete"])
        self.assertIn("file_mock1", report.summary(record))
        self.assertEqual(stub.deleted, ["file_mock2"])

    def test_download_problems(self):
        for reply in (mock_signspeak.refuse(403, "expired"), (200, b""), (302, b"", {"Location": "/download/x"})):
            stub = self.stub({("GET", "/download/.*"): [reply]})
            record = self.go(stub)
            self.assert_stops_at(record, "avatar")
            self.assertEqual(len(stub.sent("GET", "/download/.*")), 1)
            self.assertIsNotNone(record["hops"][2]["estimated_cost_usd"])  # the avatar was made and billed
            self.assert_nothing_left(stub, record)

    def test_only_safe_download_links_are_opened(self):
        stub = self.stub()
        live = vendor.Client(FAKE_KEY, roundtrip.signspeak.OFFICIAL_BASE_URL)
        local = vendor.Client(FAKE_KEY, stub.base_url)
        with mock.patch.object(vendor.Client, "_send", side_effect=AssertionError("a request was made")):
            for client, url in ((live, "http://example.com/a"), (live, "http://127.0.0.1/a"), (local, "http://example.com/a"),
                                (live, "file:///c:/x"), (live, "https://user@example.com/"), (live, "https:///x"),
                                (live, "https://[bad/"), (live, "https://e.com/a b"), (live, None), (live, 5)):
                with self.subTest(url=url), self.assertRaises(vendor.VendorError) as caught:
                    client.download(url)
                self.assertEqual(caught.exception.code, "bad_download_link")

    def test_too_much_data_is_refused(self):
        with mock.patch.object(vendor, "MAX_BYTES", 5000):
            record = self.go(self.stub())
        self.assertIn("too_large", [h["error"]["code"] for h in record["hops"] if h["error"]])

    def test_stopping_cancels_the_job_and_deletes_the_file(self):
        stub = self.stub(outcomes={"recognition": ("in_progress", "")})
        clock = Clock()

        def sleep(seconds):
            clock.sleep(seconds)
            if stub.sent(*CREATE["recognition"]):
                raise KeyboardInterrupt
        client = vendor.Client(mock_signspeak.MOCK_KEY, stub.base_url, sleep=sleep, clock=clock)
        record = roundtrip.RoundTrip(client, TEXT, mock=False).run()
        self.assertEqual((record["status"], record["hops"][3]["status"]), ("stopped", "stopped"))
        self.assertEqual(record["hops"][3]["job"]["cancel_http_status"], 200)
        self.assert_nothing_left(stub, record)

    def test_a_bug_still_deletes_the_file(self):
        stub = self.stub()
        client = vendor.Client(mock_signspeak.MOCK_KEY, stub.base_url, sleep=lambda s: None)
        trip = roundtrip.RoundTrip(client, TEXT, mock=False)
        with mock.patch.object(trip, "_text", side_effect=RuntimeError("bug")), self.assertRaises(RuntimeError):
            trip.run()
        self.assertEqual(trip.record["status"], "crashed")
        self.assert_nothing_left(stub, trip.record)


class CommandTests(Case):
    def live(self, stub, *args, **environ):
        env = {"SIGN_SPEAK_BASE_URL": stub.base_url, KEY_NAME: FAKE_KEY}
        env.update(environ)
        with mock.patch.object(mock_signspeak, "MOCK_KEY", FAKE_KEY), \
                mock.patch.object(vendor.Client.__init__, "__defaults__", (0.01,) + vendor.Client.__init__.__defaults__[1:]):
            return self.command("--live", *args, environ=env)

    def test_default_is_the_stand_in_even_with_a_key_present(self):
        opened = []
        real = vendor.Client._send
        with mock.patch.object(vendor.Client, "_send", lambda self, m, url, h, b: opened.append((url, h)) or real(self, m, url, h, b)):
            code, stdout, _err, out = self.command(environ={KEY_NAME: FAKE_KEY, "SIGN_SPEAK_BASE_URL": "https://example.com"})
        self.assertEqual(code, 0)
        self.assertTrue(opened and all(url.startswith("http://127.0.0.1:") for url, _h in opened))
        self.assertNotIn(FAKE_KEY, json.dumps(opened))
        record = json.loads((out / "record.json").read_text(encoding="utf-8"))
        self.assertEqual((record["mode"], record["mock"], record["status"]), ("mock", True, "completed"))
        self.assertTrue(record["recognized_text"].startswith("[mock]"))
        page = (out / "index.html").read_text(encoding="utf-8")
        for shown in (stdout, page):
            self.assertIn("MOCK", shown)
            self.assertIn("Nothing was charged", shown)
            self.assertNotIn("LIVE", shown)

    def test_live_without_a_key_sends_nothing(self):
        with mock.patch.object(vendor.Client, "_send", side_effect=AssertionError("a request was made")):
            code, _out, err, out = self.command("--live", reader=lambda name: None)
            self.assertEqual((code, out.exists()), (2, False))
            self.assertIn("Not configured", err)
            code, _out, err, _folder = self.command("--live", environ={"KOEHASHI_KEY_SOURCE": "process"})
            self.assertEqual(code, 2)

    def test_saved_key_never_goes_to_a_stub_and_other_hosts_are_refused(self):
        stub = self.stub()
        code, _out, _err, _folder = self.command("--live", environ={"SIGN_SPEAK_BASE_URL": stub.base_url})
        self.assertEqual((code, stub.requests), (2, []))
        for url in ("https://example.com/v1", "http://api.sign-speak.com/v1", "https://api.sign-speak.com.example.com/v1"):
            code, _out, err, out = self.command("--live", environ={"SIGN_SPEAK_BASE_URL": url, KEY_NAME: FAKE_KEY})
            self.assertEqual((code, out.exists()), (2, False))
            self.assertIn("base URL", err)

    def test_live_path_saves_no_secret(self):
        stub = self.stub(outcomes={"recognition": ("completed", IRIS_TEXT)})
        code, stdout, stderr, out = self.live(stub)
        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["avatar.mp4", "index.html", "record.json", "speech.mp3"])
        self.assertIn(IRIS_TEXT, stdout)
        self.assertIn("LIVE", stdout)
        saved = stdout + stderr + "".join((out / n).read_text(encoding="utf-8") for n in ("index.html", "record.json"))
        for secret in (FAKE_KEY, "s8k_", "Bearer", "Authorization", "signature", "TEMPORARY", stub.origin):
            self.assertNotIn(secret, saved)
        self.assertEqual(len(stub.sent(*CREATE["speech"])), 1)

    def test_key_echoed_by_the_vendor_is_not_kept(self):
        stub = self.stub({CREATE["avatar"]: [(400, {"error": {"code": FAKE_KEY, "message": FAKE_KEY}}, {"request-id": FAKE_KEY})]})
        code, stdout, stderr, out = self.live(stub)
        self.assertEqual(code, 1)
        self.assertNotIn(FAKE_KEY, stdout + stderr + (out / "record.json").read_text(encoding="utf-8")
                         + (out / "index.html").read_text(encoding="utf-8"))

    def test_exit_code_reports_failed_runs_and_files_left_behind(self):
        self.assertEqual(self.live(self.stub({CREATE["recognition"]: [mock_signspeak.refuse(402, "insufficient_credits")]}))[0], 1)
        self.assertEqual(self.live(self.stub({("DELETE", "/v1/files/.*"): [mock_signspeak.refuse(403, "no")] * 9}))[0], 1)

    def test_text_limits_and_existing_folder(self):
        for text in ("", "   ", "x" * 201):
            self.assertEqual(self.command("--text", text)[0], 2)
        folder = self.folder()
        (folder / "keep.txt").write_text("mine")
        code, _out, err, _folder = self.command(out=folder)
        self.assertEqual((code, [p.name for p in folder.iterdir()]), (2, ["keep.txt"]))
        self.assertIn("already exists", err)

    def test_text_is_shown_as_text(self):
        stub = self.stub(outcomes={"recognition": ("completed", "<img src=x onerror=alert(1)>")})
        _code, _stdout, _stderr, out = self.live(stub, "--text", "<script>alert(1)</script> \u00e9\u4f60")
        page = (out / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("<script", page)
        self.assertNotIn("<img", page)
        self.assertIn("&lt;img src=x", page)
        self.assertIn("\u00e9\u4f60", page)

    def test_record_is_saved_while_running(self):
        """If the program is killed, the ids needed to clean up are on disk."""
        seen = []
        stub = self.stub()
        client = vendor.Client(mock_signspeak.MOCK_KEY, stub.base_url, sleep=lambda s: None)
        roundtrip.RoundTrip(client, TEXT, mock=False, on_change=lambda r: seen.append(json.loads(json.dumps(r)))).run()
        first = next(r for r in seen if r["cleanup"]["files"] and r["cleanup"]["files"][0]["file_id"])
        self.assertEqual((first["status"], first["cleanup"]["files"][0]["deleted"]), ("running", False))

    def test_runs_as_a_program(self):
        out = self.folder() / "run"
        done = subprocess.run([sys.executable, str(STAGE7 / "roundtrip.py"), "--out", str(out)],
                              capture_output=True, encoding="utf-8", timeout=60, cwd=str(self.folder()))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("[mock] " + TEXT, done.stdout)


class PageTests(Case):
    def test_page_in_a_real_browser(self):
        import stage4
        import stage6
        browser = stage4.find_browser()
        if not browser:
            self.skipTest("no Chrome or Edge")
        out = self.command("--text", "Long" * 50)[3]
        profile = str(self.folder())
        proc, port = stage6.start_browser(browser, profile)
        try:
            page = stage6.Page(port, (out / "index.html").as_uri(), 0)
            page.until("[...document.querySelectorAll('audio, video')].every(m => m.readyState > 0 && m.duration > 1)",
                       "the audio or the video cannot be played")
            page.cdp.call("Emulation.setDeviceMetricsOverride", {"width": 320, "height": 800, "deviceScaleFactor": 1, "mobile": False})
            self.assertLessEqual(page.js("document.documentElement.scrollWidth"), 320)
            self.assertEqual(page.js("document.querySelectorAll('script').length"), 0)
            self.assertIn("MOCK", page.text("mode-banner"))
            outside = [r["url"] for r in page.requests() if not r["url"].startswith(("file:", "data:"))]
            self.assertEqual(outside, [])
            page.close()
        finally:
            proc.terminate()
            proc.wait(timeout=10)


class RepositoryTests(unittest.TestCase):
    def files(self):
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "stage-7"],
                             cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.split("\n")
        self.assertIn("stage-7/RUN.md", out)
        return [ROOT / f for f in out if f]

    def test_no_media_and_no_key_material(self):
        import stage1
        for path in self.files():
            if path == mock_signspeak.CLIP:  # the drawn test card, the only media allowed here
                self.assertLess(path.stat().st_size, 20000)
                continue
            self.assertIn(path.suffix, (".py", ".md"), path)
            for line in path.read_text(encoding="utf-8").splitlines():
                self.assertNotIn("s8k_" + "sk_", line, path)
                if KEY_NAME in line:
                    allowed, why = stage1.name_mention_allowed(
                        KEY_NAME, path.relative_to(ROOT).as_posix(), str(path), line)
                    self.assertTrue(allowed, "%s: %s: %s" % (path, why, line))

    def test_no_accuracy_or_interpreter_claims(self):
        for path in self.files():
            if path != mock_signspeak.CLIP:
                text = path.read_text(encoding="utf-8").lower()
                for claim in ("bleu", "certified", "% accura", "accuracy of", "instant translation"):
                    self.assertNotIn(claim, text, path)


if __name__ == "__main__":
    unittest.main()
