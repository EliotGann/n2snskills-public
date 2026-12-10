# Reading a trace (any service)

What holds for every traced service. A service's own reference (such as
[tiled.md](tiled.md)) adds its span names, attributes and IDs.

## What a trace is made of

A trace is one request, or one piece of work, across every traced service it
touched. It is a tree of spans. Each span has:

- a **name**: for a server span, usually the method and the route template
  (`GET /api/v1/metadata/{path:path}`); for a database span, the operation
  (`SELECT`); for code a service instruments itself, a name the service chose;
- a **kind**: `server` (a request this service received), `client` (a call
  this service made to a database, a cache or another service), `internal`
  (work inside the service), or `producer` and `consumer` (sending or taking a
  message from a queue);
- a **status**: `unset`, `ok` or `error`, with a message for an error, and an
  `exception` event (type, message, stack trace) when the code recorded one;
- **attributes** (`span.` in TraceQL) for this span, and **resource
  attributes** (`resource.`) for the process that sent it: `service.name`,
  `deployment.environment.name`, `host.name`, `service.instance.id`.

## Traces across services

A service passes the trace on to the services it calls in the W3C
`traceparent` header (`00-<32-digit trace ID>-<16-digit span ID>-<flags>`).
When the called service is traced too, its server span appears in the same
trace, under the caller's client span, and the summary header lists both
services. Two things follow from this:

- A client span with no server span under it means the called service is not
  traced, or did not take the header. The time of that call is still correct;
  what happened inside the called service is not in the trace.
- Each service measures time on its own host. Small clock differences can make
  a child seem to start before its parent or end after it. Compare durations
  within one service, not offsets between services.

Spans of one trace can come from different hosts and arrive at different
times, so the newest minutes of a trace can be incomplete.

## Attribute names

Instrumentation libraries name attributes after the OpenTelemetry semantic
conventions. Older libraries use the old names and newer ones the new names,
so two services, or one service before and after an upgrade, can differ:

| What | Older name | Newer name |
| --- | --- | --- |
| HTTP method | `http.method` | `http.request.method` |
| Path (server) | `http.target` (path and query) | `url.path` (and `url.query`) |
| Status code | `http.status_code` | `http.response.status_code` |
| Full URL (client) | `http.url` | `url.full` |
| Database system | `db.system` | `db.system.name` |
| Database statement | `db.statement` | `db.query.text` |
| Database name | `db.name` | `db.namespace` |
| Remote host | `net.peer.name` | `server.address` |

`http.route` (the route template) is the same in both. Before filtering on an
attribute, check that the service sends it:

1. `tempo.py tags span` lists the span attribute names seen in the range
   across every service (Tempo's tag filter by query is not reliable, so it
   is not offered).
2. `tempo.py values span.NAME '{ resource.service.name = "SERVICE" }'` lists
   the values one service sends for one attribute; an empty list means that
   service does not send it.
3. `tempo.py trace ID` on one trace of the service shows which attributes its
   spans carry (`--output json` shows all of them).

`peer.service` names the other side of a client span (a database, a cache or
another service). Tempo builds the service graph from it, so its values are
also the node names of the service graph metrics in Mimir.

## Frameworks that add their own spans

- **Python ASGI servers** (FastAPI, Starlette and others under the
  OpenTelemetry ASGI instrumentation) add internal spans named
  `<route> http receive` and `<route> http send` under each server span, for
  reading the request and sending the response. The first `http send` also
  carries the HTTP status code, and is an error when the response is a 5xx.
  Match the status code with `kind = server` so that each request counts once.
- **Database and cache clients** (SQLAlchemy, asyncpg, psycopg, redis) add a
  client span per statement or command, named by the operation.
- **HTTP clients** (httpx, requests, aiohttp) add a client span per outgoing
  request.

## Errors

- The span that raised has the `ERROR` status and usually an `exception`
  event. The exception passes up through its parents, which are marked as
  errors too; the deepest error span is where it started.
- **Server spans** are errors for a 5xx response only; a 4xx (not found, not
  permitted, bad request) leaves the status unset. **Client spans** are
  errors for a 4xx as well, because the call did not succeed for the caller.

## Turning a tree into an answer

1. Under the server span, find the child that took the most time. Its name
   says which phase or call; its own children say what inside it took the
   time (one slow query, many fast ones, a slow call to another service).
2. Look for many short, similar client spans (for example dozens of `SELECT`).
   That is the N+1 pattern: a question for the code or the query, not a sign
   that the database is down.
3. Gaps where no child span runs are time inside the service that is not
   instrumented (computation, waiting for a lock or a thread, middleware). Say
   that the trace does not show what happened then; the service's logs
   (`loki-logs`) or host metrics (`mimir-metrics`) for the same time may.

## A service with no reference yet

When a newly traced service has no file here:

1. `tempo.py values name '{ resource.service.name = "SERVICE" }'` lists its
   span names, and `values resource.deployment.environment.name` with the
   same query its environments.
2. Read two or three of its traces (a fast one, a slow one, a failed one) to
   learn its tree, which attribute names it uses, and whether it records a
   correlation ID of its own (a `*.request_id` attribute, which the summary
   shows) that `tempo.py find` can look up.
3. Propose a `references/<service>.md` like [tiled.md](tiled.md) (see the
   skill's Self-Improvement section).
