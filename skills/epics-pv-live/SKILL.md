---
name: epics-pv-live
description: Read the current value of EPICS PVs and watch them for changes over a read-only web socket (PVWS) behind the NSLS-II EPICS gateways. Use to get a PV's live value, units, alarm severity and timestamp, to watch PVs for a short time, or to wait until a PV passes a threshold or changes state (for example ring current, beam ready, shutter or interlock status). Never writes a PV. For history use archiver-appliance instead.
---

# EPICS PV live values

Use `scripts/pvws.py` to read live PV values from PVWS, the PV web socket
service for the datacenter EPICS network. It sends only `subscribe`, `clear`
and `echo` messages: it can never write a PV, and the service is read-only as
well.
Prerequisite is [uv](https://docs.astral.sh/uv/), which installs the one
dependency (`websockets`, pinned in the script header) on first run. Run it from
the skill directory as `scripts/pvws.py`, or `uv run scripts/pvws.py`; `scripts/`
is not on `PATH`.

```bash
scripts/pvws.py get 'SR:OPS-BI{DCCT:1}I:Real-I' 'SR:OPS{}Beam:Ready-Sts'
scripts/pvws.py watch 'SR:03-MG{PS:D}Energy-I' --for 30 --changes
scripts/pvws.py watch 'SR:OPS-BI{DCCT:1}I:Real-I' --for 120 --until 'value > 300'
scripts/pvws.py ping
```

Quote PV names: `{`, `}`, `[` and `$` mean something to the shell.

## Site facts

The endpoint, the role, the token location and which PVs are served are not in
this skill. They are in `../_site/nsls2.md` (the "PV live values" section), relative
to this skill's directory, and for the script in `../_site/nsls2.env`. Read the
`.md` file before the first run. If it is missing, stop and tell the user the site
data is not deployed here; do not guess hosts or endpoints. The script only
talks to a host under the site's domain and refuses anything else.

## Commands

| Command | What it does | Limits |
| --- | --- | --- |
| `get PV...` | Prints one JSON line per PV with the current value, then exits | 20 PVs; waits 5 s (`--timeout`, at most 15) |
| `watch PV...` | Prints one JSON line per update | 20 PVs; `--for` seconds (default 60, at most 300); `--max-updates` (at most 1000) |
| `watch PV --until 'value > 300'` | Stops when the condition is met | One PV; `value` with `< <= > >= == !=`, or `text` / `severity` with `==` / `!=` (compared as text) |
| `ping` | Round trip to the service | - |

Options: `--changes` (watch) skips updates whose value, severity and connection
state are unchanged, which keeps long watches short; `--full` prints whole
arrays (otherwise arrays over 100 elements are summarised).

Exit codes: `0` ok; `1` error; `3` for `get`, at least one PV had no value;
`4` for `watch --until`, the condition was not met in time. Progress and the
reason a watch stopped go to stderr; stdout is only JSON lines.

## Reading the output

- Each line has `pv`, `connected`, `vtype`, `value`, `severity`, `units`,
  `precision` and `time` (UTC). Enum PVs also have `text`, the state name; compare
  and report that, not the number. In `watch`, `vtype`, `units` and `precision`
  are printed on a PV's first line and again only if they change (for example
  after the IOC restarts with a different type).
- `severity` is the EPICS alarm state: `NONE`, `MINOR`, `MAJOR`, `INVALID`.
- `units` can be empty even for a physical quantity. Do not invent units; if they
  matter, read the PV's description from the Archiver (see below) or ask.
- `time` is the PV's own timestamp, not the time you read it. A PV that rarely
  changes can show an old time and still be current.
- **`"connected": false` has several causes** that the service does not tell
  apart: a misspelt PV, a PV that is not served here, or an IOC that is down. Say
  that; do not claim the PV does not exist. Check the spelling, then the site
  file for what is served, then ask the user.
- Updates arrive about once a second at most (the service throttles them), so
  this is not suitable for fast events or waveforms at high rates.

## When not to use it

- **History or trends**: use the `archiver-appliance` skill. It also finds PV
  names, which this service cannot list.
- **Who changed a PV**: use the `loki-logs` skill (caPutLog).
- **Only Channel Access PVs that the gateway allowlist permits are served.**
  The site file says which prefixes (accelerator, and beamlines if listed) are
  available. PV Access names and PVs on other networks are not.
- **Never write, set, or toggle a PV**, and refuse a request to. Writing is not
  possible through this skill; tell the user to use the operator tools.

## Authentication

The ingress accepts only a bearer token (an Entra access token for the EPICS API,
with the `PV.Read` role) that the user signs in for on the host with the token
helper named in the site file. The helper keeps the token fresh in a file under
the credentials directory, and the agent sandbox must have been started with that
token mounted (for the `bw*` launchers, `--n2c-token epics`). The script reads the
token from the file named in the site file, checks it before every run and sends
it only in the connection request, never on a command line. It never reads any
other token, such as the observability one.

- Never print, `cat`, decode, copy or refresh the token, and never run `az`, a
  login or any other sign-in. The token is a credential and must not appear in
  output, commands or notes.
- If the script says the token is missing, unreadable, expired or rejected
  (HTTP 401), stop and ask the user to run the token helper named in the site file
  on the host (and, if the file does not exist in the sandbox, to restart the
  agent with the token mounted), then retry once.
- HTTP 404 from the gateway means the PVWS endpoint is not deployed there yet.
  Report it; retrying will not help.
- HTTP 403 means the account lacks the PV role named in the site file (or, if the
  message says so, the token lacks the required scope). Report it and ask the user
  to request access; retrying will not help.

## Safe use

- Ask for the PVs you need and no more. One `get` for several PVs, not one per
  PV, and never a loop of `get` calls in place of `watch`.
- Run one watch at a time. Keep `--for` as short as the question allows. For a
  long wait, start it as a background shell command and use `--until` so it
  stops by itself.
- Do not work around a limit by splitting a request or reconnecting in a loop.
- Do not try other routes to the data (hand-built requests, other hosts, `caget`).
  If this skill cannot answer, say so.

## References

- [references/protocol.md](references/protocol.md): message format, value types,
  how updates are merged, what the service does and does not tell you.

## Plots

For a picture of a short watch, use the `figures` skill on the output of
`watch --changes` (at most 300 s). For a longer period or a past value, use the
`archiver-appliance` skill and its Plots section.

## Self-Improvement

When this skill is used, capture reusable corrections, PVs that behave
unexpectedly and missing safe-use guidance, and propose an update to this skill
so future uses benefit. Keep examples read-only, bounded, and free of
credentials or sensitive output.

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
