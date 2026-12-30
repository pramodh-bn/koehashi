"""Real-time sessions with IRIS 5: who may open one, and what the page is told.

Camera video goes from the browser straight to Sign-Speak over WebRTC and never
passes through this server. The server only exchanges the key for a short-lived
secret that opens one call (POST /v1/realtime/client_secrets).

Contract: https://docs.sign-speak.com/guides/realtime.md (read 2026-12-29).
"""

import json
import re
import sys
import threading
import time
import uuid

from .events import ignore
from .vendor import error_code, retry_after

MODELS = ("iris.5.glimpse", "iris.5.glance", "iris.5.view", "iris.5.gaze")
DEFAULT_MODEL = "iris.5.glance"
AVATAR_MODEL = "slg.3.md"  # real-time calls take slg.3 models only
MAX_UTTERANCE_SECONDS = 30
CLIENT_SECRET_TTL_SECONDS = 60
RETRYABLE_STATUS = (429, 500, 503)
MAX_ATTEMPTS = 3
MAX_RETRY_WAIT_SECONDS = 5.0

MESSAGES = {
    "vendor_rejected_key": "Sign-Speak did not accept this server's key.",
    "no_credit": "The Sign-Speak account has no credit available.",
    "not_allowed": "This Sign-Speak account may not open real-time sessions.",
    "rate_limited": "Sign-Speak is limiting requests right now. Try again shortly.",
    "quota_exceeded": "The Sign-Speak usage quota has been reached.",
    "vendor_unavailable": "Sign-Speak is not available right now. Try again shortly.",
    "vendor_rejected_request": "Sign-Speak rejected the session request.",
    "bad_vendor_response": "Sign-Speak sent a reply this server could not use.",
    "session_limit_reached": "This server has reached its limit of live sessions. Restart it to allow more.",
}


class RealtimeError(Exception):
    """An error that is safe to show: fixed text, never vendor text or a key."""

    def __init__(self, code, http_status=502, retry_after=None):
        super().__init__(MESSAGES[code])
        self.code = code
        self.http_status = http_status
        self.retry_after = retry_after


def _error_for(status, vendor_code, wait):
    if status == 401:
        return RealtimeError("vendor_rejected_key")
    if status == 402:
        return RealtimeError("no_credit")
    if status == 403:
        return RealtimeError("not_allowed")
    if status == 429 and vendor_code == "quota_exceeded":
        return RealtimeError("quota_exceeded")
    if status == 429:
        return RealtimeError("rate_limited", 503, wait)
    if status >= 500:
        return RealtimeError("vendor_unavailable", 503, wait)
    return RealtimeError("vendor_rejected_request")


def _clean_ice_servers(servers):
    clean = []
    for server in servers if isinstance(servers, list) else []:
        if not isinstance(server, dict):
            continue
        urls = server.get("urls")
        urls = [urls] if isinstance(urls, str) else urls
        if not isinstance(urls, list):
            continue
        urls = [u for u in urls if isinstance(u, str) and re.match(r"(stun|turn)s?:", u)]
        if not urls:
            continue
        entry = {"urls": urls}
        for field in ("username", "credential"):
            if isinstance(server.get(field), str):
                entry[field] = server[field]
        clean.append(entry)
    return clean


def session_config(model, avatar=False):
    config = {"modalities": ["slr"], "slr": {"model": model}}
    if avatar:
        config["modalities"].append("slg")
        # By default the avatar may shorten long text. The hearing person's
        # words must reach the Deaf person whole.
        config["slg"] = {"model": AVATAR_MODEL, "discourse_management": False}
    return config


class LiveMinter:
    """Gets one client secret per call. The key stays in the vendor client."""

    def __init__(self, client, session, sleep=time.sleep):
        self._client = client
        self._session = session
        self._sleep = sleep

    def mint(self):
        body = {"expires_after_seconds": CLIENT_SECRET_TTL_SECONDS, "session": self._session}
        for attempt in range(1, MAX_ATTEMPTS + 1):
            status, headers, raw = self._client.client_secret(body)
            if status is None:
                # No answer: the outcome is unknown, so do not repeat it.
                raise RealtimeError("vendor_unavailable", 503)
            if status in (200, 201):
                return self._parse(raw)
            asked = retry_after(headers)
            error = _error_for(status, error_code(raw), asked)
            wait = asked if asked is not None else 0.5 * 2 ** (attempt - 1)
            if (status not in RETRYABLE_STATUS or error.code == "quota_exceeded"
                    or attempt == MAX_ATTEMPTS or wait > MAX_RETRY_WAIT_SECONDS):
                raise error
            self._sleep(wait)
        raise AssertionError("unreachable")

    def _parse(self, raw):
        try:
            data = json.loads(raw.decode("utf-8"))
            value = data["client_secret"]["value"]
            expires_at = data["client_secret"]["expires_at"]
        except (ValueError, KeyError, TypeError):
            raise RealtimeError("bad_vendor_response") from None
        # The prefix check also guarantees a secret key is never handed out.
        if (not isinstance(value, str) or not re.fullmatch(r"s8k_cs_[\x21-\x7e]+", value)
                or not isinstance(expires_at, (int, float))):
            raise RealtimeError("bad_vendor_response")
        return {"client_secret": {"value": value, "expires_at": expires_at},
                "session": self._session,
                "ice_servers": _clean_ice_servers(data.get("ice_servers"))}


class MockMinter:
    """Offline stand-in. The page's in-browser mock peer answers the call."""

    def __init__(self, session):
        self._session = session

    def mint(self):
        return {"client_secret": {"value": "s8k_cs_mock_" + uuid.uuid4().hex,
                                  "expires_at": int(time.time()) + CLIENT_SECRET_TTL_SECONDS},
                "session": self._session,
                "ice_servers": []}


class Sessions:
    """Opens sessions for the page, and counts live ones so that spending stays bounded."""

    def __init__(self, base_url, client=None, model=DEFAULT_MODEL, avatar=True, max_sessions=5, max_seconds=120,
                 emit=ignore):
        self._live = client is not None
        session = session_config(model, avatar)
        self._minter = LiveMinter(client, session) if self._live else MockMinter(session)
        self._max_sessions = max_sessions
        self._emit = emit
        self._lock = threading.Lock()
        self._used = 0  # includes requests still being answered
        self._authorized = 0
        # What the page may know. No key, and no hint of where one is kept.
        self.public = {"mode": "live" if self._live else "mock", "model": model, "avatar": avatar,
                       "calls_url": base_url + "/realtime/calls", "max_session_seconds": max_seconds,
                       "max_utterance_seconds": MAX_UTTERANCE_SECONDS}

    def open(self):
        """What the page needs to place one call, or RealtimeError."""
        if not self._live:
            self._emit("realtime.session_opened")
            return self._minter.mint()
        with self._lock:
            if self._used >= self._max_sessions:
                self._emit("limit.reached", limit="live_sessions")
                raise RealtimeError("session_limit_reached", 429)
            self._used += 1
        try:
            session = self._minter.mint()
        except BaseException as err:
            with self._lock:
                self._used -= 1
            code = getattr(err, "code", "internal_error")
            log("session request failed: %s" % code)
            self._emit("realtime.session_failed", code=code)
            raise
        with self._lock:
            self._authorized += 1
            log("%s live session %d of at most %d authorized"
                % (time.strftime("%Y-%m-%dT%H:%M:%S%z"), self._authorized, self._max_sessions))
        self._emit("realtime.session_opened")
        return session


def log(message):
    print("koehashi: " + message, file=sys.stderr, flush=True)
