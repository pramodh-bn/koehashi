"""The home, access code, hearing and Deaf pages in a real browser, side by side.

Offline: Sign-Speak is a strict stand-in on this computer, and the camera and
microphone are the browser's fake devices. No key and no credit is used.

    python -m tests.browser_pages [--only NAME] [--jobs N]
"""

import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

from . import browser, kit
from .browser import CheckFailed, expect
from .kit import CREATE, HEARD, IRIS_TEXT, refuse

CODE = "open-sesame-42"
START_ENABLED = "!document.getElementById('btn-start').disabled"
IN_REVIEW = "document.getElementById('review').offsetParent"
ALL_TEXT = "document.documentElement.innerHTML + [...document.querySelectorAll('textarea')].map((e) => e.value).join(' ')"


class Bench(browser.Bench):
    def app(self, stub=None, **options):
        return self.keep(kit.Running(stub, **options))

    def live(self, trouble=None, outcomes=None, **options):
        stub = self.keep(kit.LiveStub(trouble, outcomes))
        return stub, self.app(stub, **options)

    def visit(self, app, path="/", **kwargs):
        return self.keep(browser.Page(self.dev_port, app.address + path, int(app.address.rpartition(":")[2]), **kwargs))

    def page(self, app, side, connect=True, **kwargs):
        page = self.visit(app, "/" + side, **kwargs)
        page.js("window.browserCamera = true")
        if connect:
            page.until("!document.getElementById('btn-connect').disabled", "the consent button is not available")
            page.click("btn-connect")
            page.until(START_ENABLED, "not ready after agreeing")
        return page

    def pages(self, app):
        return self.page(app, "speaker"), self.page(app, "deaf")


def record(page, seconds=0.8):
    page.until(START_ENABLED, "Start is not available")
    page.click("btn-start")
    page.until("!document.getElementById('btn-stop').disabled", "Stop is not available while recording")
    time.sleep(seconds)
    page.click("btn-stop")


def shows(page, element, text, timeout=15):
    page.until("document.getElementById(%s).textContent.includes(%s)" % (json.dumps(element), json.dumps(text)),
               "%s does not show %r" % (element, text), timeout)


def sign(page):
    record(page)
    page.until(IN_REVIEW, "no review of the recognized text")


def check_nothing_before_consent(b):
    _stub, app = b.live()
    for side, wanted in (("speaker", "audio"), ("deaf", "video")):
        page = b.page(app, side, connect=False)
        page.until("!document.getElementById('btn-connect').disabled", "no consent button")
        expect("train its AI models" in page.text("consent-text"), "the consent text does not name the training use")
        expect(page.disabled("btn-start"), "Start is available before consent")
        expect(page.js("probe.camera") == 0, "a device was opened before consent")
        page.click("btn-connect")
        page.until(START_ENABLED, "not ready")
        expect(not page.visible("consent"), "the notice stays after agreeing")
        asked = page.js("probe.constraints[0]")
        expect(bool(asked[wanted]) and not asked["video" if wanted == "audio" else "audio"], "asked for %s" % asked)
        page.click("btn-off")
        page.until("probe.tracks.every((t) => t.readyState === 'ended')", "a device stayed on")
        expect(page.disabled("btn-start") and page.visible("consent"), "still ready after turning the device off")
        expect(page.js("probe.camera") == 1, "the device was opened again")
    return "no device before agreeing; microphone or camera only; off stops it"


def check_full_exchange(b):
    stub, app = b.live()
    speaker, deaf = b.pages(app)
    expect(speaker.js("document.title") != deaf.js("document.title"), "both pages have the same title")
    record(speaker, 1.2)
    shows(deaf, "incoming", HEARD)
    deaf.until("document.getElementById('avatar').currentTime > 0.1", "the avatar video does not play")
    with wave.open(io.BytesIO(stub.uploaded(0))) as sound:
        seconds = sound.getnframes() / sound.getframerate()
        expect((sound.getnchannels(), sound.getframerate()) == (1, 16000), "the sound is not 16 kHz mono")
        expect(0.8 < seconds < 3, "1.2 s of speech became %.1f s" % seconds)
        expect(any(sound.readframes(sound.getnframes())), "the sound is silent")

    deaf.until("document.getElementById('avatar').ended", "the avatar video did not end")
    for button, speed in (("btn-again", 1), ("btn-slow", 0.5)):
        deaf.click(button)
        deaf.until("!document.getElementById('avatar').ended && document.getElementById('avatar').currentTime > 0.05"
                   " && document.getElementById('avatar').playbackRate === %s" % speed, "%s does not replay" % button)
        deaf.until("document.getElementById('avatar').ended", "the replay did not end")

    sign(deaf)
    expect(deaf.text("review-raw") == IRIS_TEXT, "the signer sees %r" % deaf.text("review-raw"))
    expect("does not tell you whether the text is right" in deaf.text("review-meta"), "the score is not explained")
    shows(speaker, "status", "The signer is checking the text.")
    expect(IRIS_TEXT not in speaker.js(ALL_TEXT), "unapproved text is on the hearing page")
    expect(not stub.sent(*CREATE["speech"]), "a voice was made before approval")
    video = stub.uploaded(1)
    expect(video[4:8] == b"ftyp" and b"avc1" in video, "the signing video is not H.264 in MP4")

    deaf.set_text("review-draft", "Corrected <b>by</b> the signer")
    deaf.click("btn-approve")
    shows(speaker, "incoming", "Corrected <b>by</b> the signer")
    shows(speaker, "play-state", "Speaking the approved text.")
    expect(json.loads(stub.sent(*CREATE["speech"])[0][3])["input"] == "Corrected <b>by</b> the signer", "other text was spoken")
    expect(IRIS_TEXT not in speaker.js(ALL_TEXT), "the uncorrected text reached the hearing page")
    for page in (speaker, deaf):
        page.until("document.getElementById('history').children.length === 2", "the conversation is incomplete")
        expect(page.js("document.getElementById('steps').children.length") == 4, "not every step is listed")
    expect(sorted(stub.deleted) == sorted(stub.files), "an upload was left behind")
    return "speech became signing, signing became approved speech; replay and half speed work"


def check_video_length(b):
    probe = shutil.which("ffprobe")
    if not probe:
        return "skipped: no ffprobe"
    stub, app = b.live()
    deaf = b.page(app, "deaf")
    record(deaf, 2.0)
    deaf.until(IN_REVIEW, "no review")
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "fake-camera.mp4"
        file.write_bytes(stub.uploaded(0))
        out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration:stream=codec_name,codec_type",
                              "-of", "json", str(file)], capture_output=True, text=True, timeout=30).stdout
    data = json.loads(out)
    expect([s["codec_name"] for s in data["streams"]] == ["h264"], "streams: %s" % data["streams"])
    expect(1.5 < float(data["format"]["duration"]) < 3.5, "2 s became %s s" % data["format"]["duration"])
    return "H.264, no sound, %s s" % data["format"]["duration"]


def check_one_side_at_a_time(b):
    _stub, app = b.live()
    speaker, deaf = b.pages(app)
    for one, other, words in ((deaf, speaker, "The Deaf person is signing."), (speaker, deaf, "The hearing person is speaking.")):
        one.click("btn-start")
        shows(other, "status", words)
        expect(other.disabled("btn-start") and other.disabled("btn-cancel"), "the other side can act too")
        one.until("!document.getElementById('btn-cancel').disabled", "Cancel is not available")
        one.click("btn-cancel")
        other.until(START_ENABLED, "the other side is still blocked after a cancel")
    expect(app.record()["turns"] == [], "a canceled recording was kept")
    return "either side can start; the other waits and is told why"


def check_double_clicks(b):
    stub, app = b.live()
    speaker, deaf = b.pages(app)
    twice = "(() => {const e = document.getElementById('%s'); e.click(); e.click(); e.click();})()"
    deaf.js(twice % "btn-start")
    deaf.until("!document.getElementById('btn-stop').disabled", "not recording")
    time.sleep(0.6)
    deaf.js(twice % "btn-stop")
    deaf.until(IN_REVIEW, "no review")
    deaf.js(twice % "btn-approve")
    shows(speaker, "incoming", IRIS_TEXT)
    posts = [u for m, u in deaf.js("probe.fetches") if m == "POST"]
    expect(posts == ["/turns", "/turns/1/recording", "/turns/1/approve"], "sent %s" % posts)
    expect([len(stub.sent(*CREATE[k])) for k in ("recognition", "speech")] == [1, 1], "a step ran twice")
    return "three clicks count once"


def check_empty_text_and_discard(b):
    _stub, app = b.live(outcomes={"recognition": ("completed", "")})
    speaker, deaf = b.pages(app)
    sign(deaf)
    expect("IRIS 5 returned no text" in deaf.text("review-raw"), "the empty result is not explained")
    expect(deaf.disabled("btn-approve"), "an empty text can be approved")
    deaf.set_text("review-draft", "typed instead")
    expect(not deaf.disabled("btn-approve"), "typed text cannot be approved")
    deaf.click("btn-discard")
    speaker.until(START_ENABLED, "the conversation did not continue")
    expect(speaker.text("incoming") == "Nothing yet.", "a discarded turn was shown")
    expect(not deaf.visible("review"), "the review stayed open")
    return "empty text is explained; a discard says nothing"


def check_failures_are_visible(b):
    stub, app = b.live({CREATE["avatar"]: [refuse(402, "insufficient_credits")],
                        CREATE["speech"]: [refuse(401, "invalid_api_key")],
                        CREATE["recognition"]: [refuse(403, "forbidden")]})
    speaker, deaf = b.pages(app)
    record(speaker)
    for page in (speaker, deaf):
        shows(page, "error", "insufficient_credits")
    expect(deaf.text("incoming") == HEARD, "the text was lost with the avatar")
    expect("Please read it" in deaf.text("play-state") and not deaf.visible("avatar"), "the missing avatar is not explained")
    record(deaf)
    shows(deaf, "error", "forbidden")
    sign(deaf)
    deaf.until("document.getElementById('error').hidden", "the old error is still shown")
    deaf.click("btn-approve")
    shows(speaker, "error", "invalid_api_key")
    expect(speaker.text("incoming") == IRIS_TEXT, "the approved text was lost with the voice")
    expect(not speaker.visible("voice"), "a player without a voice is shown")
    record(speaker)
    deaf.until("document.getElementById('avatar').currentTime > 0", "no recovery")
    expect(not speaker.visible("error"), "the old error is still shown")
    return "each failure is named on both pages, text stays, and the next turn works"


def check_cancel_while_working(b):
    stub, app = b.live(outcomes={"recognition": ("in_progress", "")})
    speaker, deaf = b.pages(app)
    record(deaf)
    shows(speaker, "status", "IRIS 5 is reading the signing")
    expect(speaker.disabled("btn-cancel"), "the other side can cancel")
    deaf.until("!document.getElementById('btn-cancel').disabled", "Cancel is not available")
    deaf.click("btn-cancel")
    speaker.until(START_ENABLED, "still blocked after a cancel")
    expect(app.record()["turns"][0]["status"] == "stopped", "not recorded as canceled")
    expect(sorted(stub.deleted) == sorted(stub.files) and stub.files, "the upload was left behind")
    return "the job is canceled and the upload deleted"


def check_device_refused(b):
    _stub, app = b.live()
    page = b.page(app, "deaf", connect=False, deny_camera=True)
    page.until("!document.getElementById('btn-connect').disabled", "no consent button")
    page.click("btn-connect")
    shows(page, "error", "could not be turned on")
    expect(page.disabled("btn-start") and not page.disabled("btn-connect"), "no way to try again")
    page.js("window.denyCamera = false")
    page.click("btn-connect")
    page.until(START_ENABLED, "a second try does not work")
    return "explained, and can be tried again"


def check_camera_lost(b):
    stub, app = b.live()
    speaker, deaf = b.pages(app)
    deaf.click("btn-start")
    deaf.until("!document.getElementById('btn-stop').disabled", "not recording")
    deaf.js("probe.tracks.forEach((t) => { t.stop(); t.dispatchEvent(new Event('ended')); })")
    shows(deaf, "error", "The camera stopped working")
    speaker.until(START_ENABLED, "the other side is blocked")
    expect(deaf.visible("consent") and not stub.requests, "a broken recording was sent")
    return "the turn is dropped, nothing is sent, the other side can go on"


def check_slow_recorder(b):
    """People must not be told to begin before the recorder has begun."""
    stub, app = b.live()
    speaker, deaf = b.pages(app)
    deaf.js("""(() => {
      const real = MediaRecorder.prototype.start;
      MediaRecorder.prototype.start = function (...a) { window.beginNow = () => real.apply(this, a); };
    })()""")
    deaf.click("btn-start")
    shows(deaf, "status", "Getting ready")
    time.sleep(0.6)
    expect("Recording" not in deaf.text("status") and deaf.disabled("btn-stop"), "it says Recording too early")
    deaf.js("beginNow()")
    shows(deaf, "status", "Recording.")
    time.sleep(0.6)
    deaf.click("btn-stop")
    deaf.until(IN_REVIEW, "no review")
    deaf.click("btn-discard")
    deaf.until(START_ENABLED, "not ready again")
    deaf.click("btn-start")  # and this time it never begins
    shows(deaf, "error", "could not start recording")
    speaker.until(START_ENABLED, "the other side is blocked")
    expect(len(stub.sent("POST", "/v1/files")) == 1, "an empty recording was sent")
    return "waits for the recorder, and gives up after 5 s"


def check_time_limit(b):
    stub, app = b.live()
    deaf = b.page(app, "deaf")
    deaf.click("btn-start")
    shows(deaf, "status", "seconds left")
    time.sleep(0.8)
    deaf.js("(() => {const now = Date.now; Date.now = () => now() + 31000;})()")
    deaf.until(IN_REVIEW, "the recording did not stop by itself")
    expect(len(stub.sent("POST", "/v1/files")) == 1, "not sent once")
    return "stops and is sent once after 30 s"


def check_live_limit(b):
    _stub, app = b.live(max_live_turns=1)
    speaker, deaf = b.pages(app)
    expect("LIVE" in speaker.text("mode-banner") and "at most 1 live" in speaker.text("mode-banner"), "the limit is not shown")
    record(speaker)
    for page in (speaker, deaf):
        shows(page, "status", "used all its live turns")
        expect(page.disabled("btn-start"), "another turn can start")
    return "shown on both pages and enforced"


def check_keyboard_only(b):
    _stub, app = b.live()
    speaker = b.page(app, "speaker")
    page = b.page(app, "deaf", connect=False)

    def focused():
        return page.js("document.activeElement.id")

    def tab_to(element):
        for _ in range(25):
            if focused() == element:
                return
            page.key("Tab", 9)
        raise CheckFailed("Tab does not reach " + element)
    page.until("!document.getElementById('btn-connect').disabled", "no consent button")
    tab_to("btn-connect")
    page.key("Enter", 13, "\r")
    page.until("document.activeElement.id === 'btn-start'", "focus did not move to Start")
    page.key("Enter", 13, "\r")
    page.until("document.activeElement.id === 'btn-stop'", "focus did not move to Stop")
    time.sleep(0.6)
    page.key("Enter", 13, "\r")
    page.until("document.activeElement.id === 'review-draft'", "focus did not move to the text")
    page.key("End", 35)
    page.cdp.call("Input.insertText", {"text": "!"})
    tab_to("btn-approve")
    page.key("Enter", 13, "\r")
    shows(speaker, "incoming", IRIS_TEXT + "!")
    page.until("document.activeElement !== document.body", "focus was lost")
    return "a whole turn with Tab and Enter; Approve is never focused by itself"


def check_narrow_screen(b):
    _stub, app = b.live()
    speaker, deaf = b.pages(app)
    record(speaker)
    shows(deaf, "incoming", HEARD)
    sign(deaf)
    for page in (speaker, deaf):
        page.js("document.querySelector('details').open = true")
        page.cdp.call("Emulation.setDeviceMetricsOverride", {"width": 360, "height": 740, "deviceScaleFactor": 1, "mobile": True})
        page.until("innerWidth === 360", "the page is wider than the screen")
        expect(page.js("document.documentElement.scrollWidth") <= 360, "the page scrolls sideways")
        small = page.js("[...document.querySelectorAll('button')].filter((e) => e.offsetParent && "
                        "(e.offsetHeight < 44 || e.getBoundingClientRect().right > 360)).map((e) => e.id)")
        expect(not small, "too small or cut off: %s" % small)
        unnamed = page.js("[...document.querySelectorAll('button,textarea,video,audio,a')].filter((e) => !("
                          "e.textContent.trim() || e.ariaLabel || (e.labels && e.labels.length))).map((e) => e.id)")
        expect(not unnamed, "no accessible name: %s" % unnamed)
    return "360 px wide without sideways scrolling; every control has a name"


def check_reload_and_close(b):
    _stub, app = b.live()
    speaker, deaf = b.pages(app)
    sign(deaf)
    deaf.js("location.reload()")
    deaf.until(IN_REVIEW + " && document.getElementById('review-raw').textContent === %s" % json.dumps(IRIS_TEXT),
               "the review is gone after a reload")
    deaf.click("btn-approve")
    shows(speaker, "play-state", "Speaking")
    speaker.js("location.reload()")
    shows(speaker, "play-state", "Press play to hear it.")
    expect(speaker.js("document.getElementById('voice').paused"), "the voice starts again by surprise")
    for recorder_begins in (True, False):
        other = b.page(app, "deaf")
        if not recorder_begins:
            other.js("MediaRecorder.prototype.start = () => {}")
        other.click("btn-start")
        shows(speaker, "status", "The Deaf person is signing.")
        shows(other, "status", "Recording." if recorder_begins else "Getting ready")
        other.js("location.href = 'about:blank'")
        shows(speaker, "status", "Nobody is acting.", timeout=4)
    return "a reload keeps the review and stays quiet; a closed page frees the turn"


def check_server_gone(b):
    _stub, app = b.live()
    page = b.page(app, "speaker")
    app.close()
    shows(page, "status", "not answering")
    expect(page.disabled("btn-start"), "a turn can start without the server")
    return "said plainly"


def check_mock_is_labeled(b):
    app = b.app()
    speaker, deaf = b.pages(app)
    for page in (speaker, deaf):
        expect("MOCK MODE" in page.text("mode-banner"), "mock mode is not labeled")
        expect("only to the computer that runs this app" in page.text("consent-text"), "wrong consent text in mock mode")
        expect(page.js("document.getElementById('home-link').href") == app.address + "/", "no link to all pages")
    record(speaker)
    shows(deaf, "incoming", "[mock] ")
    shows(deaf, "play-state", "MOCK avatar")
    sign(deaf)
    expect(deaf.text("review-raw").startswith("[mock] "), "a sample answer is not labeled")
    deaf.click("btn-approve")
    shows(speaker, "incoming", "[mock] ")
    shows(speaker, "play-state", "Mock voice: silence.")
    shows(speaker, "cost", "Nothing was charged.")
    return "banner, texts, avatar, voice and cost all say mock"


def check_same_origin_only(b):
    app = b.app()
    page = b.page(app, "deaf")
    sign(page)
    page.click("btn-approve")
    page.until(START_ENABLED, "not finished")
    others = [r["url"] for r in page.requests() if not r["url"].startswith((app.address + "/", "data:", "blob:"))]
    expect(not others, "requests went to %s" % others)
    return "the page talks only to its own server"

def check_home(b):
    for app, words in ((b.app(), "MOCK MODE"), (b.live()[1], "LIVE")):
        page = b.visit(app)
        shows(page, "mode-banner", words)
        links = page.js("[...document.querySelectorAll('a')].map((e) => new URL(e.href).pathname)")
        expect(links == ["/speaker", "/deaf", "/realtime"], "links: %s" % links)
        expect("shares it" in page.js("document.body.textContent"), "it does not say that the conversation is shared")
        expect(page.js("probe.camera") == 0, "a device was opened")
        page.cdp.call("Emulation.setDeviceMetricsOverride", {"width": 360, "height": 740, "deviceScaleFactor": 1, "mobile": True})
        page.until("innerWidth === 360", "the page is wider than the screen")
        for link in links:
            page.key("Tab", 9)
            expect(page.js("new URL(document.activeElement.href).pathname") == link, "Tab does not reach " + link)
            expect(page.js("getComputedStyle(document.activeElement).outlineStyle") != "none", "no visible focus")
    return "mode shown, three choices by keyboard, fits 360 px, says the conversation is shared"


def check_access_code(b):
    stub, app = b.live(access_code=CODE)
    kept = b.visit(app, "/deaf", ready="document.activeElement.id === 'code'")
    expect(kept.js("document.title") == "Koehashi \u2014 Access code", "no request for the code")
    expect(kept.js("document.getElementById('code').labels[0].textContent") == "Access code", "the field has no label")
    kept.cdp.call("Input.insertText", {"text": "not the code"})
    kept.key("Enter", 13, "\r")
    shows(kept, "problem", "That is not the access code.")
    kept.until("document.activeElement.id === 'code' && !document.getElementById('btn-enter').disabled", "cannot try again")
    kept.set_text("code", "")
    kept.cdp.call("Input.insertText", {"text": CODE})
    kept.key("Enter", 13, "\r")
    kept.until("document.title.endsWith('Deaf person')", "the page did not open")
    expect(CODE not in kept.js(ALL_TEXT) and not kept.js("document.cookie"), "the code or the cookie can be read by the page")
    kept.js("window.browserCamera = true")
    kept.until("!document.getElementById('btn-connect').disabled", "no consent button")
    kept.click("btn-connect")
    sign(kept)
    expect(kept.text("review-raw") == IRIS_TEXT, "the conversation does not work after the code")
    app.app.server.RequestHandlerClass._may_enter = lambda self: False  # as after a restart, with a new cookie
    kept.until("document.title.endsWith('Access code')", "an old cookie does not lead back to the code")
    expect(not stub.sent(*CREATE["speech"]), "something was spoken")
    return "asked before anything else, wrong code explained, by keyboard; a restart asks again"


def check_quiet_console(b):
    """Every page, in both modes, loads and can be left and reloaded without an error."""
    for app in (b.app(), b.live()[1]):
        for path in ("/", "/speaker", "/deaf", "/realtime"):
            page = b.visit(app, path)
            page.js("location.reload()")
            page.until(browser.MODE_SHOWN, "the page did not load again")
            if path != "/":
                page.click("home-link")
                page.until("document.title === 'Koehashi'", "the link home does not work")
                page.js("history.back()")
                page.until("document.title !== 'Koehashi' && " + browser.MODE_SHOWN, "going back does not work")
            page.requests()
            loud = [e for e in page.cdp.events if e["method"] == "Runtime.exceptionThrown"
                    or e["method"] == "Runtime.consoleAPICalled" and e["params"]["type"] in ("error", "warning")
                    or e["method"] == "Log.entryAdded" and e["params"]["entry"]["level"] in ("error", "warning")]
            expect(not loud, "%s: %s" % (path, json.dumps(loud)[:500]))
    return "no error or warning on any page, also after a reload, the link home and going back"


def check_reduced_motion(b):
    page = b.page(b.app(), "deaf", connect=False)
    page.cdp.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
    expect(page.js("matchMedia('(prefers-reduced-motion: reduce)').matches"), "not emulated")
    moving = page.js("[...document.querySelectorAll('*')].filter((e) => {const s = getComputedStyle(e);"
                     "return s.animationName !== 'none' || parseFloat(s.transitionDuration) > 0;}).length")
    expect(moving == 0, "%s elements move" % moving)
    return "nothing on the page moves by itself"


if __name__ == "__main__":
    sys.exit(browser.main(sys.modules[__name__], Bench, jobs=3))
