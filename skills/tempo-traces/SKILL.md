---
name: tempo-traces
description: Safely query NSLS-II distributed traces in Grafana Tempo through a fixed, read-only API, for any traced service (Tiled is the first). Use when investigating why a request to a traced NSLS-II service was slow or failed, when a user has a trace ID, a traceparent header or a service's request ID (such as Tiled's X-Tiled-Trace-ID or X-Tiled-Request-ID) from an error message, log line or Slack alert, when finding which services are traced and what their spans contain, when searching traces with TraceQL, or when computing request rates, error rates or latency quantiles from spans. Also the right tool whenever the user mentions traces, spans, Tempo, TraceQL or OpenTelemetry at NSLS-II.
---

# Tempo Traces

Use `scripts/tempo.py` for read-only Tempo calls. It is a Python script that
runs with `uv` (which provides Python 3.11 or newer) and needs no other package;
it needs a bearer token (see Authentication). Never add custom headers.

```bash
skills/tempo-traces/scripts/tempo.py values resource.service.name
skills/tempo-traces/scripts/tempo.py search '{ resource.service.name = "tiled" && kind = server && status = error }' now-2h now 20
skills/tempo-traces/scripts/tempo.py trace 4bf92f3577b34da6a3ce929d0e0e4736
skills/tempo-traces/scripts/tempo.py find span.tiled.request_id 1ac3a3c15d24ff99
skills/tempo-traces/scripts/tempo.py metrics '{ resource.service.name = "tiled" && kind = server } | rate() by (span.http.status_code)' now-1h now 5m
```

Run `tempo.py --help` for the fixed command set: `search`, `trace`, `find`,
`tags`, `values`, `metrics`, `echo`, and `tiled` (a shortcut for Tiled's two
IDs). The helper can only GET its fixed Tempo host and approved paths, and
cannot send tenant headers, other credentials, write, admin or delete
requests. The commands work the same for every traced service; what differs
is each service's span names, attribute names and IDs, which its reference
describes (see Reading a trace).

Times are RFC 3339, `now`, `now-2h` (`s`, `m`, `h` or `d`), integer
nanoseconds or float Unix seconds. START and END default to `now-1h` and
`now` (`now-7d` for `find`, and for `tiled` with a request ID). A query that
starts with `-` needs `--` before it. Tempo refuses a `search` or `find`
window over 7 days and a `metrics` range over 3 hours (HTTP 400, with a
message naming the limit); `trace` has no limit.

The script prints a compact summary: a search lists one trace per line and
the matching spans under it; a trace prints its spans as an indented tree with
durations, offsets, `ERROR` and its message, and the attributes that usually
matter (method, path, status code, database, `peer.service`, the exception,
and any `*.request_id`). A `PARTIAL result` line means Tempo could not search
everything; treat such lists and counts as incomplete. `--output json` prints
Tempo's answer unchanged instead (the exit code is the same either way).

## Site facts

The host, the role, the token location and which services are traced (and
since when) are not in this skill. They are in `../_site/nsls2.md` (the
"Observability" section), relative to this skill's directory, and for scripts
in `../_site/nsls2.env` (`TEMPO_URL`, `TEMPO_ROLE`). Read the `.md` file
before the first query. If it is missing, stop and tell the user the site data
is not deployed here; do not guess hosts or endpoints. The scripts only talk
to a host under the site's domain and refuse anything else.

## Authentication

The ingress accepts only a bearer token (Entra access token) that the user
refreshes on the host with the token helper named in the site file. The script
reads the token from the file named there, checks it before every run, and sends
it without putting it on a command line.

- Never print, `cat`, decode, copy, or refresh the token, and never run `az`, a
  login, or any other sign-in. The token is a credential and must not appear in
  output, commands, or notes.
- If the script says the token is missing, unreadable, expired, or rejected
  (HTTP 401), stop and ask the user to run the token helper named in the site
  file on the host, then retry.
- HTTP 403 means the account lacks the Tempo read role named in the site file
  (or, if the message says so, the token lacks the required scope). Report it
  and ask the user to request access; retrying will not help.

## Finding a trace

Start from what the user has:

- **A trace ID** (32 hex digits, from a response header, an error message, a
  log line or a Grafana link) or a W3C `traceparent` value
  (`00-<trace ID>-<span ID>-01`): `tempo.py trace ID`, however old the trace.
- **A service's own request ID** that it records on its spans: `tempo.py find
  span.ATTRIBUTE ID`; for an ID older than 7 days pass START and END around
  the time of the log line. The service's reference names the attribute (for
  Tiled, `tempo.py tiled ID` takes either of its IDs).
- **A service name**: `tempo.py values resource.service.name` lists the traced
  services, and `tempo.py values name '{ resource.service.name = "X" }'` the
  span names of one.
- **A symptom** ("slow", "failed", "around 14:00"): `search` with TraceQL (see
  [references/traceql.md](references/traceql.md)) in a window around the time,
  then `trace` on a result. `search` returns the first LIMIT traces (20 by
  default) that Tempo finds, not the newest and not a count: add
  `with (most_recent=true)` for the latest, and use `metrics` with
  `count_over_time()` for how many.

Attribute names differ between services (Tiled sends `span.http.status_code`,
a newer service may send `span.http.response.status_code`), and a condition on
a name a span lacks matches nothing without an error. Check names with `tags`
and `values` before filtering on them.

In the newest minutes a trace can be found by `search` but not by `trace`, or
the reverse, while its spans move from the ingesters to storage; widen START
and END, or leave them off for `trace`.

## Reading a trace

Read [references/reading-traces.md](references/reading-traces.md) for any
service (span kinds, traces across services, attribute spellings, framework
spans, errors, where the time went, a service with no reference yet), then the
service's own reference:

| Service (`resource.service.name`) | Reference |
| --- | --- |
| `tiled` | [references/tiled.md](references/tiled.md) |

Rules that keep the answer honest:

- The trace covers only the traced services. Network, load balancer and
  queueing time before the server span starts is not in it; compare the trace
  with the client's observed time before blaming the server.
- An `ERROR` span records that its own operation failed. One failure marks
  several spans, so the number of error spans is not a number of failures.
  Report what the spans say, not a cause they do not state.
- Masking is up to each service (its reference says what it masks); quote
  only the attribute values the answer needs.
- Traces are kept for ten years. Traces from before a service enabled tracing
  do not exist, and a service can leave some requests untraced.

## Safe investigation

- Allowed users and hosts are enforced at ingress; the load balancer removes any
  tenant header a client sends. Never add one.
- Spans can contain request paths, user-visible keys and database statements.
  Use a narrow TraceQL selector, a bounded time range and a small LIMIT.
- `tempo.py` prints the server's message and exits non-zero on an error: 22 for
  an HTTP error, 28 for a time out, 2 for a bad argument, 1 when no trace (or,
  for `find` and `tiled`, no span with the value) is found. On a server error it
  prints the node that answered (the `served-by` header), which helps when
  results come and go between identical requests.
- `metrics` is computed on demand from the spans in the range. For dashboards
  and ranges over 3 hours use the span metrics in Mimir (`traces_spanmetrics_*`,
  `traces_service_graph_*`, the `mimir-metrics` skill); see
  [references/traceql.md](references/traceql.md) for their labels.
- Grafana shows the same data (Explore, the Tempo data source) for a person
  at a browser; this script is for agents and terminals.

## Requests to write or delete

This skill and its ingress are read-only. If asked to delete, edit or push
trace data, do not look for another route: decline, say that access is
read-only, and tell the user to ask the team that administers Tempo.

References: [Tempo HTTP API](https://grafana.com/docs/tempo/latest/api_docs/)
and [TraceQL](https://grafana.com/docs/tempo/latest/traceql/). Write, admin
and delete paths are intentionally inaccessible.

## Self-Improvement

When this skill is used, capture reusable corrections or missing safe-query
guidance, TraceQL patterns that worked, and the span names, attribute names
and IDs of newly traced services (as a new `references/<service>.md` and a row
in the table under Reading a trace), and propose an update so future uses
benefit. Keep examples read-only, bounded, and free of credentials or
sensitive output.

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
