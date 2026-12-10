# Tiled traces

What is particular to Tiled; [reading-traces.md](reading-traces.md) covers
what holds for every service.

Tiled's spans have `resource.service.name = "tiled"`, and
`resource.deployment.environment.name` tells its deployments apart (`tempo.py
values resource.deployment.environment.name` lists them; the site file says
since when each sends traces). The span names come from Tiled's own code. The
attributes use the **older** names (`http.method`, `http.target`,
`http.status_code`, `db.system`, `db.statement`); the newer ones
(`http.response.status_code`, `url.path`, ...) are not there.

One request produces one trace with this shape:

```text
tiled: GET /api/v1/metadata/{path:path}  120ms   <- the request (server span, FastAPI route template)
  tiled: tiled.app  110ms                        <- the handler, from auth to response body
    tiled: SELECT  0.4ms   db.system=postgresql peer.service=tiled_authn_prod     <- authentication
    tiled: tiled.access_control  8ms             <- access policy evaluation
      tiled: SELECT  3ms   db.system=postgresql peer.service=tiled_catalog_prod   <- catalog query
    tiled: tiled.read  30ms                      <- reading the data (files, SQL storage, ...)
    tiled: tiled.pack  15ms                      <- serialising the response
      tiled: tiled.tokenize  2ms                 <- hashing the payload for the ETag header
  tiled: GET /api/v1/metadata/{path:path} http send  20us   <- sending the response (ASGI)
```

## The spans

| Span | What it covers |
| --- | --- |
| request span (route template, kind SERVER) | The whole request as the server saw it. Its name is the method and the route template (`GET /api/v1/array/full/{path:path}`). Attributes: `http.method`, `http.target` (the full path), `http.status_code`, and `tiled.request_id` (the `X-Tiled-Request-ID` correlation ID, also in Tiled's log lines, in brackets). `http.route` is set on some requests only; use the span name for the route. |
| `<route> http receive`, `<route> http send` (kind INTERNAL) | The ASGI instrumentation's spans (see [reading-traces.md](reading-traces.md)); usually several `http send` spans per response: headers, then body. |
| `tiled.app` | Everything the application does for the request; the gap between it and the request span is middleware (CORS, compression, correlation ID). |
| `tiled.access_control` | Deciding what the principal may see. Slow here points at the access policy or its external service. One request can have several. |
| `tiled.read` | Fetching the data from the adapter: files on disk, the SQL storage database, remote stores. |
| `tiled.pack` | Serialising the result (Arrow, Parquet, JSON, msgpack, images). Slow here is a large or awkward payload. |
| `tiled.tokenize` | Hashing the payload to make the response's `ETag` header; inside `tiled.pack` for data, beside it for metadata. Slow here is a large payload, not a parsing problem. |
| `SELECT`, `INSERT`, `UPDATE`, `;`, ... (kind CLIENT) | Database queries, named by their first keyword (`;` is a statement whose recorded text is empty). `peer.service` names the database, with the deployment as a suffix: `tiled_catalog_<env>` (node metadata), `tiled_storage_<env>` (tabular data stored in SQL), `tiled_authn_<env>` (authentication: API keys, sessions, principals). `db.statement` has placeholders, never values. Run `tempo.py values span.peer.service '{ resource.service.name = "tiled" }'` for the names in use. |
| Redis spans (`HSET EXPIRE PUBLISH ...`, `INCRBY`, ...) | The streaming cache; `db.system=redis`, `peer.service=redis`. |
| `GET` / `POST` to another host (kind CLIENT) | Outbound HTTP, named by `peer.service`: the OIDC provider (its host, such as `login.microsoftonline.com`), webhook deliveries (`webhooks`, query strings stripped) or an external access-policy server. |

Health checks and metrics scrapes are excluded from tracing on purpose, so
their absence is not a gap. Tiled masks API keys, tokens, authentication
parameters in URLs and authorization and cookie headers before they are
stored, and database statements have placeholders: `REDACTED` is expected,
not missing data.

## Reading a Tiled tree

- The phase that took the time is the longest child of `tiled.app`:
  authentication (the `tiled_authn_*` queries at the start),
  `tiled.access_control`, `tiled.read` or `tiled.pack`.
- A failed request has the `ERROR` status on the phase that raised, on
  `tiled.app`, on the request span and on the first `http send` (four error
  spans for one failure); the exception attributes on the deepest one say
  what was raised.

## From an ID to the trace

- `X-Tiled-Trace-ID` (32 hex digits) is the trace ID: `tempo.py trace ID`
  (or `tempo.py tiled ID`).
- `X-Tiled-Request-ID` (16 hex digits, in brackets in Tiled's log lines, such
  as `[488bd5adf4209067]`) is recorded on the request span as
  `tiled.request_id`: `tempo.py tiled ID`, the same as
  `tempo.py find span.tiled.request_id ID`.
- The Python client's `HTTPStatusError` message names both IDs when the server
  traced the request ("correlation ID ... and traces for trace ID ...").

Before tracing is enabled for a Tiled deployment (the flag in its deployment
configuration), its responses carry only the request ID and no trace exists for
it; `tiled ID` then reports no trace in the range.

## Queries for Tiled

The general queries in [traceql.md](traceql.md) work with `SERVICE` set to
`tiled`. These use Tiled's own names:

```text
{ resource.service.name = "tiled" && kind = server && name = "GET /api/v1/array/full/{path:path}" }
{ resource.service.name = "tiled" && span.http.target =~ "/api/v1/array/.*" }
{ resource.service.name = "tiled" && name = "tiled.read" && duration > 500ms }
{ resource.service.name = "tiled" && resource.deployment.environment.name = "staging" }
{ resource.service.name = "tiled" } && { span.peer.service =~ "tiled_storage.*" }   # a request that also touched storage
{ span.peer.service = "webhooks" }                                                   # webhook deliveries
{ resource.service.name = "tiled" && name =~ "tiled\\..*" } | avg_over_time(duration) by (name)   # time per phase
```
