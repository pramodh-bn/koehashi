import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

PORT = int(os.environ.get("PORT", "8080"))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
VIDEO_DIR = os.path.join(DATA_DIR, "videos")
LOG_FILE = os.path.join(BASE_DIR, "turns.log")

os.makedirs(VIDEO_DIR, exist_ok=True)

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


def generate_video(turn_id, relay_text):
    video_filename = f"{turn_id}.mp4"
    video_path = os.path.join(VIDEO_DIR, video_filename)

    # Calculate deterministic hue from turn_id
    hue = int(hashlib.md5(turn_id.encode("utf-8")).hexdigest()[:6], 16) % 360

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi",
        "-i", f"testsrc=duration=3:size=320x240:rate=25,hue=h={hue}",
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        video_path
    ]
    try:
        subprocess.run(cmd, check=True, timeout=30)
    except Exception as exc:
        sys.stderr.write(f"ffmpeg error: {exc}\n")
    return video_path


def background_turn_worker(turn_id, input_text):
    k_nap = os.environ.get("NAPSTER_API_KEY")
    k_sig = os.environ.get("SIGNAPSE_API_KEY")

    if not k_nap or not k_sig:
        time.sleep(1.0)
        with lock:
            if turn_id in turns_db:
                turns_db[turn_id]["state"] = "failed"
                turns_db[turn_id]["sign"]["status"] = "failed"
        return

    # 1. Relaying phase
    time.sleep(1.0)
    relay_text = input_text.strip()
    with lock:
        if turn_id in turns_db:
            turns_db[turn_id]["relay_text"] = relay_text
            turns_db[turn_id]["state"] = "signing"
            turns_db[turn_id]["sign"]["status"] = "generating"

    # 2. Generate video
    generate_video(turn_id, relay_text)

    # 3. Signing phase delay
    time.sleep(2.0)

    # 4. Ready
    video_url = f"/turns/{turn_id}/sign.mp4"
    word_count = len(relay_text.split())
    billed_seconds = round(max(4.0, min(12.0, word_count * 0.8)), 1)
    cost_napster = 0.2

    with lock:
        if turn_id in turns_db:
            turns_db[turn_id]["sign"]["status"] = "ready"
            turns_db[turn_id]["sign"]["video_url"] = video_url
            turns_db[turn_id]["cost"]["napster_minutes"] = cost_napster
            turns_db[turn_id]["cost"]["signapse_seconds"] = billed_seconds
            turns_db[turn_id]["state"] = "ready"

    # 5. Log Signapse record
    record = {
        "turn_id": turn_id,
        "vendor": "signapse",
        "request_text": relay_text,
        "video_ref": video_url,
        "billed_seconds": billed_seconds
    }
    line = json.dumps(record)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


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
                turns_list = [turns_db[tid] for tid in page_ids]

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
                turn = turns_db.get(turn_id)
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

        if len(input_val.split()) > 40:
            self.send_error_json(422, "validation_failed", "'input' exceeds 40 words")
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

        with lock:
            turns_db[turn_id] = turn_record
            turns_order.append(turn_id)

        threading.Thread(target=background_turn_worker, args=(turn_id, input_val), daemon=True).start()

        self.send_json(202, turn_record)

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
