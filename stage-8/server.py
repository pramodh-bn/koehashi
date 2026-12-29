"""Koehashi Stage 8: a turn-based conversation on two pages.

New for the IRIS 5 Hackathon, isolated from Stages 1-7. The hearing person uses
/speaker and the Deaf person uses /deaf, in two windows on this computer. The
pages talk only to this server, and this server talks to Sign-Speak.

    python stage-8/server.py            offline stand-in (default)
    python stage-8/server.py --live     real Sign-Speak, uses credit

See RUN.md.
"""

import argparse
import collections
import io
import json
import os
import re
import sys
import time
import urllib.parse
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE.parent / "stage-7", HERE.parent / "stage-6"):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))
import signspeak  # noqa: E402  (Stage 6: key loader and address check)
from conversation import MAX_APPROVED, MAX_RECORDING_SECONDS, Conversation, Refused  # noqa: E402
from mock_signspeak import MOCK_KEY, MockSignSpeak  # noqa: E402  (Stage 7)
from vendor import Client  # noqa: E402  (Stage 7)

STATIC_DIR = HERE / "static"
STATIC_FILES = {"/": "index.html", "/speaker": "speaker.html", "/deaf": "deaf.html", "/app.css": "app.css",
                "/page.js": "page.js", "/capture.js": "capture.js", "/speaker.js": "speaker.js", "/deaf.js": "deaf.js"}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8"}
MEDIA_TYPES = {"avatar.mp4": "video/mp4", "speech.mp3": "audio/mpeg"}
MAX_AUDIO_BYTES = 2 << 20
MAX_VIDEO_BYTES = 30 << 20
MAX_JSON_BYTES = 16 << 10


class MockLoop(MockSignSpeak):
    """Stage 7's stand-in, for recordings it cannot understand.

    It answers with fixed sample sentences and keeps no recording.
    """

    SAMPLES = {"transcription": "[mock] Good morning. How are you?", "recognition": "[mock] I am fine, thank you."}

    def __init__(self):
        super().__init__()
        self.requests = collections.deque(maxlen=0)

    def outcome(self, kind, text):
        return "completed", self.SAMPLES.get(kind, text)

    def reply(self, method, path, headers, body):
        answer = super().reply(method, path, headers, body)
        if method == "DELETE" and path.rpartition("/")[2] in self.files:
            self.files[path.rpartition("/")[2]]["data"] = b""
        return answer


def check_audio(data):
    try:
        with wave.open(io.BytesIO(data)) as sound:
            seconds = sound.getnframes() / sound.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        raise Refused(415, "bad_recording", "The recording is not a WAV file.") from None
    if seconds < 0.3:
        raise Refused(400, "too_short", "The recording is too short. Please try again.")
    if seconds > MAX_RECORDING_SECONDS + 1:
        raise Refused(413, "too_long", "The recording is longer than %d seconds." % MAX_RECORDING_SECONDS)


def check_video(data):
    if len(data) < 1000:
        raise Refused(400, "too_short", "The recording is empty or too short. Please try again.")
    if data[4:8] != b"ftyp" and data[:4] != b"\x1a\x45\xdf\xa3":
        raise Refused(415, "bad_recording", "The recording is not an MP4 or WebM video.")


RECORDINGS = {"audio/wav": (check_audio, "speaker"), "video/mp4": (check_video, "deaf"), "video/webm": (check_video, "deaf")}


def make_handler(conversation, public):
    class Handler(BaseHTTPRequestHandler):
        server_version = "koehashi-stage8"
        sys_version = ""

        def _send(self, status, content_type, body, page=""):
            devices = {"/speaker": "camera=(), microphone=(self)", "/deaf": "camera=(self), microphone=()"}
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'self'; style-src 'self'; img-src data:; media-src 'self'; "
                             "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.send_header("Permissions-Policy", devices.get(page, "camera=(), microphone=()"))
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, data):
            self._send(status, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))

        def _refuse(self, status, code, message):
            self._json(status, {"error": {"code": code, "message": message}})

        def _is_this_computer(self):
            """Other websites must not reach this server through the browser,
            for example by pointing their own host name at this computer."""
            try:
                return urllib.parse.urlsplit("//" + (self.headers.get("Host") or "")).hostname in ("localhost", "127.0.0.1")
            except ValueError:
                return False

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            media = re.fullmatch(r"/media/(\d{1,6})/(avatar\.mp4|speech\.mp3)", url.path)
            if not self._is_this_computer():
                self._refuse(403, "wrong_host", "Open this app on localhost.")
            elif url.path == "/health":
                self._json(200, {"status": "ok"})
            elif url.path == "/config":
                self._json(200, public)
            elif url.path in ("/state/speaker", "/state/deaf"):
                self._json(200, conversation.view(url.path.rpartition("/")[2]))
            elif url.path in STATIC_FILES:
                file = STATIC_DIR / STATIC_FILES[url.path]
                self._send(200, TYPES[file.suffix], file.read_bytes(), url.path)
            elif media and conversation.media(int(media.group(1)), media.group(2)):
                self._send(200, MEDIA_TYPES[media.group(2)], conversation.media(int(media.group(1)), media.group(2)))
            else:
                self._refuse(404, "not_found", "Path not found.")

        do_HEAD = do_GET

        def do_POST(self):
            try:
                number, action = self._route()
                body = self._body(MAX_VIDEO_BYTES if action == "recording" else MAX_JSON_BYTES)
                if not self._is_this_computer() or self.headers.get("Origin") != "http://" + self.headers["Host"]:
                    raise Refused(403, "wrong_origin", "This can only be done from this app's pages.")
                if action == "recording":
                    self._recording(number, body)
                elif action == "start":
                    self._json(201, {"turn": conversation.start(self._field(body, "side"))})
                    return
                elif action == "approve":
                    conversation.approve(number, self._field(body, "text"))
                else:
                    conversation.cancel(number)
                self._json(202, {"turn": number})
            except Refused as err:
                self._refuse(err.http_status, err.code, str(err))

        def _route(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/turns":
                return None, "start"
            found = re.fullmatch(r"/turns/(\d{1,6})/(recording|approve|cancel)", path)
            if not found:
                self._body(MAX_JSON_BYTES)
                raise Refused(404, "not_found", "Path not found.")
            return int(found.group(1)), found.group(2)

        def _body(self, limit):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if 0 <= length <= limit:
                return self.rfile.read(length)
            # Read some of it, or the browser reports a broken connection
            # instead of this answer.
            left = min(max(length, 0), 2 * MAX_VIDEO_BYTES)
            while left > 0 and (part := self.rfile.read(min(left, 1 << 20))):
                left -= len(part)
            self.close_connection = True
            raise Refused(413 if length > 0 else 400, "bad_size", "The recording or text is too large.")

        def _recording(self, number, body):
            kind = (self.headers.get("Content-Type") or "").partition(";")[0].strip().lower()
            if kind not in RECORDINGS:
                raise Refused(415, "bad_recording", "This type of recording is not supported.")
            check, side = RECORDINGS[kind]
            if side == "speaker" and len(body) > MAX_AUDIO_BYTES:
                raise Refused(413, "too_long", "The recording is longer than %d seconds." % MAX_RECORDING_SECONDS)
            if conversation.view(side)["acting"] != side:
                raise Refused(409, "not_now", "This turn has moved on or was closed.")
            check(body)
            conversation.submit(number, body, kind)

        @staticmethod
        def _field(body, name):
            try:
                return json.loads(body.decode("utf-8"))[name]
            except (ValueError, KeyError, TypeError):
                raise Refused(400, "bad_request", "Invalid request.") from None

        def log_message(self, format, *args):
            pass

    return Handler


class Server(ThreadingHTTPServer):
    # On Windows, address reuse would let two servers share one port.
    allow_reuse_address = sys.platform != "win32"

    def handle_error(self, request, client_address):
        # A browser that closes its connection early is normal, not a fault.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def record_saver(folder):
    """Keeps record.json current, so a crash or restart loses no live evidence."""
    def save(text):
        # Another program may hold the file for a moment. A record that cannot
        # be written must not stop a turn, or its uploads would not be deleted.
        for _attempt in range(5):
            try:
                folder.mkdir(parents=True, exist_ok=True)
                part = folder / "record.json.part"
                part.write_text(text, encoding="utf-8")
                part.replace(folder / "record.json")
                return
            except OSError:
                time.sleep(0.05)
        print("stage-8: WARNING: record.json could not be updated.", flush=True)
    return save


class App:
    """The running program: the conversation, its web server and, in mock mode, the stand-in."""

    def __init__(self, live, key=None, base_url=None, max_live_turns=10, port=0, save=lambda text: None,
                 stage5_url="http://localhost:8080/stage-5", poll_seconds=1.0):
        self.stand_in = None
        if not live:
            self.stand_in = MockLoop()
            base_url, key, poll_seconds = self.stand_in.base_url, MOCK_KEY, 0.2
        self.conversation = Conversation(lambda sleep: Client(key, base_url, poll_seconds=poll_seconds, sleep=sleep),
                                         mock=not live, max_live_turns=max_live_turns, save=save)
        public = {"mode": "live" if live else "mock", "max_recording_seconds": MAX_RECORDING_SECONDS,
                  "max_text": MAX_APPROVED, "max_live_turns": max_live_turns if live else None, "stage5_url": stage5_url}
        try:
            self.server = Server(("127.0.0.1", port), make_handler(self.conversation, public))
        except OSError:
            if self.stand_in:
                self.stand_in.close()
            raise
        self.address = "http://localhost:%d" % self.server.server_address[1]

    def close(self):
        self.conversation.close()
        self.server.server_close()
        if self.stand_in:
            self.stand_in.close()


def main(argv=None, environ=os.environ, user_env_reader=signspeak.read_windows_user_env):
    parser = argparse.ArgumentParser(description="A turn-based conversation on two pages: /speaker and /deaf.")
    parser.add_argument("--live", action="store_true", help="use the real Sign-Speak API (uses credit)")
    parser.add_argument("--max-live-turns", type=int, default=10, help="recordings one live server accepts (default 10)")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--out", type=Path, help="folder for record.json")
    args = parser.parse_args(argv)
    if not 1 <= args.max_live_turns <= 40:
        parser.error("--max-live-turns must be 1 to 40")
    stage5_url = environ.get("KOEHASHI_STAGE5_URL") or "http://localhost:8080/stage-5"
    if urllib.parse.urlsplit(stage5_url).scheme not in ("http", "https"):
        parser.error("KOEHASHI_STAGE5_URL must be an http(s) address")

    key = base_url = None
    if args.live:
        try:
            base_url = signspeak.check_base_url(environ.get("SIGN_SPEAK_BASE_URL"))
        except ValueError as err:
            parser.error(str(err))
        # A key saved in the Windows User environment only ever goes to the
        # official API, never to a test stub.
        allow_user_env = base_url == signspeak.OFFICIAL_BASE_URL and environ.get("KOEHASHI_KEY_SOURCE") != "process"
        key = signspeak.load_api_key(environ, user_env_reader, allow_user_env)
        if not key:
            print("stage-8: not configured: this computer has no Sign-Speak key. Nothing was sent.", file=sys.stderr)
            return 2

    mode = "live" if args.live else "mock"
    out = args.out or HERE / "runs" / (time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + mode)
    try:
        app = App(args.live, key, base_url, args.max_live_turns, args.port, record_saver(out), stage5_url)
    except OSError:
        parser.error("port %d is in use; choose another with --port" % args.port)
    print("stage-8: %s mode. Open %s/" % (mode.upper(), app.address), flush=True)
    if args.live:
        print("stage-8: live turns use Sign-Speak credit; this server accepts at most %d." % args.max_live_turns, flush=True)
    print("stage-8: the text record is kept in %s" % (out / "record.json"), flush=True)
    try:
        app.server.serve_forever(0.1)
    except KeyboardInterrupt:
        print("stage-8: stopping; canceling any open turn and deleting its uploads.", flush=True)
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
