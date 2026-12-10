"""Tests for skills/nsls2-operating-schedule/scripts/nsls2_operating_schedule.py.

The script is called in the same process with a fake transport and clock. The pages are made here in the markup of
the real schedule page (https://www.bnl.gov/nsls2/schedule/, read 2026-11-14): one titled <div> per 2-hour block, a
day-number row per month with the lab holidays marked, and the status fragment the page loads. No network,
standard library only:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import io
import json
import subprocess
import sys
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("the script needs Python 3.11 or newer")

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "nsls2-operating-schedule"
_spec = importlib.util.spec_from_file_location(
    "schedule_under_test", _SKILL / "scripts" / "nsls2_operating_schedule.py"
)
sched = importlib.util.module_from_spec(_spec)
sys.modules["schedule_under_test"] = sched
_spec.loader.exec_module(sched)

NAMES = {"O": "Operations", "S": "Studies", "M": "Maintenance", "I": "Interlock Certification", "D": "Shutdown",
         "Z": "Status Unknown"}  # fmt: skip
# One letter per 2-hour block, from 0000. Thanksgiving week 2026, as on the real page, then unscheduled time.
DAYS = {
    dt.date(2026, 11, 23): "OOOOOOOOOOOO",
    dt.date(2026, 11, 24): "OOOMMMMMMMMM",
    dt.date(2026, 11, 25): "MMMMMMMMMSSS",
    dt.date(2026, 11, 26): "SSSSSSZZZZZZ",
}
HOLIDAYS = {26}
SEP = " &nbsp;|&nbsp; "


def grid(days=None, holidays=None, edit=None, header_only=()) -> str:
    """The page for `days`. `header_only` days are listed in the month header but have no blocks."""
    days = DAYS if days is None else days
    holidays = HOLIDAYS if holidays is None else holidays
    first = min(days)
    header = "".join(
        f"<div class='box Y bnlHolidayBox' title='Lab Holiday'>{d.day}</div>" if d.day in holidays
        else f"<div class='box Y'>{d.day}</div>"
        for d in sorted(set(days) | set(header_only))
    )  # fmt: skip
    rows = []
    for slot in range(12):
        cells = []
        for day in sorted(days):
            letter = days[day][slot]
            title = (
                f"{day:%A}, {day:%B} {day.day}, {day.year}{SEP}{slot * 2:02d}00 - {slot * 2 + 2:02d}00{SEP}"
                f"{NAMES[letter]}"
            )
            cells.append(f"<div class='box {letter}' title='{title}'>&nbsp;</div>")
        rows.append(
            f"<div class='row'><div class='box timebox'>{slot * 2:02d}00</div>{''.join(cells)}</div>"
        )
    page = (
        "<html><body><div id='ajax-current-status'></div><div id='tabs-2026'><div class='monthOuter'>"
        f"<h5>{first:%B %Y}</h5><div class='monthBlock'><div class='row'><div class='box timebox'></div>{header}</div>"
        + "\n".join(rows)
        + "</div></div></div></body></html>"
    )
    return edit(page) if edit else page


def status(
    current="M",
    nxt="S",
    when="<strong>Wednesday, November 25</strong>, at <strong>6 p.m.</strong>",
) -> str:
    change = (
        f" and will change to <span class='box {nxt}'>{NAMES[nxt]}</span> on {when}"
        if nxt
        else ""
    )
    return f"<div id='currentStatus'>\n<p>Current status is <span class='box {current}'>{NAMES[current]}</span>{change}</div>\n"


def utc_ns(*args) -> int:
    return int(dt.datetime(*args, tzinfo=dt.UTC).timestamp()) * 10**9


class FakeClock:
    def __init__(self, now_ns: int):
        self.now = now_ns

    def now_ns(self) -> int:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += int(seconds * 1e9)


class FakeTransport:
    """Answers by path. An answer is (status, text)."""

    def __init__(self, grid_answer=None, status_answer=None):
        self.answers = {
            sched.GRID_PATH: grid_answer or (200, grid()),
            sched.STATUS_PATH: status_answer or (200, status()),
        }
        self.calls: list[str] = []

    def __call__(self, url, headers, timeout):
        parts = urllib.parse.urlsplit(url)
        assert parts.netloc == "www.bnl.gov", url
        assert "Authorization" not in headers
        self.calls.append(parts.path)
        code, text = self.answers[parts.path]
        return code, text.encode(), {}


class Base(unittest.TestCase):
    # 2026-11-24 07:00 EST, during the maintenance day
    NOW = utc_ns(2026, 11, 24, 12, 0)

    def cli(self, *argv, fake=None, now=None):
        fake = fake or FakeTransport()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sched.run(
                list(argv), transport=fake, clock=FakeClock(now or self.NOW)
            )
        data = json.loads(out.getvalue()) if code == 0 else None
        return code, data, err.getvalue(), fake


class Commands(Base):
    def test_now_uses_only_the_status_line(self):
        code, data, _, fake = self.cli("now")
        self.assertEqual(code, 0)
        self.assertEqual(fake.calls, [sched.STATUS_PATH])
        self.assertEqual(
            (data["source"], data["type"], data["next"], data["changes_at"]),
            ("status line", "Maintenance", "Studies", "2026-11-25 18:00 EST"),
        )

    def test_now_verify_reads_both_and_compares(self):
        code, data, _, fake = self.cli("now", "--verify")
        self.assertEqual((code, fake.calls), (0, [sched.STATUS_PATH, sched.GRID_PATH]))
        self.assertEqual((data["since"], data["agree"]), ("2026-11-24 06:00 EST", True))

    def test_now_falls_back_to_the_grid(self):
        fake = FakeTransport(status_answer=(200, "<div>Status: see the page</div>"))
        code, data, _, _ = self.cli("now", fake=fake)
        self.assertEqual(
            (code, data["source"], data["type"]), (0, "schedule grid", "Maintenance")
        )
        self.assertIn("did not read as expected", data["note"])

    def test_status_change_without_a_year_rolls_into_next_year(self):
        when = "<strong>Tuesday, January 19</strong>, at <strong>8 a.m.</strong>"
        fake = FakeTransport(status_answer=(200, status("D", "S", when)))
        code, data, _, _ = self.cli("now", fake=fake, now=utc_ns(2026, 12, 30, 15, 0))
        self.assertEqual((code, data["changes_at"]), (0, "2027-01-19 08:00 EST"))

    def test_status_with_a_wrong_weekday_is_not_trusted(self):
        when = "<strong>Monday, November 25</strong>, at <strong>6 p.m.</strong>"
        fake = FakeTransport(status_answer=(200, status(when=when)))
        code, data, _, _ = self.cli("now", fake=fake)
        self.assertEqual((code, data["source"]), (0, "schedule grid"))

    def test_status_change_in_another_shape_falls_back(self):
        # Copilot review of PR 66: an unmatched change clause read as "no change announced"
        when = "<b>Wednesday, November 25</b>, at <b>6 p.m.</b>"
        fake = FakeTransport(status_answer=(200, status(when=when)))
        code, data, _, _ = self.cli("now", fake=fake)
        self.assertEqual(
            (code, data["source"], data["next"]), (0, "schedule grid", "Studies")
        )

    def test_status_name_must_match_its_class(self):
        fragment = status().replace(
            "<span class='box M'>Maintenance", "<span class='box M'>Studies", 1
        )
        code, data, _, _ = self.cli(
            "now", fake=FakeTransport(status_answer=(200, fragment))
        )
        self.assertEqual(
            (code, data["source"], data["type"]), (0, "schedule grid", "Maintenance")
        )

    def test_status_whose_change_has_passed_falls_back(self):
        # 2026-11-25 19:00 EST: the line still says the change to Studies is at 18:00
        code, data, _, _ = self.cli("now", now=utc_ns(2026, 11, 26, 0, 0))
        self.assertEqual(
            (code, data["source"], data["type"]), (0, "schedule grid", "Studies")
        )

    def test_status_time_that_is_not_a_time_falls_back(self):
        for hours in ("13 a.m.", "0 p.m.", "6:75 p.m."):
            when = (
                f"<strong>Wednesday, November 25</strong>, at <strong>{hours}</strong>"
            )
            fake = FakeTransport(status_answer=(200, status(when=when)))
            code, data, _, _ = self.cli("now", fake=fake)
            self.assertEqual((code, data["source"]), (0, "schedule grid"), hours)

    def test_wrong_weekday_does_not_pick_another_year(self):
        # Copilot review of PR 66: 25 November is a Wednesday in 2026 but a Thursday in 2027
        when = "<strong>Thursday, November 25</strong>, at <strong>6 p.m.</strong>"
        fake = FakeTransport(status_answer=(200, status(when=when)))
        code, data, _, _ = self.cli("now", fake=fake)
        self.assertEqual((code, data["source"]), (0, "schedule grid"))

    def test_status_change_too_far_ahead_is_not_believed(self):
        when = "<strong>Thursday, April 29</strong>, at <strong>8 a.m.</strong>"  # 2027, 156 days ahead
        fake = FakeTransport(status_answer=(200, status(when=when)))
        code, data, _, _ = self.cli("now", fake=fake)
        self.assertEqual((code, data["source"]), (0, "schedule grid"))

    def test_status_without_a_change(self):
        fake = FakeTransport(status_answer=(200, status("D", None)))
        code, data, _, _ = self.cli("now", fake=fake)
        self.assertEqual((code, data["type"], data["next"]), (0, "Shutdown", None))

    def test_range_merges_blocks_and_marks_clipped_periods(self):
        code, data, _, _ = self.cli("range", "2026-11-24", "2026-11-25")
        self.assertEqual(code, 0)
        got = [
            (p["type"], p["start"], p["end"], p.get("clipped", False))
            for p in data["periods"]
        ]
        self.assertEqual(
            got,
            [
                ("Operations", "2026-11-24 00:00 EST", "2026-11-24 06:00 EST", True),
                ("Maintenance", "2026-11-24 06:00 EST", "2026-11-25 18:00 EST", False),
                ("Studies", "2026-11-25 18:00 EST", "2026-11-26 00:00 EST", True),
            ],
        )
        self.assertEqual(
            data["periods"][0]["whole_period"]["start"], "2026-11-23 00:00 EST"
        )
        self.assertEqual(data["lab_holidays"], [])

    def test_range_totals_each_type(self):
        code, data, _, _ = self.cli("range", "2026-11-24", "2026-11-25")
        self.assertEqual(code, 0)
        self.assertEqual(
            data["hours"], {"Maintenance": 36, "Studies": 6, "Operations": 6}
        )

    def test_hours_count_the_daylight_saving_change(self):
        # clocks go forward on 14 March 2027
        days = {dt.date(2027, 3, d): "O" * 12 for d in (13, 14, 15)}
        fake = FakeTransport(grid_answer=(200, grid(days, holidays=set())))
        code, data, _, _ = self.cli("range", "2027-03-13", "2027-03-15", fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual(data["periods"][0]["hours"], 71)
        self.assertEqual(data["hours"], {"Operations": 71})

    def test_range_outside_the_page_says_so(self):
        code, data, _, _ = self.cli("range", "2026-11-25", "2026-12-31")
        self.assertEqual(code, 0)
        self.assertIn("covers 2026-11-23 to 2026-11-26 only", data["note"])
        self.assertEqual(data["lab_holidays"], ["2026-11-26"])

    def test_next_maintenance_includes_the_current_one(self):
        code, data, _, _ = self.cli("next", "maint", "--count", "2")
        self.assertEqual(code, 0)
        self.assertEqual(len(data["periods"]), 1)
        self.assertEqual(data["asked_for"], "Maintenance")
        # a top-level "type" was read as the current status (eval run, 2026-11-14)
        self.assertNotIn("type", data)
        self.assertTrue(data["periods"][0]["current"])
        self.assertIn("no more Maintenance", data["note"])

    def test_day_shows_twelve_blocks_and_the_holiday(self):
        code, data, _, _ = self.cli("day", "2026-11-26")
        self.assertEqual(
            (code, data["lab_holiday"], len(data["blocks"])), (0, True, 12)
        )
        self.assertEqual(
            [p["type"] for p in data["periods"]], ["Studies", "Status Unknown"]
        )

    def test_day_keeps_the_real_start_of_a_longer_period(self):
        code, data, _, _ = self.cli("day", "2026-11-25")
        self.assertEqual(code, 0)
        first = data["periods"][0]
        self.assertEqual(first["type"], "Maintenance")
        self.assertEqual(
            (first["start"], first["clipped"]), ("2026-11-25 00:00 EST", True)
        )
        self.assertEqual(first["whole_period"]["start"], "2026-11-24 06:00 EST")

    def test_summary_counts_hours_and_finds_unscheduled_time(self):
        code, data, _, _ = self.cli("summary", "2026")
        self.assertEqual(code, 0)
        self.assertEqual(data["hours"]["Operations"], 30)
        self.assertEqual(data["hours"]["Maintenance"], 36)
        self.assertEqual(data["not_scheduled_from"], "2026-11-26 12:00 EST")
        self.assertEqual(data["lab_holidays"], ["2026-11-26"])


class FormatChecks(Base):
    def assert_refused(self, page: str, words: str):
        code, _, err, _ = self.cli(
            "range",
            "2026-11-23",
            "2026-11-26",
            fake=FakeTransport(grid_answer=(200, page)),
        )
        self.assertEqual(code, 1)
        self.assertIn("format may have changed", err)
        self.assertIn(words, err)

    def test_no_blocks(self):
        self.assert_refused("<html>moved</html>", "no schedule blocks")

    def test_missing_block(self):
        page = grid(
            edit=lambda p: p.replace(
                "Tuesday, November 24, 2026 &nbsp;|&nbsp; 1000", "x", 1
            )
        )
        self.assert_refused(page, "2026-11-24 has 11 blocks")

    def test_type_that_does_not_match_its_class(self):
        page = grid(
            edit=lambda p: p.replace("|&nbsp; Maintenance'", "|&nbsp; Beam Party'", 1)
        )
        self.assert_refused(page, "Beam Party")

    def test_wrong_weekday(self):
        page = grid(
            edit=lambda p: p.replace("Monday, November 23", "Friday, November 23", 1)
        )
        self.assert_refused(page, "is not a Friday")

    def test_block_past_the_end_of_the_day(self):
        page = grid(
            edit=lambda p: p.replace(
                "Monday, November 23, 2026 &nbsp;|&nbsp; 0000 - 0200",
                "Monday, November 23, 2026 &nbsp;|&nbsp; 2400 - 2600",
                1,
            )
        )
        self.assert_refused(page, "block 2400 - 2600")

    def test_lost_first_day_of_the_page(self):
        # Copilot review of PR 66: a day lost at either end shortened the schedule without an error
        self.assert_refused(
            grid(header_only={dt.date(2026, 11, 22)}), "2026-11-22 has 0 blocks"
        )

    def test_unreadable_month_header_or_day_number(self):
        # Copilot review of PR 66: these raised an uncaught ValueError
        self.assert_refused(
            grid(
                edit=lambda p: p.replace("<h5>November 2026</h5>", "<h5>Nov 2026</h5>")
            ),
            "Nov 2026",
        )
        self.assert_refused(
            grid(
                edit=lambda p: p.replace(
                    "<div class='box Y'>23</div>", "<div class='box Y'>0</div>"
                )
            ),
            "November 2026",
        )

    def test_missing_day(self):
        days = {d: v for d, v in DAYS.items() if d.day != 24}
        self.assert_refused(grid(days), "2026-11-24 has 0 blocks")


class Failures(Base):
    def test_http_error(self):
        code, _, err, _ = self.cli(
            "day", "2026-11-24", fake=FakeTransport(grid_answer=(500, "oops"))
        )
        self.assertEqual(code, 1)
        self.assertIn("HTTP 500", err)

    def test_too_large(self):
        code, _, err, _ = self.cli(
            "now", fake=FakeTransport(status_answer=(200, "x" * (sched.MAX_STATUS + 1)))
        )
        self.assertEqual(code, 1)
        self.assertIn("refusing it", err)

    def test_bad_usage_makes_no_request(self):
        for argv in (["next", "beam-party"], ["range", "2026-11-31", "2026-12-01"], ["summary", "26"], ["frob"],
                     ["range", "2026-12-02", "2026-12-01"], ["next", "ops", "--count", "0"]):  # fmt: skip
            code, _, _, fake = self.cli(*argv)
            self.assertEqual((code, fake.calls), (2, []), argv)

    def test_help_after_a_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = sched.run(
                ["range", "--help"],
                transport=FakeTransport(),
                clock=FakeClock(self.NOW),
            )
        self.assertEqual(code, 0)
        self.assertIn("END is included", out.getvalue())

    def test_no_time_zone_data_stops(self):
        with mock.patch.object(sched.lib, "EASTERN", "No/Such_Zone"):
            code, _, err, _ = self.cli("now")
        self.assertEqual(code, 1)
        self.assertIn("No time zone data", err)

    def test_outside_the_page(self):
        code, _, err, _ = self.cli("day", "2030-01-01")
        self.assertEqual(code, 1)
        self.assertIn("not on the schedule page", err)


class StartUp(unittest.TestCase):
    def test_help_loads_nothing_heavy(self):
        code = (
            "import runpy, sys; sys.argv = sys.argv[1:]\n"
            "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\n"
            "except SystemExit:\n    pass\n"
            "print(sorted(m for m in ('asyncio', 'zoneinfo', 'http.client', 'ssl') if m in sys.modules))"
        )
        script = str(_SKILL / "scripts" / "nsls2_operating_schedule.py")
        result = subprocess.run(
            [sys.executable, "-c", code, script, "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["[]"], result.stderr)


if __name__ == "__main__":
    unittest.main()
