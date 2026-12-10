---
name: mimir-metrics
description: Safely query NSLS-II Mimir metrics through a fixed, read-only Prometheus-compatible API. Use for host and system metrics from node_exporter (CPU, memory, disk usage, network, systemd failed units, uptime, whether a host is up), and for exploring metric names, labels, time series, exemplars, or cardinality. Also queries the network-engineering Prometheus (`--target neteng`) for network switch metrics such as port status, utilisation, errors and discards, flapping ports, Port-Channel/LACP problems, and switches that are down. Also queries the coding agent usage metrics (`--target agents`, role AgentAudit.Read) for what Claude Code, Codex and OpenCode sessions used.
---

# Mimir Metrics

Use `scripts/mimir.py` for fixed, read-only endpoints. It is a Python script
that runs with `uv` (which provides Python 3.11 or newer) and needs no other
package; it needs a bearer token (see Authentication). Do not provide tenant
headers.

```bash
skills/mimir-metrics/scripts/mimir.py labels
skills/mimir-metrics/scripts/mimir.py range 'up{job="example"}' 2026-01-01T00:00:00Z 2026-01-01T00:05:00Z 30s 1000
skills/mimir-metrics/scripts/mimir.py card-values job instance -- '{job="example"}' active 20
```

Run `mimir.py --help` for the approved commands (an optional leading
`--target mimir|neteng|agents` selects the backend; see Network Prometheus and
Agent usage below):
`query`, `range`, `exemplars`, `series`, `labels`, `values`, `metadata`,
`buildinfo`, `card-names`, `card-values`, and `active-series`. All request
values are URL encoded. The helper only GETs its fixed host and selected
Prometheus API paths, prints JSON, and exposes no arbitrary URL, path, header,
POST/write/admin, or delete capability. `mimir.sh` is a thin wrapper that runs
`mimir.py`, kept so that older notes work; write new commands with `mimir.py`.

## Site facts

Hosts, the tenant, roles, the token location and the scrape-job and label
naming used for host metrics are not in this skill. They are
in `../_site/nsls2.md` (the "Observability" section), relative to this skill's
directory, and for scripts in `../_site/nsls2.env` (`MIMIR_URL`, and
`PROMETHEUS_NETENG_URL` for the network Prometheus). Read the `.md` file before
the first query. If it is missing, stop and tell the user the site data is not
deployed here; do not guess hosts or endpoints. The scripts only talk to a host
under the site's domain and refuse anything else.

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
- HTTP 403 means the account lacks the Mimir read role named in the site file
  (or, if the message says so, the token lacks the required scope). Report it
  and ask the user to request access; retrying will not help.

## Safe investigation

- Mimir's default Prometheus prefix is `/prometheus`. HAProxy injects the tenant
  named in the site file and removes user-supplied `X-Scope-OrgID`; never send
  it.
- Allowed users and hosts are enforced at ingress, but returned metric data can
  be sensitive. Start with `labels`, `values`, `metadata`, and narrowly bounded
  `series` discovery.
- Bound query time windows and use sensible `step` and `limit` values. Do not
  begin with broad, unbounded selectors.
- Cardinality calls need `limits.cardinality_analysis_enabled` (enabled for the
  site tenant). `card-names` accepts optional selector/count method/limit;
  `card-values` accepts one or more label names followed by optional
  `-- selector count_method limit`; `active-series` requires a selector.
- `mimir.py` exits non-zero and prints the server's message on an error
  response, including HTTP 200 responses with `"status":"error"`.
- Results that come and go between identical requests mean one backend node
  differs. The `served-by` response header names the node that answered.

## Network Prometheus (neteng)

Use `mimir.py --target neteng <command>` for switches and other network
infrastructure metrics. The default target is Mimir. The script reads the
`PROMETHEUS_NETENG_URL` key from the site file; endpoint details are in the
Network Prometheus row of `../_site/nsls2.md`.

- Same bearer token, authentication rules and read role as above; the same
  never-print-the-token rules apply.
- It is plain Prometheus: no tenant and no `/prometheus` prefix. Do not send
  tenant headers.
- Supported commands: `query`, `range`, `exemplars`, `series`, `labels`,
  `values`, `metadata`, and `buildinfo`.
- `card-names`, `card-values` and `active-series` are refused with exit code 2
  because the cardinality endpoints do not exist there; no request is made.
  Instead use `series` with a narrow selector and explicit start and end times,
  or a `query` that counts one metric, for example
  `count(ifOperStatus{instance="SWITCH"})`.
- `values LABEL [START] [END]` takes no selector: it lists a label's values
  across the whole server. Filter by selector with `series`.
- Start with `buildinfo`, `labels`, `values`, and `metadata`, then use bounded
  `series` and `range` queries.
- The switch job has a very large number of series. Never select a metric
  across the whole fleet without `topk`, `count by` or a threshold.
- Show results on the screen only. Do not write query results to files.
- Questions about switch ports, utilisation, errors, flapping or Port-Channels:
  read [references/snmp.md](references/snmp.md). LACP, LLDP, VLAN membership per
  port and switch configuration are not collected; say so instead of guessing.

```bash
skills/mimir-metrics/scripts/mimir.py --target neteng buildinfo
skills/mimir-metrics/scripts/mimir.py --target neteng labels
```

## Agent usage (agents)

Use `mimir.py --target agents <command>` for the usage metrics that coding
agents (Claude Code, Codex, OpenCode) send as audit telemetry (tokens, cost,
sessions). It reads `MIMIR_AGENTS_URL` and needs the role `AgentAudit.Read`,
named in `MIMIR_AGENTS_ROLE`; the endpoint details are in the Observability
section of `../_site/nsls2.md`.

- This is an audit tenant. The role is the permission to read all of the
  metrics it returns, for every session and user; the skill adds no per-user
  limit. A 403 means the account lacks the role: report that and do not try
  another target.
- The route allows only `query`, `range`, `exemplars`, `series`, `labels`,
  `values` and `metadata`; `buildinfo` and the cardinality commands are refused
  before any request.
- Start with `labels` and `values` to see what the tenant holds. An empty
  result does not mean no agent ran: only launchers set up to send telemetry
  appear.

## Requests to write or delete

This skill and its ingress are read-only. If asked to push, delete or change
metrics, rules or limits, do not look for another route: decline, say that
access is read-only, and tell the user to ask the team that administers Mimir
(for the network Prometheus, network engineering).

## Host metrics (node_exporter)

Questions about a host's CPU, memory, disk, network, failed systemd units,
uptime or whether it is up: read
[references/node-exporter.md](references/node-exporter.md). It has tested
queries, with placeholders for the job and label names, which are in the site
file.

## Network switch metrics (SNMP)

Questions about switch ports, link utilisation, interface errors or discards,
flapping ports, Port-Channel or LACP problems, or which switches are down: read
[references/snmp.md](references/snmp.md). It has tested queries to run with
`--target neteng`, with placeholders for the job and label names, which are in
the site file.

References: [Mimir HTTP
API](https://grafana.com/docs/mimir/latest/references/http-api/) and [Prometheus
HTTP API](https://prometheus.io/docs/prometheus/latest/querying/api/).
POST/write/admin/delete paths are intentionally inaccessible.

## Plots

For a picture, use the `figures` skill. Use `mimir.py range` with a step that
gives a few hundred points (the window in seconds divided by 300) and a query
that returns few series (one `instance`, or `sum by`), then plot the result.
Many series make an unreadable chart and a large response.

Do not use `topk` inside a range query: it is evaluated at every step, so
changing winners can return far more series than `k`. To plot the top series,
first run an instant `query` with `topk(10, ...)`, then `range` over a fixed
selector for just those series (for example `instance=~"a|b|c"`).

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
