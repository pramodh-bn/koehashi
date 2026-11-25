"""Napster session-capacity gate: single-flight queue + cooldown.

The live Napster Realtime API rate-limits session creation. This gate keeps
THIS service from tripping that limit by itself: only one relay/signing
workflow runs at a time (FIFO), and consecutive Napster session creations are
spaced by a configurable cooldown. It does not bypass or hide upstream limits:
if Napster still refuses a session the turn fails with the vendor error exactly
as before (existing retry/error handling is untouched).

Each queued job publishes an honest `queue` object that the API and UI show:
    {"status": "queued"|"waiting_cooldown"|"active"|"done",
     "position": <1-based place among waiting jobs, 0 when active/done>,
     "retry_after_seconds": <seconds until the cooldown lets it start or null>,
     "message": "waiting for relay capacity ..."}

Mock mode defaults to a 0s cooldown, so the deterministic harness never waits.
The clock and sleeper are injectable so tests control time.
"""

import collections
import os
import sys
import threading
import time

DEFAULT_LIVE_COOLDOWN_S = 25.0
COOLDOWN_ENV = "KOEHASHI_NAPSTER_COOLDOWN_SECONDS"


def resolve_cooldown(mock_mode, environ=None):
    """Env override wins (clamped to >= 0, junk falls back); otherwise 0 in mock
    mode and DEFAULT_LIVE_COOLDOWN_S against the live API."""
    environ = os.environ if environ is None else environ
    raw = environ.get(COOLDOWN_ENV)
    if raw not in (None, ""):
        try:
            return max(0.0, float(raw))
        except ValueError:
            sys.stderr.write("[capacity] ignoring invalid %s=%r\n" % (COOLDOWN_ENV, raw))
    return 0.0 if mock_mode else DEFAULT_LIVE_COOLDOWN_S


class RelayGate(object):
    def __init__(self, run_job, publish, cooldown_s, on_error=None,
                 clock=time.monotonic, sleep=time.sleep):
        """run_job(turn_id, input_text): the whole relay+sign workflow.
        publish(turn_id, queue_dict): record the turn's queue status.
        on_error(turn_id, exc): called when run_job raises (turn must be failed)."""
        self._run_job = run_job
        self._publish = publish
        self._on_error = on_error
        self.cooldown_s = float(cooldown_s)
        self._clock = clock
        self._sleep = sleep
        self._cv = threading.Condition()
        self._jobs = collections.deque()
        self._active = None
        self._last_session_at = None
        self._worker = None
        self.started_order = []  # turn ids in the order they were started

    # ------------------------------------------------------------- public
    def submit(self, turn_id, input_text):
        with self._cv:
            self._jobs.append((turn_id, input_text))
            self._publish_waiting_locked()
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._loop, daemon=True)
                self._worker.start()
            self._cv.notify_all()

    def note_session_created(self):
        """Record a Napster session created outside the queue (the live face)
        so the next relay respects the cooldown. Never delays the caller."""
        with self._cv:
            self._last_session_at = self._clock()

    def idle(self):
        with self._cv:
            return self._active is None and not self._jobs

    def wait_idle(self, timeout=30.0):
        deadline = time.monotonic() + timeout
        with self._cv:
            while self._active is not None or self._jobs:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cv.wait(min(remaining, 0.05))
        return True

    # ------------------------------------------------------------ internals
    def _remaining_cooldown_locked(self):
        if self._last_session_at is None or self.cooldown_s <= 0:
            return 0.0
        return max(0.0, self._last_session_at + self.cooldown_s - self._clock())

    def _publish_waiting_locked(self):
        wait = self._remaining_cooldown_locked()
        for index, (turn_id, _text) in enumerate(self._jobs):
            ahead = index + (1 if self._active else 0)
            status = "queued"
            retry = None
            msg = "queued - waiting for relay capacity (%d ahead)" % ahead
            if index == 0 and self._active is None and wait > 0:
                status = "waiting_cooldown"
                retry = round(wait, 1)
                msg = ("waiting for relay capacity - spacing Napster sessions, "
                       "starts in about %ds" % int(wait + 0.999))
            self._publish(turn_id, {"status": status, "position": index + 1,
                                    "retry_after_seconds": retry, "message": msg})

    def _loop(self):
        while True:
            with self._cv:
                if not self._jobs:
                    self._worker = None
                    self._cv.notify_all()
                    return
                turn_id, input_text = self._jobs[0]
                wait = self._remaining_cooldown_locked()
                self._publish_waiting_locked()
            if wait > 0:
                self._sleep(min(wait, 1.0))  # re-evaluate often so status stays honest
                continue
            with self._cv:
                self._jobs.popleft()
                self._active = turn_id
                self._last_session_at = self._clock()
                self.started_order.append(turn_id)
                self._publish(turn_id, {"status": "active", "position": 0,
                                        "retry_after_seconds": None,
                                        "message": "relay capacity acquired"})
                self._publish_waiting_locked()
            try:
                self._run_job(turn_id, input_text)
            except Exception as exc:  # a crashing job must not stall the queue
                sys.stderr.write("[capacity] job %s crashed: %s\n" % (turn_id, type(exc).__name__))
                if self._on_error:
                    try:
                        self._on_error(turn_id, exc)
                    except Exception:
                        pass
            finally:
                with self._cv:
                    self._active = None
                    self._publish(turn_id, {"status": "done", "position": 0,
                                            "retry_after_seconds": None,
                                            "message": "relay workflow finished"})
                    self._publish_waiting_locked()
                    self._cv.notify_all()
