"""What happens in the app, as small structured events, to learn how people use it.

The parts of the app only call `emit(name, **fields)`. They do not know who
listens. An EventBus checks each event, numbers it and hands it to its
listeners: EventLog writes them to a file, EventPrinter to the output.

An event never holds what anyone said, signed or typed, nor a recording, a key,
an access code, a link or an address. EVENTS below lists every event and field,
and anything else is dropped. RUN.md explains the events.
"""

import json
import math
import queue
import re
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .assist import REPLIES

RUNS = Path(__file__).resolve().parent.parent / "runs"
MAX_PAGE_EVENT_BYTES = 512
CLOSED = ("ended_by_user", "time_limit", "hung_up", "expired", "session_expired", "waiting_timeout", "quota_exceeded",
          "insufficient_credits", "account_suspended", "worker_error", "internal_error", "connection_lost", "camera_lost",
          "call_failed", "call_unreachable", "call_refused", "closed")
ASSIST_PROBLEMS = (*CLOSED, "camera_blocked", "camera_missing", "camera_failed", "server_unreachable", "session_limit_reached",
                   "session_failed", "vendor_rejected_key", "no_credit", "not_allowed", "rate_limited", "vendor_unavailable",
                   "vendor_rejected_request", "bad_vendor_response", "too_many_requests", "already_open", "start_timeout", "result_timeout")


# ---- what a field may hold. Each check returns the value to keep, or raises ValueError.

def flag(value):
    if not isinstance(value, bool):
        raise ValueError
    return value


def count(value):
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 1 << 53:
        raise ValueError
    return value


def amount(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError
    return value


def optional(check):
    return lambda value: None if value is None else check(value)


def one_of(*choices):
    def check(value):
        if not isinstance(value, str) or value not in choices:
            raise ValueError
        return value
    return check


def code(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,39}", value) else "other"


def closing_reason(value):
    value = re.sub(r"^(call_refused)_\d{3}$", r"\1", value) if isinstance(value, str) else None
    return value if value in CLOSED else "other"


def slot(value):
    if isinstance(value, bool) or value not in (1, 2):
        raise ValueError
    return value


def assist_problem(value):
    return value if value in ASSIST_PROBLEMS else closing_reason(value)


PATH = {"path": one_of("/", "/speaker", "/deaf", "/realtime", "/assist")}
SIDE = {"side": one_of("speaker", "deaf")}
USED = {"billed_seconds": optional(amount), "cost_usd": optional(amount)}
PAGE_EVENTS = {
    "consent.given": PATH,
    "device.failed": PATH,
    "record.start": PATH,
    "record.stop": PATH,
    "review.edit": PATH,
    "approve.click": {**PATH, "edited": flag},
    "discard.click": PATH,
    "reply.click": {**PATH, "chars": count},
    "avatar.play": PATH,
    "session.end": PATH,
    "record.save": PATH,
    # Real-time video goes straight to Sign-Speak, so only the page can know these.
    "realtime.session_closed": {**PATH, "reason": closing_reason},
    "realtime.avatar_requested": PATH,
    "realtime.avatar_done": {**PATH, "outcome": one_of("signed", "stopped", "failed", "ended", "replaced")},
}
ASSIST = {"path": one_of("/assist")}
ASSIST_EVENTS = {
    "assist.view": ASSIST,
    "assist.recognized": ASSIST,
    "assist.edit": ASSIST,
    "assist.resign": ASSIST,
    "assist.type": ASSIST,
    "assist.cancel": ASSIST,
    "assist.approve": {**ASSIST, "edited": flag, "source": one_of("signed", "typed")},
    "assist.clarify": {**ASSIST, "reply": one_of(*REPLIES)},
    "assist.offer": ASSIST,
    "assist.slot_selected": {**ASSIST, "slot": slot},
    "assist.confirm": {**ASSIST, "slot": slot},
    "assist.receipt": {**ASSIST, "slot": slot},
    "assist.reset": ASSIST,
    "assist.replay_started": ASSIST,
    "assist.clip_play": {**ASSIST, "reply": one_of(*REPLIES)},
    "assist.clip_fallback": {**ASSIST, "reply": one_of(*REPLIES), "why": one_of("pending_review", "missing", "mismatch", "load_error")},
    "assist.error": {**ASSIST, "reason": assist_problem},
}
EVENTS = {
    "server.start": {"access_code": flag, "separate_visitors": flag, "max_live_turns": count, "max_live_sessions": count,
                     "max_session_seconds": count, "max_requests": count},
    "page.view": PATH,
    "login.ok": {},
    "login.fail": {},
    "turn.received": {**SIDE, "bytes": count},
    "turn.completed": {**SIDE, "relative_score": optional(amount), "stop_to_final_ms": optional(count), **USED, "empty": flag},
    "turn.spoken": USED,
    "turn.failed": {**SIDE, "hop": optional(one_of("transcription", "avatar", "recognition", "speech")), "code": code},
    "turn.canceled": {**SIDE, "phase": one_of("recording", "working", "speaking")},
    "signer.approved": {"edited": flag},
    "signer.discarded": {},
    "reply.sent": {"chars": count},
    "cleanup.done": {"deleted": count, "failed": count},
    "realtime.session_opened": {},
    "realtime.session_failed": {"code": code},
    "clip.run": {"outcome": one_of("completed", "failed", "stopped"), "relative_score": optional(amount), **USED},
    "limit.reached": {"limit": one_of("live_turns", "live_sessions", "conversations")},
    "rate_limited": {},
    **PAGE_EVENTS,
    **ASSIST_EVENTS,
}


def checked(name, fields):
    """The fields to keep, or ValueError if this is not exactly one of the listed events."""
    wanted = EVENTS.get(name) if isinstance(name, str) else None
    if wanted is None or set(wanted) != set(fields):
        raise ValueError("not a known event")
    return {field: check(fields[field]) for field, check in wanted.items()}


def from_page(body):
    """(name, fields) of an event that a page reports, or ValueError."""
    data = json.loads(body.decode("utf-8"))
    name = data.pop("event", None) if isinstance(data, dict) else None
    if not isinstance(name, str) or name not in PAGE_EVENTS and name not in ASSIST_EVENTS:
        raise ValueError("not an event of a page")
    return name, checked(name, data)


def ignore(_name, **_fields):
    """For parts that run without anyone listening."""


def warn(message):
    try:
        print("koehashi: " + message, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


class EventBus:
    """Passes each event to every listener, one event at a time and in order. Nothing here can stop the app."""

    def __init__(self, mode):
        self.run = uuid.uuid4().hex[:12]  # tells programs apart that write to the same file
        self._mode = mode
        self._listeners = []
        self._seq = 0
        self._lock = threading.Lock()

    def subscribe(self, listener):
        self._listeners.append(listener)

    def emit(self, name, **fields):
        try:
            fields = checked(name, fields)
        except ValueError:
            warn("an event that is not in the list was dropped.")
            return False
        with self._lock:
            self._seq += 1
            event = {"schema": "koehashi-event", "v": 1, "seq": self._seq,
                     "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                     "run": self.run, "mode": self._mode, "event": name, **fields}
            for listener in self._listeners:
                try:
                    listener(event)
                except Exception as err:
                    warn("a listener for events failed (%s)." % type(err).__name__)
        return True


class EventLog:
    """Adds each event as one JSON line to FOLDER/<UTC date>/events.jsonl."""

    def __init__(self, folder):
        self._folder = Path(folder)
        self._warned = False

    def __call__(self, event):
        line = json.dumps(event) + "\n"
        try:
            folder = self._folder / event["ts"][:10]
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / "events.jsonl", "ab", buffering=0) as file:
                file.write(line.encode("ascii"))  # in one piece, because another program may add to it too
        except OSError as err:
            if not self._warned:
                warn("events could not be written to their file (%s)." % type(err).__name__)
            self._warned = True


class EventPrinter:
    """Prints each event as one JSON line, from its own thread.

    An output can stand still, such as a Windows console in which someone selects
    text. That must not hold up the app, so what does not fit is left out here.
    The file still has it.
    """

    def __init__(self, stream, most=1000):
        self._stream = stream
        self._lines = queue.Queue(most)
        self._thread = threading.Thread(target=self._print, daemon=True)
        self._thread.start()

    def __call__(self, event):
        self._add(json.dumps(event) + "\n")

    def close(self, wait=2):
        """Prints what is left, unless that takes too long."""
        self._add(None)
        self._thread.join(wait)

    def _add(self, line):
        try:
            self._lines.put_nowait(line)
        except queue.Full:
            pass

    def _print(self):
        while (line := self._lines.get()) is not None:
            try:
                self._stream.write(line)
                self._stream.flush()
            except (OSError, ValueError):
                pass


def folder(environ):
    return Path(environ.get("KOEHASHI_EVENTS_DIR") or RUNS)
