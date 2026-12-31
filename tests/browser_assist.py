"""The Assist page in a real browser: a customer changes a simulated delivery.

Offline. In the mock checks a second WebRTC peer in the page plays Sign-Speak.
In the live checks a local HTTP stub does, so the page's live code really runs.

    python -m tests.browser_assist [--only NAME] [--jobs N]
"""

import hashlib
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from app import assist, events, mock_vendor

from . import browser, browser_realtime, kit
from .browser import expect
from .browser_realtime import CallStub, answer_call
from .kit import until

OLD = "Wednesday, December 30, 2026, 9:00–11:00 AM Eastern Time (ET)"
ONE = "Saturday, January 2, 2027, 9:00–11:00 AM Eastern Time (ET)"
TWO = "Saturday, January 2, 2027, 2:00–4:00 PM Eastern Time (ET)"
LABEL = "SIMULATED delivery service — demo only. No real deliveries or bookings."
REPLAY = "REPLAY — prerecorded demo, not live recognition"
CLIP = mock_vendor.CLIP.read_bytes()  # stands in for an ASL clip
READY = "!document.getElementById('btn-reset').disabled"
WANT = "I want to change my delivery to Saturday."


class Page(browser_realtime.Page):
    def says(self):
        return self.js("[...document.querySelectorAll('#says li')].map((e) => e.dataset.key)")

    def received(self, kind=None):
        """What the desk received, or how many events of a kind recognition got."""
        return super().received(kind) if kind else self.js("[...document.querySelectorAll('#received li')].map((e) => e.textContent)")

    def type(self, text, approve=True):
        self.click("btn-next-type" if self.visible("answer") else "btn-type")
        self.set_text("review-draft", text)
        if approve:
            self.click("btn-approve")

    def sign(self, text, item="item_1", **extra):
        if self.visible("answer"):
            self.starts_signing("btn-next-sign")
        super().sign(text, item, **extra)

    def sign_again(self):
        self.starts_signing("btn-resign")

    def starts_signing(self, button):
        """These buttons start the next recording by themselves, so wait for it."""
        starts = self.received("slr.start")
        self.click(button)
        self.until("koehashiMock.received.filter((e) => e.type === 'slr.start').length === %d" % (starts + 1), "signing did not start again")

    def booking(self, when):
        expect(self.text("booking") == "Order 4821 — " + when, "booking: %s" % self.text("booking"))

    def nothing_sent(self):
        expect(self.received() == [] and self.says() == ["greeting"] and not self.visible("slots"), "the desk got something: %s" % self.received())
        self.booking(OLD)


class Bench(browser_realtime.Bench):
    def app(self, stub=None, **options):
        self.seen = []
        bus = events.EventBus("live" if stub else "mock")
        bus.subscribe(self.seen.append)
        return super().app(stub, emit=bus.emit, **options)

    def page(self, app, **kwargs):
        page = self.keep(Page(self.dev_port, app.address + "/assist", int(app.address.rpartition(":")[2]), **kwargs))
        page.until(READY, "the page is not ready")
        return page

    def told(self, name):
        return [{k: v for k, v in e.items() if k not in ("schema", "v", "seq", "ts", "run", "mode", "event", "path")}
                for e in list(self.seen) if e["event"] == name]

    def heard(self, name, times=1):
        until(lambda: len(self.told(name)) >= times)
        return self.told(name)


def check_whole_conversation(b):
    page = b.mock()
    expect(LABEL in page.text("simulated") and "MOCK MODE" in page.text("mode-banner"), "labels")
    page.booking(OLD)
    page.connect()
    page.sign(WANT)
    expect("IRIS" not in page.text("review-source") and "MOCK" in page.text("review-source"), "a sample is shown as recognition")
    page.nothing_sent()
    page.click("btn-approve")
    expect(page.says() == ["offer_1", "offer_2"] and page.received() == [WANT], "no offer: %s" % page.says())
    page.sign("Saturday afternoon, please.", item="i2")
    expect(not page.visible("slot-review"), "selected before approval")
    page.click("btn-approve")
    expect(page.text("selected") == TWO, "selected: %s" % page.text("selected"))
    expect(page.js("document.activeElement.id") != "btn-confirm", "Confirm is chosen for the customer")
    page.booking(OLD)
    page.js("for (let i = 0; i < 3; i++) document.getElementById('btn-confirm').click()")
    page.booking(TWO)
    expect((page.text("receipt-order"), page.text("receipt-new"), page.text("receipt-old")) == ("Order 4821", TWO, OLD), "receipt")
    expect("No real delivery was changed." in page.text("receipt") and page.says() == ["confirm_2", "goodbye"], "end of the conversation")
    page.until("probe.tracks.every(t => t.readyState === 'ended')", "the camera stays on after the end")
    b.heard("assist.receipt")
    time.sleep(0.3)
    expect(b.told("assist.receipt") == b.told("assist.confirm") == [{"slot": 2}], "booked %s" % b.told("assist.receipt"))
    page.click("btn-reset")
    page.nothing_sent()
    page.type(WANT)
    page.click("btn-slot-1")
    page.click("btn-confirm")
    page.click("btn-again")
    page.nothing_sent()
    expect(not page.visible("receipt") and not page.visible("review") and not page.disabled("btn-connect"), "not back at the start")
    return "signed, checked, approved, offered, selected, confirmed three times, one receipt with the exact time; Start over goes back"


def check_runs_by_itself_in_mock(b):
    page = b.mock()
    page.click("btn-connect")
    for wanted in ("[MOCK] " + WANT, "[MOCK] Saturday afternoon, please."):
        page.until("!document.getElementById('btn-start').disabled || !document.getElementById('btn-next-sign').disabled", "not ready")
        page.click("btn-next-sign" if page.visible("answer") else "btn-start")
        page.until("!document.getElementById('btn-stop').disabled", "not signing")
        page.click("btn-stop")
        page.until("document.getElementById('review-draft').value === %s && document.getElementById('review').offsetParent"
                   " && !document.getElementById('btn-approve').disabled" % json.dumps(wanted), "no sample")
        page.click("btn-approve")
    page.click("btn-confirm")
    page.booking(TWO)
    return "the samples of mock mode lead through the whole conversation, marked [MOCK]"


def check_wrong_day_is_corrected(b):
    page = b.mock()
    page.connect()
    page.sign("I want to change my delivery to Sunday.")
    page.set_text("review-draft", WANT)
    page.nothing_sent()
    page.click("btn-approve")
    expect(page.received() == [WANT] and page.says() == ["offer_1", "offer_2"], "desk: %s" % page.received())
    page.click("btn-reset")
    page.type("I want to change my delivery to Sunday.")
    expect(page.says() == ["day_unavailable", "offer_1", "offer_2"] and not page.visible("slot-review"), "Sunday became something else")
    return "Sunday corrected to Saturday before the desk saw it; an approved Sunday is unavailable, not converted"


def check_canceled_text_never_arrives(b):
    page = b.mock()
    page.connect()
    page.sign("Change my delivery address.")
    page.click("btn-cancel")
    page.nothing_sent()
    expect(not page.visible("review"), "the card is still there")
    page.sign(WANT, item="i2")
    expect(page.js("document.getElementById('review-draft').value") == WANT, "old text on the card")
    page.sign_again()
    page.nothing_sent()
    page.sign("Hello", item="i3")
    page.click("btn-retype")
    expect(page.js("document.getElementById('review-draft').value") == "" and page.disabled("btn-approve"), "old text while typing")
    page.nothing_sent()
    return "canceled, re-signed and cleared texts never reached the desk"


def check_changing_an_approved_answer(b):
    page = b.mock()
    page.connect()
    for i, change in enumerate(("edit", "btn-resign", "btn-retype", "btn-cancel")):
        page.type(WANT)
        page.sign("Saturday afternoon", item="c%d" % i)
        page.click("btn-approve")
        expect(not page.disabled("btn-confirm"), "cannot confirm")
        page.set_text("review-draft", "Saturday morning") if change == "edit" else page.sign_again() if change == "btn-resign" else page.click(change)
        expect(page.disabled("btn-confirm") and not page.visible("slot-review") and page.received() == [WANT], "%s kept the approval" % change)
        page.click("btn-confirm")
        page.booking(OLD)
        page.click("btn-reset")
        page.connect()
    return "editing, signing again, typing and canceling each take back the approval, and Confirm does nothing"


def check_start_and_type_after_approval(b):
    page = b.mock()
    page.connect()
    for button in ("btn-type", "btn-start"):
        page.type(WANT)
        page.click("btn-slot-2")
        expect(page.disabled("btn-type") and page.disabled("btn-start"), "looks like the next answer, but would take the last one back")
        page.js("(() => { const e = document.getElementById('%s'); e.disabled = false; e.click(); })()" % button)  # even then
        page.nothing_sent()
        page.click("btn-reset")
        page.connect()
    page.sign(WANT, item="n1")
    page.click("btn-approve")
    page.click("btn-next-type")
    expect(page.received() == [WANT] and page.says() == ["offer_1", "offer_2"] and page.js("document.activeElement.id") == "review-draft", "next answer")
    page.click("btn-cancel")
    expect(page.received() == [WANT] and not page.visible("answer") and not page.disabled("btn-start") and not page.disabled("btn-type"), "after canceling")
    return "off while an approved answer is open, and they take it back if pressed anyway; the next answer has its own buttons"


def check_unclear_answers(b):
    page = b.mock()
    for text, says in (("banana", ["clarify_intent"]), ("I want to change my delivery", ["clarify_day"]), ("Change my address", ["out_of_scope"])):
        page.type(text)
        expect(page.says() == says and not page.visible("slots"), "%s: %s" % (text, page.says()))
    page.type(WANT)
    for text in ("Saturday", "not the morning", "maybe afternoon", "option 3"):
        page.type(text)
        expect(page.says() == ["clarify_choice", "offer_1", "offer_2"] and not page.visible("slot-review"), "%s: %s" % (text, page.says()))
    page.click("btn-slot-1")
    expect(page.text("selected") == ONE and page.js("document.getElementById('btn-slot-1').getAttribute('aria-pressed')") == "true", "button")
    page.type("no", approve=False)
    expect(page.disabled("btn-slot-2") and page.disabled("btn-confirm"), "an open answer does not stop the buttons")
    page.click("btn-approve")
    expect(not page.visible("slot-review"), "still selected after no")
    page.booking(OLD)
    return "each unclear answer is asked again, buttons work, and nothing is selected by guessing"


def check_replay(b):
    page = b.mock()
    page.type("Hello there", approve=False)
    page.click("btn-replay")
    expect(page.text("mode-banner") == REPLAY and page.text("mode-badge") == "REPLAY" and page.visible("replay"), "not labeled")
    expect("LIVE" not in page.text("mode-badge") and not page.visible("camera"), "looks live")
    seen = []
    for _ in range(8):
        page.click("btn-next")
        seen.append(page.js("({card: document.getElementById('review').offsetParent && document.getElementById('review-draft').value,"
                            "received: [...document.querySelectorAll('#received li')].map((e) => e.textContent), booking: document.getElementById('booking').textContent,"
                            "receipt: document.getElementById('receipt').offsetParent && [document.getElementById('receipt-new').textContent, document.getElementById('receipt-old').textContent]})"))
        expect(page.disabled("btn-approve") and page.disabled("btn-confirm") and page.disabled("btn-slot-1"), "real buttons work during the replay")
        expect(page.text("mode-banner") == REPLAY and page.visible("simulated"), "label gone")
    expect("Sunday" in seen[1]["card"] and seen[1]["received"] == [] and "Saturday" in seen[2]["card"], "no correction: %s" % seen[:3])
    expect(all(OLD in s["booking"] and not s["receipt"] for s in seen[:6] + seen[7:]) and seen[6]["receipt"] == [TWO, OLD] and TWO in seen[6]["booking"], "receipt")
    expect(page.disabled("btn-next"), "goes on after the end")
    page.click("btn-close-replay")
    expect("MOCK MODE" in page.text("mode-banner") and page.js("document.getElementById('review-draft').value") == "Hello there", "the customer's own answer is lost")
    page.nothing_sent()
    page.click("btn-replay")
    page.click("btn-auto")
    page.until("/^Step 2/.test(document.getElementById('replay-count').textContent)", "does not play by itself")
    page.click("btn-close-replay")
    seen = page.js("({camera: probe.camera, peers: probe.peers.length, posts: probe.fetches.filter(f => f[0] !== 'GET').length})")
    expect(seen == {"camera": 0, "peers": 0, "posts": 0}, "the replay used the live path: %s" % seen)
    expect(len(b.heard("assist.replay_started", 2)) == 2 and not b.told("assist.approve") and not b.told("assist.receipt"), "the replay is counted as real use")
    return "labeled throughout, no camera or session, wrong day corrected, exact receipt, and the customer's own state is untouched"


def clips_page(b, reviewed, files, **kwargs):
    """The page as if a reviewer had approved these clips: {reply: changes to its manifest entry}. files: the clip files that exist."""
    folder = Path(tempfile.mkdtemp(prefix="koehashi-assist-"))
    b.keep(SimpleNamespace(close=lambda: shutil.rmtree(folder, ignore_errors=True)))
    shutil.copytree(assist.FOLDER, folder / "assist")
    (folder / "assist" / "clips").mkdir(exist_ok=True)
    for name, data in files.items():
        (folder / "assist" / "clips" / (name + ".mp4")).write_bytes(data)
    done = {"status": "reviewed", "reviewer": "Fixture", "reviewed_at": "2026-12-30", "sha256": hashlib.sha256(CLIP).hexdigest()}
    with open(folder / "assist" / "clips.js", "a", encoding="utf-8") as script:
        for key, changes in reviewed.items():
            script.write("Object.assign(CLIPS[%s], %s);\n" % (json.dumps(key), json.dumps({**done, **changes})))
    return b.page(b.app(assist_folder=folder / "assist"), **kwargs)


def shown_clips(page):
    return page.js("[...document.querySelectorAll('#says li')].map((e) => [e.dataset.key, e.querySelector('.line').textContent,"
                   " !!e.querySelector('video'), e.querySelector('.meta').textContent])")


def check_a_reviewed_clip_plays(b):
    page = clips_page(b, {"greeting": {}, "offer_1": {}, "offer_2": {}}, {"greeting": CLIP, "offer_1": CLIP, "offer_2": CLIP})
    page.until("document.querySelector('#says video')", "no clip")
    page.until("document.querySelector('#says video').currentTime > 0", "it does not play")
    (key, text, video, note), = shown_clips(page)
    expect((key, video, note) == ("greeting", True, "PRERECORDED ASL — reviewed by a fluent signer") and text.startswith("Hello."), "greeting: %s" % note)
    expect(b.heard("assist.clip_play") == [{"reply": "greeting"}] and not b.told("assist.clip_fallback"), "events")
    page.type(WANT)
    page.until("document.querySelectorAll('#says video').length === 2", "no clips for the offers")
    page.until("document.querySelector('#says video').currentTime > 0", "the first does not play")
    expect(page.js("document.querySelectorAll('#says video')[1].paused"), "two clips play at once")
    page.cdp.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
    page.click("btn-reset")
    page.until("document.querySelector('#says video') && document.querySelector('#says video').readyState > 1", "no greeting after starting over")
    expect(page.js("document.querySelector('#says video').paused && document.querySelector('#says video').controls"), "it moves by itself although less motion is wanted")
    return "with its label and its text, one at a time, and only on request if less motion is wanted"


def check_a_clip_that_does_not_match_is_never_shown(b):
    for why, changes, files in (
            ("pending_review", {"status": "pending_review"}, {"greeting": CLIP}), ("pending_review", {"reviewer": None}, {"greeting": CLIP}),
            ("missing", {}, {"goodbye": CLIP}), ("mismatch", {"text": "Goodbye."}, {"greeting": CLIP}),
            ("mismatch", {"file": "/assist/clips/goodbye.mp4"}, {"greeting": CLIP, "goodbye": CLIP}), ("mismatch", {}, {"greeting": CLIP + b"x"}),
            ("load_error", {"sha256": hashlib.sha256(b"no video").hexdigest()}, {"greeting": b"no video"})):
        page = clips_page(b, {"greeting": changes}, files)
        told = b.heard("assist.clip_fallback")
        page.until("!document.querySelector('#says video') && !/Loading/.test(document.querySelector('#says .meta').textContent)", "a clip is shown for " + why)
        (_key, text, _video, note), = shown_clips(page)
        expect(told == [{"reply": "greeting", "why": why}], "%s: %s" % (why, told))
        expect(text.startswith("Hello. This is") and "fluent signer" not in note and "read the text" in note or why == "pending_review", "%s: %s" % (why, note))
    return "not reviewed, missing, other text, other file, changed file and broken file: only the exact text is shown"


def check_clips_are_off_as_delivered(b):
    page = b.mock()
    page.type(WANT)
    expect([row[2:] for row in shown_clips(page)] == [[False, "ASL clip pending fluent review. Please read the text."]] * 2, "%s" % shown_clips(page))
    page.click("btn-slot-2")
    page.click("btn-confirm")
    expect(not any("/assist/clips/" in r["url"] for r in page.requests() if r["url"].endswith(".mp4")), "an unreviewed clip was asked for")
    return "every reply is text with its note, and no clip is loaded"


def check_the_private_preview(b):
    """The unreviewed clip of one more sentence: only on a server started for it, always labeled, only next to the two offered times."""
    label, asks = "PRIVATE PREVIEW — ASL not reviewed by a fluent signer", "We have two delivery times on Saturday. Which one works for you?"

    def page_with(data, **options):
        folder = Path(tempfile.mkdtemp(prefix="koehashi-assist-"))
        b.keep(SimpleNamespace(close=lambda: shutil.rmtree(folder, ignore_errors=True)))
        shutil.copytree(assist.FOLDER, folder / "assist", ignore=shutil.ignore_patterns("clips"))
        (folder / "assist" / "clips").mkdir()
        if data:
            (folder / "assist" / "clips" / "offer_asl.mp4").write_bytes(data)
        return b.page(b.app(assist_folder=folder / "assist", **options))
    page = page_with(CLIP, clip_preview=True)
    page.until("document.getElementById('preview-clip').readyState > 1", "the clip did not load")
    expect(not page.visible("preview"), "shown before the desk offers two times")
    page.type("I want to change my delivery to Sunday.")
    expect(page.says()[0] == "day_unavailable" and not page.visible("preview"), "shown with another reply")
    page.click("btn-reset")
    page.type(WANT)
    expect(page.visible("preview") and page.text("preview-label") == label and page.text("preview-text") == asks, "no labeled preview")
    page.until("document.getElementById('preview-clip').currentTime > 0", "it does not play")
    expect([row[2:] for row in shown_clips(page)] == [[False, "ASL clip pending fluent review. Please read the text."]] * 2, "the replies changed: %s" % shown_clips(page))
    expect(page.text("btn-slot-1").endswith(ONE) and page.text("btn-slot-2").endswith(TWO), "the exact times are not there")
    page.js("document.getElementById('preview-clip').pause(); document.getElementById('preview-clip').currentTime = 1")
    page.until("!document.getElementById('preview-clip').seeking", "it cannot be moved")
    expect(page.js("document.getElementById('preview-clip').currentTime") == 1, "it cannot be played again from another place")
    page.click("btn-slot-2")
    expect(not page.visible("preview") and page.js("document.getElementById('preview-clip').paused"), "it goes on after a time is chosen")
    for data, options in ((CLIP, {}), (None, {"clip_preview": True}), (b"no video", {"clip_preview": True})):
        page = page_with(data, **options)
        page.type(WANT)
        time.sleep(0.5)
        expect(page.says() == ["offer_1", "offer_2"] and not page.visible("preview"), "a preview without a clip or without being asked for: %s" % options)
        if not options:
            expect(not any("offer_asl" in r["url"] for r in page.requests()), "the clip was asked for")
    return "labeled, only next to the two offered times, and never without the option or a playable clip"


def live(b, stub, **options):
    stub.base_url = stub.origin + "/v1"
    return b.page(b.app(b.keep(stub), **options))


def check_live_path(b):
    stub = CallStub()
    page = live(b, stub)
    expect("LIVE" in page.text("mode-banner") and "MOCK" not in page.text("mode-banner") and LABEL in page.text("simulated"), "labels")
    expect("train" in page.text("consent-text") and page.js("typeof window.koehashiMock") == "undefined" and stub.log == [], "before consent")
    page.click("btn-connect")
    answer_call(page, stub)
    page.emit({"type": "session.admitted"})
    page.until("!document.getElementById('btn-start').disabled", "not ready")
    page.sign("Exactly what IRIS returned, SUNDAY")
    expect(page.text("review-source") == "IRIS 5 returned: “Exactly what IRIS returned, SUNDAY”", "source: %s" % page.text("review-source"))
    expect(page.js("document.getElementById('review-draft').value") == "Exactly what IRIS returned, SUNDAY", "the text was changed")
    expect(page.disabled("btn-replay"), "the replay can start during a live session")
    page.nothing_sent()
    page.set_text("review-draft", WANT)
    page.click("btn-approve")
    expect("Exactly what IRIS returned" in page.text("review-source"), "what recognition returned is gone")
    page.click("btn-slot-1")
    page.click("btn-confirm")
    until(lambda: stub.calls("DELETE"))
    expect(page.text("receipt-new") == ONE, "receipt")
    secret = "Bearer " + kit.CLIENT_SECRET + "1"
    expect({c[2] for c in stub.calls("POST") + stub.calls("DELETE")} == {secret}, "credentials")
    allowed = ("http://localhost:%d/" % page.port, stub.origin + "/v1/realtime/calls", "data:")
    for request in page.requests():
        expect(request["url"].startswith(allowed) and kit.MOCK_KEY not in json.dumps(request), "request to %s" % request["url"])
    expect(b.heard("assist.approve") == [{"edited": True, "source": "signed"}] and b.told("realtime.session_closed") == [{"reason": "ended_by_user"}], "events")
    return "the same session and call as the real-time page; recognition is shown unchanged; the session ends with the booking"


def check_live_failures_are_said(b):
    cases = [(CallStub(statuses=(402,)), {}, "call_refused_402", "call_refused"), (kit.Stub({kit.MINT: [kit.refuse(402, "insufficient_credits")]}), {}, "no_credit", "no_credit")]
    for stub, options, code, told in cases:
        page = live(b, stub, **options) if isinstance(stub, CallStub) else b.page(b.app(b.keep(stub)))
        page.click("btn-connect")
        page.until("/%s/.test(document.getElementById('error').textContent)" % code, "no error for " + code)
        expect("You can type instead." in page.text("error") and "LIVE" in page.text("mode-banner"), "error: %s" % page.text("error"))
        expect(page.js("typeof window.koehashiMock") == "undefined" and not page.visible("replay") and not page.visible("review"), "made something up")
        expect(b.heard("assist.error") == [{"reason": told}], "events: %s" % b.told("assist.error"))
        page.type(WANT)
        expect(page.received() == [WANT] and page.says() == ["offer_1", "offer_2"], "typing does not work after an error")
    return "a refused call and an account without credit: said plainly, still LIVE, nothing made up, and typing works"


def check_live_limits(b):
    stub = CallStub()
    page = live(b, stub, max_session_seconds=2, max_live_sessions=1)
    page.click("btn-connect")
    answer_call(page, stub)
    page.emit({"type": "session.admitted"})
    page.until("/time_limit/.test(document.getElementById('error').textContent)", "the session did not end at its limit")
    expect(page.js("probe.tracks.every(t => t.readyState === 'ended')"), "camera on after the limit")
    page.click("btn-connect")
    page.until("/session_limit_reached/.test(document.getElementById('error').textContent)", "no word about the session limit")
    expect("type instead" in page.text("error") and not page.disabled("btn-type"), "no way on")
    return "the time limit and the session limit are said, the camera goes off, and typing is offered"


def check_problems_while_signing(b):
    page = b.mock()
    page.connect()
    page.type(WANT)
    page.click("btn-slot-2")
    page.starts_signing("btn-next-sign")
    page.emit({"type": "slr.started"}, {"type": "slr.transcript.delta", "item_id": "i", "text": "Saturday mor"})
    page.until("document.getElementById('interim').textContent === 'Saturday mor'", "no text so far")
    expect(page.disabled("btn-confirm") and page.received() == [WANT], "Confirm works while signing")
    page.emit({"type": "session.ended", "reason": "worker_error"})
    page.until("/worker_error/.test(document.getElementById('error').textContent)", "not said")
    expect(not page.visible("review") and page.received() == [WANT], "unfinished text was used")
    expect(not page.visible("slot-review") and page.disabled("btn-confirm") and page.says() == ["offer_1", "offer_2"], "the old time can still be confirmed")
    page.click("btn-confirm")
    page.booking(OLD)
    page.connect()
    page.click("btn-start")
    page.emit({"type": "slr.started"})
    page.until("!document.getElementById('btn-stop').disabled", "not signing")
    page.click("btn-stop")
    page.emit({"type": "slr.transcript.done", "item_id": "e", "text": "", "segments": []})
    page.until("document.querySelector('#says li').dataset.key === 'retry'", "an empty result is not said")
    expect(not page.visible("review"), "an empty card")
    page.click("btn-reset")
    page.until("probe.tracks.every(t => t.readyState === 'ended')", "Start over leaves the camera on")
    page.nothing_sent()
    blocked = b.page(b.app(), deny_camera=True)
    blocked.click("btn-connect")
    blocked.until("/camera_blocked/.test(document.getElementById('error').textContent)", "a refused camera is not said")
    blocked.type(WANT)
    expect(blocked.says() == ["offer_1", "offer_2"], "typing without a camera")
    return "a lost session, an empty result and a refused camera change nothing at the desk, and typing still works"


def check_events_hold_no_words(b):
    page = b.mock()
    page.connect()
    page.sign("PRIVATE SUNDAY WORDS")
    page.set_text("review-draft", "PRIVATE EDIT")
    page.set_text("review-draft", "PRIVATE EDIT TWO")
    page.click("btn-approve")
    page.sign_again()
    page.sign("PRIVATE AGAIN", item="i2")
    page.click("btn-cancel")
    page.type(WANT)
    page.click("btn-slot-1")
    page.click("btn-confirm")
    page.click("btn-reset")
    b.heard("assist.reset")
    b.heard("assist.receipt")
    names = {e["event"] for e in b.seen if e["event"].startswith("assist.")}
    wanted = {"view", "recognized", "edit", "approve", "clarify", "resign", "cancel", "type", "offer", "slot_selected", "confirm", "receipt", "reset", "clip_fallback"}
    until(lambda: {"assist." + n for n in wanted} <= {e["event"] for e in list(b.seen)})
    expect(names <= {"assist." + n for n in wanted}, "events: %s" % names)
    expect(len(b.told("assist.edit")) == 1 and b.told("assist.clarify") == [{"reply": "clarify_intent"}], "edits: %s" % b.told("assist.edit"))
    expect(not re.search("PRIVATE|Saturday|Sunday|Order", json.dumps(b.seen)), "words in an event")
    return "each step is told once, by name, without words"


def check_keyboard_only(b):
    page = b.mock()
    tab = lambda: page.key("Tab", 9)
    enter = lambda: page.key("Enter", 13, "\r")
    at = lambda: page.js("document.activeElement.id")

    def go(element):
        for _ in range(40):
            if at() == element:
                return expect(page.js("getComputedStyle(document.activeElement).outlineStyle") != "none", "no focus ring on " + element)
            tab()
        raise browser.CheckFailed("the keyboard does not reach %s" % element)
    go("btn-type")
    enter()
    expect(at() == "review-draft", "focus after Type: " + at())
    page.cdp.call("Input.insertText", {"text": WANT})
    go("btn-approve")
    enter()
    expect(at() == "says-title", "focus after Approve: " + at())
    go("btn-slot-2")
    enter()
    expect(at() == "slot-review-title", "focus after choosing: " + at())
    page.booking(OLD)
    go("btn-confirm")
    enter()
    expect(at() == "receipt-title", "focus after Confirm: " + at())
    page.booking(TWO)
    return "the whole conversation by keyboard, with a visible focus that never lands on Approve or Confirm by itself"


def check_small_screens_and_sizes(b):
    page = b.mock()
    page.type("W" * 90 + " to Saturday", approve=False)
    look = """(() => { const seen = [...document.querySelectorAll('button, textarea, a, summary')].filter((e) => e.offsetParent);
      return {width: document.documentElement.scrollWidth, small: seen.filter((e) => e.getBoundingClientRect().height < 43.9).map((e) => e.id || e.textContent),
              out: seen.filter((e) => e.getBoundingClientRect().right > innerWidth).map((e) => e.id), text: parseFloat(getComputedStyle(document.getElementById('review-draft')).fontSize)}; })()"""
    for width in (320, 360, 1280):
        page.cdp.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": 740, "deviceScaleFactor": 1, "mobile": width < 1000})
        page.click("btn-cancel")
        page.type("W" * 90 + " to Saturday", approve=False)
        seen = page.js(look)
        page.set_text("review-draft", WANT)
        page.click("btn-approve")
        page.click("btn-slot-2")
        again = page.js(look)
        page.js("window.scrollTo(0, document.body.scrollHeight)")
        expect(page.js("document.getElementById('simulated').getBoundingClientRect().top") >= 0, "the simulated label scrolls away at %d px" % width)
        page.click("btn-confirm")
        for state in (seen, again, page.js(look)):
            expect(state["width"] <= width and not state["out"] and not state["small"], "%d px: %s" % (width, state))
        expect(24 <= seen["text"] <= 28, "text size %s" % seen["text"])
        page.click("btn-reset")
        page.type("x", approve=False)
    return "no sideways scrolling at 320, 360 and 1280 px, targets of 44 px, text of 26 px, and the simulated label stays in view"


def check_laptop_screens(b):
    """What the customer needs next is on the screen, without scrolling. A browser leaves about 640 px of a 768 px screen."""
    look = """((ids) => ids.map((id) => { const e = document.getElementById(id), r = e.getBoundingClientRect();
      const free = (x, y) => e.contains(document.elementFromPoint(x, y));
      return scrollY === 0 && r.width > 0 && r.top >= 0 && r.bottom <= innerHeight && free(r.left + r.width / 2, r.top + 3) && free(r.left + r.width / 2, r.bottom - 3)
        ? '' : `${id} ends at ${Math.round(r.bottom)}, scrolled ${Math.round(scrollY)}`; }).filter(Boolean))(%s)"""
    problems = []
    turn = ("btn-start", "btn-stop", "btn-type")
    review = ("review-draft", "btn-approve", "btn-edit", "btn-resign", "btn-retype", "btn-cancel")
    offers = ("btn-next-sign", "btn-next-type", "btn-slot-1", "btn-slot-2")
    for width, height in ((1366, 768), (1280, 720), (1366, 640)):
        def sees(state, *ids):
            missing = page.js(look % json.dumps(["simulated", "status", *ids]))
            if missing:
                problems.append("%dx%d %s: %s" % (width, height, state, "; ".join(missing)))
        size = {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False}
        page = live(b, CallStub())
        page.cdp.call("Emulation.setDeviceMetricsOverride", size)
        sees("live start", "btn-connect", "btn-type")
        page = b.mock()
        page.cdp.call("Emulation.setDeviceMetricsOverride", size)
        sees("start", "btn-connect", "btn-type")
        page.connect()
        sees("connected", *turn)
        page.sign(WANT)
        sees("review", *review)
        page.click("btn-approve")
        sees("offers", *offers)
        page.click("btn-slot-2")
        sees("slot", "slot-review", "btn-confirm")
        page.click("btn-confirm")
        sees("receipt", "receipt-new", "btn-again")
        page.click("btn-reset")
        page.type(WANT, approve=False)
        sees("typing", *review)
    expect(not problems, " | ".join(problems))
    return "every next step is on the screen at 1366x768, 1280x720 and 1366x640, without scrolling"


def check_leaving_and_other_tabs(b):
    app = b.app()
    page, other = b.page(app), b.page(app)
    page.connect()
    other.click("btn-connect")
    other.until("/already_open/.test(document.getElementById('error').textContent)", "a second session opened")
    page.js("location.href = 'about:blank'")
    expect(b.heard("realtime.session_closed") == [{"reason": "ended_by_user"}], "leaving does not end the session")
    return "one session in a browser, and closing the page ends it"


if __name__ == "__main__":
    sys.exit(browser.main(sys.modules[__name__], Bench, jobs=3))
