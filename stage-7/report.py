"""The round trip's result, as a page to open and as plain text.

The page has no script and loads nothing except the two media files beside it.
"""

from html import escape

STYLE = """
* { box-sizing: border-box; }
body { margin: 0; font: 1rem/1.5 system-ui, sans-serif; color: #1b2430; background: #f3f5f8; }
header { background: #12344d; color: #fff; padding: 0.75rem 1rem; }
h1 { margin: 0; font-size: 1.3rem; }
header p { margin: 0.25rem 0 0; }
h2 { margin: 0 0 0.5rem; font-size: 1.1rem; }
main { max-width: 60rem; margin: 0 auto; padding: 1rem; display: grid; gap: 1rem; }
.banner { margin: 0; padding: 0.6rem 1rem; font-weight: 600; }
.mock { background: #fff0c2; color: #4d3800; border-bottom: 3px solid #a87900; }
.live { background: #d8f0df; color: #0d4a24; border-bottom: 3px solid #1c7a40; }
.card { background: #fff; border: 1px solid #cdd5de; border-radius: 0.5rem; padding: 1rem; min-width: 0; }
.result { border: 3px solid #2a6f97; }
.text { margin: 0; font-size: 1.4rem; line-height: 1.35; white-space: pre-wrap; overflow-wrap: anywhere; }
.none { font-style: italic; color: #4a5563; }
.meta { margin: 0.5rem 0 0; color: #4a5563; overflow-wrap: anywhere; }
.problem { margin: 0.5rem 0 0; padding: 0.5rem 0.8rem; background: #fbdcdc; color: #6f1414; border-left: 5px solid #a32020; overflow-wrap: anywhere; }
audio, video { display: block; width: 100%; max-height: 26rem; }
video { background: #10181f; }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; }
caption { text-align: left; font-weight: 600; }
th, td { text-align: left; padding: 0.35rem 0.6rem; border-bottom: 1px solid #cdd5de; vertical-align: top; }
:focus-visible { outline: 3px solid #d9730d; outline-offset: 2px; }
"""

STATES = {"completed": "done", "failed": "failed", "stopped": "stopped", "not_run": "not run", "running": "unfinished"}


def seconds(ms):
    return "-" if ms is None else "%.1f s" % (ms / 1000)


def dollars(value):
    return "unknown" if value is None else "$%.4f" % value


def cost_line(record):
    amount = dollars(record["estimated_cost_usd"])
    if not record["cost_is_complete"]:
        amount += " or more, because the cost of at least one step is unknown"
    if record["mock"]:
        return "Nothing was charged. At the live rates, these made-up lengths would cost %s." % amount
    return "Estimated cost: %s, from the billed seconds and the 2026-12-29 rates. The Sign-Speak account shows the real charge." % amount


def cleanup_line(record):
    files = record["cleanup"]["files"]
    where = "the stand-in" if record["mock"] else "Sign-Speak"
    if not files:
        return "No file was uploaded."
    left = [entry["file_id"] or "one whose id never arrived" for entry in files if not entry["deleted"]]
    if left:
        return "WARNING: not confirmed deleted from %s: %s." % (where, ", ".join(left))
    return "Deleted from %s: %d of %d uploaded files." % (where, len(files), len(files))


def problem_line(hop):
    error = hop["error"]
    status = ", HTTP %d" % error["http_status"] if error["http_status"] else ""
    return "%s: %s (%s%s)" % (hop["label"], error["message"], error["code"], status)


def details(hop):
    parts = []
    if hop["model_reported"] or hop["model_requested"]:
        parts.append("Model: %s" % (hop["model_reported"] or hop["model_requested"]))
    if hop["relative_score"] is not None:
        parts.append("Relative score: %s (not a percentage of correctness)" % hop["relative_score"])
    if hop["duration_ms"] is not None:
        parts.append("Took %s" % seconds(hop["duration_ms"]))
    return " · ".join(parts)


def text_or_note(text, hop):
    if text is None:
        return '<p class="text none">Nothing: this step is %s.</p>' % (
            "missing" if hop["status"] == "completed" else STATES[hop["status"]])
    if not text.strip():
        return '<p class="text none">Sign-Speak returned no text.</p>'
    return '<p class="text">%s</p>' % escape(text)


def card(title, body, hop=None, css=""):
    note = "<p class=\"meta\">%s</p>" % escape(details(hop)) if hop and details(hop) else ""
    problem = '<p class="problem">%s</p>' % escape(problem_line(hop)) if hop and hop["error"] else ""
    return '<section class="card %s"><h2>%s</h2>%s%s%s</section>' % (css, escape(title), body, note, problem)


def page(record, media):
    hops = {hop["hop"]: hop for hop in record["hops"]}
    banner = ("MOCK: an offline stand-in made this. Nothing was recognized or signed." if record["mock"]
              else "LIVE: these are Sign-Speak's own results.")
    audio = ('<audio controls src="speech.mp3" aria-label="Generated speech"></audio>' if "speech.mp3" in media
             else '<p class="text none">No audio.</p>')
    video = ('<video controls playsinline src="avatar.mp4" aria-label="Signing avatar video"></video>' if "avatar.mp4" in media
             else '<p class="text none">No video.</p>')
    rows = "".join(
        "<tr><th scope=\"row\">%s</th><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            escape(hop["label"]), STATES.get(hop["status"], hop["status"]), seconds(hop["duration_ms"]),
            escape(" → ".join(s["status"] for s in hop["job"]["statuses"]) if hop["job"] else "-"),
            "-" if hop["billed_seconds"] is None else "%.1f" % hop["billed_seconds"],
            "-" if hop["status"] == "not_run" else dollars(hop["estimated_cost_usd"]))
        for hop in record["hops"])
    cards = [
        card("1. Original text", '<p class="text">%s</p>' % escape(record["original_text"])),
        card("2. Text to speech", audio, hops["speech"]),
        card("3. What speech to text heard", text_or_note(record["heard_text"], hops["transcription"]), hops["transcription"]),
        card("4. Signing avatar, signing the text from step 3", video, hops["avatar"]),
        card("5. What IRIS 5 recognized in the avatar video", text_or_note(record["recognized_text"], hops["recognition"]),
             hops["recognition"], "result"),
        '<section class="card"><h2>Details</h2><div class="scroll" tabindex="0" role="region" aria-label="Step details">'
        '<table><caption>Run %s, total %s, started %s</caption><thead><tr><th scope="col">Step</th><th scope="col">Result</th>'
        '<th scope="col">Time</th><th scope="col">Job status</th><th scope="col">Billed seconds</th><th scope="col">Estimated cost</th>'
        '</tr></thead><tbody>%s</tbody></table></div><p class="meta">%s</p><p class="%s">%s</p>'
        '<p class="meta">Full record: record.json</p></section>' % (
            escape(record["status"]), seconds(record["total_ms"]), escape(record["started_at"]), rows,
            escape(cost_line(record)), "meta" if record["cleanup"]["complete"] else "problem", escape(cleanup_line(record))),
        '<section class="card"><h2>What this does and does not show</h2><p class="meta">IRIS 5 is sent only the avatar video, never '
        'the text. Its answer is shown exactly as returned. One sentence signed by an avatar says nothing about how well IRIS 5 '
        'understands Deaf people, and no signer has checked the avatar\'s signing.</p></section>',
    ]
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; media-src \'self\' file:; '
            'style-src \'unsafe-inline\'; img-src data:">'
            '<meta name="viewport" content="width=device-width, initial-scale=1"><link rel="icon" href="data:,">'
            '<title>Koehashi round trip (%s)</title><style>%s</style></head><body><header><h1>Koehashi round trip</h1>'
            '<p>New for the IRIS 5 Hackathon. Made-up text, voice and avatar; no person was recorded.</p></header>'
            '<p id="mode-banner" class="banner %s" role="note">%s</p><main>%s</main></body></html>\n'
            % (record["mode"], STYLE, record["mode"], escape(banner), "".join(cards)))


def summary(record):
    def shown(text):
        return "(none)" if text is None else "(empty)" if not text.strip() else text

    lines = ["", "%s run %s in %s" % (record["mode"].upper(), record["status"], seconds(record["total_ms"])),
             "  Original text:     %s" % record["original_text"],
             "  Speech to text:    %s" % shown(record["heard_text"]),
             "  IRIS 5 recognized: %s" % shown(record["recognized_text"]), ""]
    for hop in record["hops"]:
        billed = "" if hop["billed_seconds"] is None else ", %.1f s billed, %s" % (
            hop["billed_seconds"], dollars(hop["estimated_cost_usd"]))
        lines.append("  %-24s %-8s %7s%s" % (hop["label"], STATES.get(hop["status"], hop["status"]),
                                             seconds(hop["duration_ms"]), billed))
        if hop["error"]:
            lines.append("    " + problem_line(hop))
    return "\n".join(lines + ["", cost_line(record), cleanup_line(record)])
