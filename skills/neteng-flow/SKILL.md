---
name: neteng-flow
description: Safely query NSLS-II network flow data (ElastiFlow records in the network engineering Elasticsearch) through a fixed, read-only helper. Use to see who is talking to whom, bandwidth over time, top sources, destinations, ports and destination networks for NSLS-II address groups such as beamlines, LOBs, Bldg 725, the DMZ and the accelerator, before and after NAT. Read-only; it never writes, changes or deletes anything.
---

# NSLS-II network flows

Use `scripts/flow.py` for fixed, read-only flow searches. It is a Python script
that runs with `uv` (which provides Python 3.11 or newer) and needs no other
package; it needs a bearer token (see Authentication). Run it from the skill
directory as `scripts/flow.py` or by its full path: `scripts/` is not on `PATH`,
and the skill is usually installed outside the project you are working in.
`flow.sh` is a thin wrapper that runs it, kept so that older notes work. Do not
send headers, tenant names or query bodies of your own: the helper builds every
search from checked parameters.

```bash
scripts/flow.py groups
scripts/flow.py vantages
scripts/flow.py top --vantage VANTAGE --by dst-as --src internal --not-dst internal --window 1h
scripts/flow.py bandwidth --vantage VANTAGE --any beamlines --window 6h
```

Run `flow.py --help` for the commands. `groups` and `vantages` read the site
data only and make no request. `health`, `top` and `bandwidth` make one GET
search each.

## Site facts

Hosts, the flow streams, the exporters (vantage points) and the address groups
are not in this skill. They are in `../_site/nsls2.md` (the "Network flow" part
of the "Observability" section), relative to this skill's directory, and for the
script in `../_site/nsls2.env`. Read the `.md` file before the first query. If
it is missing, stop and tell the user the site data is not deployed here; do not
guess hosts, groups or exporters. The script only talks to a host under the
site's domain and refuses anything else.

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
- HTTP 403 means the account lacks the read role named in the site file, or the
  host is not an allowed caller. Report it and ask the user to request access;
  retrying will not help.

## Vantage points: read this before quoting a number

Flow records come from several exporters, and each sees the same traffic in its
own way. The site file names them as vantage points. Every result states its
vantage and whether it is sampled.

- **Never add numbers from different vantages.** The same traffic is counted at
  every device it passes, so a sum is wrong, often by a large factor.
- **Sampled vantages give estimates.** The byte counts are already scaled up, so
  small flows are under-represented and the figures are rough.
- **NAT.** A vantage before NAT shows internal addresses and one after NAT shows
  the translated pool. A pool address cannot be mapped back to one internal host
  from flow data.
- **Direction.** Some exporters send records for one direction only. An empty
  result for one direction does not show that there is no traffic. Say which
  vantage you used.

See [references/elastiflow.md](references/elastiflow.md).

## Safe investigation

- Start with `groups` and `vantages`, then a short window (`15m` or `1h`).
- The window is 5 minutes to 24 hours. The data is very large, so do not widen
  it without a reason.
- Results are aggregations. `top` returns at most 50 rows. `bandwidth` returns a
  peak and a mean for each series; with `--points` it also lists every time
  bucket, up to 96 points per series for a 24 h window (15 minute buckets), and
  up to 960 with `--by-exporter` and ten exporters. Add `--points` only when the
  shape over time is needed. The helper never returns raw flow records.
- Make one request at a time. If the service answers HTTP 429 or an error, stop
  and report it; do not loop or retry in quick succession.
- Show results on the screen only. Do not write query results to files.
- Addresses and ports are operational data. Report what the question needs, and
  do not compile lists of hosts beyond it.

## Requests to write or delete

This skill and its ingress are read-only. If asked to change or delete data,
indexes, dashboards or settings, decline, say that access is read-only, and tell
the user to ask network engineering.

## Plots

For a picture, use the `figures` skill on the aggregated output: `top` as a bar
chart, `bandwidth --points` as a line. Make one figure per vantage and name the
vantage and its sampling in the title; never put numbers from different vantages
in one chart. Pass the numbers to the plotting script directly and do not save
the query result as a data file. A chart can show addresses, so label only what
the question needs.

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
