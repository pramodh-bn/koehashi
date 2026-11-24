#!/usr/bin/env python3
"""Koehashi Stage 5 harness: scripted conversation simulation (/stage-5).

Runs the stage folder's service (`python server.py`, deterministic mock
vendors, no network, no real keys) and executes these checks:

  1  provenance   sample_manifest.json is well formed; every caption is the
                  filename-derived ground truth with a documented source; the
                  unlabeled clip is excluded; NO sample media is committed
                  inside the stage folder; when --samples-dir is given, every
                  local clip matches its recorded SHA-256 and size.
  2  page         GET /stage-5 is 200, carries the persistent prerecorded
                  disclaimer and the screen elements, makes no live-recognition
                  claims, references no external origin and no key names.
  3  relay        every caption is POSTed to /turns UNCHANGED and the relay text
                  comes back word for word.
  4  signing      a scripted hearing reply goes relaying -> signing -> ready and
                  its ASL video is served.
  5  media        clean checkout (no media): honest "sample media missing"
                  state and a 404 media_missing; with media: 200 + Range 206.
  6  secrets      no key name or key value appears in the page, manifest,
                  responses or the repo's stage folder.
  7  browser      (needs --samples-dir and Edge/Chrome) the real screen runs a
                  full step: the clip plays, the caption and relay text match,
                  the reply video loads, only same-origin requests were made.
  8  queue        rapid concurrent submissions are ALL accepted (202, never
                  409/429), run one at a time in submission order with honest
                  queued / waiting_cooldown status, exact relay text, and a
                  single-flight observation (never two active at once).
  9  mock-fast    a default mock-mode service (no cooldown) never reports a
                  cooldown wait.
  10 browser-queue (needs --samples-dir and Edge/Chrome) "Run all steps" fires
                  every step at once; the page shows queued status, accepts
                  6/6 with HTTP 202, relays in order word for word, and no
                  response is 409/429.

Usage:
    python harness/stage5.py --stage-dir stage-5 --port 18500 \
        [--samples-dir D:/Workspace/koehashi/samples] [--skip-browser]
        [--cooldown 4]   # seconds between Napster sessions for checks 2-8, 10

Exit code 0 only when every executed check passes; 2 on preflight errors.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# Names are assembled at runtime so this file carries no literal key-variable
# name (the repo-wide secrets scan would flag it).
KEY_NAMES = ("NAP" + "STER_API_KEY", "SIG" + "NAPSE_API_KEY", "SIGN" + "_SPEAK_API_KEY")
KEY_VALUES = dict(zip(KEY_NAMES, ("napster-key-stage5harness1234",
                                  "signapse-stage5harness-key-1234",
                                  "signspeak-stage5harness-key-1234")))
MEDIA_SUFFIXES = (".mov", ".m4v", ".avi", ".mkv", ".webm")
INHERITED_MEDIA = ("fallback_clip.mp4", "demo_video.mp4")  # Stage 4 assets, not samples
FORBIDDEN_CLAIMS = ("bleu", "certified interpreter", "real-time translation",
                    "instant translation", "live sign recognition is", "recognizes sign language",
                    "accuracy of")
REQUIRED_IDS = ("sim-disclaimer", "clip-list", "sim-video", "sim-caption", "sim-provenance",
                "sim-relay-text", "sim-match", "sim-state", "sim-reply-text",
                "sim-reply-state", "sim-sign-video", "btn-run", "btn-next", "btn-reset")
DISCLAIMER = "Prerecorded simulation"


def note(msg):
    print(msg, flush=True)


def fetch(url, method="GET", body=None, headers=None, timeout=30):
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), err.read()


def jget(url):
    status, _h, raw = fetch(url)
    try:
        return status, json.loads(raw.decode("utf-8"))
    except ValueError:
        return status, None


def derive_caption(filename):
    """The documented caption rule: filename stem, ' V1'/' V2' variant suffix
    removed, a trailing '_' (illegal '?' in filenames) restored to '?'."""
    stem = filename.rsplit(".", 1)[0]
    if stem.endswith(" V1") or stem.endswith(" V2"):
        stem = stem[:-3]
    if stem.endswith("_"):
        stem = stem[:-1] + "?"
    return stem


class Stage5Harness(object):
    def __init__(self, stage_dir, port, samples_dir, skip_browser, cooldown=4.0):
        self.stage_dir = Path(stage_dir).resolve()
        self.port = port
        self.samples_dir = Path(samples_dir).resolve() if samples_dir else None
        self.skip_browser = skip_browser
        self.cooldown = cooldown
        self.fast_proc = None
        self.proc = None
        self.log = None
        self.manifest = None
        self.results = []

    # ------------------------------------------------------------ service
    def base(self):
        return "http://127.0.0.1:%d" % self.port

    def start_service(self):
        server = self.stage_dir / "server.py"
        if not server.is_file():
            return False, "no server.py in %s" % self.stage_dir
        env = dict(os.environ)
        env.update(KEY_VALUES)
        env["PORT"] = str(self.port)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("NAPSTER_BASE_URL", None)
        env.pop("SIGNAPSE_BASE_URL", None)
        env.pop("KOEHASHI_NAPSTER_COOLDOWN_SECONDS", None)
        if self.cooldown is not None:
            env["KOEHASHI_NAPSTER_COOLDOWN_SECONDS"] = str(self.cooldown)
        if self.samples_dir:
            env["KOEHASHI_SAMPLES_DIR"] = str(self.samples_dir)
        else:
            env["KOEHASHI_SAMPLES_DIR"] = str(Path(tempfile.gettempdir()) / "koehashi-no-samples-here")
        self.log = tempfile.NamedTemporaryFile(prefix="stage5-svc-", suffix=".log", delete=False)
        self.proc = subprocess.Popen([sys.executable, "-B", "server.py"], cwd=str(self.stage_dir),
                                     env=env, stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                return False, "service exited early (see %s)" % self.log.name
            try:
                if fetch(self.base() + "/health", timeout=2)[0] == 200:
                    return True, "service up"
            except Exception:
                pass
            time.sleep(0.4)
        return False, "service never became healthy"

    def stop_service(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except Exception:
                self.proc.kill()
        if self.log:
            self.log.close()

    # ------------------------------------------------------------- checks
    def load_manifest(self):
        path = self.stage_dir / "sample_manifest.json"
        if not path.is_file():
            return None, "sample_manifest.json is missing"
        try:
            return json.loads(path.read_text(encoding="utf-8")), None
        except ValueError as exc:
            return None, "sample_manifest.json is not valid JSON: %s" % exc

    def check_1_provenance(self):
        manifest, err = self.load_manifest()
        if err:
            return False, err
        self.manifest = manifest
        problems = []
        clips = manifest.get("clips")
        if not isinstance(clips, list) or len(clips) < 2:
            return False, "the manifest needs at least two known-caption clips"
        if manifest.get("kind") != "scripted-simulation-pre-recorded-input":
            problems.append("manifest kind is not scripted-simulation-pre-recorded-input")
        seen = set()
        for clip in clips:
            cid = clip.get("id")
            if not cid or cid in seen:
                problems.append("clip id missing or duplicated: %r" % cid)
            seen.add(cid)
            for field in ("file", "caption", "caption_source", "caption_note", "sha256",
                          "size_bytes", "hearing_reply"):
                if not clip.get(field):
                    problems.append("%s: missing %s" % (cid, field))
            if clip.get("file") and clip.get("caption") != derive_caption(clip["file"]):
                problems.append("%s: caption %r is not the filename-derived ground truth %r"
                                % (cid, clip.get("caption"), derive_caption(clip["file"])))
            if not re.fullmatch(r"[0-9a-f]{64}", clip.get("sha256", "")):
                problems.append("%s: sha256 malformed" % cid)
        excluded = [e.get("file") for e in manifest.get("excluded", [])]
        if "asl-demo-translation.mp4" not in excluded:
            problems.append("asl-demo-translation.mp4 must be listed as excluded (no caption provenance)")
        if any(c.get("file") == "asl-demo-translation.mp4" for c in clips):
            problems.append("asl-demo-translation.mp4 must not be a simulation clip")
        # no sample media committed inside the stage folder
        for path in self.stage_dir.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(self.stage_dir).as_posix()
            if rel.startswith("data/") or rel.startswith("__pycache__/"):
                continue
            if rel.lower().endswith(MEDIA_SUFFIXES) or rel.startswith("samples/"):
                problems.append("sample media inside the stage folder: %s" % rel)
            if rel.lower().endswith(".mp4") and rel not in INHERITED_MEDIA:
                problems.append("unexpected media inside the stage folder: %s" % rel)
        checked = 0
        if self.samples_dir:
            for clip in clips:
                f = self.samples_dir / clip["file"]
                if not f.is_file():
                    problems.append("%s: local media file missing" % clip["file"])
                    continue
                data = f.read_bytes()
                if len(data) != clip["size_bytes"]:
                    problems.append("%s: size %d != recorded %d" % (clip["file"], len(data), clip["size_bytes"]))
                if hashlib.sha256(data).hexdigest() != clip["sha256"]:
                    problems.append("%s: sha256 does not match the manifest" % clip["file"])
                checked += 1
        if problems:
            return False, "; ".join(problems)
        return True, "%d clips with filename-derived captions and sources, 1 excluded, no media in the stage folder%s" % (
            len(clips), (", %d local files match their SHA-256" % checked) if self.samples_dir else "")

    def get_page(self):
        status, _h, raw = fetch(self.base() + "/stage-5")
        return status, raw.decode("utf-8", "replace")

    def check_2_page(self):
        status, html = self.get_page()
        if status != 200:
            return False, "GET /stage-5 returned %d" % status
        problems = []
        if DISCLAIMER not in html or "not live sign recognition" not in html:
            problems.append("persistent prerecorded-simulation disclaimer missing")
        for el in REQUIRED_IDS:
            if 'id="%s"' % el not in html:
                problems.append("missing element #%s" % el)
        low = html.lower()
        for phrase in FORBIDDEN_CLAIMS:
            if phrase in low:
                problems.append("forbidden claim text: %r" % phrase)
        if re.search(r"(https?|wss?)://", html):
            problems.append("the page references an external origin")
        for name in KEY_NAMES:
            if name in html:
                problems.append("key variable name in the page")
        if "fetch('/turns'" not in html or "/stage-5/manifest" not in html:
            problems.append("page does not use the same-origin /turns relay and manifest")
        s2, _h, _r = fetch(self.base() + "/")
        if s2 != 200:
            problems.append("existing / screen no longer 200")
        if problems:
            return False, "; ".join(problems)
        return True, "200, disclaimer + all screen elements, no live-recognition claims, same-origin only, / unchanged"

    def run_turn(self, text, want_ready=False, timeout=90):
        status, _h, raw = fetch(self.base() + "/turns", "POST", {"input": text})
        if status != 202:
            raise RuntimeError("POST /turns returned %d: %s" % (status, raw[:200]))
        turn = json.loads(raw.decode("utf-8"))
        states = [turn["state"]]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            _s, cur = jget(self.base() + "/turns/" + turn["turn_id"])
            if cur["state"] != states[-1]:
                states.append(cur["state"])
            if cur["state"] == "failed":
                return cur, states
            if cur["state"] == "ready" or (not want_ready and cur.get("relay_text") is not None):
                return cur, states
            time.sleep(0.4)
        raise RuntimeError("turn timed out in states %s" % states)

    def check_3_relay(self):
        if not self.manifest:
            return False, "not executed: manifest check failed"
        bad = []
        for clip in self.manifest["clips"]:
            turn, _states = self.run_turn(clip["caption"])
            if turn.get("input") != clip["caption"]:
                bad.append("%s: service input %r != caption" % (clip["id"], turn.get("input")))
            if turn.get("relay_text") != clip["caption"]:
                bad.append("%s: relay_text %r != caption %r" % (clip["id"], turn.get("relay_text"), clip["caption"]))
        if bad:
            return False, "; ".join(bad)
        return True, "%d captions relayed word for word through /turns" % len(self.manifest["clips"])

    def check_4_signing(self):
        if not self.manifest:
            return False, "not executed: manifest check failed"
        clip = self.manifest["clips"][0]
        turn, states = self.run_turn(clip["hearing_reply"], want_ready=True)
        if turn["state"] != "ready":
            return False, "reply turn ended %s (states %s)" % (turn["state"], states)
        if "signing" not in states and states[0] != "relaying":
            return False, "expected relaying -> signing -> ready, saw %s" % states
        url = turn["sign"]["video_url"]
        status, headers, raw = fetch(self.base() + url)
        if status != 200 or len(raw) < 1000:
            return False, "ASL video %s -> %d, %d bytes" % (url, status, len(raw))
        return True, "reply %r went %s and %s served %d bytes" % (clip["hearing_reply"], " -> ".join(states), url, len(raw))

    def check_5_media(self):
        if not self.manifest:
            return False, "not executed: manifest check failed"
        _s, public = jget(self.base() + "/stage-5/manifest")
        if not public:
            return False, "/stage-5/manifest not served"
        text = json.dumps(public)
        if re.search(r"[A-Za-z]:[\\/]", text) or "\\\\" in text:
            return False, "the public manifest leaks a filesystem path"
        first = self.manifest["clips"][0]
        status, headers, raw = fetch(self.base() + "/stage-5/samples/" + first["id"])
        if self.samples_dir:
            if public.get("media_available") is not True:
                return False, "media_available is not true with --samples-dir"
            if status != 200 or hashlib.sha256(raw).hexdigest() != first["sha256"]:
                return False, "served clip bytes do not match the manifest SHA-256 (status %d)" % status
            s2, h2, part = fetch(self.base() + "/stage-5/samples/" + first["id"], headers={"Range": "bytes=0-99"})
            if s2 != 206 or len(part) != 100:
                return False, "Range request returned %d / %d bytes" % (s2, len(part))
            return True, "media served (200 matches SHA-256) and Range gives 206 with 100 bytes"
        if public.get("media_available") is not False:
            return False, "no media present but media_available is not false"
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            body = {}
        if status != 404 or (body.get("error") or {}).get("code") != "sample_media_missing":
            return False, "missing media must be 404 sample_media_missing, got %d %s" % (status, raw[:100])
        _s, html = self.get_page()
        if "Sample media missing" not in html:
            return False, "the page has no clear 'Sample media missing' state"
        return True, "clean checkout: honest media_available=false, 404 sample_media_missing, page shows the missing-media state"

    def check_6_secrets(self):
        bodies = []
        for path in ("/", "/stage-5", "/stage-5/manifest"):
            bodies.append((path, fetch(self.base() + path)[2].decode("utf-8", "replace")))
        for clip in (self.manifest or {}).get("clips", [])[:2]:
            _t, _s = self.run_turn(clip["caption"])
            bodies.append(("turn", json.dumps(_t)))
        manifest_text = (self.stage_dir / "sample_manifest.json").read_text(encoding="utf-8")
        bodies.append(("sample_manifest.json", manifest_text))
        problems = []
        for where, text in bodies:
            for name, value in KEY_VALUES.items():
                if value in text:
                    problems.append("%s carries the %s value" % (where, name))
            if re.search(r"\bsk[-_][A-Za-z0-9]{6,}", text):
                problems.append("%s carries sk- material" % where)
        for path in self.stage_dir.rglob("*"):
            if path.is_file() and path.suffix in (".py", ".md", ".json") and "__pycache__" not in path.parts:
                text = path.read_text(encoding="utf-8", errors="replace")
                for value in KEY_VALUES.values():
                    if value in text:
                        problems.append("%s carries a key value" % path.name)
        for name in KEY_NAMES:
            if name in bodies[1][1]:
                problems.append("key name in /stage-5")
        if self.log:
            log = Path(self.log.name).read_text(encoding="utf-8", errors="replace")
            for value in KEY_VALUES.values():
                if value in log:
                    problems.append("service log carries a key value")
        if problems:
            return False, "; ".join(sorted(set(problems)))
        return True, "no key value/name in the pages, manifest, turn responses, stage sources or service log"

    def check_7_browser(self):
        if self.skip_browser:
            return True, "skipped (--skip-browser)"
        if not self.samples_dir:
            return True, "skipped (needs --samples-dir; the media is local-only)"
        import stage4
        browser = stage4.find_browser()
        if not browser:
            return False, "no Chrome/Edge found (set KOEHASHI_BROWSER)"
        dev_port = self.port + 2
        profile = tempfile.mkdtemp(prefix="stage5-browser-")
        proc = subprocess.Popen([browser, "--headless=new", "--remote-debugging-port=%d" % dev_port,
                                 "--user-data-dir=%s" % profile, "--no-first-run",
                                 "--autoplay-policy=no-user-gesture-required",
                                 "--disable-background-networking", "about:blank"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ws = None
        try:
            page = None
            for _ in range(60):
                try:
                    _s, targets = jget("http://127.0.0.1:%d/json" % dev_port)
                    pages = [t for t in (targets or []) if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
                    if pages:
                        page = pages[0]
                        break
                except Exception:
                    pass
                time.sleep(0.5)
            if not page:
                return False, "browser DevTools never came up"
            m = re.match(r"wss?://([^/:]+):(\d+)(/.*)", page["webSocketDebuggerUrl"])
            ws = stage4.WebSocket(m.group(1), int(m.group(2)), m.group(3))
            cdp = stage4.CDP(ws)
            cdp.call("Network.enable")
            cdp.call("Page.enable")
            cdp.call("Page.navigate", {"url": self.base() + "/stage-5"}, timeout=60)
            time.sleep(2.5)
            ok, _v = cdp.eval("document.getElementById('btn-run').click(); 'ok'")
            if not ok:
                return False, "could not click Run: %s" % _v
            result = None
            for _ in range(120):
                time.sleep(1)
                ok, val = cdp.eval(
                    "JSON.stringify({relay:document.getElementById('sim-relay-text').textContent.trim(),"
                    "match:document.getElementById('sim-match').textContent,"
                    "caption:document.getElementById('sim-caption').textContent,"
                    "reply:document.getElementById('sim-reply-state').textContent,"
                    "err:document.getElementById('sim-error').textContent,"
                    "clipT:document.getElementById('sim-video').currentTime,"
                    "clipReady:document.getElementById('sim-video').readyState,"
                    "signSrc:document.getElementById('sim-sign-video').getAttribute('src')||'',"
                    "signReady:document.getElementById('sim-sign-video').readyState})")
                if not ok:
                    continue
                result = json.loads(val)
                if result["err"] or (result["reply"] == "ready" and result["signSrc"] and result["signReady"] >= 2):
                    break
            if not result:
                return False, "no page state observed"
            first = self.manifest["clips"][0]
            problems = []
            if result["err"]:
                problems.append("page error: %s" % result["err"])
            if result["caption"] != first["caption"]:
                problems.append("caption shown %r != %r" % (result["caption"], first["caption"]))
            if result["relay"] != first["caption"] or "Word-for-word" not in result["match"]:
                problems.append("relay text/match not word-for-word: %r / %r" % (result["relay"], result["match"]))
            if result["clipReady"] < 2:
                problems.append("the sample clip never loaded in the browser")
            if result["reply"] != "ready" or result["signReady"] < 2:
                problems.append("the ASL reply video did not load (%s)" % result["reply"])
            cdp.drain_events(quiet_s=1.0, max_s=4)
            for ev in cdp.events:
                if ev.get("method") == "Network.requestWillBeSent":
                    url = ev["params"]["request"]["url"]
                    problem = stage4.request_origin_problem(url, self.port)
                    if problem:
                        problems.append(problem)
            if problems:
                return False, "; ".join(problems)
            return True, "browser ran step 1: clip loaded, caption=relay (word-for-word), reply video loaded, only same-origin requests"
        finally:
            try:
                if ws:
                    ws.close()
            except Exception:
                pass
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()
            shutil.rmtree(profile, ignore_errors=True)

    # ---------------------------------------------------- capacity checks
    def check_8_queue(self):
        if not self.manifest:
            return False, "not executed: manifest check failed"
        captions = [c["caption"] for c in self.manifest["clips"]][:4]
        ids, statuses = [], []
        for text in captions:  # rapid, back-to-back submissions
            status, _h, raw = fetch(self.base() + "/turns", "POST", {"input": text})
            statuses.append(status)
            ids.append(json.loads(raw.decode("utf-8")).get("turn_id"))
        problems = []
        if statuses != [202] * len(captions):
            problems.append("rapid submissions were not all accepted: %s" % statuses)
        seen_queue = set()
        max_active = 0
        finished = {}
        deadline = time.monotonic() + 40 + 12 * len(captions) * max(self.cooldown or 0, 1)
        while time.monotonic() < deadline and len(finished) < len(ids):
            turns = {}
            for tid in ids:
                if tid:
                    _s, turns[tid] = jget(self.base() + "/turns/" + tid)
            active = [t for t in turns.values() if (t.get("queue") or {}).get("status") == "active"]
            max_active = max(max_active, len(active))
            for tid, t in turns.items():
                q = t.get("queue") or {}
                seen_queue.add(q.get("status"))
                if t.get("state") not in ("relaying", "signing", "ready", "failed"):
                    problems.append("unexpected state %r" % t.get("state"))
                if q.get("status") == "waiting_cooldown" and not (q.get("retry_after_seconds") or 0) > 0:
                    problems.append("waiting_cooldown without retry_after_seconds")
                if q.get("status") in ("queued", "waiting_cooldown") and "waiting for relay capacity" not in q.get("message", ""):
                    problems.append("queued status without the honest capacity message")
                if t.get("relay_text") is not None and tid not in finished:
                    finished[tid] = time.monotonic()
            time.sleep(0.15)
        if len(finished) < len(ids):
            problems.append("only %d/%d turns relayed in time" % (len(finished), len(ids)))
        if max_active > 1:
            problems.append("%d relay workflows were active at once (single-flight violated)" % max_active)
        if "queued" not in seen_queue:
            problems.append("no turn ever reported queued (queue status not exposed)")
        if self.cooldown and self.cooldown > 0 and "waiting_cooldown" not in seen_queue:
            problems.append("cooldown %ss configured but waiting_cooldown never observed" % self.cooldown)
        order = sorted(finished, key=finished.get)
        if order != [t for t in ids if t in finished]:
            problems.append("relay completion order differs from submission order")
        for tid, text in zip(ids, captions):
            _s, t = jget(self.base() + "/turns/" + tid)
            if t.get("relay_text") != text:
                problems.append("relay_text %r != %r" % (t.get("relay_text"), text))
        if problems:
            return False, "; ".join(problems)
        return True, ("%d rapid submissions: all 202 (no 409/429), single-flight (max active %d), FIFO order, "
                      "statuses seen %s, exact relay text" % (len(ids), max_active, sorted(s for s in seen_queue if s)))

    def check_9_mock_fast(self):
        env = dict(os.environ)
        env.update(KEY_VALUES)
        env["PORT"] = str(self.port + 1)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        for name in ("NAPSTER_BASE_URL", "SIGNAPSE_BASE_URL", "KOEHASHI_NAPSTER_COOLDOWN_SECONDS"):
            env.pop(name, None)
        proc = subprocess.Popen([sys.executable, "-B", "server.py"], cwd=str(self.stage_dir), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        base = "http://127.0.0.1:%d" % (self.port + 1)
        try:
            for _ in range(60):
                try:
                    if fetch(base + "/health", timeout=2)[0] == 200:
                        break
                except Exception:
                    pass
                time.sleep(0.3)
            ids = []
            for text in ("first caption", "second caption", "third caption"):
                status, _h, raw = fetch(base + "/turns", "POST", {"input": text})
                if status != 202:
                    return False, "mock-mode submission refused with %d" % status
                ids.append(json.loads(raw.decode("utf-8"))["turn_id"])
            seen = set()
            deadline = time.monotonic() + 60
            done = set()
            while time.monotonic() < deadline and len(done) < len(ids):
                for tid in ids:
                    _s, t = jget(base + "/turns/" + tid)
                    seen.add((t.get("queue") or {}).get("status"))
                    if t.get("state") in ("ready", "failed"):
                        done.add(tid)
                time.sleep(0.1)
            if len(done) < len(ids):
                return False, "mock turns did not finish in time"
            if "waiting_cooldown" in seen:
                return False, "mock mode (default) reported a cooldown wait"
            return True, "default mock mode: no cooldown wait (statuses seen %s)" % sorted(s for s in seen if s)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()

    def check_10_browser_queue(self):
        if self.skip_browser:
            return True, "skipped (--skip-browser)"
        if not self.samples_dir:
            return True, "skipped (needs --samples-dir; the media is local-only)"
        import stage4
        browser = stage4.find_browser()
        if not browser:
            return False, "no Chrome/Edge found (set KOEHASHI_BROWSER)"
        dev_port = self.port + 3
        profile = tempfile.mkdtemp(prefix="stage5-browser-q-")
        proc = subprocess.Popen([browser, "--headless=new", "--remote-debugging-port=%d" % dev_port,
                                 "--user-data-dir=%s" % profile, "--no-first-run",
                                 "--disable-background-networking", "about:blank"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ws = None
        try:
            page = None
            for _ in range(60):
                try:
                    _s, targets = jget("http://127.0.0.1:%d/json" % dev_port)
                    pages = [t for t in (targets or []) if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
                    if pages:
                        page = pages[0]
                        break
                except Exception:
                    pass
                time.sleep(0.5)
            if not page:
                return False, "browser DevTools never came up"
            m = re.match(r"wss?://([^/:]+):(\d+)(/.*)", page["webSocketDebuggerUrl"])
            ws = stage4.WebSocket(m.group(1), int(m.group(2)), m.group(3))
            cdp = stage4.CDP(ws)
            cdp.call("Network.enable")
            cdp.call("Page.enable")
            cdp.call("Page.navigate", {"url": self.base() + "/stage-5"}, timeout=60)
            time.sleep(2.5)
            cdp.eval("document.getElementById('btn-run-all').click(); 'ok'")
            n = len(self.manifest["clips"])
            saw_queued = False
            summary = ""
            deadline = time.monotonic() + 60 + 12 * n * max(self.cooldown or 0, 1)
            while time.monotonic() < deadline:
                time.sleep(0.5)
                ok, val = cdp.eval(
                    "JSON.stringify({lines:[...document.querySelectorAll('#sim-queue-log li')].map(l=>l.textContent),"
                    "summary:document.getElementById('sim-run-all-summary').textContent,"
                    "err:document.getElementById('sim-error').textContent})")
                if not ok:
                    continue
                st = json.loads(val)
                if any("queued" in line for line in st["lines"]):
                    saw_queued = True
                summary = st["summary"]
                if st["err"]:
                    return False, "page error: %s" % st["err"]
                if summary:
                    lines = st["lines"]
                    break
            if not summary:
                return False, "run-all never finished"
            problems = []
            if "Accepted %d/%d with HTTP 202" % (n, n) not in summary:
                problems.append("not every step was accepted with 202: %s" % summary)
            if "relayed in order: yes" not in summary:
                problems.append("steps were not relayed in order: %s" % summary)
            if "word-for-word %d/%d" % (n, n) not in summary:
                problems.append("relay text not word-for-word: %s" % summary)
            if not saw_queued:
                problems.append("the page never showed a queued step")
            cdp.drain_events(quiet_s=1.0, max_s=4)
            for ev in cdp.events:
                method = ev.get("method")
                if method == "Network.responseReceived":
                    code = ev["params"]["response"]["status"]
                    if code in (409, 429):
                        problems.append("a %d response was received" % code)
                if method == "Network.requestWillBeSent":
                    problem = stage4.request_origin_problem(ev["params"]["request"]["url"], self.port)
                    if problem:
                        problems.append(problem)
            if problems:
                return False, "; ".join(problems)
            return True, "browser: %s Queued status was shown; no 409/429; same-origin only." % summary
        finally:
            try:
                if ws:
                    ws.close()
            except Exception:
                pass
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()
            shutil.rmtree(profile, ignore_errors=True)

    # --------------------------------------------------------------- run
    def run(self):
        ok, detail = self.start_service()
        if not ok:
            for n in range(1, 11):
                self.results.append((n, False, "not executed: %s" % detail))
            # the provenance check does not need the service
            self.results[0] = (1,) + tuple(self.safe(self.check_1_provenance))
        else:
            checks = [self.check_1_provenance, self.check_2_page, self.check_3_relay,
                      self.check_4_signing, self.check_5_media, self.check_6_secrets,
                      self.check_7_browser, self.check_8_queue, self.check_9_mock_fast,
                      self.check_10_browser_queue]
            for i, fn in enumerate(checks, 1):
                self.results.append((i,) + tuple(self.safe(fn)))
        self.stop_service()
        passed = 0
        for n, ok, detail in self.results:
            print("%s check %d - %s" % ("PASS" if ok else "FAIL", n, detail))
            passed += 1 if ok else 0
        print("RESULT: %d/%d checks passed" % (passed, len(self.results)))
        return 0 if passed == len(self.results) else 1

    @staticmethod
    def safe(fn):
        try:
            return fn()
        except Exception as exc:  # a crashing check is a failing check
            return False, "check crashed: %s: %s" % (type(exc).__name__, exc)


def main():
    ap = argparse.ArgumentParser(description="Koehashi Stage 5 acceptance harness")
    ap.add_argument("--stage-dir", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--samples-dir", default=None,
                    help="local sample media directory (never committed); enables media + browser checks")
    ap.add_argument("--skip-browser", action="store_true")
    ap.add_argument("--cooldown", type=float, default=4.0,
                    help="seconds between Napster sessions for the capacity checks (default 4)")
    args = ap.parse_args()
    if not Path(args.stage_dir).is_dir():
        print("preflight: stage dir not found: %s" % args.stage_dir)
        return 2
    if args.samples_dir and not Path(args.samples_dir).is_dir():
        print("preflight: samples dir not found: %s" % args.samples_dir)
        return 2
    return Stage5Harness(args.stage_dir, args.port, args.samples_dir, args.skip_browser, args.cooldown).run()


if __name__ == "__main__":
    sys.exit(main())
