"""One conversation: who may act, what is done with a turn, what each page sees.

A turn belongs to one side and only one turn is open at a time.

    speaker: recording -> speech to text -> signing avatar
    deaf:    recording -> IRIS 5 -> the signer checks the text -> voice

The steps themselves are in steps.py. Recordings stay in memory and are dropped
after the upload.
"""

import json
import threading
import time

from .steps import Steps, utc_now
from .vendor import VendorError

MAX_RECORDING_SECONDS = 30
UPLOAD_GRACE_SECONDS = 20  # to finish and send a recording that used its full time
MAX_APPROVED = 1000  # characters
KEPT_TURNS = 40  # a mock server can run for weeks; live turns are limited to this many
SIDES = {"speaker": ("transcription", "avatar"), "deaf": ("recognition", "speech")}
OPEN = ("recording", "working", "review", "speaking")


class Refused(Exception):
    """A request that does not fit the state of the conversation."""

    def __init__(self, http_status, code, message):
        super().__init__(message)
        self.http_status = http_status
        self.code = code


class Stopped(KeyboardInterrupt):
    """Someone canceled the turn. It ends the step the way Ctrl+C does."""


class TurnError(VendorError):
    """A failure found by this app, with its own wording."""

    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code
        self.http_status = None


class Turn(Steps):
    def __init__(self, number, side, make_client, on_change, lock):
        self._lock = lock  # a cancel and the end of a step must not cross
        self._stop = threading.Event()
        self._finishing = False
        super().__init__(make_client(self._sleep), SIDES[side], on_change)
        self.number = number
        self.side = side
        texts = {"heard_text": None} if side == "speaker" else {"recognized_text": None, "approved_text": None}
        self.record = {"turn": number, "side": side, "status": "recording", "started_at": utc_now(), "ended_at": None,
                       **texts, **self.record}

    def stop(self):
        self._stop.set()

    def _sleep(self, seconds):
        if self._finishing:  # canceling the job and deleting the upload must run to the end
            time.sleep(seconds)
        elif self._stop.wait(seconds):
            self._finishing = True
            raise Stopped

    # ---- what a turn does

    def listen(self, audio, mime_type):
        def work():
            heard = self._hop("transcription", self._transcription, audio, "audio.wav", mime_type)
            self._go_on()
            self._hop("avatar", self._avatar, heard)
        self._run(work, "completed")

    def recognize(self, video, mime_type):
        self._run(lambda: self._hop("recognition", self._recognition, video, mime_type), "review")

    def speak(self):
        self._run(lambda: self._hop("speech", self._speech, self.record["approved_text"]), "completed")

    def _go_on(self):
        if self._stop.is_set():
            raise Stopped

    def _run(self, work, done):
        status = "failed"
        try:
            work()
            self._go_on()
            status = done
        except Stopped:
            status = "stopped"
        except VendorError:
            pass
        except Exception as err:  # a bug: the step is already marked failed, and cleanup must still run
            print("koehashi: internal error: %s" % type(err).__name__, flush=True)
        finally:
            self._finishing = True
            if not self.record["cleanup"]["complete"]:
                self._clean_up()
            self._add_costs()
            with self._lock:
                if self._stop.is_set() and status != "failed":  # canceled while finishing
                    status = "stopped"
                self._finishing = False
                self.record.update(status=status, ended_at=None if status == "review" else utc_now())
                self.on_change(self.record)

    def _check_length(self, seconds):
        if seconds > MAX_RECORDING_SECONDS + 5:
            raise TurnError("recording_too_long", "The recording is longer than %d seconds." % MAX_RECORDING_SECONDS)


class Conversation:
    def __init__(self, make_client, mock, max_live_turns=10, save=lambda text: None, clock=time.monotonic):
        self._make_client = make_client
        self._mock = mock
        self._save = save
        self._clock = clock
        self._max_live_turns = max_live_turns
        self._lock = threading.RLock()
        self._turns = []
        self._open = None  # the one turn that is not finished
        self._deadline = 0.0
        self._worker = None
        self._sent = 0  # recordings accepted, which is what costs credit
        self._version = 0
        self._started_at = utc_now()

    # ---- what the pages can do

    def start(self, side):
        if not isinstance(side, str) or side not in SIDES:
            raise Refused(400, "bad_side", "Unknown side.")
        with self._lock:
            self._drop_abandoned()
            if self._open:
                raise Refused(409, "busy", "The other person is acting, or the last turn is not finished.")
            self._check_limit()
            number = self._turns[-1].number + 1 if self._turns else 1
            del self._turns[:-(KEPT_TURNS - 1)]
            self._open = Turn(number, side, self._make_client, self._changed, self._lock)
            self._turns.append(self._open)
            self._deadline = self._clock() + MAX_RECORDING_SECONDS + UPLOAD_GRACE_SECONDS
            self._changed()
            return number

    def submit(self, number, data, mime_type):
        with self._lock:
            self._drop_abandoned()
            turn = self._expect(number, "recording")
            self._check_limit()
            self._sent += 1
            turn.record["status"] = "working"
            self._work(turn.listen if turn.side == "speaker" else turn.recognize, data, mime_type)

    def approve(self, number, text):
        """Nothing is spoken, and the hearing person sees no text, before this."""
        # The page's length limit can cut an emoji in half, and half a character cannot be sent.
        text = text.encode("utf-8", "ignore").decode("utf-8").strip() if isinstance(text, str) else ""
        if not 1 <= len(text) <= MAX_APPROVED:
            raise Refused(400, "bad_text", "The text must have 1 to %d characters." % MAX_APPROVED)
        with self._lock:
            turn = self._expect(number, "review")
            turn.record.update(status="speaking", approved_text=text)
            self._work(turn.speak)

    def cancel(self, number):
        with self._lock:
            turn = self._expect(number, *OPEN)
            if turn.record["status"] == "recording":
                self._forget()
            elif turn.record["status"] == "review":
                turn.record.update(status="discarded", ended_at=utc_now())
                self._changed()
            else:
                turn.stop()

    def close(self, wait=90):
        """Cancel what is running and wait until its uploads are deleted."""
        with self._lock:
            worker = self._worker
            if self._open and self._open.record["status"] in ("working", "speaking"):
                self._open.stop()
        if worker:
            worker.join(wait)

    def media(self, number, name):
        """Generated avatar video or voice of a finished turn. Never a recording."""
        with self._lock:
            for turn in self._turns:
                if turn.number == number and turn.record["status"] == "completed":
                    return turn.media.get(name)
        return None

    # ---- inside

    def _expect(self, number, *statuses):
        if not self._open or self._open.number != number or self._open.record["status"] not in statuses:
            raise Refused(409, "not_now", "This turn has moved on or was closed.")
        return self._open

    def _check_limit(self):
        if not self._mock and self._sent >= self._max_live_turns:
            raise Refused(429, "live_limit", "This server has used its %d live turns. Restart it to allow more."
                          % self._max_live_turns)

    def _drop_abandoned(self):
        """A page that closed while recording must not block the other person."""
        if self._open and self._open.record["status"] == "recording" and self._clock() > self._deadline:
            self._forget()

    def _forget(self):
        self._turns.remove(self._open)  # nothing was sent, so there is nothing to record
        self._open = None
        self._changed()

    def _work(self, step, *args):
        self._changed()
        self._worker = threading.Thread(target=step, args=args, daemon=True)
        self._worker.start()

    def _changed(self, _record=None):
        with self._lock:
            self._version += 1
            if self._open and self._open.record["status"] not in OPEN:
                self._open = None
            self._save(json.dumps(self.record(), indent=2, ensure_ascii=False))

    def _cost(self):
        return (round(sum(t.record["estimated_cost_usd"] for t in self._turns), 6),
                all(t.record["cost_is_complete"] for t in self._turns))

    def record(self):
        """Text, times, usage and cost of every turn. No audio, video or secret."""
        with self._lock:
            cost, complete = self._cost()
            return {"schema": "koehashi-conversation-record", "version": 1, "mode": "mock" if self._mock else "live",
                    "mock": self._mock, "started_at": self._started_at,
                    "max_live_turns": None if self._mock else self._max_live_turns,
                    "estimated_cost_usd": cost, "cost_is_complete": complete, "turns": [t.record for t in self._turns]}

    def view(self, side):
        """What one page gets. The hearing side never gets unapproved text."""
        with self._lock:
            self._drop_abandoned()
            cost, complete = self._cost()
            turn = self._open
            step = next((h["hop"] for h in turn.record["hops"] if h["status"] == "running"), None) if turn else None
            return {"version": self._version, "acting": turn.side if turn else None, "turn": turn.number if turn else None,
                    "phase": turn.record["status"] if turn else "idle", "step": step,
                    "live_turns_left": None if self._mock else max(0, self._max_live_turns - self._sent),
                    "estimated_cost_usd": cost, "cost_is_complete": complete,
                    "turns": [self._view_turn(t, side) for t in self._turns]}

    @staticmethod
    def _view_turn(turn, side):
        record = turn.record
        done = record["status"] == "completed"
        view = {"turn": turn.number, "side": turn.side, "status": record["status"],
                "text": record["heard_text"] if turn.side == "speaker" else record["approved_text"],
                "avatar": done and "avatar.mp4" in turn.media, "voice": done and "speech.mp3" in turn.media,
                "error": next(({"step": h["label"], **h["error"]} for h in record["hops"] if h["error"]), None),
                "not_deleted": record["cleanup"]["complete"] is False,
                "steps": [{"label": h["label"], "status": h["status"], "duration_ms": h["duration_ms"],
                           "model": h["model_reported"], "billed_seconds": h["billed_seconds"],
                           "estimated_cost_usd": h["estimated_cost_usd"]} for h in record["hops"]]}
        if side == "deaf" and turn.side == "deaf":
            hop = record["hops"][0]
            view.update(recognized=record["recognized_text"], relative_score=hop["relative_score"])
        return view
