"""Adversarial unit tests for the Stage 1 harness (stdlib only).

Run from the repository root:

    python -m unittest discover -s harness -p "test_*.py" -v

These tests target the false-pass paths found in review of d4703ef:
check 3 accepting separate unstructured log lines, check 5 accepting a
contradictory verdict, check 6's credential-scan allowance, and the sk-
shape. They cover the RUN.md command extraction and adaptation, the relay
word-for-word normalisation, the KEY_TEST.md verdict matrix, the Signapse
JSON-record validation, the secrets-scan allowance rules, the sk- token
shape, output masking, and an end-to-end scan over a fabricated stage dir.
No docker, service or browser is needed.

Note: the string fixtures below assemble key-shaped tokens at runtime
through a helper call, because CPython constant-folds plain literal
concatenation, and this file is itself scanned by check 6, whose
credential-material tier allows nothing anywhere - not for this file, and
not for its own compiled bytecode in __pycache__.
"""

import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import stage1  # noqa: E402

# Variable-name literals used to build assignment-shaped fixture strings:
# this file must not contain a literal `NAME=`-shaped string of its own.
NAP = "NAPSTER_API_KEY"
SIG = "SIGNAPSE_API_KEY"
SPK = "SIGN_SPEAK_API_KEY"


def assemble(prefix, tail):
    """Assemble a key-shaped fixture token at runtime (a function call is
    never constant-folded, so the source and the .pyc hold only the
    harmless fragments)."""
    return prefix + tail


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
        self.assertEqual(tokens[tokens.index("-p") + 1], "9999:8080")
        # keys are passed by plain -e NAME, never with a value on the line
        self.assertIn(NAP, tokens)
        self.assertNotIn(NAP + "=", adapted)

    def test_run_env_and_name_replaced(self):
        with mock.patch.dict(os.environ, {"SIGNAPSE_API_KEY": "k" * 32}):
            adapted, port, problem = stage1.adapt_run_command(
                "docker run --name my-own-name -e PORT=3000 "
                "-e SIGNAPSE_API_KEY=$SIGNAPSE_API_KEY -p 80:3000 img", 9999)
        self.assertIsNone(problem)
        self.assertEqual(port, "3000")
        tokens = adapted.split()
        self.assertEqual(tokens[tokens.index("--name") + 1], "koehashi-harness-s1")
        self.assertEqual(tokens[tokens.index("-p") + 1], "9999:3000")
        # $VAR form normalised to plain -e NAME (no value on the line)
        self.assertIn(SIG, tokens)
        self.assertNotIn(SIG + "=", adapted)
        self.assertNotIn("$SIGNAPSE_API_KEY", adapted)

    def test_run_without_mapping_fails(self):
        adapted, _port, problem = stage1.adapt_run_command(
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


class SignapseRecordTests(unittest.TestCase):
    TURN = {
        "turn_id": "t_1",
        "relay_text": "Hi Maya, are you free for lunch on Saturday?",
        "video_url": "/turns/t_1/sign.mp4",
        "signapse_seconds": 8,
    }

    def valid_record(self):
        return {
            "turn_id": "t_1",
            "vendor": "signapse",
            "request_text": "Hi Maya, are you free for lunch on Saturday?",
            "video_ref": "/turns/t_1/sign.mp4",
            "billed_seconds": 8,
        }

    def test_valid_record_passes(self):
        self.assertEqual([], stage1.validate_signapse_record(
            self.valid_record(), self.TURN))

    def test_valid_record_with_basename_and_float(self):
        record = self.valid_record()
        record["video_ref"] = "sign.mp4"
        record["billed_seconds"] = 8.0
        self.assertEqual([], stage1.validate_signapse_record(
            record, self.TURN))

    def test_wrong_request_text_rejected(self):
        record = self.valid_record()
        record["request_text"] = "WRONG"
        problems = stage1.validate_signapse_record(record, self.TURN)
        self.assertTrue(any("request_text" in p for p in problems))

    def test_input_instead_of_relay_text_rejected(self):
        record = self.valid_record()
        record["request_text"] = "Hi Maya, are you free for lunch on Sunday?"
        self.assertNotEqual([], stage1.validate_signapse_record(
            record, self.TURN))

    def test_wrong_billed_seconds_rejected(self):
        record = self.valid_record()
        record["billed_seconds"] = 9
        problems = stage1.validate_signapse_record(record, self.TURN)
        self.assertTrue(any("billed_seconds" in p for p in problems))

    def test_wrong_video_ref_rejected(self):
        record = self.valid_record()
        record["video_ref"] = "/turns/t_99/sign.mp4"
        problems = stage1.validate_signapse_record(record, self.TURN)
        self.assertTrue(any("video_ref" in p for p in problems))

    def test_review_probe_log_rejected(self):
        # the exact false-pass log from the review: three separate
        # unstructured lines, one of them with the wrong request text
        log = "\n".join([
            "t_1 Signapse request text: WRONG",
            "t_1 relay_text: Hi Maya, are you free for lunch on Saturday?",
            "t_1 /turns/t_1/sign.mp4 8",
        ])
        problems = stage1.validate_turn_records(log, [self.TURN])
        self.assertEqual(1, len(problems))
        self.assertIn("no structured Signapse record", problems[0])

    def test_valid_jsonl_log_accepted(self):
        log = json.dumps(self.valid_record())
        self.assertEqual([], stage1.validate_turn_records(log, [self.TURN]))

    def test_non_json_lines_are_not_records(self):
        log = "%s\nnot json at all" % json.dumps(self.valid_record())
        self.assertEqual(1, len(stage1.find_json_records(log)))

    def test_second_turn_record_is_validated(self):
        record = self.valid_record()
        turn2 = dict(self.TURN)
        turn2.update({"turn_id": "t_2",
                      "relay_text": "The train leaves at six in the morning.",
                      "video_url": "/turns/t_2/sign.mp4",
                      "signapse_seconds": 7})
        record2 = {"turn_id": "t_2", "vendor": "signapse",
                   "request_text": turn2["relay_text"],
                   "video_ref": "/turns/t_2/sign.mp4",
                   "billed_seconds": 7}
        log = "\n".join([json.dumps(record), json.dumps(record2)])
        self.assertEqual([], stage1.validate_turn_records(
            log, [self.TURN, turn2]))

    def test_second_turn_missing_record_rejected(self):
        log = json.dumps(self.valid_record())
        turn2 = dict(self.TURN)
        turn2["turn_id"] = "t_2"
        problems = stage1.validate_turn_records(log, [self.TURN, turn2])
        self.assertEqual(1, len(problems))
        self.assertIn("t_2", problems[0])

    def test_second_turn_record_for_other_text_rejected(self):
        turn2 = dict(self.TURN)
        turn2.update({"turn_id": "t_2",
                      "relay_text": "The train leaves at six in the morning.",
                      "video_url": "/turns/t_2/sign.mp4",
                      "signapse_seconds": 7})
        record2 = {"turn_id": "t_2", "vendor": "signapse",
                   # copied from turn 1, not turn 2's text
                   "request_text": self.TURN["relay_text"],
                   "video_ref": "/turns/t_2/sign.mp4",
                   "billed_seconds": 7}
        problems = stage1.validate_turn_records(json.dumps(record2), [turn2])
        self.assertTrue(any("request_text" in p for p in problems))


class KeyTestMdTests(unittest.TestCase):
    def write_stage(self, extra_lines=None, blank_between=False, **overrides):
        fields = {
            "key_obtained": "no",
            "text_returned": "no",
            "text_correct": "not_applicable",
            "text_returned_was": "none",
            "minutes_spent": "5",
            "verdict": "fail",
        }
        fields.update(overrides)
        lines = ["# Sign-Speak key test — 2026-11-22"]
        for key, value in fields.items():
            if blank_between:
                lines.append("")
            if key == "text_returned_was":
                lines.append('-%s: "%s"' % (key, value))
            else:
                lines.append("-%s: %s" % (key, value))
        lines.extend(extra_lines or [])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        stage = Path(tmp.name)
        (stage / "KEY_TEST.md").write_text("\n".join(lines) + "\n",
                                           encoding="utf-8")
        return stage1.Harness(stage, 18080)

    def test_committed_shape_passes(self):
        ok, _detail = self.write_stage().check_5_key_test_md()
        self.assertTrue(ok)

    def test_extra_prose_line_rejected(self):
        # reviewer-agy's observation: the committed file carried an extra
        # "Outcome:" line beyond the section 8 fields; only the title and
        # the six fields may appear
        harness = self.write_stage(extra_lines=[
            "Outcome: access pending, no key available, so the recognition "
            "request was not attempted."])
        ok, detail = harness.check_5_key_test_md()
        self.assertFalse(ok)
        self.assertIn("outside the section 8 format", detail)
        self.assertIn("Outcome:", detail)

    def test_extra_note_after_fields_rejected(self):
        harness = self.write_stage(extra_lines=["Notes: see the spec for details"])
        ok, detail = harness.check_5_key_test_md()
        self.assertFalse(ok)
        self.assertIn("outside the section 8 format", detail)

    def test_duplicate_field_rejected(self):
        harness = self.write_stage(
            extra_lines=["- verdict: fail"])
        ok, detail = harness.check_5_key_test_md()
        self.assertFalse(ok)
        self.assertIn("repeats", detail)
        self.assertIn("verdict", detail)

    def test_blank_lines_are_formatting_and_allowed(self):
        ok, _detail = self.write_stage(blank_between=True).check_5_key_test_md()
        self.assertTrue(ok)

    def test_second_title_line_rejected(self):
        harness = self.write_stage(
            extra_lines=["# Sign-Speak key test — 2026-11-22"])
        ok, detail = harness.check_5_key_test_md()
        self.assertFalse(ok)
        self.assertIn("outside the section 8 format", detail)

    def test_pass_without_key_rejected(self):
        # the reviewer's probe: key_obtained no, verdict pass
        ok, detail = self.write_stage(verdict="pass").check_5_key_test_md()
        self.assertFalse(ok)
        self.assertIn("verdict pass requires", detail)

    def test_pass_without_returned_text_rejected(self):
        harness = self.write_stage(key_obtained="yes", text_returned="no",
                                    verdict="pass")
        ok, _detail = harness.check_5_key_test_md()
        self.assertFalse(ok)

    def test_all_yes_with_fail_verdict_rejected(self):
        harness = self.write_stage(
            key_obtained="yes", text_returned="yes", text_correct="yes",
            text_returned_was="some sentence", verdict="fail")
        ok, detail = harness.check_5_key_test_md()
        self.assertFalse(ok)
        self.assertIn("contradicts", detail)

    def test_full_pass_accepted(self):
        harness = self.write_stage(
            key_obtained="yes", text_returned="yes", text_correct="yes",
            text_returned_was="Hello there", verdict="pass")
        ok, _detail = harness.check_5_key_test_md()
        self.assertTrue(ok)

    def test_correct_text_with_fail_verdict_accepted(self):
        harness = self.write_stage(
            key_obtained="yes", text_returned="yes", text_correct="no",
            text_returned_was="Hello there", verdict="fail")
        ok, _detail = harness.check_5_key_test_md()
        self.assertTrue(ok)

    def test_key_yes_text_no_consistency(self):
        harness = self.write_stage(
            key_obtained="yes", text_returned="no", text_correct="yes")
        ok, _detail = harness.check_5_key_test_md()
        self.assertFalse(ok)

    def test_key_no_text_returned_rejected(self):
        harness = self.write_stage(
            key_obtained="no", text_returned="yes", text_correct="yes",
            text_returned_was="Hello there", verdict="pass")
        ok, _detail = harness.check_5_key_test_md()
        self.assertFalse(ok)

    def test_was_none_with_returned_text_rejected(self):
        harness = self.write_stage(
            key_obtained="yes", text_returned="yes", text_correct="yes",
            text_returned_was="none", verdict="pass")
        ok, _detail = harness.check_5_key_test_md()
        self.assertFalse(ok)

    def test_was_quoted_with_no_text_rejected(self):
        harness = self.write_stage(
            key_obtained="no", text_returned="no",
            text_correct="not_applicable", text_returned_was="Hello there",
            verdict="fail")
        ok, _detail = harness.check_5_key_test_md()
        self.assertFalse(ok)

    def test_minutes_over_30_rejected(self):
        ok, detail = self.write_stage(minutes_spent="45").check_5_key_test_md()
        self.assertFalse(ok)
        self.assertIn("30", detail)

    def test_header_required(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        text = ("-key_obtained: no\n-text_returned: no\n"
                "-text_correct: not_applicable\n-text_returned_was: \"none\"\n"
                "-minutes_spent: 5\n-verdict: fail\n")
        (Path(tmp.name) / "KEY_TEST.md").write_text(text, encoding="utf-8")
        ok, _detail = stage1.Harness(Path(tmp.name), 18080).check_5_key_test_md()
        self.assertFalse(ok)

    def test_missing_file(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ok, _detail = stage1.Harness(Path(tmp.name), 18080).check_5_key_test_md()
        self.assertFalse(ok)


class NameAllowanceTests(unittest.TestCase):
    def check(self, repo_relative, name, line):
        return stage1.name_mention_allowed(name, repo_relative,
                                           Path(repo_relative), line)

    def test_server_env_read_allowed(self):
        ok, _why = self.check("stage-1/app.py", "NAPSTER_API_KEY",
                              'k = os.environ["NAPSTER_API_KEY"]')
        self.assertTrue(ok)

    def test_getenv_allowed(self):
        ok, _why = self.check("stage-1/app.go", "SIGNAPSE_API_KEY",
                              'k := os.Getenv("SIGNAPSE_API_KEY")')
        self.assertTrue(ok)

    def test_js_env_read_allowed_server_side(self):
        ok, _why = self.check("stage-1/server.js", "SIGNAPSE_API_KEY",
                              "const k = process.env.SIGNAPSE_API_KEY;")
        self.assertTrue(ok)

    def test_review_probe_comment_not_allowed(self):
        # the reviewer's probe: a name printed by executable code, allowed
        # before only because of a trailing "# env" comment
        ok, _why = self.check("stage-1/app.py", "NAPSTER_API_KEY",
                              'print("NAPSTER_API_KEY") # env')
        self.assertFalse(ok)

    def test_markdown_prose_not_allowed(self):
        ok, _why = self.check("stage-1/README.md", "NAPSTER_API_KEY",
                              "set NAPSTER_API_KEY in your environment")
        self.assertFalse(ok)

    def test_runmd_prose_not_allowed(self):
        ok, _why = self.check("stage-1/RUN.md", "NAPSTER_API_KEY",
                              "set NAPSTER_API_KEY in your shell before running")
        self.assertFalse(ok)

    def test_runmd_docker_flag_allowed(self):
        ok, _why = self.check("stage-1/RUN.md", "NAPSTER_API_KEY",
                              "docker run -e NAPSTER_API_KEY mysvc")
        self.assertTrue(ok)

    def test_runmd_env_flag_allowed(self):
        ok, _why = self.check("stage-1/RUN.md", "NAPSTER_API_KEY",
                              "docker run --env=NAPSTER_API_KEY mysvc")
        self.assertTrue(ok)

    def test_runmd_empty_assignment_allowed(self):
        ok, _why = self.check("stage-1/RUN.md", NAP,
                              NAP + "=")
        self.assertTrue(ok)

    def test_dockerfile_env_allowed(self):
        ok, _why = self.check("stage-1/Dockerfile", NAP,
                              "ENV " + NAP + "=")
        self.assertTrue(ok)

    def test_dockerfile_arg_rejected(self):
        ok, _why = self.check("stage-1/Dockerfile", "NAPSTER_API_KEY",
                              "ARG NAPSTER_API_KEY")
        self.assertFalse(ok)

    def test_client_env_read_rejected(self):
        ok, _why = self.check("stage-1/static/app.js", "NAPSTER_API_KEY",
                              "const k = process.env.NAPSTER_API_KEY;")
        self.assertFalse(ok)

    def test_client_html_rejected(self):
        ok, _why = self.check("stage-1/index.html", "NAPSTER_API_KEY",
                              "NAPSTER_API_KEY")
        self.assertFalse(ok)

    def test_env_template_empty_allowed(self):
        ok, _why = self.check(".env.example", NAP,
                              NAP + "=")
        self.assertTrue(ok)

    def test_env_template_with_comment_allowed(self):
        ok, _why = self.check(".env.example", NAP,
                              NAP + "= # set at runtime")
        self.assertTrue(ok)

    def test_shell_reference_allowed(self):
        ok, _why = self.check("stage-1/deploy.sh", "SIGNAPSE_API_KEY",
                              'docker run -e SIGNAPSE_API_KEY="$SIGNAPSE_API_KEY" m')
        self.assertTrue(ok)

    def test_plain_server_string_rejected(self):
        ok, _why = self.check("stage-1/app.py", "NAPSTER_API_KEY",
                              'print("NAPSTER_API_KEY")')
        self.assertFalse(ok)

    def test_server_comment_rejected(self):
        # comments are no longer an allowance
        ok, _why = self.check("stage-1/app.py", "NAPSTER_API_KEY",
                              "# set NAPSTER_API_KEY at runtime")
        self.assertFalse(ok)


class AssignmentLiteralTests(unittest.TestCase):
    NAME = "NAPSTER_API_KEY"

    def test_literal_assignment_flagged(self):
        # the reviewer's probe: a literal credential value, which must be
        # credential material in any file, RUN.md included
        line = self.NAME + "=" + "actual-secret"
        self.assertEqual("actual-secret",
                         stage1.assignment_literal(self.NAME, line))

    def test_colon_assignment_flagged(self):
        line = self.NAME + ": " + "actual-secret"
        self.assertEqual("actual-secret",
                         stage1.assignment_literal(self.NAME, line))

    def test_env_reference_not_flagged(self):
        line = self.NAME + "=${" + self.NAME + "}"
        self.assertIsNone(stage1.assignment_literal(self.NAME, line))

    def test_percent_reference_not_flagged(self):
        line = self.NAME + "=%OTHER%"
        self.assertIsNone(stage1.assignment_literal(self.NAME, line))

    def test_env_reading_value_not_flagged(self):
        line = self.NAME + ": str = os.environ[\"X\"]"
        self.assertIsNone(stage1.assignment_literal(self.NAME, line))

    def test_empty_assignment_not_flagged(self):
        line = self.NAME + "="
        self.assertIsNone(stage1.assignment_literal(self.NAME, line))

    def test_plain_mention_not_flagged(self):
        line = "use " + self.NAME + " from the dashboard"
        self.assertIsNone(stage1.assignment_literal(self.NAME, line))


class SecretPatternTests(unittest.TestCase):
    def test_real_key_material_matches(self):
        token = "Authorization: " + assemble("sk-", "proj-Abc123XyZ456")
        self.assertTrue(stage1.SK_TOKEN_RE.search(token))

    def test_short_key_token_matches(self):
        self.assertTrue(stage1.SK_TOKEN_RE.search(assemble("sk-", "abc123")))

    def test_underscore_key_token_matches(self):
        self.assertTrue(stage1.SK_TOKEN_RE.search(assemble("sk_", "live_abc12")))

    def test_css_class_does_not_match(self):
        self.assertFalse(stage1.SK_TOKEN_RE.search('class="mask-overlay"'))

    def test_task_word_does_not_match(self):
        self.assertFalse(stage1.SK_TOKEN_RE.search("task-oriented"))

    def test_risk_word_does_not_match(self):
        self.assertFalse(stage1.SK_TOKEN_RE.search("risk-analysis"))

    def test_tight_prefix_does_not_match(self):
        self.assertFalse(stage1.SK_TOKEN_RE.search("desk-mounted"))

    def test_mask_replaces_live_value(self):
        with mock.patch.dict(os.environ, {"SIGNAPSE_API_KEY": "SecretValue123456"}):
            self.assertNotIn("SecretValue123456",
                              stage1.mask("token SecretValue123456 end"))
            self.assertIn("***", stage1.mask("token SecretValue123456 end"))

    def test_mask_replaces_env_assignment(self):
        self.assertEqual("-e TEST_VAR=***",
                         stage1.mask("-e TEST_VAR=abcdef123456"))


class RequestOriginTests(unittest.TestCase):
    """The check 9 same-origin false pass from the re-review: string
    prefix matching accepted http://127.0.0.1:<port>@vendor.example/collect
    even though its actual host is vendor.example."""

    PORT = 18080

    def test_same_origin_allowed(self):
        for url in ("http://127.0.0.1:18080/turns",
                    "http://127.0.0.1:18080/",
                    "http://127.0.0.1:18080/turns/t_1/sign.mp4",
                    "http://127.0.0.1:18080/turns?limit=50&offset=0",
                    "http://127.0.0.1:18080/app.js"):
            self.assertIsNone(stage1.request_origin_problem(url, self.PORT),
                              url)

    def test_browser_internal_allowed(self):
        for url in ("data:text/plain,hi", "blob:https://example.com/x",
                    "about:blank"):
            self.assertIsNone(stage1.request_origin_problem(url, self.PORT),
                              url)

    def test_userinfo_trick_is_cross_origin(self):
        # string-prefix-matches the service base, but the real host is
        # vendor.example - the exact probe from the re-review
        url = "http://127.0.0.1:%d@vendor.example/collect" % self.PORT
        self.assertTrue(url.startswith("http://127.0.0.1:%d" % self.PORT))
        problem = stage1.request_origin_problem(url, self.PORT)
        self.assertIsNotNone(problem)
        self.assertIn("cross-origin", problem)
        self.assertIn("vendor.example", problem)

    def test_lookalike_host_is_cross_origin(self):
        problem = stage1.request_origin_problem(
            "http://127.0.0.1.evil.com/collect", self.PORT)
        self.assertIsNotNone(problem)

    def test_other_port_is_cross_origin(self):
        problem = stage1.request_origin_problem(
            "http://127.0.0.1:18081/turns", self.PORT)
        self.assertIsNotNone(problem)

    def test_default_port_is_not_the_service_port(self):
        # no explicit port: http means effective port 80, not 18080
        self.assertIsNotNone(stage1.request_origin_problem(
            "http://127.0.0.1/turns", self.PORT))
        # https to the service port is still cross-origin (scheme differs)
        self.assertIsNotNone(stage1.request_origin_problem(
            "https://127.0.0.1:%d/turns" % self.PORT, self.PORT))
        # https default port 443 likewise
        self.assertIsNotNone(stage1.request_origin_problem(
            "https://127.0.0.1/collect", self.PORT))

    def test_other_schemes_rejected(self):
        for url in ("file:///etc/passwd", "ftp://127.0.0.1/x", "//x/", ""):
            self.assertIsNotNone(
                stage1.request_origin_problem(url, self.PORT), url)


class FakeWebSocket(object):
    """Scripted WebSocket for drain tests: returns queued frames, then
    times out forever, like a DevTools socket with no traffic."""

    def __init__(self, frames):
        self.frames = list(frames)
        self.timeouts = []

    def send_text(self, text):
        pass

    def recv_text(self):
        if self.frames:
            frame = self.frames.pop(0)
            if isinstance(frame, Exception):
                raise frame
            return frame
        raise socket.timeout()

    def set_recv_timeout(self, seconds):
        self.timeouts.append(seconds)

    def restore_recv_timeout(self):
        self.timeouts.append(stage1.WebSocket.DEFAULT_RECV_TIMEOUT_S)

    def close(self):
        pass


def request_event(url):
    return {"method": "Network.requestWillBeSent",
            "params": {"request": {"url": url}, "requestId": "r"}}


class DrainEventsTests(unittest.TestCase):
    """The delayed-request false pass from the re-review: events that
    arrive after the last command response were never read. The final
    drain must keep reading through a quiet window and collect them."""

    def test_drain_collects_delayed_events(self):
        frames = [json.dumps({"id": 999, "result": {}}),   # stale response
                  socket.timeout(),
                  json.dumps(request_event("http://127.0.0.1:18080/turns"))]
        ws = FakeWebSocket(frames)
        cdp = stage1.CDP(ws)
        before = len(cdp.events)
        collected = cdp.drain_events(quiet_s=0.05, max_s=0.5)
        self.assertEqual(1, collected)
        self.assertEqual(before + 1, len(cdp.events))
        self.assertEqual("Network.requestWillBeSent", cdp.events[-1]["method"])
        # the socket timeout is shortened for the drain and restored after
        self.assertIn(0.5, ws.timeouts)
        self.assertIn(stage1.WebSocket.DEFAULT_RECV_TIMEOUT_S, ws.timeouts)

    def test_drain_quits_after_quiet_window(self):
        # no frames at all: the drain must end after the quiet window,
        # not hang until the max bound
        ws = FakeWebSocket([])
        start = time.monotonic()
        collected = stage1.CDP(ws).drain_events(quiet_s=0.1, max_s=30)
        elapsed = time.monotonic() - start
        self.assertEqual(0, collected)
        self.assertLess(elapsed, 5, "drain should quit after quiet_s")


class NetworkProblemsTests(unittest.TestCase):
    """The harness-level network assertion: cross-origin classification
    by parsed origin, and key checks on every request url - a same-origin
    query string carrying a live key value must still be flagged."""

    def make_harness(self):
        return stage1.Harness(Path("harness/testdata/stub-stage-1"), 18080)

    def test_same_origin_only(self):
        cdp = stage1.CDP(FakeWebSocket([]))
        cdp.events = [request_event("http://127.0.0.1:18080/turns"),
                      request_event("http://127.0.0.1:18080/turns/t_1/sign.mp4")]
        self.assertEqual([], self.make_harness().network_problems(cdp))

    def test_delayed_cross_origin_event_flagged(self):
        # the event only arrives after the flow (drained post-run);
        # the assertion must still flag it
        cdp = stage1.CDP(FakeWebSocket([]))
        cdp.events = [request_event("http://127.0.0.1:18080/turns"),
                      request_event("https://vendor.example/collect?t=1.5")]
        problems = self.make_harness().network_problems(cdp)
        self.assertEqual(1, len(problems))
        self.assertIn("cross-origin", problems[0])
        self.assertIn("vendor.example", problems[0])

    def test_userinfo_event_flagged(self):
        cdp = stage1.CDP(FakeWebSocket([]))
        cdp.events = [request_event(
            "http://127.0.0.1:18080@vendor.example/collect")]
        problems = self.make_harness().network_problems(cdp)
        self.assertEqual(1, len(problems))
        self.assertIn("vendor.example", problems[0])

    def test_live_key_in_same_origin_url_flagged(self):
        # the early continue used to skip key checks for same-origin urls
        with mock.patch.dict(os.environ,
                              {"SIGNAPSE_API_KEY": "LiveKeyValue123456"}):
            cdp = stage1.CDP(FakeWebSocket([]))
            cdp.events = [request_event(
                "http://127.0.0.1:18080/turns?leak=LiveKeyValue123456")]
            problems = self.make_harness().network_problems(cdp)
        self.assertTrue(any("live SIGNAPSE_API_KEY value" in p
                            for p in problems))

    def test_key_shaped_material_in_url_flagged(self):
        cdp = stage1.CDP(FakeWebSocket([]))
        cdp.events = [request_event(
            "http://127.0.0.1:18080/turns?token=" + assemble("sk-", "abc123456"))]
        problems = self.make_harness().network_problems(cdp)
        self.assertTrue(any("sk- key material" in p for p in problems))

    def test_non_request_events_ignored(self):
        cdp = stage1.CDP(FakeWebSocket([]))
        cdp.events = [{"method": "Network.responseReceived",
                       "params": {"response": {"url": "https://x.example/"}}},
                      {"method": "Page.frameNavigated", "params": {}}]
        self.assertEqual([], self.make_harness().network_problems(cdp))


class PageWiringTests(unittest.TestCase):
    """The check 9 false pass from the review: a page with all the right
    elements but no working script used to pass. The wiring validation must
    reject an inert page and accept a wired one."""

    INERT = (
        "<!doctype html><html><head><title>demo</title></head><body>"
        "<input id='msg' type='text'>"
        "<button id='send'>Send</button>"
        "<div id='relay-text'></div>"
        "<p>signing...</p>"
        "<video id='signvideo' controls muted></video>"
        "</body></html>"
    )

    WIRED = (
        "<!doctype html><html><head><title>demo</title><script>"
        "async function submitTurn() {"
        "  const msg = document.querySelector('input');"
        "  const res = await fetch('/turns',"
        "    { method: 'POST',"
        "      headers: {'Content-Type': 'application/json'},"
        "      body: JSON.stringify({input: msg.value}) });"
        "  const turn = await res.json();"
        "  poll(turn.turn_id);"
        "}"
        "async function poll(id) {"
        "  const res = await fetch(`/turns/${id}`);"
        "  const turn = await res.json();"
        "  const relay = document.getElementById('relay-text');"
        "  relay.textContent = turn.relay_text || '';"
        "  const status = document.getElementById('status');"
        "  if (turn.state !== 'ready') {"
        "    status.textContent = 'signing...';"
        "    setTimeout(() => poll(id), 1000);"
        "    return;"
        "  }"
        "  status.textContent = 'ready';"
        "  const video = document.querySelector('video');"
        "  video.src = turn.sign.video_url;"
        "  video.play();"
        "}"
        "document.getElementById('send').addEventListener('click', submitTurn);"
        "</script></head><body>"
        "<input id='msg' type='text'>"
        "<button id='send'>Send</button>"
        "<div id='relay-text'></div>"
        "<p id='status'>signing...</p>"
        "<video id='signvideo' controls muted></video>"
        "</body></html>"
    )

    def test_inert_page_fails_wiring(self):
        # every element the element contract wants is present, but the
        # script never posts, polls, toggles or sets anything
        problems = stage1.validate_page_wiring(self.INERT, [])
        self.assertEqual(4, len(problems))
        joined = " ".join(problems)
        self.assertIn("never posts a turn", joined)
        self.assertIn("never polls", joined)
        self.assertIn("'signing'", joined)
        self.assertIn("video src", joined)

    def test_inert_page_passes_element_contract_only(self):
        # the element contract alone would have let the inert page pass -
        # which is exactly the reviewed false pass
        harness = stage1.Harness(Path("."), 18000)
        self.assertEqual([], harness.page_element_problems(self.INERT))

    def test_wired_page_passes_wiring(self):
        problems = stage1.validate_page_wiring(self.WIRED, [])
        self.assertEqual([], problems)

    def test_wiring_uses_external_script_source(self):
        # the page references the script by src; the wiring lives in the
        # fetched same-origin script source
        html = self.INERT.replace(
            "</head>", "<script src='/app.js'></script></head>")
        script = ("const send = () => fetch('/turns', {method: 'POST',"
                  " body: JSON.stringify({input: box.value})});"
                  "async function poll(id) {"
                  "  const t = await (await fetch('/turns/' + id)).json();"
                  "  relay.textContent = t.relay_text;"
                  "  status.textContent = t.state === 'signing'"
                  "    ? 'signing...' : 'ready';"
                  "  if (t.state === 'ready') { vid.src = t.sign.video_url; }"
                  "  else setTimeout(() => poll(id), 500);"
                  "}")
        problems = stage1.validate_page_wiring(html, [script])
        self.assertEqual([], problems)

    def test_post_without_poll_still_fails(self):
        partial = ("<script>fetch('/turns', { method: 'POST' });</script>"
                   "<video></video><p>signing</p>")
        problems = stage1.validate_page_wiring(partial, [])
        self.assertEqual(3, len(problems))
        joined = " ".join(problems)
        self.assertIn("never polls", joined)
        self.assertIn("'signing'", joined)
        self.assertIn("video src", joined)

    def test_signing_word_without_toggle_fails(self):
        # the static word 'signing' in the page is not a state toggle
        page = ("<script>fetch('/turns', {method: 'POST'}).then(() => {});"
                "function poll(id){ return fetch('/turns/' + id); }</script>"
                "<p>signing now</p><video></video>")
        problems = stage1.validate_page_wiring(page, [])
        self.assertEqual(2, len(problems))
        joined = " ".join(problems)
        self.assertIn("'signing'", joined)
        self.assertIn("video src", joined)

    def test_form_post_and_axios_wiring_pass(self):
        form_page = (
            "<form action='/turns' method='post'>"
            "<input name='input'></form>"
            "<script src='/w.js'></script>"
            "<div id='relay'></div><p>signing</p><video></video>"
        )
        script = ("axios.get = u => fetch(u);"
                   "function poll(id) { return axios.get('/turns/' + id); };"
                   "relay.textContent = 'ok'; status.textContent = 'signing';"
                   "vid.setAttribute('src', t.sign.video_url);")
        problems = stage1.validate_page_wiring(form_page, [script])
        self.assertEqual([], problems)

    def test_form_without_post_method_fails(self):
        # a GET form to /turns is a list read, not a turn creation
        form_page = ("<form action='/turns'><input name='input'></form>"
                     "<div id='relay'></div><p>signing</p><video></video>"
                     "<script src='/w.js'></script>")
        script = ("function poll(id){ return fetch('/turns/' + id); };"
                  "relay.textContent = 'ok'; status.textContent = 'signing';"
                  "vid.setAttribute('src', t.sign.video_url);")
        problems = stage1.validate_page_wiring(form_page, [script])
        self.assertEqual(1, len(problems))
        self.assertIn("never posts a turn", problems[0])
    """The whole secrets scan over a fabricated stage directory."""

    def build_stage(self, case):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "static").mkdir()
        # every line here is compliant
        files = {
            "RUN.md": "docker run -e %s -p 8080:8080 mysvc\n" % NAP,
            "app.py": ('import os\n'
                       'k = os.environ["%s"]\n' % NAP),
            "Dockerfile": "ENV %s=\n" % NAP,
            ".env.example": "%s=\n" % NAP,
        }
        if case == "dirty":
            files["RUN.md"] += ("set NAPSTER_API_KEY in your shell "
                                "before running\n")
            files["app.py"] += 'print("NAPSTER_API_KEY")  # stray name\n'
            files["static/app.js"] = "const k = process.env.%s;\n" % NAP
            files["notes.md"] = "Use %s at runtime.\n" % NAP
            files["deploy.sh"] = NAP + "=" + "actual-secret\n"
        for rel, content in files.items():
            (root / rel).write_text(content, encoding="utf-8")
        return root

    def test_clean_stage_passes(self):
        harness = stage1.Harness(self.build_stage("clean"), 18080)
        ok, detail = harness.check_6_no_secrets()
        self.assertTrue(ok, detail)

    def test_dirty_stage_fails_with_expected_findings(self):
        harness = stage1.Harness(self.build_stage("dirty"), 18080)
        ok, detail = harness.check_6_no_secrets()
        self.assertFalse(ok)
        self.assertIn("RUN.md:2", detail)  # prose name in RUN.md
        self.assertIn("app.py:3", detail)  # name printed by code
        self.assertIn("static/app.js:1", detail)  # client-side env read
        self.assertIn("notes.md:1", detail)  # markdown prose
        self.assertIn("deploy.sh:1", detail)  # literal credential
        self.assertIn("credential-shaped assignment", detail)
        # allowed lines are not findings
        self.assertNotIn("app.py:2", detail)
        self.assertNotIn("RUN.md:1", detail)
        self.assertNotIn(".env.example", detail)


if __name__ == "__main__":
    unittest.main()