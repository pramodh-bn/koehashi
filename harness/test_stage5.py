"""Tests for the Stage 5 harness and the Stage 5 service.

Pure/local: no docker, no network, no real keys. The red/green proof runs the
harness as a subprocess against an empty stub folder (must fail) and against
stage-5 (must pass). Sample media is local-only; these tests never need it.

    python -m pytest harness/test_stage5.py
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STAGE5 = ROOT / "stage-5"
HARNESS = HERE / "stage5.py"
sys.path.insert(0, str(HERE))
import stage5 as harness  # noqa: E402


def run_harness(stage_dir, port):
    return subprocess.run(
        [sys.executable, str(HARNESS), "--stage-dir", str(stage_dir), "--port", str(port),
         "--skip-browser"], capture_output=True, text=True, timeout=300)


class CaptionRuleTests(unittest.TestCase):
    def test_variant_suffix_and_question_mark(self):
        self.assertEqual(harness.derive_caption("I want to order pizza for dinner tonight V2.mov"),
                         "I want to order pizza for dinner tonight")
        self.assertEqual(harness.derive_caption("How do I get to the store from here_.mov"),
                         "How do I get to the store from here?")
        self.assertEqual(harness.derive_caption("My mom made a cup of coffee in the morning.mov"),
                         "My mom made a cup of coffee in the morning")


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.m = json.loads((STAGE5 / "sample_manifest.json").read_text(encoding="utf-8"))

    def test_captions_match_filenames_and_have_provenance(self):
        for clip in self.m["clips"]:
            self.assertEqual(clip["caption"], harness.derive_caption(clip["file"]))
            self.assertTrue(clip["caption_source"] and clip["caption_note"])
            self.assertEqual(len(clip["sha256"]), 64)

    def test_unlabeled_clip_excluded(self):
        self.assertIn("asl-demo-translation.mp4", [e["file"] for e in self.m["excluded"]])
        self.assertNotIn("asl-demo-translation.mp4", [c["file"] for c in self.m["clips"]])

    def test_no_local_paths_in_manifest(self):
        text = (STAGE5 / "sample_manifest.json").read_text(encoding="utf-8")
        self.assertNotIn(":\\", text)
        self.assertNotIn("Workspace", text)


class LiveFaceCarriedTests(unittest.TestCase):
    """Stage 5 must carry the approved PR #11 live-face behavior unchanged."""

    def test_sdk_bundle_identical_to_stage4(self):
        self.assertEqual((STAGE5 / "lib" / "napster-sdk.js").read_bytes(),
                         (ROOT / "stage-4" / "lib" / "napster-sdk.js").read_bytes())

    def test_server_keeps_every_stage4_line_except_the_direct_thread_start(self):
        # Stage 5 only ADDS hook lines (stage5 routes, capacity gate); the one
        # stage-4 line it replaces is the direct worker-thread start, now gate.submit.
        a = (ROOT / "stage-4" / "server.py").read_text(encoding="utf-8").splitlines()
        b = (STAGE5 / "server.py").read_text(encoding="utf-8").splitlines()
        removed = [l.strip() for l in a if l not in b]
        # two stage-4 lines change: the direct worker start (now gate.submit) and the
        # turn record's last field (gains a trailing comma for the queue field)
        self.assertEqual(removed, ['"created_at": now_iso',
                                   "threading.Thread(target=background_turn_worker, args=(turn_id, input_val), daemon=True).start()"])
        # the live-face block is untouched
        JOINED = chr(10).join(b)
        self.assertIn("function awaitRemoteMedia()", JOINED)
        self.assertIn("faceConnect.addEventListener('click', connectFace)", JOINED)


class RunAllOrderTests(unittest.TestCase):
    """Run-all must submit in step order: the queue is FIFO by arrival, so
    concurrent POSTs made the relayed order (and the summary) nondeterministic."""

    def test_run_all_awaits_each_submission_before_the_next(self):
        page = (STAGE5 / "stage5.py").read_text(encoding="utf-8")
        body = page.split("async function runAll()", 1)[1].split("function nextStep()", 1)[0]
        self.assertNotIn("Promise.all", body)
        submit = body.split("const ids = [];", 1)[1].split("ids.push(", 1)[0]
        self.assertIn("for (let i = 0; i < clips.length; i++)", submit)
        self.assertIn("await fetch('/turns'", submit)


class NoMediaCommittedTests(unittest.TestCase):
    def test_no_sample_media_tracked_or_in_stage_folder(self):
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"],
                             cwd=str(ROOT), capture_output=True, text=True).stdout.splitlines()
        bad = [f for f in out if f.lower().endswith((".mov", ".m4v", ".avi", ".mkv", ".webm"))
               or f.startswith("samples/") or f.startswith("stage-5/samples/")]
        self.assertEqual(bad, [])
        self.assertIn("samples/", (ROOT / ".gitignore").read_text(encoding="utf-8"))


class RedGreenTests(unittest.TestCase):
    def test_red_against_empty_stub(self):
        proc = run_harness(HERE / "testdata" / "stub-stage-5", 18610)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("FAIL check 1", proc.stdout)
        self.assertNotIn("PASS check 2", proc.stdout)

    def test_green_against_stage5(self):
        proc = run_harness(STAGE5, 18620)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("RESULT: 10/10 checks passed", proc.stdout)


if __name__ == "__main__":
    unittest.main()
