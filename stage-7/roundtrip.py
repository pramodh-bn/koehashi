"""Koehashi Stage 7: one round trip through Sign-Speak, with made-up content.

New for the IRIS 5 Hackathon, isolated from Stages 1-6. One command runs one
chain, and each step works only on what the step before it produced:

    text -> speech -> speech-to-text -> signing avatar -> IRIS 5 -> text

    python stage-7/roundtrip.py            offline stand-in (default)
    python stage-7/roundtrip.py --live     real Sign-Speak, uses credit

Results go to a new folder: index.html, record.json and the two media files.
See RUN.md.
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE.parent / "stage-6"):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))
import report  # noqa: E402
import signspeak  # noqa: E402  (Stage 6: key loader and address check)
from vendor import Client, VendorError  # noqa: E402

DEFAULT_TEXT = "Good morning. How are you?"
MAX_TEXT = 200  # characters; keeps one run to well under a minute of media
VOICE = AVATAR = "default-female"
# US dollars a minute, from the owner's rate page on 2026-12-29.
RATES = {"speech": 0.03, "transcription": 0.01, "avatar": 0.40, "recognition": 0.125}
HOPS = (("speech", "Text to speech", None),
        ("transcription", "Speech to text", "asr.1"),
        ("avatar", "Signing avatar", "slg.3.md"),
        ("recognition", "IRIS 5 sign recognition", "iris.5.glance"))


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class RoundTrip:
    """Runs the chain once. `record` always says what really happened so far."""

    def __init__(self, client, text, mock, on_change=lambda record: None):
        self.client = client
        self.on_change = on_change
        self.media = {}  # file name -> bytes
        self.record = {
            "schema": "koehashi-roundtrip-record", "version": 1,
            "mode": "mock" if mock else "live", "mock": mock,
            "status": "running", "started_at": utc_now(), "ended_at": None, "total_ms": None,
            "original_text": text, "heard_text": None, "recognized_text": None,
            "voice": VOICE, "avatar": AVATAR,
            "hops": [{"hop": name, "label": label, "status": "not_run", "model_requested": model,
                      "model_reported": None, "started_at": None, "ended_at": None, "duration_ms": None,
                      "calls": [], "file": None, "job": None, "text": None, "segments": [],
                      "relative_score": None, "billed_seconds": None, "billed_seconds_source": None,
                      "estimated_cost_usd": None, "error": None}
                     for name, label, model in HOPS],
            "cleanup": {"calls": [], "files": [], "complete": None},
            "estimated_cost_usd": None, "cost_is_complete": None, "rates_usd_per_minute": RATES,
        }
        self.hops = {hop["hop"]: hop for hop in self.record["hops"]}

    def run(self):
        started = time.monotonic()
        steps = {"speech": self._speech, "transcription": self._transcription,
                 "avatar": self._avatar, "recognition": self._recognition}
        value = self.record["original_text"]
        try:
            for name, _label, _model in HOPS:
                value = self._hop(name, steps[name], value)
            self.record["status"] = "completed"
        except VendorError:
            self.record["status"] = "failed"
        except KeyboardInterrupt:
            self.record["status"] = "stopped"
        except BaseException:
            self.record["status"] = "crashed"
            raise
        finally:
            self._clean_up()
            self._add_costs()
            self.record["ended_at"] = utc_now()
            self.record["total_ms"] = round((time.monotonic() - started) * 1000)
            self.on_change(self.record)
        return self.record

    def _hop(self, name, step, value):
        hop = self.hops[name]
        hop.update(status="running", started_at=utc_now())
        self.client.calls = hop["calls"]
        self.on_change(self.record)
        started = time.monotonic()
        try:
            result = step(hop, value)
            hop["status"] = "completed"
            return result
        except VendorError as err:
            hop.update(status="failed", error=err.public())
            raise
        except BaseException as err:
            stopped = isinstance(err, KeyboardInterrupt)
            hop.update(status="stopped" if stopped else "failed",
                       error={"code": "stopped" if stopped else "internal_error", "http_status": None,
                              "message": "Stopped from the keyboard." if stopped else "The program failed here."})
            raise
        finally:
            hop["ended_at"] = utc_now()
            hop["duration_ms"] = round((time.monotonic() - started) * 1000)
            self.on_change(self.record)

    # ---- the four steps

    def _speech(self, hop, text):
        audio = self.client.speech({"input": text, "voice": VOICE})
        self.media["speech.mp3"] = audio
        return audio

    def _transcription(self, hop, audio):
        file_id = self._upload(hop, "audio.mp3", "audio/mpeg", audio)
        # The speech reply carries no usage. Speech is billed by its length,
        # which Sign-Speak has now measured.
        self._bill("speech", hop["file"]["duration_sec"], "length of the audio, measured by Sign-Speak")
        job = self._job(hop, "/audio/transcriptions",
                        {"model": hop["model_requested"], "input": {"file_id": file_id}, "language": "en"})
        heard = self._text(hop, job)
        self.record["heard_text"] = heard
        if not heard.strip():
            raise VendorError("no_text")
        if len(heard) > 3 * MAX_TEXT:
            raise VendorError("text_too_long")
        return heard

    def _avatar(self, hop, heard):
        job = self._job(hop, "/sign/generations",
                        {"model": hop["model_requested"], "input": {"text": heard}, "avatar": AVATAR})
        self._segments(hop, job)
        output = job.get("output")
        video = self.client.download(output.get("url") if isinstance(output, dict) else None)
        self.media["avatar.mp4"] = video
        return video

    def _recognition(self, hop, video):
        # IRIS 5 gets the video and nothing else: no hint, no metadata, and a
        # file name that says nothing about the sentence.
        file_id = self._upload(hop, "video.mp4", "video/mp4", video)
        job = self._job(hop, "/sign/translations",
                        {"model": hop["model_requested"], "input": {"file_id": file_id}, "response_format": "json"})
        self.record["recognized_text"] = self._text(hop, job)
        score = job.get("confidence")
        hop["relative_score"] = score if is_number(score) else None

    # ---- shared parts

    def _upload(self, hop, name, mime_type, data):
        hop["file"] = {"file_id": None, "bytes": len(data), "statuses": [], "duration_sec": None}
        entry = {"file_id": None, "hop": hop["hop"], "deleted": False, "http_status": None}
        self.record["cleanup"]["files"].append(entry)  # before sending: the answer may get lost
        try:
            file = self.client.upload(name, mime_type, data)
        except VendorError as err:
            if err.http_status == 503 or 400 <= (err.http_status or 0) < 500:
                self.record["cleanup"]["files"].remove(entry)  # refused, so nothing was stored
            raise
        entry["file_id"] = hop["file"]["file_id"] = file["id"]
        self.on_change(self.record)
        ready = self.client.wait_for_file(file, lambda s: self._note(hop["file"], s))
        length = ready.get("duration_sec")
        hop["file"]["duration_sec"] = length if is_number(length) else None
        return file["id"]

    def _job(self, hop, path, body):
        hop["job"] = {"id": None, "statuses": [], "cancel_http_status": None}
        job = self.client.run_job(path, body, hop["job"], lambda s: self._note(hop["job"], s))
        model = job.get("model")
        hop["model_reported"] = model if isinstance(model, str) else None
        usage = job.get("usage")
        self._bill(hop["hop"], usage.get("input_seconds") if isinstance(usage, dict) else None,
                   "usage reported by Sign-Speak")
        return job

    def _note(self, target, status):
        if not target["statuses"] or target["statuses"][-1]["status"] != status:
            target["statuses"].append({"status": status, "at": utc_now()})
            self.on_change(self.record)

    def _text(self, hop, job):
        if not isinstance(job.get("text"), str):
            raise VendorError("bad_response")
        hop["text"] = job["text"]
        self._segments(hop, job)
        return job["text"]

    def _segments(self, hop, job):
        for part in job.get("segments") or []:
            if isinstance(part, dict):
                hop["segments"].append({"start": part.get("start") if is_number(part.get("start")) else None,
                                        "end": part.get("end") if is_number(part.get("end")) else None,
                                        "text": str(part.get("text") or "")})

    def _bill(self, name, seconds, source):
        if is_number(seconds):
            self.hops[name].update(billed_seconds=seconds, billed_seconds_source=source,
                                   estimated_cost_usd=round(seconds / 60 * RATES[name], 6))

    def _add_costs(self):
        used = [hop for hop in self.record["hops"] if hop["status"] != "not_run"]
        known = [hop["estimated_cost_usd"] for hop in used if hop["estimated_cost_usd"] is not None]
        self.record["estimated_cost_usd"] = round(sum(known), 6)
        self.record["cost_is_complete"] = len(known) == len(used)

    def _clean_up(self):
        cleanup = self.record["cleanup"]
        self.client.calls = cleanup["calls"]
        for entry in cleanup["files"]:
            if entry["file_id"]:
                entry["deleted"], entry["http_status"] = self.client.delete_file(entry["file_id"])
        cleanup["complete"] = all(entry["deleted"] for entry in cleanup["files"])


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def live_client(environ, user_env_reader):
    base_url = signspeak.check_base_url(environ.get("SIGN_SPEAK_BASE_URL"))
    # A key saved in the Windows User environment only ever goes to the
    # official API, never to a test stub.
    allow_user_env = base_url == signspeak.OFFICIAL_BASE_URL and environ.get("KOEHASHI_KEY_SOURCE") != "process"
    key = signspeak.load_api_key(environ, user_env_reader, allow_user_env)
    return Client(key, base_url) if key else None


def write(folder, name, data):
    """Replace the file in one step, so a stop never leaves half a record."""
    part = folder / (name + ".part")
    part.write_bytes(data)
    part.replace(folder / name)


def main(argv=None, environ=os.environ, user_env_reader=signspeak.read_windows_user_env):
    parser = argparse.ArgumentParser(description="Run one round trip: text, speech, text, signing avatar, IRIS 5, text.")
    parser.add_argument("--live", action="store_true", help="call the real Sign-Speak API (uses credit)")
    parser.add_argument("--text", default=DEFAULT_TEXT, help="sentence to send; made-up content only")
    parser.add_argument("--out", type=Path, help="new folder for the results")
    args = parser.parse_args(argv)
    text = args.text.strip()
    if not 1 <= len(text) <= MAX_TEXT:
        parser.error("--text must have 1 to %d characters" % MAX_TEXT)

    stand_in = None
    if args.live:
        try:
            client = live_client(environ, user_env_reader)
        except ValueError as err:
            parser.error(str(err))
        if client is None:
            print("Not configured: this computer has no Sign-Speak key. Nothing was sent.", file=sys.stderr)
            return 2
    mode = "live" if args.live else "mock"
    out = args.out or HERE / "runs" / (time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + mode)
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        parser.error("%s already exists; choose a new folder" % out)

    def save(record):
        write(out, "record.json", json.dumps(record, indent=2, ensure_ascii=False).encode("utf-8"))

    if not args.live:
        from mock_signspeak import MOCK_KEY, MockSignSpeak
        stand_in = MockSignSpeak()
        client = Client(MOCK_KEY, stand_in.base_url, poll_seconds=0.05)
    print("LIVE: calling Sign-Speak, uses credit." if args.live
          else "MOCK: offline stand-in, nothing is recognized or signed.", flush=True)
    trip = RoundTrip(client, text, mock=not args.live, on_change=save)
    try:
        trip.run()
    finally:
        if stand_in:
            stand_in.close()
        for name, data in trip.media.items():
            write(out, name, data)
        write(out, "index.html", report.page(trip.record, trip.media).encode("utf-8"))
    print(report.summary(trip.record))
    print("Results: %s" % (out / "index.html"))
    return 0 if trip.record["status"] == "completed" and trip.record["cleanup"]["complete"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
