"""Koehashi Stage 6: live sign recognition with Sign-Speak IRIS 5.

New functionality for the IRIS 5 Hackathon, isolated from Stages 1-5. This
service serves one page and one credential endpoint; camera video goes from the
browser straight to Sign-Speak over WebRTC and never passes through here.

    python stage-6/server.py                                 offline mock (default)
    KOEHASHI_REALTIME_MODE=live python stage-6/server.py     real sessions, costs credit

See RUN.md for settings.
"""

import json
import os
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import signspeak

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/conversation.js": ("conversation.js", "text/javascript; charset=utf-8"),
    "/evidence.js": ("evidence.js", "text/javascript; charset=utf-8"),
    "/realtime.js": ("realtime.js", "text/javascript; charset=utf-8"),
    "/mock_peer.js": ("mock_peer.js", "text/javascript; charset=utf-8"),
}
MAX_BODY_BYTES = 4096


class Settings:
    def __init__(self, environ=os.environ, user_env_reader=signspeak.read_windows_user_env):
        self.mode = environ.get("KOEHASHI_REALTIME_MODE") or "mock"
        if self.mode not in ("mock", "live"):
            raise ValueError("KOEHASHI_REALTIME_MODE must be 'mock' or 'live'")
        self.host = environ.get("KOEHASHI_BIND") or "127.0.0.1"
        self.port = int(environ.get("PORT") or "8090")
        self.model = environ.get("KOEHASHI_REALTIME_MODEL") or signspeak.DEFAULT_MODEL
        if self.model not in signspeak.MODELS:
            raise ValueError("KOEHASHI_REALTIME_MODEL must be one of: " + ", ".join(signspeak.MODELS))
        avatar = environ.get("KOEHASHI_AVATAR") or "on"
        if avatar not in ("on", "off"):
            raise ValueError("KOEHASHI_AVATAR must be 'on' or 'off'")
        self.avatar = avatar == "on"
        self.base_url = signspeak.check_base_url(environ.get("SIGN_SPEAK_BASE_URL"))
        # Defaults keep one server run within 10 live minutes (5 x 120 s).
        self.max_sessions = int(environ.get("KOEHASHI_MAX_LIVE_SESSIONS") or "5")
        self.max_session_seconds = int(environ.get("KOEHASHI_MAX_SESSION_SECONDS") or "120")
        self.max_utterance_seconds = 30
        self.stage5_url = environ.get("KOEHASHI_STAGE5_URL") or "http://localhost:8080/stage-5"
        if urllib.parse.urlsplit(self.stage5_url).scheme not in ("http", "https"):
            raise ValueError("KOEHASHI_STAGE5_URL must be an http(s) address")
        if self.mode == "mock":
            self.minter = signspeak.MockMinter(self.model, self.avatar)
        else:
            # A key saved in the Windows User environment is only ever sent to
            # the official API, never to a test stub.
            allow_user_env = (self.base_url == signspeak.OFFICIAL_BASE_URL
                              and environ.get("KOEHASHI_KEY_SOURCE") != "process")
            key = signspeak.load_api_key(environ, user_env_reader, allow_user_env)
            self.minter = signspeak.LiveMinter(key, self.base_url, self.model, avatar=self.avatar)

    @property
    def calls_url(self):
        return self.base_url + "/realtime/calls"

    def public(self):
        """What the page may know. No key, and no hint of where one is kept."""
        return {"mode": self.mode,
                "configured": self.minter.configured,
                "model": self.model,
                "avatar": self.avatar,
                "calls_url": self.calls_url,
                "max_session_seconds": self.max_session_seconds,
                "max_utterance_seconds": self.max_utterance_seconds,
                "stage5_url": self.stage5_url}


class Service:
    def __init__(self, settings):
        self.settings = settings
        self._lock = threading.Lock()
        self._live_sessions = 0  # includes requests still being answered
        self._issued = 0

    def open_session(self):
        """(http status, body). Counts live sessions so spend stays bounded."""
        live = self.settings.mode == "live"
        if live:
            with self._lock:
                if self.settings.minter.configured and self._live_sessions >= self.settings.max_sessions:
                    return 429, error_body(
                        "session_limit_reached",
                        "This server has reached its limit of live sessions. Restart it to allow more.")
                self._live_sessions += 1
        try:
            body = self.settings.minter.mint()
            if live:
                with self._lock:
                    self._issued += 1
                    log("%s live session %d of at most %d authorized"
                        % (time.strftime("%Y-%m-%dT%H:%M:%S%z"), self._issued, self.settings.max_sessions))
            return 200, body
        except signspeak.SignSpeakError as err:
            if live:
                with self._lock:
                    self._live_sessions -= 1
            log("session request failed: %s" % err.code)
            body = error_body(err.code, str(err))
            if err.retry_after is not None:
                body["error"]["retry_after_seconds"] = err.retry_after
            return err.http_status, body


def error_body(code, message):
    return {"error": {"code": code, "message": message}}


def log(message):
    sys.stderr.write("stage-6: %s\n" % message)


def make_handler(service):
    settings = service.settings
    on_loopback = settings.host in ("127.0.0.1", "localhost")
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(settings.base_url))
    csp = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
           "media-src 'self' blob:; connect-src 'self' %s; base-uri 'none'; form-action 'none'; "
           "frame-ancestors 'none'" % (origin if settings.mode == "live" else "")).replace(" ;", ";")

    class Handler(BaseHTTPRequestHandler):
        server_version = "koehashi-stage6"
        sys_version = ""

        def _send(self, status, content_type, body):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", csp)
            self.send_header("Permissions-Policy", "camera=(self), microphone=()")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, data):
            self._send(status, "application/json; charset=utf-8", json.dumps(data).encode("utf-8"))

        def _from_this_page(self):
            """A session costs credit, so other websites must not be able to
            open one through the visitor's browser (including by pointing their
            own host name at this machine)."""
            host = self.headers.get("Host") or ""
            if self.headers.get("Origin") not in ("http://" + host, "https://" + host):
                return False
            name = urllib.parse.urlsplit("//" + host).hostname
            return not on_loopback or name in ("localhost", "127.0.0.1")

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/health":
                self._json(200, {"status": "ok"})
            elif path == "/realtime/config":
                self._json(200, settings.public())
            elif path in STATIC_FILES and not (path == "/mock_peer.js" and settings.mode == "live"):
                name, content_type = STATIC_FILES[path]
                self._send(200, content_type, (STATIC_DIR / name).read_bytes())
            else:
                self._json(404, error_body("not_found", "Path not found"))

        do_HEAD = do_GET

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            # Nothing in the body can change the session: read it and drop it.
            self.rfile.read(max(0, min(length, 1 << 20)))
            if length < 0 or length > MAX_BODY_BYTES:
                self.close_connection = True
                self._json(413 if length > 0 else 400, error_body("bad_request", "Invalid request body"))
                return
            if path != "/realtime/session":
                self._json(404, error_body("not_found", "Path not found"))
                return
            if not self._from_this_page():
                self._json(403, error_body("wrong_origin", "Sessions can only be opened from this page"))
                return
            status, body = service.open_session()
            self._json(status, body)

        def log_message(self, format, *args):
            pass

    return Handler


class Server(ThreadingHTTPServer):
    # On Windows, address reuse would let two servers share one port and each
    # receive some of the other's requests.
    allow_reuse_address = sys.platform != "win32"

    def handle_error(self, request, client_address):
        # A browser that closes its connection early is normal, not a fault.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


def main():
    try:
        settings = Settings()
    except ValueError as err:
        sys.exit("stage-6: %s" % err)
    server = Server((settings.host, settings.port), make_handler(Service(settings)))
    log("%s mode on http://localhost:%d/" % (settings.mode, settings.port))
    if settings.mode == "live":
        log("live sessions use Sign-Speak credit (limit: %d sessions of %d s); configured: %s"
            % (settings.max_sessions, settings.max_session_seconds, settings.minter.configured))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
