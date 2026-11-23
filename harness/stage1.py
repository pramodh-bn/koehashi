#!/usr/bin/env python3
"""Koehashi Stage 1 acceptance harness (spec: koehashi-spec/stage-1/stage-1.md, section 11).

Executed checks (one PASS/FAIL line each, printed in order at the end):

  1  docker build + start per RUN.md + GET /health 200 within 60 s
  2  Appendix A turn reaches ready; relay_text is the input word for word;
     sign.video_url serves a playable mp4 (real video bytes)
  3  service log holds the Signapse record for the turn: request text equal to
     the turn's relay_text, a video reference, billed seconds
  4  a second turn with different text produces different video bytes
  5  KEY_TEST.md exists in the stage dir in the section 8 format,
     minutes_spent <= 30
  6  no secrets: the stage repo, docker logs, HTTP responses and the client
     page contain no NAPSTER_API_KEY / SIGNAPSE_API_KEY / SIGN_SPEAK_API_KEY
     outside the documented allowance, no `sk-` key material, no live values
  7  total Signapse spend from the turns' cost records <= $5 ($2.00 / minute)
  8  vendor unreachable (container started WITHOUT keys): the turn is recorded
     failed and /health still returns 200
  9  GET / page has an input control, a relayed-text element, a "signing"
     state marker and a <video> element, and carries no key material
 10  validation and error contract: 422 validation_failed (empty input,
     1001-char input, missing input, unknown fields ignored), 400
     malformed_request (unparseable body, wrong JSON type), 404 not_found,
     error body shape {error:{code,message}}, JSON content type on JSON
     responses, RFC 3339 timestamp with explicit offset on a ready turn

Exit code: 0 only if every check passes, 1 if any check fails, 2 on preflight
error (missing docker CLI or stage dir). No behavioural check passes by
reading the implementation's code or by judgement: every one is executed over
HTTP or over docker. Check 6 is an executed content scan (grep), which is the
one check the spec defines as a search.

Contracts this harness imposes on the stage folder (documented so the stage
implementation can target them):

* RUN.md must contain plain `docker build` and `docker run` command lines (the
  spec's single-container contract: the image runs with `-e PORT=<port>` and a
  port mapping). Compose-style or script-only RUN.md fails check 1.
  The harness executes the RUN.md lines itself, with these mechanical
  adaptations, all logged to stderr:
    - only lines whose command starts with `docker` are executed (after
      stripping `$ `/`> ` prompts and joining `\\` continuations;
      `#`-comment lines are never executed),
    - the build line runs with the stage dir as working directory; a `-t` tag
      is added if RUN.md does not give one (so RUN.md's build must tag the
      image its run command uses),
    - the run line runs detached (`-d` added if missing), with a fixed
      `--name` (any RUN.md name is replaced), the host side of the first
      `-p HOST:CONTAINER` mapping rewritten to `--port`, `-e PORT` added if
      missing, `-e VAR=$VAR` / `${VAR}` forms rewritten to plain `-e VAR`,
      and the vendor keys present in the harness environment passed as plain
      `-e NAME` (docker reads the values from the harness environment; values
      are never written into a command line and are masked in all output),
    - the second container for check 8 is started by the harness from the
      same image with `-e PORT` and a mapping on `--port + 1` and NO vendor
      key environment variables.
* Log evidence contract (checks 3 and 6): the service's turn log is read from
  `docker logs` output, plus, for every line in RUN.md of the form
  `Log file: /container/path`, from `docker exec cat <path>`. For each turn
  the log must contain a line (or JSON record) carrying the turn_id together
  with the exact Signapse request text (the turn's relay_text), a reference
  to the stored video (the served video_url or its basename), and the billed
  seconds for that turn (matching the turn's cost.signapse_seconds).
* Demo page contract (check 9): the relayed-text element must be identifiable
  by an id or class containing "relay"; the signing state must appear as the
  literal word "signing" somewhere in the page; the input control must be an
  <input> or <textarea> element; playback must be a <video> element.
* Video contract (checks 2 and 4): video_url must be a service-relative path
  starting with "/", the fetch must not redirect, Content-Type must start
  with "video/", the body must carry an mp4 `ftyp` signature in its first 64
  bytes and be at least 10 000 bytes long.
* Relay contract (checks 2 and 4): relay_text must equal the input word for
  word. Equality is token equality after splitting on whitespace, stripping
  surrounding punctuation and lower-casing; adding, dropping or changing a
  word fails.
* Cost contract (checks 2, 7): turn creation returns 202 with state
  "relaying" and zeroed cost; a ready turn reports cost.napster_minutes > 0
  and cost.signapse_seconds > 0. Check 7 sums cost.signapse_seconds over
  every turn listed by GET /turns (paginated, section 4 shape) at $2.00 per
  minute and requires the total to stay within $5.00.

Secrets scan scope and allowance (check 6) - strict, and the whole allowance
is listed here:

* Scanned: every text file under the repository root (found via
  `git -C <stage-dir> rev-parse --show-toplevel`, falling back to the stage
  dir) and under the stage dir, plus `docker logs` of both containers, plus
  every HTTP response the harness exchanges (status line, headers, body;
  binary bodies are skipped), plus the demo page source. Binary files
  (non-UTF-8, or with a known binary extension) and files over 5 MB are
  skipped, as are these directories: `.git`, `harness` (this tool contains
  the patterns it searches for), `koehashi-spec` and `agents` (frozen
  project documents that quote the rule and name the variables),
  `node_modules`, `__pycache__`, `.venv`, `venv`.
* Key material matching `sk-` followed by 8+ key characters fails anywhere,
  with no allowance (the 8-character tail avoids false positives such as a
  CSS `mask-` class while still catching real key prefixes).
* A live key value (any of the three vendor keys, when present in the
  harness environment) anywhere in the scanned text fails, with no
  allowance.
* The environment variable NAMES may appear ONLY:
    - in RUN.md (any line),
    - in `.env.example` / `.env.template` / `.env.sample` as `NAME=` with an
      empty value,
    - in server-side files, on a line that reads the environment (contains
      one of: environ, getenv, process.env, ${, --env, -e , env_file,
      environment, or the word env - which covers Dockerfile `ENV` lines) or
      on a comment line.
  Client-side files (extension .html, .htm, .css, .vue, .svelte, or any file
  under static/, public/, client/, assets/, www/, web/, dist/, templates/)
  get NO allowance, and neither do markdown files (other than RUN.md), logs,
  HTTP responses, or the demo page.

The harness never prints a secret: any known key value is masked with *** in
every line it prints, and -e assignments are masked in echoed commands.

Usage:
    python harness/stage1.py --stage-dir <stage-folder> --port <host-port>

Requires: python 3.8+ (stdlib only), the docker CLI. The keyed container is
reached on --port; the keyless check-8 container uses --port + 1. Vendor keys
are taken from the harness environment (NAPSTER_API_KEY, SIGNAPSE_API_KEY)
and are only forwarded to the keyed container.
"""

import argparse
import json
import os
import re
import string
import subprocess
import sys
import time
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError, URLError

# ---------------------------------------------------------------- constants

APPENDIX_A_INPUT = "Hi Maya, are you free for lunch on Saturday?"
TURN2_INPUT = "The train leaves at six in the morning."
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

CONTAINER_NAME = "koehashi-harness-s1"
CONTAINER2_NAME = "koehashi-harness-s1b"
DEFAULT_IMAGE_TAG = "koehashi-harness-stage1"

EXCLUDED_DIRS = {
    ".git", "harness", "koehashi-spec", "agents", "node_modules",
    "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache",
    ".idea", ".vscode",
}
BINARY_EXTS = {
    ".mp4", ".mov", ".avi", ".webm", ".png", ".jpg", ".jpeg", ".gif", ".ico",
    ".zip", ".gz", ".tar", ".7z", ".pdf", ".woff", ".woff2", ".ttf", ".otf",
    ".pyc", ".pyo", ".exe", ".dll", ".so", ".dylib", ".db", ".sqlite",
    ".class", ".jar",
}
CLIENT_DIRS = {"static", "public", "client", "assets", "www", "web", "dist", "templates"}
CLIENT_EXTS = {".html", ".htm", ".css", ".vue", ".svelte"}

# `sk-` followed by at least 8 key characters: real key material, not a
# CSS class like `mask-`.
SK_TOKEN_RE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}")

ENV_READ_TOKENS = re.compile(
    r"environ|getenv|process\.env|\$\{|--env|(?<![A-Za-z0-9])-e\s|env_file|"
    r"environment|\benv\b",
    re.IGNORECASE,
)

RFC3339_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$"
)

# ---------------------------------------------------------------- io helpers


def note(msg):
    """Progress notes go to stderr; stdout carries only check verdicts."""
    print(msg, file=sys.stderr)


def mask(text):
    """Replace any live key value (and -e assignments) so nothing leaks."""
    for name in KEY_NAMES:
        value = os.environ.get(name, "")
        if value and len(value) >= 8:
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


def number_renderings(value):
    """Text renderings of a numeric cost value a log may use."""
    out = []
    try:
        f = float(value)
    except (TypeError, ValueError):
        return out
    if f == int(f):
        out.append(str(int(f)))
        out.append("%.1f" % f)
    out.append("%g" % f)
    out.append(str(f))
    return out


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
    ok, out, err = docker(["logs", container_id], timeout=120)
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
    """Detach, fix the container name, rewrite the host port, ensure -e PORT,
    normalise `-e VAR=$VAR` forms, and append the vendor keys found in the
    harness environment as plain `-e NAME` (docker inherits the values)."""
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
    if not replaced_name:
        final_tokens.append("--name")
        final_tokens.append(CONTAINER_NAME)
    run_cmd = " ".join(final_tokens)

    # vendor keys from the harness environment, as plain -e NAME
    for name in KEY_NAMES:
        if os.environ.get(name):
            run_cmd += " -e " + name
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


# --------------------------------------------------------------- the harness


class Harness(object):
    def __init__(self, stage_dir, port):
        self.stage_dir = Path(stage_dir).resolve()
        self.port = port
        self.image_tag = None
        self.container_port = None
        self.container_id = None
        self.container2_id = None
        self.service_up = False
        self.page_html = None
        self.page_ok = False
        self.turn1 = None
        self.turn2 = None
        self.results = {}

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
        self.turn1 = {
            "turn_id": turn_id,
            "relay_text": relay_text,
            "video_url": sign.get("video_url"),
            "video_bytes": video,
            "signapse_seconds": signapse_seconds,
            "created_at": body.get("created_at"),
        }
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
                ok, out, err = docker(["exec", self.container_id, "cat", path])
                if ok:
                    text_parts.append(out)
        return "\n".join(text_parts)

    def check_3_signapse_log_evidence(self):
        if not self.turn1:
            return False, "not executed: no Appendix A turn evidence (check 2 failed)"
        log_text = self.service_log_text()
        if not log_text.strip():
            return False, "service log is empty (docker logs and RUN.md Log file: paths)"
        turn_id = self.turn1["turn_id"]
        lines = [line for line in log_text.splitlines() if turn_id in line]
        if not lines:
            return False, "no log line carries turn id %s" % turn_id
        problems = []
        if not any(self.turn1["relay_text"] in line for line in lines):
            problems.append("no turn log line holds the exact relay_text")
        video_url = self.turn1["video_url"] or ""
        basename = video_url.rsplit("/", 1)[-1] if video_url else ""
        has_video_ref = any(
            (video_url and video_url in line) or (basename and basename in line)
            for line in lines)
        if not has_video_ref:
            problems.append("no turn log line holds a video reference")
        renderings = number_renderings(self.turn1["signapse_seconds"])
        has_seconds = any(
            re.search(r"(?<![\d.])%s(?![\d.])" % re.escape(r), line)
            for line in lines for r in renderings)
        if not has_seconds:
            problems.append("no turn log line holds the billed seconds (%g)" %
                            self.turn1["signapse_seconds"])
        if problems:
            return False, "; ".join(problems)
        return True, "log holds Signapse request text, video ref and billed seconds"

    # ---------------------------------------------------------- check 4
    def check_4_second_turn_different_video(self):
        if not self.service_up:
            return False, "not executed: the service did not start (check 1 failed)"
        if not self.turn1:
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
        if video == self.turn1["video_bytes"]:
            return False, "the two turns served identical video bytes"
        self.turn2 = {"turn_id": turn_id, "video_bytes": video}
        return True, "second turn served different video bytes (%d vs %d)" % (
            len(video), len(self.turn1["video_bytes"]))

    # ---------------------------------------------------------- check 5
    def check_5_key_test_md(self):
        path = self.stage_dir / "KEY_TEST.md"
        if not path.is_file():
            return False, "no KEY_TEST.md in the stage dir"
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            return False, "KEY_TEST.md unreadable: %s" % exc
        if not re.search(r"^#\s*Sign-Speak key test\s*[—–-]+\s*\S+", text, re.M):
            return False, "KEY_TEST.md lacks the '# Sign-Speak key test — <date>' header"
        expected = [
            (r"^-\s*key_obtained:\s*(yes|no)\s*$", "key_obtained"),
            (r"^-\s*text_returned:\s*(yes|no)\s*$", "text_returned"),
            (r"^-\s*text_correct:\s*(yes|no|not_applicable)\s*$", "text_correct"),
            (r'^-\s*text_returned_was:\s*"(.*)"\s*$', "text_returned_was"),
            (r"^-\s*minutes_spent:\s*([0-9]+(?:\.[0-9]+)?)\s*$", "minutes_spent"),
            (r"^-\s*verdict:\s*(pass|fail)\s*$", "verdict"),
        ]
        missing = [name for pattern, name in expected
                   if not re.search(pattern, text, re.M)]
        if missing:
            return False, "KEY_TEST.md fields missing or invalid: %s" % ", ".join(missing)
        minutes = float(re.search(r"^-\s*minutes_spent:\s*([0-9]+(?:\.[0-9]+)?)\s*$",
                                  text, re.M).group(1))
        if minutes > 30:
            return False, "minutes_spent is %g (> 30)" % minutes
        return True, "KEY_TEST.md present in section 8 format (minutes %g)" % minutes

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

    def text_files(self, root):
        """Yield (relative posix path, Path, text) for every scannable file."""
        root = Path(root)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
            for filename in filenames:
                path = Path(dirpath) / filename
                if path.suffix.lower() in BINARY_EXTS:
                    continue
                try:
                    if path.stat().st_size > 5 * 1024 * 1024:
                        continue
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError, ValueError):
                    continue
                try:
                    relative = path.relative_to(root).as_posix()
                except ValueError:
                    relative = str(path)
                yield relative, path, text

    def scan_line(self, where, line, findings, live_values):
        if SK_TOKEN_RE.search(line):
            findings.append("%s: 'sk-' key material" % where)
        for name, value in live_values:
            if value in line:
                findings.append("%s: live key value (%s)" % (where, name))
        return findings

    def check_6_no_secrets(self):
        findings = []
        roots = []
        repo = self.repo_root()
        if repo not in roots:
            roots.append(repo)
        if self.stage_dir not in roots:
            roots.append(self.stage_dir)

        live_values = [(name, os.environ[name]) for name in KEY_NAMES
                       if os.environ.get(name) and len(os.environ[name]) >= 8]

        seen = set()
        for root in roots:
            for relative, path, text in self.text_files(root):
                real = str(path.resolve())
                if real in seen:
                    continue
                seen.add(real)
                for lineno, line in enumerate(text.splitlines(), 1):
                    where = "%s:%d" % (relative, lineno)
                    self.scan_line(where, line, findings, live_values)
                    for name in KEY_NAMES:
                        if name in line:
                            allowed, why = self.name_allowed(relative, path, line)
                            if not allowed:
                                findings.append(
                                    "%s: key var name outside allowance (%s)" %
                                    (where, why))

        if self.container_id:
            log_text = docker_logs_text(self.container_id)
            for lineno, line in enumerate(log_text.splitlines(), 1):
                where = "docker-logs:%d" % lineno
                self.scan_line(where, line, findings, live_values)
                for name in KEY_NAMES:
                    if name in line:
                        findings.append("%s: key var name in service log" % where)
        if self.container2_id:
            log_text = docker_logs_text(self.container2_id)
            for lineno, line in enumerate(log_text.splitlines(), 1):
                where = "docker-logs-keyless:%d" % lineno
                self.scan_line(where, line, findings, live_values)
                for name in KEY_NAMES:
                    if name in line:
                        findings.append("%s: key var name in service log" % where)

        for method, url, response in RECORD:
            label = "response %s %s" % (method, url)
            lines = header_text(response).splitlines()
            if not response.binary:
                lines += response.text().splitlines()
            for lineno, line in enumerate(lines, 1):
                where = "%s:%d" % (label, lineno)
                self.scan_line(where, line, findings, live_values)
                for name in KEY_NAMES:
                    if name in line:
                        findings.append("%s: key var name in response" % where)

        if self.page_html:
            for lineno, line in enumerate(self.page_html.splitlines(), 1):
                where = "demo-page:%d" % lineno
                self.scan_line(where, line, findings, live_values)
                for name in KEY_NAMES:
                    if name in line:
                        findings.append("%s: key var name in client page" % where)

        if findings:
            shown = mask("\n".join("  - %s" % f for f in findings[:12]))
            more = "" if len(findings) <= 12 else \
                "\n  - (and %d more)" % (len(findings) - 12)
            return False, "secret material found:\n%s%s" % (shown, more)
        return True, "no key material in repo, logs, responses or client page"

    @staticmethod
    def name_allowed(relative, path, line):
        """Documented allowance for the env var NAMES (see module docstring)."""
        if relative == "RUN.md" or path.name.lower() == "run.md":
            return True, "RUN.md"
        if path.name.lower() in (".env.example", ".env.template", ".env.sample"):
            for name in KEY_NAMES:
                if re.match(r"^%s\s*=\s*(#.*)?$" % re.escape(name), line.strip()):
                    return True, "env template"
        if path.suffix.lower() == ".md":
            return False, "markdown"
        parts = [p.lower() for p in relative.split("/") if p]
        if any(part in CLIENT_DIRS for part in parts[:-1]) \
                or path.suffix.lower() in CLIENT_EXTS:
            return False, "client-side"
        if line.lstrip().startswith(("#", "//", "*", "/*")):
            return True, "server comment"
        if ENV_READ_TOKENS.search(line):
            return True, "env-reading line"
        return False, "no allowance"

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
                for field in ("turn_id", "state", "input", "relay_text",
                              "sign", "cost", "created_at"):
                    if field not in turn:
                        problems.append("turn %r lacks field %s" %
                                        (turn.get("turn_id"), field))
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
            return False, "the turn SUCCEEDED without vendor keys (keys leaked " \
                          "or vendor free)"
        if state != "failed":
            return False, "turn never reached failed (state %r)" % (state,)
        response = http("GET", base_url(port2) + "/health")
        if response.status != 200:
            return False, "after the vendor failure /health returned HTTP %s" % \
                response.status
        return True, "keyless container: turn failed, /health still 200"

    # ---------------------------------------------------------- check 9
    def check_9_demo_page(self):
        if not self.service_up:
            return False, "not executed: the service did not start (check 1 failed)"
        if not self.page_ok or not self.page_html:
            return False, "GET / did not return the demo page"
        html = self.page_html
        lowered = html.lower()
        problems = []
        if not re.search(r"<(input|textarea)\b", html, re.I):
            problems.append("no <input>/<textarea> control for the message")
        if not re.search(r"(?:id|class)\s*=\s*[\"'][^\"']*relay", html, re.I):
            problems.append("no element with id/class containing 'relay' for the "
                            "relayed text")
        if "signing" not in lowered:
            problems.append("no 'signing' state marker")
        if not re.search(r"<video\b", html, re.I):
            problems.append("no <video> element")
        if SK_TOKEN_RE.search(html):
            problems.append("'sk-' key material appears in the page source")
        for name in KEY_NAMES:
            if name in html:
                problems.append("key var name %s appears in the page source" % name)
                break
        for name in KEY_NAMES:
            value = os.environ.get(name, "")
            if value and value in html:
                problems.append("a live key value appears in the page source")
                break
        if problems:
            return False, "; ".join(problems)
        return True, "page has input, relay area, signing state and video; no key"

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

        if self.turn1 is not None:
            created_at = self.turn1.get("created_at")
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
        # dependency order: check 6 must scan everything, so it runs last;
        # verdicts are buffered and printed in numeric order.
        order = [1, 2, 3, 4, 5, 7, 8, 9, 10, 6]
        handlers = dict(checks)
        for number in order:
            note("[check%d] running" % number)
            try:
                ok, detail = handlers[number]()
            except Exception as exc:  # a crash is a failure, never a pass
                ok, detail = False, "check crashed: %s" % mask(str(exc))
            self.results[number] = (ok, detail)
            note("[check%d] %s" % (number, "PASS" if ok else "FAIL"))

        passed = sum(1 for ok, _ in self.results.values() if ok)
        for number, _handler in checks:
            ok, detail = self.results[number]
            print(mask("%s check %d - %s" % ("PASS" if ok else "FAIL", number,
                                            detail)))
        print("RESULT: %d/%d checks passed" % (passed, len(checks)))
        return 0 if passed == len(checks) else 1

    def cleanup(self):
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
                             "check-8 container uses port+1")
    args = parser.parse_args(argv)

    stage_dir = Path(args.stage_dir)
    if not stage_dir.is_dir():
        print("PREFLIGHT ERROR: --stage-dir %s is not a directory" % args.stage_dir)
        return 2
    if not (1 <= args.port <= 65534):
        print("PREFLIGHT ERROR: --port must be 1..65534")
        return 2
    ok, out, err = docker(["--version"])
    if not ok:
        print("PREFLIGHT ERROR: docker CLI unavailable: %s" %
              mask((err or out or "")[:200]))
        return 2
    note("preflight ok: %s" % mask(out.strip()))

    harness = Harness(stage_dir, args.port)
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
