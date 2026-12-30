"""Offline stand-in for the Sign-Speak REST API, on this computer only.

It checks requests as strictly as the documented contract, so the app's real
code is what runs offline. It recognizes and signs nothing: it answers
recordings with fixed sample texts, and forgets each one when it is deleted.

Without a sample text it answers with the sentence hidden in the audio and video
it made itself. Tests use that to show that text travels only through the media.
"""

import base64
import collections
import json
import math
import re
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MOCK_KEY = "mock-key"
CLIP = Path(__file__).resolve().parent / "mock_avatar.mp4"
CLIP_SECONDS = 3.0
MARK = b"KOEHASHI-MOCK:"
JOBS = {"/audio/transcriptions": ("transcription", "audio.transcription", "mock-asr"),
        "/sign/generations": ("avatar", "sign.generation", "mock-avatar"),
        "/sign/translations": ("recognition", "sign.translation", "mock-iris")}
EXPECTED = {"transcription": {"model": "asr.1", "language": "en"},
            "avatar": {"model": "slg.3.md", "avatar": "default-female"},
            "recognition": {"model": "iris.5.glance"}}  # with the input, exactly what IRIS 5 is sent


def hide(text):
    return MARK + base64.b64encode(text.encode("utf-8")) + b";"


def find(data):
    found = re.search(re.escape(MARK) + rb"([A-Za-z0-9+/=]*);", data)
    return base64.b64decode(found.group(1)).decode("utf-8") if found else ""


def silent_mp3(text):
    """A playable MP3 of silence, as long as the sentence might take to say."""
    tag = b"\x00mock\x00" + hide(text)  # ID3 "TXXX" frame
    frame = b"TXXX" + struct.pack(">IH", len(tag), 0) + tag
    size = len(frame)
    header = b"ID3\x03\x00\x00" + bytes((size >> shift) & 0x7F for shift in (21, 14, 7, 0))
    frames = math.ceil((0.5 + 0.06 * len(text)) * 44100 / 1152)
    return header + frame + (b"\xff\xfb\x10\xc0" + bytes(100)) * frames


def mock_mp4(text):
    box = hide(text)
    return CLIP.read_bytes() + struct.pack(">I", len(box) + 8) + b"free" + box


class MockSignSpeak:
    def __init__(self, samples=None, seconds=CLIP_SECONDS):
        self.samples = samples or {}  # step -> text it answers with
        self.seconds = seconds  # the length it reports for every recording
        self.requests = collections.deque(maxlen=0)  # keeps nothing; tests put a list here
        self.files = {}
        self.jobs = {}
        self.keys = {}  # idempotency key -> (body, job)
        self.deleted = []
        self._lock = threading.Lock()
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                with mock._lock:
                    mock.requests.append((self.command, self.path, dict(self.headers), body))
                    reply = mock.reply(self.command, self.path, self.headers, body)
                if reply is None:
                    self.close_connection = True  # no answer at all
                    return
                status, data, headers = (tuple(reply) + ({},))[:3]
                raw = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("request-id", "req_mock_%d" % len(mock.requests))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_DELETE = _answer

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = "http://127.0.0.1:%d" % self._server.server_address[1]
        self.base_url = self.origin + "/v1"
        threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    # ---- the API. Tests override `reply` and `outcome` to cause trouble.

    def reply(self, method, path, headers, body):
        if path.startswith("/download/"):
            if headers.get("Authorization"):
                return refuse(400, "key_sent_to_storage")
            job = self.jobs.get(path.split("/")[2].split("?")[0])
            return (200, mock_mp4(job["text"])) if job else refuse(404, "not_found")
        if not path.startswith("/v1/"):
            return refuse(404, "not_found")
        if headers.get("Authorization") != "Bearer " + MOCK_KEY:
            return refuse(401, "invalid_api_key")
        path = path[3:]
        if (method, path) == ("POST", "/audio/speech"):
            return self._speech(body)
        if (method, path) == ("POST", "/files"):
            return self._upload(headers, body)
        if path.startswith("/files/"):
            return self._file(method, path.split("/")[2])
        if method == "POST" and path in JOBS:
            return self._create(path, headers, body)
        base, _, rest = path.rpartition("/")
        if method == "GET" and base in JOBS and rest in self.jobs:
            return 200, self._advance(self.jobs[rest])
        if method == "POST" and rest == "cancel" and base.rpartition("/")[2] in self.jobs:
            job = self.jobs[base.rpartition("/")[2]]["public"]
            if job["status"] in ("completed", "failed"):
                return refuse(409, "not_cancelable")
            job["status"] = "canceled"
            return 200, job
        return refuse(404, "not_found")

    def outcome(self, kind, text):
        """(status, text) a job ends with."""
        return "completed", self.samples.get(kind, text)

    def _speech(self, body):
        data = parse(body)
        if set(data) != {"input", "voice"} or data["voice"] != "default-female" or not data["input"]:
            return refuse(400, "invalid_parameter")
        return 200, silent_mp3(data["input"])

    def _upload(self, headers, body):
        kind = re.fullmatch(r"multipart/form-data; boundary=([\w-]+)", headers.get("Content-Type") or "")
        parts = body.split(b"--" + kind.group(1).encode()) if kind else []
        if len(parts) != 4 or parts[3].strip() != b"--":
            return refuse(400, "invalid_multipart")
        if b'name="purpose"' not in parts[1] or not parts[1].endswith(b"\r\n\r\ninput\r\n") or b'name="file"' not in parts[2]:
            return refuse(400, "invalid_parameter")
        data = parts[2].split(b"\r\n\r\n", 1)[1][:-2]
        file_id = "file_mock%d" % (len(self.files) + 1)
        public = {"id": file_id, "object": "file", "bytes": len(data), "status": "processing", "purpose": "input",
                  "created_at": 0, "duration_sec": None}
        self.files[file_id] = {"public": public, "data": data}
        return 201, dict(public)

    def _file(self, method, file_id):
        file = self.files.get(file_id)
        if not file or file_id in self.deleted:
            return refuse(404, "not_found")
        if method == "DELETE":
            self.deleted.append(file_id)
            file["data"] = b""
            return 200, {"id": file_id, "object": "file", "deleted": True}
        file["public"].update(status="ready", duration_sec=self.seconds)
        return 200, file["public"]

    def _create(self, path, headers, body):
        kind, object_name, model = JOBS[path]
        data, key = parse(body), headers.get("Idempotency-Key")
        if key in self.keys:
            old_body, job = self.keys[key]
            return (202, job["public"], {"Idempotent-Replayed": "true"}) if old_body == body else refuse(422, "idempotency_key_reused")
        source = data.pop("input", None)
        if data != EXPECTED[kind] or not isinstance(source, dict) or len(source) != 1:
            return refuse(400, "invalid_parameter")
        if kind == "avatar":
            text, seconds = source.get("text"), CLIP_SECONDS
            if not text:
                return refuse(400, "invalid_parameter")
        else:
            file = self.files.get(source.get("file_id"))
            if not file or source["file_id"] in self.deleted:
                return refuse(404, "not_found")
            if file["public"]["status"] != "ready":
                return refuse(409, "file_not_ready")
            text, seconds = find(file["data"]), self.seconds
        job_id = "mock_%s_%d" % (kind, len(self.jobs) + 1)
        job = {"kind": kind, "text": text, "seconds": seconds,
               "public": {"id": job_id, "object": object_name, "model": model, "status": "queued", "created_at": 0}}
        self.jobs[job_id] = job
        if key:
            self.keys[key] = (body, job)
        return 202, dict(job["public"])

    def _advance(self, job):
        public = job["public"]
        if public["status"] == "queued":
            public["status"] = "in_progress"
        elif public["status"] == "in_progress":
            status, text = self.outcome(job["kind"], job["text"])
            public["status"] = status
            if status == "failed":
                public["error"] = {"type": "api_error", "code": "processing_failed", "message": "mock"}
            elif status == "completed":
                public["usage"] = {"input_seconds": job["seconds"]}
                public["segments"] = [{"id": "seg_mock", "start": 0, "end": job["seconds"], "text": text}]
                if job["kind"] == "avatar":
                    public["output"] = {"file_id": "file_output", "expires_at": 0, "mime_type": "video/mp4",
                                        "url": "%s/download/%s?signature=TEMPORARY" % (self.origin, public["id"])}
                else:
                    public.update(text=text, confidence=None)
        return public


def refuse(status, code):
    return status, {"error": {"type": "invalid_request_error", "code": code, "message": "mock"}, "request_id": "req_mock"}


def parse(body):
    try:
        data = json.loads(body.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}
