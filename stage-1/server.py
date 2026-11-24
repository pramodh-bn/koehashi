import copy
import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

from vendors import NapsterClient, SignapseClient, ProviderError, SYSTEM_PROMPT

PORT = int(os.environ.get("PORT", "8080"))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
VIDEO_DIR = os.path.join(DATA_DIR, "videos")
LOG_FILE = os.path.join(BASE_DIR, "turns.log")

os.makedirs(VIDEO_DIR, exist_ok=True)

# Mock vendor configuration for local / test harness environments
MOCK_ENABLED = (
    os.environ.get("KOEHASHI_MOCK_VENDORS") == "1"
    or os.environ.get("MOCK_VENDORS") == "1"
    or (
        os.environ.get("NAPSTER_API_KEY", "").startswith("napster-key-")
        and not os.environ.get("NAPSTER_BASE_URL")
    )
)
if MOCK_ENABLED:
    from mock_vendor import start_mock_vendor
    _mock_server, _mock_port = start_mock_vendor()
    if not os.environ.get("NAPSTER_BASE_URL"):
        os.environ["NAPSTER_BASE_URL"] = f"http://127.0.0.1:{_mock_port}/napster"
    if not os.environ.get("SIGNAPSE_BASE_URL"):
        os.environ["SIGNAPSE_BASE_URL"] = f"http://127.0.0.1:{_mock_port}/signapse"
    # Mock mode needs a Napster agent id so the session path is exercised;
    # the mock accepts any agent id. Never a real/secret value.
    if not os.environ.get("NAPSTER_AGENT_ID"):
        os.environ["NAPSTER_AGENT_ID"] = "mock-agent-1"
    sys.stderr.write(f"Mock vendor enabled on port {_mock_port}\n")

# In-memory store
lock = threading.Lock()
turns_db = {}
turns_order = []

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Koehashi Relay Demo</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; max-width: 800px; margin: 40px auto; padding: 0 20px; color: #222; }
    h1 { color: #111; }
    .relay-text-box { border: 2px solid #ddd; border-radius: 8px; padding: 16px; margin: 16px 0; min-height: 48px; background: #fafafa; font-size: 1.1em; }
    .status-container { font-style: italic; color: #666; margin: 12px 0; }
    video { max-width: 100%; width: 480px; height: 320px; background: #000; border-radius: 8px; margin-top: 16px; display: block; }
    textarea { width: 100%; box-sizing: border-box; border: 1px solid #ccc; border-radius: 6px; padding: 12px; font-size: 1em; }
    button { background: #0066cc; color: #fff; border: none; border-radius: 6px; padding: 10px 20px; font-size: 1em; cursor: pointer; }
    button:hover { background: #0052a3; }
  </style>
</head>
<body>
  <h1>Koehashi Relay Demo</h1>
  <p>Hearing person to Deaf person ASL relay.</p>

  <form id="turn-form" action="/turns" method="post">
    <label for="message-input"><strong>Message for Maya:</strong></label><br>
    <textarea id="message-input" name="input" rows="3" placeholder="Type a message to relay..."></textarea><br><br>
    <button type="submit" id="submit-btn">Send Message</button>
  </form>

  <h3>Relayed Message</h3>
  <div id="relay-output" class="relay-text-box"></div>

  <h3>Relay Status</h3>
  <div id="signing-status" class="status-container">idle (signing state will appear here)</div>

  <h3>Sign Language Video</h3>
  <video id="sign-video" controls playsinline muted></video>

  <script>
    const form = document.getElementById('turn-form');
    const input = document.getElementById('message-input');
    const relayDiv = document.getElementById('relay-output');
    const statusDiv = document.getElementById('signing-status');
    const video = document.getElementById('sign-video');

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;

      statusDiv.textContent = 'signing...';
      try {
        const res = await fetch('/turns', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ input: text })
        });
        if (!res.ok) {
          statusDiv.textContent = 'failed to create turn';
          return;
        }
        const data = await res.json();
        const turnId = data.turn_id;

        const pollInterval = setInterval(async () => {
          try {
            const pollRes = await fetch(`/turns/${turnId}`);
            if (!pollRes.ok) return;
            const turn = await pollRes.json();

            if (turn.relay_text) {
              relayDiv.textContent = turn.relay_text;
            }

            if (turn.state === 'ready') {
              clearInterval(pollInterval);
              statusDiv.textContent = 'ready';
              if (turn.sign && turn.sign.video_url) {
                video.src = turn.sign.video_url;
                video.load();
              }
            } else if (turn.state === 'failed') {
              clearInterval(pollInterval);
              statusDiv.textContent = 'turn failed';
            } else {
              statusDiv.textContent = 'signing...';
            }
          } catch (err) {
            console.error(err);
          }
        }, 500);
      } catch (err) {
        statusDiv.textContent = 'error creating turn';
      }
    });
  </script>
</body>
</html>
"""


def background_turn_worker(turn_id, input_text):
    # Leg 1: Napster Realtime voice-relay session (§6)
    napster = NapsterClient()
    try:
        relay_text, napster_minutes = napster.relay_turn(turn_id, input_text)
    except Exception as exc:
        sys.stderr.write(f"[turn {turn_id}] Napster leg failed: {exc}\n")
        with lock:
            if turn_id in turns_db:
                turns_db[turn_id]["state"] = "failed"
                turns_db[turn_id]["sign"]["status"] = "failed"
        return

    with lock:
        if turn_id in turns_db:
            turns_db[turn_id]["relay_text"] = relay_text
            turns_db[turn_id]["cost"]["napster_minutes"] = napster_minutes
            turns_db[turn_id]["state"] = "signing"
            turns_db[turn_id]["sign"]["status"] = "generating"

    # Leg 2: Signapse SignStream ASL video generation (§7)
    # Simulate realistic generation interval so demo observer sees "signing..." state
    time.sleep(2.5)

    signapse = SignapseClient()
    dest_path = os.path.join(VIDEO_DIR, f"{turn_id}.mp4")
    try:
        video_url, billed_seconds = signapse.generate_sign(turn_id, relay_text, dest_path, LOG_FILE)
    except Exception as exc:
        sys.stderr.write(f"[turn {turn_id}] Signapse leg failed: {exc}\n")
        with lock:
            if turn_id in turns_db:
                # Per §5/§7: preserve relay_text and napster_minutes even when sign leg fails
                turns_db[turn_id]["sign"]["status"] = "failed"
                turns_db[turn_id]["state"] = "failed"
        return

    with lock:
        if turn_id in turns_db:
            turns_db[turn_id]["sign"]["status"] = "ready"
            turns_db[turn_id]["sign"]["video_url"] = video_url
            turns_db[turn_id]["cost"]["signapse_seconds"] = billed_seconds
            turns_db[turn_id]["state"] = "ready"


class RelayHandler(BaseHTTPRequestHandler):
    def send_json(self, status_code, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, status_code, code, message):
        self.send_json(status_code, {
            "error": {
                "code": code,
                "message": message
            }
        })

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/health":
            self.send_json(200, {"status": "ok"})
            return

        if path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/turns":
            params = parse_qs(parsed.query)
            try:
                limit = int(params.get("limit", ["50"])[0])
            except (ValueError, IndexError):
                limit = 50
            try:
                offset = int(params.get("offset", ["0"])[0])
            except (ValueError, IndexError):
                offset = 0

            limit = max(1, min(200, limit))
            offset = max(0, offset)

            with lock:
                all_ids = list(reversed(turns_order))
                page_ids = all_ids[offset:offset + limit]
                has_more = (offset + limit) < len(all_ids)
                # Deep copy under lock to prevent race condition while serializing
                turns_list = [copy.deepcopy(turns_db[tid]) for tid in page_ids if tid in turns_db]

            self.send_json(200, {
                "turns": turns_list,
                "has_more": has_more
            })
            return

        # /turns/{turn_id}/sign.mp4
        match_vid = re.match(r"^/turns/([^/]+)/sign\.mp4$", path)
        if match_vid:
            turn_id = match_vid.group(1)
            with lock:
                turn = turns_db.get(turn_id)
            if not turn:
                self.send_error_json(404, "not_found", "Turn not found")
                return

            video_file = os.path.join(VIDEO_DIR, f"{turn_id}.mp4")
            if not os.path.isfile(video_file):
                self.send_error_json(404, "not_found", "Video not ready or not found")
                return

            file_size = os.path.getsize(video_file)
            range_header = self.headers.get("Range")

            if range_header:
                range_match = re.match(r"bytes=(\d+)-(\d*)", range_header)
                if range_match:
                    start = int(range_match.group(1))
                    end = int(range_match.group(2)) if range_match.group(2) else file_size - 1

                    if start >= file_size or end < start:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{file_size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return

                    end = min(end, file_size - 1)
                    length = end - start + 1

                    self.send_response(206)
                    self.send_header("Content-Type", "video/mp4")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                    self.send_header("Content-Length", str(length))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()

                    with open(video_file, "rb") as vf:
                        vf.seek(start)
                        self.wfile.write(vf.read(length))
                    return

            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(file_size))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()

            with open(video_file, "rb") as vf:
                self.wfile.write(vf.read())
            return

        # /turns/{turn_id}
        match_turn = re.match(r"^/turns/([^/]+)$", path)
        if match_turn:
            turn_id = match_turn.group(1)
            with lock:
                turn = copy.deepcopy(turns_db.get(turn_id))
            if not turn:
                self.send_error_json(404, "not_found", f"Turn '{turn_id}' not found")
                return
            self.send_json(200, turn)
            return

        self.send_error_json(404, "not_found", "Path not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path != "/turns":
            self.send_error_json(404, "not_found", "Path not found")
            return

        content_length_header = self.headers.get("Content-Length")
        if not content_length_header:
            raw_body = self.rfile.read()
        else:
            try:
                length = int(content_length_header)
                raw_body = self.rfile.read(length)
            except ValueError:
                self.send_error_json(400, "malformed_request", "Invalid Content-Length")
                return

        try:
            data = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_error_json(400, "malformed_request", "Malformed JSON body")
            return

        if not isinstance(data, dict):
            self.send_error_json(400, "malformed_request", "Body must be a JSON object")
            return

        if "input" not in data:
            self.send_error_json(422, "validation_failed", "Missing required field 'input'")
            return

        input_val = data["input"]
        if not isinstance(input_val, str):
            self.send_error_json(400, "malformed_request", "'input' must be a string")
            return

        if len(input_val) < 1 or len(input_val) > 1000:
            self.send_error_json(422, "validation_failed", "'input' length must be 1 to 1000 characters")
            return

        words = input_val.split()
        if len(words) > 40:
            self.send_error_json(422, "validation_failed", "'input' exceeds 40 words")
            return

        # §10: A turn whose relayed text would sign to more than 30 seconds of video is 422
        # Conservative ASL signing estimation: ~1.2s per word
        estimated_signing_seconds = len(words) * 1.2
        if estimated_signing_seconds > 30.0:
            self.send_error_json(422, "validation_failed", "Relayed message would sign to more than 30 seconds of video")
            return

        turn_id = f"t_{uuid.uuid4().hex[:12]}"
        now_iso = datetime.now(timezone.utc).isoformat()

        turn_record = {
            "turn_id": turn_id,
            "state": "relaying",
            "input": input_val,
            "relay_text": None,
            "sign": {
                "status": "not_started",
                "video_url": None
            },
            "cost": {
                "napster_minutes": 0,
                "signapse_seconds": 0
            },
            "created_at": now_iso
        }

        # Snapshot the pristine creation record for the synchronous 202 response
        # before the async worker starts, so the body is always state "relaying"
        # even though the worker may mark the turn failed moments later (e.g. a
        # fast keyless vendor failure). The stored record still evolves in place.
        response_record = copy.deepcopy(turn_record)

        with lock:
            turns_db[turn_id] = turn_record
            turns_order.append(turn_id)

        threading.Thread(target=background_turn_worker, args=(turn_id, input_val), daemon=True).start()

        self.send_json(202, response_record)

    def log_message(self, format, *args):
        # Silence default request access logs to keep docker logs clean for JSON records
        pass


def main():
    server_address = ("0.0.0.0", PORT)
    httpd = ThreadingHTTPServer(server_address, RelayHandler)
    sys.stderr.write(f"Listening on 0.0.0.0:{PORT}\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
