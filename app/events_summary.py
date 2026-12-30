"""How people used the app, from its events.

    python -m app.events_summary runs/2026-12-30/events.jsonl
    python -m app.events_summary saved-hosting-log.txt

Lines that are not events are counted and never shown. RUN.md explains the events.
"""

import argparse
import collections
import json
import statistics
import sys
from pathlib import Path

from .events import checked

ENVELOPE = ("schema", "v", "seq", "ts", "run", "mode", "event")
FUNNEL = (("page.view", ("page.view",)), ("consent.given", ("consent.given",)), ("record.start", ("record.start",)),
          ("record.stop", ("record.stop",)), ("approve.click", ("approve.click",)), ("reply", ("reply.sent", "reply.click")))
PROBLEMS = ("turn.failed", "realtime.session_failed", "device.failed", "login.fail", "limit.reached", "rate_limited")


def read(data):
    """(events, how many other lines). The text around an event, such as a time stamp, is ignored."""
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", "replace")
    found, others = [], 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line[line.index("{"):])
            if event.get("schema") != "koehashi-event" or event.get("v") != 1 or event.get("mode") not in ("mock", "live"):
                raise ValueError
            fields = checked(event.get("event"), {k: v for k, v in event.items() if k not in ENVELOPE})
            found.append({"event": event["event"], "run": str(event.get("run")), "mode": event["mode"], **fields})
        except (ValueError, AttributeError):
            others += 1
    return found, others


def table(rows):
    wide = max(len(name) for name, _n, _note in rows)
    return ["  %-*s %6d%s" % (wide, name, n, note) for name, n, note in rows]


def summary(events, others):
    count = collections.Counter(e["event"] for e in events)
    lines = ["No events."]
    if events:
        modes = collections.Counter(e["mode"] for e in events)
        lines = ["%d events from %d program runs (%s)" % (len(events), len({e["run"] for e in events}),
                                                         ", ".join("%d %s" % (n, mode) for mode, n in sorted(modes.items())))]
        lines += ["", "Funnel (counts of actions, not of people)"]
        rows, before = [], None
        for step, names in FUNNEL:
            n = sum(count[name] for name in names)
            rows.append((step, n, "   %3.0f%% of the step before" % (100 * n / before) if before else ""))
            before = n
        lines += table(rows)

        fixed = sum(e["event"] == "signer.approved" and e["edited"] for e in events)
        lines += ["", "Signed turns on the two pages: %d approved (%d corrected first), %d discarded"
                  % (count["signer.approved"], fixed, count["signer.discarded"])]
        waits = [e["stop_to_final_ms"] for e in events if e["event"] == "turn.completed" and e["stop_to_final_ms"] is not None]
        if waits:
            lines.append("Time from recording to text: median %.1f s, longest %.1f s"
                         % (statistics.median(waits) / 1000, max(waits) / 1000))
        costs = [e["cost_usd"] for e in events if e["mode"] == "live" and e.get("cost_usd") is not None]
        lines.append("Estimated live cost of finished turns and clips, without real-time sessions: $%.4f" % sum(costs))

        problems = collections.Counter(" ".join([e["event"], *(e[f] for f in ("hop", "code", "limit") if e.get(f))])
                                       for e in events if e["event"] in PROBLEMS)
        lines += ["", "Errors and limits"]
        lines += table([(name, n, "") for name, n in sorted(problems.items())]) if problems else ["  none"]
        lines += ["", "All events", *table([(name, n, "") for name, n in sorted(count.items())])]
    if others:
        lines += ["", "%d other lines were not events and are left out." % others]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m app.events_summary", description="Count the events of the app.")
    parser.add_argument("file", type=Path, help="an events.jsonl file, or a saved log that contains the events")
    path = parser.parse_args(argv).file
    try:
        data = path.read_bytes()
    except OSError as err:
        print("The file could not be read (%s)." % type(err).__name__, file=sys.stderr)
        return 2
    print(summary(*read(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
