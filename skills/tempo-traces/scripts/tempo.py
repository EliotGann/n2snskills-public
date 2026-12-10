#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only Tempo helper: GET requests to a fixed list of Tempo query API paths.

The site file, the token and the HTTP requests come from the shared library in skills/_lib (see its docstring for
what it guarantees). This script adds the Tempo part: the approved paths, the commands that use them, and a compact
rendering of a trace and of search results, so that an agent does not have to read raw OTLP JSON.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

URL_KEY, ROLE_KEY = "TEMPO_URL", "TEMPO_ROLE"
TRACE_ID_RE = re.compile(r"[0-9a-fA-F]{1,32}")
TAG_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.:/-]*")
# The only paths a request may use, and the only ones the ingress publishes (/api/status/buildinfo is not: it
# answers 404); {traceID} and {tag} are checked against the patterns above.
ALLOWED = [
    re.compile(p)
    for p in (
        r"/api/echo",
        r"/api/search",
        r"/api/v2/search/tags",
        r"/api/v2/search/tag/[A-Za-z0-9_.:/-]+/values",
        r"/api/v2/traces/[0-9a-fA-F]{1,32}",
        r"/api/metrics/query",
        r"/api/metrics/query_range",
    )
]
DEFAULT_LIMIT = 20
DEFAULT_RANGE = "now-1h"
# `find` (and `tiled` with a request ID) searches this far back by default: an ID usually comes from an older log
# line or alert, and Tempo refuses a search longer than 168 hours (its default max_duration).
FIND_RANGE = "now-7d"
# A W3C trace context header value (`traceparent`): version, trace ID, parent span ID, flags.
TRACEPARENT_RE = re.compile(r"[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}")
# An attribute for `find`: scoped, as TraceQL needs it to compare one attribute, and only the characters TraceQL
# takes in an unquoted attribute name.
FIND_ATTRIBUTE_RE = re.compile(r"(span|resource)\.[A-Za-z_][A-Za-z0-9_.:-]*")
# Span attributes shown in a summary when present, in this order, in either spelling of the OpenTelemetry semantic
# conventions (services differ): what the span did, whom it called, and how it failed. Attributes that can hold
# credentials (full URLs with their query strings, headers) are left out on purpose.
SHOWN_ATTRIBUTES = (
    "http.request.method",
    "http.method",
    "url.path",
    "http.target",
    "http.response.status_code",
    "http.status_code",
    "rpc.system",
    "rpc.service",
    "rpc.method",
    "rpc.grpc.status_code",
    "messaging.system",
    "messaging.operation",
    "messaging.destination.name",
    "db.system.name",
    "db.system",
    "db.namespace",
    "db.name",
    "db.query.text",
    "db.statement",
    "peer.service",
    "server.address",
    "error.type",
    "exception.type",
    "exception.message",
)
# Also shown: a service's own correlation ID, which links a trace to its logs (Tiled's `tiled.request_id`), and a
# request ID that a client sent in a header (`http.request.header.request_id`); no other header is shown.
REQUEST_ID_KEY_RE = re.compile(r"(?:[A-Za-z0-9_]+\.)*(?:request_id|correlation_id)")

USAGE = """\
Usage: tempo.py COMMAND [arguments] [--output json]
  search QUERY [START] [END] [LIMIT]   TraceQL search; START/END default to now-1h and now (at most 7 days)
  trace TRACE_ID [START] [END]         one trace as a span tree (START/END narrow the blocks searched);
                                       TRACE_ID may also be a W3C traceparent header value
  find ATTRIBUTE VALUE [START] [END]   the trace with a span whose ATTRIBUTE (span.x or resource.x) is the string
                                       VALUE, such as a service's request ID; START/END default to now-7d and now
  tags [SCOPE] [START] [END]           tag names (SCOPE: resource, span, intrinsic, event, link, instrumentation)
  values TAG [QUERY] [START] [END]     values of a tag, optionally only where QUERY matches
  metrics QUERY [START] [END] [STEP]   TraceQL metrics (at most 3 hours); with STEP a range, otherwise one value
  tiled ID [START] [END]               Tiled's shortcut: an X-Tiled-Trace-ID is fetched like `trace`, an
                                       X-Tiled-Request-ID is found like `find span.tiled.request_id ID`
  echo                                 the query API's health
Times: RFC 3339, now, now-2h (s, m, h, d), integer nanoseconds or float Unix seconds.
`--output json` prints Tempo's answer unchanged (search, trace, find, tiled, metrics); the summary is the default.
"""


def usage_error(message: str = "") -> lib.Exit:
    return lib.Exit(2, f"{message}\n{USAGE}".strip() if message else USAGE.rstrip())


def seconds(text: str, now_ns: int) -> str:
    """A time argument as the integer Unix seconds Tempo expects."""
    return str(lib.parse_time(text, now_ns) // 10**9)


def time_range(
    args: list[str], now_ns: int, start_index: int, default_start: str = DEFAULT_RANGE
) -> list[tuple[str, str]]:
    """start and end parameters from the optional arguments at start_index, with the defaults."""
    start = (
        args[start_index]
        if len(args) > start_index and args[start_index]
        else default_start
    )
    end = (
        args[start_index + 1]
        if len(args) > start_index + 1 and args[start_index + 1]
        else "now"
    )
    start_s, end_s = seconds(start, now_ns), seconds(end, now_ns)
    if int(start_s) >= int(end_s):
        lib.die("start must be before end", 2)
    return [("start", start_s), ("end", end_s)]


def full_trace_id(text: str) -> str:
    """A trace ID as the 32 digits that services (W3C trace context, Tiled's X-Tiled-Trace-ID) and Grafana show.
    Tempo's search answer drops leading zeros (`1bb2...` for `01bb2...`); Tempo accepts both forms, but people
    compare and copy them."""
    return text.lower().zfill(32)


def trace_id(text: str) -> str:
    """A trace ID from what a user has: the hexadecimal ID, or a W3C `traceparent` value that contains it."""
    parent = TRACEPARENT_RE.fullmatch(text.strip().lower())
    if parent:
        return parent.group(1)
    if not TRACE_ID_RE.fullmatch(text):
        lib.die(
            f"invalid trace ID (hexadecimal, up to 32 digits, or a traceparent value): {text}",
            2,
        )
    return full_trace_id(text)


def traceql_string(text: str) -> str:
    """A value as a TraceQL string literal: double-quoted, with backslashes and quotes escaped."""
    if not text or len(text) > 512 or not text.isprintable():
        lib.die("the value must be 1 to 512 printable characters", 2)
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def tag_name(text: str) -> str:
    """A tag name that is safe inside a URL path: the allowed characters, and no `.` or `..` path segment, which an
    ingress that normalises dot segments could turn into another path."""
    if not TAG_RE.fullmatch(text) or any(
        part in (".", "..") for part in text.split("/")
    ):
        lib.die(f"invalid tag name: {text}", 2)
    return text


# --- Rendering -------------------------------------------------------------------------------------------------
def attribute_value(value: dict[str, Any]) -> Any:
    """The plain value of an OTLP AnyValue."""
    for key in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if key in value:
            return value[key]
    if "arrayValue" in value:
        return [attribute_value(v) for v in value["arrayValue"].get("values", [])]
    return value


def one_line(value: Any) -> str:
    """An attribute value on one line: a database statement often spans several, which would break the tree. An
    array (such as a request header, which OpenTelemetry records as a list) is joined with commas."""
    if isinstance(value, list):
        value = ",".join(str(item) for item in value)
    return " ".join(str(value).split())


def attributes(items: list[dict[str, Any]] | None) -> dict[str, Any]:
    return {
        item["key"]: attribute_value(item.get("value", {}))
        for item in items or []
        if "key" in item
    }


def span_rows(trace: dict[str, Any]) -> list[dict[str, Any]]:
    """Every span of an OTLP trace as a flat row with its service name and resolved attributes."""
    rows = []
    for batch in trace.get("batches") or trace.get("resourceSpans") or []:
        service = attributes(batch.get("resource", {}).get("attributes")).get(
            "service.name", ""
        )
        for scope in (
            batch.get("scopeSpans") or batch.get("instrumentationLibrarySpans") or []
        ):
            for span in scope.get("spans", []):
                status = span.get("status") or {}
                attrs = attributes(span.get("attributes"))
                # OpenTelemetry records an exception as an event named "exception" whose attributes hold the
                # type and message; show them with the span's own attributes.
                for event in span.get("events", []):
                    if event.get("name") == "exception":
                        for key, value in attributes(event.get("attributes")).items():
                            if key in ("exception.type", "exception.message"):
                                attrs.setdefault(key, value)
                rows.append(
                    {
                        "id": span.get("spanId", ""),
                        "parent": span.get("parentSpanId", ""),
                        "service": service,
                        "name": span.get("name", ""),
                        "start": int(span.get("startTimeUnixNano", 0)),
                        "end": int(span.get("endTimeUnixNano", 0)),
                        "status": status.get("code", "STATUS_CODE_UNSET"),
                        "message": status.get("message", ""),
                        "attributes": attrs,
                    }
                )
    return rows


def span_tree(rows: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """Rows in tree order (parents before children, siblings by start time) with their depth. A span whose parent is
    not in the trace is a root; the request's server span usually is."""
    by_parent: dict[str, list[dict[str, Any]]] = {}
    ids = {row["id"] for row in rows}
    for row in rows:
        by_parent.setdefault(row["parent"] if row["parent"] in ids else "", []).append(
            row
        )
    ordered: list[tuple[int, dict[str, Any]]] = []

    def walk(parent: str, depth: int) -> None:
        for row in sorted(by_parent.get(parent, []), key=lambda r: r["start"]):
            ordered.append((depth, row))
            walk(row["id"], depth + 1)

    walk("", 0)
    return ordered


def duration(ns: int) -> str:
    if ns >= 10**9:
        return f"{ns / 1e9:.2f}s"
    if ns >= 10**6:
        return f"{ns / 1e6:.1f}ms"
    return f"{ns / 1e3:.0f}us"


def span_line(depth: int, row: dict[str, Any], trace_start: int) -> str:
    attrs = row["attributes"]
    keys = [key for key in SHOWN_ATTRIBUTES if key in attrs]
    keys += sorted(key for key in attrs if REQUEST_ID_KEY_RE.fullmatch(key))
    shown = [f"{key}={one_line(attrs[key])}" for key in keys]
    status = ""
    if row["status"] == "STATUS_CODE_ERROR":
        status = " ERROR" + (f" ({one_line(row['message'])})" if row["message"] else "")
    offset = f"+{duration(row['start'] - trace_start)}" if trace_start else ""
    detail = ("  " + " ".join(shown)) if shown else ""
    return (
        f"{'  ' * depth}{row['service']}: {row['name']}  {duration(row['end'] - row['start'])}"
        f" {offset}{status}{detail}"
    ).rstrip()


def partial_note(answer: dict[str, Any]) -> None:
    """Tempo answers HTTP 200 with status PARTIAL when it could not search everything."""
    if answer.get("status") == "PARTIAL":
        print(
            f"PARTIAL result: {answer.get('message', 'Tempo returned only part of it')}"
        )


def trace_missing(answer: dict[str, Any]) -> bool:
    """Tempo reports an unknown trace ID as HTTP 200 with an empty trace."""
    return not span_rows(answer.get("trace", answer))


def show_trace(trace_id_text: str, answer: dict[str, Any], output: str) -> int:
    """Print the trace in the chosen output and return the exit code: 1 when there is no such trace (not ingested,
    outside START/END, or past retention), whatever the output format."""
    if output == "json":
        lib.dump(answer)
    else:
        render_trace(trace_id_text, answer)
    return 1 if trace_missing(answer) else 0


def render_trace(trace_id_text: str, answer: dict[str, Any]) -> None:
    """Print the trace as a span tree."""
    rows = span_rows(answer.get("trace", answer))
    if not rows:
        print(
            f"trace {trace_id_text}: not found (not ingested, or outside START/END, or past retention)"
        )
        return
    tree = span_tree(rows)
    trace_start = min(row["start"] for row in rows)
    trace_end = max(row["end"] for row in rows)
    roots = [row for depth, row in tree if depth == 0]
    services = sorted({row["service"] for row in rows})
    errors = sum(1 for row in rows if row["status"] == "STATUS_CODE_ERROR")
    print(
        f"trace {trace_id_text}: {len(rows)} spans, {duration(trace_end - trace_start)},"
        f" {lib.iso_sec(trace_start)}, services: {', '.join(services)}"
        + (f", {errors} error span(s)" if errors else "")
        + (f", {len(roots)} root spans" if len(roots) > 1 else "")
    )
    partial_note(answer)
    for depth, row in tree:
        print(span_line(depth, row, trace_start))


def series_labels(series: dict[str, Any]) -> str:
    labels = attributes(series.get("labels"))
    name = labels.pop("__name__", "")
    inner = ", ".join(f'{k}="{v}"' for k, v in labels.items())
    return f"{name}{{{inner}}}" if inner else name


def render_metrics(answer: dict[str, Any]) -> None:
    """TraceQL metrics as one line per series: the value, or every sample of a range. Tempo's JSON leaves out a
    field whose value is zero, so a sample without `value` is a zero, not a gap."""
    series = answer.get("series", [])
    metrics = answer.get("metrics", {})
    print(
        f"{len(series)} series"
        + (
            f", {metrics.get('completedJobs')}/{metrics.get('totalJobs')} jobs"
            if metrics.get("totalJobs")
            else ""
        )
    )
    partial_note(answer)
    for item in series:
        if "samples" in item:
            points = " ".join(
                f"{lib.iso_sec(int(s['timestampMs']) * 10**6)}={s.get('value', 0):g}"
                for s in item["samples"]
            )
            print(
                f"{series_labels(item)}  {len(item['samples'])} samples  {points}".rstrip()
            )
        else:
            print(f"{series_labels(item)}  {item.get('value', 0):g}")


def render_search(answer: dict[str, Any]) -> None:
    traces = answer.get("traces", [])
    metrics = answer.get("metrics", {})
    print(
        f"{len(traces)} trace(s)"
        + (
            f", {metrics['inspectedTraces']} inspected"
            if "inspectedTraces" in metrics
            else ""
        )
        + (
            f", {metrics.get('completedJobs')}/{metrics.get('totalJobs')} jobs"
            if metrics.get("totalJobs")
            else ""
        )
    )
    partial_note(answer)
    for trace in traces:
        start = int(trace.get("startTimeUnixNano", 0))
        # `matched` is the number of matching spans; `spans` is the sample of them that Tempo returns.
        matched = sum(
            int(s.get("matched", len(s.get("spans", []))))
            for s in trace.get("spanSets", [])
        )
        tid = trace.get("traceID", "")
        line = (
            f"{full_trace_id(tid) if tid else ''}  {lib.iso_sec(start) if start else '-'}"
            f"  {trace.get('durationMs', 0)}ms  {trace.get('rootServiceName', '')}: {trace.get('rootTraceName', '')}"
        )
        if matched:
            line += f"  ({matched} matching span(s))"
        print(line)
        # Search returns, for each matching span, only its duration and the attributes the query selected
        # (`{ ... } | select(span.name, ...)`); show those lines only when they carry something.
        for span_set in trace.get("spanSets", []):
            for span in span_set.get("spans", []):
                attrs = attributes(span.get("attributes"))
                shown = [f"{k}={one_line(v)}" for k, v in attrs.items()]
                if span.get("name") or shown:
                    print(
                        f"    {span.get('name', '')}  {duration(int(span.get('durationNanos', 0)))}"
                        + (("  " + " ".join(shown)) if shown else "")
                    )


# --- Commands --------------------------------------------------------------------------------------------------
def find_attribute(text: str) -> str:
    if not FIND_ATTRIBUTE_RE.fullmatch(text):
        lib.die(
            f"invalid attribute for find (span.NAME or resource.NAME, as `tags` lists them): {text}",
            2,
        )
    return text


def show_trace_by_id(
    client: lib.Client, tid: str, params: list[tuple[str, str]], output: str
) -> int:
    return show_trace(tid, client.get_json(f"/api/v2/traces/{tid}", params), output)


def find_trace(
    client: lib.Client,
    attribute: str,
    value: str,
    args: list[str],
    start_index: int,
    now_ns: int,
    output: str,
) -> int:
    """Search for one span whose attribute equals the string value, then print its trace. The search needs a window
    (7 days at most, by default the last 7 days); the trace is then fetched with no window, as `trace` does, so a
    trace that crosses the window's edge is still complete."""
    window = time_range(args, now_ns, start_index, FIND_RANGE)
    query = f"{{ {attribute} = {traceql_string(value)} }}"
    found = client.get_json("/api/search", [("q", query), *window, ("limit", "1")])
    if output == "json" and found.get("status") == "PARTIAL":
        lib.warn(
            f"PARTIAL result: {found.get('message', 'Tempo returned only part of it')}"
        )
    elif output != "json":
        partial_note(found)
    traces = found.get("traces", [])
    if not traces:
        print(
            f"no trace with {attribute} = {value} between"
            f" {lib.iso_sec(int(window[0][1]) * 10**9)} and {lib.iso_sec(int(window[1][1]) * 10**9)};"
            " pass START and END around the time of the log line or alert (a search covers at most 7 days),"
            " check the attribute name with `tags span` (or `tags resource`), or the request was not traced"
        )
        return 1
    return show_trace_by_id(client, full_trace_id(traces[0]["traceID"]), [], output)


def is_tiled_trace_id(text: str) -> bool:
    """True for a Tiled trace ID (X-Tiled-Trace-ID, 32 hex digits, or fewer when a search answer dropped its leading
    zeros), False for a request ID (X-Tiled-Request-ID, 16 hex digits, recorded on the server span as
    tiled.request_id)."""
    if not re.fullmatch(r"[0-9a-fA-F]{16,32}", text):
        lib.die(
            "tiled takes a 32-digit trace ID (X-Tiled-Trace-ID) or a 16-digit request ID (X-Tiled-Request-ID)",
            2,
        )
    return len(text) > 16


def run(
    argv: list[str],
    site_file: Path | None = None,
    transport: lib.Transport | None = None,
    clock: lib.Clock | None = None,
) -> int:
    """Run one command and return the exit code. `site_file`, `transport` and `clock` are for the tests only."""
    try:
        args = list(argv)
        output = "summary"
        if "--output" in args:
            index = args.index("--output")
            if len(args) < index + 2 or args[index + 1] not in ("json", "summary"):
                raise usage_error("--output takes json or summary")
            output = args[index + 1]
            del args[index : index + 2]
        if not args or args[0] in ("-h", "--help"):
            print(USAGE, end="")
            return 0
        command, args = args[0], args[1:]
        clock = clock or lib.Clock()
        now_ns = clock.now_ns()
        where = lib.endpoint(lib.SiteFile(site_file), URL_KEY, ROLE_KEY)
        client = lib.Client(where, clock, transport, ALLOWED)
        try:
            if command == "echo":
                status, body, reply = client.get("/api/echo")
                if status >= 300:
                    raise lib.RequestFailed(
                        status, body, served_by=reply.get("served-by", "")
                    )
                print(body.strip() or f"HTTP {status}")
            elif command == "search":
                if not args or not args[0]:
                    raise usage_error("search requires a TraceQL query")
                params = [("q", args[0]), *time_range(args, now_ns, 1)]
                limit = args[3] if len(args) > 3 and args[3] else str(DEFAULT_LIMIT)
                if not limit.isdigit() or int(limit) < 1:
                    lib.die(f"invalid limit: {limit}", 2)
                params.append(("limit", limit))
                answer = client.get_json("/api/search", params)
                if output == "json":
                    lib.dump(answer)
                else:
                    render_search(answer)
            elif command == "trace":
                if not args:
                    raise usage_error("trace requires a trace ID")
                tid = trace_id(args[0])
                params = time_range(args, now_ns, 1) if len(args) > 1 else []
                return show_trace_by_id(client, tid, params, output)
            elif command == "find":
                if len(args) < 2:
                    raise usage_error("find requires an attribute and a value")
                return find_trace(
                    client, find_attribute(args[0]), args[1], args, 2, now_ns, output
                )
            elif command == "tags":
                params: list[tuple[str, str]] = []
                if args and args[0]:
                    if args[0] not in (
                        "resource",
                        "span",
                        "intrinsic",
                        "event",
                        "link",
                        "instrumentation",
                    ):
                        lib.die(f"invalid scope: {args[0]}", 2)
                    params.append(("scope", args[0]))
                params += time_range(args, now_ns, 1)
                lib.dump(client.get_json("/api/v2/search/tags", params))
            elif command == "values":
                if not args:
                    raise usage_error("values requires a tag name")
                params = []
                if len(args) > 1 and args[1]:
                    params.append(("q", args[1]))
                params += time_range(args, now_ns, 2)
                lib.dump(
                    client.get_json(
                        f"/api/v2/search/tag/{tag_name(args[0])}/values", params
                    )
                )
            elif command == "metrics":
                if not args or not args[0]:
                    raise usage_error("metrics requires a TraceQL metrics query")
                params = [("q", args[0]), *time_range(args, now_ns, 1)]
                if len(args) > 3 and args[3]:
                    params.append(("step", args[3]))
                    answer = client.get_json("/api/metrics/query_range", params)
                else:
                    answer = client.get_json("/api/metrics/query", params)
                if output == "json":
                    lib.dump(answer)
                else:
                    render_metrics(answer)
            elif command == "tiled":
                if not args:
                    raise usage_error(
                        "tiled requires an X-Tiled-Trace-ID or X-Tiled-Request-ID"
                    )
                if is_tiled_trace_id(args[0]):
                    # a trace ID is fetched like `trace`: with no window unless one is given
                    params = time_range(args, now_ns, 1) if len(args) > 1 else []
                    return show_trace_by_id(
                        client, full_trace_id(args[0]), params, output
                    )
                return find_trace(
                    client, "span.tiled.request_id", args[0], args, 1, now_ns, output
                )
            else:
                raise usage_error(f"Unknown command: {command}")
        except lib.RequestFailed as exc:
            lib.show_failure(exc, "Tempo")
    except lib.Exit as exc:
        if exc.message:
            lib.warn(exc.message)
        return exc.code
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
