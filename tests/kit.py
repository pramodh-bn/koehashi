"""Shared by the tests: a local Sign-Speak with trouble on demand, and the running app.

Offline. Every key is made up. The key saved on this computer is never read,
because each test passes its own key source.
"""

import collections
import io
import json
import re
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path

from app import keys, server
from app.mock_vendor import MOCK_KEY, MockSignSpeak, refuse

ROOT = Path(__file__).resolve().parent.parent
FAKE_KEY = "s8k_" + "sk_" + "fake0test0value"
KEY_NAME = keys.KEY_NAME
CLIENT_SECRET = "s8k_cs_" + "stub"
IRIS_TEXT = "ZZ-IRIS-STUB-ONLY 42"
HEARD = "HEARD BY THE STUB"
VIDEO = b"\0\0\0\x20ftypisom" + b"\0" * 2000
CREATE = {"speech": ("POST", "/v1/audio/speech"), "transcription": ("POST", "/v1/audio/transcriptions"),
          "avatar": ("POST", "/v1/sign/generations"), "recognition": ("POST", "/v1/sign/translations")}
MINT = ("POST", "/v1/realtime/client_secrets")


def no_user_env(_name):
    raise AssertionError("the Windows User environment must not be read here")


def wav(seconds=1.0, rate=16000):
    out = io.BytesIO()
    with wave.open(out, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(rate)
        sound.writeframes(b"\0\0" * int(seconds * rate))
    return out.getvalue()


def client_secret(n=1):
    """What Sign-Speak answers when asked for a real-time session, and more than the page needs."""
    return {"id": "cs_%d" % n, "object": "realtime.client_secret", "internal": "do-not-forward",
            "client_secret": {"value": "%s%d" % (CLIENT_SECRET, n), "expires_at": 1796161130},
            "session": {"modalities": ["slr"]},
            "ice_servers": [{"urls": "stun:stun.example:3478", "extra": 1},
                            {"urls": ["turn:turn.example:3478", "http://bad.example"],
                             "username": "u", "credential": "c"}, "junk"]}


class Stub(MockSignSpeak):
    """The stand-in, keeping every request, with trouble on demand.

    trouble: {(method, path pattern): [reply, ...]}; replies are used up in
    order, then the stand-in answers normally. None means no answer at all.
    outcomes: {step: (status, text)} for its jobs.
    """

    def __init__(self, trouble=None, outcomes=None, confidence=None):
        self.trouble = {k: list(v) for k, v in (trouble or {}).items()}
        self.outcomes = outcomes or {}
        self.confidence = confidence
        super().__init__()
        self.requests = []

    def reply(self, method, path, headers, body):
        for (wanted, pattern), replies in self.trouble.items():
            if method == wanted and re.fullmatch(pattern, path) and replies:
                return replies.pop(0)
        if (method, path) == MINT:
            if headers.get("Authorization") != "Bearer " + MOCK_KEY:
                return refuse(401, "invalid_api_key")
            return 201, client_secret(len(self.sent(*MINT)))
        return super().reply(method, path, headers, body)

    def outcome(self, kind, text):
        return self.outcomes.get(kind) or super().outcome(kind, text)

    def _advance(self, job):
        public = super()._advance(job)
        if job["kind"] == "recognition" and public["status"] == "completed":
            public["confidence"] = self.confidence
        return public

    def sent(self, method, pattern):
        return [r for r in self.requests if r[0] == method and re.fullmatch(pattern, r[1])]

    def uploaded(self, index=0):
        """The recording inside the multipart body that the app sent."""
        body = self.sent("POST", "/v1/files")[index][3]
        return body.split(b"\r\n\r\n", 2)[2].rpartition(b"\r\n--")[0]


class LiveStub(Stub):
    """Recordings carry no hidden text, so these are its fixed answers."""

    def __init__(self, trouble=None, outcomes=None, confidence=0.64):
        super().__init__(trouble, {"transcription": ("completed", HEARD), "recognition": ("completed", IRIS_TEXT),
                                   **(outcomes or {})}, confidence)


class Clock:
    def __init__(self):
        self.now, self.waits = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


Answer = collections.namedtuple("Answer", "status headers body")


class Site:
    """A running server, asked over HTTP as the pages do."""

    def __init__(self, address):
        self.address = address
        self.cookie = None

    def request(self, method, path, body=None, headers=None):
        wanted = {"Host": self.address.partition("//")[2]}
        if method == "POST":
            wanted["Origin"] = self.address
        if self.cookie:
            wanted["Cookie"] = self.cookie
        wanted.update(headers or {})
        # Windows tries IPv6 first for "localhost" and loses two seconds each time.
        req = urllib.request.Request(self.address.replace("localhost", "127.0.0.1") + path, data=body, method=method,
                                     headers=wanted)
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                return Answer(res.status, res.headers, res.read())
        except urllib.error.HTTPError as err:
            with err:
                return Answer(err.code, err.headers, err.read())

    def post(self, path, data=None, raw=None, kind="application/json", headers=None):
        body = raw if raw is not None else json.dumps(data or {}).encode()
        answer = self.request("POST", path, body, {"Content-Type": kind, **(headers or {})})
        return answer.status, json.loads(answer.body)

    def enter(self, code):
        answer = self.request("POST", "/login", json.dumps({"code": code}).encode())
        if answer.headers["Set-Cookie"]:
            self.cookie = answer.headers["Set-Cookie"].partition(";")[0]
        return answer

    def mint(self, body=b"", headers=None):
        return self.post("/realtime/session", raw=body, headers=headers)

    def state(self, side="deaf"):
        return json.loads(self.request("GET", "/state/" + side).body)

    def wait(self, *phases, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.state()
            if state["phase"] in phases:
                return state
            time.sleep(0.01)
        raise AssertionError("still %s" % self.state()["phase"])

    def record_turn(self, side, data=None):
        status, answer = self.post("/turns", {"side": side})
        assert status == 201, answer
        kind, default = ("audio/wav", wav()) if side == "speaker" else ("video/mp4", VIDEO)
        status, answer = self.post("/turns/%d/recording" % answer["turn"], raw=data or default, kind=kind)
        assert status == 202, answer
        return answer["turn"]

    def speak(self):
        number = self.record_turn("speaker")
        self.wait("idle")
        return number

    def sign(self):
        number = self.record_turn("deaf")
        self.wait("review", "idle")
        return number


class Running(Site):
    """The app on a free port: live against a stub, or mock without one."""

    def __init__(self, stub=None, **options):
        self.saved = []
        options.setdefault("save", self.saved.append)
        while True:
            if stub:
                self.app = server.App(True, MOCK_KEY, stub.base_url, poll_seconds=0.02, **options)
            else:
                self.app = server.App(False, **options)
            if self.app.server.server_address[1] > 10080:  # browsers refuse some ports up to this one
                break
            self.app.close()
        super().__init__(self.app.address)
        threading.Thread(target=self.app.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.app.server.shutdown()
        self.app.close()

    def record(self):
        return self.app.conversation.record()


def until(condition, timeout=10):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("it did not happen in time")
        time.sleep(0.005)


class Case(unittest.TestCase):
    def stub(self, *args, **kwargs):
        stub = LiveStub(*args, **kwargs)
        self.addCleanup(stub.close)
        return stub

    def app(self, stub=None, **options):
        app = Running(stub, **options)
        self.addCleanup(app.close)
        return app

    def folder(self):
        folder = tempfile.mkdtemp(prefix="koehashi-test-")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        return Path(folder)
