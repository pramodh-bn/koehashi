#!/usr/bin/env python3
"""Koehashi Stage 6 browser harness: live signing with Sign-Speak IRIS 5.

Offline. Runs the real page in headless Edge/Chrome with a fake camera. In the
mock checks a second WebRTC peer in the page plays Sign-Speak. In the live-path
checks a local HTTP stub plays its API, so the page's live code runs against
real cross-origin requests. No key on this computer is read.

    python harness/stage6.py [--only NAME] [--jobs 5]

Each check has its own server, free port and tab, and they run in parallel.
Exit code 0 only when every check passes; 2 when there is no browser.
"""

import argparse
import concurrent.futures
import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import stage4  # noqa: E402  (browser finder and DevTools client)
import test_stage6 as kit  # noqa: E402  (server and vendor stub)

# Runs before the page's own code: records what the page asks of the browser.
# The camera is a canvas, because the browser's own fake camera sometimes fails
# or hangs when it is reopened quickly. browser_camera uses the browser's one.
PROBE = """
window.probe = {camera: 0, constraints: [], spoken: [], sent: [], tracks: [], fetches: [], peers: []};
const drawnCamera = () => {
  const canvas = Object.assign(document.createElement('canvas'), {width: 320, height: 240});
  const draw = canvas.getContext('2d'); let n = 0;
  const stream = canvas.captureStream(15);
  const timer = setInterval(() => {
    draw.fillStyle = `hsl(${n += 7}, 80%, 50%)`; draw.fillRect(0, 0, 320, 240);
    if (stream.getTracks().every((t) => t.readyState === 'ended')) clearInterval(timer);
  }, 66);
  return stream;
};
const md = navigator.mediaDevices, gum = md.getUserMedia.bind(md);
md.getUserMedia = async (c) => {
  probe.camera += 1; probe.constraints.push(c);
  if (window.denyCamera) throw new DOMException('no', 'NotAllowedError');
  if (window.cameraFailures > 0) { window.cameraFailures -= 1; throw new DOMException('no', 'NotFoundError'); }
  if (window.hangCamera) await new Promise((r) => { window.releaseCamera = r; });
  const s = window.browserCamera ? await gum(c) : drawnCamera(); probe.tracks.push(...s.getTracks()); return s;
};
const f = window.fetch.bind(window);
window.fetch = (u, i) => { probe.fetches.push([(i && i.method) || 'GET', String(u)]); return f(u, i); };
const chan = RTCDataChannel.prototype, rawSend = chan.send;
chan.send = function (data) {
  if (this.label === 'sign-speak-events') probe.sent.push(JSON.parse(data).type);
  return rawSend.call(this, data);
};
const PC = window.RTCPeerConnection;
window.RTCPeerConnection = class extends PC { constructor(...a) { super(...a); probe.peers.push(this); } };
speechSynthesis.speak = (u) => { probe.spoken.push(u.text); setTimeout(() => u.onend && u.onend(), 20); };
"""


class CheckFailed(Exception):
    pass


def expect(condition, message):
    if not condition:
        raise CheckFailed(message)


class Page:
    def __init__(self, dev_port, url, port, deny_camera=False):
        self.port = port
        req = urllib.request.Request("http://127.0.0.1:%d/json/new?about:blank" % dev_port, method="PUT")
        with urllib.request.urlopen(req, timeout=20) as res:
            target = json.loads(res.read())
        m = re.match(r"ws://([^/:]+):(\d+)(/.*)", target["webSocketDebuggerUrl"])
        self.ws = stage4.WebSocket(m.group(1), int(m.group(2)), m.group(3))
        self.cdp = stage4.CDP(self.ws)
        for method in ("Page.enable", "Runtime.enable", "Network.enable"):
            self.cdp.call(method)
        self.cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        self.cdp.call("Page.addScriptToEvaluateOnNewDocument",
                      {"source": PROBE + ("window.denyCamera = true;" if deny_camera else "")})
        sent = self.cdp.call("Page.navigate", {"url": url})
        problem = (sent.get("result") or sent).get("errorText")
        expect(not problem, "the browser could not open %s: %s" % (url, problem))
        self.until("document.readyState === 'complete' && !/Checking/.test("
                   "document.getElementById('mode-banner').textContent)", "the page did not load")

    def js(self, expression):
        ok, value = self.cdp.eval(expression, await_promise=True)
        expect(ok, "%s -> %s" % (expression[:80], value))
        return value

    def until(self, condition, message, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ok, value = self.cdp.eval("!!(%s)" % condition)
            if ok and value:
                return
            time.sleep(0.05)
        _ok, seen = self.cdp.eval("['status', 'error'].map((id) => (document.getElementById(id) || {}).textContent)"
                                  ".join(' | ') + ' at ' + location.href + ' ' + document.readyState")
        raise CheckFailed("%s (page shows: %s)" % (message, seen))

    def text(self, element):
        return self.js("document.getElementById(%s).textContent" % json.dumps(element))

    def click(self, element):
        self.js("document.getElementById(%s).click()" % json.dumps(element))

    def disabled(self, element):
        return self.js("document.getElementById(%s).disabled" % json.dumps(element))

    def visible(self, element):
        return self.js("!!document.getElementById(%s).offsetParent" % json.dumps(element))

    def set_text(self, element, value):
        self.js("(() => {const e = document.getElementById(%s); e.value = %s;"
                "e.dispatchEvent(new Event('input', {bubbles: true}));})()" % (json.dumps(element), json.dumps(value)))

    def key(self, name, code, text=None):
        for kind in ("keyDown", "keyUp"):
            params = {"type": kind, "key": name, "code": name, "windowsVirtualKeyCode": code}
            if text and kind == "keyDown":
                params["text"] = text
            self.cdp.call("Input.dispatchKeyEvent", params)

    def emit(self, *events):
        for event in events:
            self.js("koehashiMock.emit(%s)" % json.dumps(event))

    def received(self, kind):
        return self.js("koehashiMock.received.filter(e => e.type === %s).length" % json.dumps(kind))

    # ---- shared steps, with the mock under manual control
    def connect(self, admit=True):
        self.js("koehashiMock.auto = false")
        self.click("btn-connect")
        self.until("koehashiMock.channelState() === 'open'", "the data channel did not open")
        if admit:
            self.emit({"type": "session.admitted"})
            self.until("!document.getElementById('btn-start').disabled", "not ready after admission")

    def sign(self, text, item="item_1", **extra):
        starts = self.received("slr.start")
        if not self.disabled("btn-start"):
            self.click("btn-start")
            starts += 1
        self.until("koehashiMock.received.filter(e => e.type === 'slr.start').length === %d" % starts, "no slr.start")
        self.emit({"type": "slr.started"})
        self.until("!document.getElementById('btn-stop').disabled", "Stop is not available while signing")
        self.click("btn-stop")
        self.emit({"type": "slr.stopped"},
                  dict({"type": "slr.transcript.done", "item_id": item, "model": "iris.5.glance",
                        "text": text, "segments": [{"id": "s", "start": 0, "end": 1, "text": text}]}, **extra))
        self.until("document.getElementById('review').offsetParent", "no review after the final text")

    def requests(self):
        self.cdp.drain_events(quiet_s=0.6, max_s=3)
        return [e["params"]["request"] for e in self.cdp.events if e.get("method") == "Network.requestWillBeSent"]

    def close(self):
        try:
            self.cdp.call("Page.close", timeout=5)
        except Exception:
            pass
        self.ws.close()


class Bench:
    """What one check may use. Everything it opened is closed afterwards."""

    def __init__(self, dev_port):
        self.dev_port = dev_port
        self.cleanup = []
        self.apps = []

    def app(self, environ=None):
        app = kit.App(environ or {})
        self.cleanup.append(app.close)
        self.apps.append(app)
        return app

    def page(self, app, **kwargs):
        page = Page(self.dev_port, "http://localhost:%d/" % app.port, app.port, **kwargs)
        self.cleanup.append(page.close)
        return page

    def mock(self, **kwargs):
        return self.page(self.app(), **kwargs)

    def close(self):
        for fn in reversed(self.cleanup):
            try:
                fn()
            except Exception:
                pass


# ------------------------------------------------------------ mock checks

def check_nothing_before_consent(b):
    page = b.mock()
    time.sleep(1)
    state = page.js("({camera: probe.camera, peers: probe.peers.length, posts: probe.fetches.filter(f => f[0] !== 'GET')})")
    expect(state == {"camera": 0, "peers": 0, "posts": []}, "activity before any click: %s" % state)
    expect(page.visible("consent"), "the notice is not visible before the camera starts")
    expect("MOCK MODE" in page.text("mode-banner") and "not live" in page.text("mode-banner"), "mock mode is not labelled")
    return "no camera, connection or session before the click; notice and mock label shown"


def check_one_session_correct_offer(b):
    page = b.mock()
    page.js("koehashiMock.auto = false; for (let i = 0; i < 4; i++) document.getElementById('btn-connect').click()")
    page.until("koehashiMock.channelState() === 'open'", "the data channel did not open")
    seen = page.js("({camera: probe.tracks.length, constraints: probe.constraints, offers: koehashiMock.offers,"
                   "requests: koehashiMock.requests, mints: probe.fetches.filter(f => f[0] === 'POST').length})")
    expect((seen["camera"], seen["mints"], len(seen["offers"])) == (1, 1, 1), "not exactly one of each: %s" % seen)
    expect(seen["constraints"][0]["audio"] is False, "the microphone was requested")
    media = re.findall(r"^m=(\w+)", seen["offers"][0], re.M)
    expect(media[:2] == ["audio", "video"] and "application" in media, "media order is %s" % media)
    expect("a=candidate" in seen["offers"][0], "the offer has no network candidates")
    expect(seen["requests"][0]["authorization"].startswith("Bearer s8k_cs_"), "the call did not use the client secret")
    return "4 fast clicks: 1 camera, 1 session, 1 call; audio before video; no microphone"


def check_waiting_room(b):
    page = b.mock()
    page.connect(admit=False)
    page.emit({"type": "session.waiting", "queue_position": 2})
    page.until("/place in line: 2/.test(document.getElementById('status').textContent)", "queue position not shown")
    expect(page.disabled("btn-start"), "signing can start while waiting")
    page.emit({"type": "session.admitted"})
    page.until("!document.getElementById('btn-start').disabled", "not ready after admission")
    expect(page.received("slr.start") == 0, "recognition started by itself")
    return "position 2 shown, signing blocked until admitted"


def check_only_recognized_text(b):
    page = b.mock()
    page.connect()
    page.click("btn-start")
    page.emit({"type": "slr.started"}, {"type": "slr.transcript.delta", "item_id": "i", "text": "PROVISIONAL A"})
    page.until("document.getElementById('interim').textContent === 'PROVISIONAL A'", "interim text not shown")
    expect("may change" in page.text("interim-box"), "interim text is not marked as provisional")
    expect(not page.visible("review"), "interim text can be approved")
    page.click("btn-stop")
    page.until("/final text/.test(document.getElementById('status').textContent)", "no waiting-for-result state")
    page.emit({"type": "slr.stopped"}, {"type": "slr.transcript.done", "item_id": "i", "model": "iris.5.glance",
                                        "text": "ZZ-FAKE-IRIS-ONLY 42", "segments": [], "confidence": 0.65})
    page.until("document.getElementById('review').offsetParent", "no review")
    expect(page.text("review-raw") == "ZZ-FAKE-IRIS-ONLY 42", "shown text is not the recognized text")
    meta = page.text("review-meta")
    expect("Relative score: 0.65" in meta and "iris.5.glance" in meta and "%" not in meta, "score label: %s" % meta)
    page.click("btn-discard")
    page.sign("NO SCORE", item="i2")
    expect("score" not in page.text("review-meta").lower(), "a score was shown although none was sent")
    return "interim marked provisional; final text exact; score relative, and absent when not sent"


def check_approval_gate(b):
    page = b.mock()
    page.connect()
    page.sign("RAW IRIS TEXT")
    expect(page.js("probe.spoken") == [], "text was spoken before approval")
    expect(page.text("approved-latest") == "Nothing yet.", "text reached the hearing person before approval")
    page.set_text("review-draft", "   ")
    expect(page.disabled("btn-approve"), "blank text can be approved")
    page.set_text("review-draft", "Corrected by the signer")
    page.click("btn-approve")
    page.until("document.getElementById('approved-latest').textContent === 'Corrected by the signer'", "approved text not shown")
    expect(page.js("probe.spoken") == ["Corrected by the signer"], "spoken: %s" % page.js("probe.spoken"))
    page.sign("SECOND RAW", item="item_2")
    page.click("btn-again")
    page.until("koehashiMock.received.filter(e => e.type === 'slr.start').length === 3", "Sign again did not restart")
    page.sign("THIRD RAW", item="item_3")
    record = json.loads(page.text("session-record"))
    expect([(r["status"], r["recognized"], r["approved"]) for r in record] ==
           [("approved", "RAW IRIS TEXT", "Corrected by the signer"), ("discarded", "SECOND RAW", None)],
           "record: %s" % record)
    expect(page.js("probe.spoken").count("SECOND RAW") == 0, "discarded text was spoken")
    return "only approved text spoken; raw and corrected kept; sign again keeps the earlier record"


def check_end_session(b):
    page = b.mock()
    page.connect()
    page.click("btn-hangup")
    page.until("koehashiMock.requests.some(r => r.method === 'DELETE')", "no hang-up request")
    page.until("document.getElementById('status').textContent === 'Not connected.'", "not idle after ending")
    seen = page.js("({url: koehashiMock.requests.at(-1).url, tracks: probe.tracks.map(t => t.readyState),"
                   "pc: probe.peers[0].signalingState, video: document.getElementById('self-view').srcObject})")
    expect(seen["url"].endswith("/v1/realtime/calls/call_mock"), "hang-up went to %s" % seen["url"])
    expect(seen["tracks"] == ["ended"] and seen["pc"] == "closed" and seen["video"] is None, "left open: %s" % seen)
    page.until("!document.getElementById('btn-connect').disabled", "cannot start again")
    page.click("btn-connect")
    page.until("koehashiMock.offers.length === 2", "a second session did not open")
    return "call deleted, camera off, connection closed, and a new session can start"


def check_fatal_errors(b):
    page = b.mock()
    for i, (code, reason) in enumerate([("waiting_timeout", "waiting_timeout"), ("quota_exceeded", "quota_exceeded"),
                                        ("internal_error", "worker_error"), ("session_expired", "expired")], 1):
        page.connect()
        page.emit({"type": "error", "fatal": True, "error": {"type": "t", "code": code, "message": "VENDOR"}})
        page.until("!document.getElementById('error').hidden", "no error shown for %s" % code)
        expect(code in page.text("error"), "error shown: %s" % page.text("error"))
        page.until("!document.getElementById('btn-connect').disabled", "cannot retry after %s" % reason)
        expect(page.js("probe.tracks.every(t => t.readyState === 'ended')"), "camera still on after %s" % code)
        expect(page.js("probe.peers.length") == 2 * i, "a session reopened by itself")
    page.connect()
    page.emit({"type": "session.ended", "reason": "worker_error"})
    page.until("/worker_error/.test(document.getElementById('error').textContent)", "session.ended alone not reported")
    expect(page.text("session-record") == "[]", "text was invented")
    expect(page.js("document.getElementById('fallback-link').href").endswith("/stage-5"), "no fallback link")
    return "4 fatal errors and a bare session.ended: clear message, camera off, no retry loop, no text"


def check_recoverable_error(b):
    page = b.mock()
    page.connect()
    page.click("btn-start")
    page.emit({"type": "error", "error": {"code": "invalid_event", "message": "x"}})
    page.until("!document.getElementById('btn-start').disabled", "stuck after a non-fatal error")
    expect(not page.disabled("btn-hangup"), "the session was closed by a non-fatal error")
    page.sign("AFTER ERROR")
    expect(not page.visible("error"), "the old error is still shown")
    return "a non-fatal error keeps the session usable"


def check_camera_refused(b):
    page = b.mock(deny_camera=True)
    page.click("btn-connect")
    page.until("/camera_blocked/.test(document.getElementById('error').textContent)", "refusal not explained")
    expect(page.js("probe.fetches.filter(f => f[0] === 'POST').length") == 0, "a session was opened without a camera")
    expect(not page.disabled("btn-connect"), "cannot try again")
    return "refusing the camera opens no session and can be retried"


def check_camera_briefly_missing(b):
    page = b.mock()
    page.js("window.cameraFailures = 2")
    page.connect()
    expect(page.js("probe.camera") >= 3, "the camera was not tried again")
    other = b.mock()
    other.js("window.cameraFailures = 99")
    other.click("btn-connect")
    other.until("/camera_missing/.test(document.getElementById('error').textContent)", "a missing camera is not reported")
    expect(other.js("probe.camera") == 4, "camera attempts: %s" % other.js("probe.camera"))
    expect(other.js("probe.fetches.filter(f => f[0] === 'POST').length") == 0, "a session was opened without a camera")
    return "a briefly missing camera is tried again; a missing one is reported after 4 attempts, no session opened"


def check_camera_never_answers(b):
    page = b.mock()
    page.js("window.hangCamera = true")
    page.click("btn-connect")
    page.until("window.releaseCamera && !document.getElementById('btn-hangup').disabled", "cannot end while the camera opens")
    page.click("btn-hangup")
    page.until("document.getElementById('status').textContent === 'Not connected.'", "stuck while the camera opens")
    page.js("window.releaseCamera()")
    page.until("probe.tracks.length === 1 && probe.tracks[0].readyState === 'ended'", "a late camera stayed on")
    expect(page.js("probe.fetches.filter(f => f[0] === 'POST').length") == 0, "a session was opened after ending")
    return "End session works while the camera is stuck, and a late camera is turned off"


def check_camera_lost(b):
    page = b.mock()
    page.connect()
    page.click("btn-start")
    page.js("probe.tracks[0].dispatchEvent(new Event('ended'))")
    page.until("/camera_lost/.test(document.getElementById('error').textContent)", "a dead camera is not reported")
    page.until("koehashiMock.requests.some(r => r.method === 'DELETE')", "the session stays open without a camera")
    page.until("!document.getElementById('btn-connect').disabled", "cannot start again")
    return "losing the camera ends the session with a clear message"


def check_browser_camera(b):
    page = b.mock()
    page.js("window.browserCamera = true")
    for attempt in range(1, 6):  # the browser's fake camera sometimes dies by itself
        page.js("koehashiMock.auto = false; probe.tracks.length = 0; probe.peers.length = 0")
        page.click("btn-connect")
        page.until("koehashiMock.channelState() === 'open' && probe.tracks.length || "
                   "!document.getElementById('error').hidden", "no connection and no error")
        problem = page.text("error")
        stats = {} if problem else video_reaches_peer(page)
        if stats.get("decoded"):
            break
        problem = problem or page.text("error")
        expect("(camera_" in problem, "no video and no camera error: %s" % stats)
        page.until("!document.getElementById('btn-connect').disabled", "cannot start again")
    expect(stats.get("decoded"), "no video in %d attempts, last: %s" % (attempt, problem))
    page.click("btn-hangup")
    page.until("probe.tracks.every(t => t.readyState === 'ended')", "the camera stayed on")
    return "the browser's own camera: frames received by the other side, camera off at the end (attempt %d)" % attempt


def video_reaches_peer(page):
    deadline, stats = time.monotonic() + 15, {}
    while not (stats.get("decoded") or stats.get("track") == "ended") and time.monotonic() < deadline:
        time.sleep(0.3)
        stats = page.js("""(async () => {
          const out = {track: probe.tracks[0].readyState, muted: probe.tracks[0].muted};
          const read = async (peer, type) => [...(await peer.getStats()).values()]
            .find((x) => x.type === type && x.kind === 'video') || {};
          out.captured = (await read(probe.peers[0], 'media-source')).frames;
          out.sent = (await read(probe.peers[0], 'outbound-rtp')).framesSent;
          out.decoded = (await read(probe.peers[1], 'inbound-rtp')).framesDecoded;
          return out;
        })()""")
    return stats


def check_unattended_mock(b):
    page = b.mock()
    page.click("btn-connect")
    page.until("!document.getElementById('btn-start').disabled", "the mock did not admit the session")
    page.click("btn-start")
    page.until("!document.getElementById('btn-stop').disabled", "the mock did not start")
    page.click("btn-stop")
    page.until("document.getElementById('review').offsetParent", "the mock returned no text")
    expect(page.text("review-raw").startswith("[MOCK]"), "mock text is not marked")
    page.click("btn-approve")
    page.until("probe.spoken.length === 1 && probe.spoken[0].startsWith('[MOCK]')", "approved mock text was not spoken")
    record = json.loads(page.text("session-record"))[0]
    expect(record["mock"] is True and record["ms_from_stop_to_final_text"] >= 0, "record: %s" % record)
    return "the mock demo runs by itself and its text is marked [MOCK]"


def check_second_tab(b):
    app = b.app()
    first, second = b.page(app), b.page(app)
    first.connect()
    second.click("btn-connect")
    second.until("/already_open/.test(document.getElementById('error').textContent)", "second tab was not stopped")
    expect(second.js("probe.camera") == 0, "the second tab opened the camera")
    return "a second tab cannot open another session"


def check_reply_and_usage(b):
    page = b.page(b.app({"KOEHASHI_AVATAR": "off"}))
    page.connect()
    page.emit({"type": "usage.update", "usage": {"input_seconds": 3.333}})
    page.until("document.getElementById('usage').textContent === '3.333'", "usage not shown")
    page.set_text("reply-text", "<b>See you at noon</b>")
    page.click("btn-reply")
    page.until("document.getElementById('reply-latest').textContent === '<b>See you at noon</b>'", "reply not shown")
    expect("avatar is turned off" in page.text("avatar-state"), "the text fallback is not labelled")
    expect(not page.visible("avatar-box") and not page.visible("btn-avatar-stop"), "avatar shown although it is off")
    expect(page.js("koehashiMock.received.length") == 0 and page.js("probe.spoken") == [], "the reply was sent elsewhere")
    return "with the avatar off, the reply reaches the Deaf person as labelled text only; usage shown"


def reply(page, text):
    page.set_text("reply-text", text)
    page.click("btn-reply")


def avatar_says(page, words):
    page.until("document.getElementById('avatar-state').textContent.includes(%s)" % json.dumps(words),
               "avatar status is not '%s' but '%s'" % (words, page.text("avatar-state")))


def avatar_events(page, count):
    """slg events the other side received, once `count` have arrived."""
    page.until("koehashiMock.received.filter(e => e.type.startsWith('slg.')).length >= %d" % count,
               "fewer than %d avatar events" % count)
    return page.js("koehashiMock.received.filter(e => e.type.startsWith('slg.'))")


def check_avatar_signs_reply(b):
    page = b.mock()
    reply(page, "Too early")
    page.connect(admit=False)
    reply(page, "Still waiting")
    page.emit({"type": "session.admitted"})
    page.until("!document.getElementById('btn-start').disabled", "not ready")
    time.sleep(0.3)
    expect(page.received("slg.render") == 0, "a reply from before the session was ready went to the avatar")
    page.until("document.getElementById('avatar-view').videoWidth > 0", "the avatar picture does not arrive")
    expect(page.visible("avatar-box") and page.text("avatar-label").startswith("MOCK avatar"), "mock avatar not labelled")
    avatar_says(page, "ready")
    page.sign("DEAF PERSON TEXT")
    page.click("btn-approve")
    reply(page, "   ")
    reply(page, "  See you at noon. Bring tea.  ")
    events = avatar_events(page, 1)
    expect([(e["type"], e["text"], sorted(e)) for e in events] ==
           [("slg.render", "See you at noon. Bring tea.", ["event_id", "text", "type"])], "sent: %s" % events)
    expect(page.text("reply-latest") == "See you at noon. Bring tea.", "the reply text is not shown")
    avatar_says(page, "not started yet")
    page.emit({"type": "slg.render.started", "item_id": "a", "text": "See you at noon."})
    avatar_says(page, "is signing: “See you at noon.”")
    page.emit({"type": "slg.render.started", "item_id": "b", "text": "Bring tea."},
              {"type": "slg.render.done", "item_id": "a", "status": "completed"})
    avatar_says(page, "is signing: “Bring tea.”")
    page.emit({"type": "slg.render.done", "item_id": "b", "status": "completed"})
    avatar_says(page, "finished signing: “Bring tea.”")
    expect(page.js("document.getElementById('avatar-state').getAttribute('aria-live')") == "polite", "status not announced")
    return "only the hearing reply is signed, once, whole, and only in a ready session; status follows each sentence"


def check_avatar_stop_and_replace(b):
    page = b.mock()
    page.connect()
    expect(page.disabled("btn-avatar-stop") and page.disabled("btn-avatar-again"), "controls on before any reply")
    reply(page, "First")
    page.emit({"type": "slg.render.started", "item_id": "a", "text": "First"})
    avatar_says(page, "signing")
    reply(page, "Second")
    events = avatar_events(page, 3)
    expect([(e["type"], e.get("text")) for e in events] ==
           [("slg.render", "First"), ("slg.cancel", None), ("slg.render", "Second")], "sent: %s" % events)
    page.emit({"type": "slg.render.done", "item_id": "a", "status": "canceled"}, {"type": "slg.canceled"},
              {"type": "slg.render.started", "item_id": "b", "text": "Second"})
    avatar_says(page, "is signing: “Second”")
    page.click("btn-avatar-stop")
    avatar_says(page, "Stopping")
    page.emit({"type": "slg.render.done", "item_id": "b", "status": "canceled"}, {"type": "slg.canceled"})
    avatar_says(page, "was stopped")
    expect(page.text("reply-latest") == "Second" and "First" in page.text("history"), "reply text was lost")
    page.click("btn-avatar-again")
    expect(avatar_events(page, 5)[-1]["text"] == "Second", "Sign it again sent something else")
    ids = [e["event_id"] for e in avatar_events(page, 5)]
    expect(len(set(ids)) == 5, "event ids repeat")
    page.click("btn-hangup")
    # Sent, but it may not arrive: the call closes at the same moment.
    page.until("probe.sent.filter(t => t === 'slg.cancel').length === 3", "ending did not cancel the avatar")
    page.until("koehashiMock.requests.some(r => r.method === 'DELETE')", "the call was not ended")
    avatar_says(page, "session ended before the avatar finished")
    expect(not page.visible("avatar-box") and page.disabled("btn-avatar-stop"), "avatar left on after the session")
    return "a new reply replaces the old one; stop, sign again and End session work; text always kept"


def check_avatar_problems(b):
    page = b.mock()
    page.connect()
    reply(page, "x" * 1001)
    expect("1001" in page.text("reply-problem") and page.visible("reply-problem"), "over-long reply not explained")
    expect(page.js("document.getElementById('reply-text').value.length") == 1001, "the long reply was changed")
    expect(page.received("slg.render") == 0 and page.text("reply-latest") == "No reply yet.", "a long reply was sent")
    reply(page, "Hello")
    expect(not page.visible("reply-problem"), "old problem still shown")
    request = avatar_events(page, 1)[0]["event_id"]
    page.click("btn-start")
    page.emit({"type": "error", "client_event_id": request, "error": {"code": "invalid_event", "message": "VENDOR"}},
              {"type": "slr.started"})
    avatar_says(page, "could not sign")
    page.until("!document.getElementById('btn-stop').disabled", "an avatar error interrupted signing")
    time.sleep(0.5)
    expect(page.received("slg.render") == 1, "the avatar was retried by itself")
    expect("VENDOR" not in page.js("document.body.textContent"), "vendor text shown")
    reply(page, "Again")
    page.emit({"type": "error", "fatal": True, "error": {"code": "insufficient_credits"}})
    avatar_says(page, "session ended")
    expect(page.js("document.getElementById('fallback-link').href").endswith("/stage-5"), "no fallback link")
    return "long replies blocked, not cut; avatar errors leave signing alone and are not retried"


def check_no_avatar_video(b):
    page = b.mock()
    page.js("""(() => {const d = Object.getOwnPropertyDescriptor(PC.prototype, 'ontrack');
      Object.defineProperty(PC.prototype, 'ontrack', {configurable: true, get: d.get, set() {}});})()""")
    page.connect()
    avatar_says(page, "No avatar video arrived")
    reply(page, "Hello")
    time.sleep(0.3)
    expect(page.received("slg.render") == 0 and page.text("reply-latest") == "Hello", "sent to an avatar nobody can see")
    return "without avatar video the page says so, shows text and spends nothing on it"


SAVING = threading.Lock()  # one download folder for all tabs, so saves take turns
DOWNLOADS = []  # that folder, and the connection that keeps it set


def save(page, press=None):
    """Press Save, and return (file name, parsed file, text) from a real download."""
    with SAVING:
        folder = DOWNLOADS[0]
        for old in folder.glob("*"):
            old.unlink()
        (press or (lambda: page.click("btn-save")))()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            for path in folder.glob("*.json"):
                try:
                    raw = path.read_text(encoding="utf-8")
                    return path.name, json.loads(raw), raw
                except (OSError, ValueError):
                    pass  # still being written
            time.sleep(0.05)
        raise CheckFailed("nothing was downloaded (page says: %s)" % page.text("save-state"))


def no_secrets(raw):
    for bad in ("s8k_", "Bearer", "uthorization", "turn:", "stun:", "credential\"", "v=0", "data:", "blob:", kit.FAKE_KEY):
        expect(bad not in raw, "the saved file contains %r" % bad)


def check_save_record(b):
    page = b.mock()
    expect(page.disabled("btn-save"), "Save is on with nothing to save")
    page.connect(admit=False)
    page.emit({"type": "session.waiting", "queue_position": 1}, {"type": "session.admitted"})
    page.until("!document.getElementById('btn-start').disabled", "not ready")
    page.sign("ZZ-FAKE-IRIS-ONLY 42", confidence=0.65)
    page.set_text("review-draft", "ZZ-EDITED 99")
    page.click("btn-approve")
    page.sign("SECOND", item="item_2")
    page.click("btn-discard")
    page.emit({"type": "usage.update", "usage": {"input_seconds": 3.333}})
    reply(page, "Noon")
    page.sign("THIRD", item="item_3")
    page.emit({"type": "error", "fatal": True, "error": {"code": "quota_exceeded", "message": "VENDOR"}},)
    page.until("/quota_exceeded/.test(document.getElementById('error').textContent)", "error not shown")
    page.requests()
    before = len(page.requests())
    name, data, raw = save(page)
    after = [r["url"] for r in page.requests()[before:] if not r["url"].startswith("blob:")]
    expect(not after, "saving used the network: %s" % after)
    expect(re.fullmatch(r"koehashi-mock-session-\d{8}T\d{6}Z\.json", name), "file name: %s" % name)
    expect((data["schema"], data["version"], data["mode"], data["mock"], data["model"], data["usage_seconds"]) ==
           ("koehashi-session-record", 1, "mock", True, "iris.5.glance", 3.333), "header: %s" % raw[:400])
    expect([(r["recognized"], r["approved"], r["status"]) for r in data["records"]] ==
           [("ZZ-FAKE-IRIS-ONLY 42", "ZZ-EDITED 99", "approved"), ("SECOND", None, "discarded"),
            ("THIRD", None, "not_decided")], "records: %s" % data["records"])
    first = data["records"][0]
    expect(first["relative_score"] == 0.65 and first["segments"] and first["ms_from_stop_to_final_text"] >= 0,
           "record: %s" % first)
    expect([(e["code"], e["fatal"], "VENDOR" in e["message"]) for e in data["errors"]] == [("quota_exceeded", True, False)],
           "errors: %s" % data["errors"])
    heard = [e["event"] for e in data["events"] if e["from"] == "sign-speak"]
    expect(heard[:6] == ["session.created", "session.waiting", "session.admitted", "slr.started", "slr.stopped",
                         "slr.transcript.done"] and heard[-1] == "error", "events: %s" % heard)
    expect([e["at"] for e in data["events"]] == sorted(e["at"] for e in data["events"]), "events are out of order")
    expect(data["sessions"][0]["end"] == "quota_exceeded" and data["sessions"][0]["ended_at"], "session: %s" % data["sessions"])
    expect(data["replies"][0]["text"] == "Noon", "replies: %s" % data["replies"])
    no_secrets(raw)
    expect(name in page.text("save-state"), "saving is not confirmed")
    expect(page.js("document.getElementById('save-state').getAttribute('aria-live')") == "polite", "not announced")
    return "a real download with raw and approved text, scores, errors, events and times, after a fatal error; no secrets"


def check_keyboard_only(b):
    page = b.mock()

    def tab_to(element):
        for _ in range(30):
            if page.js("document.activeElement.id") == element:
                outline = page.js("getComputedStyle(document.activeElement).outlineStyle")
                expect(outline != "none", "no visible focus on %s" % element)
                return
            page.key("Tab", 9)
        raise CheckFailed("Tab never reaches %s" % element)

    tab_to("btn-connect")
    page.key("Enter", 13, "\r")
    page.until("document.activeElement.id === 'btn-start'", "focus did not move to Start signing")
    page.key(" ", 32, " ")
    page.until("document.activeElement.id === 'btn-stop'", "focus did not move to Stop signing")
    page.key("Enter", 13, "\r")
    page.until("document.activeElement.id === 'review-draft'", "focus did not move to the text to check")
    tab_to("btn-approve")
    page.key("Enter", 13, "\r")
    page.until("probe.spoken.length === 1", "approval by keyboard failed")
    tab_to("reply-text")
    page.set_text("reply-text", "One. Two.")
    tab_to("btn-reply")
    page.key("Enter", 13, "\r")
    page.until("!document.getElementById('btn-avatar-stop').disabled", "Stop the avatar is not available")
    tab_to("btn-avatar-stop")
    page.key(" ", 32, " ")
    avatar_says(page, "was stopped")
    tab_to("btn-avatar-again")
    page.key("Enter", 13, "\r")
    avatar_says(page, "finished signing: “Two.”")
    tab_to("btn-save")
    save(page, lambda: page.key(" ", 32, " "))
    for element in ("btn-replay", "fallback-link"):
        tab_to(element)
    for element, role in (("status", "status"), ("error", "alert")):
        expect(page.js("document.getElementById('%s').getAttribute('role')" % element) == role, "%s is not announced" % element)
    return "whole mock conversation by keyboard, focus visible and never lost"


def check_narrow_screen(b):
    page = b.mock()
    page.cdp.call("Emulation.setDeviceMetricsOverride",
                  {"width": 360, "height": 740, "deviceScaleFactor": 1, "mobile": True})
    page.connect()
    page.sign("W" * 120)
    page.click("btn-approve")
    page.sign("Second", item="i2")
    reply(page, "V" * 120)
    page.emit({"type": "slg.render.started", "item_id": "a", "text": "V" * 120})
    page.until("document.getElementById('avatar-view').videoWidth > 0", "no avatar picture")
    width = page.js("document.documentElement.scrollWidth")
    expect(width <= 360, "page is %d px wide on a 360 px screen" % width)
    return "no sideways scrolling at 360 px, even with a 120-letter word"


def check_same_origin_only(b):
    page = b.mock()
    page.connect()
    page.sign("TEXT")
    page.click("btn-approve")
    page.click("btn-hangup")
    urls = [r["url"] for r in page.requests()]
    outside = [u for u in urls if not u.startswith(("http://localhost:%d/" % page.port, "data:"))]
    expect(urls and not outside, "requests outside this app: %s" % outside)
    return "mock conversation makes no request outside this app"


# ------------------------------------------------------------ live path

class CallStub:
    """Local Sign-Speak HTTP API for the page: mint, call, hang up, with CORS."""

    def __init__(self, statuses=(201,), expose_location=True):
        self.log = []  # (method, path, authorization, content type)
        self.offers = queue.Queue()
        self.answers = queue.Queue()
        self.statuses = list(statuses)
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def reply(self, status, body=b"", **headers):
                self.send_response(status)
                self.send_header("Access-Control-Allow-Origin", "*")
                for k, v in headers.items():
                    self.send_header(k.replace("_", "-"), v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self.reply(204, Access_Control_Allow_Methods="POST, PATCH, DELETE",
                           Access_Control_Allow_Headers="authorization, content-type")

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                stub.log.append(("POST", self.path, self.headers.get("Authorization"), self.headers.get("Content-Type")))
                if self.path == "/v1/realtime/client_secrets":
                    data = kit.Stub.secret(1)
                    data["ice_servers"] = []
                    return self.reply(201, json.dumps(data).encode())
                n = len([entry for entry in stub.log if entry[1] == "/v1/realtime/calls"])
                status = stub.statuses[min(n, len(stub.statuses)) - 1]
                if status != 201:
                    return self.reply(status, b'{"error":{"code":"x"}}', Content_Type="application/json")
                stub.offers.put(raw.decode())
                answer = stub.answers.get(timeout=20)
                extra = {"Access_Control_Expose_Headers": "Location"} if expose_location else {}
                return self.reply(201, answer.encode(), Content_Type="application/sdp",
                                  Location="/v1/realtime/calls/call_live1", **extra)

            def do_DELETE(self):
                stub.log.append(("DELETE", self.path, self.headers.get("Authorization"), None))
                self.reply(200, b"{}")

            def log_message(self, *args):
                pass

        self.httpd = kit.serve(Handler)
        self.origin = "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def calls(self, method):
        return [e for e in self.log if e[0] == method and e[1].startswith("/v1/realtime/calls")]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def live_page(b, stub, **extra):
    b.cleanup.append(stub.close)
    env = {"KOEHASHI_REALTIME_MODE": "live", "SIGN_SPEAK_BASE_URL": stub.origin + "/v1", kit.signspeak.KEY_NAME: kit.FAKE_KEY}
    env.update(extra)
    return b.page(b.app(env))


def answer_call(page, stub):
    """Let a peer inside the page answer, as the Sign-Speak worker would."""
    offer = stub.offers.get(timeout=20)
    source = (kit.STAGE6 / "static" / "mock_peer.js").read_text(encoding="utf-8").replace("export function", "function")
    source = source.replace("call_mock", "call_live1")
    page.js("(() => { %s; window.koehashiMock = createMockSignSpeak(); koehashiMock.auto = false; })()" % source)
    stub.answers.put(page.js("koehashiMock.fetch('', {method: 'POST', headers: {}, body: %s}).then(r => r.text())"
                             % json.dumps(offer)))
    page.until("koehashiMock.channelState() === 'open'", "the live data channel did not open")


def live_conversation(b, expose_location):
    stub = CallStub(statuses=(503, 201), expose_location=expose_location)
    page = live_page(b, stub)
    page.app = b.apps[-1]
    expect("LIVE" in page.text("mode-banner") and "MOCK" not in page.text("mode-banner"), "live mode is not labelled")
    expect("train" in page.text("consent-text"), "the notice does not say how video may be used")
    expect(page.js("typeof window.koehashiMock") == "undefined" and stub.log == [], "mock code or vendor traffic on load")
    page.click("btn-connect")
    answer_call(page, stub)
    page.emit({"type": "session.admitted"})
    page.until("!document.getElementById('btn-start').disabled", "not ready")
    page.sign("LIVE PATH TEXT")
    page.click("btn-approve")
    page.click("btn-hangup")
    deadline = time.monotonic() + 5
    while not stub.calls("DELETE") and time.monotonic() < deadline:
        time.sleep(0.05)
    secret = "Bearer " + kit.CLIENT_SECRET + "1"
    expect(stub.calls("POST") == [("POST", "/v1/realtime/calls", secret, "application/sdp")] * 2,
           "calls: %s" % stub.calls("POST"))
    expect(stub.calls("DELETE") == [("DELETE", "/v1/realtime/calls/call_live1", secret, None)],
           "hang-up: %s" % stub.calls("DELETE"))
    allowed = ("http://localhost:%d/" % page.port, stub.origin + "/v1/realtime/calls", "data:")
    for request in page.requests():
        expect(request["url"].startswith(allowed), "unexpected request to %s" % request["url"])
        expect(kit.FAKE_KEY not in json.dumps(request), "the key is in a browser request")
    return page


def check_live_record(b):
    page = live_conversation(b, expose_location=True)
    config = page.app.settings.minter._session
    expect(config["modalities"] == ["slr", "slg"], "the avatar was not asked for: %s" % config)
    expect("AI avatar, not a human interpreter" in page.text("avatar-label"), "the avatar is not labelled")
    expect("sent to Sign-Speak" in page.text("reply-note"), "the page does not say where replies go")
    leaving = "!window.dispatchEvent(new Event('beforeunload', {cancelable: true}))"
    expect(page.js(leaving), "leaving with an unsaved live record gives no warning")
    page.until("!document.getElementById('btn-save').disabled", "cannot save")
    name, data, raw = save(page)
    expect(name.startswith("koehashi-live-session-"), "file name: %s" % name)
    expect((data["mode"], data["mock"]) == ("live", False), "mode: %s" % raw[:300])
    http = [(e["event"], e["http_status"]) for e in data["events"] if e["from"] == "http"]
    expect(http == [("http.session_request", 200), ("http.call", 503), ("http.call", 201), ("http.hang_up", 200)],
           "statuses: %s" % http)
    expect([s["opened"] for s in data["sessions"]] == [True] and data["sessions"][0]["end"] == "ended_by_user",
           "sessions: %s" % data["sessions"])
    expect(data["records"][0]["recognized"] == "LIVE PATH TEXT", "records: %s" % data["records"])
    no_secrets(raw)
    expect(not page.js(leaving), "still warning after saving")
    return "mock: false, each HTTP status, session times and text saved after the session; no secrets; warns if unsaved"


def check_live_path(b):
    live_conversation(b, expose_location=True)
    return "503 retried once, then connected; hang-up sent; client secret only; no other addresses"


def check_live_hidden_location(b):
    live_conversation(b, expose_location=False)
    return "hang-up still works when the browser may not read the Location header"


def check_live_end_while_calling(b):
    stub = CallStub()
    page = live_page(b, stub)
    page.click("btn-connect")
    offer = stub.offers.get(timeout=20)
    page.click("btn-hangup")
    page.until("document.getElementById('status').textContent === 'Not connected.'", "cannot end while calling")
    stub.answers.put(offer)  # the call is accepted only after the person ended it
    deadline = time.monotonic() + 5
    while not stub.calls("DELETE") and time.monotonic() < deadline:
        time.sleep(0.05)
    secret = "Bearer " + kit.CLIENT_SECRET + "1"
    expect(stub.calls("DELETE") == [("DELETE", "/v1/realtime/calls/call_live1", secret, None)],
           "late hang-up: %s" % stub.calls("DELETE"))
    return "a call accepted after End session is deleted with a valid credential"


def check_live_call_refused(b):
    counts = {}
    for status in (401, 402, 403, 429, 500, 503):
        stub = CallStub(statuses=(status,))
        page = live_page(b, stub)
        page.js("window.said = []; new MutationObserver(() => said.push(document.getElementById('status').textContent))"
                ".observe(document.getElementById('status'), {childList: true})")
        page.click("btn-connect")
        page.until("/call_refused_%d/.test(document.getElementById('error').textContent)" % status, "no error for %d" % status)
        counts[status] = len(stub.calls("POST"))
        retries = [s for s in page.js("said") if "Trying again" in s]
        expect(len(retries) == counts[status] - 1, "retries shown for %d: %s" % (status, retries))
        expect(page.js("probe.tracks.every(t => t.readyState === 'ended')"), "camera on after %d" % status)
    expect(counts == {401: 1, 402: 1, 403: 1, 429: 3, 500: 3, 503: 3}, "attempts: %s" % counts)
    return "attempts per status %s; camera off after each" % counts


def check_live_time_limit(b):
    stub = CallStub()
    page = live_page(b, stub, KOEHASHI_MAX_SESSION_SECONDS="2")
    page.click("btn-connect")
    answer_call(page, stub)
    page.emit({"type": "session.admitted"})
    page.until("/time_limit/.test(document.getElementById('error').textContent)", "the session did not stop at its limit")
    expect(page.js("probe.tracks.every(t => t.readyState === 'ended')"), "camera on after the limit")
    return "the session closes by itself at its time limit"


def check_live_not_configured(b):
    stub = CallStub()
    page = live_page(b, stub, **{kit.signspeak.KEY_NAME: ""})
    expect("not configured" in page.text("mode-banner"), "missing setup is not explained")
    expect(page.disabled("btn-connect"), "a session can be started without setup")
    expect(page.js("probe.camera") == 0 and stub.log == [], "camera or vendor traffic without setup")
    return "clear message, camera off, nothing sent"


CHECKS = [(name[6:], fn) for name, fn in list(globals().items()) if name.startswith("check_")]


def keep_downloads_inside(profile, port, path):
    """Files saved by the tests must never reach the user's Downloads folder."""
    folder = Path(profile) / "saved-by-tests"
    folder.mkdir(exist_ok=True)
    ws = stage4.WebSocket("127.0.0.1", port, path)
    stage4.CDP(ws).call("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(folder)})
    DOWNLOADS[:] = [folder, ws]


def start_browser(path, profile):
    proc = subprocess.Popen(
        [path, "--headless=new", "--disable-gpu", "--remote-debugging-port=0", "--user-data-dir=" + profile, "--no-first-run",
         "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--disable-background-networking",
         "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
         "--disable-backgrounding-occluded-windows", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port_file = Path(profile) / "DevToolsActivePort"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            port, path = port_file.read_text().split()
            keep_downloads_inside(profile, int(port), path)
            return proc, int(port)
        except (OSError, ValueError):
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError("the browser did not start")


def run_check(dev_port, name, fn):
    bench = Bench(dev_port)
    try:
        return name, True, fn(bench)
    except CheckFailed as err:
        return name, False, str(err)
    except Exception as err:
        return name, False, "check crashed: %s: %s" % (type(err).__name__, err)
    finally:
        bench.close()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="run checks whose name contains this")
    parser.add_argument("--jobs", type=int, default=5)
    args = parser.parse_args()
    path = stage4.find_browser()
    if not path:
        print("no Chrome or Edge found (set KOEHASHI_BROWSER)")
        return 2
    checks = [c for c in CHECKS if not args.only or args.only in c[0]]
    profile = tempfile.mkdtemp(prefix="stage6-browser-")
    proc, dev_port = start_browser(path, profile)
    try:
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(lambda c: run_check(dev_port, *c), checks))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)
    for name, ok, detail in results:
        print("%s %s - %s" % ("PASS" if ok else "FAIL", name, detail))
    passed = sum(ok for _n, ok, _d in results)
    print("RESULT: %d/%d checks passed" % (passed, len(results)))
    return 0 if results and passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
