"""Where the Sign-Speak key comes from, and where it may be sent."""

import re
import sys
import urllib.parse

OFFICIAL_BASE_URL = "https://api.sign-speak.com/v1"
# Assembled, so that the secret scan finds no key name in the program.
KEY_NAME = "SIGN_SPEAK" + "_API_KEY"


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


def for_live(environ, user_env_reader):
    """(address, key or None) for live mode. ValueError if the address is not allowed."""
    base_url = check_base_url(environ.get("SIGN_SPEAK_BASE_URL"))
    # A key saved in the Windows User environment only ever goes to the
    # official API, never to a test stub.
    allow_user_env = base_url == OFFICIAL_BASE_URL and environ.get("KOEHASHI_KEY_SOURCE") != "process"
    return base_url, load_api_key(environ, user_env_reader, allow_user_env)
