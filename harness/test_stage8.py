#!/usr/bin/env python3
"""Stage 8 tests: the two-page conversation, against a local stand-in.

Offline. Every key is made up, and the key saved on this computer is never read.

    python -m unittest harness.test_stage8
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import test_stage7 as kit  # noqa: E402  (the strict stand-in with trouble on demand)

ROOT = HERE.parent
STAGE8 = ROOT / "stage-8"
for folder in (str(ROOT / "stage-6"), str(STAGE8)):
    if folder not in sys.path:
        sys.path.append(folder)


def load_server():
    """Import stage-8/server.py without shadowing another stage's server.py."""
    import importlib.util
    if "stage8_server" not in sys.modules:
        spec = importlib.util.spec_from_file_location("stage8_server", STAGE8 / "server.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules["stage8_server"] = module
        spec.loader.exec_module(module)
    return sys.modules["stage8_server"]


server = load_server()
import conversation  # noqa: E402

KEY_NAME = kit.KEY_NAME
STUB_KEY = kit.mock_signspeak.MOCK_KEY
refuse = kit.mock_signspeak.refuse
CREATE = kit.CREATE
IRIS_TEXT = "ZZ-IRIS-STUB-ONLY 42"
HEARD = "HEARD BY THE STUB"
VIDEO = b"\0\0\0\x20ftypisom" + b"\0" * 2000


def wav(seconds=1.0, rate=16000):
    out = io.BytesIO()
    with wave.open(out, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(rate)
        sound.writeframes(b"\0\0" * int(seconds * rate))
    return out.getvalue()


class LiveStub(kit.Stub):
    """Recordings carry no hidden text, so these are its fixed answers."""

    def __init__(self, trouble=None, outcomes=None, confidence=0.64):
        super().__init__(trouble, {"transcription": ("completed", HEARD), "recognition": ("completed", IRIS_TEXT),
                                   **(outcomes or {})})
        self.confidence = confidence

    def _advance(self, job):
        public = super()._advance(job)
        if job["kind"] == "recognition" and public["status"] == "completed":
            public["confidence"] = self.confidence
        return public


class Running:
    """The app on a free port, driven over HTTP as the pages do."""

    def __init__(self, stub=None, **options):
        self.saved = []
        options.setdefault("save", self.saved.append)
        while True:  # browsers refuse some ports up to 10080
            if stub:
                self.app = server.App(True, STUB_KEY, stub.base_url, poll_seconds=0.02, **options)
            else:
                self.app = server.App(False, **options)
            if self.app.server.server_address[1] > 10080:
                break
            self.app.close()
        self.address = self.app.address
        threading.Thread(target=self.app.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.app.server.shutdown()
        self.app.close()

    def request(self, method, path, body=None, headers=None):
        hdrs = {"Origin": self.address} if method == "POST" else {}
        hdrs["Host"] = self.address.partition("//")[2]
        hdrs.update(headers or {})
        # Windows tries IPv6 first for "localhost" and loses two seconds each time.
        req = urllib.request.Request(self.address.replace("localhost", "127.0.0.1") + path, data=body, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                return res.status, res.headers, res.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.headers, err.read()

    def post(self, path, data=None, raw=None, kind="application/json"):
        body = raw if raw is not None else json.dumps(data or {}).encode()
        status, _headers, answer = self.request("POST", path, body, {"Content-Type": kind})
        return status, json.loads(answer)

    def state(self, side="deaf"):
        return json.loads(self.request("GET", "/state/" + side)[2])

    def record(self):
        return self.app.conversation.record()

    def wait(self, *phases, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.state()
            if state["phase"] in phases:
                return state
            time.sleep(0.01)
        raise AssertionError("still %s" % self.state()["phase"])

    def record_turn(self, side, data=None):
        status, answer = self.post("/turns", {"side": side})
        assert status == 201, answer
        kind, default = ("audio/wav", wav()) if side == "speaker" else ("video/mp4", VIDEO)
        status, answer = self.post("/turns/%d/recording" % answer["turn"], raw=data or default, kind=kind)
        assert status == 202, answer
        return answer["turn"]

    def speak(self):
        number = self.record_turn("speaker")
        self.wait("idle")
        return number

    def sign(self):
        number = self.record_turn("deaf")
        self.wait("review", "idle")
        return number


class Case(unittest.TestCase):
    def stub(self, *args, **kwargs):
        stub = LiveStub(*args, **kwargs)
        self.addCleanup(stub.close)
        return stub

    def app(self, stub=None, **options):
        app = Running(stub, **options)
        self.addCleanup(app.close)
        return app

    def assert_nothing_left(self, stub, app):
        self.assertEqual(sorted(stub.deleted), sorted(stub.files))
        self.assertTrue(all(t["cleanup"]["complete"] for t in app.record()["turns"]))


class LoopTests(Case):
    def test_speaker_turn(self):
        stub = self.stub()
        app = self.app(stub)
        number = app.speak()
        self.assertEqual([r[1] for r in stub.requests if r[0] == "POST"],
                         ["/v1/files", "/v1/audio/transcriptions", "/v1/sign/generations"])
        self.assertEqual(json.loads(stub.sent(*CREATE["transcription"])[0][3]),
                         {"model": "asr.1", "input": {"file_id": "file_mock1"}, "language": "en"})
        self.assertEqual(json.loads(stub.sent(*CREATE["avatar"])[0][3]),
                         {"model": "slg.3.md", "input": {"text": HEARD}, "avatar": "default-female"})
        for side in ("speaker", "deaf"):
            turn = app.state(side)["turns"][0]
            self.assertEqual((turn["text"], turn["status"], turn["avatar"]), (HEARD, "completed", True))
        status, headers, video = app.request("GET", "/media/%d/avatar.mp4" % number)
        self.assertEqual((status, headers["Content-Type"], video[4:8]), (200, "video/mp4", b"ftyp"))
        self.assert_nothing_left(stub, app)

    def test_deaf_turn_waits_for_approval(self):
        stub = self.stub()
        app = self.app(stub)
        number = app.sign()
        self.assertEqual(json.loads(stub.sent(*CREATE["recognition"])[0][3]),
                         {"model": "iris.5.glance", "input": {"file_id": "file_mock1"}, "response_format": "json"})
        turn = app.state("deaf")["turns"][0]
        self.assertEqual((turn["recognized"], turn["relative_score"], turn["text"]), (IRIS_TEXT, 0.64, None))
        hearing = app.request("GET", "/state/speaker")[2].decode()
        self.assertNotIn(IRIS_TEXT, hearing)
        self.assertNotIn("0.64", hearing)
        self.assertEqual(json.loads(hearing)["phase"], "review")
        self.assert_nothing_left(stub, app)  # the video is deleted before the signer decides
        self.assertEqual(stub.sent(*CREATE["speech"]), [])

        self.assertEqual(app.post("/turns/%d/approve" % number, {"text": "  I corrected this  "})[0], 202)
        app.wait("idle")
        self.assertEqual([json.loads(r[3]) for r in stub.sent(*CREATE["speech"])],
                         [{"input": "I corrected this", "voice": "default-female"}])
        hearing = app.request("GET", "/state/speaker")[2].decode()
        self.assertIn("I corrected this", hearing)
        self.assertNotIn(IRIS_TEXT, hearing)
        self.assertEqual(app.request("GET", "/media/%d/speech.mp3" % number)[1]["Content-Type"], "audio/mpeg")
        kept = app.record()["turns"][0]
        self.assertEqual((kept["recognized_text"], kept["approved_text"], kept["status"]),
                         (IRIS_TEXT, "I corrected this", "completed"))
        self.assertEqual(len(stub.sent("DELETE", ".*")), 1)

    def test_discard_says_nothing_and_keeps_the_record(self):
        stub = self.stub()
        app = self.app(stub)
        number = app.sign()
        self.assertEqual(app.post("/turns/%d/cancel" % number)[0], 202)
        self.assertEqual(app.post("/turns/%d/approve" % number, {"text": "late"})[0], 409)
        self.assertEqual(stub.sent(*CREATE["speech"]), [])
        turn = app.record()["turns"][0]
        self.assertEqual((turn["status"], turn["recognized_text"], turn["approved_text"]), ("discarded", IRIS_TEXT, None))
        self.assertIsNone(app.state("speaker")["turns"][0]["text"])

    def test_empty_recognition_can_be_typed_over(self):
        app = self.app(self.stub(outcomes={"recognition": ("completed", "")}))
        number = app.sign()
        state = app.state()
        self.assertEqual((state["phase"], state["turns"][0]["recognized"]), ("review", ""))
        for text in ("", "  ", None, 5, "x" * 1001):
            self.assertEqual(app.post("/turns/%d/approve" % number, {"text": text})[0], 400)
        self.assertEqual(app.post("/turns/%d/approve" % number, {"text": "typed"})[0], 202)
        self.assertEqual(app.wait("idle")["turns"][0]["text"], "typed")

    def test_either_side_may_start_but_only_one_at_a_time(self):
        app = self.app(self.stub())
        for side in ("deaf", "speaker"):
            number = app.post("/turns", {"side": side})[1]["turn"]
            for other in ("deaf", "speaker"):
                self.assertEqual(app.post("/turns", {"side": other})[0], 409)
            self.assertEqual(app.state()["acting"], side)
            self.assertEqual(app.post("/turns/%d/cancel" % number)[0], 202)
        self.assertEqual(app.record()["turns"], [])  # nothing was sent
        self.assertEqual((app.speak(), app.speak()), (1, 2))

    def test_parallel_clicks_make_one_turn_and_one_upload(self):
        stub = self.stub()
        app = self.app(stub)
        answers = []

        def together(call):
            threads = [threading.Thread(target=lambda: answers.append(call()[0])) for _ in range(8)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            done, answers[:] = sorted(answers), []
            return done
        self.assertEqual(together(lambda: app.post("/turns", {"side": "deaf"})), [201] + [409] * 7)
        self.assertEqual(together(lambda: app.post("/turns/1/recording", raw=VIDEO, kind="video/mp4")), [202] + [409] * 7)
        app.wait("review")
        self.assertEqual(together(lambda: app.post("/turns/1/approve", {"text": "once"})), [202] + [409] * 7)
        app.wait("idle")
        self.assertEqual([len(stub.sent(*CREATE[k])) for k in ("recognition", "speech")], [1, 1])

    def test_abandoned_recording_frees_the_other_side(self):
        clock = kit.Clock()
        talk = conversation.Conversation(lambda sleep: None, mock=True, clock=clock)
        with mock.patch.object(conversation, "Turn", wraps=conversation.Turn):
            number = talk.start("speaker")
            clock.now += 49
            with self.assertRaises(conversation.Refused):
                talk.start("deaf")
            clock.now += 2
            self.assertIsNone(talk.view("deaf")["acting"])
            with self.assertRaises(conversation.Refused):
                talk.submit(number, b"", "audio/wav")
            talk.start("deaf")

    def test_record_has_numbers_and_no_media_or_secret(self):
        stub = self.stub()
        app = self.app(stub)
        app.speak()
        app.post("/turns/%d/approve" % app.sign(), {"text": "ok"})
        app.wait("idle")
        record = json.loads(app.saved[-1])
        self.assertEqual(record, app.record())
        self.assertEqual((record["mode"], record["mock"]), ("live", False))
        for hop in [h for t in record["turns"] for h in t["hops"]]:
            self.assertEqual(hop["status"], "completed")
            self.assertTrue(hop["calls"] and hop["started_at"] and hop["ended_at"])
            self.assertGreater(hop["billed_seconds"], 0)
            self.assertAlmostEqual(hop["estimated_cost_usd"],
                                   hop["billed_seconds"] / 60 * kit.roundtrip.RATES[hop["hop"]], 6)
        self.assertTrue(record["cost_is_complete"])
        for secret in (STUB_KEY, "Bearer", "Authorization", "signature", "TEMPORARY", stub.origin, "127.0.0.1"):
            self.assertNotIn(secret, app.saved[-1])


class FailureTests(Case):
    def run_turn(self, app, name):
        if name in ("transcription", "avatar"):
            app.speak()
        else:
            number = app.sign()
            if name == "speech":
                app.post("/turns/%d/approve" % number, {"text": "approved words"})
                app.wait("idle")
        return app.record()["turns"][-1]

    def test_every_step_fails_honestly_and_the_next_turn_works(self):
        troubles = {"401": [refuse(401, "invalid_api_key")], "402": [refuse(402, "insufficient_credits")],
                    "429": [refuse(429, "quota_exceeded")], "500": [refuse(500, "internal_error")],
                    "bad": [(200, b"")]}
        for name in ("transcription", "avatar", "recognition", "speech"):
            for label, replies in troubles.items():
                with self.subTest(step=name, trouble=label), mock.patch.object(kit.vendor, "MAX_ATTEMPTS", 1):
                    stub = self.stub({CREATE[name]: replies})
                    app = self.app(stub)
                    turn = self.run_turn(app, name)
                    failed = next(h for h in turn["hops"] if h["hop"] == name)
                    self.assertEqual((turn["status"], failed["status"]), ("failed", "failed"))
                    shown = app.state("speaker")["turns"][0]
                    self.assertEqual(shown["error"]["step"], failed["label"])
                    self.assertFalse(shown["avatar"] or shown["voice"])
                    expected = {"transcription": None, "avatar": HEARD, "recognition": None, "speech": "approved words"}
                    self.assertEqual(shown["text"], expected[name])
                    self.assert_nothing_left(stub, app)
                    app.speak()
                    self.assertEqual(app.record()["turns"][-1]["status"], "completed")

    def test_failed_and_empty_jobs(self):
        for name, outcome, code in (("transcription", ("failed", ""), "processing_failed"),
                                    ("transcription", ("completed", " "), "no_text"),
                                    ("transcription", ("completed", "w " * 600), "text_too_long"),
                                    ("avatar", ("failed", ""), "processing_failed"),
                                    ("recognition", ("failed", ""), "processing_failed")):
            with self.subTest(step=name, code=code):
                stub = self.stub(outcomes={name: outcome})
                app = self.app(stub)
                turn = self.run_turn(app, name)
                self.assertEqual([h["error"]["code"] for h in turn["hops"] if h["error"]], [code])
                self.assert_nothing_left(stub, app)

    def test_a_file_sign_speak_rejects_or_measures_too_long_stops_before_the_paid_step(self):
        for change, code in (({"duration_sec": 99}, "recording_too_long"),
                             ({"status": "rejected", "error": {"code": "unsupported_media", "message": "vendor words"}},
                              "unsupported_media")):
            for side, name in (("speaker", "transcription"), ("deaf", "recognition")):
                with self.subTest(code=code, side=side):
                    stub = self.stub()
                    real = stub._file

                    def changed(method, file_id):
                        status, data = real(method, file_id)
                        return (status, dict(data, **change)) if method == "GET" else (status, data)
                    stub._file = changed
                    app = self.app(stub)
                    app.record_turn(side)
                    self.assertEqual(app.wait("idle")["turns"][0]["error"]["code"], code)
                    self.assertNotIn("vendor words", app.saved[-1])
                    self.assertEqual(stub.sent(*CREATE[name]), [])
                    self.assert_nothing_left(stub, app)

    def test_cancel_while_working_cancels_the_job_and_deletes_the_file(self):
        for side, name in (("speaker", "transcription"), ("speaker", "avatar"), ("deaf", "recognition")):
            with self.subTest(step=name):
                stub = self.stub(outcomes={name: ("in_progress", "")})
                app = self.app(stub)
                number = app.record_turn(side)
                deadline = time.monotonic() + 10
                while not stub.sent(*CREATE[name]) and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(app.post("/turns/%d/cancel" % number)[0], 202)
                app.wait("idle")
                turn = app.record()["turns"][0]
                hop = next(h for h in turn["hops"] if h["hop"] == name)
                self.assertEqual((turn["status"], hop["error"]["message"]), ("stopped", "Canceled."))
                self.assertEqual(hop["job"]["cancel_http_status"], 200)
                self.assert_nothing_left(stub, app)

    def test_cancel_while_the_upload_is_being_deleted(self):
        for side in ("speaker", "deaf"):
            with self.subTest(side=side):
                busy = (429, json.dumps({"error": {"code": "rate_limited"}}).encode())
                stub = self.stub({("DELETE", "/v1/files/.*"): [busy]})
                app = self.app(stub)
                number = app.record_turn(side)
                deadline = time.monotonic() + 10
                while not stub.sent("DELETE", ".*") and time.monotonic() < deadline:
                    time.sleep(0.005)
                self.assertEqual(app.post("/turns/%d/cancel" % number)[0], 202)
                app.wait("idle")
                self.assertEqual(app.record()["turns"][0]["status"], "stopped")
                self.assert_nothing_left(stub, app)
                self.assertEqual(app.post("/turns", {"side": side})[0], 201)

    def test_voice_canceled_too_late_is_still_not_played(self):
        stub = self.stub()
        app = self.app(stub)
        number = app.sign()
        real, running, go = stub._speech, threading.Event(), threading.Event()

        def slow(body):
            running.set()
            go.wait(10)
            return real(body)
        stub._speech = slow
        app.post("/turns/%d/approve" % number, {"text": "wait"})
        running.wait(10)
        self.assertEqual(app.post("/turns/%d/cancel" % number)[0], 202)
        go.set()
        app.wait("idle")
        self.assertFalse(app.state("speaker")["turns"][0]["voice"])
        self.assertEqual(app.request("GET", "/media/%d/speech.mp3" % number)[0], 404)

    def test_closing_the_program_deletes_the_upload(self):
        stub = self.stub(outcomes={"recognition": ("in_progress", "")})
        app = self.app(stub)
        app.record_turn("deaf")
        deadline = time.monotonic() + 10
        while not stub.sent(*CREATE["recognition"]) and time.monotonic() < deadline:
            time.sleep(0.01)
        app.app.conversation.close()
        self.assertEqual(app.record()["turns"][0]["status"], "stopped")
        self.assert_nothing_left(stub, app)

    def test_a_bug_or_a_failed_delete_is_reported(self):
        stub = self.stub()
        app = self.app(stub)
        with mock.patch.object(conversation.Turn, "_text", side_effect=RuntimeError("secret detail")), \
                contextlib.redirect_stdout(io.StringIO()) as printed:
            app.speak()
        self.assertEqual(app.state()["turns"][0]["error"]["code"], "internal_error")
        self.assertNotIn("secret detail", printed.getvalue() + app.saved[-1])
        self.assert_nothing_left(stub, app)
        stub = self.stub({("DELETE", "/v1/files/.*"): [refuse(403, "no")]})
        app = self.app(stub)
        app.speak()
        self.assertTrue(app.state()["turns"][0]["not_deleted"])

    def test_live_turns_are_limited(self):
        stub = self.stub()
        app = self.app(stub, max_live_turns=2)
        app.speak()
        app.post("/turns/%d/cancel" % app.post("/turns", {"side": "deaf"})[1]["turn"])  # costs nothing
        self.assertEqual(app.state()["live_turns_left"], 1)
        app.post("/turns/%d/cancel" % app.sign())
        status, answer = app.post("/turns", {"side": "speaker"})
        self.assertEqual((status, answer["error"]["code"]), (429, "live_limit"))
        self.assertEqual(len(stub.sent("POST", "/v1/files")), 2)


class HttpTests(Case):
    def test_bad_recordings_never_reach_sign_speak(self):
        stub = self.stub()
        app = self.app(stub)
        cases = [("speaker", b"", "audio/wav", 415), ("speaker", b"junk" * 99, "audio/wav", 415),
                 ("speaker", wav(0.1), "audio/wav", 400), ("speaker", wav(32), "audio/wav", 413),
                 ("speaker", wav(70), "audio/wav", 413), ("speaker", VIDEO, "video/mp4", 409),
                 ("deaf", b"", "video/mp4", 400), ("deaf", b"x" * 5000, "video/mp4", 415),
                 ("deaf", wav(), "audio/wav", 409), ("deaf", VIDEO, "text/plain", 415),
                 ("deaf", VIDEO + bytes(31 << 20), "video/mp4", 413)]
        for side, data, kind, expected in cases:
            with self.subTest(side=side, kind=kind, size=len(data)):
                number = app.post("/turns", {"side": side})[1]["turn"]
                self.assertEqual(app.post("/turns/%d/recording" % number, raw=data, kind=kind)[0], expected)
                self.assertEqual(app.post("/turns/%d/cancel" % number)[0], 202)
        self.assertEqual(stub.requests, [])

    def test_odd_requests_are_refused(self):
        app = self.app()
        for path, body in (("/turns", {"side": "x"}), ("/turns", {}), ("/turns", {"side": ["deaf"]}), ("/turns", [])):
            self.assertEqual(app.request("POST", path, json.dumps(body).encode())[0], 400)
        self.assertEqual(app.request("POST", "/turns", b"\xff")[0], 400)
        self.assertEqual(app.request("POST", "/other", b"{}")[0], 404)
        self.assertEqual(app.post("/turns/9/approve", {"text": "x"})[0], 409)
        self.assertEqual(app.post("/turns/9/cancel")[0], 409)
        for path in ("/media/1/avatar.mp4", "/state/other", "/static/../server.py", "/conversation.py"):
            self.assertEqual(app.request("GET", path)[0], 404)

    def test_only_this_apps_pages_on_this_computer(self):
        app = self.app()
        self.assertEqual(app.app.server.server_address[0], "127.0.0.1")
        for origin in ("http://evil.example", "null", app.address.replace("http:", "https:"), ""):
            self.assertEqual(app.request("POST", "/turns", b'{"side":"deaf"}', {"Origin": origin})[0], 403)
        port = app.address.rpartition(":")[2]
        for path in ("/state/deaf", "/deaf"):
            self.assertEqual(app.request("GET", path, headers={"Host": "evil.example:" + port})[0], 403)
        self.assertEqual(app.request("POST", "/turns", b'{"side":"deaf"}',
                                     {"Host": "evil.example:" + port, "Origin": "http://evil.example:" + port})[0], 403)

    def test_pages_are_separate_and_hold_no_secret(self):
        app = self.app(self.stub())
        served = {p: app.request("GET", p) for p in [*server.STATIC_FILES, "/config", "/health", "/state/deaf"]}
        for path, (status, headers, body) in served.items():
            self.assertEqual(status, 200, path)
            for needle in (STUB_KEY, KEY_NAME, "s8k_", "Bearer", "Authorization", "https://", "api.sign-speak"):
                self.assertNotIn(needle.encode(), body, path)
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertEqual(served["/deaf"][1]["Permissions-Policy"], "camera=(self), microphone=()")
        self.assertEqual(served["/speaker"][1]["Permissions-Policy"], "camera=(), microphone=(self)")
        self.assertIn(b"<title>Koehashi \xe2\x80\x94 Deaf person", served["/deaf"][2])
        self.assertIn(b"<title>Koehashi \xe2\x80\x94 Hearing person", served["/speaker"][2])


class CommandTests(unittest.TestCase):
    def command(self, *args, environ=None, reader=kit.no_user_env):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = server.main(list(args), environ or {}, reader)
            except SystemExit as stop:
                code = stop.code
        return code, stdout.getvalue() + stderr.getvalue()

    def test_live_needs_a_key_and_a_safe_address(self):
        with mock.patch.object(server, "App", side_effect=AssertionError("the app was started")):
            for environ, reader in (({}, lambda name: None), ({"KOEHASHI_KEY_SOURCE": "process"}, kit.no_user_env),
                                    ({"SIGN_SPEAK_BASE_URL": "http://127.0.0.1:9/v1"}, kit.no_user_env)):
                code, said = self.command("--live", environ=environ, reader=reader)
                self.assertEqual(code, 2)
                self.assertIn("not configured", said)
            for url in ("https://example.com/v1", "http://api.sign-speak.com/v1"):
                code, said = self.command("--live", environ={"SIGN_SPEAK_BASE_URL": url, KEY_NAME: kit.FAKE_KEY})
                self.assertEqual(code, 2)
                self.assertNotIn(kit.FAKE_KEY, said)
            for args in (("--max-live-turns", "0"), ("--max-live-turns", "41")):
                self.assertEqual(self.command(*args)[0], 2)

    def test_a_key_alone_does_not_turn_on_live_mode(self):
        started = []
        with mock.patch.object(server, "App", side_effect=lambda *args: started.append(args) or (_ for _ in ()).throw(OSError())):
            self.command(environ={KEY_NAME: kit.FAKE_KEY})
        self.assertEqual(started[0][:3], (False, None, None))

    def test_runs_as_a_program_and_saves_the_record(self):
        folder = Path(tempfile.mkdtemp(prefix="stage8-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        proc = subprocess.Popen([sys.executable, str(STAGE8 / "server.py"), "--port", "0", "--out", str(folder / "run")],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", cwd=str(folder))
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait, 10)
        self.addCleanup(proc.kill)
        line = proc.stdout.readline()
        self.assertIn("MOCK mode", line)
        app = Running.__new__(Running)
        app.address = line.split("Open ")[1].strip().rstrip("/")
        app.speak()
        app.sign()
        record = json.loads((folder / "run" / "record.json").read_text(encoding="utf-8"))
        self.assertTrue(record["mock"])
        self.assertEqual(record["turns"][0]["heard_text"], "[mock] Good morning. How are you?")
        self.assertEqual(record["turns"][1]["recognized_text"], "[mock] I am fine, thank you.")
        self.assertEqual([p.name for p in (folder / "run").iterdir()], ["record.json"])

    def test_ctrl_c_cancels_the_turn_and_deletes_the_upload(self):
        stub = LiveStub(outcomes={"recognition": ("in_progress", "")})
        self.addCleanup(stub.close)
        folder = Path(tempfile.mkdtemp(prefix="stage8-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        # The child sends itself the Ctrl+C signal when its input closes.
        code = ("import signal, sys, threading; sys.path.insert(0, sys.argv[1]); import server; "
                "threading.Thread(target=lambda: (sys.stdin.read(), signal.raise_signal(signal.SIGINT)), daemon=True).start(); "
                "sys.exit(server.main(['--live', '--port', '0', '--out', sys.argv[2]]))")
        environ = dict(os.environ, **{KEY_NAME: STUB_KEY, "SIGN_SPEAK_BASE_URL": stub.base_url,
                                          "KOEHASHI_KEY_SOURCE": "process"})
        proc = subprocess.Popen([sys.executable, "-B", "-c", code, str(STAGE8), str(folder)], env=environ, encoding="utf-8",
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait, 10)
        self.addCleanup(proc.kill)
        line = proc.stdout.readline()
        self.assertIn("LIVE mode", line)
        app = Running.__new__(Running)
        app.address = line.split("Open ")[1].strip().rstrip("/")
        app.record_turn("deaf")
        deadline = time.monotonic() + 10
        while not stub.sent(*CREATE["recognition"]) and time.monotonic() < deadline:
            time.sleep(0.01)
        proc.stdin.close()
        self.assertEqual(proc.wait(20), 0)
        said = proc.stdout.read()
        self.assertIn("stopping", said)
        self.assertNotIn(STUB_KEY, said)
        turn = json.loads((folder / "record.json").read_text(encoding="utf-8"))["turns"][0]
        self.assertEqual((turn["status"], turn["cleanup"]["complete"]), ("stopped", True))
        self.assertEqual((sorted(stub.deleted), len(stub.files)), (sorted(stub.files), 1))

    def test_mock_keeps_no_recording(self):
        app = Running()
        self.addCleanup(app.close)
        app.speak()
        app.sign()
        stand_in = app.app.stand_in
        self.assertEqual((len(stand_in.requests), [f["data"] for f in stand_in.files.values()]), (0, [b"", b""]))

    def test_a_locked_record_file_does_not_break_a_turn(self):
        with mock.patch.object(Path, "replace", side_effect=PermissionError()), mock.patch.object(server.time, "sleep"), \
                contextlib.redirect_stdout(io.StringIO()) as said, tempfile.TemporaryDirectory() as folder:
            server.record_saver(Path(folder))("{}")
        self.assertIn("could not be updated", said.getvalue())


class RepositoryTests(unittest.TestCase):
    def files(self):
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "stage-8"],
                             cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.split("\n")
        self.assertIn("stage-8/RUN.md", out)
        return [ROOT / f for f in out if f]

    def test_no_media_and_no_key_material(self):
        import stage1
        for path in self.files():
            self.assertIn(path.suffix, (".py", ".js", ".html", ".css", ".md"), path)
            for line in path.read_text(encoding="utf-8").splitlines():
                self.assertNotIn("s8k_" + "sk_", line, path)
                if KEY_NAME in line:
                    allowed, why = stage1.name_mention_allowed(
                        KEY_NAME, path.relative_to(ROOT).as_posix(), str(path), line)
                    self.assertTrue(allowed, "%s: %s: %s" % (path, why, line))

    def test_no_accuracy_or_interpreter_claims(self):
        for path in self.files():
            text = path.read_text(encoding="utf-8").lower()
            for claim in ("bleu", "certified", "% accura", "accuracy of", "instant translation"):
                self.assertNotIn(claim, text, path)


class BrowserTests(unittest.TestCase):
    def test_browser_harness(self):
        import stage4
        if not stage4.find_browser():
            self.skipTest("no Chrome or Edge")
        proc = subprocess.run([sys.executable, "-B", str(HERE / "stage8.py")],
                              capture_output=True, text=True, encoding="utf-8", timeout=300)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
