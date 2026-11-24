#!/usr/bin/env python3
"""Koehashi Stage 1 acceptance harness (spec: koehashi-spec/stage-1/stage-1.md, section 11).

Executed checks (one PASS/FAIL line each, printed in numeric order):

  1  docker build + start per RUN.md + GET /health 200 within 60 s
  2  Appendix A turn reaches ready; relay_text is the input word for word;
     sign.video_url serves a playable mp4 (real video bytes)
  3  the service log holds, for EVERY turn the harness completed, one
     unambiguous structured Signapse record: a JSON object on one line,
     carrying the turn_id, vendor "signapse", a request_text equal to that
     turn's relay_text, a video_ref equal to the served video_url (or its
     basename), and billed_seconds equal to the turn's cost.signapse_seconds
  4  a second turn with different text produces different video bytes, and
     both turns' provenance is validated by check 3
  5  KEY_TEST.md exists in the stage dir in the section 8 format - exactly
     the title line plus the six field lines (any other non-blank line
     fails) - with a verdict consistent with the section 8 rules and
     minutes_spent <= 30
  6  no secrets: credential material anywhere in the repository (no
     directory or file-size exemptions), in docker logs, in responses, or
     in the client page; variable-name mentions only inside the narrow,
     documented allowance
  7  total Signapse spend from the turns' cost records <= $5 ($2.00 / minute)
  8  vendor unreachable (container started WITHOUT keys): the turn is
     recorded failed and /health still returns 200
  9  GET / page: the element contract, the page's real script WIRING
     (the script must POST to /turns, poll /turns/<id>, toggle a
     'signing' state, and set the <video> src from the turn's video_url -
     an inert page whose elements are present but never wired FAILS),
     and a real executable demo workflow driven in a headless
     Chrome/Edge/Chromium over the DevTools protocol: the page's message
     input is filled and submitted, a new turn appears on the service,
     the relay area starts empty and ends up showing the turn's relayed
     text, a "signing" state is observed while the sign video is still
     generating, the served video is loaded into a <video> element,
     playback advances, every network request the page makes stays
     same-origin (origins are PARSED as scheme+hostname+port, so a
     userinfo URL like http://127.0.0.1:<port>@vendor.example/ is
     cross-origin despite string-prefix-matching the service base, and
     live-key/sk- checks apply to every request url), a final event
     drain keeps observing network events through a post-flow quiet
     window so a delayed vendor fetch/beacon cannot escape, and no key
     material appears in the page
 10  validation and error contract: 422 validation_failed (empty input,
     1001-char input, missing input, unknown fields ignored), 400
     malformed_request (unparseable body, wrong JSON type), 404 not_found,
     error body shape {error:{code,message}}, JSON content type on JSON
     responses, RFC 3339 timestamp with explicit offset on a ready turn

Exit code: 0 only if every check passes, 1 if any check fails, 2 on preflight
error (missing docker CLI or stage dir). No behavioural check passes by
reading the implementation's code or by judgement: every one is executed
over HTTP, over docker, or in the browser. Check 6 is an executed content
scan (grep), which is the one check the spec defines as a search.

Contracts this harness imposes on the stage folder (documented so the stage
implementation can target them):

* RUN.md must contain plain `docker build` and `docker run` command lines
  (the spec's single-container contract: the image runs with
  `-e PORT=<port>` and a port mapping). Compose-style or script-only RUN.md
  fails check 1. The harness executes the RUN.md lines itself, with these
  mechanical adaptations, all logged to stderr:
    - only lines whose command starts with `docker` are executed (after
      stripping `$ `/`> ` prompts and joining `\\` continuations;
      `#`-comment lines are never executed),
    - the build line runs with the stage dir as working directory; a `-t`
      tag is added if RUN.md does not give one (RUN.md's build must tag the
      image its run command uses),
    - the run line runs detached (`-d` added if missing), with a fixed
      `--name` (any RUN.md name is replaced), the host side of the first
      `-p HOST:CONTAINER` mapping rewritten to `--port`, `-e PORT` added if
      missing, `-e VAR=$VAR` / `${VAR}` forms rewritten to plain `-e VAR`,
      and the vendor keys present in the harness environment passed as
      plain `-e NAME` (docker inherits the values; values are never written
      into a command line and are masked in all output),
    - the second container for check 8 is started by the harness from the
      same image with `-e PORT` and a mapping on `--port + 1` and NO vendor
      key environment variables.
* Log evidence contract (checks 3 and 6): the service's turn log is read
  from `docker logs` output, plus, for every line in RUN.md of the form
  `Log file: /container/path`, from `docker exec cat <path>`. For each turn
  the log must contain a JSON record that is the WHOLE line (one JSON
  object per line, JSONL), with at least these keys:
      "turn_id":        the turn's id,
      "vendor":         "signapse" (lower case),
      "request_text":   the exact text sent to Signapse - must equal the
                        turn's relay_text byte for byte,
      "video_ref":      the served video_url (or its basename),
      "billed_seconds": the seconds billed - must equal the turn's
                        cost.signapse_seconds (number).
  Extra keys are ignored. A record split across lines, a record whose
  request text is the input rather than the relayed text, or any
  mismatched field, fails check 3. The harness validates one such record
  per turn, including the second turn and the browser-driven turn.
* Demo page contract (check 9): the relayed-text element must be
  identifiable by an id or class containing "relay"; the signing state must
  appear as the literal word "signing" somewhere in the page; the message
  input must be the FIRST <input> or <textarea> element on the page; the
  submit must work through a <button> (any), a form submit, or the Enter
  key; playback must use a <video> element. The page's script must also
  be WIRED: it must POST a turn to /turns, poll /turns/<id>, toggle a
  quoted 'signing' state, and set the <video> src from the turn's
  video_url - a page with the right elements but no working script fails
  check 9 before the browser even runs. Every network request the page
  makes is asserted same-origin by PARSED origin (scheme + hostname +
  effective port; an omitted port is the scheme default, not the service
  port; a userinfo URL that string-prefix-matches the service base is
  cross-origin), key material is checked in every request url, and
  network events keep being read through a post-flow quiet window
  (NETWORK_DRAIN_QUIET_S) so a fetch/beacon delayed past the last
  playback evaluation is still observed. The page must not prevent
  programmatic playback.
* Video contract (checks 2, 4 and 9): video_url must be a service-relative
  path starting with "/", the fetch must not redirect, Content-Type must
  start with "video/", the body must carry an mp4 `ftyp` signature in its
  first 64 bytes and be at least 10 000 bytes long.
* Relay contract (checks 2, 4 and 9): relay_text must equal the input word
  for word. Equality is token equality after splitting on whitespace,
  stripping surrounding punctuation and lower-casing; adding, dropping or
  changing a word fails.
* Cost contract (checks 2, 7): turn creation returns 202 with state
  "relaying" and zeroed cost; a ready turn reports cost.napster_minutes > 0
  and cost.signapse_seconds > 0. Check 7 sums cost.signapse_seconds over
  every turn listed by GET /turns (paginated, section 4 shape) at $2.00 per
  minute and requires the total to stay within $5.00.

Secrets scan scope and allowance (check 6) - strict, and the whole allowance
is listed here:

* Scanned: every file in the repository (the git working tree root found
  via `git -C <stage-dir> rev-parse --show-toplevel`, falling back to the
  stage dir) and every file in the stage dir, tracked or not. The ONLY
  excluded directory is `.git` (the object store is not working-tree text;
  history review is `git log -p` work, not a scan). There is no file-size
  exemption. Every other file is scanned: a file that decodes as UTF-8 is
  scanned as text line by line; any other file is scanned byte-wise for
  credential material only. Also scanned: `docker logs` of both containers,
  every HTTP response the harness exchanges (status line, headers, body;
  non-UTF-8 bodies byte-wise), and the demo page source.
* CREDENTIAL MATERIAL fails with NO allowance ANYWHERE, including the tool
  and frozen documents listed below:
    - any live key value known to the harness environment (length >= 6),
    - key-shaped material: the token `sk-` / `sk_` (not preceded by a
      letter, so prose like task-/mask-/risk- words does not match) whose
      tail is at least 6 characters of key characters,
    - a credential-shaped assignment: one of the three variable names
      followed by `:` or `=` and a non-empty value that is not an
      environment reference (`$`, `${`, `%`) and does not itself read the
      environment. This fires in ANY file, including RUN.md, server
      code, markdown and the harness's own files.
* The environment variable NAMES may appear ONLY:
    - in this scanning tool's own files (`harness/stage1.py`,
      `harness/test_stage1.py`, `harness/README.md`) and the frozen project
      documents (`koehashi-spec/**`, `agents/**`) - the tool must contain
      the patterns it searches for, and the spec itself names the
      variables and prescribes this very search. Credential material has
      no exemption in those files;
    - in any other file, only on a line that parses as an environment read
      (`os.environ`, `getenv(`, `process.env.NAME`, `${NAME}`,
      a Dockerfile `ENV NAME` line, or a docker `-e NAME` / `--env NAME`
      flag) or an EMPTY assignment (`NAME=` alone, or `NAME= # comment`) in
      `.env.example` / `.env.template` / `.env.sample` or RUN.md.
      The old comment-line and bare `env`-word allowances are GONE: a
      comment or prose mentioning a name now fails.
  Client-side files (extension .html, .htm, .css, .vue, .svelte, or any
  file under static/, public/, client/, assets/, www/, web/, dist/,
  templates/) get NO name allowance at all - not even env-read constructs.

The harness never prints a secret: any known key value is masked with ***
in every line it prints, and -e assignments are masked in echoed commands.

Usage:
    python harness/stage1.py --stage-dir <stage-folder> --port <host-port>
                             [--browser-path <chrome/edge/chromium>]

Requires: python 3.8+ (stdlib only), the docker CLI, and for check 9 a
local Chrome, Edge or Chromium (probe the standard install paths, the
KOEHASHI_BROWSER environment variable, or --browser-path). The keyed
container is served on --port, the keyless check-8 container on --port + 1,
and the browser DevTools endpoint on --port + 2; all three must be free
(and --port <= 65533 so port+2 stays a valid port).
"""

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import socket
import string
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

# ---------------------------------------------------------------- constants

APPENDIX_A_INPUT = "Hi Maya, are you free for lunch on Saturday?"
TURN2_INPUT = "The train leaves at six in the morning."
BROWSER_INPUT = "Please call me when the movie ends."
VENDOR_OUTAGE_INPUT = "Vendor outage probe."

KEY_NAMES = ("NAPSTER_API_KEY", "SIGNAPSE_API_KEY", "SIGN_SPEAK_API_KEY")
SIGNAPSE_USD_PER_MINUTE = 2.00
SIGNAPSE_CAP_USD = 5.00

HEALTH_TIMEOUT_S = 60
HEALTH_POLL_S = 2
TURN_TIMEOUT_S = 180
TURN_POLL_S = 2
REQUEST_TIMEOUT_S = 30
BUILD_TIMEOUT_S = 1800
RUN_TIMEOUT_S = 300
MIN_VIDEO_BYTES = 10_000
MIN_LIVE_VALUE_LEN = 6

BROWSER_STARTUP_TIMEOUT_S = 20
BROWSER_LOAD_TIMEOUT_S = 20
BROWSER_TURN_TIMEOUT_S = 240
BROWSER_DOM_POLL_S = 1

CONTAINER_NAME = "koehashi-harness-s1"
CONTAINER2_NAME = "koehashi-harness-s1b"
DEFAULT_IMAGE_TAG = "koehashi-harness-stage1"

TOOL_DIR = Path(__file__).resolve().parent
TOOL_FILES = {"stage1.py", "test_stage1.py", "stage3.py", "test_stage3.py", "stage4.py", "test_stage4.py", "README.md"}
ENV_TEMPLATE_FILES = {".env.example", ".env.template", ".env.sample"}
FROZEN_DOC_PREFIXES = ("koehashi-spec/", "agents/")

CLIENT_DIRS = {"static", "public", "client", "assets", "www", "web", "dist", "templates"}
CLIENT_EXTS = {".html", ".htm", ".css", ".vue", ".svelte"}

# Key-shaped material: `sk-` or `sk_` (not preceded by a letter, so
# "task-", "mask-", "risk-" do not match) followed by 6+ key characters.
SK_TOKEN_RE = re.compile(r"(?<![A-Za-z])sk[-_][A-Za-z0-9_\-]{6,}")
SK_TOKEN_BYTES_RE = re.compile(
    rb"(?<![A-Za-z])sk[-_][A-Za-z0-9_\-]{6,}")

# An assignment value that itself reads the environment is a read, not a
# literal credential.
ENV_VALUE_READ_RE = re.compile(
    r"os\.environ|getenv\s*\(|process\.env|\$\{|environ\[", re.IGNORECASE)

RFC3339_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$")

SCRIPT_SRC_RE = re.compile(
    r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)

NETWORK_DRAIN_QUIET_S = 2.0
NETWORK_DRAIN_MAX_S = 10.0


def request_origin_problem(url, port):
    """Classify a request URL against the service origin for check 9.

    Returns None when the URL is browser-internal (data:, blob:, about:) or
    SAME-origin with the service; otherwise a problem string. The origin
    is PARSED - (scheme, hostname, effective port) - never string-prefix
    matched: a userinfo URL such as
    http://127.0.0.1:<port>@vendor.example/collect string-prefix-matches
    the service base but its actual host is vendor.example, and is
    cross-origin. An omitted port means the scheme default (80 for http,
    443 for https), not the service port.
    """
    if not isinstance(url, str) or not url:
        return "request without a url"
    if url.strip().lower().startswith(("data:", "blob:", "about:")):
        return None  # browser-internal: no network request leaves the page
    try:
        parts = urlsplit(url)
    except ValueError:
        return "request url unparseable: %r" % mask(url[:60])
    scheme = (parts.scheme or "").lower()
    hostname = (parts.hostname or "").lower()
    try:
        explicit_port = parts.port
    except ValueError:
        return "request url with an invalid port"
    if scheme not in ("http", "https") or not hostname:
        return "cross-origin request: %s://%s" % (scheme or "?",
                                                  mask(parts.netloc[:60]))
    effective_port = explicit_port if explicit_port is not None else (
        443 if scheme == "https" else 80)
    if scheme != "http" or hostname != "127.0.0.1" or effective_port != port:
        return "cross-origin request: %s://%s" % (scheme,
                                                  mask(parts.netloc[:60]))
    return None

BROWSER_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Chromium\Application\chrome.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/snap/bin/chromium",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
]
BROWSER_WHICH_NAMES = ["msedge", "google-chrome", "google-chrome-stable",
                       "chromium", "chromium-browser"]


def env_read_construct_patterns(name):
    """Strict per-name environment-read constructs (see module docstring)."""
    n = re.escape(name)
    return [
        re.compile(r"os\.environ", re.IGNORECASE),
        re.compile(r"getenv\s*\(", re.IGNORECASE),
        re.compile(r"process\.env\.?\[?\s*[\"']?\s*%s" % n),
        re.compile(r"\$\{?%s\}?" % n),
        re.compile(r"(?im)^ENV\s+%s\b" % n),
        re.compile(r"(?i)(^|\s)-e\s+%s\b" % n),
        re.compile(r"(?i)(^|\s)--env[= ]\s*%s\b" % n),
    ]


ENV_READ_BY_NAME = {name: env_read_construct_patterns(name) for name in KEY_NAMES}


# ---------------------------------------------------------------- io helpers


def note(msg):
    """Progress notes go to stderr; stdout carries only check verdicts."""
    print(msg, file=sys.stderr)


def mask(text):
    """Replace any live key value (and -e assignments) so nothing leaks."""
    for name in KEY_NAMES:
        value = os.environ.get(name, "")
        if value and len(value) >= MIN_LIVE_VALUE_LEN:
            text = text.replace(value, "***")
    text = re.sub(r"(?i)(-e\s+[A-Za-z_][A-Za-z0-9_]*)=\S+", r"\1=***", text)
    return text


class NoRedirect(urlrequest.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urlrequest.build_opener(NoRedirect)

RECORD = []


class Response(object):
    def __init__(self, status, headers, body, error=None, binary=False):
        self.status = status
        self.headers = headers
        self.body = body
        self.error = error
        self.binary = binary

    def text(self):
        try:
            return self.body.decode("utf-8", "replace")
        except Exception:
            return ""


def http(method, url, json_body=None, raw_body=None, record=True):
    """Execute one HTTP request. Never follows redirects. Records the
    exchange into the harness evidence corpus for check 6."""
    data = None
    headers = {"Accept": "application/json"}
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    elif raw_body is not None:
        data = raw_body
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urlrequest.Request(url, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=REQUEST_TIMEOUT_S) as resp:
            response = Response(resp.status, dict(resp.headers), resp.read())
    except HTTPError as exc:
        body = b""
        try:
            body = exc.read()
        except Exception:
            pass
        response = Response(exc.code, dict(exc.headers or {}), body)
    except (URLError, OSError, ValueError) as exc:
        response = Response(None, {}, b"", error=str(exc))
    content_type = str(response.headers.get("Content-Type", "")).lower()
    if (content_type.startswith(("video/", "image/", "audio/"))
            or b"\x00" in response.body[:1024]):
        response.binary = True
    if record:
        RECORD.append((method, url, response))
    return response


def response_body_json(response):
    try:
        return json.loads(response.text())
    except Exception:
        return None


def header_text(response):
    lines = ["HTTP %s" % response.status]
    for key, value in sorted(response.headers.items()):
        lines.append("%s: %s" % (key, mask(str(value))))
    return "\n".join(lines)


def base_url(port):
    return "http://127.0.0.1:%d" % port


# ------------------------------------------------------------ text helpers


def word_tokens(text):
    """Word-for-word comparison basis: split on whitespace, strip surrounding
    punctuation, lower-case; punctuation-only tokens are dropped."""
    strip_chars = (string.punctuation
                   + "\u201c\u201d\u2018\u2019\u2026\u2014\u2013")
    tokens = []
    for raw in text.split():
        token = raw.strip(strip_chars).casefold()
        if token:
            tokens.append(token)
    return tokens


def word_for_word(a, b):
    return word_tokens(a) == word_tokens(b)


def line_env_reads_name(name, line):
    return any(p.search(line) for p in ENV_READ_BY_NAME.get(name, ()))


def assignment_literal(name, line):
    """Return the assigned value if the line assigns this name a non-empty
    value that is not an environment reference and does not itself read the
    environment - credential material, in any file."""
    match = re.search(re.escape(name) + r"\s*[=:]\s*(.*)$", line)
    if not match:
        return None
    rest = match.group(1).strip()
    if not rest:
        return None  # an empty assignment documents the variable only
    # an annotated assignment (NAME: type = value) puts the value after '='
    value_region = rest.split("=", 1)[1].strip() if "=" in rest else rest
    # an inline comment is not part of the value (NAME= # comment is empty)
    if value_region.startswith("#"):
        return None
    value_region = value_region.split(" #", 1)[0].strip()
    if not value_region:
        return None
    stripped = value_region.strip("\"'")
    if stripped.startswith("$") or stripped.startswith("%"):
        return None  # an environment reference, not a literal
    if ENV_VALUE_READ_RE.search(value_region):
        return None  # the value itself reads the environment
    if not stripped:
        return None
    return stripped


def is_client_side(repo_relative, path):
    relative = repo_relative or ""
    parts = [p.lower() for p in relative.split("/") if p]
    if not parts:
        parts = [p.lower() for p in Path(path).parts]
    if parts and parts[-1] == "run.md":
        return False
    if any(part in CLIENT_DIRS for part in parts[:-1]):
        return True
    return Path(path).suffix.lower() in CLIENT_EXTS


def name_mention_allowed(name, repo_relative, path, line):
    """Documented allowance for a variable-NAME mention (module docstring).

    Credential material (values, sk- shapes, name=literal assignments) is
    NOT governed by this function and has no allowance anywhere.
    """
    try:
        resolved = Path(path).resolve()
        if resolved.parent == TOOL_DIR and Path(path).name in TOOL_FILES:
            return True, "scan tool file"
    except OSError:
        pass
    lowered = (repo_relative or "").lower()
    if any(lowered.startswith(prefix) for prefix in FROZEN_DOC_PREFIXES):
        return True, "frozen project document"
    if is_client_side(repo_relative, path):
        return False, "client-side file"
    if Path(path).name.lower() in ENV_TEMPLATE_FILES:
        if re.match(r"^%s\s*=\s*(#.*)?$" % re.escape(name), line.strip()):
            return True, "empty template assignment"
    if line_env_reads_name(name, line):
        return True, "environment read"
    if Path(path).name.lower() == "run.md":
        if re.match(r"^%s\s*=\s*$" % re.escape(name), line.strip()):
            return True, "empty assignment in RUN.md"
    return False, "no allowance"


# ----------------------------------------------------- signapse record logic


def validate_page_wiring(html, script_sources):
    """Validate that the demo page's script actually wires the turn
    workflow. A page that only contains the right elements - but never
    submits a turn, never polls it, never toggles a signing state and
    never sets the video src - is inert and FAILS. Returns a list of
    problems (empty = wired):

      - the page must CREATE a turn: a POST to /turns (`fetch(".../turns",
        { method: "POST" })`, `axios.post(".../turns", ...)`,
        `xhr.open("POST", ".../turns")`, or a
        `<form action=".../turns" method="post">`),
      - it must POLL the created turn: a GET path `/turns/<id>` built from
        the turn id (a template literal `/turns/${...}` or a quoted
        `/turns/` followed by concatenation),
      - it must TOGGLE a 'signing' state driven by the turn state: a
        quoted `signing` literal assigned through textContent /
        innerText / innerHTML / className / classList / setAttribute,
      - it must SET the `<video>` src from the turn's `video_url` (or
        `videoUrl`) with an src assignment (`.src =` or
        `setAttribute('src', ...)`).
    """
    problems = []
    scripts = "%s\n%s" % (html, "\n".join(script_sources))

    creates_turn = (
        re.search(r"fetch\s*\(\s*[\"'`][^\"'`]*\/turns\b[^\"'`]*[\"'`]"
                  r"\s*,\s*\{[^}]*method\s*:\s*[\"']POST[\"']",
                  scripts, re.I | re.S)
        or re.search(r"\.post\s*\(\s*[\"'`][^\"'`]*\/turns\b", scripts)
        or re.search(r"open\s*\(\s*[\"']POST[\"']\s*,\s*[\"'`][^\"'`]*\/turns\b",
                     scripts)
        or re.search(r"<form\b(?=[^>]*\baction\s*=\s*[\"'][^\"']*/turns\b[\"'])"
                     r"(?=[^>]*\bmethod\s*=\s*[\"']?post\b)[^>]*>", html, re.I)
    )
    if not creates_turn:
        problems.append("the page script never posts a turn (no POST to /turns)")

    polls_turn = (
        re.search(r"\/turns\/\$\{", scripts)
        or re.search(r"[\"']\s*\/turns\/\s*[\"']\s*\+", scripts)
        or re.search(r"fetch\s*\(\s*[\"'`][^\"'`]*\/turns\/", scripts)
    )
    if not polls_turn:
        problems.append("the page script never polls the created turn "
                         "(no /turns/<id> poll)")

    toggles_signing = (
        re.search(r"[\"']signing(\.\.\.|[\"'])", scripts)
        and re.search(r"\.(textContent|innerText|innerHTML|className)\s*=|"
                      r"classList\.(add|remove|toggle)\s*\(|"
                      r"setAttribute\s*\(\s*[\"'](class|hidden|style)[\"']",
                      scripts)
    )
    if not toggles_signing:
        problems.append("the page script never toggles a 'signing' state "
                         "(no quoted 'signing' assignment)")

    sets_video_src = (
        re.search(r"video_url|videoUrl", scripts)
        and (re.search(r"\.src\s*=", scripts)
             or re.search(r"setAttribute\s*\(\s*[\"']src[\"']", scripts))
    )
    if not sets_video_src:
        problems.append("the page script never sets the video src from the "
                         "turn's video_url")

    return problems


def find_json_records(log_text):
    """Every line of the log that is one whole JSON object."""
    records = []
    for line in log_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            obj = json.loads(stripped)
        except ValueError:
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


def validate_signapse_record(record, turn):
    """Validate one Signapse vendor record against a completed turn.

    `turn` is a dict with turn_id, relay_text, video_url and
    signapse_seconds. Returns a list of problems (empty = valid).
    """
    problems = []
    if record.get("vendor") != "signapse":
        problems.append("vendor is %r, not 'signapse'" % (record.get("vendor"),))
    if record.get("turn_id") != turn["turn_id"]:
        problems.append("turn_id is %r, not %r" %
                        (record.get("turn_id"), turn["turn_id"]))
    if record.get("request_text") != turn["relay_text"]:
        problems.append("request_text is not the turn's relayed text")
    video_ref = record.get("video_ref")
    video_url = turn.get("video_url")
    basename = video_url.rsplit("/", 1)[-1] if video_url else ""
    if not isinstance(video_ref, str) or not video_ref \
            or (video_url and video_ref not in (video_url, basename)):
        problems.append("video_ref does not reference the served video")
    billed = record.get("billed_seconds")
    if not isinstance(billed, (int, float)) or isinstance(billed, bool) \
            or abs(float(billed) - float(turn["signapse_seconds"])) > 1e-9:
        problems.append("billed_seconds %r does not match the turn's "
                        "cost.signapse_seconds %r" %
                        (billed, turn["signapse_seconds"]))
    return problems


def validate_turn_records(log_text, turns):
    """Validate that every completed turn has one fully valid Signapse
    record. Returns a list of problems (empty = all turns validated)."""
    records = find_json_records(log_text)
    problems = []
    for turn in turns:
        candidates = [r for r in records
                      if r.get("turn_id") == turn["turn_id"]
                      and r.get("vendor") == "signapse"]
        if not candidates:
            problems.append("no structured Signapse record for turn %s "
                            "(expected one JSON record on one line with "
                            "turn_id, vendor, request_text, video_ref, "
                            "billed_seconds)" % turn["turn_id"])
            continue
        if not any(not validate_signapse_record(r, turn) for r in candidates):
            problems.append("turn %s Signapse record invalid: %s" % (
                turn["turn_id"],
                "; ".join(validate_signapse_record(candidates[0], turn))))
    return problems


# ------------------------------------------------------------- docker layer


def docker(args, timeout=120):
    """Run a docker CLI call; returns (ok, stdout, stderr)."""
    try:
        proc = subprocess.run(
            ["docker"] + list(args),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode == 0, proc.stdout or "", proc.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, "", str(exc)


def docker_logs_text(container_id):
    _ok, out, err = docker(["logs", container_id], timeout=120)
    return (out or "") + ("\n" + err if err else "")


def parse_runmd_commands(runmd_text):
    """Extract the docker build and docker run command lines from RUN.md.

    Handles fenced code blocks, `$ `/`> ` prompts, `\\` continuations and
    `&&`-chained lines. Never executes anything: this returns strings.
    """
    lines = []
    fenced = re.findall(r"```[a-zA-Z0-9]*\n(.*?)```", runmd_text, re.S)
    for block in fenced:
        lines.extend(block.splitlines())
    for line in runmd_text.splitlines():
        if line.strip().startswith("```"):
            continue
        lines.append(line)

    joined = []
    buffer = ""
    for line in lines:
        piece = line.strip()
        if piece.startswith("#"):
            continue
        for prefix in ("$ ", "> ", "% "):
            if piece.startswith(prefix):
                piece = piece[len(prefix):].strip()
        if not piece:
            continue
        if buffer:
            buffer += " " + piece
        else:
            buffer = piece
        if buffer.endswith("\\"):
            buffer = buffer[:-1].strip()
            continue
        joined.append(buffer)
        buffer = ""
    if buffer:
        joined.append(buffer)

    commands = []
    for line in joined:
        for segment in re.split(r"\s*&&\s*", line):
            segment = segment.strip()
            if segment.startswith("docker "):
                commands.append(segment)
    build = next((c for c in commands if c.startswith("docker build")), None)
    run = next((c for c in commands if c.startswith("docker run")), None)
    return build, run


def tokenize(command):
    return command.split()


def adapt_build_command(build_cmd):
    """Ensure the RUN.md build command tags the image."""
    tokens = tokenize(build_cmd)
    tag = DEFAULT_IMAGE_TAG
    has_tag = False
    for idx, token in enumerate(tokens):
        if token in ("-t", "--tag") and idx + 1 < len(tokens):
            tag = tokens[idx + 1]
            has_tag = True
        elif token.startswith("--tag="):
            tag = token.split("=", 1)[1]
            has_tag = True
    if not has_tag:
        build_cmd = build_cmd + " -t " + DEFAULT_IMAGE_TAG
    return build_cmd, tag


def adapt_run_command(run_cmd, port):
    """Detach, fix the container name, rewrite the host port, ensure
    -e PORT, normalise `-e VAR=$VAR` forms, and append the vendor keys found
    in the harness environment as plain `-e NAME` (docker inherits the
    values)."""
    tokens = tokenize(run_cmd)
    if "-d" not in tokens and "--detach" not in tokens:
        tokens.append("-d")
        run_cmd = " ".join(tokens)

    # container port: -e PORT=... wins, else -p HOST:CONT, else 8080
    container_port = None
    for idx, token in enumerate(tokens):
        if token in ("-e", "--env") and idx + 1 < len(tokens):
            arg = tokens[idx + 1]
            if arg.startswith("PORT="):
                container_port = arg.split("=", 1)[1]
        elif token.startswith("--env=PORT="):
            container_port = token.split("=", 2)[2]
        elif token in ("-p", "--publish") and idx + 1 < len(tokens):
            mapping = tokens[idx + 1]
            if ":" in mapping:
                container_port = mapping.split(":", 1)[1].split("/", 1)[0]
        elif token.startswith("--publish="):
            mapping = token.split("=", 1)[1]
            if ":" in mapping:
                container_port = mapping.split(":", 1)[1].split("/", 1)[0]
    if not container_port:
        container_port = "8080"
        run_cmd += " -e PORT=" + container_port

    # rewrite the -p / --publish mapping to (--port):(container port)
    rewritten = False
    new_tokens = []
    idx = 0
    while idx < len(tokens):
        token = tokens[idx]
        if token in ("-p", "--publish") and idx + 1 < len(tokens):
            mapping = tokens[idx + 1]
            parts = mapping.split("@", 1)
            host_and_cont = parts[0].split(":", 1)
            cont = host_and_cont[1] if len(host_and_cont) == 2 else container_port
            new_mapping = "%d:%s" % (port, cont)
            if len(parts) == 2:
                new_mapping += "@" + parts[1]
            new_tokens.append(token)
            new_tokens.append(new_mapping)
            idx += 2
            rewritten = True
            continue
        if token.startswith("--publish="):
            mapping = token.split("=", 1)[1]
            parts = mapping.split("@", 1)
            host_and_cont = parts[0].split(":", 1)
            cont = host_and_cont[1] if len(host_and_cont) == 2 else container_port
            new_mapping = "%d:%s" % (port, cont)
            if len(parts) == 2:
                new_mapping += "@" + parts[1]
            new_tokens.append("--publish=" + new_mapping)
            idx += 1
            rewritten = True
            continue
        new_tokens.append(token)
        idx += 1
    if not rewritten:
        return None, container_port, "RUN.md run command has no port mapping (-p)"
    run_cmd = " ".join(new_tokens)

    # -e VAR=$VAR and -e VAR=${VAR} become plain -e VAR (values come from
    # the harness environment, never from shell expansion)
    run_cmd = re.sub(
        r"(-e\s+)([A-Za-z_][A-Za-z0-9_]*)=\$[{(]?[A-Za-z_][A-Za-z0-9_]*[)}]?",
        r"\1\2",
        run_cmd,
    )

    # fixed container name (replaces any RUN.md --name)
    tokens = tokenize(run_cmd)
    final_tokens = []
    idx = 0
    replaced_name = False
    while idx < len(tokens):
        token = tokens[idx]
        if token in ("--name", "-n") and idx + 1 < len(tokens):
            final_tokens.append("--name")
            final_tokens.append(CONTAINER_NAME)
            idx += 2
            replaced_name = True
            continue
        if token.startswith("--name="):
            final_tokens.append("--name=" + CONTAINER_NAME)
            idx += 1
            replaced_name = True
            continue
        final_tokens.append(token)
        idx += 1
    extra_opts = []
    if not replaced_name:
        extra_opts.extend(["--name", CONTAINER_NAME])
    for name in KEY_NAMES:
        if os.environ.get(name):
            extra_opts.extend(["-e", name])

    # insert extra options before the image (right after `docker run`)
    insert_at = 2 if len(final_tokens) >= 2 and final_tokens[0] == "docker" and final_tokens[1] == "run" else 0
    final_tokens = final_tokens[:insert_at] + extra_opts + final_tokens[insert_at:]
    run_cmd = " ".join(final_tokens)

    return run_cmd, container_port, None


def run_shell(command, cwd, timeout):
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def tail(text, lines=15):
    return "\n".join(mask(text).splitlines()[-lines:])


# ------------------------------------------------------- browser / CDP layer

RFC6455_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocket(object):
    """Minimal RFC 6455 client, enough for the Chrome DevTools protocol."""

    DEFAULT_RECV_TIMEOUT_S = 90

    def __init__(self, host, port, path):
        self.recv_timeout = self.DEFAULT_RECV_TIMEOUT_S
        self.sock = socket.create_connection((host, port), timeout=30)
        self.sock.settimeout(self.recv_timeout)
        self.buf = b""
        self._frag = b""
        key = os.urandom(16)
        key_b64 = base64.b64encode(key).decode("ascii")
        request = (
            "GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n" % (path, host, port, key_b64))
        self.sock.sendall(request.encode("ascii"))
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise IOError("websocket handshake EOF")
            self.buf += chunk
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        lines = head.split(b"\r\n")
        if not re.match(rb"^HTTP/1\.[01] 101\b", lines[0]):
            raise IOError("websocket handshake refused: %r" % lines[0])
        expected = base64.b64encode(
            hashlib.sha1((key_b64 + RFC6455_GUID).encode("ascii")).digest())
        got_accept = None
        for line in lines[1:]:
            if line.lower().startswith(b"sec-websocket-accept:"):
                got_accept = line.split(b":", 1)[1].strip()
        if got_accept is not None and got_accept != expected:
            raise IOError("websocket accept mismatch")

    def set_recv_timeout(self, seconds):
        self.recv_timeout = seconds
        self.sock.settimeout(seconds)

    def restore_recv_timeout(self):
        self.set_recv_timeout(self.DEFAULT_RECV_TIMEOUT_S)

    def _read_exact(self, count):
        while len(self.buf) < count:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise IOError("connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:count], self.buf[count:]
        return out

    def _send_frame(self, opcode, payload):
        mask_key = os.urandom(4)
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        header += mask_key
        masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send_text(self, text):
        self._send_frame(0x1, text.encode("utf-8"))

    def recv_text(self):
        """Return one complete text message; answers pings; raises on close."""
        while True:
            b1 = self._read_exact(1)[0]
            fin, opcode = b1 & 0x80, b1 & 0x0F
            b2 = self._read_exact(1)[0]
            masked, length = b2 & 0x80, b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            mask_key = self._read_exact(4) if masked else None
            data = self._read_exact(length)
            if mask_key:
                data = bytes(d ^ mask_key[i % 4] for i, d in enumerate(data))
            if opcode == 0x9:  # ping
                self._send_frame(0xA, data)
                continue
            if opcode == 0x8:  # close
                raise IOError("websocket closed by peer")
            if opcode in (0x0, 0x1, 0x2):
                self._frag += data
                if fin:
                    out, self._frag = self._frag, b""
                    return out.decode("utf-8", "replace")

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class CDP(object):
    """Chrome DevTools Protocol client on top of the tiny WebSocket."""

    def __init__(self, ws):
        self.ws = ws
        self.next_id = 0
        self.events = []

    def call(self, method, params=None, timeout=60):
        self.next_id += 1
        message_id = self.next_id
        self.ws.send_text(json.dumps(
            {"id": message_id, "method": method, "params": params or {}}))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                raw = self.ws.recv_text()
            except (OSError, socket.timeout):
                break
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if msg.get("id") == message_id:
                if "error" in msg and msg["error"]:
                    raise IOError("cdp error in %s: %s" % (method, msg["error"]))
                return msg
            if "method" in msg:
                self.events.append(msg)
        raise TimeoutError("cdp call timed out: %s" % method)

    def drain_events(self, quiet_s=NETWORK_DRAIN_QUIET_S,
                     max_s=NETWORK_DRAIN_MAX_S):
        """Keep reading DevTools messages until no new event arrives for
        quiet_s (bounded by max_s). Network events that arrive AFTER the
        last command response - a vendor fetch or beacon scheduled by a
        page timer - are captured here instead of escaping observation.
        Returns the number of events collected."""
        collected = 0
        try:
            self.ws.set_recv_timeout(0.5)
        except Exception:
            pass
        try:
            deadline = time.monotonic() + max_s
            last_event = time.monotonic()
            while time.monotonic() < deadline:
                try:
                    raw = self.ws.recv_text()
                except (OSError, socket.timeout):
                    if time.monotonic() - last_event >= quiet_s:
                        break
                    continue
                except Exception:
                    break
                if not raw:
                    continue
                last_event = time.monotonic()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict) and "method" in msg:
                    self.events.append(msg)
                    collected += 1
        finally:
            try:
                self.ws.restore_recv_timeout()
            except Exception:
                pass
        return collected

    def eval(self, expression, await_promise=False, timeout=90):
        """Evaluate JS; returns (ok, value-or-error-string)."""
        response = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True,
             "awaitPromise": await_promise, "userGesture": True},
            timeout=timeout)
        result = response.get("result") or {}
        if result.get("exceptionDetails"):
            details = result["exceptionDetails"]
            desc = (details.get("exception") or {}).get("description") \
                or details.get("text") or "unknown js exception"
            return False, "js exception: %s" % desc
        value = (result.get("result") or {})
        if value.get("subtype") == "error":
            return False, "js error: %s" % value.get("description")
        return True, value.get("value")


def find_browser(explicit=None):
    """Locate a Chrome / Edge / Chromium executable for the demo check."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    env_browser = os.environ.get("KOEHASHI_BROWSER")
    if env_browser:
        candidates.append(env_browser)
    candidates.extend(BROWSER_PATHS)
    for name in BROWSER_WHICH_NAMES:
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


# --------------------------------------------------------------- the harness


class Harness(object):
    def __init__(self, stage_dir, port, browser_path=None):
        self.stage_dir = Path(stage_dir).resolve()
        self.port = port
        self.browser_path = browser_path
        self.image_tag = None
        self.container_port = None
        self.container_id = None
        self.container2_id = None
        self.service_up = False
        self.page_html = None
        self.page_ok = False
        self.turns = []
        self.results = {}
        self.browser_proc = None
        self.browser_profile = None
        self.browser_ws = None

    # ---------------------------------------------------------- check 1
    def check_1_build_start_health(self):
        runmd = self.stage_dir / "RUN.md"
        if not runmd.is_file():
            return False, "no RUN.md in the stage dir"
        if not (self.stage_dir / "Dockerfile").is_file():
            return False, "no Dockerfile in the stage dir"
        try:
            runmd_text = runmd.read_text(encoding="utf-8")
        except OSError as exc:
            return False, "RUN.md unreadable: %s" % exc
        build_cmd, run_cmd = parse_runmd_commands(runmd_text)
        if not build_cmd:
            return False, "RUN.md documents no `docker build` command"
        if not run_cmd:
            return False, "RUN.md documents no `docker run` command"

        build_cmd, tag = adapt_build_command(build_cmd)
        self.image_tag = tag
        note("[check1] build: %s" % mask(build_cmd))
        code, out, err = run_shell(build_cmd, self.stage_dir, BUILD_TIMEOUT_S)
        if code != 0:
            return False, "docker build failed:\n%s" % tail(out + err)
        note("[check1] build ok (tag %s)" % tag)

        adapted, container_port, problem = adapt_run_command(run_cmd, self.port)
        if problem:
            return False, problem
        self.container_port = container_port
        docker(["rm", "-f", CONTAINER_NAME])
        note("[check1] run: %s" % mask(adapted))
        code, out, err = run_shell(adapted, self.stage_dir, RUN_TIMEOUT_S)
        if code != 0:
            return False, "docker run failed:\n%s" % tail(out + err)
        cid_lines = (out or "").strip().splitlines()
        if not cid_lines or not re.match(r"^[0-9a-fA-F]{12,64}$",
                                         cid_lines[0].strip()):
            return False, "docker run produced no container id:\n%s" % tail(out + err)
        self.container_id = cid_lines[0].strip()
        note("[check1] container %s" % self.container_id[:12])

        deadline = time.monotonic() + HEALTH_TIMEOUT_S
        last = None
        while time.monotonic() < deadline:
            response = http("GET", base_url(self.port) + "/health")
            last = response
            if response.status == 200:
                body = response_body_json(response)
                if isinstance(body, dict) and body.get("status") == "ok":
                    self.service_up = True
                    break
            time.sleep(HEALTH_POLL_S)
        if not self.service_up:
            detail = "no healthy GET /health within %ds" % HEALTH_TIMEOUT_S
            if last is not None:
                detail += " (last status: %s)" % last.status
            return False, detail

        page = http("GET", base_url(self.port) + "/")
        self.page_ok = page.status == 200
        self.page_html = page.text()
        note("[check1] health ok; GET / status %s" % page.status)
        return True, "build+start per RUN.md, /health 200 in budget"

    # ---------------------------------------------------------- turns
    def create_turn(self, port, text):
        response = http("POST", base_url(port) + "/turns", json_body={"input": text})
        if response.status != 202:
            return None, "POST /turns returned %s (expected 202)" % response.status
        body = response_body_json(response)
        if not isinstance(body, dict):
            return None, "POST /turns body is not JSON"
        turn_id = body.get("turn_id")
        if not isinstance(turn_id, str) or not (1 <= len(turn_id) <= 64):
            return None, "POST /turns has no valid turn_id"
        if body.get("input") != text:
            return None, "POST /turns did not echo the input"
        if body.get("state") != "relaying":
            return None, "creation state is %r (expected 'relaying')" % body.get("state")
        cost = body.get("cost") or {}
        if not (isinstance(cost, dict) and cost.get("napster_minutes") == 0
                and cost.get("signapse_seconds") == 0):
            return None, "creation cost is not zeroed: %r" % (cost,)
        return turn_id, None

    def poll_turn(self, port, turn_id):
        """Poll until ready/failed; returns (state, body) or (None, body)."""
        deadline = time.monotonic() + TURN_TIMEOUT_S
        body = None
        while time.monotonic() < deadline:
            response = http("GET", "%s/turns/%s" % (base_url(port), turn_id))
            body = response_body_json(response)
            if isinstance(body, dict) and body.get("state") in ("ready", "failed"):
                return body.get("state"), body
            time.sleep(TURN_POLL_S)
        return None, body

    def fetch_turn_video(self, port, body):
        sign = body.get("sign") or {}
        video_url = sign.get("video_url")
        if not isinstance(video_url, str) or not video_url.startswith("/"):
            return None, "video_url %r is not a service-relative path" % (video_url,)
        response = http("GET", base_url(port) + video_url)
        if response.status != 200:
            return None, "video_url returned HTTP %s (or a redirect)" % response.status
        content_type = str(response.headers.get("Content-Type", ""))
        if not content_type.lower().startswith("video/"):
            return None, "video Content-Type is %r" % content_type
        if len(response.body) < MIN_VIDEO_BYTES:
            return None, "video body is only %d bytes" % len(response.body)
        if b"ftyp" not in response.body[:64]:
            return None, "video body lacks an mp4 ftyp signature"
        return response.body, None

    def completed_turn_evidence(self, body):
        """Turn evidence dict for check 3, or None if the body is not a
        completed ready turn with a full record."""
        if not isinstance(body, dict) or body.get("state") != "ready":
            return None
        relay_text = body.get("relay_text")
        sign = body.get("sign") or {}
        video_url = sign.get("video_url")
        cost = body.get("cost") or {}
        try:
            signapse_seconds = float(cost.get("signapse_seconds"))
        except (TypeError, ValueError):
            signapse_seconds = None
        if not isinstance(relay_text, str) or not isinstance(video_url, str) \
                or signapse_seconds is None:
            return None
        return {
            "turn_id": body.get("turn_id"),
            "relay_text": relay_text,
            "video_url": video_url,
            "signapse_seconds": signapse_seconds,
        }

    def check_2_appendix_a_turn(self):
        if not self.service_up:
            return False, "not executed: the service did not start (check 1 failed)"
        turn_id, problem = self.create_turn(self.port, APPENDIX_A_INPUT)
        if problem:
            return False, problem
        note("[check2] turn %s created; polling" % turn_id)
        state, body = self.poll_turn(self.port, turn_id)
        if state != "ready":
            return False, "turn never reached ready (state %r)" % (state,)
        relay_text = body.get("relay_text")
        if not isinstance(relay_text, str) or not word_for_word(relay_text,
                                                               APPENDIX_A_INPUT):
            return False, "relay_text %r is not the input word for word" % (relay_text,)
        sign = body.get("sign") or {}
        if sign.get("status") != "ready":
            return False, "sign.status is %r (expected ready)" % (sign.get("status"),)
        cost = body.get("cost") or {}
        try:
            napster_minutes = float(cost.get("napster_minutes"))
            signapse_seconds = float(cost.get("signapse_seconds"))
        except (TypeError, ValueError):
            return False, "ready turn cost is not numeric: %r" % (cost,)
        if napster_minutes <= 0 or signapse_seconds <= 0:
            return False, "ready turn cost is not reported: %r" % (cost,)
        video, problem = self.fetch_turn_video(self.port, body)
        if problem:
            return False, problem
        evidence = self.completed_turn_evidence(body)
        if evidence:
            self.turns.append(evidence)
        return True, "turn %s ready; relay word-for-word; %d-byte mp4 served" % (
            turn_id, len(video))

    # ---------------------------------------------------------- check 3
    def service_log_text(self):
        text_parts = []
        if self.container_id:
            text_parts.append(docker_logs_text(self.container_id))
        runmd = self.stage_dir / "RUN.md"
        if runmd.is_file() and self.container_id:
            try:
                runmd_text = runmd.read_text(encoding="utf-8")
            except OSError:
                runmd_text = ""
            for path in re.findall(r"(?im)^\s*log\s*file\s*:\s*(\S+)", runmd_text):
                ok, out, _err = docker(["exec", self.container_id, "cat", path])
                if ok:
                    text_parts.append(out)
        return "\n".join(text_parts)

    def check_3_signapse_log_evidence(self):
        if not self.turns:
            return False, "not executed: no completed turn evidence (checks 2/4/9 failed)"
        log_text = self.service_log_text()
        if not log_text.strip():
            return False, ("service log is empty (docker logs and RUN.md "
                           "`Log file:` paths)")
        problems = validate_turn_records(log_text, self.turns)
        if problems:
            return False, "; ".join(problems)
        return True, ("%d Signapse records validated: request text, video "
                      "reference and billed seconds match each turn"
                      % len(self.turns))

    # ---------------------------------------------------------- check 4
    def check_4_second_turn_different_video(self):
        if not self.service_up:
            return False, "not executed: the service did not start (check 1 failed)"
        if not self.turns:
            return False, "not executed: no first-turn video to compare against"
        turn_id, problem = self.create_turn(self.port, TURN2_INPUT)
        if problem:
            return False, problem
        note("[check4] turn %s created; polling" % turn_id)
        state, body = self.poll_turn(self.port, turn_id)
        if state != "ready":
            return False, "second turn never reached ready (state %r)" % (state,)
        relay_text = body.get("relay_text")
        if not isinstance(relay_text, str) or not word_for_word(relay_text,
                                                               TURN2_INPUT):
            return False, "second relay_text %r is not its input word for word" % (
                relay_text,)
        video, problem = self.fetch_turn_video(self.port, body)
        if problem:
            return False, problem
        first_turn = self.turns[0]
        first_video, fetch_problem = self.fetch_turn_video(self.port, {
            "sign": {"video_url": first_turn["video_url"]}})
        if fetch_problem or first_video == video:
            return False, ("the two turns served identical video bytes "
                           "(provenance per turn is asserted by check 3)")
        evidence = self.completed_turn_evidence(body)
        if evidence:
            self.turns.append(evidence)
        return True, ("second turn served different video bytes (%d vs %d); "
                      "both turns' provenance is validated by check 3" % (
                          len(video), len(first_video)))

    # ---------------------------------------------------------- check 5
    KEYTEST_TITLE_RE = re.compile(r"^#\s*Sign-Speak key test\s*[—–-]+\s*\S+")
    KEYTEST_FIELDS = (
        ("key_obtained", re.compile(r"^-\s*key_obtained:\s*(yes|no)\s*$")),
        ("text_returned", re.compile(r"^-\s*text_returned:\s*(yes|no)\s*$")),
        ("text_correct",
         re.compile(r"^-\s*text_correct:\s*(yes|no|not_applicable)\s*$")),
        ("text_returned_was",
         re.compile(r'^-\s*text_returned_was:\s*"(.*)"\s*$')),
        ("minutes_spent",
         re.compile(r"^-\s*minutes_spent:\s*([0-9]+(?:\.[0-9]+)?)\s*$")),
        ("verdict", re.compile(r"^-\s*verdict:\s*(pass|fail)\s*$")),
    )

    def check_5_key_test_md(self):
        path = self.stage_dir / "KEY_TEST.md"
        if not path.is_file():
            return False, "no KEY_TEST.md in the stage dir"
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            return False, "KEY_TEST.md unreadable: %s" % exc
        # strict section 8 shape: the title line plus the six field
        # lines; blank lines are formatting, and ANYTHING ELSE fails -
        # the file records the key test and nothing else
        lines = [(number, line) for number, line in
                 enumerate(text.splitlines(), 1) if line.strip()]
        if not lines:
            return False, "KEY_TEST.md is empty"
        number, first = lines[0]
        if not self.KEYTEST_TITLE_RE.match(first):
            return False, ("KEY_TEST.md lacks the '# Sign-Speak key test "
                           "— <date>' header (line %d is %r)"
                           % (number, first.strip()[:40]))
        values = {}
        duplicates = []
        unexpected = []
        for number, line in lines[1:]:
            for name, pattern in self.KEYTEST_FIELDS:
                match = pattern.match(line)
                if match:
                    if name in values:
                        duplicates.append((number, name))
                    else:
                        values[name] = match.group(1)
                    break
            else:
                unexpected.append((number, line))
        if unexpected:
            number, line = unexpected[0]
            return False, ("KEY_TEST.md has content outside the section 8 "
                           "format: line %d %r (only the title and the six "
                           "fields belong in this file)"
                           % (number, line.strip()[:40]))
        if duplicates:
            number, name = duplicates[0]
            return False, ("KEY_TEST.md repeats the %s field (line %d); "
                           "each field appears once" % (name, number))
        missing = [name for name, _pattern in self.KEYTEST_FIELDS
                   if name not in values]
        if missing:
            return False, ("KEY_TEST.md fields missing or invalid: %s"
                           % ", ".join(missing))

        key_obtained = values["key_obtained"]
        text_returned = values["text_returned"]
        text_correct = values["text_correct"]
        text_returned_was = values["text_returned_was"]
        minutes = float(values["minutes_spent"])
        verdict = values["verdict"]

        contradictions = []
        all_yes = (key_obtained == "yes" and text_returned == "yes"
                   and text_correct == "yes")
        if verdict == "pass" and not all_yes:
            contradictions.append(
                "verdict pass requires key_obtained yes, text_returned yes "
                "and text_correct yes (section 8)")
        if verdict == "fail" and all_yes:
            contradictions.append(
                "verdict fail contradicts key_obtained/text_returned/"
                "text_correct all yes (section 8)")
        if key_obtained == "no":
            if text_returned != "no":
                contradictions.append("text_returned without a key")
            if text_correct != "not_applicable":
                contradictions.append(
                    "text_correct must be not_applicable when no key")
            if text_returned_was != "none":
                contradictions.append(
                    "text_returned_was must be \"none\" when no text came back")
        else:
            if text_returned == "no":
                if text_correct != "not_applicable":
                    contradictions.append(
                        "text_correct must be not_applicable when no text")
                if text_returned_was != "none":
                    contradictions.append(
                        "text_returned_was must be \"none\" when no text came back")
            else:
                if not text_returned_was or text_returned_was == "none":
                    contradictions.append(
                        "text_returned_was must quote the returned text")
                if text_correct == "not_applicable":
                    contradictions.append(
                        "text_correct must be yes or no when text came back")
        if minutes > 30:
            contradictions.append("minutes_spent is %g (> 30)" % minutes)
        if contradictions:
            return False, "KEY_TEST.md contradicts the section 8 rules: %s" % \
                "; ".join(contradictions)
        return True, ("KEY_TEST.md is exactly the section 8 format "
                      "(title + six fields, no extra lines), verdict "
                      "consistent with its fields (minutes %g)" % minutes)

    # ---------------------------------------------------------- check 6
    def repo_root(self):
        try:
            proc = subprocess.run(
                ["git", "-C", str(self.stage_dir), "rev-parse", "--show-toplevel"],
                capture_output=True, text=True, timeout=30,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return Path(proc.stdout.strip().replace("/", os.sep))
        except (OSError, subprocess.TimeoutExpired):
            pass
        return self.stage_dir

    def live_values(self):
        return [(name, os.environ[name]) for name in KEY_NAMES
                if os.environ.get(name)
                and len(os.environ[name]) >= MIN_LIVE_VALUE_LEN]

    def scan_roots(self):
        roots = []
        repo = self.repo_root()
        roots.append(repo)
        if self.stage_dir != repo:
            try:
                self.stage_dir.relative_to(repo)
            except ValueError:
                roots.append(self.stage_dir)
        return roots

    def scan_file(self, path, repo_relative, findings, live_values):
        where_base = repo_relative if repo_relative else str(path)
        try:
            handle = open(path, "r", encoding="utf-8")
        except OSError as exc:
            findings.append("%s: unreadable (%s)" % (where_base, exc))
            return
        with handle:
            lineno = 0
            try:
                for lineno, line in enumerate(handle, 1):
                    self.scan_text_line("%s:%d" % (where_base, lineno), line,
                                        findings, live_values,
                                        repo_relative, path)
                return
            except UnicodeDecodeError:
                pass
            except (OSError, ValueError) as exc:
                findings.append("%s: unreadable (%s)" % (where_base, exc))
                return
        # binary mode: credential material only (values and sk- shapes)
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            findings.append("%s: unreadable (%s)" % (where_base, exc))
            return
        if SK_TOKEN_BYTES_RE.search(data):
            findings.append("%s: sk- key material" % where_base)
        for name, value in live_values:
            if value.encode("utf-8") in data:
                findings.append("%s: live key value (%s)" % (where_base, name))

    def scan_text_line(self, where, line, findings, live_values,
                       repo_relative, path):
        if SK_TOKEN_RE.search(line):
            findings.append("%s: sk- key material" % where)
        for name, value in live_values:
            if value in line:
                findings.append("%s: live key value (%s)" % (where, name))
        for name in KEY_NAMES:
            if name not in line:
                continue
            literal = assignment_literal(name, line)
            if literal:
                findings.append(
                    "%s: credential-shaped assignment (%s=<literal>)" %
                    (where, name))
                continue
            allowed, _why = name_mention_allowed(name, repo_relative, path, line)
            if not allowed:
                findings.append("%s: key var name outside the allowance (%s)" %
                                (where, name))

    def check_6_no_secrets(self):
        findings = []
        live_values = self.live_values()
        seen = set()
        for root in self.scan_roots():
            root = Path(root)
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d != ".git"]
                for filename in filenames:
                    path = Path(dirpath) / filename
                    try:
                        real = str(path.resolve())
                        if real in seen:
                            continue
                        seen.add(real)
                    except OSError:
                        pass
                    try:
                        repo_relative = path.relative_to(root).as_posix()
                    except ValueError:
                        repo_relative = None
                    self.scan_file(path, repo_relative, findings, live_values)

        for container, label in ((self.container_id, "docker-logs"),
                                 (self.container2_id, "docker-logs-keyless")):
            if not container:
                continue
            log_text = docker_logs_text(container)
            for lineno, line in enumerate(log_text.splitlines(), 1):
                where = "%s:%d" % (label, lineno)
                if SK_TOKEN_RE.search(line):
                    findings.append("%s: sk- key material" % where)
                for name, value in live_values:
                    if value in line:
                        findings.append("%s: live key value (%s)" % (where, name))
                for name in KEY_NAMES:
                    if name in line:
                        findings.append("%s: key var name in service log" % where)

        for method, url, response in RECORD:
            label = "response %s %s" % (method, url)
            lines = header_text(response).splitlines()
            body_lines = response.text().splitlines() if not response.binary \
                else []
            for lineno, line in enumerate(lines + body_lines, 1):
                where = "%s:%d" % (label, lineno)
                if SK_TOKEN_RE.search(line):
                    findings.append("%s: sk- key material" % where)
                for name, value in live_values:
                    if value in line:
                        findings.append("%s: live key value (%s)" % (where, name))
                for name in KEY_NAMES:
                    if name in line:
                        findings.append("%s: key var name in response" % where)
            if response.binary:
                if SK_TOKEN_BYTES_RE.search(response.body):
                    findings.append("%s: sk- key material in binary body" % label)
                for name, value in live_values:
                    if value.encode("utf-8") in response.body:
                        findings.append("%s: live key value (%s) in binary body"
                                        % (label, name))

        if self.page_html:
            for lineno, line in enumerate(self.page_html.splitlines(), 1):
                where = "demo-page:%d" % lineno
                if SK_TOKEN_RE.search(line):
                    findings.append("%s: sk- key material" % where)
                for name, value in live_values:
                    if value in line:
                        findings.append("%s: live key value (%s)" % (where, name))
                for name in KEY_NAMES:
                    if name in line:
                        findings.append("%s: key var name in client page" % where)

        if findings:
            unique = list(dict.fromkeys(findings))
            shown = mask("\n".join("  - %s" % f for f in unique[:12]))
            more = "" if len(unique) <= 12 else \
                "\n  - (and %d more)" % (len(unique) - 12)
            return False, "secret material found:\n%s%s" % (shown, more)
        return True, ("no key material in the repo, logs, responses or client "
                      "page (name mentions allowed only in the documented "
                      "narrow allowance)")

    # ---------------------------------------------------------- check 7
    def check_7_signapse_spend_cap(self):
        if not self.service_up:
            return False, "not executed: the service did not start (check 1 failed)"
        total_seconds = 0.0
        turns_seen = 0
        offset = 0
        problems = []
        for _page in range(20):
            response = http("GET", "%s/turns?limit=200&offset=%d" %
                            (base_url(self.port), offset))
            if response.status != 200:
                return False, "GET /turns returned HTTP %s" % response.status
            body = response_body_json(response)
            if not isinstance(body, dict) or not isinstance(body.get("turns"), list):
                return False, "GET /turns body is not a turn list"
            if not isinstance(body.get("has_more"), bool):
                return False, "GET /turns has_more is not a boolean"
            for turn in body["turns"]:
                turns_seen += 1
                if not isinstance(turn, dict):
                    problems.append("a turn entry is not an object")
                    continue
                for field_name in ("turn_id", "state", "input", "relay_text",
                                   "sign", "cost", "created_at"):
                    if field_name not in turn:
                        problems.append("turn %r lacks field %s" %
                                        (turn.get("turn_id"), field_name))
                cost = turn.get("cost")
                if not isinstance(cost, dict):
                    problems.append("turn %r has no cost record" % (turn.get("turn_id"),))
                    continue
                try:
                    total_seconds += float(cost.get("signapse_seconds"))
                except (TypeError, ValueError):
                    problems.append("turn %r cost.signapse_seconds is not numeric" %
                                    (turn.get("turn_id"),))
            if not body.get("has_more"):
                break
            offset += 200
        if problems:
            return False, "; ".join(problems[:5])
        spend = total_seconds / 60.0 * SIGNAPSE_USD_PER_MINUTE
        note("[check7] %d turns, %.1f billed seconds -> $%.2f" %
             (turns_seen, total_seconds, spend))
        if spend > SIGNAPSE_CAP_USD + 1e-9:
            return False, "Signapse spend $%.2f exceeds the $%.2f cap" % (
                spend, SIGNAPSE_CAP_USD)
        return True, "%d turns, %.1f signed seconds, spend $%.2f <= $%.2f" % (
            turns_seen, total_seconds, spend, SIGNAPSE_CAP_USD)

    # ---------------------------------------------------------- check 8
    def check_8_vendor_unreachable(self):
        if not self.image_tag:
            return False, "not executed: no image was built (check 1 failed)"
        port2 = self.port + 1
        docker(["rm", "-f", CONTAINER2_NAME])
        cmd = ("docker run -d --name %s -e PORT=%s -p %d:%s %s" %
               (CONTAINER2_NAME, self.container_port or "8080", port2,
                self.container_port or "8080", self.image_tag))
        note("[check8] run (no vendor keys): %s" % mask(cmd))
        code, out, err = run_shell(cmd, self.stage_dir, RUN_TIMEOUT_S)
        if code != 0:
            return False, "keyless docker run failed:\n%s" % tail(out + err)
        cid_lines = (out or "").strip().splitlines()
        self.container2_id = cid_lines[0].strip() if cid_lines else CONTAINER2_NAME

        healthy = False
        deadline = time.monotonic() + HEALTH_TIMEOUT_S
        while time.monotonic() < deadline:
            response = http("GET", base_url(port2) + "/health")
            if response.status == 200:
                healthy = True
                break
            time.sleep(HEALTH_POLL_S)
        if not healthy:
            return False, "keyless container did not become healthy within %ds" % \
                HEALTH_TIMEOUT_S

        turn_id, problem = self.create_turn(port2, VENDOR_OUTAGE_INPUT)
        if problem:
            return False, problem
        note("[check8] turn %s created on the keyless container; polling" % turn_id)
        state, body = self.poll_turn(port2, turn_id)
        if state == "ready":
            return False, ("the turn SUCCEEDED without vendor keys (keys "
                           "leaked or vendor free)")
        if state != "failed":
            return False, "turn never reached failed (state %r)" % (state,)
        response = http("GET", base_url(port2) + "/health")
        if response.status != 200:
            return False, "after the vendor failure /health returned HTTP %s" % \
                response.status
        return True, "keyless container: turn failed, /health still 200"

    # ---------------------------------------------------------- check 9
    def page_element_problems(self, html):
        """Static element-contract problems for the demo page."""
        problems = []
        if not re.search(r"<(input|textarea)\b", html, re.I):
            problems.append("no <input>/<textarea> control for the message")
        if not re.search(r"(?:id|class)\s*=\s*[\"'][^\"']*relay", html, re.I):
            problems.append("no element with id/class containing 'relay' for "
                            "the relayed text")
        if "signing" not in html.lower():
            problems.append("no 'signing' state marker")
        if not re.search(r"<video\b", html, re.I):
            problems.append("no <video> element")
        if SK_TOKEN_RE.search(html):
            problems.append("sk- key material in the page source")
        for name in KEY_NAMES:
            if name in html:
                problems.append("key var name %s in the page source" % name)
                break
        for name in KEY_NAMES:
            value = os.environ.get(name, "")
            if value and len(value) >= MIN_LIVE_VALUE_LEN and value in html:
                problems.append("a live key value in the page source")
                break
        return problems

    def page_scripts(self):
        """Fetch the demo page's same-origin script sources (recorded).
        Cross-origin scripts are not fetched here: the browser flow's
        same-origin network assertion rejects them outright."""
        sources = []
        for src in SCRIPT_SRC_RE.findall(self.page_html or ""):
            if not src.startswith("/") or src.startswith("//"):
                continue
            response = http("GET", base_url(self.port) + src)
            if response.status == 200 and not response.binary:
                sources.append(response.text())
        return sources

    def check_9_demo_page(self):
        if not self.service_up:
            return False, "not executed: the service did not start (check 1 failed)"
        if not self.page_ok or not self.page_html:
            return False, "GET / did not return the demo page"
        html = self.page_html
        problems = self.page_element_problems(html)
        if problems:
            return False, ("page element contract violated (wiring and "
                            "browser flow skipped): %s" % "; ".join(problems))

        wiring = validate_page_wiring(html, self.page_scripts())
        if wiring:
            return False, ("page element contract ok, but the demo wiring is "
                           "inert (browser flow skipped): %s" % "; ".join(wiring))

        ok, detail = self.browser_demo_flow()
        if not ok:
            return False, "page contract and wiring ok, but the executable demo flow failed: %s" % detail
        return True, ("page element contract, script wiring and the executable "
                      "demo flow all passed: submit, relay state, signing "
                      "state, video load, playback advance, same-origin "
                      "network: %s" % detail)

    def browser_demo_flow(self):
        """Execute the demo page in a headless browser. Returns (ok, detail);
        appends the browser turn's evidence to self.turns when it completes."""
        browser = find_browser(self.browser_path)
        if not browser:
            return False, ("no Chrome/Edge/Chromium executable found for the "
                           "browser flow (set --browser-path or KOEHASHI_BROWSER)")
        dev_port = self.port + 2
        self.browser_profile = tempfile.mkdtemp(prefix="koehashi-harness-browser-")
        args = [browser, "--headless=new",
                "--remote-debugging-port=%d" % dev_port,
                "--user-data-dir=%s" % self.browser_profile,
                "--no-first-run", "--no-default-browser-check",
                "--disable-background-networking", "--disable-component-update",
                "about:blank"]
        try:
            self.browser_proc = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            return False, "failed to launch the browser: %s" % exc
        try:
            return self._browser_flow_body(dev_port)
        finally:
            self.kill_browser()

    def kill_browser(self):
        if self.browser_ws is not None:
            try:
                self.browser_ws.close()
            except Exception:
                pass
            self.browser_ws = None
        proc = self.browser_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass
        self.browser_proc = None
        if self.browser_profile:
            shutil.rmtree(self.browser_profile, ignore_errors=True)
            self.browser_profile = None

    def _browser_flow_body(self, dev_port):
        # wait for the DevTools HTTP endpoint
        version = None
        deadline = time.monotonic() + BROWSER_STARTUP_TIMEOUT_S
        while time.monotonic() < deadline:
            response = http("GET", "http://127.0.0.1:%d/json" % dev_port,
                            record=False)
            if response.status == 200:
                try:
                    targets = json.loads(response.text())
                except ValueError:
                    targets = None
                if isinstance(targets, list):
                    pages = [t for t in targets if isinstance(t, dict)
                             and t.get("type") == "page"
                             and t.get("webSocketDebuggerUrl")]
                    if pages:
                        version = pages[0]
                        break
            time.sleep(0.5)
        if version is None:
            return False, "the browser DevTools endpoint never came up on port %d" % dev_port
        ws_url = version["webSocketDebuggerUrl"]
        match = re.match(r"wss?://([^/:]+):(\d+)(/.*)", ws_url)
        if not match:
            return False, "unexpected DevTools websocket url"
        host, ws_port, ws_path = match.group(1), int(match.group(2)), match.group(3)
        try:
            self.browser_ws = WebSocket(host, ws_port, ws_path)
        except (OSError, IOError) as exc:
            return False, "DevTools websocket failed: %s" % exc
        cdp = CDP(self.browser_ws)
        try:
            cdp.call("Network.enable")
            cdp.call("Page.enable")

            ok, detail = self._browser_run_demo(cdp)
            # final drain: keep receiving network events through a
            # post-flow quiet window, so a delayed vendor fetch or beacon
            # (a page timer longer than the playback probe) is observed
            # instead of escaping after the last command response
            drained = cdp.drain_events()
            note("[check9] drained %d post-flow cdp events" % drained)
            net_problems = self.network_problems(cdp)
            if net_problems:
                return False, "%s; %s" % (detail, "; ".join(net_problems))
            return ok, detail
        finally:
            try:
                self.browser_ws.close()
            except Exception:
                pass

    def network_problems(self, cdp):
        """Network-origin and key findings over every request the page
        made, including events drained after the flow. Key checks apply to
        EVERY request url, same-origin or not: a same-origin query string
        carrying a live key value is exfiltration too."""
        problems = []
        live_values = self.live_values()
        for event in cdp.events:
            if not isinstance(event, dict) \
                    or event.get("method") != "Network.requestWillBeSent":
                continue
            url = ((event.get("params") or {}).get("request") or {}).get("url", "")
            problem = request_origin_problem(url, self.port)
            if problem:
                problems.append(problem)
            for name, value in live_values:
                if value in url:
                    problems.append("request url carries the live %s value" % name)
            if SK_TOKEN_RE.search(url):
                problems.append("request url carries sk- key material")
        return problems

    def _browser_run_demo(self, cdp):
        demo_url = base_url(self.port) + "/"
        try:
            cdp.call("Page.navigate", {"url": demo_url}, timeout=60)
        except (TimeoutError, IOError) as exc:
            return False, "Page.navigate failed: %s" % exc

        # wait for load
        deadline = time.monotonic() + BROWSER_LOAD_TIMEOUT_S
        while time.monotonic() < deadline:
            ok, value = cdp.eval("document.readyState")
            if ok and value == "complete":
                break
            time.sleep(0.5)
        else:
            return False, "the demo page never finished loading"

        js_input = json.dumps(BROWSER_INPUT)

        # pre-submit: an input control exists and the relay area is empty
        ok, value = cdp.eval(
            "(() => { const el = document.querySelector('input, textarea');"
            " const rel = document.querySelector(\"[id*=relay],[class*=relay]\");"
            " return JSON.stringify({hasInput: !!el,"
            " relayText: rel ? (rel.textContent || '').trim() : null}); })()")
        if not ok:
            return False, "pre-submit probe failed: %s" % value
        try:
            presubmit = json.loads(value)
        except (TypeError, ValueError):
            return False, "pre-submit probe returned no JSON"
        if not presubmit.get("hasInput"):
            return False, "the page has no <input>/<textarea> to type into"
        if presubmit.get("relayText"):
            return False, "the relay area is not empty before submitting"

        # fill and submit
        ok, _value = cdp.eval(
            "(() => { const el = document.querySelector('input, textarea');"
            " el.value = %s;"
            " el.dispatchEvent(new Event('input', {bubbles: true}));"
            " el.dispatchEvent(new Event('change', {bubbles: true}));"
            " return 'ok'; })()" % js_input)
        if not ok:
            return False, "filling the page input failed: %s" % _value
        ok, submitted = cdp.eval(
            "(() => {"
            " const btn = document.querySelector('button[type=submit]')"
            "   || document.querySelector('button')"
            "   || document.querySelector('input[type=submit]');"
            " if (btn) { btn.click(); return 'button'; }"
            " const form = document.querySelector('form');"
            " if (form) { if (form.requestSubmit) { form.requestSubmit();"
            "   return 'form'; } HTMLFormElement.prototype.submit.call(form);"
            "   return 'form-submit'; }"
            " const inp = document.querySelector('input, textarea');"
            " if (inp) { inp.dispatchEvent(new KeyboardEvent('keydown',"
            "   {key: 'Enter', code: 'Enter', bubbles: true}));"
            " inp.dispatchEvent(new KeyboardEvent('keyup',"
            "   {key: 'Enter', code: 'Enter', bubbles: true})); return 'enter'; }"
            " return 'no-submit-path'; })()")
        if not ok:
            return False, "submitting the page failed: %s" % submitted
        if submitted == "no-submit-path":
            return False, "the page has no submit path (no button, form or enter)"

        # the submission must produce a real turn on the service
        turn_id = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and turn_id is None:
            response = http("GET", "%s/turns?limit=50&offset=0" % base_url(self.port))
            if response.status == 200:
                body = response_body_json(response)
                turns = body.get("turns") if isinstance(body, dict) else None
                if isinstance(turns, list):
                    for turn in turns:
                        if isinstance(turn, dict) and turn.get("input") == BROWSER_INPUT:
                            turn_id = turn.get("turn_id")
                            break
            time.sleep(1)
        if not turn_id:
            return False, ("the page submission produced no new turn on the "
                           "service (turn with input %r not listed)" % BROWSER_INPUT)

        # observe the page while the turn progresses
        signing_seen = False
        relay_ok = False
        service_ready = False
        dom_body = {}
        deadline = time.monotonic() + BROWSER_TURN_TIMEOUT_S
        while time.monotonic() < deadline:
            response = http("GET", "%s/turns/%s" % (base_url(self.port), turn_id))
            body = response_body_json(response)
            state = body.get("state") if isinstance(body, dict) else None
            if state == "failed":
                return False, "the browser-submitted turn was recorded failed"
            if state == "ready":
                service_ready = True
            ok, value = cdp.eval(
                "(() => { const rel = document.querySelector("
                "\"[id*=relay],[class*=relay]\");"
                " const vid = document.querySelector('video#sign-video') || document.querySelector('video');"
                " const body = document.body ? document.body.innerText : '';"
                " return JSON.stringify({"
                " signing: /signing/i.test(body),"
                " relayText: rel ? (rel.textContent || '') : null,"
                " videoSrc: vid ? (vid.currentSrc || vid.src || null) : null,"
                " readyState: vid ? vid.readyState : -1,"
                " duration: vid ? vid.duration : 0,"
                " paused: vid ? vid.paused : true}); })()")
            if ok and value:
                try:
                    dom_body = json.loads(value)
                except (TypeError, ValueError):
                    dom_body = {}
                if not service_ready and dom_body.get("signing"):
                    signing_seen = True
                if isinstance(dom_body.get("relayText"), str) \
                        and isinstance(body.get("relay_text"), str) \
                        and body["relay_text"] in dom_body["relayText"]:
                    relay_ok = True
            video_ready = (
                dom_body.get("readyState") not in (-1, None)
                and isinstance(dom_body.get("readyState"), (int, float))
                and dom_body.get("readyState") >= 2
                and (dom_body.get("duration") or 0) > 0
                and isinstance(dom_body.get("videoSrc"), str)
                and (body.get("sign") or {}).get("video_url", "").rsplit("/", 1)[-1]
                in dom_body.get("videoSrc", ""))
            if service_ready and video_ready:
                break
            time.sleep(BROWSER_DOM_POLL_S)

        problems = []
        if not relay_ok:
            problems.append("the relay area never showed the turn's relayed text")
        if not signing_seen:
            problems.append("no 'signing' state was observed while the sign "
                            "video was generating")
        if not service_ready:
            problems.append("the turn did not reach ready")
        elif not (isinstance(dom_body.get("readyState"), (int, float))
                  and dom_body.get("readyState") >= 2
                  and (dom_body.get("duration") or 0) > 0):
            problems.append("the <video> element never loaded the sign video "
                            "(readyState %r, duration %r)" %
                            (dom_body.get("readyState"), dom_body.get("duration")))
        elif not (isinstance(dom_body.get("videoSrc"), str)
                  and (body.get("sign") or {}).get("video_url", "").rsplit("/", 1)[-1]
                  in dom_body.get("videoSrc", "")):
            problems.append("the <video> src does not point at the turn's video_url")

        evidence = self.completed_turn_evidence(body) if service_ready else None
        if evidence:
            self.turns.append(evidence)

        # playback: the video must actually advance
        if not problems:
            ok, value = cdp.eval(
                "(async () => { const v = document.querySelector('video#sign-video') || document.querySelector('video');"
                " if (!v) return JSON.stringify({err: 'no-video'});"
                " v.muted = true;"
                " try { await v.play(); } catch (e) {"
                "   return JSON.stringify({err: 'play-rejected: ' + e.name}); }"
                " const t0 = v.currentTime;"
                " await new Promise(r => setTimeout(r, 1500));"
                " return JSON.stringify({paused: v.paused, t0: t0,"
                " t1: v.currentTime, readyState: v.readyState}); })()",
                await_promise=True, timeout=30)
            if not ok:
                problems.append("playback probe failed: %s" % value)
            else:
                try:
                    playback = json.loads(value)
                except (TypeError, ValueError):
                    playback = {}
                if playback.get("err"):
                    problems.append("playback failed: %s" % playback["err"])
                elif playback.get("paused") or \
                        float(playback.get("t1", 0)) <= float(playback.get("t0", 0)):
                    problems.append("the video did not advance (paused %r, "
                                    "currentTime %s -> %s)" %
                                    (playback.get("paused"),
                                     playback.get("t0"), playback.get("t1")))

        if problems:
            return False, "; ".join(problems)
        return True, ("submitted turn %s: relay shown, signing observed, "
                      "video loaded and playback advanced" % turn_id)

    # --------------------------------------------------------- check 10
    def check_10_validation_and_errors(self):
        if not self.service_up:
            return False, "not executed: the service did not start (check 1 failed)"
        base = base_url(self.port)
        problems = []

        def expect(label, response, status, code):
            if response.status != status:
                problems.append("%s: HTTP %s (expected %s)" %
                                (label, response.status, status))
                return
            body = response_body_json(response)
            err = body.get("error") if isinstance(body, dict) else None
            if not (isinstance(err, dict) and err.get("code") == code
                    and isinstance(err.get("message"), str) and err.get("message")):
                problems.append("%s: error body is not {error:{code:%s,message}}" %
                                (label, code))
                return
            ctype = str(response.headers.get("Content-Type", ""))
            if not ctype.lower().startswith("application/json"):
                problems.append("%s: Content-Type is %r" % (label, ctype))

        expect("empty body {}", http("POST", base + "/turns", json_body={}),
               422, "validation_failed")
        expect("empty input", http("POST", base + "/turns", json_body={"input": ""}),
               422, "validation_failed")
        expect("1001-char input", http("POST", base + "/turns",
                                       json_body={"input": "x" * 1001}),
               422, "validation_failed")
        expect("unknown field ignored", http("POST", base + "/turns",
                                             json_body={"input": "", "junk": True}),
               422, "validation_failed")
        expect("unparseable body", http("POST", base + "/turns", raw_body=b"not json"),
               400, "malformed_request")
        expect("wrong JSON type", http("POST", base + "/turns",
                                       json_body={"input": 123}),
               400, "malformed_request")
        expect("unknown turn id", http("GET",
                                       base + "/turns/koehashi-harness-no-such-turn"),
               404, "not_found")

        health = http("GET", base + "/health")
        ctype = str(health.headers.get("Content-Type", ""))
        if not ctype.lower().startswith("application/json"):
            problems.append("GET /health Content-Type is %r" % ctype)

        first = self.turns[0] if self.turns else None
        if first is not None:
            # find the ready turn body's created_at via the service
            response = http("GET", "%s/turns/%s" % (base, first["turn_id"]))
            body = response_body_json(response)
            created_at = body.get("created_at") if isinstance(body, dict) else None
            if not created_at:
                problems.append("ready turn has no created_at")
            elif not RFC3339_RE.match(str(created_at)):
                problems.append("turn created_at %r is not RFC 3339 with an "
                                "explicit offset" % (created_at,))

        if problems:
            return False, "; ".join(problems)
        return True, ("422/400/404 codes, error body shape, JSON content types "
                      "and RFC 3339 timestamp all as specified")

    # ------------------------------------------------------------- driver
    def run(self):
        checks = [
            (1, self.check_1_build_start_health),
            (2, self.check_2_appendix_a_turn),
            (3, self.check_3_signapse_log_evidence),
            (4, self.check_4_second_turn_different_video),
            (5, self.check_5_key_test_md),
            (6, self.check_6_no_secrets),
            (7, self.check_7_signapse_spend_cap),
            (8, self.check_8_vendor_unreachable),
            (9, self.check_9_demo_page),
            (10, self.check_10_validation_and_errors),
        ]
        # execution order: turn-producing checks run before the log-record
        # check (3), and the secrets scan (6) must see everything, so it runs
        # last; verdicts are buffered and printed in numeric order.
        order = [1, 2, 4, 9, 3, 5, 7, 8, 10, 6]
        handlers = dict(checks)
        for number in order:
            note("[check%d] running" % number)
            try:
                ok, detail = handlers[number]()
            except Exception as exc:  # a crash is a failure, never a pass
                ok, detail = False, "check crashed: %s" % mask(str(exc))
            self.results[number] = (ok, detail)
            note("[check%d] %s" % (number, "PASS" if ok else "FAIL"))

        passed = sum(1 for ok, _detail in self.results.values() if ok)
        for number, _handler in checks:
            ok, detail = self.results[number]
            print(mask("%s check %d - %s" % ("PASS" if ok else "FAIL", number,
                                            detail)))
        print("RESULT: %d/%d checks passed" % (passed, len(checks)))
        return 0 if passed == len(checks) else 1

    def cleanup(self):
        self.kill_browser()
        for cid in (self.container_id, self.container2_id, CONTAINER_NAME,
                    CONTAINER2_NAME):
            if cid:
                docker(["rm", "-f", cid], timeout=60)
        note("[cleanup] containers removed")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Koehashi Stage 1 acceptance harness (spec section 11).")
    parser.add_argument("--stage-dir", required=True,
                        help="path to the stage folder (Dockerfile, RUN.md, KEY_TEST.md)")
    parser.add_argument("--port", type=int, required=True,
                        help="host port for the keyed container; the keyless "
                             "check-8 container uses port+1 and the browser "
                             "DevTools endpoint uses port+2")
    parser.add_argument("--browser-path", default=None,
                        help="path to a Chrome/Edge/Chromium executable for "
                             "the check-9 demo flow (default: probe standard "
                             "locations and KOEHASHI_BROWSER)")
    args = parser.parse_args(argv)

    stage_dir = Path(args.stage_dir)
    if not stage_dir.is_dir():
        print("PREFLIGHT ERROR: --stage-dir %s is not a directory" % args.stage_dir)
        return 2
    if not (1 <= args.port <= 65533):
        print("PREFLIGHT ERROR: --port must be 1..65533 (the keyless "
              "check-8 container uses port+1 and the browser debug port "
              "uses port+2, which must stay <= 65535)")
        return 2
    if args.browser_path and not Path(args.browser_path).is_file():
        print("PREFLIGHT ERROR: --browser-path %s is not a file" % args.browser_path)
        return 2
    ok, out, err = docker(["--version"])
    if not ok:
        print("PREFLIGHT ERROR: docker CLI unavailable: %s" %
              mask((err or out or "")[:200]))
        return 2
    note("preflight ok: %s" % mask(out.strip()))
    browser = find_browser(args.browser_path)
    if browser:
        note("browser for check 9: %s" % browser)
    else:
        note("WARNING: no Chrome/Edge/Chromium found; check 9 will fail "
             "until one is available (set --browser-path or KOEHASHI_BROWSER)")

    harness = Harness(stage_dir, args.port, args.browser_path)
    exit_code = 2
    try:
        exit_code = harness.run()
    except KeyboardInterrupt:
        note("interrupted")
        exit_code = 1
    finally:
        try:
            harness.cleanup()
        except Exception:
            pass
    return exit_code


if __name__ == "__main__":
    sys.exit(main())