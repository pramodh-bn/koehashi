"""The whole repository: no secrets, no media of people, no claims, one source tree; and the browser and page-rule suites."""

import ast
import os
import re
import shutil
import subprocess
import sys
import unittest

from app import mock_vendor

from . import browser
from .kit import KEY_NAME, ROOT

SECRETS = re.compile("|".join((
    r"s8k_" + r"sk_",                                         # a Sign-Speak secret key
    r"(?<![A-Za-z])sk[-_][A-Za-z0-9_-]{6,}",                  # other secret keys
    r"Bearer [A-Za-z0-9._~+/-]{12,}",
    r"AIza[A-Za-z0-9_-]{20,}", r"gh[pousr]_[A-Za-z0-9]{20,}", r"AKIA[A-Z0-9]{16}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY",
    r"X-Amz-Signature=[0-9a-f]{16,}")))
READS_ENVIRONMENT = re.compile(r"os\.environ|getenv\s*\(|\$\{?" + KEY_NAME)
CLAIMS = ("bleu", "certified", "% accura", "accuracy of", "instant translation")
TEXT = (".py", ".js", ".mjs", ".html", ".css", ".md", "")


def problems(name, text):
    """Secrets and wrong uses of the key's name in one file."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if SECRETS.search(line):
            found.append("%s:%d: looks like a secret" % (name, number))
        empty = name == "RUN.md" and line.strip() == KEY_NAME + "="
        if KEY_NAME in line and not empty and not READS_ENVIRONMENT.search(line):
            found.append("%s:%d: names the key outside an environment read" % (name, number))
    return found


class RepositoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=str(ROOT),
                                capture_output=True, check=True).stdout.decode("utf-8").split("\0")
        cls.names = [name for name in listed if name and (ROOT / name).exists()]

    def texts(self):
        for name in self.names:
            if ROOT / name != mock_vendor.CLIP:
                yield name, (ROOT / name).read_bytes().decode("utf-8")

    def test_no_secret_in_any_file(self):
        self.assertGreater(len(self.names), 30)
        self.assertEqual([p for name, text in self.texts() for p in problems(name, text)], [])
        self.assertIsNone(SECRETS.search(mock_vendor.CLIP.read_bytes().decode("latin-1")))

    def test_the_scan_finds_what_it_should(self):
        for line in ("s8k_" + "sk_" + "x", "k = 'sk" + "-abcdef123'", "Bearer " + "a" * 20, "AI" + "za" + "b" * 35,
                     KEY_NAME + "=abc", "Set %s first." % KEY_NAME, "-----BEGIN " + "RSA PRIVATE KEY-----"):
            self.assertEqual(len(problems("RUN.md", line)), 1, line)
        self.assertEqual(len(problems("README.md", KEY_NAME + "=")), 1)
        for line in (KEY_NAME + "=", "key = os.environ['%s']" % KEY_NAME, "ask-anything-you-like", "s8k_cs_mock_"):
            self.assertEqual(problems("RUN.md", line), [], line)

    def test_no_media_except_the_drawn_test_card(self):
        for name in self.names:
            if ROOT / name == mock_vendor.CLIP:
                self.assertLess((ROOT / name).stat().st_size, 20000)
            else:
                self.assertIn((ROOT / name).suffix if "." in name.lstrip(".") else "", TEXT, name)

    def test_no_accuracy_or_interpreter_claims(self):
        for name, text in self.texts():
            if name != "tests/test_repository.py":
                for claim in CLAIMS:
                    self.assertNotIn(claim, text.lower(), name)

    def test_records_and_clips_are_ignored_by_git(self):
        for path in ("runs/x/record.json", "samples/a.mp4", "clips/a.mp4"):
            self.assertEqual(subprocess.run(["git", "check-ignore", "-q", path], cwd=str(ROOT)).returncode, 0, path)

    def test_one_source_tree(self):
        self.assertEqual({name.split("/")[0] for name in self.names if "/" in name}, {"app", "tests", "docs"})
        for name, text in self.texts():
            if name.startswith(("app/", "Dockerfile", "README.md", "RUN.md")):
                self.assertNotRegex(text, r"stage-\d", name)

    def test_the_app_needs_only_python(self):
        for path in (ROOT / "app").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and not node.level else []
                for name in names:
                    self.assertIn(name.split(".")[0], sys.stdlib_module_names, path)

    def test_every_setting_is_documented(self):
        run = (ROOT / "RUN.md").read_text(encoding="utf-8")
        code = "".join((ROOT / "app" / f).read_text(encoding="utf-8") for f in ("server.py", "keys.py", "clip.py"))
        for name in sorted(set(re.findall(r'"(KOEHASHI_[A-Z_]+|PORT|RAILWAY_[A-Z_]+|SIGN_SPEAK_BASE_URL)"', code))):
            self.assertIn("`%s`" % name, run)
        for option in sorted(set(re.findall(r'"(--[a-z-]+)"', code))):
            self.assertIn("`%s" % option, run)
        for link in re.findall(r"\]\(([^)#]+)\)", run + (ROOT / "README.md").read_text(encoding="utf-8")):
            self.assertTrue(link.startswith("https://") or (ROOT / link).exists(), link)


class PageTests(unittest.TestCase):
    """The suites that run outside Python's unittest, each in its own process."""

    def run_suite(self, *command):
        environ = dict(os.environ, PYTHONIOENCODING="utf-8")
        done = subprocess.run(command, cwd=str(ROOT), capture_output=True, encoding="utf-8", timeout=400, env=environ)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_rules_of_the_real_time_page(self):
        self.run_suite("node", "--test", str(ROOT / "tests" / "realtime_state.test.mjs"))

    @unittest.skipUnless(browser.find_browser(), "no Chrome or Edge")
    def test_turn_pages_in_a_browser(self):
        self.run_suite(sys.executable, "-B", "-m", "tests.browser_pages")

    @unittest.skipUnless(browser.find_browser(), "no Chrome or Edge")
    def test_real_time_page_in_a_browser(self):
        self.run_suite(sys.executable, "-B", "-m", "tests.browser_realtime")


if __name__ == "__main__":
    unittest.main()
