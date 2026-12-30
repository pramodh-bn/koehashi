#!/usr/bin/env python3
"""Stage 9 tests: reading one video file with IRIS 5, against a local stand-in.

Offline. Every key is made up, and the key saved on this computer is never read:
each test passes its own key source.

    python -m unittest harness.test_stage9
"""

import contextlib
import hashlib
import io
import json
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STAGE9 = ROOT / "stage-9"
for folder in (str(HERE), str(STAGE9)):
    if folder not in sys.path:
        sys.path.append(folder)
import clip  # noqa: E402
import translate_clip  # noqa: E402
import mock_signspeak  # noqa: E402
import vendor  # noqa: E402
import test_stage7  # noqa: E402  (its stub with trouble on demand, and clock)

FAKE_KEY, KEY_NAME, no_user_env = test_stage7.FAKE_KEY, test_stage7.KEY_NAME, test_stage7.no_user_env
IRIS_TEXT = "ZZ-IRIS-CLIP-ONLY 42"
SAMPLE = mock_signspeak.CLIP  # a drawn test card of 3 seconds
UPLOAD, CREATE = ("POST", "/v1/files"), ("POST", "/v1/sign/translations")
POLL, FILE = ("GET", "/v1/sign/translations/.*"), ("GET", "/v1/files/.*")
FFMPEG = shutil.which("ffmpeg")
refuse = mock_signspeak.refuse


class Stub(test_stage7.Stub, translate_clip.ClipStandIn):
    """Trouble first, then the request check of the Stage 9 stand-in."""


def no_ffmpeg():
    return mock.patch.object(clip.shutil, "which", return_value=None)


def box(name, *content):
    body = b"".join(content)
    return struct.pack(">I", len(body) + 8) + name + body


def mp4(seconds=3.0, tracks=(b"vide",), brand=b"isom", wide=False, extra=b""):
    """The outline of an MP4 file: enough for the checks, with no real picture."""
    units = int(seconds * 1000)
    head = struct.pack(">B3xQQIQ", 1, 0, 0, 1000, units) if wide else struct.pack(">B3xIIII", 0, 0, 0, 1000, units)
    parts = [box(b"trak", box(b"mdia", box(b"hdlr", bytes(8), track, bytes(12)))) for track in tracks]
    return box(b"ftyp", brand, bytes(4)) + box(b"moov", box(b"mvhd", head), *parts) + box(b"mdat", b"x" * 50) + extra


class Case(unittest.TestCase):
    def stub(self, trouble=None, text=IRIS_TEXT, status="completed"):
        stub = Stub(trouble, {"recognition": (status, text)})
        self.addCleanup(stub.close)
        return stub

    def folder(self):
        folder = tempfile.mkdtemp(prefix="stage9-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        return Path(folder)

    def file(self, data, name="clip.mp4"):
        path = self.folder() / name
        path.write_bytes(data)
        return path

    def command(self, path, *args, environ=None, reader=no_user_env, out=None):
        """(exit code, stdout, stderr, record or None)"""
        out = out or self.folder() / "run"
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = translate_clip.main([str(path), "--out", str(out), *args], environ or {}, reader)
            except SystemExit as stop:
                code = stop.code
        saved = out / "record.json"
        return code, stdout.getvalue(), stderr.getvalue(), json.loads(saved.read_bytes()) if saved.exists() else None

    def live(self, stub, *args, path=SAMPLE, sleep=None):
        """--live against the local stub, with a made-up key and no real waiting."""
        self.clock = clock = test_stage7.Clock()
        real = vendor.Client.__init__

        def init(client, key, base_url):
            real(client, key, base_url, sleep=sleep or clock.sleep, clock=clock)
        with mock.patch.object(mock_signspeak, "MOCK_KEY", FAKE_KEY), mock.patch.object(vendor.Client, "__init__", init):
            return self.command(path, "--live", *args, environ={"SIGN_SPEAK_BASE_URL": stub.base_url, KEY_NAME: FAKE_KEY})

    def assert_refused(self, path, words):
        """Refused before anything is sent, also in live mode, and nothing is saved."""
        for args in ((), ("--live",)):
            with mock.patch.object(vendor.Client, "_send", side_effect=AssertionError("a request was made")):
                code, stdout, stderr, record = self.command(path, *args, environ={KEY_NAME: FAKE_KEY})
            self.assertEqual((code, stdout, record), (2, "", None), path)
            self.assertRegex(stderr, words)
            self.assertIn("Nothing was sent.", stderr)

    def assert_failed(self, result, step, code):
        exit_code, stdout, _stderr, record = result
        self.assertEqual((exit_code, record["status"], record["recognized_text"]), (1, "failed", None))
        error = record["hops"][0]["error"]
        self.assertEqual((error["step"], error["code"]), (step, code))
        self.assertIn("Problem at %s: " % step, stdout)
        self.assertNotIn("IRIS 5 returned", stdout)

    def assert_nothing_left(self, stub, record):
        self.assertEqual(sorted(stub.deleted), sorted(stub.files))
        self.assertTrue(record["cleanup"]["complete"])


class FileCheckTests(Case):
    def test_paths_that_are_no_file(self):
        self.assert_refused(self.folder() / "missing.mp4", "no file")
        self.assert_refused(self.folder(), "not a file")
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError("secret detail")):
            self.assert_refused(self.file(mp4()), r"could not be read \(PermissionError\)")

    def test_empty_damaged_and_other_files(self):
        self.assert_refused(self.file(b""), "empty")
        for data in (b"hello world, not a video", b"\x89PNG\r\n\x1a\n" + bytes(50), b"ID3\x03" + bytes(50), bytes(50)):
            self.assert_refused(self.file(data), "not a video type")
        whole = SAMPLE.read_bytes()
        for size in (9, 40, len(whole) // 2, len(whole) - 1):
            self.assert_refused(self.file(whole[:size]), "damaged|incomplete")
        self.assert_refused(self.file(mp4(tracks=(b"soun",))), "no video in it")
        self.assert_refused(self.file(box(b"ftyp", b"isom")), "no video in it")

    def test_changed_bytes_never_crash_the_check(self):
        dice = random.Random(9)
        good = mp4(tracks=(b"vide", b"soun"))
        for _ in range(3000):
            data = bytearray(good[:dice.randrange(12, len(good) + 1)])
            for _ in range(dice.randrange(1, 5)):
                data[dice.randrange(len(data))] = dice.choice((0, 1, 8, 255, dice.randrange(256)))
            with contextlib.suppress(clip.ClipProblem):
                clip.inspect(bytes(data))
        with self.assertRaises(clip.ClipProblem):
            clip.inspect(box(b"ftyp", b"isom") + box(b"mdat") + box(b"moov", box(b"mvhd")))

    def test_length_limit(self):
        with no_ffmpeg():
            self.assertEqual(self.command(self.file(mp4(60.0)))[0], 0)
        for data in (mp4(60.1), mp4(7200.0), mp4(100.0, wide=True)):
            self.assert_refused(self.file(data), "longer than 60 seconds")
        self.assertEqual(clip.inspect(mp4(12.5, wide=True))[0], 12.5)

    def test_size_limit_is_checked_before_reading(self):
        path = self.file(mp4())
        with mock.patch.object(clip, "MAX_BYTES", 1 << 20), mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read")):
            with path.open("r+b") as f:
                f.truncate(3 << 20)
            self.assert_refused(path, "has 3 MB. The limit is 1 MB")

    def test_types_go_by_content_not_by_name(self):
        for data, wanted in ((mp4(), "mp4"), (mp4(brand=b"mp42"), "mp4"), (mp4(brand=b"qt  "), "mov"), (mp4(brand=b"3gp5"), "3gp"),
                             (box(b"wide") + bytes(9), "mov"), (b"\x1a\x45\xdf\xa3\x01B\x82webm", "webm"),
                             (b"\x1a\x45\xdf\xa3\x01B\x82matroska", "mkv"), (b"RIFF1234AVI LIST", "avi"),
                             (b"RIFF1234WAVEfmt ", None)):
            self.assertEqual(clip.kind(data), wanted)
        code, stdout, _err, record = self.command(self.file(SAMPLE.read_bytes(), "really-mp4.mov"))
        self.assertEqual((code, record["clip"]["converted"]), (0, False))
        self.assertIn("was not converted", stdout)

    def test_without_ffmpeg_an_mp4_is_sent_unchanged_with_a_warning(self):
        for tracks, words in (((b"vide",), ""), ((b"vide", b"soun"), "contains sound."), ((b"vide", b"sbtl", b"soun"), "contains sound and text."),
                              ((b"vide", b"tmcd"), "contains other data.")):
            path, stub = self.file(mp4(tracks=tracks)), self.stub()
            with no_ffmpeg():
                code, stdout, _err, record = self.live(stub, path=path)
            self.assertEqual((code, record["clip"]["picture_only"], record["clip"]["converted"]), (0, False, False))
            self.assertEqual(stub.files["file_mock1"]["data"], path.read_bytes())
            self.assertIn("WARNING: ffmpeg is not installed, so the file is used unchanged, with any title, location", stdout)
            self.assertIn(words, stdout)
            self.assertNotIn("Only the picture", stdout)


class ConversionTests(Case):
    def make(self, name, *options, seconds=2, size="64x48"):
        path = self.folder() / name
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=%s:r=10:d=%s" % (size, seconds),
                        "-f", "lavfi", "-i", "sine=d=%s" % seconds, "-metadata", "title=THE CAPTION", *options, str(path)],
                       check=True, timeout=60)
        return path

    def test_without_ffmpeg_only_mp4_works(self):
        with no_ffmpeg():
            self.assertEqual(self.command(SAMPLE)[0], 0)
            self.assert_refused(self.file(mp4(brand=b"qt  "), "a.mov"), "mov is not MP4.*ffmpeg is not installed")
            self.assert_refused(self.file(mp4(0)), "does not say how long.*ffmpeg is not installed")

    def test_failed_or_endless_conversion(self):
        path = self.file(mp4(brand=b"qt  "), "a.mov")
        with mock.patch.object(clip.shutil, "which", return_value="ffmpeg"):
            for result in ({"return_value": mock.Mock(returncode=1)}, {"return_value": mock.Mock(returncode=0)},
                           {"side_effect": subprocess.TimeoutExpired("ffmpeg", 1)}, {"side_effect": OSError("x")}):
                with mock.patch.object(clip.subprocess, "run", **result):
                    self.assert_refused(path, "could not convert")

            def leaves_a_part(args, **_options):
                Path(args[-1]).write_bytes(mp4())
                return mock.Mock(returncode=1)
            with mock.patch.object(clip.subprocess, "run", leaves_a_part):
                self.assert_refused(path, "could not convert")

    def test_stopping_during_conversion(self):
        with mock.patch.object(clip.shutil, "which", return_value="ffmpeg"), \
                mock.patch.object(clip.subprocess, "run", side_effect=KeyboardInterrupt):
            code, _out, stderr, record = self.command(self.file(mp4(brand=b"qt  ")))
        self.assertEqual((code, record), (1, None))
        self.assertIn("Stopped. Nothing was sent.", stderr)

    def full_mp4(self):
        """An MP4 with sound, subtitles, chapters, timecode, a title, a location and a rotated picture."""
        folder = self.folder()
        (folder / "s.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nSUBTITLEWORDS\n")
        (folder / "m.txt").write_text(";FFMETADATA1\ntitle=THE CAPTION\nlocation=+12.3-045.6/\n[CHAPTER]\nTIMEBASE=1/1000\n"
                                      "START=0\nEND=1000\ntitle=CHAPTERNAME\n")
        run = [FFMPEG, "-nostdin", "-v", "error"]
        subprocess.run(run + ["-f", "lavfi", "-i", "testsrc=s=64x48:r=10:d=2", "-f", "lavfi", "-i", "sine=d=2", "-i", "s.srt",
                              "-i", "m.txt", "-map", "0", "-map", "1", "-map", "2", "-map_metadata", "3", "-map_chapters", "3",
                              "-c:s", "mov_text", "-c:v", "libx264", "a.mp4"], check=True, timeout=60, cwd=str(folder))
        subprocess.run(run + ["-display_rotation", "90", "-i", "a.mp4", "-map", "0:v:0", "-map", "0:a", "-map", "0:s", "-c", "copy",
                              "-metadata:s:v", "title=TRACKTITLE", "-metadata:s:v", "handler_name=HANDLERNAME",
                              "-timecode", "01:02:03:04", "b.mp4"], check=True, timeout=60, cwd=str(folder))
        return folder / "b.mp4"

    def picture(self, path, *how):
        done = subprocess.run([FFMPEG, "-nostdin", "-v", "error", *how, "-i", str(path), "-map", "0:v:0", "-c", "copy", "-f", "md5", "-"],
                              capture_output=True, check=True, timeout=60)
        self.assertIn(b"MD5=", done.stdout)
        return done.stdout

    @unittest.skipUnless(FFMPEG and shutil.which("ffprobe"), "no ffmpeg")
    def test_only_the_unchanged_picture_of_an_mp4_is_sent(self):
        path = self.full_mp4()
        before, changed = path.read_bytes(), path.stat().st_mtime_ns
        private = (b"THE CAPTION", b"loci", b"CHAPTERNAME", b"chpl", b"SUBTITLEWORDS", b"TRACKTITLE", b"HANDLERNAME", b"tmcd", b"soun")
        for words in private:
            self.assertIn(words, before)
        self.assertEqual(clip.inspect(before)[1], ["other data", "sound", "text", "video"])
        stub = self.stub()
        code, stdout, _err, record = self.live(stub, path=path)
        info, sent = record["clip"], stub.files["file_mock1"]["data"]
        self.assertEqual((code, info["converted"], info["picture_only"], info["sent_tracks"]), (0, False, True, ["video"]))
        self.assertIn("was not converted.\nOnly the picture is used.", stdout)
        self.assertNotIn("WARNING", stdout)
        for words in private:
            self.assertNotIn(words, stub.sent(*UPLOAD)[0][3])
        copy = self.file(sent, "sent.mp4")
        self.assertEqual(self.picture(copy), self.picture(path))
        turned = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream_side_data=rotation", "-of", "csv", str(copy)],
                                capture_output=True, text=True, check=True, timeout=60).stdout
        self.assertIn("90", turned)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), (before, changed))
        self.assertEqual([p.name for p in path.parent.iterdir()], ["a.mp4", "b.mp4", "m.txt", "s.srt"])
        self.assertEqual(info["sha256"], hashlib.sha256(before).hexdigest())

    @unittest.skipUnless(FFMPEG, "no ffmpeg")
    def test_a_picture_that_cannot_be_copied_is_converted(self):
        real = subprocess.run

        def no_copy(args, **options):
            return mock.Mock(returncode=1) if "copy" in args else real(args, **options)
        with mock.patch.object(clip.subprocess, "run", no_copy):
            code, stdout, _err, record = self.command(SAMPLE)
        self.assertEqual((code, record["clip"]["converted"], record["clip"]["sent_tracks"]), (0, True, ["video"]))
        self.assertIn("because its picture could not be copied", stdout)

    def test_a_copy_that_still_holds_other_tracks_is_not_sent(self):
        def keeps_all(args, **_options):
            Path(args[-1]).write_bytes(mp4(tracks=(b"vide", b"soun")))
            return mock.Mock(returncode=0)
        with mock.patch.object(clip.shutil, "which", return_value="ffmpeg"), mock.patch.object(clip.subprocess, "run", keeps_all):
            self.assert_refused(SAMPLE, "could not be separated")

    @unittest.skipUnless(FFMPEG, "no ffmpeg")
    def test_other_types_are_converted_and_only_the_picture_is_sent(self):
        for name, options in (("a.mov", ()), ("a.mkv", ("-c:v", "libx264")), ("a.avi", ()), ("a.webm", ("-c:v", "libvpx", "-c:a", "libopus"))):
            with self.subTest(name=name):
                path = self.make(name, *options, size="65x49" if name == "a.avi" else "64x48")
                stub = self.stub()
                code, stdout, stderr, record = self.live(stub, path=path)
                self.assertEqual(code, 0, stderr)
                sent = stub.files["file_mock1"]["data"]
                info = record["clip"]
                self.assertEqual((info["type"], info["converted"], info["sent_tracks"]), (name[2:], True, ["video"]))
                self.assertEqual((clip.kind(sent), hashlib.sha256(sent).hexdigest()), ("mp4", info["sent_sha256"]))
                self.assertEqual(info["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertAlmostEqual(info["seconds"], 2, delta=0.3)
                self.assertNotIn(b"THE CAPTION", sent)
                self.assertIn("Converted to MP4 with ffmpeg, because %s is not MP4." % name[2:], stdout)
                self.assertIn("Only the picture is used.", stdout)

    @unittest.skipUnless(FFMPEG, "no ffmpeg")
    def test_long_clip_and_unknown_length(self):
        self.assert_refused(self.make("long.mkv", "-c:v", "libx264", seconds=61), "longer than 60 seconds")
        path = self.make("live.mp4", "-movflags", "frag_keyframe+empty_moov")
        self.assertIsNone(clip.inspect(path.read_bytes())[0])
        code, stdout, _err, record = self.command(path)
        self.assertEqual((code, record["clip"]["converted"]), (0, False))
        self.assertAlmostEqual(record["clip"]["seconds"], 2, delta=0.3)


class RequestTests(Case):
    def test_requests_carry_the_clip_and_nothing_about_it(self):
        path = self.file(SAMPLE.read_bytes(), "how are you SECRETNAME.mp4")
        stub = self.stub()
        code, stdout, _err, record = self.live(stub, "--note", "CLAIMED meaning, CC BY", path=path)
        self.assertEqual(code, 0)
        self.assertEqual([(r[0], r[1]) for r in stub.requests if r[0] != "GET"],
                         [UPLOAD, CREATE, ("DELETE", "/v1/files/file_mock1")])
        create = stub.sent(*CREATE)[0]
        self.assertEqual(json.loads(create[3]), {"model": "iris.5.glance", "input": {"file_id": "file_mock1"}})
        self.assertTrue(create[2]["Idempotency-Key"])
        self.assertEqual(hashlib.sha256(stub.files["file_mock1"]["data"]).hexdigest(), record["clip"]["sent_sha256"])
        upload = stub.sent(*UPLOAD)[0][3]
        self.assertLess(upload.index(b'name="purpose"'), upload.index(b'name="file"'))
        for request in stub.requests:
            sent = json.dumps(request[2]).encode() + request[1].encode() + request[3]
            for private in (b"SECRETNAME", b"CLAIMED", b"koehashi", b"Koehashi"):
                self.assertNotIn(private, sent)
        self.assertEqual((record["recognized_text"], record["note_never_sent"]), (IRIS_TEXT, "CLAIMED meaning, CC BY"))
        self.assertRegex(stdout, r"IRIS 5 returned:  %s\n" % IRIS_TEXT)
        self.assertRegex(stdout, r"Your note:        CLAIMED meaning, CC BY \(kept here, never sent\)")

    def test_result_is_kept_as_returned(self):
        for text in ("wrong words", "  spaces  ", "", "a\nb\x1b[31m\u202e", "\u4f60\u597d", "\ud800"):
            with self.subTest(text=text):
                code, stdout, _err, record = self.live(self.stub(text=text), "--note", "right words")
                self.assertEqual((code, record["recognized_text"], record["hops"][0]["text"]), (0, text, text))
                self.assertNotIn("\x1b", stdout)
                self.assertNotIn("\u202e", stdout)
                if not text:
                    self.assertIn("IRIS 5 returned:  (no text)", stdout)

    def test_record(self):
        stub = self.stub()
        done = {"id": "mock_recognition_1", "status": "completed", "model": "iris.5.glance", "text": "Hi", "confidence": 0.8493,
                "usage": {"input_seconds": 2.4}, "segments": [{"start": 0, "end": 2.4, "text": "Hi"}]}
        stub.trouble[POLL] = [(200, done)]
        code, stdout, _err, record = self.live(stub)
        hop = record["hops"][0]
        self.assertEqual((code, record["schema"], record["version"], record["mode"], record["mock"], record["status"]),
                         (0, "koehashi-clip-record", 1, "live", False, "completed"))
        data, sent = SAMPLE.read_bytes(), stub.files["file_mock1"]["data"]
        self.assertEqual(record["clip"], {
            "name": SAMPLE.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "type": "mp4", "seconds": 3.0,
            "converted": False, "converted_because": None, "picture_only": bool(FFMPEG), "sent_bytes": len(sent),
            "sent_sha256": hashlib.sha256(sent).hexdigest(), "sent_tracks": ["video"]})
        self.assertEqual((hop["relative_score"], hop["billed_seconds"], hop["billed_seconds_source"]),
                         (0.8493, 2.4, "usage reported by Sign-Speak"))
        self.assertEqual((hop["estimated_cost_usd"], record["estimated_cost_usd"], record["cost_is_complete"]), (0.005, 0.005, True))
        self.assertEqual(hop["segments"], [{"start": 0, "end": 2.4, "text": "Hi"}])
        self.assertEqual([s["status"] for s in hop["file"]["statuses"]], ["processing", "ready"])
        self.assertEqual((hop["job"]["id"], hop["job"]["statuses"][-1]["status"]), ("mock_recognition_1", "completed"))
        self.assertTrue(record["started_at"] and record["ended_at"] and record["total_ms"] >= hop["duration_ms"] >= 0)
        self.assertTrue(all(call["http_status"] for call in hop["calls"] + record["cleanup"]["calls"]))
        self.assert_nothing_left(stub, record)
        self.assertIn("Relative score:   0.849 (it does not tell you whether the text is right)", stdout)
        self.assertIn("Estimated cost:   $0.0050 for 2.4 s", stdout)
        self.assertNotIn("%", stdout)

    def test_clip_that_sign_speak_measures_as_too_long(self):
        stub = self.stub()
        with mock.patch.object(mock_signspeak, "CLIP_SECONDS", 600.0):
            result = self.live(stub)
        self.assert_failed(result, "checking the uploaded clip", "clip_too_long")
        self.assertEqual(stub.sent(*CREATE), [])
        self.assert_nothing_left(stub, result[3])


class FailureTests(Case):
    def test_refusals_at_every_step(self):
        for where, step in ((UPLOAD, "upload"), (FILE, "checking the uploaded clip"), (CREATE, "recognition"), (POLL, "recognition")):
            for status, code in ((401, "invalid_api_key"), (402, "insufficient_credits"), (422, "unsupported_media"), (429, "quota_exceeded")):
                with self.subTest(step=step, status=status):
                    stub = self.stub({where: [refuse(status, code)] * 9})
                    result = self.live(stub)
                    self.assert_failed(result, step, code)
                    self.assertEqual(result[3]["hops"][0]["error"]["http_status"], status)
                    self.assertEqual(len(stub.sent(*where)), 1)
                    self.assert_nothing_left(stub, result[3])
                    self.assertIn("No recognition was started" if where != POLL else "Cost: unknown", result[1])

    def test_busy_replies_are_retried(self):
        for where in (UPLOAD, FILE, CREATE, POLL):
            for status in (429, 503):
                with self.subTest(where=where, status=status):
                    busy = refuse(status, "busy")
                    self.assertEqual(self.live(self.stub({where: [busy + ({"Retry-After": "7"},), busy]}))[0], 0)
                    self.assertIn(7.0, self.clock.waits)
                    stub = self.stub({where: [busy] * 9})
                    self.assertEqual(self.live(stub)[0], 1)
                    self.assertEqual(len(stub.sent(*where)), 3)
                    stub = self.stub({where: [busy + ({"Retry-After": "3600"},)]})
                    self.assertEqual(self.live(stub)[0], 1)
                    self.assertEqual(len(stub.sent(*where)), 1)

    def test_lost_answers_and_error_500(self):
        for trouble in (None, refuse(500, "internal_error")):
            for where in (FILE, CREATE, POLL):
                with self.subTest(where=where, trouble=trouble):
                    stub = self.stub({where: [trouble, trouble]})
                    self.assertEqual(self.live(stub)[0], 0)
                    self.assertEqual(len(stub.jobs), 1)
            stub = self.stub({UPLOAD: [trouble]})
            code, stdout, _err, record = self.live(stub)
            self.assertEqual((code, len(stub.sent(*UPLOAD)), record["cleanup"]["complete"]), (1, 1, False))
            self.assertIn("WARNING: the uploaded clip may still be at Sign-Speak: (id unknown)", stdout)

    def test_unusable_replies(self):
        for raw in (b"not json", b"[]", b"{}"):
            for where, step in ((UPLOAD, "upload"), (FILE, "checking the uploaded clip"), (CREATE, "recognition"), (POLL, "recognition")):
                with self.subTest(raw=raw, step=step):
                    self.assert_failed(self.live(self.stub({where: [(200, raw)]})), step, "bad_response")
        no_text = (200, {"id": "mock_recognition_1", "status": "completed"})
        self.assert_failed(self.live(self.stub({POLL: [no_text]})), "recognition", "bad_response")

    def test_rejected_files_failed_and_endless_jobs(self):
        rejected = {"id": "file_mock1", "status": "rejected", "error": {"code": "unsupported_media", "message": "VENDOR WORDS"}}
        stub = self.stub({FILE: [(200, rejected)]})
        result = self.live(stub)
        self.assert_failed(result, "checking the uploaded clip", "unsupported_media")
        self.assertNotIn("VENDOR WORDS", json.dumps(result))
        self.assertEqual(stub.sent(*CREATE), [])
        self.assert_nothing_left(stub, result[3])
        for status, code in (("failed", "processing_failed"), ("canceled", "job_canceled"), ("in_progress", "timed_out")):
            stub = self.stub(status=status)
            result = self.live(stub)
            self.assert_failed(result, "recognition", code)
            self.assertIn("Cost: unknown", result[1])
            self.assert_nothing_left(stub, result[3])
        self.assertEqual(result[3]["hops"][0]["job"]["cancel_http_status"], 200)

    def test_failed_delete(self):
        stub = self.stub({("DELETE", "/v1/files/.*"): [refuse(403, "no")] * 9})
        code, stdout, _err, record = self.live(stub)
        self.assertEqual((code, record["status"], record["recognized_text"]), (1, "completed", IRIS_TEXT))
        self.assertEqual(record["cleanup"]["files"][0], {"file_id": "file_mock1", "hop": "recognition", "deleted": False, "http_status": 403})
        self.assertIn("WARNING: the uploaded clip may still be at Sign-Speak: file_mock1", stdout)
        self.assertNotIn("was deleted", stdout)

    def test_stopping_cancels_the_job_and_deletes_the_clip(self):
        for during in (UPLOAD, CREATE):
            with self.subTest(during=during):
                stub = self.stub(status="in_progress")

                def sleep(_seconds):
                    if stub.sent(*during):
                        raise KeyboardInterrupt
                code, stdout, _err, record = self.live(stub, sleep=sleep)
                self.assertEqual((code, record["status"], record["recognized_text"]), (1, "stopped", None))
                self.assertIn("Stopped from the keyboard", stdout)
                self.assert_nothing_left(stub, record)
                if during == CREATE:
                    self.assertEqual(record["hops"][0]["job"]["cancel_http_status"], 200)

    def test_a_bug_still_deletes_the_clip(self):
        stub = self.stub()
        with mock.patch.object(translate_clip.ClipRun, "_text", side_effect=RuntimeError("bug")), self.assertRaises(RuntimeError):
            self.live(stub)
        self.assertEqual(sorted(stub.deleted), sorted(stub.files))


class CommandTests(Case):
    def test_default_is_the_stand_in_even_with_a_key_present(self):
        opened, real = [], vendor.Client._send
        with mock.patch.object(vendor.Client, "_send", lambda self, m, url, h, b: opened.append((url, h)) or real(self, m, url, h, b)):
            code, stdout, _err, record = self.command(SAMPLE, environ={KEY_NAME: FAKE_KEY, "SIGN_SPEAK_BASE_URL": "https://example.com"})
        self.assertEqual((code, record["mode"], record["mock"]), (0, "mock", True))
        self.assertTrue(opened and all(url.startswith("http://127.0.0.1:") for url, _h in opened))
        self.assertNotIn(FAKE_KEY, json.dumps(opened))
        self.assertTrue(record["recognized_text"].startswith("[mock]"))
        for words in ("MOCK: offline stand-in", "MOCK run completed", "Nothing was charged", "would cost about $0.006"):
            self.assertIn(words, stdout)
        self.assertNotIn("LIVE", stdout)

    def test_live_without_a_key_sends_nothing(self):
        with mock.patch.object(vendor.Client, "_send", side_effect=AssertionError("a request was made")):
            for environ, reader in (({}, lambda name: None), ({"KOEHASHI_KEY_SOURCE": "process"}, no_user_env)):
                code, _out, stderr, record = self.command(SAMPLE, "--live", environ=environ, reader=reader)
                self.assertEqual((code, record), (2, None))
                self.assertIn("Not configured", stderr)

    def test_saved_key_never_goes_to_a_stub_and_other_hosts_are_refused(self):
        stub = self.stub()
        self.assertEqual(self.command(SAMPLE, "--live", environ={"SIGN_SPEAK_BASE_URL": stub.base_url})[0], 2)
        self.assertEqual(stub.requests, [])
        for url in ("https://example.com/v1", "http://api.sign-speak.com/v1", "https://api.sign-speak.com.example.com/v1"):
            code, _out, stderr, record = self.command(SAMPLE, "--live", environ={"SIGN_SPEAK_BASE_URL": url, KEY_NAME: FAKE_KEY})
            self.assertEqual((code, record), (2, None))
            self.assertIn("base URL", stderr)

    def test_no_secret_is_shown_or_saved(self):
        echo = (400, {"error": {"code": FAKE_KEY, "message": "VENDOR WORDS " + FAKE_KEY}}, {"request-id": FAKE_KEY})
        for trouble in ({}, {UPLOAD: [echo]}, {FILE: [echo]}, {CREATE: [echo]}, {POLL: [echo]}, {("DELETE", "/v1/files/.*"): [echo]}):
            stub = self.stub(trouble)
            path = self.file(SAMPLE.read_bytes())
            _code, stdout, stderr, record = self.live(stub, path=path)
            self.assertIn("LIVE", stdout)
            saved = json.dumps(record)
            for secret in (FAKE_KEY, "s8k_", "Bearer", "Authorization", "VENDOR WORDS", stub.origin, "127.0.0.1"):
                self.assertNotIn(secret, stdout + stderr + saved)
            self.assertNotIn(str(path.parent), saved)
            self.assertNotIn(path.parent.name, saved)

    def test_output_folder_and_note(self):
        folder = self.folder()
        (folder / "keep.txt").write_text("mine")
        code, _out, stderr, _record = self.command(SAMPLE, out=folder)
        self.assertEqual((code, [p.name for p in folder.iterdir()]), (2, ["keep.txt"]))
        self.assertIn("already exists", stderr)
        self.assertEqual(self.command(SAMPLE, out=folder / "keep.txt" / "run")[0], 2)
        out = folder / "run"
        self.assertEqual(self.command(SAMPLE, out=out)[0], 0)
        self.assertEqual([p.name for p in out.iterdir()], ["record.json"])  # no media
        self.assertEqual(self.command(SAMPLE, "--note", "x" * 501)[0], 2)

    def test_the_file_id_is_saved_while_running(self):
        """If the program is killed, the id needed to clean up is on disk."""
        stub, seen = self.stub(), []
        real = translate_clip.write
        with mock.patch.object(translate_clip, "write", lambda f, n, data: seen.append(json.loads(data)) or real(f, n, data)):
            self.live(stub)
        first = next(r for r in seen if r["cleanup"]["files"] and r["cleanup"]["files"][0]["file_id"])
        self.assertEqual((first["status"], first["cleanup"]["files"][0]["deleted"]), ("running", False))

    def test_runs_as_a_program(self):
        out = self.folder() / "run"
        path = self.file(SAMPLE.read_bytes(), "\u4f60 clip.mp4")
        done = subprocess.run([sys.executable, str(STAGE9 / "translate_clip.py"), str(path), "--out", str(out)],
                              capture_output=True, encoding="utf-8", timeout=60, cwd=str(self.folder()))
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("[mock]", done.stdout)
        self.assertIn("\u4f60 clip.mp4", done.stdout)


class RepositoryTests(unittest.TestCase):
    def files(self):
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "stage-9", "harness/test_stage9.py"],
                             cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.split("\n")
        self.assertIn("stage-9/RUN.md", out)
        return [ROOT / f for f in out if f]

    def test_no_media_and_no_claims(self):
        for path in self.files():
            self.assertIn(path.suffix, (".py", ".md"), path)
            if path.name != "test_stage9.py":
                text = path.read_text(encoding="utf-8").lower()
                for claim in ("bleu", "certified", "% accura", "accuracy of", "instant translation"):
                    self.assertNotIn(claim, text, path)

    def test_records_are_ignored_by_git(self):
        done = subprocess.run(["git", "check-ignore", "-q", "stage-9/runs/x/record.json"], cwd=str(ROOT))
        self.assertEqual(done.returncode, 0)

    def test_no_secret_in_the_whole_repository(self):
        import stage1
        listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                                cwd=str(ROOT), capture_output=True, check=True).stdout.decode("utf-8").split("\0")
        findings = []
        harness = stage1.Harness(ROOT / "stage-1", 18999)
        for name in filter(None, listed):
            harness.scan_file(ROOT / name, name, findings, [])
        self.assertGreater(len(listed), 100)
        self.assertEqual(findings, [])


if __name__ == "__main__":
    unittest.main()
