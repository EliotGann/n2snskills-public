#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only Loki helper: GET requests to a fixed list of Loki API paths, plus the bluesky log readers.

The site file, the token and the HTTP requests come from the shared library in skills/_lib (see its docstring for
what it guarantees). This script adds the Loki part: the API paths it may use, the commands, reading a long range
in windows (the shared Loki answers HTTP 500 or times out for a long window), `follow`, `tail`, and the decoders
for the nslsii bluesky JSON-lines logs.

`tail` needs the `websockets` package. The other commands need nothing: when `tail` finds the package missing it
starts itself again through `uv run --with websockets==17.2`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, NoReturn
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib
from n2sn_skills import (
    Exit,
    RequestFailed,
    die,
    dump,
    eastern,
    iso_sec,
    iso_to_datetime,
    parse_duration,
    parse_time,
    warn,
)

WEBSOCKETS_REQUIREMENT = "websockets==17.2"
REEXEC_VARIABLE = "LOKI_PY_REEXEC"

# Each target is a separate endpoint (and Loki tenant) with its own role: (URL key, role key).
TARGETS = {
    "main": ("LOKI_URL", "LOKI_ROLE"),
    "putlog": ("LOKI_PUTLOG_URL", "LOKI_PUTLOG_ROLE"),
    "bluesky": ("LOKI_BLUESKY_URL", "LOKI_BLUESKY_ROLE"),
    "tiled": ("LOKI_TILED_URL", "LOKI_TILED_ROLE"),
    "agents": ("LOKI_AGENTS_URL", "LOKI_AGENTS_ROLE"),
}

# The only API paths this script requests. `{}` is a label or field name.
PATHS = {
    "query": "/loki/api/v1/query",
    "query_range": "/loki/api/v1/query_range",
    "labels": "/loki/api/v1/labels",
    "label_values": "/loki/api/v1/label/{}/values",
    "series": "/loki/api/v1/series",
    "stats": "/loki/api/v1/index/stats",
    "volume": "/loki/api/v1/index/volume",
    "volume_range": "/loki/api/v1/index/volume_range",
    "detected_fields": "/loki/api/v1/detected_fields",
    "detected_field_values": "/loki/api/v1/detected_field/{}/values",
    "patterns": "/loki/api/v1/patterns",
    "tail": "/loki/api/v1/tail",
}
NAME = r"[A-Za-z_][A-Za-z0-9_]*"
LABEL_RE = re.compile(NAME)
ALLOWED = tuple(
    re.compile(re.escape(path).replace(r"\{\}", NAME)) for path in PATHS.values()
)

DEFAULT_WINDOW = "3h"  # long ranges are read in windows of this size
DEFAULT_MAX_TIME = (
    100  # seconds for a windowed command, so it ends before a 120 s tool limit
)
DEFAULT_LIMIT = 100  # Loki's own default
BLUESKY_LIMIT = 1000
MAX_WINDOWS = 48
MIN_SPLIT_NS = 60 * 10**9  # a window shorter than this is not halved again
DISK_FULL = "no space left on device"


class Context:
    """What a command needs: the endpoint, the client, the clock and its arguments."""

    def __init__(
        self,
        where: lib.Endpoint,
        client: lib.Client,
        clock: lib.Clock,
        args: argparse.Namespace,
    ):
        self.where = where
        self.client = client
        self.clock = clock
        self.args = args

    def when(self, text: str) -> int:
        return parse_time(text, self.clock.now_ns())


def fail(exc: RequestFailed) -> NoReturn:
    """Print what Loki said and stop. A full disk on the server is a fault a smaller window cannot fix."""
    hint = ""
    if DISK_FULL in exc.body:
        hint = (
            "The Loki server reports that its disk is full. This is a fault on the server, not in the "
            "query: a smaller window will not help. Report it to the people who run Loki."
        )
    lib.show_failure(exc, "Loki", hint)


def worth_retrying(exc: RequestFailed) -> bool:
    """A server error or a time out may pass with a smaller window; a full disk will not."""
    return exc.retryable and DISK_FULL not in exc.body


def positive_int(text: str, what: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]*", str(text)):
        die(f"{what} must be a positive integer: {text}", 2)
    return int(text)


# --- Log entries -----------------------------------------------------------------------------------------------
Entry = tuple[
    "dict[str, str]", str, str
]  # (stream labels, timestamp in ns as text, line)


def flatten(data: Any) -> list[Entry]:
    result = (data.get("data") or {}).get("result") if isinstance(data, dict) else None
    out: list[Entry] = []
    for item in result or []:
        if not isinstance(item, dict):
            continue
        stream = item.get("stream") or {}
        for pair in item.get("values") or []:
            out.append((stream, pair[0], pair[1]))
    return out


def entry_key(entry: Entry) -> tuple[str, str, str]:
    return (json.dumps(entry[0], sort_keys=True), entry[1], entry[2])


def sort_entries(entries: list[Entry], direction: str) -> list[Entry]:
    return sorted(entries, key=lambda e: int(e[1]), reverse=direction == "backward")


def entry_object(entry: Entry) -> dict[str, Any]:
    return {
        "time": iso_sec(int(entry[1])),
        "ts": entry[1],
        "stream": entry[0],
        "line": entry[2],
    }


def streams_payload(entries: list[Entry]) -> dict[str, Any]:
    grouped: dict[str, dict[str, Any]] = {}
    for stream, ts, line in entries:
        group = grouped.setdefault(
            json.dumps(stream, sort_keys=True), {"stream": stream, "values": []}
        )
        group["values"].append([ts, line])
    return {
        "status": "success",
        "data": {"resultType": "streams", "result": list(grouped.values())},
    }


def print_entries(entries: list[Entry]) -> None:
    for entry in entries:
        lib.dump_line(entry_object(entry))


# --- Commands that make one request ----------------------------------------------------------------------------
class Simple(NamedTuple):
    path: str  # key in PATHS
    required: tuple[str, ...]  # positional arguments
    optional: tuple[str, ...] = ()  # optional positional arguments
    rename: tuple[
        tuple[str, str], ...
    ] = ()  # (argument, request parameter) where the names differ
    in_path: str = (
        ""  # the argument that names a label or field, which goes in the path
    )


TIMES = ("start", "end", "time")  # arguments that are times
SIMPLE = {
    "query": Simple("query", ("query",), ("time",)),
    "labels": Simple("labels", (), ("start", "end")),
    "values": Simple("label_values", ("label",), ("start", "end"), in_path="label"),
    "series": Simple(
        "series", ("selector", "start", "end"), rename=(("selector", "match[]"),)
    ),
    "stats": Simple(
        "stats", ("selector", "start", "end"), rename=(("selector", "query"),)
    ),
    "volume": Simple(
        "volume", ("selector", "start", "end"), rename=(("selector", "query"),)
    ),
    "volume-range": Simple(
        "volume_range", ("selector", "start", "end"), rename=(("selector", "query"),)
    ),
    "fields": Simple("detected_fields", ("query", "start", "end")),
    "patterns": Simple("patterns", ("query", "start", "end")),
    "field-values": Simple(
        "detected_field_values", ("field", "query", "start", "end"), in_path="field"
    ),
}


def cmd_simple(ctx: Context) -> None:
    args = ctx.args
    spec = SIMPLE[args.command]
    path = PATHS[spec.path]
    if spec.in_path:
        name = getattr(args, spec.in_path)
        if not LABEL_RE.fullmatch(name):
            die(f"invalid label or field name: {name}", 2)
        path = path.format(name)
    rename = dict(spec.rename)
    params = []
    for arg in (*spec.required, *spec.optional):
        value = getattr(args, arg)
        if arg != spec.in_path and value is not None:
            params.append(
                (rename.get(arg, arg), str(ctx.when(value)) if arg in TIMES else value)
            )
    try:
        dump(ctx.client.get_json(path, params))
    except RequestFailed as exc:
        fail(exc)


# --- Reading a long range in windows ---------------------------------------------------------------------------
def split_windows(
    start: int, end: int, size: int, most: int = MAX_WINDOWS
) -> list[tuple[int, int]]:
    """[start, end) cut into pieces of `size` (0 means one piece), oldest first.

    The pieces are counted first: a range of a year in windows of a second is
    refused before a list of 31 million windows is built."""
    if end <= start:
        die("The end time must be after the start time.", 2)
    if size == 0 or end - start <= size:
        return [(start, end)]
    count = -(-(end - start) // size)
    if count > most:
        die(
            f"That range is {count} windows of {size // 10**9}s; the most is {most}. "
            "Use a shorter range, or a longer --window.",
            2,
        )
    return [(s, min(s + size, end)) for s in range(start, end, size)]


def result_type(raw: dict[str, Any] | None) -> str:
    return ((raw or {}).get("data") or {}).get("resultType", "streams")


class Reading(NamedTuple):
    entries: list[Entry]
    raw: (
        dict[str, Any] | None
    )  # Loki's own answer, when one request was enough or it is not a log query
    incomplete: dict[str, int] | None  # windows read and in all, when the time ran out


class Reader:
    """Reads log lines window by window, newest or oldest first, stopping at the limit or the time limit."""

    def __init__(self, client: lib.Client, max_time: int):
        self.client = client
        self.client.deadline_ns = client.clock.now_ns() + max_time * 10**9

    def out_of_time(self) -> bool:
        return self.client.clock.now_ns() >= (self.client.deadline_ns or 0)

    def halves(
        self, start: int, end: int, first: RequestFailed, newest_first: bool
    ) -> list[tuple[int, int]]:
        """The two halves of a window that failed, in reading order; raise if it cannot be cut."""
        if end - start < 2 * MIN_SPLIT_NS or self.out_of_time():
            raise first
        mid = (start + end) // 2
        warn(
            f"Loki failed ({first.describe()}) for {iso_sec(start)} to {iso_sec(end)}; "
            "trying the two halves."
        )
        halves = [(start, mid), (mid, end)]
        return halves[::-1] if newest_first else halves

    def logs(
        self,
        query: str,
        start: int,
        end: int,
        limit: int,
        direction: str = "backward",
        window: int = parse_duration(DEFAULT_WINDOW, "--window"),
    ) -> Reading:
        windows = split_windows(start, end, window)
        if direction == "backward":
            windows.reverse()
        found: dict[
            tuple[str, str, str], Entry
        ] = {}  # de-duplicated: windows can share an edge
        first_raw: dict[str, Any] | None = None
        asked = 0
        for index, (s, e) in enumerate(windows):
            if len(found) >= limit:
                break
            stopped = Reading(
                sort_entries(list(found.values()), direction),
                None,
                {"windows_read": index, "windows_total": len(windows)},
            )
            if index and self.out_of_time():
                return stopped
            try:
                entries, raw = self._read_window(
                    query, s, e, limit - len(found), direction
                )
            except RequestFailed as exc:
                if index and exc.status == 0 and self.out_of_time():
                    return (
                        stopped  # the time out used up the budget: keep what was read
                    )
                raise
            asked += 1
            if result_type(raw) != "streams":
                if (
                    index == 0 and len(windows) > 1
                ):  # a metric query cannot be joined from windows
                    whole = [("query", query), ("start", str(start)), ("end", str(end))]
                    whole.append(("direction", direction))
                    return Reading(
                        [], self.client.get_json(PATHS["query_range"], whole), None
                    )
                return Reading([], raw, None)
            if asked == 1:
                first_raw = raw
            for entry in entries:
                found.setdefault(entry_key(entry), entry)
        entries = sort_entries(list(found.values()), direction)[:limit]
        return Reading(entries, first_raw if asked == 1 and first_raw else None, None)

    def _read_window(
        self,
        query: str,
        s: int,
        e: int,
        want: int,
        direction: str,
        may_split: bool = True,
    ) -> tuple[list[Entry], dict[str, Any]]:
        params = [("query", query), ("start", str(s)), ("end", str(e))]
        params += [("limit", str(want)), ("direction", direction)]
        try:
            raw = self.client.get_json(PATHS["query_range"], params)
            return flatten(raw), raw
        except RequestFailed as first:
            if not (may_split and worth_retrying(first)):
                raise
            merged: list[Entry] = []
            for a, b in self.halves(s, e, first, direction == "backward"):
                if len(merged) >= want:
                    break  # the newer half already gave enough lines
                if self.out_of_time():
                    raise first from None
                entries, half = self._read_window(
                    query, a, b, want - len(merged), direction, may_split=False
                )
                if result_type(half) != "streams":
                    raise first from None  # a metric query cannot be joined from halves
                merged += entries
            return sort_entries(merged, direction)[:want], {}


def cmd_range(ctx: Context) -> None:
    a = ctx.args
    start, end = ctx.when(a.start), ctx.when(a.end)
    limit = positive_int(a.limit, "limit") if a.limit else DEFAULT_LIMIT
    if a.direction not in (None, "forward", "backward"):
        die(f"direction must be forward or backward: {a.direction}", 2)
    direction = a.direction or "backward"
    window = parse_duration(a.window, "--window", allow_zero=True)
    reader = Reader(ctx.client, positive_int(a.max_time, "--max-time"))
    try:
        entries, raw, incomplete = reader.logs(
            a.query, start, end, limit, direction, window
        )
    except RequestFailed as exc:
        fail(exc)
    if incomplete:
        warn(
            f"Stopped at the time limit after {incomplete['windows_read']} of {incomplete['windows_total']} "
            "windows; the result is incomplete. Narrow the range or the query."
        )
    if a.output == "jsonl":
        if result_type(raw) != "streams":
            die(
                f"--output jsonl is for log lines; this query returned a metric result ({result_type(raw)}). "
                "Use the default json output.",
                2,
            )
        print_entries(entries)
    elif raw is not None:
        dump(raw)
    else:
        payload = streams_payload(entries)
        if incomplete:
            payload["incomplete"] = incomplete
        dump(payload)


def cmd_find(ctx: Context) -> None:
    """Show which streams exist in a long range, by asking `series` window by window."""
    a = ctx.args
    start, end = ctx.when(a.start), ctx.when(a.end)
    windows = split_windows(
        start, end, parse_duration(a.window, "--window", allow_zero=True)
    )
    reader = Reader(ctx.client, positive_int(a.max_time, "--max-time"))
    seen: dict[str, dict[str, Any]] = {}
    failed: list[dict[str, str]] = []
    read_count = 0

    def fetch(s: int, e: int, may_split: bool = True) -> list[dict[str, str]]:
        params = [("match[]", a.selector), ("start", str(s)), ("end", str(e))]
        try:
            data = ctx.client.get_json(PATHS["series"], params)
        except RequestFailed as first:
            if not (may_split and worth_retrying(first)):
                raise
            found: dict[str, dict[str, str]] = {}
            for x, y in reader.halves(s, e, first, False):
                if reader.out_of_time():
                    raise first from None
                for item in fetch(x, y, False):
                    found.setdefault(json.dumps(item, sort_keys=True), item)
            return list(found.values())
        return [item for item in data.get("data") or [] if isinstance(item, dict)]

    for s, e in windows:
        if reader.out_of_time():
            break
        try:
            found = fetch(s, e)
        except RequestFailed as exc:
            if not worth_retrying(exc):
                fail(exc)
            failed.append(
                {"start": iso_sec(s), "end": iso_sec(e), "reason": exc.describe()}
            )
            continue
        read_count += 1
        for labels in found:
            slot = seen.setdefault(
                json.dumps(labels, sort_keys=True), {"stream": labels, "seen_in": []}
            )
            spans = slot["seen_in"]
            if spans and spans[-1][1] == iso_sec(s):
                spans[-1][1] = iso_sec(e)  # join a window that follows the last one
            else:
                spans.append([iso_sec(s), iso_sec(e)])
    result: dict[str, Any] = {
        "status": "success",
        "range": [iso_sec(start), iso_sec(end)],
        "windows": len(windows),
        "windows_read": read_count,
        "note": "series shows the streams that exist in a window, not the time of each line; "
        "read the lines with `range` over a narrow window",
        "streams": list(seen.values()),
    }
    if failed:
        result["failed_windows"] = failed
        warn(f"{len(failed)} window(s) could not be read; see failed_windows.")
    if read_count + len(failed) < len(windows):
        result["incomplete"] = {
            "windows_read": read_count + len(failed),
            "windows_total": len(windows),
        }
        warn("Stopped at the time limit; the result is incomplete.")
    dump(result)


# --- Command: follow -------------------------------------------------------------------------------------------
def cmd_follow(ctx: Context) -> None:
    a = ctx.args
    for text in (a.duration, a.interval):
        if not re.fullmatch(r"[1-9][0-9]*", text):
            die("duration and interval must be positive integers", 2)
    if not re.fullmatch(r"(0|[1-9][0-9]*)", a.lag) or int(a.lag) > 600:
        die("lag must be an integer from 0 to 600 seconds", 2)
    duration, interval, lag = int(a.duration), int(a.interval), int(a.lag)
    clock, client = ctx.clock, ctx.client
    lag_ns = lag * 10**9
    page = 1000  # entries per request; Loki returns at most this many
    page_pause_ns = 100_000_000  # shared service: at least 0.1 s between requests
    start = clock.now_ns() - lag_ns
    boundary_ts = ""  # timestamp (ns, text) of the last entries already printed
    boundary_keys: set[tuple[str, str, str]] = set()
    last_full = False
    # The time limit is kept in nanoseconds: a whole-second clock would end the follow up to a second early.
    deadline = clock.now_ns() + duration * 10**9
    while clock.now_ns() < deadline:
        end = clock.now_ns() - lag_ns
        # Read this window completely, page by page, before waiting. Skip it while it is empty.
        if end > start:
            while clock.now_ns() < deadline:
                left_s = -(-(deadline - clock.now_ns()) // 10**9)
                timeout = min(max(left_s, 1), 60)
                params = [
                    ("query", a.query),
                    ("start", str(start)),
                    ("end", str(end)),
                    ("limit", str(page)),
                    ("direction", "forward"),
                ]
                try:
                    data = client.get_json(
                        PATHS["query_range"], params, timeout=timeout
                    )
                except RequestFailed as exc:
                    if exc.status == 0 and clock.now_ns() >= deadline:
                        warn(
                            "loki.py: follow reached its time limit during a request; the last window may be incomplete"
                        )
                        break
                    fail(exc)
                entries = sorted(flatten(data), key=lambda e: int(e[1]))
                raw = len(entries)
                max_ts = entries[-1][1] if entries else None
                new_keys = (
                    {entry_key(e) for e in entries if e[1] == max_ts}
                    if max_ts
                    else set()
                )
                fresh = [
                    e
                    for e in entries
                    if not (e[1] == boundary_ts and entry_key(e) in boundary_keys)
                ]
                print_entries(fresh)
                sys.stdout.flush()
                last_full = raw >= page
                if max_ts:
                    boundary_ts, boundary_keys, start = max_ts, new_keys, int(max_ts)
                if raw == 0:
                    start, boundary_ts, boundary_keys = end, "", set()
                    break
                if raw < page:
                    break
                if not fresh:
                    warn(
                        f"loki.py: WARNING: a full page of {page} entries shares one timestamp; "
                        "any more at that timestamp were skipped"
                    )
                    start, boundary_ts, boundary_keys = start + 1, "", set()
                # Another page follows: pause first, but only if the pause fits before the deadline.
                if deadline - clock.now_ns() <= page_pause_ns:
                    break
                clock.sleep(page_pause_ns / 1e9)
        # Wait for the next poll, but never past the time limit.
        remaining = deadline - clock.now_ns()
        if remaining > 0:
            clock.sleep(min(interval * 10**9, remaining) / 1e9)
    if last_full:
        warn(
            "loki.py: WARNING: follow ended before it could read all entries in the last window; narrow the query"
        )


# --- Command: tail ---------------------------------------------------------------------------------------------
def ws_url(where: lib.Endpoint, selector: str) -> str:
    base = "wss://" + where.base[len("https://") :]
    return f"{base}{PATHS['tail']}?{urlencode({'query': selector})}"


def import_websockets() -> Any:
    import shutil

    try:
        import websockets
        import websockets.asyncio.client
        import websockets.exceptions
    except ImportError:
        uv = shutil.which("uv")
        if os.environ.get(REEXEC_VARIABLE) or not uv:
            die(
                f"`tail` needs the {WEBSOCKETS_REQUIREMENT} package. Run this script with uv, which installs it."
            )
        env = dict(os.environ, **{REEXEC_VARIABLE: "1"})
        script = str(Path(__file__).resolve())
        os.execve(
            uv,
            [
                uv,
                "run",
                "--with",
                WEBSOCKETS_REQUIREMENT,
                "--script",
                script,
                *sys.argv[1:],
            ],
            env,
        )
    return websockets


def cmd_tail(ctx: Context) -> None:
    import asyncio

    import_websockets()
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed, InvalidStatus

    class NoRedirectConnect(connect):  # type: ignore[misc]
        # Reject redirects so a compromised or proxy endpoint cannot leave the allowlisted URI.
        def process_redirect(self, exc):  # type: ignore[no-untyped-def]
            return exc

    site = ctx.where
    uri = ws_url(site, ctx.args.selector)
    token = lib.load_token(site, ctx.clock)

    async def run() -> None:
        try:
            async with NoRedirectConnect(
                uri, proxy=None, additional_headers={"Authorization": f"Bearer {token}"}
            ) as websocket:
                async for message in websocket:
                    print(message, flush=True)
        except ConnectionClosed as exc:
            reason = (exc.rcvd.reason if exc.rcvd else "")[:300]
            die(f"Loki closed the tail connection: {reason or 'no reason given'}")
        except InvalidStatus as exc:
            status = exc.response.status_code
            if status == 401:
                die(f"Token rejected (invalid or expired). {site.ask_user}.")
            if status == 403:
                if b"insufficient_scope" in (exc.response.body or b""):
                    die(f"Access denied: the token lacks the {site.scope} scope.")
                die(f"Access denied: your account lacks the {site.role} role.")
            die(f"Loki tail handshake failed with HTTP {status}.")

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        raise Exit(130) from None


# --- Commands: bluesky -----------------------------------------------------------------------------------------
HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")
SESSION_RE = re.compile(r"^(?:[A-Za-z0-9_]+-)?[0-9]+$")
BLUESKY_LIMIT = 1000


def host_matcher(host: str) -> str:
    """A stream selector fragment for one host. A name with no dot also matches the full host name."""
    if host == "all":
        return ""
    if not HOST_RE.match(host):
        die(f"invalid host name: {host}", 2)
    pattern = re.escape(host) + ("" if "." in host else r"(\..*)?")
    return f", host=~`{pattern}`"


def session_of(stream: dict[str, str]) -> str:
    name = os.path.basename(stream.get("filename", ""))
    return re.sub(r"\.(log|documents)\.jsonl$", "", name) or "unknown"


def parse_json_line(line: str) -> dict[str, Any] | None:
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


class BlueskyRead(NamedTuple):
    rows: list[tuple[dict[str, str], str, dict[str, Any] | None]]
    incomplete: dict[str, int] | None  # the time ran out before every window was read
    limit_reached: bool  # lines were cut off at --limit

    @property
    def partial(self) -> bool:
        return bool(self.incomplete) or self.limit_reached

    def status(self) -> dict[str, Any]:
        return {
            "complete": not self.partial,
            "incomplete": self.incomplete,
            "limit_reached": self.limit_reached,
        }


def bluesky_read(ctx: Context, query: str, limit: int) -> BlueskyRead:
    a = ctx.args
    start, end = ctx.when(a.start), ctx.when(a.end)
    window = parse_duration(a.window, "--window", allow_zero=True)
    reader = Reader(ctx.client, positive_int(a.max_time, "--max-time"))
    try:
        entries, _raw, incomplete = reader.logs(
            query, start, end, limit, "forward", window
        )
    except RequestFailed as exc:
        fail(exc)
    if incomplete:
        warn(
            f"Stopped at the time limit after {incomplete['windows_read']} of {incomplete['windows_total']} "
            "windows; the result is incomplete."
        )
    reached = len(entries) >= limit
    if reached:
        warn(
            f"The limit of {limit} lines was reached; narrow the range or raise --limit. The result is cut off."
        )
    rows = [(stream, ts, parse_json_line(line)) for stream, ts, line in entries]
    return BlueskyRead(rows, incomplete, reached)


def with_time(record: dict[str, Any], ts: str) -> dict[str, Any]:
    moment = iso_to_datetime(record.get("time")) or datetime.fromtimestamp(
        int(ts) / 1e9, UTC
    )
    out = {"time": moment.isoformat(timespec="microseconds")}
    east = eastern(moment)
    if east:
        out["eastern"] = east
    return out


def cmd_bluesky_runs(ctx: Context) -> None:
    a = ctx.args
    limit = positive_int(str(a.limit), "--limit") if a.limit else BLUESKY_LIMIT
    query = (
        f'{{service="bluesky", log_type="documents"{host_matcher(a.host)}}} '
        '|~ `"document": ?"(start|stop)"`'
    )
    read = bluesky_read(ctx, query, limit)
    starts: dict[str, dict[str, Any]] = {}
    stops: dict[str, dict[str, Any]] = {}
    unparsed = 0
    for stream, ts, doc in read.rows:
        if doc is None or "uid" not in doc:
            unparsed += 1
            continue
        item = {
            "doc": doc,
            "host": stream.get("host", ""),
            "session": session_of(stream),
            "ts": ts,
        }
        if doc.get("document") == "start":
            starts[doc["uid"]] = item
        elif doc.get("document") == "stop":
            stops[str(doc.get("run_start", doc["uid"]))] = item
    runs = []
    for uid in sorted(
        set(starts) | set(stops), key=lambda u: int((starts.get(u) or stops[u])["ts"])
    ):
        begin, finish = starts.get(uid), stops.get(uid)
        row: dict[str, Any] = {
            "host": (begin or finish)["host"],  # type: ignore[index]
            "session": (begin or finish)["session"],  # type: ignore[index]
            "run_uid": uid,
            "scan_id": begin["doc"].get("scan_id") if begin else None,
        }
        t0 = iso_to_datetime(begin["doc"].get("time")) if begin else None
        t1 = iso_to_datetime(finish["doc"].get("time")) if finish else None
        for label, moment in (("start", t0), ("stop", t1)):
            row[label] = moment.isoformat(timespec="seconds") if moment else None
            row[f"{label}_eastern"] = eastern(moment) if moment else None
        row["duration_s"] = round((t1 - t0).total_seconds(), 1) if t0 and t1 else None
        if finish:
            row["exit_status"] = finish["doc"].get("exit_status")
            row["reason"] = finish["doc"].get("reason") or ""
            row["state"] = row["exit_status"] if begin else "start_outside_range"
        else:
            row["exit_status"] = None
            row["reason"] = ""
            # with part of the range unread, the stop may simply not have been read
            row["state"] = "unknown_read_incomplete" if read.partial else "no_stop_seen"
        runs.append(row)
    states: dict[str, int] = {}
    for row in runs:
        states[row["state"]] = states.get(row["state"], 0) + 1
    dump(
        {
            "status": "success",
            "count": len(runs),
            "states": states,
            "note": "no_stop_seen means the run is still going, or its stop is after the end of the range; "
            "start_outside_range means its start is before the range; "
            "unknown_read_incomplete means the reading stopped early, so the stop may exist",
            **read.status(),
            "unparsed_lines": unparsed,
            "runs": runs,
        }
    )


CARETS = re.compile(
    r"\s*[\^~]+\s*"
)  # the marker lines Python 3.11+ prints under a source line


def traceback_tail(text: str, lines: int) -> list[str]:
    kept = [
        line
        for line in text.splitlines()
        if line.strip() and not CARETS.fullmatch(line)
    ]
    return kept[-lines:]


def classify(record: dict[str, Any]) -> str:
    message = str(record.get("message", ""))
    trace = str(record.get("traceback", ""))
    level = record.get("level")
    last = traceback_tail(trace, 1)
    if (
        level in ("ERROR", "CRITICAL")
        and message.startswith("Run aborted")
        and last
        and "RequestAbort" in last[0]
    ):
        return "abort"
    if message.startswith("No open traces left to close"):
        return "abort_side_effect"
    return "error" if level in ("ERROR", "CRITICAL") else "warning"


def cmd_bluesky_errors(ctx: Context) -> None:
    a = ctx.args
    limit = positive_int(str(a.limit), "--limit") if a.limit else BLUESKY_LIMIT
    lines = positive_int(str(a.traceback_lines), "--traceback-lines")
    query = (
        f'{{service="bluesky", log_type="log"{host_matcher(a.host)}}} '
        '|~ `"level": ?"(WARNING|ERROR|CRITICAL)"`'
    )
    records = []
    counts: dict[str, int] = {}
    unparsed = 0
    read = bluesky_read(ctx, query, limit)
    for stream, ts, rec in read.rows:
        if rec is None or rec.get("level") not in ("WARNING", "ERROR", "CRITICAL"):
            unparsed += rec is None
            continue
        kind = classify(rec)
        counts[kind] = counts.get(kind, 0) + 1
        records.append(
            {
                **with_time(rec, ts),
                "host": stream.get("host", ""),
                "session": session_of(stream),
                "level": rec.get("level"),
                "kind": kind,
                "logger": rec.get("logger"),
                "message": rec.get("message"),
                "run_uids": str(rec.get("run_uids") or "").split(),
                "traceback_tail": traceback_tail(
                    str(rec.get("traceback") or ""), lines
                ),
            }
        )
    dump(
        {
            "status": "success",
            "count": len(records),
            "kinds": counts,
            "note": "abort is the RunEngine aborting a run (RequestAbort): usually a person asked for it, "
            "but the log does not say who or why, and it is not a crash; "
            "abort_side_effect is the warning that follows it",
            **read.status(),
            "unparsed_lines": unparsed,
            "records": records,
        }
    )


def cmd_bluesky_session(ctx: Context) -> None:
    a = ctx.args
    if not SESSION_RE.match(a.session):
        die(
            f"invalid session: {a.session} (use the process id, or user-pid as in the file name)",
            2,
        )
    limit = positive_int(str(a.limit), "--limit") if a.limit else BLUESKY_LIMIT
    log_type = a.type
    if "-" in a.session:
        suffix = f"/{re.escape(a.session)}"
    else:
        suffix = f"-{a.session}"
    pattern = f".*{suffix}\\.{log_type}\\.jsonl"
    query = f'{{service="bluesky", log_type="{log_type}"{host_matcher(a.host)}}} | filename=~`{pattern}`'
    for stream, ts, rec in bluesky_read(ctx, query, limit).rows:
        if rec is None:
            print(
                json.dumps(
                    {"time": iso_sec(int(ts)), "unparsed": True}, ensure_ascii=False
                )
            )
            continue
        out = {
            **with_time(rec, ts),
            "host": stream.get("host", ""),
            "session": session_of(stream),
        }
        out.update({k: v for k, v in rec.items() if k not in ("time", "traceback")})
        if rec.get("traceback"):
            out["traceback_tail"] = traceback_tail(str(rec["traceback"]), 6)
        print(json.dumps(out, ensure_ascii=False))


# --- Command line ----------------------------------------------------------------------------------------------
USAGE = """\
Read-only Loki helper.

Commands (one request each; times are RFC 3339, `now`, `now-2h`, integer nanoseconds or float Unix seconds):
  query QUERY [TIME]                    labels [START] [END]
  values LABEL [START] [END]            series SELECTOR START END
  stats SELECTOR START END              volume SELECTOR START END
  volume-range SELECTOR START END       fields QUERY START END
  field-values FIELD QUERY START END    patterns QUERY START END

Commands that read a long time range in windows (see --window and --max-time):
  range QUERY START END [LIMIT] [DIRECTION]    log lines; --output jsonl prints one object per line
  find SELECTOR START END                      which streams exist in a long range, and when
  bluesky runs HOST START END                  runs from the bluesky documents, with exit status
  bluesky errors HOST START END                warnings and errors, aborts marked
  bluesky session HOST SESSION START END       every line of one bluesky process

Commands that read live data:
  follow QUERY [DURATION_SECONDS] [INTERVAL_SECONDS] [LAG_SECONDS]
  tail SELECTOR                                Loki's WebSocket tail; runs until stopped

--target putlog, bluesky, tiled or agents reads the put log, bluesky, Tiled or coding agent session tenant (default:
main, all streams). It goes before the command. The bluesky commands always read the bluesky tenant.

An integer time is read as NANOseconds (Loki's rule); in seconds it is a 1970 date and returns nothing. Every
command prints JSON and exits non-zero on an error response. `follow` polls query_range (never Loki's WebSocket
tail API) for DURATION seconds and prints one JSON object per new log entry. Each poll stops LAG seconds behind real
time (default 30, 0 to 600) so entries ingested slightly after their timestamp are not skipped; the run also
includes the LAG seconds before it started. Entries that reach Loki more than LAG seconds after their own
timestamp can still be missed. LAG=0 polls up to the current time.
"""


def window_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--window",
        default=DEFAULT_WINDOW,
        metavar="DURATION",
        help=f"read in windows of this size, for example 3h (default {DEFAULT_WINDOW}); "
        "0 reads the range in one request",
    )
    parser.add_argument(
        "--max-time",
        type=int,
        default=DEFAULT_MAX_TIME,
        metavar="SECONDS",
        help=f"stop reading windows after this many seconds (default {DEFAULT_MAX_TIME})",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="loki.py",
        description=USAGE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "--target",
        default=None,
        choices=list(TARGETS),
        metavar="|".join(TARGETS),
        help="which Loki tenant to read (default main)",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def add(name: str, required=(), optional=()) -> argparse.ArgumentParser:
        p = sub.add_parser(name, allow_abbrev=False)
        for arg in required:
            p.add_argument(arg)
        for arg in optional:
            p.add_argument(arg, nargs="?", default=None)
        return p

    for name, spec in SIMPLE.items():
        add(name, spec.required, spec.optional)
    range_ = add("range", ("query", "start", "end"), ("limit", "direction"))
    range_.add_argument(
        "--output",
        choices=["json", "jsonl"],
        default="json",
        help="json is Loki's answer; jsonl is one object per line",
    )
    window_options(range_)
    window_options(add("find", ("selector", "start", "end")))
    follow = add("follow", ("query",), ("duration", "interval", "lag"))
    follow.set_defaults(duration="90", interval="5", lag="30")
    add("tail", ("selector",))

    blue = sub.add_parser(
        "bluesky", allow_abbrev=False, help="read the nslsii bluesky JSON logs"
    )
    kinds = blue.add_subparsers(
        dest="kind", metavar="runs|errors|session", required=True
    )
    for kind in ("runs", "errors", "session"):
        p = kinds.add_parser(kind, allow_abbrev=False)
        p.add_argument(
            "host", help="host name, with or without the domain; `all` for every host"
        )
        if kind == "session":
            p.add_argument(
                "session", help="process id, or user-pid as in the file name"
            )
        p.add_argument("start")
        p.add_argument("end")
        p.add_argument(
            "--limit",
            type=int,
            default=None,
            help=f"most lines to read (default {BLUESKY_LIMIT})",
        )
        window_options(p)
        if kind == "errors":
            p.add_argument(
                "--traceback-lines",
                type=int,
                default=6,
                help="last lines of each traceback to show (default 6)",
            )
        if kind == "session":
            p.add_argument(
                "--type",
                choices=["log", "documents"],
                default="log",
                help="which file of the process to read",
            )
    return parser


COMMANDS: dict[str, Callable[[Context], None]] = {
    **dict.fromkeys(SIMPLE, cmd_simple),
    "range": cmd_range,
    "find": cmd_find,
    "follow": cmd_follow,
    "tail": cmd_tail,
    "runs": cmd_bluesky_runs,
    "errors": cmd_bluesky_errors,
    "session": cmd_bluesky_session,
}


def run(
    argv: list[str],
    site_file: Path | None = None,
    transport: lib.Transport | None = None,
    clock: lib.Clock | None = None,
) -> int:
    """Run one command and return the exit code. `site_file`, `transport` and `clock` are for the tests only;
    the command line never sets them."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    target = args.target or "main"
    if args.command == "bluesky":
        if args.target not in (None, "bluesky"):
            warn(
                "The bluesky commands read only the bluesky tenant; leave out --target."
            )
            return 2
        target = "bluesky"
    clock = clock or lib.Clock()
    try:
        url_key, role_key = TARGETS[target]
        where = lib.endpoint(lib.SiteFile(site_file), url_key, role_key)
        client = lib.Client(where, clock, transport, ALLOWED)
        COMMANDS[getattr(args, "kind", None) or args.command](
            Context(where, client, clock, args)
        )
    except Exit as exc:
        if exc.message:
            warn(exc.message)
        return exc.code
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
