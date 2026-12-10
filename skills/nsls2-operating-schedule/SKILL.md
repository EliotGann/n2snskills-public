---
name: nsls2-operating-schedule
description: Read the NSLS-II accelerator operating schedule from the public BNL schedule page (https://www.bnl.gov/nsls2/schedule/), in 2-hour blocks merged into periods of operations, studies, maintenance, interlock certification, commissioning and shutdown, with lab holidays. Use it to say what the schedule says now and when it changes, when the next maintenance day or shutdown is, whether there is (scheduled) beam on a date, what a week or month looks like, how many hours of each a year has and from when it is not scheduled yet, how a cycle (dates from nsls2api) splits into beam and no beam, or to pick a window for a change to beamline or facility systems. It reports the plan, not what the machine actually did, and not beamline (user) schedules.
---

# NSLS-II operating schedule

The schedule page is rendered on the server: each 2-hour block of the year
carries its day, hours and type in a tooltip, and the page has no data feed.
`scripts/nsls2_operating_schedule.py` reads those blocks, checks them and merges
them into periods. The page also has a small status line ("Current status is
Studies and will change to Operations on Monday, November 16, at 8 a.m."),
which `now` reads on its own. Both are public pages: no token, no site file.

```bash
scripts/nsls2_operating_schedule.py now                       # current type and the next change
scripts/nsls2_operating_schedule.py now --verify              # also read the grid and compare
scripts/nsls2_operating_schedule.py next maintenance --count 3
scripts/nsls2_operating_schedule.py range 2026-11-23 2026-11-29
scripts/nsls2_operating_schedule.py day 2026-11-26
scripts/nsls2_operating_schedule.py summary 2027
```

It is a Python script that runs with `uv` and needs no package. Output is JSON.
Run `--help` for the arguments. Types for `next`: `operations`, `studies`,
`maintenance`, `commissioning`, `interlock`, `shutdown`, `unknown`.

## Reading the answer

What each type means for users, and no more than this:

| Type | For users |
| --- | --- |
| Operations | Scheduled user beam |
| Studies | Accelerator time, not scheduled for users. The ring may hold beam, but do not promise or rule it out |
| Maintenance, Shutdown | No beam is scheduled |
| Interlock Certification | Safety system checks; no user beam is scheduled |
| Commissioning | Bringing systems into service; not user time |

Say which type the schedule gives and what that means from the table. Do not
add to it ("the ring will be empty", "beamlines may not use it"): the
schedule does not say.

- **Times are local US Eastern wall-clock times**, written with the zone in
  force on that date (`2026-11-16 08:00 EST`). The page gives no zone; its
  changes fall on whole hours (mostly 06:00 and 08:00), as a local schedule
  does. `hours` is real elapsed time: a period across a daylight-saving change
  has one hour more or less than its clock times suggest.
- **`range` and `summary` give `hours`, the total of each type** over the
  window. Use them; do not add up the periods yourself.
- **A period cut by the window** (`range`, and the year in `summary`) has
  `clipped: true` and `whole_period` with its real start and end. Quote the
  whole period when you say when something starts: the winter shutdown that a
  2027 summary shows from 1 January began on 14 December.
- **"Status Unknown"** is time the page has not scheduled yet (the legend calls
  it Unspecified). Say "not scheduled yet", not "unknown status".
  `summary` gives `not_scheduled_from`.
- `lab_holidays` are the days the page marks as lab holidays.
- `now` uses the status line (one small request). If that line does not read
  as expected, it falls back to the grid and says so in `note`. With
  `--verify` it reads both and reports `agree`.
- The page covers the years it shows (today 2026 and 2027). A date outside
  them is an error, and a range that runs past them has a `note`.

## Cycles: use it with `nsls2api`

The schedule page has no cycle names, and the `nsls2api` skill has no day-by-day
schedule, only each cycle's start and end dates. For a question about a cycle
("how much user beam is in cycle 2027-1", "when does beam end this cycle"),
take the dates from `nsls2api` and pass them to `range`. The next cycle is the
one after the current cycle in `facility-cycles`. A cycle's `end_date` is its
last day, and `range` includes END, so pass both dates as they are:

```bash
# with the nsls2api skill's script (load that skill for where it is):
nsls2api.py current-cycle nsls2               # {"cycle": "2026-3"}
nsls2api.py cycle-details nsls2 2027-1        # start_date 2027-01-01, end_date 2027-04-30
# then, with this skill's script:
scripts/nsls2_operating_schedule.py range 2027-01-01 2027-04-30
```

Cycles are calendar thirds (January to April, May to August, September to
December), so a cycle's dates are not when beam starts or stops: on
2026-11-14, cycle 2027-1 began inside the winter shutdown (until 15 January)
and its last days fell in the spring shutdown (from 19 April). Give both: the
cycle's dates from `nsls2api` and the beam periods from the schedule. The
`hours` totals of `range` are for the cycle only, because periods are clipped
to the range.

## What it is not

- **The plan, not what happened.** "Operations" means beam was scheduled, not
  that it was delivered. For the machine now, point to the public operating
  status page (<https://www.bnl.gov/nsls2/operating-status.php>), or read the
  stored current with `epics-pv-live`; for what happened, use
  `accelerator-activity` or `olog-legacy`.
- **Not beamline time.** Who has which beamline when is in the beamline
  scheduler (<https://scheduler.nsls2.bnl.gov/>), not here.
- The page links a printable copy (Current Schedule PDF); it is the same plan.

## When the page changes

The script fails rather than guess (exit status 1, "Its format may have
changed") when it finds no blocks, a day without exactly twelve 2-hour blocks,
a missing day, a weekday that does not match its date, or a type that does not
match its class letter. Report that and give the user the page's address; do
not scrape it another way or fill in the gaps. An HTTP error or a time out is
also exit status 1; bad arguments are 2 and make no request.

## Planning a change window

When asked for a window to change something that beamlines depend on, prefer
maintenance days, then studies, then a shutdown, and avoid operations. Give the
period with its start and end, and say it comes from the published schedule,
which can still change.

## Self-Improvement

After using this skill:

1. **If the script failed on the real page**: compare the page's markup (one
   block's `title`, the status fragment) with the patterns in the script, fix
   the script and add the new shape to `tests/test_nsls2_operating_schedule.py`.
2. **If a question needed something the commands cannot do**: propose a
   command, keeping it to the two public pages and one or two requests.
3. **If the page gains a data feed** (JSON or iCal): propose reading that
   instead of the markup.

**Proposing the change.** The installed copy of this skill is read-only and
shared by every NSLS-II user, so do not edit it; the updates described above are
proposals. When something here was wrong or missing and the lesson would help
other users, tell the user at the end of the task what should change and why,
and encourage them to open a pull request to `NSLS2/n2snskills`. If they agree,
make the change in a worktree of that repository based on `upstream/main` and
follow the `nsls2-commit` skill to commit it and hand over the pull request
command. A lesson that only applies to one repository belongs in that
repository's `AGENTS.md` instead. Suggest this once per session and do not
interrupt the task for it.
