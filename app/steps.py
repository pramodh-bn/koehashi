"""The steps at Sign-Speak that every part of the app shares, and their record.

    speech         text -> voice
    transcription  recording -> text
    avatar         text -> signing video
    recognition    signing video -> text (IRIS 5)

The record always says what really happened so far: times, statuses, usage,
estimated cost, errors and whether each upload was deleted. It never holds
audio, video, the key, links or Sign-Speak's own error text.
"""

import time
from datetime import datetime, timezone

from .vendor import VendorError

VOICE = AVATAR = "default-female"
MAX_HEARD = 1000  # characters
# US dollars a minute, from the owner's rate page on 2026-12-29.
RATES = {"speech": 0.03, "transcription": 0.01, "avatar": 0.40, "recognition": 0.125}
HOPS = {"speech": ("Text to speech", None),
        "transcription": ("Speech to text", "asr.1"),
        "avatar": ("Signing avatar", "slg.3.md"),
        "recognition": ("IRIS 5 sign recognition", "iris.5.glance")}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def write_record(folder, text):
    """Keeps record.json current, so a crash or restart loses no evidence.

    Another program may hold the file for a moment. A record that cannot be
    written must not stop a step, or its uploads would not be deleted.
    """
    # Half a character pair cannot be written as UTF-8; it becomes a JSON escape.
    data = text.encode("utf-8", "backslashreplace")
    for _attempt in range(5):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            part = folder / "record.json.part"
            part.write_bytes(data)
            part.replace(folder / "record.json")
            return
        except OSError:
            time.sleep(0.05)
    print("koehashi: WARNING: record.json could not be updated.", flush=True)


def mp3_seconds(data):
    """Length of an MP3 from its frame headers, or None. Speech is billed by it."""
    rates = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
    kbps = {True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
            False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}
    at, total = 0, 0.0
    if data[:3] == b"ID3" and len(data) > 10:
        at = 10 + sum((byte & 0x7F) << shift for byte, shift in zip(data[6:10], (21, 14, 7, 0)))
    while at + 4 <= len(data):
        version, rate, speed = (data[at + 1] >> 3) & 3, (data[at + 2] >> 2) & 3, data[at + 2] >> 4
        if (data[at] != 0xFF or data[at + 1] & 0xE6 != 0xE2 or version == 1 or rate == 3 or not 0 < speed < 15):
            at += 1
            continue
        first = version == 3
        hertz = rates[version][rate]
        at += (144 if first else 72) * kbps[first][speed] * 1000 // hertz + ((data[at + 2] >> 1) & 1)
        total += (1152 if first else 576) / hertz
    return round(total, 3) or None


class Steps:
    """Runs some of the steps. A subclass says which, in what order, and adds to `record`."""

    def __init__(self, client, names, on_change=lambda record: None):
        self.client = client
        self.on_change = on_change
        self.media = {}  # file name -> bytes
        self.hops = {name: {"hop": name, "label": HOPS[name][0], "status": "not_run", "model_requested": HOPS[name][1],
                            "model_reported": None, "started_at": None, "ended_at": None, "duration_ms": None,
                            "calls": [], "file": None, "job": None, "text": None, "segments": [],
                            "relative_score": None, "billed_seconds": None, "billed_seconds_source": None,
                            "estimated_cost_usd": None, "error": None} for name in names}
        self.record = {"hops": list(self.hops.values()), "cleanup": {"calls": [], "files": [], "complete": None},
                       "estimated_cost_usd": 0.0, "cost_is_complete": True}

    def _hop(self, name, step, *args):
        hop = self.hops[name]
        hop.update(status="running", started_at=utc_now())
        self.client.calls = hop["calls"]
        self.on_change(self.record)
        started = time.monotonic()
        try:
            result = step(hop, *args)
            hop["status"] = "completed"
            return result
        except VendorError as err:
            hop.update(status="failed", error=err.public())
            raise
        except BaseException as err:
            stopped = isinstance(err, KeyboardInterrupt)
            hop.update(status="stopped" if stopped else "failed",
                       error={"code": "stopped" if stopped else "internal_error", "http_status": None,
                              "message": "Canceled." if stopped else "The program failed here."})
            raise
        finally:
            hop["ended_at"] = utc_now()
            hop["duration_ms"] = round((time.monotonic() - started) * 1000)
            self.on_change(self.record)

    # ---- the four steps

    def _speech(self, hop, text):
        audio = self.client.speech({"input": text, "voice": VOICE})
        self.media["speech.mp3"] = audio
        self._bill("speech", mp3_seconds(audio), "length of the audio received, measured by this app")
        return audio

    def _transcription(self, hop, audio, name, mime_type):
        file_id = self._upload(hop, name, mime_type, audio)
        job = self._job(hop, "/audio/transcriptions",
                        {"model": hop["model_requested"], "input": {"file_id": file_id}, "language": "en"})
        heard = self._text(hop, job)
        self.record["heard_text"] = heard
        if not heard.strip():
            raise VendorError("no_text")
        if len(heard) > MAX_HEARD:
            raise VendorError("text_too_long")
        return heard

    def _avatar(self, hop, text):
        job = self._job(hop, "/sign/generations",
                        {"model": hop["model_requested"], "input": {"text": text}, "avatar": AVATAR})
        self._segments(hop, job)
        output = job.get("output")
        video = self.client.download(output.get("url") if isinstance(output, dict) else None)
        self.media["avatar.mp4"] = video
        return video

    def _recognition(self, hop, video, mime_type="video/mp4"):
        # IRIS 5 gets the video and nothing else: no hint, no metadata, and a
        # file name that says nothing about what is signed.
        file_id = self._upload(hop, "video." + mime_type.rpartition("/")[2], mime_type, video)
        job = self._job(hop, "/sign/translations", {"model": hop["model_requested"], "input": {"file_id": file_id}})
        self.record["recognized_text"] = self._text(hop, job)
        score = job.get("confidence")
        hop["relative_score"] = score if is_number(score) else None

    # ---- shared parts

    def _check_length(self, seconds):
        """A subclass raises VendorError here if the upload is too long to pay for."""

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
        length = self.client.wait_for_file(file, lambda s: self._note(hop["file"], s)).get("duration_sec")
        if is_number(length):
            hop["file"]["duration_sec"] = length
            self._check_length(length)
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
            if entry["file_id"] and not entry["deleted"]:
                entry["deleted"], entry["http_status"] = self.client.delete_file(entry["file_id"])
        cleanup["complete"] = all(entry["deleted"] for entry in cleanup["files"])
