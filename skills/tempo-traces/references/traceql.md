# TraceQL for the search, values and metrics commands

TraceQL selects spans with `{ ... }` conditions. A trace matches when at least
one of its spans does (or, with `&&` between braces, when different spans do).
The full language is in the
[TraceQL documentation](https://grafana.com/docs/tempo/latest/traceql/); these
are the forms that answer most questions here. `SERVICE` stands for a value of
`resource.service.name`; a service's reference (such as [tiled.md](tiled.md))
adds queries that use its own span and attribute names.

## Attribute scopes

| Prefix | Where the attribute lives | Examples |
| --- | --- | --- |
| `resource.` | The process that sent the span | `resource.service.name`, `resource.deployment.environment.name`, `resource.host.name` |
| `span.` | One span's attributes | `span.http.status_code`, `span.http.route`, `span.db.system`, `span.peer.service` |
| none (intrinsics) | Properties every span has | `name`, `status` (`ok`, `error`, `unset`), `duration`, `kind` (`server`, `client`, `internal`, `producer`, `consumer`) |
| `trace:` | The trace as a whole | `trace:duration`, `trace:rootName`, `trace:rootService` |

Services spell some attributes differently (see
[reading-traces.md](reading-traces.md)). `tempo.py tags [SCOPE]` lists names
in scope groups without the prefix (`service.name` under `resource`);
`tempo.py values TAG [QUERY]` takes the name with its prefix
(`span.http.status_code`) or an intrinsic (`name`). A value list says nothing
about how often a value occurs; use `metrics` with
`count_over_time() by (...)` for that.

## Searching

```text
{ resource.service.name = "SERVICE" && kind = server }
{ resource.service.name = "SERVICE" && kind = server && status = error }
{ resource.service.name = "SERVICE" && kind = server && span.http.status_code >= 500 }
{ resource.service.name = "SERVICE" && kind = server && duration > 2s }
{ resource.service.name = "SERVICE" && kind = server && name = "GET /ROUTE" }  # one route (the server span's name)
{ resource.service.name = "SERVICE" && span.http.target =~ "/PATH/.*" }
{ resource.service.name = "SERVICE" && resource.deployment.environment.name = "ENV" }
{ span.db.system = "postgresql" && duration > 200ms }
{ kind = client && status = error }                                  # failed calls to databases or other services
{ resource.service.name = "SERVICE" } && { span.peer.service = "PEER" }   # a request that also called PEER
{ trace:rootService = "SERVICE" } && { resource.service.name != "SERVICE" }   # requests that reached another traced service
```

Strings are double-quoted; durations take `ns`, `ms`, `s`, `m`, `h`; `=~`
is a regular expression anchored to the whole value (`"/api/v1"` matches only
that exact path; add `.*`).

The examples use the older `span.http.status_code` and `span.http.target`; use
the names the service sends (`span.http.response.status_code`, `span.url.path`
in the newer spelling). Add `kind = server` when matching the HTTP status code
or counting requests:
a framework can repeat the status code on other spans of the same request (see
[reading-traces.md](reading-traces.md)). For the route, the server span's
`name` (method and route template) is more dependable than `span.http.route`,
which not every framework sets on every request.

`with (most_recent=true)` after the query makes a search return the newest
matching traces instead of the first ones found.
`| select(span.http.status_code, span.http.target, name)` after the braces
adds those attributes to each matching span in the search output, which
otherwise shows only durations and the attributes the conditions used.

`tempo.py find span.NAME VALUE` runs `{ span.NAME = "VALUE" }` and prints the
trace it finds. It compares strings; for a number, use `search` with
`{ span.NAME = 42 }`.

## Metrics from spans

`tempo.py metrics QUERY [START] [END] [STEP]` runs a TraceQL metrics query:
a span selection followed by an aggregate. Without STEP it returns one value
for the whole range; with STEP (`30s`, `5m`, `1h`) a series per STEP.

```text
{ resource.service.name = "SERVICE" && kind = server } | rate()
{ resource.service.name = "SERVICE" && kind = server } | rate() by (span.http.status_code)
{ resource.service.name = "SERVICE" && kind = server } | count_over_time() by (span.http.status_code, status)
{ resource.service.name = "SERVICE" && kind = server && status = error } | count_over_time()
{ resource.service.name = "SERVICE" && kind = server } | quantile_over_time(duration, .5, .95, .99)
{ resource.service.name = "SERVICE" && kind = server } | histogram_over_time(duration)
{ kind = server } | rate() by (resource.service.name)
{ span.db.system = "postgresql" } | avg_over_time(duration) by (span.peer.service)
```

`rate()` is per second, `count_over_time()` a count, the quantiles return one
series per quantile with a `p` label, and durations come back in seconds
(`0.36` is 360 ms). A series grouped by an attribute that a span lacks has the
value `nil` (a single `nil` series usually means a wrong attribute name).
For dashboards and ranges over 3 hours use the precomputed span metrics in Mimir
(`traces_spanmetrics_calls_total`, `traces_spanmetrics_latency_bucket`,
`traces_service_graph_request_total`, labelled with `service`, `span_name`,
`span_kind`, `status_code`, `deployment_environment_name` and
`source="tempo"`) through the `mimir-metrics` skill. They cover every traced
service. Their `status_code` is the span status (`STATUS_CODE_UNSET`,
`STATUS_CODE_ERROR`), not the HTTP status code, which the span metrics do not
carry: on `span_kind="SPAN_KIND_SERVER"`, `STATUS_CODE_ERROR` counts 5xx
responses (and other failures), and 4xx responses are not counted as errors.
