import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

SYSTEM_PROMPT = (
    "You are Koehashi, a relay interpreter in a call between a hearing person "
    "and a Deaf person. Repeat exactly what the hearing person said — word for "
    "word, in plain short sentences, never more than 40 words per message — "
    "because every message will be translated into sign language, and long "
    "sentences sign badly. Do not answer questions. Do not add your own words, "
    "explanations, or summaries. Do not use idioms, sarcasm, or wordplay. If "
    "the hearing person's words are unclear, say exactly: \"I didn't catch that "
    "— please say it again.\""
)


class MockVendorHandler(BaseHTTPRequestHandler):
    def send_json(self, status_code, data, extra_headers=None):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        # Napster Realtime connections
        if path.startswith("/napster/public/connections") or path.startswith("/napster/public/agents/"):
            api_key = self.headers.get("X-Api-Key")
            if not api_key:
                self.send_json(401, {"error": "Unauthorized", "message": "Missing or invalid X-Api-Key"})
                return

            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(body.decode("utf-8")) if body else {}
            except Exception:
                data = {}

            conn_id = f"conn_{uuid.uuid4().hex[:12]}"
            token = f"tok_{uuid.uuid4().hex[:16]}"
            self.send_json(201, {
                "id": conn_id,
                "token": token,
                "status": "active",
                "channelType": data.get("channelType", "websocket")
            })
            return

        # Signapse SignStream generate
        if path == "/signapse/v2/generate":
            auth = self.headers.get("Authorization", "")
            api_key = self.headers.get("X-Api-Key", "")
            if not auth and not api_key:
                self.send_json(401, {"error": "Unauthorized", "message": "Missing authentication credentials"})
                return

            length = int(self.headers.get("Content-Length", 0))
            raw_body = self.rfile.read(length)
            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except Exception:
                self.send_json(400, {"error": "Bad Request", "message": "Malformed JSON"})
                return

            content = payload.get("content", {})
            text = content.get("data", "")
            if not text:
                self.send_json(422, {"error": "Unprocessable Entity", "message": "content.data is required"})
                return

            # Generate distinct video based on text
            token = uuid.uuid4().hex
            video_dir = self.server.video_store_dir
            video_file = os.path.join(video_dir, f"{token}.mp4")

            # Deterministic hue from text hash
            hue = int(hashlib.md5(text.encode("utf-8")).hexdigest()[:6], 16) % 360
            cmd = [
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi",
                "-i", f"testsrc=duration=3:size=320x240:rate=25,hue=h={hue}",
                "-c:v", "libx264",
                "-pix_fmt", "yuv420p",
                video_file
            ]
            try:
                subprocess.run(cmd, check=True, timeout=30)
            except Exception as exc:
                sys.stderr.write(f"Mock vendor ffmpeg error: {exc}\n")
                self.send_json(500, {"error": "Internal Error", "message": "Video generation failed"})
                return

            word_count = len(text.split())
            billed_seconds = round(max(4.0, min(12.0, word_count * 0.8)), 1)
            download_url = f"http://127.0.0.1:{self.server.server_address[1]}/downloads/{token}.mp4"

            # 303 Redirect to presigned download URL
            self.send_response(303)
            self.send_header("Location", download_url)
            self.send_header("X-Signapse-Billed-Seconds", str(billed_seconds))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        self.send_json(404, {"error": "Not Found"})

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith("/downloads/"):
            filename = os.path.basename(path)
            file_path = os.path.join(self.server.video_store_dir, filename)
            if not os.path.isfile(file_path):
                self.send_json(404, {"error": "Video not found"})
                return

            file_size = os.path.getsize(file_path)
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(file_size))
            self.end_headers()
            with open(file_path, "rb") as f:
                self.wfile.write(f.read())
            return

        self.send_json(404, {"error": "Not Found"})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith("/napster/public/connections/") or path.startswith("/napster/public/agents/"):
            api_key = self.headers.get("X-Api-Key")
            if not api_key:
                self.send_json(401, {"error": "Unauthorized", "message": "Missing X-Api-Key"})
                return
            self.send_json(200, {"status": "closed"})
            return

        self.send_json(404, {"error": "Not Found"})

    def log_message(self, format, *args):
        pass


def start_mock_vendor():
    temp_dir = tempfile.mkdtemp(prefix="mock_vendor_")
    server = ThreadingHTTPServer(("127.0.0.1", 0), MockVendorHandler)
    server.video_store_dir = temp_dir
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port
