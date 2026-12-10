# Alertmanager API notes

What `scripts/alertmanager_read.py` calls, the fields it uses and what it
leaves out. Source: the OpenAPI file of Alertmanager v0.34.1
(`api/v2/openapi.yaml`, the version in the NSLS-II Ansible repository when this
was written). Check a new Alertmanager release against it before relying on a
field.

## Paths (all `GET`)

| Command | Path | Parameters the script sends |
| --- | --- | --- |
| `health` | `/-/healthy` | none; answers the text `OK` |
| `alerts` | `/api/v2/alerts` | `active=true`, `silenced`, `inhibited` (false unless `--silenced` or `--inhibited`), `receiver`, `filter` (repeated) |
| `alerts --summary` | `/api/v2/alerts` | the same as `alerts`; the counting by `alertname` and `severity` is done by the script |
| `groups` | `/api/v2/alerts/groups` | the same as `alerts` |
| `silences` | `/api/v2/silences` | `active`, `pending`, `expired` (true or false, from `--state`), `filter` (repeated) |
| `silence ID` | `/api/v2/silence/<uuid>` | none |
| `receivers` | `/api/v2/receivers` | none |

The script's `ALLOWED` list and the `path_reg` list of the gateway's access rule
for this skill (named in the site notes) are the same list. Change both
together:

```text
^/-/healthy$
^/api/v2/alerts$
^/api/v2/alerts/groups$
^/api/v2/silences$
^/api/v2/silence/[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$
^/api/v2/receivers$
```

Not published, on purpose:

- `POST /api/v2/alerts` (create alerts), `POST /api/v2/silences` (create or
  update a silence) and `DELETE /api/v2/silence/<id>` (expire one): the API is
  `GET` only.
- `/api/v2/status`: it returns the running configuration (`config.original`,
  with the receivers) as well as the cluster and version. Take the cluster and
  version from Mimir (`alertmanager_build_info`, `alertmanager_cluster_members`)
  instead.
- `/-/reload`, `/-/ready` and the other management paths.

## Filters

`--filter` is Alertmanager's matcher syntax, one matcher per option, all of
which must match: `alertname="X"`, `severity!="info"`, `instance=~"ls[0-9]+.*"`,
`job!~"test.*"`. The script accepts a label name, one of `=`, `!=`, `=~`, `!~`,
and up to 200 printable characters; at most ten filters are sent. `--receiver`
is a regular expression that Alertmanager matches against the **whole**
receiver name (checked 2026-11-14: `im` matched nothing, `im-.*` matched 106
alerts). An empty answer prints a note saying so, and that silenced and
inhibited alerts were left out unless both options were given.

On `/api/v2/silences` the same `filter` means something else
(`CheckSilenceMatchesFilterLabels` in `api/v2/api.go`): a silence is returned
only if, for every filter matcher, it holds a matcher with the **same name,
operator and value text**. It does not test whether the silence would cover an
alert with those labels. Checked 2026-11-14: the silence
`instance=~"web\\d.example.org"` is not found by
`instance="web1.example.org"` nor by `instance=~"web.*"`, only by
`instance=~"web\\d.example.org"` (the value as the script prints it) or by
another matcher of the same silence such as
`alertname="WindowsServerDiskSpaceUsage"`. To find out whether an alert is
silenced, ask Alertmanager about the alert:
`alerts --silenced --inhibited --filter ...` and read `silenced by`. Both
options are needed: `alertFilter` drops an alert that is inhibited unless
`inhibited=true`, even when it is also silenced.

On `/api/v2/alerts`, `silenced=true` shows silenced **and** unsilenced alerts
(the same for `inhibited`); `false` excludes them. So the default (both false)
is "firing and not suppressed", and `--silenced --inhibited` is "everything".

## Fields used

Alert (`gettableAlert`): `labels` (`alertname`, `severity`, `instance`, and the
rest), `annotations` (`summary`, `description`), `startsAt`, `endsAt`,
`updatedAt`, `fingerprint`, `receivers[].name`, and
`status` = `{state: unprocessed|active|suppressed, silencedBy[], inhibitedBy[],
mutedBy[]}`.

Group (`alertGroup`): `labels`, `routeLabels`, `receiver.name`, `alerts[]`.

Silence (`gettableSilence`): `id`, `status.state` (`active`, `pending`,
`expired`), `startsAt`, `endsAt`, `updatedAt`, `createdBy`, `comment`,
`matchers[]` = `{name, value, isRegex, isEqual}`.

Receiver: `{name}`.

Times are RFC 3339 in UTC; the script prints them in US Eastern with the zone.
An alert's `startsAt` is set by the sender. Prometheus sends `FiredAt`
(`SendAlerts` in `rules/manager.go`): when the rule started firing in that
Prometheus process, after its `for` period, not when the condition began.
`FiredAt` is not restored when Prometheus restarts (`RestoreForState` restores
only `ActiveAt`), so after a restart every alert that is still firing gets a new
start. Many alerts with one start time (on 2026-11-14, hundreds at 06:31 to
06:35 EDT on 2026-10-20) therefore point to a Prometheus restart, not to when
the faults began; for that, look at the metric in Mimir. `endsAt` of a firing
alert is the time Alertmanager will treat it as resolved if it stops hearing
about it, not a prediction.

## Errors

- A bad matcher or parameter is a `400` with a plain-text message; the script
  prints it.
- A silence that does not exist is a `404` with an **empty body** (checked on
  v0.34.1); the script says there is no such silence. Alertmanager forgets
  expired silences after its retention period (`--data.retention`, 120 hours
  by default). Any other `404` that is not JSON is the balancer's page (an
  HTML page): the path is not published, or the API is not deployed.
- `401` and `403` come from the balancer (token, scope, role), not from
  Alertmanager, which has no sign-in of its own.

## Checked

Written against the OpenAPI file above, then run against the live NSLS-II
Alertmanager (v0.34.1) on 2026-11-14, directly from a host on that server's
address list (a temporary testing option, removed before merging):

- `/-/healthy` answers `OK`. `alerts` returns a JSON list (927 alerts at the
  time); `--filter` with `=` and `=~`, `--receiver` and `--limit` work, and the
  truncation line is printed.
- Alerts can share an alert name and instance and differ only by a label such
  as `device`, `mountpoint`, `job` (one blackbox probe target scraped by
  several jobs) or the vCenter `host_name`: 91 alerts in 24 such sets on
  2026-11-14. The text output of `alerts` and `groups` adds the labels that
  differ after the instance, for example `192.0.2.10 (job=...)`; `--labels`
  shows every label.
- With `--silenced` or `--inhibited`, `alerts --summary` counts suppressed
  alerts on each line apart (`(1 suppressed)`, and `suppressed` in JSON). None
  were suppressed on 2026-11-14, so that part is checked only by the tests.
- `alerts --summary` folds about 900 alerts into 35 lines (one per alert name
  and severity), with `--filter` and `--limit` applied as for `alerts`.
- `groups` returns one group per receiver and label set; with the PagerDuty
  route's `group_by: ['...']` there are more groups than alerts.
- `silences` returns matchers with `isRegex` and `isEqual`; regex matchers print
  as `=~`. No expired silences were kept (retention).
- Matcher values hold spaces and commas (`job="node exporter example"`),
  so the script prints them as Alertmanager does: in double quotes, with `\`,
  `"` and line breaks escaped, and a label name that is not a plain identifier
  quoted too. Unquoted, one value could read as several matchers.
- `silence <id>` returns one object; an unknown ID is a `404` with an empty
  body.
- `receivers` returns a list of `{name}` objects.

Not yet checked: the gateway's token route and its `404`/`403` bodies.
