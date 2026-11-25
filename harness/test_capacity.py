"""Tests for the Stage 5 Napster session-capacity gate (stage-5/capacity.py).

Deterministic: an injected fake clock/sleeper replaces real time, so cooldown
tests never wait. No network, no vendors, no keys.
"""

import importlib.util
import io
import sys
import threading
import unittest
from contextlib import redirect_stderr
from pathlib import Path

STAGE5 = Path(__file__).resolve().parent.parent / "stage-5"
_spec = importlib.util.spec_from_file_location("koehashi_stage5_capacity", STAGE5 / "capacity.py")
capacity = importlib.util.module_from_spec(_spec)
sys.modules["koehashi_stage5_capacity"] = capacity
_spec.loader.exec_module(capacity)


class FakeTime(object):
    """Clock that only moves when the gate sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def make_gate(run_job, cooldown, on_error=None, ft=None):
    ft = ft or FakeTime()
    published = []
    gate = capacity.RelayGate(
        run_job, lambda tid, q: published.append((tid, dict(q))), cooldown,
        on_error=on_error, clock=ft.clock, sleep=ft.sleep)
    return gate, ft, published


class SingleFlightTests(unittest.TestCase):
    def test_concurrent_submissions_never_overlap(self):
        active = []
        peak = []
        lock = threading.Lock()

        def job(tid, text):
            with lock:
                active.append(tid)
                peak.append(len(active))
            with lock:
                active.remove(tid)

        gate, _ft, _p = make_gate(job, 0)
        threads = [threading.Thread(target=gate.submit, args=("t%d" % i, "x")) for i in range(25)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertTrue(gate.wait_idle(10))
        self.assertEqual(max(peak), 1)
        self.assertEqual(len(gate.started_order), 25)
        self.assertEqual(sorted(gate.started_order), sorted("t%d" % i for i in range(25)))

    def test_fifo_order_preserved(self):
        ran = []
        gate, _ft, _p = make_gate(lambda tid, text: ran.append((tid, text)), 0)
        for i in range(10):
            gate.submit("t%d" % i, "caption %d" % i)
        self.assertTrue(gate.wait_idle(10))
        self.assertEqual(ran, [("t%d" % i, "caption %d" % i) for i in range(10)])

    def test_input_text_is_passed_through_unchanged(self):
        seen = []
        gate, _ft, _p = make_gate(lambda tid, text: seen.append(text), 0)
        gate.submit("a", "How do I get to the store from here?")
        self.assertTrue(gate.wait_idle(5))
        self.assertEqual(seen, ["How do I get to the store from here?"])


class CooldownTests(unittest.TestCase):
    def test_sessions_are_spaced_by_the_cooldown(self):
        starts = []
        ft = FakeTime()
        gate, _ft, _p = make_gate(lambda tid, text: starts.append(ft.clock()), 30, ft=ft)
        for i in range(3):
            gate.submit("t%d" % i, "x")
        self.assertTrue(gate.wait_idle(10))
        self.assertEqual([round(b - a) for a, b in zip(starts, starts[1:])], [30, 30])
        self.assertTrue(all(s <= 1.0 for s in ft.sleeps))  # status refreshed at least every second

    def test_zero_cooldown_never_sleeps(self):
        gate, ft, _p = make_gate(lambda tid, text: None, 0)
        for i in range(5):
            gate.submit("t%d" % i, "x")
        self.assertTrue(gate.wait_idle(5))
        self.assertEqual(ft.sleeps, [])

    def test_first_job_starts_immediately(self):
        gate, ft, _p = make_gate(lambda tid, text: None, 30)
        gate.submit("only", "x")
        self.assertTrue(gate.wait_idle(5))
        self.assertEqual(ft.sleeps, [])

    def test_face_session_counts_toward_the_cooldown(self):
        ft = FakeTime()
        starts = []
        gate, _ft, _p = make_gate(lambda tid, text: starts.append(ft.clock()), 20, ft=ft)
        gate.note_session_created()
        t0 = ft.clock()
        gate.submit("a", "x")
        self.assertTrue(gate.wait_idle(5))
        self.assertGreaterEqual(starts[0] - t0, 19.9)

    def test_waiting_status_is_honest(self):
        ft = FakeTime()
        gate, _ft, published = make_gate(lambda tid, text: None, 30, ft=ft)
        gate.submit("a", "x")
        gate.submit("b", "y")
        self.assertTrue(gate.wait_idle(5))
        b_states = [q for tid, q in published if tid == "b"]
        statuses = [q["status"] for q in b_states]
        self.assertIn("waiting_cooldown", statuses)
        self.assertEqual(statuses[-2:], ["active", "done"])
        waiting = [q for q in b_states if q["status"] == "waiting_cooldown"]
        self.assertTrue(all(q["retry_after_seconds"] > 0 for q in waiting))
        self.assertTrue(all("waiting for relay capacity" in q["message"] for q in waiting))
        a_statuses = [q["status"] for tid, q in published if tid == "a"]
        self.assertEqual(a_statuses[-2:], ["active", "done"])

    def test_queued_behind_active_job_reports_queued(self):
        release = threading.Event()
        started = threading.Event()

        def job(tid, text):
            if tid == "first":
                started.set()
                release.wait(5)

        gate, _ft, published = make_gate(job, 0)
        gate.submit("first", "x")
        self.assertTrue(started.wait(5))
        gate.submit("second", "y")
        gate.submit("third", "z")
        second = [q for tid, q in published if tid == "second"][-1]
        third = [q for tid, q in published if tid == "third"][-1]
        self.assertEqual((second["status"], second["position"]), ("queued", 1))
        self.assertEqual((third["status"], third["position"]), ("queued", 2))
        self.assertIn("waiting for relay capacity", third["message"])
        release.set()
        self.assertTrue(gate.wait_idle(5))
        self.assertEqual(gate.started_order, ["first", "second", "third"])


class FailureTests(unittest.TestCase):
    def test_failure_is_propagated_and_queue_continues(self):
        ran, failed = [], []

        def job(tid, text):
            if tid == "bad":
                raise RuntimeError("vendor exploded key=SECRET-VALUE-123")
            ran.append(tid)

        gate, _ft, _p = make_gate(job, 0, on_error=lambda tid, exc: failed.append((tid, type(exc).__name__)))
        with redirect_stderr(io.StringIO()):
            for tid in ("a", "bad", "c"):
                gate.submit(tid, "x")
            self.assertTrue(gate.wait_idle(5))
        self.assertEqual(ran, ["a", "c"])
        self.assertEqual(failed, [("bad", "RuntimeError")])
        self.assertTrue(gate.idle())

    def test_crash_output_never_leaks_exception_text_or_input(self):
        def job(tid, text):
            raise ValueError("secret-token-abc " + text)

        gate, _ft, published = make_gate(job, 0)
        err = io.StringIO()
        with redirect_stderr(err):
            gate.submit("a", "private caption words")
            self.assertTrue(gate.wait_idle(5))
        blob = err.getvalue() + repr(published)
        self.assertNotIn("secret-token-abc", blob)
        self.assertNotIn("private caption words", blob)

    def test_on_error_failure_does_not_kill_the_worker(self):
        def bad_handler(tid, exc):
            raise RuntimeError("handler broke")

        ran = []

        def job(tid, text):
            if tid == "x":
                raise RuntimeError("boom")
            ran.append(tid)

        gate, _ft, _p = make_gate(job, 0, on_error=bad_handler)
        with redirect_stderr(io.StringIO()):
            gate.submit("x", "1")
            gate.submit("y", "2")
            self.assertTrue(gate.wait_idle(5))
        self.assertEqual(ran, ["y"])


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(capacity.resolve_cooldown(True, {}), 0.0)
        self.assertEqual(capacity.resolve_cooldown(False, {}), 25.0)
        self.assertTrue(20 <= capacity.DEFAULT_LIVE_COOLDOWN_S <= 30)

    def test_env_override_and_junk(self):
        env = {capacity.COOLDOWN_ENV: "3.5"}
        self.assertEqual(capacity.resolve_cooldown(False, env), 3.5)
        self.assertEqual(capacity.resolve_cooldown(True, env), 3.5)
        self.assertEqual(capacity.resolve_cooldown(False, {capacity.COOLDOWN_ENV: "-5"}), 0.0)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(capacity.resolve_cooldown(False, {capacity.COOLDOWN_ENV: "abc"}), 25.0)


if __name__ == "__main__":
    unittest.main()
