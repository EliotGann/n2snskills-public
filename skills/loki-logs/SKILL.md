---
name: loki-logs
description: Safely query NSLS-II Loki logs through a fixed, read-only API. Use when investigating NSLS-II application logs, discovering log labels, or running LogQL queries, and for EPICS caPutLog records (who changed a PV, from which client host or IOC, old and new values, audit of PV writes). Also reads four scoped endpoints with `--target putlog` (only the EPICS put logs, role PutLog.Read), `--target bluesky` (only the nslsii bluesky JSON logs, role BlueskyLogs.Read) and `--target tiled` (only the Tiled server's JSON logs, role TiledLogs.Read) and `--target agents` (only the audit record of coding agent sessions, role AgentAudit.Read), for users who do not hold Logs.Read. The `bluesky` commands answer what runs a beamline workstation made, whether one failed or was aborted, and which bluesky errors or tracebacks were logged.
---

# Loki Logs

Use `scripts/loki.py` for read-only Loki calls; `logcli` (see LogCLI below) is
an option for people at a terminal, not for agents. `loki.py` is a Python
script that runs with `uv` (which provides Python 3.11 or newer) and needs no
other package; `tail` fetches the one it needs by itself. It needs a bearer
token (see Authentication); `logcli` needs the same token. Never add custom
headers.

```bash
skills/loki-logs/scripts/loki.py labels
skills/loki-logs/scripts/loki.py --target putlog labels
skills/loki-logs/scripts/loki.py range '{job="example"}' 2026-01-01T00:00:00Z 2026-01-01T00:05:00Z 100
skills/loki-logs/scripts/loki.py range '{job="example"}' now-2h now 50 --output jsonl
skills/loki-logs/scripts/loki.py follow '{job="example"}' 90 5 30
skills/loki-logs/scripts/loki.py find '{service="bluesky"}' now-3d now --window 6h
```

Run `loki.py --help` for its fixed command set (an optional leading
`--target main|putlog|bluesky|tiled|agents` selects the endpoint; see Which endpoint
below):
`query`, `range`, `labels`, `values`, `series`, `stats`, `volume`,
`volume-range`, `fields`, `field-values`, `patterns`, `follow`, `tail`, `find`
and `bluesky`. Inputs are URL encoded. The helper can only GET its fixed Loki
host and approved paths, prints JSON, and cannot send tenant headers, other
credentials, write, admin, or delete requests. `loki.sh` and `loki-tail.py` are
thin wrappers that run `loki.py` (and `loki.py tail`), kept so that older notes
still work; write new commands with `loki.py`.

Times are RFC 3339, `now`, `now-2h` (`s`, `m`, `h` or `d`), integer
nanoseconds, or float Unix seconds. A query that starts with `-` needs `--`
before it (`query -- '-1*sum(...)'`), otherwise it is read as an option.

`range`, `find` and the `bluesky` commands cut a long range into windows (3
hours by default, `--window 30m`, or `--window 0` for one request) and read them
one after another, newest first for `range`. `range` stops as soon as it has
LIMIT lines (default 100). Every command stops after `--max-time` seconds (100
by default) and says so, so a slow Loki does not hold a session; the result is
then marked `incomplete`. A window that fails with HTTP 500 or a time out is
tried once as two halves, newer half first, asking only for the lines still
missing.

## Site facts

Hosts, the tenant, roles, the token location and the log streams (stream
selectors and their labels) are not in this skill. They are
in `../_site/nsls2.md` (the "Observability" section), relative to this skill's
directory, and for scripts in `../_site/nsls2.env`. Read the `.md` file before
the first query. If it is missing, stop and tell the user the site data is not
deployed here; do not guess hosts or endpoints. The scripts only talk to a host
under the site's domain and refuse anything else.

## Which endpoint

Loki keeps logs in tenants, and each tenant has its own read endpoint and role.
Pick the endpoint with a leading `--target` (default `main`):

| `--target` | Holds | URL and role (site file keys) |
| --- | --- | --- |
| `main` | Every log stream | `LOKI_URL`, `LOKI_ROLE` |
| `putlog` | Only the EPICS put logs (caPutLog and the CA gateway put logs) | `LOKI_PUTLOG_URL`, `LOKI_PUTLOG_ROLE` |
| `bluesky` | Only the nslsii bluesky JSON-lines logs (Python log records and document summaries) | `LOKI_BLUESKY_URL`, `LOKI_BLUESKY_ROLE` |
| `tiled` | Only the JSON log records that the Tiled servers send to Loki themselves (see Tiled logs below) | `LOKI_TILED_URL`, `LOKI_TILED_ROLE` |
| `agents` | Only the audit record of coding agent sessions (Claude Code, Codex, OpenCode): what they did, not what was said (see Agent sessions below) | `LOKI_AGENTS_URL`, `LOKI_AGENTS_ROLE` |

The URLs, tenants and role names are deployment facts. They are in the
Observability section of `../_site/nsls2.md` and, for the scripts, in the keys
above in `../_site/nsls2.env`. Read the `.md` file to see which role a target
needs. If a key is not set, stop and tell the user the site data is not
deployed here; do not guess a host.

- Use `putlog` for put log questions when the user holds the put log role but
  not the main one, or to keep a query away from every other stream. It
  supports the same commands and LogQL as `main`, and the stream selector and
  labels are the same as in the main tenant.
- A 403 means the account lacks the role for **that** target (the message names
  it). A role for one target does not open another. Do not retry on another
  target to get around a 403: report it and ask the user to request the role.
- Time range: `putlog` only has entries from the date Alloy began sending the
  put logs to it (see the caPutLog part of the site file); for older history use
  `main`. `bluesky` holds only the JSON files that nslsii writes and Alloy
  ships, and the older bluesky lines that reach `main` through syslog are not in
  it, so an empty or short `bluesky` result is not proof that nothing was
  logged: check `main` too, if the user has the main role. `tiled` holds only
  what a Tiled server's own log handler sends, from the date each deployment
  turned it on (see the site file); everything a Tiled container writes to its
  output is in `main`.
- `labels`, `values` and `series` on a scoped target list only that tenant's
  labels, so they are a safe first look.

## Authentication

The ingress accepts only a bearer token (Entra access token) that the user
refreshes on the host with the token helper named in the site file. The script
reads the token from the file named there, checks it before every run, and sends
it without putting it on a command line. `loki.py tail` applies the same checks
and messages.

- Never print, `cat`, decode, copy, or refresh the token, and never run `az`, a
  login, or any other sign-in. The token is a credential and must not appear in
  output, commands, or notes.
- If the script says the token is missing, unreadable, expired, or rejected
  (HTTP 401), stop and ask the user to run the token helper named in the site
  file on the host, then retry.
- HTTP 403 means the account lacks the Loki read role named in the site file for
  the target in use (or, if the message says so, the token lacks the required
  scope). Report it
  and ask the user to request access; retrying will not help.

## Safe investigation

- Allowed users and hosts are enforced at ingress. HAProxy removes any
  user-provided `X-Scope-OrgID` and injects the tenant named in the site file;
  never send that header.
- Read data can still be sensitive. Authentication and audit streams (for
  example `sshd` and `audisp-syslog`) hold failed logins, user names and source
  addresses. Use the narrowest selector, bounded windows, and small limits;
  inspect `labels`, `values`, `series`, `stats`, or `volume` before broad log
  queries.
- Loki accepts RFC3339/RFC3339Nano timestamps, integer Unix **nanoseconds**, and
  **float** Unix seconds. Use RFC3339 (`date -u +%FT%TZ`,
  `date -u -d '-1 hour' +%FT%TZ`) or `now-2h`. An integer in seconds, such as
  `1792179023`, is read as nanoseconds (a 1970 date) and returns an empty
  result; `loki.py` warns about it.
- `loki.py` prints the server's message and exits non-zero on an error response
  (bad LogQL, HTTP errors, or `"status":"error"` bodies): 22 for an HTTP error,
  28 for a time out, 2 for a bad argument. Results that come and go between
  identical requests mean one backend node differs; on a server error it prints
  the node that answered (the `served-by` header).
- HTTP 500 with `no space left on device` in the message means the disk of a
  Loki node is full. That is a fault on the server, not in the query: a smaller
  window does not help, and retrying only adds load. Report it to the people
  who run Loki (the `system-debug` skill can show the disk usage in Mimir).
  Other HTTP 500 answers and time outs may depend on how much data a window
  reads, which is why long ranges are read in windows.
- `find SELECTOR START END` asks `series` for each window and lists the streams
  found and the windows they were seen in. Use it to learn *when* a host or
  stream has data before reading lines, instead of guessing windows. It shows
  that a stream exists in a window, not when its lines are.
- `follow QUERY [DURATION] [INTERVAL] [LAG]` polls `query_range` for at most
  DURATION seconds (90 by default) and prints one JSON object per new log entry
  (`time`, `ts`, `stream`, `line`), oldest first. It reads each window
  completely, 1000 entries at a time, prints every entry once, never sleeps past
  its deadline, and gives each request only the time that is left. It prints a
  warning on stderr if the stream is busier than it can read in time (narrow the
  query) or if more than 1000 entries share one timestamp. Each poll stops LAG
  seconds behind real time (default 30, 0 to 600) so entries ingested slightly
  after their timestamp are not skipped; the run also includes the LAG seconds
  before it started. Entries that reach Loki more than LAG seconds after their
  own timestamp can still be missed; LAG=0 gives the old behaviour. It avoids
  WebSocket tailing.
- Loki's actual `tail` is a WebSocket. Only use it when continuous streaming is
  needed: `skills/loki-logs/scripts/loki.py tail '{selector}'`. It accepts
  exactly one selector and can run indefinitely; bounded `follow` is preferred
  for agents. It takes the same optional leading `--target` as the other
  commands.
- `patterns` needs Loki's pattern ingester, which only sees logs received after
  it was enabled. An empty result for an older window is expected.
- To count the lines that contain (or lack) some text, put line filters inside
  the range aggregation: `sum(count_over_time(SELECTOR |= "text" [1h]))`, and
  `!=` or `!~` for the lines that do not. Do not build a label from the line
  with `label_format` or `line_format` templates (for example a test on
  `.__line__`) and group by it: it can silently put every line in one group
  (0 of 435 lines were counted as having a field they all had). Check any
  surprising count against a few sample lines from `range`.

## LogCLI

`logcli` is a good fit for ad hoc reads: `--since=15m` needs no timestamp
arithmetic, and `--output=jsonl --quiet` gives clean machine output. It reads
the same bearer token file as `loki.py`. The load balancers allow only read
requests and strip any tenant header, so `logcli delete` and `--org-id` are
refused by the server; never try them anyway.

Run `logcli` only through `scripts/logcli.py`. It sets the address and the
token file on every call, so an inherited `LOKI_ADDR` can never send the bearer
token to a different Loki deployment, and it drops the other `LOKI_*` settings
that carry credentials or redirect requests (`env -u`). The address and token
location come from the site file (`LOKI_URL`, or `LOKI_PUTLOG_URL`,
`LOKI_BLUESKY_URL`, `LOKI_TILED_URL` or `LOKI_AGENTS_URL` with a leading
`--target putlog|bluesky|tiled|agents`, and `OBS_TOKEN_SUBPATH` in
`../_site/nsls2.env`); the script reads them as data and refuses anything that
is not a host under the site's domain. Run it by its path (it needs no
particular directory) and pass the usual `logcli` arguments after it:

```bash
scripts/logcli.py query --quiet --output=jsonl --since=15m --limit=100 '{host="HOST"}'
scripts/logcli.py query --quiet --output=jsonl --from=2026-01-01T00:00:00Z --to=2026-01-01T00:05:00Z --limit=100 '{job="example"}'
scripts/logcli.py labels --quiet
scripts/logcli.py --target putlog query --quiet --output=jsonl --since=1h --limit=100 '{log_type="putlog"}'
scripts/logcli.py series --quiet '{job="example"}'
```

Rules, because the server cannot see how a client behaves:

- Bound every query: `--since` of one hour or less, or explicit `--from` and
  `--to`, plus an explicit `--limit`. Inspect `labels`, `series`, `stats`, or
  `volume` before a broad selector.
- Never use `--tail` or `-f`/`--follow` (an unbounded stream; use
  `loki.py follow`), and never use `--parallel-duration`,
  `--parallel-max-workers`, `--part-path-prefix`, or `--merge-parts` (many
  parallel requests and files written to disk).
- Never pass the token as a value: no `--bearer-token` or `LOKI_BEARER_TOKEN`.
  Do not set `LOKI_ORG_ID`, `LOKI_USERNAME`, `LOKI_PASSWORD`,
  `LOKI_AUTH_HEADER`, `LOKI_HTTP_PROXY_URL`, or `LOKI_TLS_SKIP_VERIFY`, and do
  not call `logcli` directly with a different `--addr`. To see what is set, list
  names only (`env | grep -o '^LOKI_[A-Z_]*'`), never values.
- `logcli` does not explain token problems. HTTP 401 (or a missing or expired
  token): stop and ask the user to run the token helper named in the site file.
  HTTP 403: the account lacks the read role of that target (or the required
  scope); report it and ask the user to request access. Run `loki.py` with the
  same `--target` as the failed request (`loki.py --target putlog labels`) to
  get the specific message if the cause is unclear: the default target checks
  the main endpoint and would report the wrong role.

## Requests to write or delete

This skill and its ingress are read-only. If asked to delete, edit or push log
data, do not look for another route: decline, say that access is read-only, and
tell the user to ask the team that administers Loki.

## EPICS caPutLog (who changed a PV)

Channel Access puts logged by the EPICS caPutLog module may be in Loki. The
stream selector and its labels are deployment facts in the caPutLog part of
`../_site/nsls2.md`; read them first and do not guess a selector. For
who/what/when questions, field layout, the parsing regex and tested commands,
read [references/caputlog.md](references/caputlog.md). The same file shows how to
separate real changes from repeating or scripted puts, and says why a put log
cannot explain a cause on its own (use the Olog for that).

References: [Loki HTTP
API](https://grafana.com/docs/loki/latest/reference/loki-http-api/) and
[LogCLI](https://grafana.com/docs/loki/latest/query/logcli/).
POST/write/admin/delete paths are intentionally inaccessible.

## Bluesky logs (what a beamline workstation ran)

`loki.py bluesky runs|errors|session HOST ...` reads the tenant selected with
`--target bluesky` (the commands always use it) and decodes the nslsii JSON
lines: one row per run with its exit status, the warnings and errors with a
traceback tail and aborts marked, and every line of one process. Read
[references/bluesky.md](references/bluesky.md) first for the line formats, the
queries behind the commands, how to read a result without overstating it, and
what an empty result can mean. Do not call an abort a fault, do not say who
aborted it, and do not give a cause for a failure that the lines do not state.
Check `complete` in the result before calling a list of runs or errors
complete.

## Tiled logs (what a Tiled server logged about a request)

`--target tiled` reads the tenant that the Tiled servers write to with a log
handler of their own, in addition to their container output, which reaches
`main` through syslog. The stream labels, the fields of a record, which
deployments send and since when are deployment facts in the Tiled logs part of
`../_site/nsls2.md`; read them first and do not guess a selector.

- Each line is one JSON record of a Python logger. Pick fields with
  `| json FIELD` and filter on them, for example
  `{SELECTOR} | json name, principal | name = "uvicorn.access"`; group a count
  the same way, `sum by (name) (count_over_time({SELECTOR} | json name [1h]))`.
- The request line is in `message`. The principal is a field of its own, written
  as Tiled prints it: `anon` for a request with no credentials, and a user name
  **with its single quotes** (`'jdoe'`), so the filter is
  `principal = "'jdoe'"`. Without the quotes it matches nothing, with no error.
- The correlation ID of a record is Tiled's request ID (`X-Tiled-Request-ID`),
  the same value that is in brackets in the syslog line in `main` and on the
  request span in Tempo (`tempo.py tiled ID` in the `tempo-traces` skill). Use
  it to go from a log line to the trace, or to check that the two tenants hold
  the same request.
- Only what goes through Python logging is here. Lines a Tiled process prints
  directly (its version, configuration and database notices at start-up) are in
  `main` only, so an empty `tiled` result is not proof that nothing was logged.
- The records carry user names, client addresses and request paths with their
  query strings. Keep selectors narrow and quote only what the answer needs.

## Agent sessions (what coding agents did)

`--target agents` reads the tenant that coding agents send their audit
telemetry to (tool calls, commands, decisions, errors; never prompts or
replies). The stream labels, the fields and which launchers and hosts send are
deployment facts in the site file (`../_site/nsls2.md`); read them first and do
not guess a selector.

- This is an audit tenant. The role `AgentAudit.Read` (`LOKI_AGENTS_ROLE`) on
  the user's token is the permission to read **all** of the data it returns,
  every session, host and user; the skill adds no per-user or per-host limit.
  A 403 means the account lacks the role: report it and do not try another
  target.
- The records show what a session did and who ran it. Keep selectors narrow and
  windows short, as for any other target, to keep the load on Loki down.
- An empty result is not proof that no agent ran: only launchers and hosts
  that were set up to send telemetry appear here. For who started a session
  and which services it looked up, use the launcher audit and sandbox network
  log streams of the main tenant (selectors in the site file).

## Plots

For a picture, use the `figures` skill, and plot counts or volumes, never log
lines. `volume-range` reports bytes, so use it only for "how much data" plots,
never for a number of lines. For a number of lines use `query` with
`sum(count_over_time(SELECTOR FILTERS [1h]))` at each hour's `TIME` (one call
per bar), or `topk(10, sum by (LABEL) (count_over_time(...)))` once for a bar
chart by label. Keep the selector and window narrow, as above.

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
