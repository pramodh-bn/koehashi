"""Koehashi's web server: every page, and everything the pages may ask for.

    /          choose a page
    /speaker   the hearing person's page of the turn-based conversation
    /deaf      the Deaf person's page of the turn-based conversation
    /realtime  both people at one screen, with live recognition over WebRTC
    /assist    a customer changes a simulated delivery, with the same recognition

    python -m app.server            offline stand-in (default)
    python -m app.server --live     real Sign-Speak, uses credit

On this computer only, a server holds one conversation. A server that others can
reach keeps one for each visitor. What happens is told as events. See RUN.md.
"""

import argparse
import hmac
import io
import json
import os
import re
import secrets
import signal
import sys
import threading
import time
import urllib.parse
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import assist, events, keys, limits, realtime
from .conversation import KEPT_TURNS, MAX_APPROVED, MAX_RECORDING_SECONDS, Conversation, Refused, Sent
from .mock_vendor import MOCK_KEY, MockSignSpeak
from .steps import write_record
from .vendor import Client
from .visitors import Separate, Shared

STATIC_DIR = Path(__file__).resolve().parent / "static"
RUNS = Path(__file__).resolve().parent.parent / "runs"
PAGES = {"/": "index.html", "/speaker": "speaker.html", "/deaf": "deaf.html", "/realtime": "realtime.html"}
FILES = {"/" + name: name for name in (
    "app.css", "events.js", "home.js", "login.js", "page.js", "capture.js", "speaker.js", "deaf.js",
    "realtime.js", "realtime-call.js", "realtime-state.js", "realtime-record.js", "realtime-mock.js")}
NOT_COUNTED = ("/health", "/state/speaker", "/state/deaf")  # what hosting services and open pages ask all the time
BEFORE_LOGIN = ("/app.css", "/login.js")
DEVICES = {"/speaker": "camera=(), microphone=(self)", "/deaf": "camera=(self), microphone=()",
           "/realtime": "camera=(self), microphone=()", assist.PAGE: "camera=(self), microphone=()"}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8"}
MEDIA_TYPES = {"avatar.mp4": "video/mp4", "speech.mp3": "audio/mpeg"}
SAMPLES = {"transcription": "[mock] Good morning. How are you?", "recognition": "[mock] I am fine, thank you."}
MAX_AUDIO_BYTES = 2 << 20
MAX_VIDEO_BYTES = 30 << 20
MAX_JSON_BYTES = 16 << 10
MIN_CODE = 8  # characters
WRONG_CODE_SECONDS = 1.0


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


RECORDINGS = {"audio/wav": (check_audio, "speaker", MAX_AUDIO_BYTES), "video/mp4": (check_video, "deaf", MAX_VIDEO_BYTES),
              "video/webm": (check_video, "deaf", MAX_VIDEO_BYTES)}


class Gate:
    """The access code. The browser gets a random pass for it, never the code itself."""

    def __init__(self, code):
        self._code = code
        self._pass = secrets.token_urlsafe(32)
        self._lock = threading.Lock()

    def is_open_to(self, cookies):
        found = re.search(r"(?:^|;\s*)koehashi_pass=([\w-]+)", cookies or "")
        return not self._code or bool(found) and hmac.compare_digest(found.group(1).encode(), self._pass.encode())

    def enter(self, code):
        """The cookie for the right code, else None. Wrong codes take turns, so guessing is slow."""
        if self._code and isinstance(code, str) and hmac.compare_digest(
                code.encode("utf-8", "replace"), self._code.encode("utf-8", "replace")):
            return "koehashi_pass=%s; Path=/; HttpOnly; SameSite=Lax" % self._pass
        with self._lock:
            time.sleep(WRONG_CODE_SECONDS)
        return None


def make_handler(visitors, sessions, gate, allowed_hosts, public, limit, client_ip_header, emit, assist_folder, clip_preview=False):
    hosts = ("localhost", "127.0.0.1", *allowed_hosts)
    api = urllib.parse.urlsplit(sessions.public["calls_url"])
    live = sessions.public["mode"] == "live"

    def policy(path):
        """Only the pages with real-time signing may talk to Sign-Speak, and only in live mode."""
        real_time = path in ("/realtime", assist.PAGE)
        return ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'%s; "
                "connect-src 'self'%s; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
                % (" blob:" if real_time else "", " %s://%s" % (api.scheme, api.netloc) if real_time and live else ""))

    class Handler(BaseHTTPRequestHandler):
        server_version = "koehashi"
        sys_version = ""
        timeout = 60  # a connection that says nothing must not be held forever

        def _send(self, status, content_type, body, page="", cookie=None, wait=0):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", policy(page))
            self.send_header("Permissions-Policy", DEVICES.get(page, "camera=(), microphone=()"))
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            if wait:
                self.send_header("Retry-After", str(wait))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, data, **more):
            self._send(status, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"), **more)

        def _refuse(self, status, code, message, **more):
            self._json(status, {"error": {"code": code, "message": message, **more}})

        def _file(self, status, name, page="", cookie=None, folder=STATIC_DIR):
            file = folder / name
            self._send(status, TYPES[file.suffix], file.read_bytes(), page, cookie)

        def _knows_host(self):
            """Other websites must not reach this server through the browser,
            for example by pointing their own host name at this computer."""
            try:
                return urllib.parse.urlsplit("//" + (self.headers.get("Host") or "")).hostname in hosts
            except ValueError:
                return False

        def _may_enter(self):
            return gate.is_open_to(self.headers.get("Cookie"))

        def _conversation(self):
            return visitors.find(self.headers.get("Cookie"))

        def _asks_too_often(self):
            """Answers with 429 if this address made too many requests."""
            who = limits.address(self.client_address[0], self.headers.get(client_ip_header) if client_ip_header else None)
            wait = limit.wait(who)
            if wait:
                if limit.is_news(who):
                    emit("rate_limited")
                self._json(429, {"error": {"code": "too_many_requests", "message": "Too many requests from your network. "
                                           "Please wait %d seconds and try again." % wait}}, wait=wait)
            return bool(wait)

        def _page(self, path):
            cookie = visitors.new_cookie(self.headers.get("Cookie"))
            if cookie and self.headers.get("X-Forwarded-Proto") == "https":
                cookie += "; Secure"
            if self.command == "GET":
                emit("page.view", path=path)
            if path == assist.PAGE:
                self._file(200, "assist.html", path, cookie, assist_folder)
            else:
                self._file(200, PAGES[path], path, cookie)

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if path in NOT_COUNTED or not self._asks_too_often():
                self._answer_get(path)

        def _answer_get(self, path):
            media = re.fullmatch(r"/media/(\d{1,6})/(avatar\.mp4|speech\.mp3)", path)
            if path == "/health":  # says nothing, and hosting services ask under their own host name
                self._json(200, {"status": "ok"})
            elif not self._knows_host():
                self._refuse(403, "wrong_host", "This server does not answer to this address.")
            elif not self._may_enter() and path not in BEFORE_LOGIN:
                if path in PAGES or path == assist.PAGE:
                    self._file(401, "login.html")
                else:
                    self._refuse(401, "code_needed", "Reload this page and enter the access code.")
            elif path in PAGES or path == assist.PAGE:
                self._page(path)
            elif path in assist.FILES:
                self._file(200, assist.FILES[path], folder=assist_folder)
            elif clip := assist.clip(assist_folder, path, clip_preview):
                self._send(200, "video/mp4", clip)
            elif path in FILES and not (live and path == "/realtime-mock.js"):
                self._file(200, FILES[path])
            elif path == "/config":
                self._json(200, public)
            elif path == "/realtime/config":
                self._json(200, {**sessions.public, "clip_preview": True} if clip_preview else sessions.public)
            elif path in ("/state/speaker", "/state/deaf"):
                self._json(200, self._conversation().view(path.rpartition("/")[2]))
            elif media and (data := self._conversation().media(int(media.group(1)), media.group(2))):
                self._send(200, MEDIA_TYPES[media.group(2)], data)
            else:
                self._refuse(404, "not_found", "Path not found.")

        do_HEAD = do_GET

        def do_POST(self):
            self._unread = True
            try:
                if self._asks_too_often():
                    self._skip_body()
                    return
                self._answer_post(urllib.parse.urlsplit(self.path).path)
            except Refused as err:
                if self._unread:
                    self._skip_body()
                self._refuse(err.http_status, err.code, str(err))
            except realtime.RealtimeError as err:
                more = {} if err.retry_after is None else {"retry_after_seconds": err.retry_after}
                self._refuse(err.http_status, err.code, str(err), **more)

        def _answer_post(self, path):
            host = self.headers.get("Host") or ""
            origin = self.headers.get("Origin")
            if not self._knows_host() or origin not in ("http://" + host, "https://" + host):
                raise Refused(403, "wrong_origin", "This can only be done from this app's pages.")
            if path == "/login":
                cookie = gate.enter(self._field(self._body(MAX_JSON_BYTES), "code"))
                emit("login.ok" if cookie else "login.fail")
                if not cookie:
                    raise Refused(403, "wrong_code", "That is not the access code.")
                self._json(200, {"status": "ok"}, cookie=cookie + ("; Secure" if origin.startswith("https:") else ""))
                return
            if not self._may_enter():
                raise Refused(401, "code_needed", "Reload this page and enter the access code.")
            if path == "/events":
                self._event(self._body(events.MAX_PAGE_EVENT_BYTES))
                return
            if path == "/realtime/session":
                self._body(MAX_JSON_BYTES)  # nothing in it can change the session
                self._json(200, sessions.open())
                return
            if path == "/turns":
                side = self._field(self._body(MAX_JSON_BYTES), "side")
                self._json(201, {"turn": visitors.claim(self.headers.get("Cookie")).start(side)})
                return
            found = re.fullmatch(r"/turns/(\d{1,6})/(recording|approve|cancel)", path)
            if not found:
                raise Refused(404, "not_found", "Path not found.")
            number, action = int(found.group(1)), found.group(2)
            if action == "recording":
                self._recording(number)
            elif action == "approve":
                self._conversation().approve(number, self._field(self._body(MAX_JSON_BYTES), "text"))
            else:
                self._body(MAX_JSON_BYTES)
                self._conversation().cancel(number)
            self._json(202, {"turn": number})

        def _event(self, body):
            try:
                name, fields = events.from_page(body)
            except ValueError:
                raise Refused(400, "bad_event", "This is not an event of these pages.") from None
            emit(name, **fields)
            self._json(202, {"status": "ok"})

        def _recording(self, number):
            kind = (self.headers.get("Content-Type") or "").partition(";")[0].strip().lower()
            if kind not in RECORDINGS:
                raise Refused(415, "bad_recording", "This type of recording is not supported.")
            check, side, limit = RECORDINGS[kind]
            conversation = self._conversation()
            if conversation.view(side)["acting"] != side:
                raise Refused(409, "not_now", "This turn has moved on or was closed.")
            data = self._body(limit)
            check(data)
            conversation.submit(number, data, kind)

        def _body(self, limit):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= limit:
                raise Refused(413 if length > 0 else 400, "bad_size", "The recording or text is too large.")
            self._unread = False
            return self.rfile.read(length)

        def _skip_body(self):
            """Read some of it, or the browser reports a broken connection instead of the answer."""
            self.close_connection = True
            length = self.headers.get("Content-Length") or ""
            left = min(int(length), 2 * MAX_VIDEO_BYTES) if re.fullmatch(r"[0-9]{1,18}", length) else 0
            while left > 0 and (part := self.rfile.read(min(left, 1 << 20))):
                left -= len(part)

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
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


class App:
    """The running program: conversations, real-time sessions, web server and, in mock mode, the stand-in.

    With `separate`, each visitor has a conversation, and save_visitor(visitor, text) gets the records of live ones.
    """

    def __init__(self, live, key=None, base_url=keys.OFFICIAL_BASE_URL, host="127.0.0.1", port=0, allowed_hosts=(),
                 access_code=None, max_live_turns=10, max_live_sessions=5, max_session_seconds=120,
                 model=realtime.DEFAULT_MODEL, avatar=True, save=lambda text: None, separate=False,
                 save_visitor=lambda visitor, text: None, max_requests=0, client_ip_header="", emit=events.ignore, poll_seconds=1.0,
                 assist_folder=assist.FOLDER, clip_preview=False):
        if clip_preview and (host != "127.0.0.1" or allowed_hosts):
            raise ValueError("unreviewed clips may only be previewed on this computer")
        self.stand_in = None
        self.sessions = realtime.Sessions(base_url, Client(key, base_url, timeout=15) if live else None, model, avatar,
                                          max_live_sessions, max_session_seconds, emit)
        if not live:
            self.stand_in = MockSignSpeak(SAMPLES)
            base_url, key, poll_seconds = self.stand_in.base_url, MOCK_KEY, 0.2
        sent = Sent()

        def conversation(save):
            return Conversation(lambda sleep: Client(key, base_url, poll_seconds=poll_seconds, sleep=sleep), mock=not live,
                                max_live_turns=max_live_turns, save=save, emit=emit, sent=sent)

        def of_visitor(name):
            """A mock record of a stranger is of no use to anyone, so only live ones are kept."""
            return conversation((lambda text: save_visitor(name, text)) if live else (lambda text: None))
        self.conversation = None if separate else conversation(save)  # the shared one
        self.visitors = Separate(of_visitor, emit) if separate else Shared(self.conversation)
        public = {"mode": "live" if live else "mock", "max_recording_seconds": MAX_RECORDING_SECONDS,
                  "max_text": MAX_APPROVED, "max_live_turns": max_live_turns if live else None,
                  "separate_visitors": separate}
        try:
            self.server = Server((host, port), make_handler(self.visitors, self.sessions, Gate(access_code), allowed_hosts, public,
                                                            limits.RateLimit(max_requests), client_ip_header, emit, assist_folder, clip_preview))
        except OSError:
            if self.stand_in:
                self.stand_in.close()
            raise
        self.address = "http://localhost:%d" % self.server.server_address[1]

    def close(self):
        self.visitors.close()
        self.server.server_close()
        if self.stand_in:
            self.stand_in.close()


def number(low, high):
    def read(text):
        if not re.fullmatch(r"[0-9]{1,9}", text) or not low <= int(text) <= high:
            raise argparse.ArgumentTypeError("must be a number from %d to %d" % (low, high))
        return int(text)
    return read


def one_of(*choices):
    def read(text):
        if text not in choices:
            raise argparse.ArgumentTypeError("must be one of: " + ", ".join(choices))
        return text
    return read


def header_name(text):
    if not re.fullmatch(r"[A-Za-z0-9-]{0,64}", text):
        raise argparse.ArgumentTypeError("must be the name of a header, such as X-Real-IP")
    return text


def host_names(text):
    names = [name.strip().lower() for name in text.split(",") if name.strip()]
    for name in names:
        if not re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", name):
            raise argparse.ArgumentTypeError("must be plain host names such as example.up.railway.app, without https:// or a port")
    return names


def read_options(argv, environ):
    parser = argparse.ArgumentParser(prog="python -m app.server", description="Koehashi: signed and spoken conversation "
                                     "through Sign-Speak IRIS 5. Each option can also be set with the variable named beside it.")

    def option(name, variable, default, read, text):
        parser.add_argument(name, default=environ.get(variable) or default, type=read, help="%s (%s, default %s)"
                            % (text, variable, default or "none"))

    parser.add_argument("--live", action="store_true", help="use the real Sign-Speak API, which uses credit (KOEHASHI_MODE=live)")
    option("--host", "KOEHASHI_HOST", "127.0.0.1", one_of("127.0.0.1", "0.0.0.0"), "address to listen on; 0.0.0.0 for hosting")
    option("--port", "PORT", "8100", number(0, 65535), "port; 0 takes any free one")
    option("--allowed-host", "KOEHASHI_ALLOWED_HOST", environ.get("RAILWAY_PUBLIC_DOMAIN") or "", host_names,
           "public host names of this server, separated by commas")
    option("--access-code", "KOEHASHI_ACCESS_CODE", "", str, "code people must enter first; at least %d characters" % MIN_CODE)
    option("--open-live", "KOEHASHI_OPEN_LIVE", "no", one_of("no", "yes"), "yes: anyone who can reach this server may use live mode, "
           "and spend credit, without an access code")
    option("--max-live-turns", "KOEHASHI_MAX_LIVE_TURNS", "10", number(1, KEPT_TURNS), "recordings one live server accepts")
    option("--max-live-sessions", "KOEHASHI_MAX_LIVE_SESSIONS", "5", number(1, 40), "real-time sessions one live server opens")
    option("--max-session-seconds", "KOEHASHI_MAX_SESSION_SECONDS", "120", number(1, 600), "the page ends a session after this")
    option("--realtime-model", "KOEHASHI_REALTIME_MODEL", realtime.DEFAULT_MODEL, one_of(*realtime.MODELS), "real-time model")
    option("--avatar", "KOEHASHI_AVATAR", "on", one_of("on", "off"), "signing avatar in real-time sessions")
    option("--visitors", "KOEHASHI_VISITORS", "", one_of("", "shared", "separate"), "shared: one conversation for everyone; "
           "separate: one for each browser. Without a choice, separate if other computers can reach this server")
    option("--max-requests", "KOEHASHI_MAX_REQUESTS", "120", number(0, 100000), "requests a minute from one address; 0 is no limit")
    option("--client-ip-header", "KOEHASHI_CLIENT_IP_HEADER", "X-Real-IP" if environ.get("RAILWAY_PUBLIC_DOMAIN") else "",
           header_name, "header in which a trusted proxy in front of this server names the visitor's address")
    parser.add_argument("--clip-preview", action="store_true", help="show the ASL clip offer_asl.mp4 with a label, although no fluent "
                        "signer has checked it; only on this computer (no variable)")
    parser.add_argument("--out", type=Path, help="folder for record.json (default: a dated folder in runs)")
    args = parser.parse_args(argv)

    mode = environ.get("KOEHASHI_MODE") or "mock"
    if mode not in ("mock", "live"):
        parser.error("KOEHASHI_MODE must be mock or live")
    args.live = args.live or mode == "live"
    public = args.host != "127.0.0.1" or bool(args.allowed_host)
    args.visitors = args.visitors or ("separate" if public else "shared")
    if args.access_code and len(args.access_code) < MIN_CODE:
        parser.error("the access code must have at least %d characters" % MIN_CODE)
    if args.live and not args.access_code and public and args.open_live != "yes":
        parser.error("live mode that others can reach needs an access code: set --access-code or KOEHASHI_ACCESS_CODE. "
                     "To let anyone spend credit without one, set KOEHASHI_OPEN_LIVE to yes")
    if args.clip_preview and public:
        parser.error("--clip-preview shows ASL that nobody fluent has checked, so it only works on this computer: "
                     "leave out --host 0.0.0.0 and --allowed-host")
    return parser, args


def main(argv=None, environ=os.environ, user_env_reader=keys.read_windows_user_env):
    parser, args = read_options(argv, environ)
    key, base_url = None, keys.OFFICIAL_BASE_URL
    if args.live:
        try:
            base_url, key = keys.for_live(environ, user_env_reader)
        except ValueError as err:
            parser.error(str(err))
        if not key:
            print("koehashi: not configured: this computer has no Sign-Speak key. Nothing was sent.", file=sys.stderr)
            return 2

    mode = "live" if args.live else "mock"
    out = args.out or RUNS / (time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + mode)
    separate = args.visitors == "separate"
    bus = events.EventBus(mode)
    printer = events.EventPrinter(sys.stdout)
    bus.subscribe(events.EventLog(events.folder(environ)))
    bus.subscribe(printer)
    try:
        app = App(args.live, key, base_url, args.host, args.port, args.allowed_host, args.access_code or None,
                  args.max_live_turns, args.max_live_sessions, args.max_session_seconds, args.realtime_model,
                  args.avatar == "on", lambda text: write_record(out, text), separate,
                  lambda visitor, text: write_record(out / visitor, text), args.max_requests, args.client_ip_header, bus.emit,
                  **({"clip_preview": True} if args.clip_preview else {}))
    except OSError:
        parser.error("port %d is in use; choose another with --port" % args.port)
    print("koehashi: %s mode. Open %s/" % (mode.upper(), app.address), flush=True)
    if args.host != "127.0.0.1" or args.allowed_host:
        print("koehashi: also answers to: %s. Access code: %s." % (", ".join(args.allowed_host) or "no other host name",
                                                                   "required" if args.access_code else "none"), flush=True)
    if args.clip_preview:
        print("koehashi: PRIVATE PREVIEW: the Assist page shows an ASL clip that no fluent signer has checked.", flush=True)
    if args.live:
        print("koehashi: live use costs Sign-Speak credit; this server accepts at most %d turns, and %d real-time sessions "
              "of %d s." % (args.max_live_turns, args.max_live_sessions, args.max_session_seconds), flush=True)
    if separate:
        print("koehashi: each visitor has their own conversation. %s" % (
            "Their text records are kept in %s" % out if args.live else "Their text is not saved."), flush=True)
    else:
        print("koehashi: the text record is kept in %s" % (out / "record.json"), flush=True)
    print("koehashi: events, without any text, are kept in a dated folder in %s, and follow here." % events.folder(environ), flush=True)
    bus.emit("server.start", access_code=bool(args.access_code), separate_visitors=separate, max_live_turns=args.max_live_turns,
             max_live_sessions=args.max_live_sessions, max_session_seconds=args.max_session_seconds, max_requests=args.max_requests)

    def stop(_signal, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)  # how a hosting service asks a program to stop
    try:
        app.server.serve_forever(0.1)
    except KeyboardInterrupt:
        print("koehashi: stopping; canceling any open turn and deleting its uploads.", flush=True)
    finally:
        app.close()
        printer.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
