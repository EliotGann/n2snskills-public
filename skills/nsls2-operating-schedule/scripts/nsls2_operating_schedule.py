#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read the NSLS-II accelerator operating schedule from the public BNL web page.

The schedule page (https://www.bnl.gov/nsls2/schedule/) is rendered on the server: every 2-hour block of the year is
a <div> whose title holds the day, the hours and the type ("Monday, November 16, 2026 | 0800 - 1000 | Operations").
The page has no data feed, so this script reads those titles, checks them strictly and merges the blocks into
periods. The page also loads a small fragment for its "current status" line, which `now` uses on its own.

Both are public pages, so no site file and no credential is used. Requests go through the shared library's client:
GET only, no redirects, no proxy, a time limit. Nothing is cached or written: the page says no-store, and a question
about the schedule wants the current version. Times on the page are local (US Eastern) wall-clock times.
"""

from __future__ import annotations

import html
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

BASE = "https://www.bnl.gov"
GRID_PATH = "/nsls2/schedule/"
STATUS_PATH = "/nsls2/schedule/fetch-current-status.php"
PAGE_URL = BASE + GRID_PATH
REQUEST_TIMEOUT = 30  # seconds for one request, the answer included
MAX_GRID = 8 * 2**20  # bytes; the page is about 1.1 MB for two years
MAX_STATUS = 64 * 2**10
BLOCK = timedelta(hours=2)
STATUS_HORIZON = timedelta(
    days=120
)  # a status change further ahead than this is not believed

# The page's legend: one class letter per type. "Status Unknown" is how the titles name Z ("Unspecified" in the
# legend); it marks time that is not scheduled yet.
TYPES = {
    "O": "Operations",
    "S": "Studies",
    "M": "Maintenance",
    "C": "Commissioning",
    "I": "Interlock Certification",
    "D": "Shutdown",
    "Z": "Status Unknown",
}
ALIASES = {
    "operations": "O",
    "ops": "O",
    "beam": "O",
    "studies": "S",
    "study": "S",
    "maintenance": "M",
    "maint": "M",
    "commissioning": "C",
    "interlock": "I",
    "interlock-certification": "I",
    "shutdown": "D",
    "unknown": "Z",
    "unscheduled": "Z",
    "status-unknown": "Z",
}

BLOCK_RE = re.compile(
    r"<div class='box ([A-Z])' title='(\w+), (\w+ \d{1,2}, \d{4})\s*\|\s*(\d{4}) - (\d{4})\s*\|\s*([^'<>]+?)'>"
)
MONTH_RE = re.compile(r"<h5>(\w+ \d{4})</h5>")
HOLIDAY_RE = re.compile(r"bnlHolidayBox' title='Lab Holiday'>(\d{1,2})</div>")
# A month's first row: one numbered header cell per day (the weekday letters at the bottom are not numbers).
HEADER_DAY_RE = re.compile(
    r"<div class='box Y(?: bnlHolidayBox)?'(?: title='Lab Holiday')?>(\d{1,2})</div>"
)
STATUS_RE = re.compile(
    r"Current status is <span class='box ([A-Z])'>([^<]+)</span>"
    r"(?:\s*and will change to <span class='box ([A-Z])'>([^<]+)</span>\s*on <strong>(\w+), (\w+) (\d{1,2})</strong>,?"
    r"\s*at <strong>([^<]+)</strong>)?"
)
CLOCK_RE = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?", re.IGNORECASE)
DAY_ARG = re.compile(r"\d{4}-\d{2}-\d{2}")

USAGE = """\
usage: nsls2_operating_schedule.py COMMAND [ARGS]

Read the NSLS-II operating schedule (https://www.bnl.gov/nsls2/schedule/). Output is JSON; times are local
US Eastern wall-clock times with the zone written out.

commands:
  now [--verify]               what the schedule says now and when it next changes (the page's status line;
                               --verify also reads the full schedule and compares)
  range START END              the periods from START to END and the hours of each type (dates YYYY-MM-DD,
                               "today" or "tomorrow"; END is included, so a cycle's start_date and end_date
                               from nsls2api can be passed as they are), and the lab holidays in between
  next TYPE [--count N]        the next N periods of a type (default 3): operations, studies, maintenance,
                               commissioning, interlock, shutdown, unknown
  day DATE                     the twelve 2-hour blocks of one day, and whether it is a lab holiday
  summary YEAR                 hours of each type in a year, its shutdowns and maintenance days, its lab
                               holidays and from when it is not scheduled yet

Periods cut by the window are marked "clipped", with "whole_period". "hours" are real elapsed hours
(a daylight-saving change counts); "Status Unknown" is time not scheduled yet.

exit status: 0 success, 1 the page could not be read or its format changed, 2 bad usage
"""


class Block(NamedTuple):
    start: datetime  # local wall-clock time, no time zone
    letter: str


class Period(NamedTuple):
    start: datetime
    end: datetime
    letter: str


class Schedule(NamedTuple):
    blocks: list[Block]
    holidays: list[date]


# --- Times -----------------------------------------------------------------------------------------------------
def _zone():
    """US Eastern. Without its zone data the script stops: the host's own zone (often UTC) would pick the wrong
    period while looking right."""
    try:
        from zoneinfo import ZoneInfo  # loaded only by a command, not for --help

        return ZoneInfo(lib.EASTERN)
    except (ImportError, KeyError, ValueError, OSError):
        raise lib.Exit(
            1,
            f"No time zone data for {lib.EASTERN} on this host: the schedule is in US Eastern time and "
            "cannot be read correctly without it. Install the tzdata package.",
        ) from None


def local_now(clock: lib.Clock) -> datetime:
    """Now as a local wall-clock time, like the times on the page."""
    zone = _zone()
    moment = datetime.fromtimestamp(clock.now_ns() / 1e9, zone)
    return moment.replace(tzinfo=None)


def show_time(moment: datetime) -> str:
    """'2026-11-16 08:00 EST': the page's local time with the zone in force on that date."""
    return f"{moment:%Y-%m-%d %H:%M} {moment.replace(tzinfo=_zone()).tzname()}"


def parse_day(text: str, clock: lib.Clock) -> date:
    if text == "today":
        return local_now(clock).date()
    if text == "tomorrow":
        return local_now(clock).date() + timedelta(days=1)
    if DAY_ARG.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            pass
    raise lib.Exit(2, f"Not a date: {text!r}. Use YYYY-MM-DD, today or tomorrow.")


# --- Reading the pages -----------------------------------------------------------------------------------------
def fetch(client: lib.Client, path: str, limit: int) -> str:
    try:
        status, raw, _ = client.fetch(path, timeout=REQUEST_TIMEOUT)
    except lib.RequestFailed:
        raise lib.Exit(
            1, f"{BASE}{path} did not answer within {REQUEST_TIMEOUT} s."
        ) from None
    if status != 200:
        raise lib.Exit(1, f"{BASE}{path} answered HTTP {status}; expected 200.")
    if len(raw) > limit:
        raise lib.Exit(
            1,
            f"{BASE}{path} sent {len(raw)} bytes, more than the {limit} expected; refusing it.",
        )
    return html.unescape(raw.decode("utf-8", "replace"))


def changed(why: str) -> lib.Exit:
    return lib.Exit(
        1,
        f"The schedule page does not look as expected ({why}). Its format may have changed; "
        f"report this and read {PAGE_URL} instead of guessing.",
    )


def parse_grid(page: str) -> Schedule:
    """Every block of the page, checked: a known type whose name matches its class letter, a weekday that matches
    the date, twelve 2-hour blocks a day and no day missing."""
    days: dict[date, dict[int, str]] = {}
    for letter, weekday, day_text, start, end, name in BLOCK_RE.findall(page):
        try:
            day = datetime.strptime(day_text, "%B %d, %Y").date()
        except ValueError:
            raise changed(f"unreadable date {day_text!r}") from None
        if day.strftime("%A") != weekday:
            raise changed(f"{day_text} is not a {weekday}")
        if TYPES.get(letter) != name.strip():
            raise changed(f"type {name.strip()!r} with class {letter!r}")
        hour = int(start[:2])
        if (
            hour not in range(0, 24, 2)
            or start[2:] != "00"
            or int(end[:2]) != hour + 2
            or end[2:] != "00"
        ):
            raise changed(f"block {start} - {end} on {day_text}")
        if hour in days.setdefault(day, {}):
            raise changed(f"two blocks at {start} on {day_text}")
        days[day][hour] = letter
    if not days:
        raise changed("no schedule blocks found")
    # Every day a month header lists must have its twelve blocks, so a lost first or last day is noticed too;
    # then no day between the first and the last may be missing either.
    sections = MONTH_RE.split(
        page
    )  # text, "January 2026", its section, "February 2026", ...
    listed: list[date] = []
    holidays: list[date] = []
    for text, section in zip(sections[1::2], sections[2::2]):
        try:
            month = datetime.strptime(text, "%B %Y").date()
            listed += [
                month.replace(day=int(n)) for n in HEADER_DAY_RE.findall(section)
            ]
            holidays += [month.replace(day=int(n)) for n in HOLIDAY_RE.findall(section)]
        except ValueError:
            raise changed(
                f"unreadable month header {text!r} or a day number in it"
            ) from None
    if not listed:
        raise changed("no month headers found")
    first, last = min(listed + list(days)), max(listed + list(days))
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        if len(days.get(day, {})) != 12:
            raise changed(f"{day} has {len(days.get(day, {}))} blocks, not 12")
    blocks = [
        Block(
            datetime.combine(day, datetime.min.time()) + timedelta(hours=hour), letter
        )
        for day in sorted(days)
        for hour, letter in sorted(days[day].items())
    ]
    return Schedule(blocks, sorted(set(holidays)))


def periods(blocks: list[Block]) -> list[Period]:
    out: list[Period] = []
    for block in blocks:
        if out and out[-1].letter == block.letter and out[-1].end == block.start:
            out[-1] = out[-1]._replace(end=block.start + BLOCK)
        else:
            out.append(Period(block.start, block.start + BLOCK, block.letter))
    return out


def clock_time(text: str) -> tuple[int, int] | None:
    text = text.strip().lower()
    if text == "noon":
        return 12, 0
    if text == "midnight":
        return 0, 0
    match = CLOCK_RE.fullmatch(text)
    if match is None:
        return None
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    if not 1 <= hour <= 12 or not 0 <= minute <= 59:
        return None  # "13 a.m." or "0 p.m." is not a time: do not invent one
    hour %= 12
    return (hour + 12 if match.group(3).lower() == "p" else hour), minute


def parse_status(fragment: str, now: datetime) -> dict | None:
    """The status line as data, or None if it does not read as expected (the caller then uses the grid). The line
        gives the change as "Monday, November 16" at "8 a.m.", without a year: the year is the first, from this one,
        that puts the date ahead, and the weekday must then match. A line that does not match exactly, whose change has
    passed, or whose change is more than STATUS_HORIZON ahead gives None."""
    text = " ".join(fragment.split())
    match = STATUS_RE.search(text)
    if match is None or TYPES.get(match.group(1)) != match.group(2).strip():
        return None  # unknown class, or a name that does not match its class letter
    result = {"type": TYPES[match.group(1)], "next": None, "changes_at": None}
    if match.group(3) is None:
        # Only a line without any change clause means "no change announced"; a clause in another shape must not
        # be read as that.
        return None if "will change" in text else result
    if TYPES.get(match.group(3)) != match.group(4).strip():
        return None
    weekday, month, day, hours = match.group(5, 6, 7, 8)
    hm = clock_time(hours)
    if hm is None:
        return None
    try:
        moment = datetime.strptime(f"{month} {day} {now.year}", "%B %d %Y").replace(
            hour=hm[0], minute=hm[1]
        )
        if (
            moment <= now
        ):  # the date has passed this year, so it is next year's (or the line is out of date)
            moment = moment.replace(year=now.year + 1)
    except ValueError:
        return None
    # One candidate only, so a wrong weekday cannot pick another year. A line that is out of date lands a year
    # ahead and fails the horizon; the next change is never that far off (the longest period is a shutdown).
    if moment.strftime("%A") != weekday or moment - now > STATUS_HORIZON:
        return None
    result.update(next=TYPES[match.group(3)], changes_at=show_time(moment))
    return result


# --- Commands --------------------------------------------------------------------------------------------------
def elapsed_hours(start: datetime, end: datetime) -> int:
    """Real hours from start to end, counting a daylight-saving change."""
    zone = _zone()
    # Aware times in one zone subtract as wall-clock times in Python, so convert to UTC first.
    first = start.replace(tzinfo=zone).astimezone(UTC)
    last = end.replace(tzinfo=zone).astimezone(UTC)
    return int((last - first) / timedelta(hours=1))


def totals(items: list[dict]) -> dict[str, int]:
    """Hours of each type in a list of periods, largest first."""
    out: dict[str, int] = {}
    for item in items:
        out[item["type"]] = out.get(item["type"], 0) + item["hours"]
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def period_json(period: Period, now: datetime | None = None) -> dict:
    out = {
        "type": TYPES[period.letter],
        "start": show_time(period.start),
        "end": show_time(period.end),
        "hours": elapsed_hours(period.start, period.end),
    }
    if now is not None and period.start <= now < period.end:
        out["current"] = True
    return out


def within(
    schedule: Schedule, start: datetime, end: datetime, now: datetime | None = None
) -> list[dict]:
    """The periods that overlap [start, end), cut to it. A cut period is marked, so that a shutdown that began
    before the window is not read as starting with it."""
    found = []
    for period in periods(schedule.blocks):
        if period.end <= start or period.start >= end:
            continue
        clipped = period._replace(
            start=max(period.start, start), end=min(period.end, end)
        )
        item = period_json(clipped, now)
        if clipped != period:
            item["clipped"] = True
            item["whole_period"] = {
                "start": show_time(period.start),
                "end": show_time(period.end),
            }
        found.append(item)
    return found


def from_grid_now(schedule: Schedule, now: datetime) -> dict:
    for period, following in zip(
        periods(schedule.blocks), periods(schedule.blocks)[1:] + [None]
    ):
        if period.start <= now < period.end:
            return {
                "type": TYPES[period.letter],
                "since": show_time(period.start),
                "next": TYPES[following.letter] if following else None,
                "changes_at": show_time(period.end) if following else None,
            }
    raise lib.Exit(1, f"{show_time(now)} is outside the schedule on the page.")


def cmd_now(client: lib.Client, args: list[str], clock: lib.Clock) -> dict:
    if args not in ([], ["--verify"]):
        raise lib.Exit(2, "usage: now [--verify]")
    now = local_now(clock)
    status = parse_status(fetch(client, STATUS_PATH, MAX_STATUS), now)
    if status is not None and not args:
        return {"now": show_time(now), "source": "status line", **status}
    schedule = parse_grid(fetch(client, GRID_PATH, MAX_GRID))
    grid = from_grid_now(schedule, now)
    out = {"now": show_time(now), "source": "schedule grid", **grid}
    if status is None:
        out["note"] = (
            "the page's status line did not read as expected; this comes from the schedule grid"
        )
    else:
        same = {k: status[k] for k in ("type", "next", "changes_at")} == {
            k: grid[k] for k in ("type", "next", "changes_at")
        }
        out["status_line"] = status
        out["agree"] = same
    return out


def cmd_range(client: lib.Client, args: list[str], clock: lib.Clock) -> dict:
    if len(args) != 2:
        raise lib.Exit(2, "usage: range START END")
    first, last = parse_day(args[0], clock), parse_day(args[1], clock)
    if last < first:
        raise lib.Exit(2, "END is before START.")
    start = datetime.combine(first, datetime.min.time())
    end = datetime.combine(last + timedelta(days=1), datetime.min.time())
    schedule = parse_grid(fetch(client, GRID_PATH, MAX_GRID))
    found = within(schedule, start, end, local_now(clock))
    covered = (
        schedule.blocks[0].start <= start and end <= schedule.blocks[-1].start + BLOCK
    )
    out = {
        "from": first.isoformat(),
        "to": last.isoformat(),
        "hours": totals(found),
        "periods": found,
        "lab_holidays": [
            d.isoformat() for d in schedule.holidays if first <= d <= last
        ],
    }
    if not covered:
        out["note"] = (
            f"the page covers {schedule.blocks[0].start:%Y-%m-%d} to {schedule.blocks[-1].start:%Y-%m-%d} only"
        )
    return out


def cmd_next(client: lib.Client, args: list[str], clock: lib.Clock) -> dict:
    count = 3
    if (
        len(args) == 3
        and args[1] == "--count"
        and args[2].isdigit()
        and 1 <= int(args[2]) <= 50
    ):
        count = int(args[2])
    elif len(args) != 1:
        raise lib.Exit(2, "usage: next TYPE [--count N]   (N from 1 to 50)")
    letter = ALIASES.get(args[0].lower())
    if letter is None:
        raise lib.Exit(
            2,
            f"Unknown type {args[0]!r}. Use one of: {', '.join(sorted(set(ALIASES)))}.",
        )
    schedule = parse_grid(fetch(client, GRID_PATH, MAX_GRID))
    now = local_now(clock)
    found = [p for p in periods(schedule.blocks) if p.letter == letter and p.end > now][
        :count
    ]
    out = {
        "asked_for": TYPES[letter],  # not the current type: `now` gives that
        "now": show_time(now),
        "periods": [period_json(p, now) for p in found],
    }
    if len(found) < count:
        out["note"] = (
            f"the page has no more {TYPES[letter]} periods (it ends {schedule.blocks[-1].start:%Y-%m-%d})"
        )
    return out


def cmd_day(client: lib.Client, args: list[str], clock: lib.Clock) -> dict:
    if len(args) != 1:
        raise lib.Exit(2, "usage: day DATE")
    day = parse_day(args[0], clock)
    schedule = parse_grid(fetch(client, GRID_PATH, MAX_GRID))
    blocks = [b for b in schedule.blocks if b.start.date() == day]
    if not blocks:
        raise lib.Exit(1, f"{day} is not on the schedule page.")
    start = datetime.combine(day, datetime.min.time())
    return {
        "date": day.isoformat(),
        "weekday": day.strftime("%A"),
        "lab_holiday": day in schedule.holidays,
        "blocks": [
            {"start": show_time(b.start), "type": TYPES[b.letter]} for b in blocks
        ],
        # From the whole schedule, so a period that began the day before keeps its real start (whole_period).
        "periods": within(schedule, start, start + timedelta(days=1), local_now(clock)),
    }


def cmd_summary(client: lib.Client, args: list[str], clock: lib.Clock) -> dict:
    if len(args) != 1 or not re.fullmatch(r"\d{4}", args[0]):
        raise lib.Exit(2, "usage: summary YEAR")
    year = int(args[0])
    schedule = parse_grid(fetch(client, GRID_PATH, MAX_GRID))
    blocks = [b for b in schedule.blocks if b.start.year == year]
    if not blocks:
        raise lib.Exit(1, f"{year} is not on the schedule page.")
    spans = within(schedule, datetime(year, 1, 1), datetime(year + 1, 1, 1))
    unknown = [b.start for b in blocks if b.letter == "Z"]
    return {
        "year": year,
        "hours": totals(spans),
        "shutdowns": [p for p in spans if p["type"] == TYPES["D"]],
        "maintenance": [p for p in spans if p["type"] == TYPES["M"]],
        "interlock_certifications": [p for p in spans if p["type"] == TYPES["I"]],
        "not_scheduled_from": show_time(unknown[0]) if unknown else None,
        "lab_holidays": [d.isoformat() for d in schedule.holidays if d.year == year],
    }


COMMANDS = {
    "now": cmd_now,
    "range": cmd_range,
    "next": cmd_next,
    "day": cmd_day,
    "summary": cmd_summary,
}


def run(
    argv: list[str],
    transport: lib.Transport | None = None,
    clock: lib.Clock | None = None,
) -> int:
    """Run one command and return the exit code. `transport` and `clock` are for the tests only."""
    try:
        if not argv or "-h" in argv or "--help" in argv:
            print(USAGE, end="")
            return 0
        if argv[0] not in COMMANDS:
            raise lib.Exit(
                2, f"Unknown command: {argv[0]}. Run with --help for the list."
            )
        clock = clock or lib.Clock()
        where = lib.Endpoint(
            BASE, "", "", "", None
        )  # public pages: no token, no site file
        allow = [re.compile(re.escape(GRID_PATH)), re.compile(re.escape(STATUS_PATH))]
        client = lib.Client(
            where,
            clock,
            transport,
            allow,
            headers={"Accept": "text/html"},
            check_auth=False,
        )
        lib.dump(COMMANDS[argv[0]](client, argv[1:], clock))
        return 0
    except lib.Exit as exc:
        if exc.message:
            lib.warn(exc.message)
        return exc.code


if __name__ == "__main__":
    lib.run_main(lambda: run(sys.argv[1:]))
