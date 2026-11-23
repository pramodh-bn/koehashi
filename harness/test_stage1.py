"""Unit tests for the Stage 1 harness's pure logic (stdlib only).

Run from the repository root:

    python -m unittest discover -s harness -p "test_*.py" -v

These tests cover the RUN.md command extraction and adaptation, the relay
word-for-word normalisation, cost-value renderings, the KEY_TEST.md format
check, the secrets-scan allowance rules, the `sk-` token pattern and output
masking - the parts of the harness that do not need docker or a live service.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import stage1  # noqa: E402


class ParseRunmdTests(unittest.TestCase):
    def test_fenced_block(self):
        runmd = (
            "## Build\n\n"
            "```bash\n"
            "docker build -t mysvc:1 .\n"
            "docker run -d -p 8080:8080 -e PORT=8080 mysvc:1\n"
            "```\n"
        )
        build, run = stage1.parse_runmd_commands(runmd)
        self.assertEqual(build, "docker build -t mysvc:1 .")
        self.assertEqual(run, "docker run -d -p 8080:8080 -e PORT=8080 mysvc:1")

    def test_prompts_continuations_and_chaining(self):
        runmd = (
            "$ docker build -t a/b . && \\\n"
            "> docker run -p 8080:8080 a/b\n"
            "# docker run -p 9999:9999 commented-out\n"
        )
        build, run = stage1.parse_runmd_commands(runmd)
        self.assertEqual(build, "docker build -t a/b .")
        self.assertEqual(run, "docker run -p 8080:8080 a/b")

    def test_missing_commands(self):
        build, run = stage1.parse_runmd_commands("# just prose\n\nrun it somehow\n")
        self.assertIsNone(build)
        self.assertIsNone(run)

    def test_compose_style_is_rejected(self):
        build, run = stage1.parse_runmd_commands("```\ndocker compose up -d\n```\n")
        self.assertIsNone(build)
        self.assertIsNone(run)


class AdaptCommandTests(unittest.TestCase):
    def test_build_tag_added(self):
        cmd, tag = stage1.adapt_build_command("docker build .")
        self.assertEqual(cmd, "docker build . -t koehashi-harness-stage1")
        self.assertEqual(tag, "koehashi-harness-stage1")

    def test_build_tag_kept(self):
        cmd, tag = stage1.adapt_build_command("docker build -t mysvc:1 .")
        self.assertEqual(cmd, "docker build -t mysvc:1 .")
        self.assertEqual(tag, "mysvc:1")

    def test_run_adaptation(self):
        with mock.patch.dict(os.environ, {"NAPSTER_API_KEY": "k" * 32}):
            adapted, port, problem = stage1.adapt_run_command(
                "docker run -p 8080:8080 -e PORT=8080 mysvc:1", 9999)
        self.assertIsNone(problem)
        self.assertEqual(port, "8080")
        tokens = adapted.split()
        self.assertIn("-d", tokens)
        self.assertIn("koehashi-harness-s1", tokens)
        p_index = tokens.index("-p")
        self.assertEqual(tokens[p_index + 1], "9999:8080")
        # keys are passed by plain -e NAME, never with a value on the line
        self.assertIn("NAPSTER_API_KEY", tokens)
        self.assertNotIn("NAPSTER_API_KEY=", adapted)

    def test_run_env_and_name_replaced(self):
        with mock.patch.dict(os.environ, {"SIGNAPSE_API_KEY": "k" * 32}):
            adapted, port, problem = stage1.adapt_run_command(
                "docker run --name my-own-name -e PORT=3000 "
                "-e SIGNAPSE_API_KEY=$SIGNAPSE_API_KEY -p 80:3000 img", 9999)
        self.assertIsNone(problem)
        self.assertEqual(port, "3000")
        tokens = adapted.split()
        name_index = tokens.index("--name")
        self.assertEqual(tokens[name_index + 1], "koehashi-harness-s1")
        p_index = tokens.index("-p")
        self.assertEqual(tokens[p_index + 1], "9999:3000")
        # $VAR form normalised to plain -e NAME (no value on the line)
        self.assertIn("SIGNAPSE_API_KEY", tokens)
        self.assertNotIn("SIGNAPSE_API_KEY=", adapted)
        self.assertNotIn("$SIGNAPSE_API_KEY", adapted)

    def test_run_without_mapping_fails(self):
        adapted, port, problem = stage1.adapt_run_command(
            "docker run -e PORT=8080 img", 9999)
        self.assertIsNone(adapted)
        self.assertIn("port mapping", problem)


class RelayTests(unittest.TestCase):
    def test_exact(self):
        self.assertTrue(stage1.word_for_word(
            "Hi Maya, are you free for lunch on Saturday?",
            "Hi Maya, are you free for lunch on Saturday?"))

    def test_punctuation_and_case(self):
        self.assertTrue(stage1.word_for_word(
            "Hi Maya, are you free for lunch on Saturday?",
            "hi maya are you free for lunch on saturday"))

    def test_changed_word_fails(self):
        self.assertFalse(stage1.word_for_word(
            "Hi Maya, are you free for lunch on Saturday?",
            "Hi Maya, are you free for lunch on Sunday?"))

    def test_added_word_fails(self):
        self.assertFalse(stage1.word_for_word(
            "Hi Maya, are you free for lunch on Saturday?",
            "Sure — Hi Maya, are you free for lunch on Saturday?"))

    def test_dash_only_token_ignored(self):
        self.assertTrue(stage1.word_for_word("— Hi Maya", "Hi Maya"))


class RenderingTests(unittest.TestCase):
    def test_int(self):
        self.assertIn("8", stage1.number_renderings(8))
        self.assertIn("8.0", stage1.number_renderings(8))

    def test_float(self):
        self.assertIn("7.5", stage1.number_renderings(7.5))

    def test_non_number(self):
        self.assertEqual([], stage1.number_renderings(None))


class KeyTestMdTests(unittest.TestCase):
    def write_stage(self, text):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        stage = Path(tmp.name)
        (stage / "KEY_TEST.md").write_text(text, encoding="utf-8")
        return stage1.Harness(stage, 18080)

    def test_valid(self):
        harness = self.write_stage(
            "# Sign-Speak key test — 2026-11-22\n"
            "- key_obtained: no\n"
            "- text_returned: no\n"
            "- text_correct: not_applicable\n"
            '- text_returned_was: "none"\n'
            "- minutes_spent: 5\n"
            "- verdict: fail\n"
        )
        ok, _detail = harness.check_5_key_test_md()
        self.assertTrue(ok)

    def test_missing_field(self):
        harness = self.write_stage(
            "# Sign-Speak key test — 2026-11-22\n"
            "- key_obtained: yes\n"
            "- verdict: pass\n"
        )
        ok, detail = harness.check_5_key_test_md()
        self.assertFalse(ok)
        self.assertIn("text_returned", detail)

    def test_minutes_over_30(self):
        harness = self.write_stage(
            "# Sign-Speak key test — 2026-11-22\n"
            "- key_obtained: no\n"
            "- text_returned: no\n"
            "- text_correct: not_applicable\n"
            '- text_returned_was: "none"\n'
            "- minutes_spent: 45\n"
            "- verdict: fail\n"
        )
        ok, detail = harness.check_5_key_test_md()
        self.assertFalse(ok)
        self.assertIn("30", detail)

    def test_header_required(self):
        harness = self.write_stage(
            "- key_obtained: no\n"
            "- text_returned: no\n"
            "- text_correct: not_applicable\n"
            '- text_returned_was: "none"\n'
            "- minutes_spent: 5\n"
            "- verdict: fail\n"
        )
        ok, _detail = harness.check_5_key_test_md()
        self.assertFalse(ok)

    def test_missing_file(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ok, _detail = stage1.Harness(Path(tmp.name), 18080).check_5_key_test_md()
        self.assertFalse(ok)


class NameAllowanceTests(unittest.TestCase):
    def check(self, relative, filename, line):
        return stage1.Harness.name_allowed(relative, Path(filename), line)

    def test_runmd_allowed(self):
        ok, _why = self.check("stage-1/RUN.md", "RUN.md",
                              "docker run -e NAPSTER_API_KEY mysvc")
        self.assertTrue(ok)

    def test_server_env_reading_allowed(self):
        ok, _why = self.check("stage-1/app.py", "app.py",
                              'key = os.environ["NAPSTER_API_KEY"]')
        self.assertTrue(ok)

    def test_dockerfile_env_allowed(self):
        ok, _why = self.check("stage-1/Dockerfile", "Dockerfile",
                              "ENV NAPSTER_API_KEY=")
        self.assertTrue(ok)

    def test_server_comment_allowed(self):
        ok, _why = self.check("stage-1/app.py", "app.py",
                              "# set NAPSTER_API_KEY at runtime")
        self.assertTrue(ok)

    def test_client_dir_rejected(self):
        ok, _why = self.check("stage-1/static/app.js", "app.js",
                              "const k = process.env.NAPSTER_API_KEY")
        self.assertFalse(ok)

    def test_client_ext_rejected(self):
        ok, _why = self.check("stage-1/index.html", "index.html",
                              "NAPSTER_API_KEY")
        self.assertFalse(ok)

    def test_markdown_rejected(self):
        ok, _why = self.check("stage-1/README.md", "README.md",
                              "set NAPSTER_API_KEY")
        self.assertFalse(ok)

    def test_plain_server_string_rejected(self):
        ok, _why = self.check("stage-1/app.py", "app.py",
                              'k = "NAPSTER_API_KEY"')
        self.assertFalse(ok)

    def test_env_example_template_allowed(self):
        ok, _why = self.check(".env.example", ".env.example",
                              "NAPSTER_API_KEY=")
        self.assertTrue(ok)

    def test_env_example_with_value_rejected(self):
        ok, _why = self.check(".env.example", ".env.example",
                              "NAPSTER_API_KEY=sk-abc123456789")
        self.assertFalse(ok)


class SecretPatternTests(unittest.TestCase):
    def test_real_key_material_matches(self):
        self.assertTrue(stage1.SK_TOKEN_RE.search(" Authorization: sk-proj-Abc123XyZ456"))

    def test_css_class_does_not_match(self):
        self.assertFalse(stage1.SK_TOKEN_RE.search("class=\"mask-overlay\""))

    def test_short_fragment_does_not_match(self):
        self.assertFalse(stage1.SK_TOKEN_RE.search("sk-ab12"))

    def test_mask_replaces_live_value(self):
        with mock.patch.dict(os.environ, {"SIGNAPSE_API_KEY": "SecretValue123456"}):
            self.assertNotIn("SecretValue123456",
                              stage1.mask("token SecretValue123456 end"))
            self.assertIn("***", stage1.mask("token SecretValue123456 end"))

    def test_mask_replaces_env_assignment(self):
        self.assertEqual("-e NAPSTER_API_KEY=***",
                         stage1.mask("-e NAPSTER_API_KEY=abcdef123456"))


if __name__ == "__main__":
    unittest.main()