"""Events: what one looks like, what may never be in it, where it is written, and the summary."""

import contextlib
import io
import json
import re
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from app import events, events_summary

from . import kit

SECRET = "PRIVATE words https://x.example/?sig=1"


def lines(text):
    return [json.loads(line) for line in text.splitlines()]


class BusTests(unittest.TestCase):
    def setUp(self):
        self.seen, self.said = [], io.StringIO()
        self.bus = events.EventBus("mock")
        self.bus.subscribe(self.seen.append)
        redirect = contextlib.redirect_stderr(self.said)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def test_every_event_says_what_when_and_in_which_order(self):
        self.assertTrue(self.bus.emit("page.view", path="/deaf"))
        self.assertTrue(self.bus.emit("login.ok"))
        first, second = self.seen
        self.assertEqual({k: first[k] for k in ("schema", "v", "seq", "mode", "event", "path")},
                         {"schema": "koehashi-event", "v": 1, "seq": 1, "mode": "mock", "event": "page.view", "path": "/deaf"})
        self.assertEqual((second["seq"], second["run"]), (2, first["run"]))
        self.assertEqual(datetime.fromisoformat(first["ts"]).utcoffset(), timedelta(0))
        self.assertNotEqual(events.EventBus("mock").run, self.bus.run)  # two programs can share one file

    def test_events_from_many_threads_stay_whole_and_in_order(self):
        folder, out = kit.Case.folder(self), io.StringIO()
        printer = events.EventPrinter(out)
        self.bus.subscribe(events.EventLog(folder))
        self.bus.subscribe(printer)
        threads = [threading.Thread(target=lambda: [self.bus.emit("reply.sent", chars=n) for n in range(40)]) for _ in range(12)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        printer.close()
        file, = folder.glob("*/events.jsonl")
        for text in (file.read_text(encoding="utf-8"), out.getvalue()):
            self.assertEqual([e["seq"] for e in lines(text)], list(range(1, 481)))
        self.assertEqual(sorted(e["chars"] for e in self.seen), sorted(list(range(40)) * 12))

    def test_what_is_not_in_the_list_is_dropped_without_repeating_it(self):
        for name, fields in ((SECRET, {}), ("page.view", {}), ("page.view", {"path": SECRET}), ("login.fail", {"code": SECRET}),
                             ("reply.sent", {"chars": SECRET}), ("reply.sent", {"chars": -1}), ("reply.sent", {"chars": True}),
                             ("reply.sent", {"chars": 1, "text": SECRET}), ("signer.approved", {"edited": SECRET}),
                             ("turn.spoken", {"billed_seconds": float("nan"), "cost_usd": None}), (["x"], {})):
            self.assertFalse(self.bus.emit(name, **fields), (name, fields))
        self.assertEqual(self.seen, [])
        self.assertIn("dropped", self.said.getvalue())
        self.assertNotIn("PRIVATE", self.said.getvalue())
        self.bus.emit("login.ok")
        self.assertEqual(self.seen[0]["seq"], 1)  # no gap

    def test_an_unknown_error_code_becomes_other(self):
        for code, kept in (("job_failed", "job_failed"), (SECRET, "other"), (None, "other"), ("a" * 41, "other"), ("s8k_x-1", "other")):
            self.bus.emit("turn.failed", side="deaf", hop="recognition", code=code)
            self.assertEqual(self.seen[-1]["code"], kept)

    def test_a_listener_that_fails_stops_nothing(self):
        def broken(_event):
            raise RuntimeError(SECRET)
        bus = events.EventBus("live")
        bus.subscribe(broken)
        bus.subscribe(self.seen.append)
        self.assertTrue(bus.emit("login.ok"))
        self.assertEqual(self.seen[0]["mode"], "live")
        self.assertNotIn("PRIVATE", self.said.getvalue())


class LogTests(kit.Case):
    def test_one_file_a_day_and_only_ever_added_to(self):
        folder = self.folder()
        for day in ("2026-12-30", "2026-12-30", "2026-12-31"):
            events.EventLog(folder)({"ts": day + "T23:59:59.000+00:00", "event": "login.ok"})  # each like a new program
        self.assertEqual({p.parent.name: len(lines(p.read_text())) for p in folder.glob("*/events.jsonl")},
                         {"2026-12-30": 2, "2026-12-31": 1})

    def test_a_full_disk_or_closed_output_stops_nothing_and_is_said_once(self):
        blocked = self.folder() / "file"
        blocked.write_text("in the way")
        said, closed = io.StringIO(), io.StringIO()
        closed.close()
        log, printer = events.EventLog(blocked), events.EventPrinter(closed)
        with contextlib.redirect_stderr(said):
            for _ in range(3):
                log({"ts": "2026-12-30T00:00:00.000+00:00", "event": "login.ok"})
                printer({"event": "login.ok"})
            printer.close()
        self.assertEqual(said.getvalue().count("events could not be written"), 1)

    def test_an_output_that_stands_still_holds_up_nothing(self):
        """Such as a Windows console in which someone selects text."""
        go_on, out = threading.Event(), io.StringIO()
        stuck = mock.Mock(write=lambda line: go_on.wait(20) and out.write(line))
        printer = events.EventPrinter(stuck, most=5)
        bus = events.EventBus("mock")
        bus.subscribe(printer)
        started = time.monotonic()
        for n in range(50):
            bus.emit("reply.sent", chars=n)
        printer.close(0.1)
        self.assertLess(time.monotonic() - started, 5)
        go_on.set()
        kit.until(lambda: len(out.getvalue().splitlines()) >= 5)
        self.assertEqual([e["chars"] for e in lines(out.getvalue())][:5], [0, 1, 2, 3, 4])  # the rest was left out


class FromPageTests(unittest.TestCase):
    PAGE = {"consent.given": {}, "device.failed": {}, "record.start": {}, "record.stop": {}, "review.edit": {},
            "approve.click": {"edited": True}, "discard.click": {}, "reply.click": {"chars": 12}, "avatar.play": {},
            "session.end": {}, "record.save": {}, "realtime.session_closed": {"reason": "time_limit"},
            "realtime.avatar_requested": {}, "realtime.avatar_done": {"outcome": "signed"}}

    def read(self, data):
        return events.from_page(data if isinstance(data, bytes) else json.dumps(data).encode())

    def test_only_the_listed_events_are_accepted(self):
        self.assertEqual(set(self.PAGE), set(events.PAGE_EVENTS))
        for name, fields in self.PAGE.items():
            fields = {"path": "/deaf", **fields}
            self.assertEqual(self.read({"event": name, **fields}), (name, fields))

    def test_everything_else_is_refused(self):
        for data in (b"", b"no json", b"\xff", b"[]", b"5", {}, {"event": 5}, {"event": ["record.start"]},
                     {"event": "login.ok"}, {"event": "turn.completed", "path": "/deaf"}, {"event": "record.start"},
                     {"event": "record.start", "path": "/other"}, {"event": "record.start", "path": "/deaf", "text": "x"},
                     {"event": "record.start", "path": "/deaf", "seq": 1}, {"event": "reply.click", "path": "/deaf", "chars": "x"}):
            with self.assertRaises(ValueError, msg=data):
                self.read(data)

    def test_a_closing_reason_is_one_of_ours_or_other(self):
        for reason, kept in (("connection_lost", "connection_lost"), ("call_refused_402", "call_refused"), (SECRET, "other"),
                             ("i_typed_this", "other"), (None, "other")):
            self.assertEqual(self.read({"event": "realtime.session_closed", "path": "/realtime", "reason": reason})[1]["reason"], kept)


class SummaryTests(kit.Case):
    def file(self, *made, extra=b"", prefix=b""):
        path, seen = self.folder() / "events.jsonl", []
        bus = events.EventBus("mock")
        bus.subscribe(seen.append)
        for name, fields in made:
            self.assertTrue(bus.emit(name, **fields), name)
        path.write_bytes(b"".join(prefix + json.dumps(e).encode() + b"\n" for e in seen) + extra)
        return path

    def summary(self, path):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = events_summary.main([str(path)])
        return code, out.getvalue(), err.getvalue()

    SCENE = [("page.view", {"path": "/deaf"})] * 8 + [("consent.given", {"path": "/deaf"})] * 4 + \
        [("record.start", {"path": "/deaf"})] * 3 + [("record.stop", {"path": "/deaf"})] * 3 + \
        [("approve.click", {"path": "/deaf", "edited": True})] * 2 + \
        [("reply.sent", {"chars": 5}), ("reply.click", {"path": "/realtime", "chars": 9})] + \
        [("signer.approved", {"edited": True}), ("signer.approved", {"edited": False}), ("signer.discarded", {})] + \
        [("turn.failed", {"side": "deaf", "hop": "recognition", "code": "job_failed"})] * 2 + [("rate_limited", {}), ("login.fail", {})]

    def test_counts_funnel_and_errors(self):
        for prefix in (b"", b"2026-12-30T00:00:00Z [inf] "):  # a file, or lines copied from a hosting log
            code, out, _err = self.summary(self.file(*self.SCENE, prefix=prefix))
            self.assertEqual(code, 0)
            funnel = out.partition("Funnel")[2].partition("\n\n")[0]
            self.assertEqual(re.findall(r"^  (\S+) +(\d+)", funnel, re.M),
                             [("page.view", "8"), ("consent.given", "4"), ("record.start", "3"), ("record.stop", "3"),
                              ("approve.click", "2"), ("reply", "2")])
            self.assertRegex(out, r"turn\.failed recognition job_failed +2")
            self.assertRegex(out, r"rate_limited +1")
            self.assertRegex(out, r"login\.fail +1")
            self.assertIn("2 approved (1 corrected first), 1 discarded", out)

    def test_other_lines_are_counted_and_never_shown(self):
        bad = {"schema": "koehashi-event", "event": "reply.sent", "chars": 3, "text": SECRET}
        path = self.file(("login.ok", {}), extra=("koehashi: MOCK mode\n{%s\n%s\n" % (SECRET, json.dumps(bad))).encode() + b"\xff\xfe\n")
        code, out, err = self.summary(path)
        self.assertEqual(code, 0)
        self.assertIn("4 other lines", out)
        self.assertNotIn("PRIVATE", out + err)

    def test_an_empty_or_missing_file(self):
        self.assertEqual(self.summary(self.file())[:2], (0, "No events.\n"))
        code, out, err = self.summary(self.folder() / "none.jsonl")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("could not be read", err)

    def test_a_file_saved_by_powershell(self):
        path = self.file(*self.SCENE)
        path.write_bytes(path.read_text().encode("utf-16"))
        self.assertIn("page.view", self.summary(path)[1])


if __name__ == "__main__":
    unittest.main()
