"""What does IRIS 5 read in this video file?

One command sends one short clip and prints exactly what IRIS 5 returned.

    python -m app.clip clip.mp4            offline stand-in (default)
    python -m app.clip clip.mp4 --live     real Sign-Speak, uses credit

The file is checked on this computer first. With ffmpeg, only the picture is
sent: copied unchanged from an MP4 file, or converted from another known type.
Without ffmpeg, an MP4 file is sent as it is and other types are refused. The
original file is only ever read. Types are recognized by content, not by name.

Only send clips you are allowed to send. See RUN.md.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import events, keys
from .mock_vendor import MOCK_KEY, MockSignSpeak
from .steps import RATES, Steps, utc_now, write_record
from .vendor import Client, VendorError

RUNS = Path(__file__).resolve().parent.parent / "runs"
MAX_NOTE = 500  # characters
MAX_SECONDS = 60
MAX_BYTES = 100 << 20
CONVERT_SECONDS = 180


class ClipProblem(Exception):
    """Why the file cannot be used, in words for the person running this."""


def load(path):
    """(what is known about the clip, the MP4 to send)"""
    path = Path(path)
    try:
        if not path.exists():
            raise ClipProblem("There is no file at %s." % path)
        if not path.is_file():
            raise ClipProblem("%s is not a file." % path)
        size = path.stat().st_size
        if size == 0:
            raise ClipProblem("The file is empty.")
        if size > MAX_BYTES:
            raise ClipProblem("The file has %.0f MB. The limit is %d MB." % (size / (1 << 20), MAX_BYTES >> 20))
        data = path.read_bytes()
    except OSError as err:
        raise ClipProblem("The file could not be read (%s)." % type(err).__name__) from None
    info = {"name": path.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "type": kind(data)}
    if info["type"] is None:
        raise ClipProblem("This is not a video type that can be used. Use MP4, MOV, 3GP, WebM, MKV or AVI.")
    mp4, ffmpeg = info["type"] == "mp4", shutil.which("ffmpeg")
    reason = None if mp4 else "%s is not MP4" % info["type"]
    if mp4:
        seconds, tracks = inspect(data)
        check_length(seconds)
        if ffmpeg:
            data = picture_only(ffmpeg, path, "mp4", ["-c:v", "copy"])
            reason = None if data else "its picture could not be copied"
        elif seconds is None:
            reason = "the file does not say how long it is"
    if reason:
        if not ffmpeg:
            raise ClipProblem("The clip must be converted to MP4 first (%s), and ffmpeg is not installed. "
                              "Install ffmpeg, or save the clip as MP4." % reason)
        # Even width and height, which this kind of video needs.
        data = picture_only(ffmpeg, path, info["type"], [
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p"])
        if not data:
            raise ClipProblem("ffmpeg could not convert the clip to MP4. The file may be damaged.")
    if ffmpeg:
        seconds, tracks = inspect(data)
        if tracks != ["video"]:
            raise ClipProblem("The picture could not be separated from the rest of the file.")
        check_length(seconds)
    if not seconds:
        raise ClipProblem("The length of the video could not be found.")
    if len(data) > MAX_BYTES:
        raise ClipProblem("The prepared clip is larger than %d MB, which is the limit." % (MAX_BYTES >> 20))
    info.update(seconds=round(seconds, 3), converted=bool(reason), converted_because=reason, picture_only=bool(ffmpeg),
                sent_bytes=len(data), sent_sha256=hashlib.sha256(data).hexdigest(), sent_tracks=tracks)
    return info, data


def check_length(seconds):
    if seconds and seconds > MAX_SECONDS:
        raise ClipProblem("The clip is longer than %d seconds, which is the limit." % MAX_SECONDS)


def kind(data):
    if data[4:8] == b"ftyp":
        return "mov" if data[8:12] == b"qt  " else "3gp" if data[8:10] == b"3g" else "mp4"
    if data[4:8] in (b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"):
        return "mov"  # older QuickTime files have no type at the start
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm" if b"webm" in data[:64] else "mkv"
    if data[:4] == b"RIFF" and data[8:12] == b"AVI ":
        return "avi"
    return None


def boxes(data, at, end):
    """An MP4 file is a list of boxes: length, name, content."""
    while at < end:
        size, name, head = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8], 8
        if size == 1:
            size, head = int.from_bytes(data[at + 8:at + 16], "big"), 16
        elif size == 0:
            size = end - at
        if size < head or at + size > end:
            raise ClipProblem("The video file is damaged or incomplete.")
        yield name, at + head, at + size
        at += size


def inspect(data):
    """(seconds or None if the file does not say, kinds of track in it)"""
    parts = {name: (start, end) for name, start, end in boxes(data, 0, len(data))}
    if b"moov" not in parts or b"mdat" not in parts:
        raise ClipProblem("The file has no video in it, or is incomplete.")
    seconds, tracks = None, set()
    for name, start, end in boxes(data, *parts[b"moov"]):
        if name == b"mvhd":
            wide = data[start:start + 1] == b"\x01"  # 64-bit times
            scale_at = start + (20 if wide else 12)
            scale = int.from_bytes(data[scale_at:scale_at + 4], "big")
            length = int.from_bytes(data[scale_at + 4:scale_at + (12 if wide else 8)], "big")
            unknown = length in (0, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF)
            seconds = None if unknown or not scale else length / scale
        elif name == b"trak":
            for inner, media, media_end in boxes(data, start, end):
                if inner == b"mdia":
                    tracks |= {data[s + 8:s + 12] for n, s, _e in boxes(data, media, media_end) if n == b"hdlr"}
    if b"vide" not in tracks:
        raise ClipProblem("The file has no video in it.")
    names = {b"vide": "video", b"soun": "sound", b"text": "text", b"sbtl": "text", b"subt": "text", b"clcp": "text"}
    return seconds, sorted({names.get(track, "other data") for track in tracks})


def picture_only(ffmpeg, path, type_, how):
    """An MP4 with the picture and nothing else: no sound, subtitles, title or location. Empty if that failed."""
    source = {"mp4": "mov", "mov": "mov", "3gp": "mov", "webm": "matroska", "mkv": "matroska", "avi": "avi"}[type_]
    with tempfile.TemporaryDirectory(prefix="koehashi-clip-") as folder:
        out = Path(folder) / "clip.mp4"
        try:
            # Two seconds more than the limit, so that a longer clip is noticed.
            done = subprocess.run(
                [ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-f", source,
                 "-i", "file:" + str(path.resolve()), "-map", "0:v:0", "-map_metadata", "-1", "-map_chapters", "-1",
                 "-t", str(MAX_SECONDS + 2), *how, "-movflags", "+faststart", str(out)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=CONVERT_SECONDS)
            return out.read_bytes() if done.returncode == 0 else b""
        except (OSError, subprocess.TimeoutExpired):
            return b""


# ---- the run


class TooLong(VendorError):
    def __init__(self):
        Exception.__init__(self, "Sign-Speak measured the clip as longer than %d seconds." % MAX_SECONDS)
        self.code = "clip_too_long"
        self.http_status = None


class ClipRun(Steps):
    """The recognition step on its own."""

    def __init__(self, client, info, note, mock, on_change=lambda record: None):
        super().__init__(client, ["recognition"], on_change)
        self.record = {"schema": "koehashi-clip-record", "version": 1, "mode": "mock" if mock else "live", "mock": mock,
                       "status": "running", "started_at": utc_now(), "ended_at": None, "total_ms": None,
                       "clip": info, "note_never_sent": note, "recognized_text": None, **self.record,
                       "estimated_cost_usd": None, "cost_is_complete": None,
                       "rate_usd_per_minute": RATES["recognition"]}

    def run(self, video):
        started = time.monotonic()
        status = "failed"
        try:
            # The file name can give the answer away, so it is not sent.
            self._hop("recognition", self._recognition, video)
            status = "completed"
        except VendorError:
            hop = self.hops["recognition"]
            hop["error"]["step"] = ("recognition" if hop["job"] else "checking the uploaded clip" if hop["file"]["file_id"]
                                    else "upload")
        except KeyboardInterrupt:
            status = "stopped"
        finally:
            self._clean_up()
            self._add_costs()
            self.record.update(status=status, ended_at=utc_now(), total_ms=round((time.monotonic() - started) * 1000))
            self.on_change(self.record)
        return self.record

    def _check_length(self, seconds):
        if seconds > MAX_SECONDS + 1:
            raise TooLong()


def printable(text):
    return "".join(c if c.isprintable() else " " for c in text)


def summary(record):
    hop, info = record["hops"][0], record["clip"]
    text = record["recognized_text"]
    lines = ["", "%s run %s in %.1f s" % (record["mode"].upper(), record["status"], record["total_ms"] / 1000)]
    if text is not None:
        lines.append("  IRIS 5 returned:  %s" % (printable(text) if text.strip() else "(no text)"))
    if hop["relative_score"] is not None:
        lines.append("  Relative score:   %.3f (it does not tell you whether the text is right)" % hop["relative_score"])
    if record["note_never_sent"]:
        lines.append("  Your note:        %s (kept here, never sent)" % printable(record["note_never_sent"]))
    lines.append("  Clip:             %s, %.1f s" % (printable(info["name"]), info["seconds"]))
    if hop["error"]:
        lines.append("  Problem at %s: %s (%s)" % (hop["error"].get("step", hop["label"]), hop["error"]["message"],
                                                   hop["error"]["code"]))
    cost = hop["estimated_cost_usd"]
    if record["mock"]:
        lines.append("  Nothing was charged.")
    elif not hop["job"] or (not hop["job"]["id"] and 400 <= (hop["error"]["http_status"] or 0) < 500):
        lines.append("  No recognition was started, so none should be charged.")
    elif cost is None:
        lines.append("  Cost: unknown. Check the usage page of the Sign-Speak account.")
    else:
        lines.append("  Estimated cost:   $%.4f for %.1f s. The Sign-Speak account shows the real charge."
                     % (cost, hop["billed_seconds"]))
    files = record["cleanup"]["files"]
    if not record["cleanup"]["complete"]:
        ids = ", ".join(f["file_id"] or "(id unknown)" for f in files if not f["deleted"])
        lines.append("  WARNING: the uploaded clip may still be at Sign-Speak: %s" % ids)
    elif files:
        lines.append("  The uploaded clip was deleted.")
    return "\n".join(lines)


def main(argv=None, environ=os.environ, user_env_reader=keys.read_windows_user_env):
    parser = argparse.ArgumentParser(prog="python -m app.clip", description="Show what IRIS 5 reads in one short video file.")
    parser.add_argument("clip", help="video of at most %d seconds and %d MB" % (MAX_SECONDS, MAX_BYTES >> 20))
    parser.add_argument("--live", action="store_true", help="send the clip to the real Sign-Speak API (uses credit)")
    parser.add_argument("--out", type=Path, help="new folder for record.json")
    parser.add_argument("--note", default="", help="what the clip is said to mean, its source and license; "
                                                   "saved in the record, never sent")
    args = parser.parse_args(argv)
    if len(args.note) > MAX_NOTE:
        parser.error("--note can have at most %d characters" % MAX_NOTE)
    client = None
    if args.live:
        try:
            base_url, key = keys.for_live(environ, user_env_reader)
        except ValueError as err:
            parser.error(str(err))
        if not key:
            print("Not configured: this computer has no Sign-Speak key. Nothing was sent.", file=sys.stderr)
            return 2
        client = Client(key, base_url)
    try:
        info, video = load(args.clip)
    except ClipProblem as err:
        print("%s Nothing was sent." % err, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Stopped. Nothing was sent.", file=sys.stderr)
        return 1
    mode = "live" if args.live else "mock"
    out = args.out or RUNS / (time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-clip-" + mode)
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        parser.error("%s already exists; choose a new folder" % out)
    except OSError as err:
        parser.error("the folder %s could not be made (%s)" % (out, type(err).__name__))

    print(("LIVE: sending the clip to Sign-Speak, uses credit (about $%.3f)." if args.live
           else "MOCK: offline stand-in, the clip is not read and not sent. Live, it would cost about $%.3f.")
          % (info["seconds"] / 60 * RATES["recognition"]))
    if info["converted"]:
        print("Converted to MP4 with ffmpeg, because %s." % info["converted_because"])
    else:
        print("The file is MP4 and was not converted.")
    if info["picture_only"]:
        print("Only the picture is used. Sound, other tracks and stored information, such as a title or location, are left out.")
    else:
        others = [track for track in info["sent_tracks"] if track != "video"]
        print("WARNING: ffmpeg is not installed, so the file is used unchanged, with any title, location or other "
              "information stored in it.%s" % (" It also contains %s." % " and ".join(others) if others else ""))
    sys.stdout.flush()

    stand_in = None
    if not args.live:
        stand_in = MockSignSpeak({"recognition": "[mock] Sample text. The clip was not read."}, info["seconds"])
        client = Client(MOCK_KEY, stand_in.base_url, poll_seconds=0.05)

    def save(record):
        write_record(out, json.dumps(record, indent=2, ensure_ascii=False))

    bus = events.EventBus(mode)
    bus.subscribe(events.EventLog(events.folder(environ)))
    run = ClipRun(client, info, args.note.strip() or None, not args.live, save)
    try:
        record = run.run(video)
    finally:
        if stand_in:
            stand_in.close()
    hop, files = record["hops"][0], record["cleanup"]["files"]
    bus.emit("clip.run", outcome=record["status"], relative_score=hop["relative_score"], billed_seconds=hop["billed_seconds"],
             cost_usd=hop["estimated_cost_usd"])
    if files:
        deleted = sum(file["deleted"] for file in files)
        bus.emit("cleanup.done", deleted=deleted, failed=len(files) - deleted)
    print(summary(record))
    print("Record: %s" % (out / "record.json"))
    return 0 if record["status"] == "completed" and record["cleanup"]["complete"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
