---
name: alertmanager-read
description: >
  Read-only lookups in the NSLS-II Alertmanager through a read-only API with the user's own Entra token: which alerts
  are firing and since when, which are silenced or inhibited, how Alertmanager groups alerts for each receiver, which
  silences exist (who made them, why, until when) and the names of the receivers. Use whenever the user asks what is
  alerting, whether an alert is firing or was silenced, who silenced it and for how long, what a silence covers, or
  where an alert is routed, even if they only say "check Alertmanager". It never creates, changes or expires a
  silence and never sends an alert. For the metric behind an alert use mimir-metrics.
---

# alertmanager-read

Read-only access to Alertmanager, so you can answer "what is alerting?" from the
real state instead of guessing. `scripts/alertmanager_read.py` sends only `GET`
requests, to a fixed list of Alertmanager API paths, to a read-only API that
checks the user's Entra token and its role before anything reaches Alertmanager.

Prerequisite is [uv](https://docs.astral.sh/uv/); the script uses only the
Python standard library. Run it from the skill directory:

```bash
scripts/alertmanager_read.py --help
scripts/alertmanager_read.py health
scripts/alertmanager_read.py alerts --summary
scripts/alertmanager_read.py alerts
scripts/alertmanager_read.py alerts --filter 'alertname="NodeDown"' --silenced
scripts/alertmanager_read.py groups
scripts/alertmanager_read.py silences --state all
scripts/alertmanager_read.py silence 0b1f8a94-6a9c-4a35-9c0f-4c3a7a1d2e55
scripts/alertmanager_read.py receivers
```

Run `health` first in a session: an answer proves the token, its role and the
API work. Output is text, with times in US Eastern; add `--json` for the raw
Alertmanager answer. The shapes, the filters and the limits are in
[references/api.md](references/api.md).

## Site data

Nothing about the site is in this skill. The API address, the role it needs, the
token file and its helper come from `../_site/nsls2.env` (the `ALERTMANAGER_*`
keys and the `OBS_*` token keys); the explanation, including who holds the role,
is in `../_site/nsls2.md`, section "Alertmanager". The script reads the file as
data and sends the token only to a host under the site domain. If the file or a
key is missing, say so: do not guess hosts.

## Which command answers what

| Question | Command |
| --- | --- |
| What is alerting right now? | `alerts --summary` first (counts per alert name and severity, with the newest start), then `alerts --filter` for the names that matter |
| Which alerts are firing, one per line? | `alerts` (firing alerts; worst first) |
| Is alert X firing, and for which hosts? | `alerts --filter 'alertname="X"'` |
| Was it silenced or inhibited? | `alerts --silenced --inhibited --filter ...` (not `silences --filter`, which finds only silences holding that exact matcher) |
| Where is an alert sent? | `alerts` (the `receivers` note on each line), `groups`, `receivers` |
| How does Alertmanager group these? | `groups [--receiver REGEX]` |
| Who silenced something, why and until when? | `silences`, then `silence ID` for one |
| What did a silence cover that has expired? | `silences --state expired` |

Matchers use Alertmanager's syntax: `name="value"`, `name!="value"`,
`name=~"regex"`, `name!~"regex"`. Several `--filter` options must all match.
`--receiver` is a regular expression that must match a whole receiver name
(`im-.*`, not `im`); `receivers` lists the names. When nothing is found the
script says what was left out.

## Rules

- **Read-only, one API.** There is no way to create, edit or expire a silence,
  post an alert or reload the configuration, and none must be added. If the user
  wants a silence, write the exact `amtool` command or the steps in the
  Alertmanager web page for them to run themselves. The script refuses any path
  off its list and takes the host only from the site file. `/api/v2/status` is
  left out because it returns the running configuration.
- **Never print the token** or put it on a command line. It is in the file named
  by the site data under `${N2SN_CREDS_DIR:-$XDG_RUNTIME_DIR/nsls2/creds}`; do
  not `cat` it. Do not ask the user to paste it, and never try to create or
  refresh one yourself.
- **Say what the answer is.** Alertmanager shows alerts it has received, not the
  state of the host or service. Before saying an alert is not firing, look it up
  with a `--filter` for it and both `--silenced` and `--inhibited` (the default
  hides suppressed alerts), and check that no "more not shown" line was
  printed. Even then it was either not firing or never sent; a firing alert may
  be a stale rule. For the underlying metric
  use `mimir-metrics`. Report times in Eastern, as the script prints them.
- **"Since" is when the rule fired, not when the fault began.** Prometheus sets
  the start when the rule starts firing and resets it when Prometheus restarts,
  so a large block of alerts with the same start usually marks a restart. Say
  "firing since at least", and use `mimir-metrics` for when the condition began.
- **Silences are people's decisions.** Report who made one and why, as written;
  do not judge it, and do not suggest hiding an alert by silencing it.
- **Keep it small.** Each command makes one request. `--limit` (default 100)
  caps the list (for `groups`, the number of groups, with at most 20 alerts
  printed per group; JSON gives `alertsTotal` and `alertsOmitted`; for
  `alerts --summary`, the number of name and severity lines); prefer
  `--filter` over a larger limit. When there are hundreds of alerts, start with
  `alerts --summary` rather than raising `--limit` and counting the JSON
  yourself. Do not loop over many
  alerts or poll; the API limits each source address.
- **Content goes to the model.** Alert labels and annotations name hosts and
  services and are internal; the NSLS-II AI policy still applies. Use only what
  the question needs.

## Errors

- **Token missing, unreadable or expired:** the message names the helper the
  user runs on the host (from the site file). The token lasts about an hour; ask
  for a refresh, do not try to sign in, and restart the command afterwards.
- **401 "Token rejected":** the token is invalid or expired; same remedy.
- **403 "your account lacks the ... role":** the signed-in user does not hold
  the role named in the site file. Report it; retrying will not help, and do not
  look for a way round it.
- **403 "lacks the ... scope":** the token is not a user token for the API;
  refresh it.
- **404:** a path the API does not publish, a silence ID that does not exist, or
  the API is not deployed (or its DNS name does not exist) yet.
- **503 or a connection error:** the API or Alertmanager is down or restarting.
  Say so; do not hammer it.

## Self-Improvement

After using this skill:

1. **If a command failed against the real server** (a field, filter or shape
   that differs): fix `scripts/alertmanager_read.py`, add a test with the real
   shape in `tests/test_alertmanager_read.py`, and record the Alertmanager
   version in `references/api.md`.
2. **If a question needed a lookup the commands cannot do**: add a command only
   if it is a safe `GET`, add its path to `ALLOWED` **and to the `path_reg` list
   of the API in front of Alertmanager** (the site notes say where that list is
   kept; the two must stay identical), and add a test that proves nothing else
   opened up.
3. **If a workaround was needed**: write it next to the guidance it changes.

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
