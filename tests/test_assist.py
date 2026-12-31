"""The Assist page: how it is served, what it may report, and its rule and browser suites."""

import json
import os
import shutil
import subprocess
import sys
import unittest

from app import assist, events, mock_vendor, server

from . import browser, kit
from .kit import KEY_NAME, MOCK_KEY, ROOT

CODE = "open sesame 1"
PLAIN = ("view", "recognized", "edit", "resign", "type", "cancel", "offer", "reset", "replay_started")


class ServedTests(kit.Case):
    def test_the_page_gets_the_camera_and_nothing_else(self):
        for stub in (None, self.stub()):
            app = self.app(stub)
            page = app.request("GET", "/assist")
            self.assertEqual(page.status, 200)
            self.assertEqual(page.headers["Permissions-Policy"], "camera=(self), microphone=()")
            policy = page.headers["Content-Security-Policy"]
            self.assertIn("connect-src 'self' %s;" % stub.origin if stub else "connect-src 'self';", policy)
            self.assertIn("script-src 'self'; style-src 'self';", policy)
            self.assertIn(b"SIMULATED delivery service \xe2\x80\x94 demo only. No real deliveries or bookings.", page.body)
            for path in assist.FILES:
                answer = app.request("GET", path)
                self.assertEqual((answer.status, answer.headers["Cache-Control"]), (200, "no-store"), path)
                self.assertIn("connect-src 'self';", answer.headers["Content-Security-Policy"])
                for needle in (MOCK_KEY, KEY_NAME, "api.sign-speak", "http://", "https://"):
                    self.assertNotIn(needle.encode(), answer.body, path)

    def test_only_listed_files_are_served(self):
        app = self.app()
        for path in ("/assist/", "/assist/assist.html", "/assist/../server.py", "/assist/%2e%2e/server.py", "/assist/clips/", "/assist/clips/x.mp4",
                     "/assist/clips/greeting.mp4", "/assist/clips/../desk.js"):
            self.assertEqual(app.request("GET", path).status, 404, path)
        self.assertEqual({p.name for p in assist.FOLDER.iterdir() if p.is_file()}, {"assist.html", *assist.FILES.values()})

    def test_a_clip_is_served_when_it_is_there(self):
        folder = self.folder()
        (folder / "clips").mkdir()
        shutil.copy(mock_vendor.CLIP, folder / "clips" / "greeting.mp4")
        (folder / "clips" / "other.mp4").write_bytes(b"x")
        app = self.app(assist_folder=folder)
        answer = app.request("GET", "/assist/clips/greeting.mp4")
        self.assertEqual((answer.status, answer.headers["Content-Type"], answer.body), (200, "video/mp4", mock_vendor.CLIP.read_bytes()))
        self.assertEqual(app.request("GET", "/assist/clips/other.mp4").status, 404)

    def test_the_unreviewed_preview_is_served_only_when_asked_for_on_this_computer(self):
        folder = self.folder()
        (folder / "clips").mkdir()
        shutil.copy(mock_vendor.CLIP, folder / "clips" / "offer_asl.mp4")
        plain, preview = self.app(assist_folder=folder), self.app(assist_folder=folder, clip_preview=True)
        self.assertEqual(plain.request("GET", "/assist/clips/offer_asl.mp4").status, 404)
        self.assertNotIn("clip_preview", json.loads(plain.request("GET", "/realtime/config").body))
        self.assertEqual(preview.request("GET", "/assist/clips/offer_asl.mp4").body, mock_vendor.CLIP.read_bytes())
        self.assertIs(json.loads(preview.request("GET", "/realtime/config").body)["clip_preview"], True)
        self.assertEqual(preview.request("GET", "/assist/clips/other.mp4").status, 404)
        for public in ({"host": "0.0.0.0"}, {"allowed_hosts": ["a.example"]}):
            with self.assertRaisesRegex(ValueError, "only be previewed on this computer"):
                server.App(False, clip_preview=True, **public)

    def test_the_access_code_comes_first(self):
        app = self.app(access_code=CODE)
        page = app.request("GET", "/assist")
        self.assertEqual(page.status, 401)
        self.assertIn(b'id="login"', page.body)
        for path in (*assist.FILES, "/assist/clips/greeting.mp4"):
            self.assertEqual(app.request("GET", path).status, 401, path)
        app.enter(CODE)
        self.assertEqual(app.request("GET", "/assist").status, 200)

    def test_the_real_time_page_links_to_it(self):
        self.assertIn(b'href="/assist"', self.app().request("GET", "/realtime").body)


class EventTests(unittest.TestCase):
    MORE = {"approve": {"edited": True, "source": "signed"}, "clarify": {"reply": "clarify_day"}, "slot_selected": {"slot": 2}, "confirm": {"slot": 1},
            "receipt": {"slot": 1}, "clip_play": {"reply": "greeting"}, "clip_fallback": {"reply": "offer_1", "why": "pending_review"},
            "error": {"reason": "session_limit_reached"}}

    def read(self, name, **fields):
        return events.from_page(json.dumps({"event": "assist." + name, "path": "/assist", **fields}).encode())

    def test_the_listed_events_are_accepted(self):
        wanted = {**{name: {} for name in PLAIN}, **self.MORE}
        self.assertEqual({"assist." + name for name in wanted}, set(events.ASSIST_EVENTS))
        for name, fields in wanted.items():
            self.assertEqual(self.read(name, **fields), ("assist." + name, {"path": "/assist", **fields}))
        self.assertEqual(events.from_page(b'{"event": "consent.given", "path": "/assist"}'), ("consent.given", {"path": "/assist"}))

    def test_they_have_no_place_for_words(self):
        for name, fields in (("approve", {"edited": True, "source": "signed", "text": "x"}), ("edit", {"text": "x"}), ("clarify", {"reply": "my words"}),
                             ("slot_selected", {"slot": 3}), ("slot_selected", {"slot": "1"}), ("slot_selected", {"slot": True}),
                             ("approve", {"edited": True, "source": "my words"}), ("clip_fallback", {"reply": "greeting", "why": "my words"}), ("view", {"path": "/deaf"})):
            with self.assertRaises(ValueError, msg=(name, fields)):
                self.read(name, **fields)
        self.assertEqual(self.read("error", reason="i_typed_this")[1]["reason"], "other")
        self.assertEqual(self.read("error", reason="call_refused_402")[1]["reason"], "call_refused")

    def test_every_event_is_explained(self):
        run = (ROOT / "RUN.md").read_text(encoding="utf-8")
        for name in events.ASSIST_EVENTS:
            self.assertTrue("`%s`" % name in run, name)


class PageTests(unittest.TestCase):
    def run_suite(self, *command):
        done = subprocess.run(command, cwd=str(ROOT), capture_output=True, encoding="utf-8", timeout=400, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_rules(self):
        self.run_suite("node", "--test", str(ROOT / "tests" / "assist.test.mjs"))

    @unittest.skipUnless(browser.find_browser(), "no Chrome or Edge")
    def test_page_in_a_browser(self):
        self.run_suite(sys.executable, "-B", "-m", "tests.browser_assist")


if __name__ == "__main__":
    unittest.main()
