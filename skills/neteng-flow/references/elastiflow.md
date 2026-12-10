# Reading NSLS-II flow data

The flow records are ElastiFlow documents in the network engineering
Elasticsearch. The helper searches one flow stream at a time and returns sums of
`network.bytes` as aggregations.

## Site-dependent values

Stream names, exporter names, address groups and what each vantage sees differ
between sites, so they are not fixed in this skill. They are in the "Network
flow" part of the "Observability" section of `../_site/nsls2.md`, relative to
the skill directory. Read it before choosing a vantage or a group. If it is
missing, stop and tell the user the site data is not deployed here.

| Name | Meaning |
| --- | --- |
| `VANTAGE` | a vantage point: one flow stream and a list of exporters, with its sampling. Run `flow.py vantages`. |
| group | a named set of address ranges. Run `flow.py groups`. |
| `internal` | the union of the groups the site lists as internal. It excludes the NAT pool. |

## What the helper can do

```bash
flow.py top --vantage VANTAGE --by FIELD [filters] [--window W] [--top N]
flow.py bandwidth --vantage VANTAGE [filters] [--window W] [--by-exporter] [--points]
```

`FIELD` is one of `source`, `destination`, `src-as`, `dst-as`, `port`,
`protocol`, `exporter`. Filters take a group name: `--src`, `--dst`, `--any`
(either end), `--not-src`, `--not-dst`, and `--exclude-src` for single
addresses. Each can be repeated up to four times and the filters are combined
with AND. `--exclude-src` also accumulates: each use adds addresses, up to 256
in all. `bandwidth` reports megabits per second per time bucket as a peak and a
mean. The mean is the total bytes over the whole window, so quiet time before
the first and after the last matching record counts, and a short burst does not
look sustained. The window is read as a decimal number (`08h` is 8 hours) and
shown as checked, so `030h` is refused.

A `top` window ends at the current time, so records stamped in the future are
not counted. A `bandwidth` window is made of whole buckets (1, 5 or 15 minutes
for windows up to 1 h, 6 h and 24 h) and ends at the last complete one, so no
bucket is partly covered and every rate is exact. `covers_utc` in the result
gives the real start and end; it can be a few minutes shorter than the window
asked for, and the mean divides by that real duration. A site group with no
ranges, or a missing or malformed site value, stops the run instead of giving
an empty group. Exporters are matched by their exact name from the site data
(or that name followed by a dot, the same host as a full domain name), never by
a plain prefix. `top` reports `total_gb` exactly but its ranked rows and shares
are estimates, because each shard ranks its own top keys; the output says so.
`bandwidth --by-exporter` gives one exact series for each exporter that the
site data lists for the vantage (at most 10), counted with a filter per
exporter, so a shard cannot leave records out of its rates.

## Choosing a question and a vantage

| Question | Filters | Vantage |
| --- | --- | --- |
| What leaves NSLS-II for the Internet, before NAT? | `--src internal --not-dst internal` | one that shows internal addresses |
| The same traffic after NAT | `--src nat --not-dst internal` | one that shows the translated pool |
| Traffic between two NSLS-II groups | `--src A --dst B` | one that sees both ends |
| What reaches a group from outside? | `--dst G --not-src internal` | the vantage nearest the edge |

Run the same question on a second vantage only to compare, never to add.

## Things that look odd and are not

- **Overlapping groups.** Some ranges belong to more than one group on purpose.
  A flow can match several groups, and a query uses only the groups it names. Do
  not add group totals together.
- **One-way exporters.** An exporter may send records only for traffic entering
  one interface, so the other direction is missing. Check another vantage before
  saying there is no return traffic.
- **Address labels.** The enrichment fields that name a subnet are set on one
  end only in this data, so the helper matches on address ranges, not on those
  labels.
- **Several AS values on one record.** The source and destination AS labels can
  hold more than one network when several originate the same prefix, so a flow
  counts toward each of them. In an AS ranking the shares can total more than
  100 percent and the gigabytes do not add up to the total. Read each row as
  "traffic involving this AS", not as a share of a whole.
- **Port names.** `port` is the server port as ElastiFlow names it, for example
  a service name with the protocol. A number without a name means no name is
  known.
- **Sampling.** A sampled vantage can show zero for small flows. Widen the
  window before concluding that a flow does not exist.

## What not to conclude

- Do not name an internal host from a pool address.
- Do not call a figure the total traffic of a group: it is the traffic seen at
  that vantage.
- Do not use flow data to say what a connection carries. It records addresses,
  ports and counts.
