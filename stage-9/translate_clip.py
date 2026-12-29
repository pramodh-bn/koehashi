"""Koehashi Stage 9: what does IRIS 5 read in this video file?

New for the IRIS 5 Hackathon, isolated from Stages 1-8. One command sends one
short clip and prints exactly what IRIS 5 returned.

    python stage-9/translate_clip.py clip.mp4            offline stand-in (default)
    python stage-9/translate_clip.py clip.mp4 --live     real Sign-Speak, uses credit

Only send clips you are allowed to send. See RUN.md.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE.parent / "stage-7", HERE.parent / "stage-6"):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))
import clip  # noqa: E402
import signspeak  # noqa: E402  (Stage 6: key loader and address check)
from mock_signspeak import MOCK_KEY, MockSignSpeak, refuse  # noqa: E402  (Stage 7)
from roundtrip import RATES, RoundTrip, is_number, live_client, utc_now, write  # noqa: E402  (Stage 7)
from vendor import Client, VendorError  # noqa: E402  (Stage 7)

MAX_NOTE = 500  # characters


class TooLong(VendorError):
    def __init__(self):
        Exception.__init__(self, "Sign-Speak measured the clip as longer than %d seconds." % clip.MAX_SECONDS)
        self.code = "clip_too_long"
        self.http_status = None


class ClipRun(RoundTrip):
    """Stage 7's recognition step on its own, with its retries, cleanup and costs."""

    def __init__(self, client, info, note, mock, on_change=lambda record: None):
        super().__init__(client, None, mock, on_change)
        self.record = {"schema": "koehashi-clip-record", "version": 1, "mode": "mock" if mock else "live", "mock": mock,
                       "status": "running", "started_at": utc_now(), "ended_at": None, "total_ms": None,
                       "clip": info, "note_never_sent": note, "recognized_text": None, "hops": [self.hops["recognition"]],
                       "cleanup": self.record["cleanup"], "estimated_cost_usd": None, "cost_is_complete": None,
                       "rate_usd_per_minute": RATES["recognition"]}

    def run(self, video):
        started = time.monotonic()
        status = "failed"
        try:
            self._hop("recognition", self._read, video)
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

    def _read(self, hop, video):
        # The file name can give the answer away, so it is not sent.
        file_id = self._upload(hop, "video.mp4", "video/mp4", video)
        length = hop["file"]["duration_sec"]
        if length is not None and length > clip.MAX_SECONDS + 1:
            raise TooLong()
        job = self._job(hop, "/sign/translations", {"model": hop["model_requested"], "input": {"file_id": file_id}})
        self.record["recognized_text"] = self._text(hop, job)
        score = job.get("confidence")
        hop["relative_score"] = score if is_number(score) else None


class ClipStandIn(MockSignSpeak):
    """Stage 7's stand-in, for clips it cannot read. The request is exactly model and input."""

    def __init__(self, video=b"", seconds=0.0):
        super().__init__()
        self._lengths[video] = seconds

    def reply(self, method, path, headers, body):
        if (method, path) == ("POST", "/v1/sign/translations"):
            data = json.loads(body.decode("utf-8"))
            if set(data) != {"model", "input"}:
                return refuse(400, "invalid_parameter")
            body = json.dumps(dict(data, response_format="json"), sort_keys=True).encode("utf-8")  # the API's default
        return super().reply(method, path, headers, body)

    def outcome(self, kind, text):
        return "completed", "[mock] Sample text. The clip was not read."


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


def main(argv=None, environ=os.environ, user_env_reader=signspeak.read_windows_user_env):
    parser = argparse.ArgumentParser(description="Show what IRIS 5 reads in one short video file.")
    parser.add_argument("clip", help="video of at most %d seconds and %d MB" % (clip.MAX_SECONDS, clip.MAX_BYTES >> 20))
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
            client = live_client(environ, user_env_reader)
        except ValueError as err:
            parser.error(str(err))
        if client is None:
            print("Not configured: this computer has no Sign-Speak key. Nothing was sent.", file=sys.stderr)
            return 2
    try:
        info, video = clip.load(args.clip)
    except clip.ClipProblem as err:
        print("%s Nothing was sent." % err, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Stopped. Nothing was sent.", file=sys.stderr)
        return 1
    mode = "live" if args.live else "mock"
    out = args.out or HERE / "runs" / (time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + mode)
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
        stand_in = ClipStandIn(video, info["seconds"])
        client = Client(MOCK_KEY, stand_in.base_url, poll_seconds=0.05)

    def save(record):
        # Half a character pair cannot be written as UTF-8; it becomes a JSON escape.
        write(out, "record.json", json.dumps(record, indent=2, ensure_ascii=False).encode("utf-8", "backslashreplace"))

    run = ClipRun(client, info, args.note.strip() or None, not args.live, save)
    try:
        record = run.run(video)
    finally:
        if stand_in:
            stand_in.close()
    print(summary(record))
    print("Record: %s" % (out / "record.json"))
    return 0 if record["status"] == "completed" and record["cleanup"]["complete"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
