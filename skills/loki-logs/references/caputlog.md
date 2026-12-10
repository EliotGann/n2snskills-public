# EPICS caPutLog records in Loki

The EPICS caPutLog module sends every Channel Access put (a "caput") to a log
server. When those lines are stored in Loki, use this to answer "who changed PV
X, from where, and to what value". Run the commands with `scripts/loki.py`.

## The stream

Which Loki stream holds the records, the labels on it, when its entries start,
whether it also holds other lines, and which optional fields the IOCs write are
facts about the deployment, not about the caPutLog format, so they are not in
this skill. They are in the caPutLog part of the "Observability" section of
`../_site/nsls2.md`, relative to the skill directory. Read it before the first
query. If it is missing or names no stream, stop and tell the user the site data
is not deployed here; do not guess a selector. In the commands below `STREAM` is
the stream selector from that file.

The put logs can be read from two endpoints. `loki.py` with no `--target` uses
the main endpoint; `loki.py --target putlog` uses the put log endpoint, which
holds only the put logs, from the date the site file gives. Each needs its own
role (named in the site file). The selector, labels and every command below are
the same on both: put `--target putlog` before the command, for example
`$LOKI --target putlog range ...`. Use `putlog` when the user holds only the
put log role.

## Line format

```text
192.0.2.10:56348 Fri Oct 16 14:44:30 2026 16-Oct-26 14:44:20 CLIENT.example.org USER XX:Dev{Cav}Drv:Amp-SP new=0.17 old=0.166 min=0.167 max=0.17
```

| Part | Meaning |
| ---- | ------- |
| `192.0.2.10:56348` | IP and TCP port of the IOC as seen by the log server. The port changes on every reconnect, so group by IP only. The IOC's host name is not logged. |
| `Fri Oct 16 14:44:30 2026` | When the log server received the line. |
| `16-Oct-26 14:44:20` | When the put happened, in the IOC's local time. |
| client, user | The Channel Access client host and the account that made the put. |
| PV | The process variable that was written. |
| `new=` `old=` | The value after and before the put. String values are quoted. |
| `min=` `max=` `burst=` | Only on numeric puts that were merged because several arrived for the same PV within the burst window (5 seconds by default). `new` is the last value. `burst=N`, the number of puts merged, is part of the documented format and is written by newer caPutLog releases only, so it is optional below. |

Sources: caPutLog
[documentation](https://github.com/epics-modules/caPutLog/blob/master/docs/index.rst)
and `iocLogServer.c` in EPICS Base. A JSON log format also exists in caPutLog;
the plain text format above is the one this reference covers, and the site file
says which one the deployment stores.

The `new` and `old` captures first try a complete quoted string, with `\"`
escapes, and only then fall back to unquoted text up to the next field. This
matters for a string value that itself contains `old=` or `min=... max=...`
after a space: without the quoted case, `new="mode old=standby"` would be cut at
the inner `old=`, and an `old` value that contains `min=1 max=2` would be
reported as burst metadata. The trailing `burst=` is optional so that lines
from an IOC that logs it still parse: without it, `old` would swallow
`min=... max=... burst=N` and `min` and `max` would stay empty.

## Set up the pieces

The `regexp` stage turns the line into labels: `ioc_ip`, `ioc_port`, `put_time`,
`client`, `user`, `pv`, `new`, `old`, `min`, `max`, `burst`.

```bash
LOKI=skills/loki-logs/scripts/loki.py
STREAM='SELECTOR'   # the caPutLog stream selector from ../_site/nsls2.md, as '{label="value", ...}'
SEL="$STREAM |= \" new=\" |= \" old=\""
PARSE='| regexp `^(?P<ioc_ip>[^:\s]+):(?P<ioc_port>\d+) \w{3} \w{3} +\d+ \S+ \d{4} (?P<put_time>\S+ \S+) (?P<client>\S+) (?P<user>\S+) (?P<pv>\S+) new=(?P<new>"(?:[^"\\]|\\.)*"|.*?) old=(?P<old>"(?:[^"\\]|\\.)*"|.*?)(?: min=(?P<min>\S+) max=(?P<max>\S+)(?: burst=(?P<burst>\d+))?)?$`'
FMT='| line_format "{{.put_time}} {{.user}}@{{.client}} {{.pv}} {{.old}} -> {{.new}}"'
START=$(date -u -d '-24 hours' +%FT%TZ); END=$(date -u +%FT%TZ)
```

`SEL` also requires the text `new=` and `old=`, each preceded by a space, which
leaves out any line in the stream that is not a put record. Put cheap text filters
(`|= "..."`) before `$PARSE` so Loki skips lines early.
Keep the window small: a single query returns at most 10000 entries.

## Who changed a PV

```bash
# One PV: cheap text filter first for speed, then an exact pv match after parsing
# (the text filter alone also matches longer PV names and string values that
# merely contain the name)
$LOKI range "$SEL |= \"XX:Dev{Cav}Drv:Amp-SP\" $PARSE | pv=\"XX:Dev{Cav}Drv:Amp-SP\" $FMT" "$START" "$END" 100 \
  | jq -r '[.data.result[].values[]] | sort_by(.[0]) | .[][1]'

# Several PVs by pattern
$LOKI range "$SEL $PARSE | pv=~\"XX:Dev.*\" $FMT" "$START" "$END" 100
```

Results arrive grouped by stream, so sort by the entry timestamp as shown to get
time order.

## By user, client host or IOC

```bash
$LOKI range "$SEL $PARSE | user=\"USER\" $FMT" "$START" "$END" 100
$LOKI range "$SEL $PARSE | client=\"CLIENT.example.org\" $FMT" "$START" "$END" 100
$LOKI range "$SEL $PARSE | ioc_ip=\"192.0.2.10\" $FMT" "$START" "$END" 100
```

## Counts

```bash
$LOKI query "topk(10, sum by (user)   (count_over_time($SEL $PARSE [24h])))"
$LOKI query "topk(10, sum by (client) (count_over_time($SEL $PARSE [24h])))"
$LOKI query "topk(10, sum by (ioc_ip) (count_over_time($SEL $PARSE [24h])))"
$LOKI query "topk(10, sum by (pv)     (count_over_time($SEL $PARSE [24h])))"
```

Counts are of log lines. A burst that was merged by caPutLog counts as one.

## Bursts and volume

```bash
# Merged puts: show the range of values reached
$LOKI range "$SEL $PARSE | min!=\"\" | line_format \"{{.pv}} {{.old}} -> {{.new}} (min {{.min}} max {{.max}} burst {{.burst}})\"" "$START" "$END" 50

# Log volume per period; this endpoint takes a plain stream selector only
$LOKI volume-range "$STREAM" "$START" "$END"
```

## Telling changes from noise

A busy window can hold thousands of puts, and most of them are not decisions.
These filters go after `$PARSE`; they were checked against live data.

```bash
# LogQL cannot compare two labels, so compute one. A put counts as unchanged only
# if old equals new and, for a merged put (which has min and max), the value never
# left that value: old=0 new=0 min=0 max=1 is a pulse and counts as changed
SAME='| label_format same=`{{ if and (eq .old .new) (or (eq .min "") (and (eq .min .old) (eq .max .old))) }}1{{ else }}0{{ end }}`'
$LOKI query "sum(count_over_time($SEL $PARSE $SAME | same=\"0\" [24h]))"   # changed
$LOKI query "sum(count_over_time($SEL $PARSE $SAME | same=\"1\" [24h]))"   # unchanged

# Leave out momentary commands: writing 1 to a command PV is normal even when it holds 1
NOCMD='| pv!~".*(Cmd|TurnOn|TurnOff|Reset|Rst[A-Za-z:]*)(\\.[A-Z]+)?$"'
$LOKI query "sum(count_over_time($SEL $PARSE $NOCMD [24h]))"

# One PV written again and again by one account is probably an automatic process
$LOKI query "topk(10, sum by (user, pv) (count_over_time($SEL $PARSE [24h])))"

# Distinct PVs one account wrote in the minute up to TIME. Hundreds in one minute
# is a script, a configuration load or a snapshot restore, not a person
$LOKI query "count by (user) (sum by (user, pv) (count_over_time($SEL $PARSE [1m])))" TIME
```

Group PV names by pattern (cell numbers and other digits replaced) outside
LogQL, for example with the names from a `range` query.

## Why did it change?

The put log says what was written, not why. A reset, restore or re-enable after
a beam loss is recovery, not the cause, and an account name is not an intention.
Do not infer a cause from the puts. Look for a logbook entry that states one
(the `olog-legacy` skill) and check what the beam did (the `archiver-appliance`
skill). Loki timestamps and the Olog are UTC; the IOC's `put_time` is local.

## Pitfalls

- Use RFC3339 times as above. An integer in seconds is read as nanoseconds and
  returns nothing.
- A PV name in a `|= "..."` line filter is matched as text, so `Amp-SP` also
  matches longer names and lines whose string values contain it. Always add
  `| pv="..."` after `$PARSE` for an exact match.
- Put times are IOC local time, so they can differ from UTC. Use the Loki
  timestamp (`.values[][0]`) for ordering.
- No rows can mean nothing was written, or that the IOC does not send caPutLog.
  Compare with another IOC before concluding.
