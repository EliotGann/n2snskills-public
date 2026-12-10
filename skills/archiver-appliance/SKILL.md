---
name: archiver-appliance
description: Safely read archived EPICS PV history from the NSLS-II accelerator and beamline Archiver Appliances with small, size-checked requests. Use to find PV names, get a PV's units and description, see a PV's value at a past time, get a trend, min/max or average over a time window, or (beamline archivers) see how a PV is archived and which PVs are disconnected, paused or silent.
---

# Archiver Appliance

Use `scripts/archiver.py` to read PV history from the accelerator archiver, or
from a beamline archiver with `--archiver <beamline code>` (see below).
It is a Python script run by `uv` (the standard library only, nothing to
install). Reading history needs no credentials; the configuration and status
commands (below) use an access token that is already mounted. Run it from the
skill directory as `scripts/archiver.py` or by its full path: `scripts/` is not
on `PATH`.

```bash
scripts/archiver.py search 'XX:Dev*Amp*'                       # find PV names (glob, case-sensitive)
scripts/archiver.py meta 'XX:Dev{A}I:Real-I'                # units, description, precision
scripts/archiver.py count 'XX:Dev{A}I:Real-I' 2026-10-16T00:00:00Z 2026-10-16T12:00:00Z
scripts/archiver.py get 'XX:Dev{A}I:Real-I' 2026-10-16T00:00:00Z 2026-10-16T12:00:00Z mean_600
scripts/archiver.py value-at 'XX:Dev{Cav}Drv:Amp-SP' 2026-10-16T18:43:00Z
```

## Which archiver

The accelerator archiver is the default (`acc`). A beamline has its own
archiver, chosen with `--archiver` and the beamline's three-letter code, for
example `--archiver csx` for 23-ID-1; `scripts/archiver.py archivers` lists the
names. Use the `nsls2api` skill to find the code for a beamline name. Beamline
PV names differ from the accelerator's, so search that archiver for them.

```bash
scripts/archiver.py --archiver csx search 'XF:23ID*Temp*'
scripts/archiver.py --archiver csx get 'XX:Dev{A}T-I' 2026-10-16T00:00:00Z 2026-10-16T12:00:00Z mean_600
```

Put PV names in single quotes because they contain `{}`. Times are RFC3339 in
UTC, to the millisecond (finer precision is refused, not rounded). Output is a
tab-separated table (`time value severity status`); add `--json` for the raw
JSON. `scripts/archiver.py --help` lists the commands.

## Workflow

1. `search` (or `search-regex`) to find the exact PV name. Searches are
   case-sensitive and return at most 50 names unless you ask for up to 500.
   Braces are special in searches, so a name containing `{}` finds nothing as
   typed. Replace each brace with `?` (`'XX:Dev?A?I:Real-I'`), or use
   `search-regex` with escaped braces (`'^XX:Dev\{A\}I:Real-I$'`). `meta`,
   `count`, `get` and `value-at` take the real name with braces as is, so a
   search is only needed when you don't know the name.
2. `meta` for units (`EGU`), description (`DESC`) and precision.
3. `count` for the number of samples in your window. A busy PV can have one
   sample per second, so a day is about 85,000 samples.
4. `get`. Without an operator it returns raw samples; with one such as
   `mean_600` it returns one value per 600 s bin. Read
   [references/operators.md](references/operators.md) to choose an operator.

**`optimized_N` is different: N is the number of points, not seconds.**
`optimized_1800` over 12 hours returns about 1800 rows (one every 24 s), not 24
half-hour bins. For time bins use `mean_N`, `min_N`, `max_N` or `std_N` (N in
seconds); use `optimized_N` only when you want about N points across the whole
window, such as `optimized_100`.

## Configuration and status of a beamline archiver

For how a PV is archived (is it archiving, connected or paused, the sampling
method and period, the policy, where the data is kept) and for what is wrong
(never connected, disconnected, paused, silent, lost connections) use the
configuration commands. They need `--archiver <beamline code>`: the accelerator
archiver has none. Output is JSON.

```bash
scripts/archiver.py --archiver csx status 'XX:Dev{A}T-I'   # archiving state, connected, last event
scripts/archiver.py --archiver csx typeinfo 'XX:Dev{A}T-I' # sampling method and period, policy, stores
scripts/archiver.py --archiver csx details PV                    # engine details for one PV
scripts/archiver.py --archiver csx stores PV                     # where the data of one PV is kept
scripts/archiver.py --archiver csx report disconnected           # never-connected | disconnected | paused
scripts/archiver.py --archiver csx report silent 20              # silent | lost-connections, LIMIT 1-500 (default 50)
scripts/archiver.py --archiver csx storage                       # storage per appliance; add an appliance name for its tiers
scripts/archiver.py --archiver csx metrics                       # PV counts, event and data rates (instance-metrics adds uptime)
scripts/archiver.py --archiver csx policies                      # policy names; `policy` prints the policy file text
scripts/archiver.py --archiver csx info                          # this appliance; appliances, versions, flags, flag NAME, typeinfo-keys
```

- The requests go to `ARCHIVER_CONFIG_URL_<BL>` in the site file with the token
  named there (`ARCHIVER_CONFIG_TOKEN_SUBPATH`), which needs the role
  `ARCHIVER_CONFIG_ROLE` (`Archiver.Read`). If the token is missing or expired,
  the script says which command the user runs on the host (`n2c-token`); do not
  try to sign in, and never print or copy the token. A `403` means the token
  lacks the role.
- **Only these read calls exist.** The archiver's management API changes things
  with plain GET requests (`deletePV`, `renamePV`, ...), so the script and the
  route in front of the archiver both allow a fixed list and nothing else. A PV
  name must be one exact name: no `*`, `?`, `,` or `%`. To find names use
  `search`. There is no way to list every PV or to export the configuration.
- `report silent` and `report lost-connections` walk every channel on the
  appliance, so they always carry a `limit`. `report paused` takes none.
- Do not chain these into loops over many PVs. For more than a handful, say so
  and ask the user.

## Small requests only

`get` checks the sample count first and refuses a request expected to return
more than 2000 points. It then counts the points that actually came back and
refuses, printing nothing, if they exceed the limit. A raw request returns one
more point than `count` (the sample from before START), and binned requests add
up to two edge bins, so allow for that. It stops a response above 2 MiB or 60
seconds and never prints partial data. When a request is refused, do these two
things in your reply: (1) say how large it was, using the sample count in the
message; (2) run the binned request the message suggests and show its result, or
at least name that command as the alternative. Do not stop at the refusal, and
do not raise the limit. For example, for a week of raw beam current: "That is
about 590,000 samples, too many to return. Here it is averaged into 5-minute
bins instead:" followed by the `mean_N` result. A shorter window also works.
`--max-points N` raises it, up to 10000, only when the user asks for more detail
and the extra points are really needed. Never try to get around the limit with
several requests that together read the same data.

## Reading the results

- `severity` and `status` are EPICS alarm values. `0 0` means no alarm. Non-zero
  values mean the PV was in an alarm or had a problem at that sample.
- The first sample can be stamped before your start time. The archiver returns
  the last value it held at the start of the window. `value-at` relies on this
  and gives the last archived value at or before the time you ask for, along
  with its own timestamp.
- Many PVs are archived on change, so a slow PV (a setpoint, for example) can
  have very few samples. Use `value-at` or `count` before concluding that data
  is missing.
- `optimized_N` (N = number of points) returns `mean,std,min,max,count` in the
  value column.
- An array PV prints its elements as a comma-separated list.
- Caput-log times (see the `loki-logs` skill) are IOC local time. The archiver
  uses UTC. Convert before comparing them.

## Site facts

The archiver addresses are not in this skill. The accelerator's is
`ARCHIVER_URL` in `../_site/nsls2.env` and each beamline's is
`ARCHIVER_URL_<BL>` (names in `ARCHIVER_NAMES`), and the "Archiver Appliance"
section of `../_site/nsls2.md` describes the servers, relative to this skill's
directory.
The configuration commands use `ARCHIVER_CONFIG_URL_<BL>` and the
`ARCHIVER_CONFIG_*` token entries there. If
the site file is missing, stop and tell the user the site data is not deployed
here; do not guess hosts. The script only talks to a host under the site's
domain.

## Limits of this skill

- Only the archivers listed by `archivers` are available. A name that is not
  listed is refused, and no other host is tried.
- The accelerator server runs an old build (its version string is in the site
  file), so only features tested on it are offered. The beamline servers run a
  newer version; the same commands and operators work on them, but only the
  ones tested on the accelerator are offered.
- If a beamline archiver answers with a redirect (HTTP 301 or 302), it is not
  published on this host. Say so and do not look for another route.
- History comes only from `/retrieval`. The configuration commands send a fixed
  list of read-only calls (above). There is no way to archive, pause, delete or
  rename a PV, or change archiving settings, and none must be looked for:
  decline, say that access is read-only, and tell the user to ask the team that
  administers the archiver. The management web pages (`/mgmt`, or
  `/<bl>_archiver/admin` with a login) are never used.

References: [Archiver Appliance
documentation](https://epicsarchiver.readthedocs.io/en/latest/), [retrieval
API](https://epicsarchiver.readthedocs.io/en/latest/reader/references/retrieval-api.html)
and
[post-processors](https://epicsarchiver.readthedocs.io/en/latest/reader/references/post-processors.html).

## Plots

For a picture, use the `figures` skill. Fetch a binned series of about 500
points with `get PV START END mean_N --json` (N is the window in seconds
divided by 500, rounded up to a whole number and at least 1, because `mean_0`
and `mean_0.12` are refused), with `--archiver <code>` before `get` for a
beamline, then plot the values that come back. Do not raise `--max-points` to
plot more points.

## Self-Improvement

When this skill is used, capture reusable corrections or missing safe-query
guidance and propose an update to this skill so future uses benefit. Keep
examples read-only, bounded, and free of credentials or sensitive output.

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
