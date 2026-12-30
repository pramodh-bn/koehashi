"""Every step at Sign-Speak and its trouble: requests, retries, cost and cleanup.

The chain below runs all four steps one after the other: the stand-in hides the
sentence in the voice and in the avatar video it makes, and must find it again.
"""

import contextlib
import json
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import keys, mock_vendor, steps, vendor

from . import kit
from .kit import CREATE, FAKE_KEY, IRIS_TEXT, refuse

TEXT = "Good morning. How are you?"
ORDER = list(CREATE)


class Chain(steps.Steps):
    """Sentence -> voice -> text -> avatar -> text. Only the tests need it."""

    def __init__(self, client, on_change=lambda record: None):
        super().__init__(client, ORDER, on_change)
        self.record.update(status="running", heard_text=None, recognized_text=None)

    def run(self, text):
        status = "failed"
        try:
            audio = self._hop("speech", self._speech, text)
            heard = self._hop("transcription", self._transcription, audio, "audio.mp3", "audio/mpeg")
            video = self._hop("avatar", self._avatar, heard)
            self._hop("recognition", self._recognition, video)
            status = "completed"
        except vendor.VendorError:
            pass
        except KeyboardInterrupt:
            status = "stopped"
        finally:
            self._clean_up()
            self._add_costs()
            self.record["status"] = status
        return self.record


class Case(kit.Case):
    def stub(self, trouble=None, outcomes=None):
        stub = kit.Stub(trouble, outcomes)
        self.addCleanup(stub.close)
        return stub

    def go(self, stub):
        self.clock = kit.Clock()
        chain = Chain(vendor.Client(mock_vendor.MOCK_KEY, stub.base_url, sleep=self.clock.sleep, clock=self.clock))
        record = chain.run(TEXT)
        self.media = chain.media
        return record

    def assert_stops_at(self, record, name):
        at = ORDER.index(name)
        self.assertEqual([h["status"] for h in record["hops"]],
                         ["completed"] * at + ["failed"] + ["not_run"] * (3 - at))
        self.assertEqual(record["status"], "failed")
        self.assertIsNone(record["recognized_text"])

    def assert_nothing_left(self, stub, record):
        self.assertEqual(sorted(stub.deleted), sorted(stub.files))
        self.assertTrue(record["cleanup"]["complete"])


class StepTests(Case):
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
            "recognition": {"model": "iris.5.glance", "input": {"file_id": "file_mock2"}}})
        for _method, path, headers, _body in stub.requests:
            self.assertNotIn("Sign-Speak-Beta", headers)
            self.assertEqual("Authorization" in headers, not path.startswith("/download/"))
            self.assertNotIn("koehashi", json.dumps(headers).lower())

    def test_iris_text_is_kept_exactly_and_iris_never_gets_the_sentence(self):
        stub = self.stub(outcomes={"transcription": ("completed", "HEARD DIFFERENTLY"),
                                   "recognition": ("completed", IRIS_TEXT)})
        record = self.go(stub)
        self.assertEqual((record["heard_text"], record["recognized_text"]), ("HEARD DIFFERENTLY", IRIS_TEXT))
        self.assertEqual(json.loads(stub.sent(*CREATE["avatar"])[0][3])["input"], {"text": "HEARD DIFFERENTLY"})
        create = stub.sent(*CREATE["recognition"])[0]
        upload = stub.sent("POST", "/v1/files")[1]
        around_the_video = upload[3].replace(self.media["avatar.mp4"], b"")
        for sentence in (TEXT, "HEARD DIFFERENTLY"):
            for sent in (create[3], json.dumps(create[2]).encode(), around_the_video, json.dumps(upload[2]).encode()):
                self.assertNotIn(sentence.encode(), sent)
        self.assertIn(b'filename="video.mp4"', around_the_video)

    def test_the_sentence_travels_only_through_the_media(self):
        stub = self.stub()
        real = stub._speech
        stub._speech = lambda body: (200, mock_vendor.silent_mp3("OTHER WORDS")) if real(body)[0] == 200 else None
        record = self.go(stub)
        self.assertEqual((record["heard_text"], record["recognized_text"]), ("OTHER WORDS", "OTHER WORDS"))

    def test_record_has_times_statuses_usage_and_cost(self):
        stub = self.stub()
        record = self.go(stub)
        for hop in record["hops"]:
            self.assertTrue(hop["started_at"] and hop["ended_at"] and hop["calls"], hop["hop"])
            self.assertGreaterEqual(hop["duration_ms"], 0)
            self.assertAlmostEqual(hop["estimated_cost_usd"], hop["billed_seconds"] / 60 * steps.RATES[hop["hop"]], 6)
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
        stub = self.stub(outcomes={"transcription": ("completed", "  ")})
        record = self.go(stub)
        self.assert_stops_at(record, "transcription")
        self.assertEqual(record["hops"][1]["error"]["code"], "no_text")
        self.assert_nothing_left(stub, record)

    def test_runaway_transcription_is_not_sent_to_the_avatar(self):
        stub = self.stub(outcomes={"transcription": ("completed", "word " * 201)})
        record = self.go(stub)
        self.assertEqual(record["hops"][1]["error"]["code"], "text_too_long")
        self.assertEqual(stub.sent(*CREATE["avatar"]), [])


class FailureTests(Case):
    def test_refusals_stop_the_chain_and_are_not_repeated(self):
        for name in ORDER:
            for status in (400, 401, 402, 403, 404, 409, 413, 422):
                with self.subTest(hop=name, status=status):
                    stub = self.stub({CREATE[name]: [refuse(status, "some_code")] * 9})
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
                    busy = refuse(status, "busy")
                    self.assertEqual(self.go(self.stub({CREATE[name]: [busy, busy]}))["status"], "completed")
                    stub = self.stub({CREATE[name]: [busy] * 9})
                    self.assert_stops_at(self.go(stub), name)
                    self.assertEqual(len(stub.sent(*CREATE[name])), 3)

    def test_used_up_quota_is_not_retried(self):
        stub = self.stub({CREATE["avatar"]: [refuse(429, "quota_exceeded")] * 9})
        self.assert_stops_at(self.go(stub), "avatar")
        self.assertEqual(len(stub.sent(*CREATE["avatar"])), 1)

    def test_retry_after_is_respected_up_to_a_limit(self):
        code, body = refuse(429, "rate_limited")
        self.assertEqual(self.go(self.stub({CREATE["avatar"]: [(code, body, {"Retry-After": "17"})]}))["status"], "completed")
        self.assertIn(17.0, self.clock.waits)
        stub = self.stub({CREATE["avatar"]: [(code, body, {"Retry-After": "3600"})]})
        self.assert_stops_at(self.go(stub), "avatar")
        self.assertEqual(len(stub.sent(*CREATE["avatar"])), 1)

    def test_unclear_failures_are_repeated_only_when_they_cannot_bill_twice(self):
        for trouble in (None, refuse(500, "internal_error")):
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
        stub = self.stub({("GET", "/v1/sign/generations/.*"): [refuse(401, "invalid_api_key")]})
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
        for status in (402, 503):  # refused, so nothing was stored
            record = self.go(self.stub({("POST", "/v1/files"): [refuse(status, "some_code")] * 3}))
            self.assert_stops_at(record, "transcription")
            self.assertTrue(record["cleanup"]["complete"])

    def test_failed_delete_is_retried_then_reported(self):
        busy = refuse(503, "overloaded")
        stub = self.stub({("DELETE", "/v1/files/file_mock1"): [busy, None]})
        self.assert_nothing_left(stub, self.go(stub))
        stub = self.stub({("DELETE", "/v1/files/file_mock1"): [refuse(403, "no")]})
        record = self.go(stub)
        self.assertEqual(record["status"], "completed")
        self.assertFalse(record["cleanup"]["complete"])
        self.assertEqual([f["file_id"] for f in record["cleanup"]["files"] if not f["deleted"]], ["file_mock1"])
        self.assertEqual(stub.deleted, ["file_mock2"])

    def test_download_problems(self):
        for reply in (refuse(403, "expired"), (200, b""), (302, b"", {"Location": "/download/x"})):
            stub = self.stub({("GET", "/download/.*"): [reply]})
            record = self.go(stub)
            self.assert_stops_at(record, "avatar")
            self.assertEqual(len(stub.sent("GET", "/download/.*")), 1)
            self.assertIsNotNone(record["hops"][2]["estimated_cost_usd"])  # the avatar was made and billed
            self.assert_nothing_left(stub, record)

    def test_only_safe_download_links_are_opened(self):
        stub = self.stub()
        live = vendor.Client(FAKE_KEY, keys.OFFICIAL_BASE_URL)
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
        clock = kit.Clock()

        def sleep(seconds):
            clock.sleep(seconds)
            if stub.sent(*CREATE["recognition"]):
                raise KeyboardInterrupt
        client = vendor.Client(mock_vendor.MOCK_KEY, stub.base_url, sleep=sleep, clock=clock)
        record = Chain(client).run(TEXT)
        self.assertEqual((record["status"], record["hops"][3]["status"]), ("stopped", "stopped"))
        self.assertEqual(record["hops"][3]["job"]["cancel_http_status"], 200)
        self.assert_nothing_left(stub, record)

    def test_a_bug_still_deletes_the_file(self):
        stub = self.stub()
        client = vendor.Client(mock_vendor.MOCK_KEY, stub.base_url, sleep=lambda s: None)
        chain = Chain(client)
        with mock.patch.object(chain, "_text", side_effect=RuntimeError("bug")), self.assertRaises(RuntimeError):
            chain.run(TEXT)
        self.assertEqual(chain.hops["transcription"]["error"]["code"], "internal_error")
        self.assert_nothing_left(stub, chain.record)


class RecordTests(Case):
    def test_nothing_secret_is_kept(self):
        echo = (400, {"error": {"code": FAKE_KEY, "message": "VENDOR WORDS " + FAKE_KEY}}, {"request-id": FAKE_KEY})
        for trouble in ({}, {CREATE["avatar"]: [echo]}, {("GET", "/v1/files/.*"): [echo]}):
            stub = self.stub(trouble)
            saved = json.dumps(self.go(stub))
            for secret in (FAKE_KEY, "s8k_", mock_vendor.MOCK_KEY, "Bearer", "Authorization", "VENDOR WORDS", "signature",
                           "TEMPORARY", stub.origin):
                self.assertNotIn(secret, saved)

    def test_the_file_id_is_known_while_running(self):
        """If the program is killed, the id needed to clean up is on disk."""
        seen, stub = [], self.stub()
        client = vendor.Client(mock_vendor.MOCK_KEY, stub.base_url, sleep=lambda s: None)
        Chain(client, lambda r: seen.append(json.loads(json.dumps(r)))).run(TEXT)
        first = next(r for r in seen if r["cleanup"]["files"] and r["cleanup"]["files"][0]["file_id"])
        self.assertEqual((first["status"], first["cleanup"]["files"][0]["deleted"]), ("running", False))

    def test_any_text_can_be_written(self):
        with tempfile.TemporaryDirectory() as folder:
            steps.write_record(Path(folder) / "new", json.dumps({"text": "half \ud83d and \u4f60"}, ensure_ascii=False))
            files = list((Path(folder) / "new").iterdir())
            self.assertEqual([f.name for f in files], ["record.json"])
            self.assertEqual(json.loads(files[0].read_bytes()), {"text": "half \ud83d and \u4f60"})

    def test_a_locked_record_file_is_reported_and_stops_nothing(self):
        with mock.patch.object(Path, "replace", side_effect=PermissionError()), mock.patch.object(steps.time, "sleep"), \
                contextlib.redirect_stdout(io.StringIO()) as said, tempfile.TemporaryDirectory() as folder:
            steps.write_record(Path(folder), "{}")
        self.assertIn("could not be updated", said.getvalue())


if __name__ == "__main__":
    unittest.main()
