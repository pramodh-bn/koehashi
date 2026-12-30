"""A real browser for the checks: starts Edge or Chrome and drives its pages.

Offline: the camera and microphone are fake, and pages open only on this computer.
"""

import argparse
import base64
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

WEBSOCKET_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
PATHS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
         r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
         r"C:\Program Files\Google\Chrome\Application\chrome.exe",
         "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
NAMES = ["msedge", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]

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


class WebSocket:
    """A small RFC 6455 client, enough for the Chrome DevTools protocol."""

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
            hashlib.sha1((key_b64 + WEBSOCKET_GUID).encode("ascii")).digest())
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


class CDP:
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

    def drain_events(self, quiet_s=0.6, max_s=3):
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


def find_browser():
    found = [os.environ.get("KOEHASHI_BROWSER"), *PATHS, *map(shutil.which, NAMES)]
    return next((path for path in found if path and Path(path).is_file()), None)


class CheckFailed(Exception):
    pass


def expect(condition, message):
    if not condition:
        raise CheckFailed(message)


MODE_SHOWN = "!/Checking/.test(document.getElementById('mode-banner').textContent)"


class Page:
    def __init__(self, dev_port, url, port, deny_camera=False, ready=MODE_SHOWN):
        self.port = port
        req = urllib.request.Request("http://127.0.0.1:%d/json/new?about:blank" % dev_port, method="PUT")
        with urllib.request.urlopen(req, timeout=20) as res:
            target = json.loads(res.read())
        m = re.match(r"ws://([^/:]+):(\d+)(/.*)", target["webSocketDebuggerUrl"])
        self.ws = WebSocket(m.group(1), int(m.group(2)), m.group(3))
        self.cdp = CDP(self.ws)
        for method in ("Page.enable", "Runtime.enable", "Network.enable", "Log.enable"):
            self.cdp.call(method)
        self.cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        self.cdp.call("Page.addScriptToEvaluateOnNewDocument",
                      {"source": PROBE + ("window.denyCamera = true;" if deny_camera else "")})
        sent = self.cdp.call("Page.navigate", {"url": url})
        problem = (sent.get("result") or sent).get("errorText")
        expect(not problem, "the browser could not open %s: %s" % (url, problem))
        self.until("document.readyState === 'complete' && " + ready, "the page did not load")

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
        self.open = []

    def keep(self, thing):
        self.open.append(thing)
        return thing

    def close(self):
        for thing in reversed(self.open):
            try:
                thing.close()
            except Exception:
                pass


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
            return proc, int(port), path
        except (OSError, ValueError):
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError("the browser did not start")


def run_check(bench, name, fn):
    started = time.monotonic()
    try:
        ok, detail = True, fn(bench)
    except CheckFailed as err:
        ok, detail = False, str(err)
    except Exception as err:
        ok, detail = False, "check crashed: %s: %s" % (type(err).__name__, err)
    finally:
        bench.close()
    return name, ok, "%s (%.0f s)" % (detail, time.monotonic() - started)


def main(module, bench_class, jobs, prepare=lambda profile, dev_port, path: None):
    """Runs every check_ function of the module. Exit code 0 only when all pass, 2 without a browser."""
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=module.__doc__.splitlines()[0])
    parser.add_argument("--only", help="run checks whose name contains this")
    parser.add_argument("--jobs", type=int, default=jobs)
    args = parser.parse_args()
    path = find_browser()
    if not path:
        print("no Chrome or Edge found (set KOEHASHI_BROWSER)")
        return 2
    checks = [(name[6:], fn) for name, fn in vars(module).items()
              if name.startswith("check_") and (not args.only or args.only in name[6:])]
    profile = tempfile.mkdtemp(prefix="koehashi-browser-")
    proc, dev_port, control = start_browser(path, profile)
    try:
        prepare(profile, dev_port, control)
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(lambda c: run_check(bench_class(dev_port), *c), checks))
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
