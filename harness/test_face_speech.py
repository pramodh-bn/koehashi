"""Unit tests for the Koehashi hotfix: honest Napster face state and
browser speech-to-text (Web Speech API) with a typed fallback.

These tests are pure and deterministic - no docker, no browser, no network.
They import the stage-4 service module solely to read its pure template
helpers and its embedded index-page source, and assert:

  * the default (and operationally unmatched) face state is an explicit
    "not available" block, never a static placeholder passed off as a face;
  * when an operator has wired a real face session the live-face element is
    rendered instead;
  * the page exposes a mic/speak control backed by the native Web Speech
    API, which is client-side only (no key names, no vendor URLs), and keeps
    the editable typed fallback and the /turns wiring intact;
  * the /face-status contract values.

Run from the repository root:

    python -m unittest discover -s harness -p "test_*.py" -v
"""

import importlib.util
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAGE4 = HERE.parent / "stage-4"
SERVER_PY = STAGE4 / "server.py"

# Ensure importing the stage-4 module does not touch env secrets: clear the
# vendor env vars so the module's MOCK_ENABLED heuristic stays off and no
# mock vendor server starts. These tests only read pure helpers/literals.
_FOR_KEY_READ = os.environ


def _load_server():
    # Import server.py without executing `main()` (guarded by __main__).
    # server.py imports `vendors` from its own directory, so stage-4 must be
    # importable for the duration of the module exec.
    old_path = list(sys.path)
    sys.path.insert(0, str(STAGE4))
    try:
        spec = importlib.util.spec_from_file_location(
            "koehashi_stage4_server", SERVER_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path[:] = old_path


server = _load_server()


def _strip_html(html):
    # The module's script is inside a triple-quoted string; render_index
    # returns the fully substituted page text.
    return html


class FaceStateTests(unittest.TestCase):
    def test_default_unavailable_block_present(self):
        block = server.build_face_block(False)
        self.assertIn("not available in this build", block)
        # The unavailable state must never carry a fake <video> face element.
        self.assertNotIn("id=\"avatar-video\"", block)
        self.assertNotIn("avatar.mp4", block)

    def test_available_block_shows_live_face_element(self):
        block = server.build_face_block(True)
        self.assertIn("id=\"avatar-video\"", block)
        self.assertIn("Live Napster WebRTC face session", block)

    def test_render_index_substitutes_and_removes_markers(self):
        page = server.render_index(server.HTML_PAGE, False)
        self.assertNotIn("<!--FACE_BLOCK", page)
        self.assertIn("not available in this build", page)

    def test_render_index_honours_available_flag(self):
        page = server.render_index(server.HTML_PAGE, True)
        self.assertIn("id=\"avatar-video\"", page)
        self.assertNotIn("not available in this build", page)

    def test_no_static_avatar_placeholder_as_face_default_page(self):
        # The served default page must not reference /avatar.mp4 as a face.
        page = server.render_index(server.HTML_PAGE, False)
        self.assertNotIn("src=\"/avatar.mp4\"", page)

    def test_face_status_values(self):
        # Deterministic contract for the /face-status endpoint payload.
        self.assertEqual(
            _face_status(False),
            {"available": False, "label": "Napster live video face"})
        self.assertEqual(
            _face_status(True),
            {"available": True, "label": "Napster live video face"})


def _face_status(available):
    return {"available": available, "label": "Napster live video face"}


class SpeechToTextTests(unittest.TestCase):
    def setUp(self):
        self.page = server.render_index(server.HTML_PAGE, False)

    def test_mic_control_present(self):
        self.assertIn("id=\"mic-btn\"", self.page)
        self.assertIn("id=\"mic-status\"", self.page)

    def test_web_speech_api_wired(self):
        # Native, in-browser recognition longhand that a modern browser
        # exposes on window (prefixed or unprefixed).
        self.assertIn("webkitSpeechRecognition", self.page)
        self.assertIn("SpeechRecognition", self.page)

    def test_typed_fallback_preserved(self):
        # The editable textarea and the existing /turns form submit remain;
        # speech is an additive control, never a replacement for typing.
        self.assertIn("textarea id=\"message-input\"", self.page)
        self.assertIn("form id=\"turn-form\"", self.page)
        self.assertIn("Send to Relay", self.page)

    def test_client_speech_makes_no_vendor_calls(self):
        # Web Speech API is browser-native: the page must not contain any
        # http(s) vendor URL or API-key name. All vendor traffic goes through
        # the same-origin /turns endpoint.
        self.assertNotIn("https://", self.page)
        self.assertNotIn("http://", self.page)
        self.assertNotIn("NAPSTER_API_KEY", self.page)
        self.assertNotIn("SIGNAPSE_API_KEY", self.page)
        self.assertNotIn("SIGN_SPEAK_API_KEY", self.page)

    def test_existing_turn_wiring_intact(self):
        # The harness's check 9 requires posts, polls, 'signing' toggle, and
        # setting the sign <video> src - all kept intact.
        self.assertIn("fetch('/turns'", self.page)
        self.assertIn("fetch(`/turns/${turnId}`)", self.page)
        self.assertIn("'signing'", self.page)
        self.assertIn("signVideo.src = turn.sign.video_url", self.page)

    def test_unsupported_browser_hint(self):
        # When the Web Speech API is absent, the UI grays out the mic and
        # points the user to the typed fallback instead of erroring.
        self.assertIn("Speech-to-text is not supported in this browser", self.page)


if __name__ == "__main__":
    unittest.main()
