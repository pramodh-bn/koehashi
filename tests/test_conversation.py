"""The turn-based conversation: who may act, what each side sees, what is sent and kept."""

import contextlib
import io
import json
import threading
import unittest
from unittest import mock

from app import conversation, steps, vendor

from . import kit
from .kit import CREATE, HEARD, IRIS_TEXT, MOCK_KEY, VIDEO, Clock, refuse, until, wav


class Case(kit.Case):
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
                         {"model": "iris.5.glance", "input": {"file_id": "file_mock1"}})
        turn = app.state("deaf")["turns"][0]
        self.assertEqual((turn["recognized"], turn["relative_score"], turn["text"]), (IRIS_TEXT, 0.64, None))
        hearing = app.request("GET", "/state/speaker").body.decode()
        self.assertNotIn(IRIS_TEXT, hearing)
        self.assertNotIn("0.64", hearing)
        self.assertEqual(json.loads(hearing)["phase"], "review")
        self.assert_nothing_left(stub, app)  # the video is deleted before the signer decides
        self.assertEqual(stub.sent(*CREATE["speech"]), [])

        self.assertEqual(app.post("/turns/%d/approve" % number, {"text": "  I corrected this  "})[0], 202)
        app.wait("idle")
        self.assertEqual([json.loads(r[3]) for r in stub.sent(*CREATE["speech"])],
                         [{"input": "I corrected this", "voice": "default-female"}])
        hearing = app.request("GET", "/state/speaker").body.decode()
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
        clock = Clock()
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
                                   hop["billed_seconds"] / 60 * steps.RATES[hop["hop"]], 6)
        self.assertTrue(record["cost_is_complete"])
        for secret in (MOCK_KEY, "Bearer", "Authorization", "signature", "TEMPORARY", stub.origin, "127.0.0.1"):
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
                with self.subTest(step=name, trouble=label), mock.patch.object(vendor, "MAX_ATTEMPTS", 1):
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
                until(lambda: stub.sent(*CREATE[name]))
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
                until(lambda: stub.sent("DELETE", ".*"))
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
        until(lambda: stub.sent(*CREATE["recognition"]))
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


class RequestTests(Case):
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
        for path in ("/media/1/avatar.mp4", "/state/other", "/static/../server.py", "/conversation.py", "/app/server.py"):
            self.assertEqual(app.request("GET", path)[0], 404)

    def test_a_recording_out_of_turn_is_refused_before_it_is_read(self):
        stub = self.stub()
        app = self.app(stub)
        with mock.patch("app.server.check_video", side_effect=AssertionError("it was read")):
            self.assertEqual(app.post("/turns/1/recording", raw=VIDEO, kind="video/mp4")[0], 409)
            app.post("/turns", {"side": "speaker"})
            self.assertEqual(app.post("/turns/1/recording", raw=VIDEO, kind="video/mp4")[0], 409)
        self.assertEqual(stub.requests, [])

    def test_half_a_character_does_not_block_the_conversation(self):
        folder, stub = self.folder(), self.stub(outcomes={"recognition": ("completed", "seen \ud83d")})
        app = self.app(stub, save=lambda text: steps.write_record(folder, text))
        number = app.sign()
        self.assertEqual(app.post("/turns/%d/approve" % number, {"text": "\ud83d"})[0], 400)
        self.assertEqual(app.post("/turns/%d/approve" % number, {"text": "whole \U0001f600 half \ud83d"})[0], 202)
        turn = app.wait("idle")["turns"][0]
        self.assertEqual((turn["status"], turn["text"]), ("completed", "whole \U0001f600 half"))
        self.assertEqual(json.loads((folder / "record.json").read_bytes())["turns"][0]["recognized_text"], "seen \ud83d")


class MockTests(Case):
    def test_mock_answers_are_labeled_and_no_recording_is_kept(self):
        app = self.app()
        app.speak()
        app.sign()
        record = app.record()
        self.assertEqual((record["mode"], record["mock"]), ("mock", True))
        self.assertEqual([record["turns"][0]["heard_text"], record["turns"][1]["recognized_text"]],
                         ["[mock] Good morning. How are you?", "[mock] I am fine, thank you."])
        stand_in = app.app.stand_in
        self.assertEqual((len(stand_in.requests), [f["data"] for f in stand_in.files.values()]), (0, [b"", b""]))

    def test_a_long_running_mock_keeps_only_the_latest_turns(self):
        with mock.patch.object(conversation, "KEPT_TURNS", 3):
            app = self.app()
            for _ in range(5):
                app.speak()
            self.assertEqual([t["turn"] for t in app.state()["turns"]], [3, 4, 5])
            self.assertEqual([t["turn"] for t in app.record()["turns"]], [3, 4, 5])
            self.assertEqual([app.request("GET", "/media/%d/avatar.mp4" % n).status for n in (2, 3, 5)], [404, 200, 200])


if __name__ == "__main__":
    unittest.main()
