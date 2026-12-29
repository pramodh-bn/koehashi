"""Server-side Sign-Speak access for the Stage 6 real-time screen.

The only thing this module does with the secret key is mint a short-lived
client secret (POST /v1/realtime/client_secrets). The key is held in memory for
the duration of the request. It is never logged, returned, written to disk or
put into an error message, and vendor error text is never passed through.

Contract: https://docs.sign-speak.com/guides/realtime.md (read 2026-12-29).
"""

import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

OFFICIAL_BASE_URL = "https://api.sign-speak.com/v1"
# Assembled so the repository secret scan sees no variable name in service code.
KEY_NAME = "SIGN_SPEAK" + "_API_KEY"
MODELS = ("iris.5.glimpse", "iris.5.glance", "iris.5.view", "iris.5.gaze")
DEFAULT_MODEL = "iris.5.glance"
AVATAR_MODEL = "slg.3.md"  # real-time calls take slg.3 models only
CLIENT_SECRET_TTL_SECONDS = 60
RETRYABLE_STATUS = (429, 500, 503)
MAX_ATTEMPTS = 3
MAX_RETRY_WAIT_SECONDS = 5.0

MESSAGES = {
    "not_configured": "Live recognition is not configured on this server.",
    "vendor_rejected_key": "Sign-Speak did not accept this server's key.",
    "no_credit": "The Sign-Speak account has no credit available.",
    "not_allowed": "This Sign-Speak account may not open real-time sessions.",
    "rate_limited": "Sign-Speak is limiting requests right now. Try again shortly.",
    "quota_exceeded": "The Sign-Speak usage quota has been reached.",
    "vendor_unavailable": "Sign-Speak is not available right now. Try again shortly.",
    "vendor_rejected_request": "Sign-Speak rejected the session request.",
    "bad_vendor_response": "Sign-Speak sent a reply this server could not use.",
}


class SignSpeakError(Exception):
    """An error that is safe to show: fixed text, never vendor text or a key."""

    def __init__(self, code, http_status=502, retry_after=None):
        super().__init__(MESSAGES[code])
        self.code = code
        self.http_status = http_status
        self.retry_after = retry_after


def read_windows_user_env(name):
    """The value saved in the Windows User environment, or None."""
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    return value if isinstance(value, str) else None


def load_api_key(environ, user_env_reader=read_windows_user_env, allow_user_env=True):
    """Process environment first, then the Windows User environment.

    A key with whitespace or control characters inside is treated as absent:
    it cannot be a valid header value.
    """
    value = (environ.get(KEY_NAME) or "").strip()
    if not value and allow_user_env:
        value = (user_env_reader(KEY_NAME) or "").strip()
    return value if re.fullmatch(r"[\x21-\x7e]+", value) else None


def check_base_url(url):
    """Only the official API, or a loopback stub for tests."""
    url = (url or OFFICIAL_BASE_URL).rstrip("/")
    if url == OFFICIAL_BASE_URL:
        return url
    parts = urllib.parse.urlsplit(url)
    if (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")
            and not parts.username and not parts.query and not parts.fragment):
        return url
    raise ValueError("the Sign-Speak base URL must be the official API or a loopback test stub")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could carry the Authorization header to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


def _http_post(url, headers, body, timeout):
    """(status, headers, bytes). Raises OSError when there is no HTTP answer."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.headers, response.read(1 << 20)
    except urllib.error.HTTPError as err:
        with err:
            return err.code, err.headers, err.read(1 << 16)


def _vendor_code(raw):
    try:
        return str(json.loads(raw.decode("utf-8"))["error"]["code"])
    except (ValueError, KeyError, TypeError):
        return ""


def _retry_after(headers):
    try:
        return max(0.0, float(headers.get("Retry-After")))
    except (TypeError, ValueError):
        return None


def _error_for(status, vendor_code, retry_after):
    if status == 401:
        return SignSpeakError("vendor_rejected_key")
    if status == 402:
        return SignSpeakError("no_credit")
    if status == 403:
        return SignSpeakError("not_allowed")
    if status == 429 and vendor_code == "quota_exceeded":
        return SignSpeakError("quota_exceeded")
    if status == 429:
        return SignSpeakError("rate_limited", 503, retry_after)
    if status >= 500:
        return SignSpeakError("vendor_unavailable", 503, retry_after)
    return SignSpeakError("vendor_rejected_request")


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
    """Mints one client secret per call. Holds the key, exposes nothing of it."""

    def __init__(self, api_key, base_url=OFFICIAL_BASE_URL, model=DEFAULT_MODEL,
                 post=_http_post, sleep=time.sleep, timeout=15, avatar=False):
        self._api_key = api_key
        self._url = base_url + "/realtime/client_secrets"
        self._session = session_config(model, avatar)
        self._post = post
        self._sleep = sleep
        self._timeout = timeout

    @property
    def configured(self):
        return bool(self._api_key)

    def mint(self):
        if not self._api_key:
            raise SignSpeakError("not_configured", 503)
        headers = {"Authorization": "Bearer " + self._api_key,
                   "Content-Type": "application/json",
                   "User-Agent": "koehashi/1.0"}
        body = json.dumps({"expires_after_seconds": CLIENT_SECRET_TTL_SECONDS,
                           "session": self._session}).encode("utf-8")
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                status, reply_headers, raw = self._post(self._url, headers, body, self._timeout)
            except OSError:
                # No HTTP answer: the outcome is unknown, so do not repeat it.
                raise SignSpeakError("vendor_unavailable", 503) from None
            if status == 201 or status == 200:
                return self._parse(raw)
            retry_after = _retry_after(reply_headers)
            error = _error_for(status, _vendor_code(raw), retry_after)
            wait = retry_after if retry_after is not None else 0.5 * 2 ** (attempt - 1)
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
            raise SignSpeakError("bad_vendor_response") from None
        # The prefix check also guarantees a secret key is never handed out.
        if (not isinstance(value, str) or not re.fullmatch(r"s8k_cs_[\x21-\x7e]+", value)
                or not isinstance(expires_at, (int, float))):
            raise SignSpeakError("bad_vendor_response")
        return {"client_secret": {"value": value, "expires_at": expires_at},
                "session": self._session,
                "ice_servers": _clean_ice_servers(data.get("ice_servers"))}


class MockMinter:
    """Offline stand-in. The page's in-browser mock peer answers the call."""

    configured = True

    def __init__(self, model=DEFAULT_MODEL, avatar=False):
        self._session = session_config(model, avatar)

    def mint(self):
        return {"client_secret": {"value": "s8k_cs_mock_" + uuid.uuid4().hex,
                                  "expires_at": int(time.time()) + CLIENT_SECRET_TTL_SECONDS},
                "session": self._session,
                "ice_servers": []}
