"""What the pages report, and two strangers on one server, in a real browser.

Offline, like the other browser checks. The second stranger uses the other name
of this computer, because browsers keep cookies apart by host name.

    python -m tests.browser_events [--only NAME] [--jobs N]
"""

import json
import sys

from app import events

from . import browser, browser_pages, browser_realtime
from .browser import expect
from .browser_pages import START_ENABLED, record, shows, sign
from .kit import IRIS_TEXT, until


class Bench(browser_pages.Bench):
    def app(self, stub=None, **options):
        self.seen = []
        bus = events.EventBus("live" if stub else "mock")
        bus.subscribe(self.seen.append)
        return super().app(stub, emit=bus.emit, **options)

    def told(self, path, wanted):
        """Exactly these events came from the page, each as name or (name, field, value).

        In any order: reports sent at almost the same time can overtake each other on their way.
        """
        fields = dict(w[:2] for w in wanted if not isinstance(w, str))

        def now():
            return sorted(str((e["event"], fields[e["event"]], e[fields[e["event"]]]) if e["event"] in fields else e["event"])
                          for e in list(self.seen) if e["event"] in events.PAGE_EVENTS and e["path"] == path)
        try:
            until(lambda: len(now()) >= len(wanted))
        except AssertionError:
            pass
        expect(now() == sorted(map(str, wanted)), "%s told %s" % (path, now()))

    def heard(self, *names):
        """Waits until the server has these events."""
        until(lambda: set(names) <= {e["event"] for e in list(self.seen)})

    def realtime(self, app, **kwargs):
        return self.keep(browser_realtime.Page(self.dev_port, app.address + "/realtime", int(app.address.rpartition(":")[2]), **kwargs))


def check_turn_pages(b):
    _stub, app = b.live()
    speaker, deaf = b.pages(app)
    record(speaker)
    shows(deaf, "play-state", "Signed by")
    deaf.until("document.getElementById('avatar').ended", "the avatar video did not end")
    sign(deaf)
    for text in ("private one", "private two"):
        deaf.set_text("review-draft", text)
    deaf.click("btn-approve")
    deaf.until(START_ENABLED, "not finished")
    sign(deaf)
    deaf.click("btn-discard")
    deaf.until(START_ENABLED, "not finished")
    sign(deaf)
    deaf.click("btn-approve")
    deaf.until(START_ENABLED, "not finished")
    b.told("/speaker", ["consent.given", "record.start", "record.stop"])
    b.told("/deaf", ["consent.given", "avatar.play", "record.start", "record.stop", "review.edit", ("approve.click", "edited", True),
                     "record.start", "record.stop", "discard.click", "record.start", "record.stop", ("approve.click", "edited", False)])
    expect("private" not in json.dumps(b.seen) and IRIS_TEXT not in json.dumps(b.seen), "text is in an event")
    return "agreeing, recording, editing once, deciding and watching are reported, without text"


def check_real_time_page(b):
    app = b.app()
    page = b.realtime(app)
    page.connect()
    page.sign("PRIVATE")
    page.set_text("review-draft", "PRIVATE TOO")
    page.click("btn-approve")
    page.set_text("reply-text", "Noon.")
    page.js("document.getElementById('reply-form').requestSubmit()")
    page.until("koehashiMock.received.some((e) => e.type === 'slg.render')", "no reply sent")
    page.emit({"type": "slg.render.started", "item_id": "a", "text": "Noon."}, {"type": "slg.render.done", "item_id": "a", "status": "completed"})
    b.heard("realtime.avatar_done")  # it comes over the connection that End closes
    page.click("btn-save")
    page.click("btn-hangup")
    page.until("!document.getElementById('btn-connect').disabled", "the session did not end")
    page.connect()
    page.set_text("reply-text", "Never signed")
    page.js("document.getElementById('reply-form').requestSubmit()")
    page.emit({"type": "session.ended", "reason": "worker_error"})
    b.told("/realtime", [
        "consent.given", "record.start", "record.stop", "review.edit", ("approve.click", "edited", True), ("reply.click", "chars", 5),
        "realtime.avatar_requested", ("realtime.avatar_done", "outcome", "signed"), "record.save", "session.end",
        ("realtime.session_closed", "reason", "ended_by_user"), "consent.given", ("reply.click", "chars", 12), "realtime.avatar_requested",
        ("realtime.session_closed", "reason", "worker_error"), ("realtime.avatar_done", "outcome", "ended")])
    expect(sum(e["event"] == "realtime.session_opened" for e in b.seen) == 2, "sessions opened")
    expect(not any(word in json.dumps(b.seen) for word in ("PRIVATE", "Noon", "Never")), "text is in an event")
    return "session, signing, decision, reply, avatar and saving are reported, without text"


def check_closing_and_no_camera(b):
    app = b.app()
    page = b.realtime(app)
    page.connect()
    page.click("btn-save")
    page.js("location.href = 'about:blank'")
    b.told("/realtime", ["consent.given", "record.save", ("realtime.session_closed", "reason", "ended_by_user")])
    b.seen.clear()
    blocked = b.realtime(app, deny_camera=True)
    blocked.click("btn-connect")
    b.told("/realtime", ["consent.given", "device.failed"])
    blocked = b.page(app, "deaf", connect=False, deny_camera=True)
    blocked.until("!document.getElementById('btn-connect').disabled", "no consent button")
    blocked.click("btn-connect")
    b.told("/deaf", ["consent.given", "device.failed"])
    return "a closed page still reports the saved record and the end of its session; a refused camera is reported, and is not a session"


def check_strangers(b):
    app = b.app(separate=True)
    speaker, deaf = b.pages(app)
    app.address = app.address.replace("localhost", "127.0.0.1")
    other = b.page(app, "deaf")
    record(speaker)
    shows(deaf, "incoming", "[mock] ")
    sign(deaf)
    sign(other)  # at the same time
    deaf.set_text("review-draft", "ONLY FOR US")
    deaf.click("btn-approve")
    shows(speaker, "incoming", "ONLY FOR US")
    expect(other.visible("review") and other.text("incoming") == "Nothing yet.", "the other visitor's page changed")
    expect("ONLY FOR US" not in other.js(browser_pages.ALL_TEXT), "a stranger sees the text")
    for page in (deaf, speaker, other):
        expect("Only this browser" in page.text("sharing"), "the page does not say whose conversation it is")
        expect(not page.js("document.cookie"), "the page can read the cookie")
    home = b.visit(app)
    shows(home, "sharing", "Other visitors have their own")
    expect("shares it" not in home.js("document.body.textContent"), "the home page still says that it is shared")
    expect("does not save" in home.text("kept"), "the home page does not say what is kept")
    return "two visitors at once, each with their own conversation on both pages, and the pages say so"


def check_too_many_requests(b):
    app = b.app(max_requests=30)
    page = b.page(app, "deaf")
    while app.request("GET", "/config").status == 200:
        pass
    page.click("btn-start")
    shows(page, "error", "Too many requests")
    expect("not answering" not in page.text("status"), "the page thinks the app is gone")
    return "said plainly, and the page keeps following the conversation"


if __name__ == "__main__":
    sys.exit(browser.main(sys.modules[__name__], Bench, jobs=3))
