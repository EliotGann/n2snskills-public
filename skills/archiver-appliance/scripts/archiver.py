#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only EPICS Archiver Appliance helper for the accelerator archiver and the beamline archivers.

Two kinds of request, both GET and both to a host named in the site file:

* Data (search, meta, count, get, value-at): the open retrieval API. Every data request is size-checked first, so
  only small result sets are returned. No credential is used.
* Configuration and status (status, typeinfo, policies, report, storage, ...): a beamline archiver's management
  API, through a read-only route that allows a fixed list of calls. An Entra access token with the Archiver.Read
  role is sent in a header built in memory: it is never printed, never put on a command line and never written
  anywhere. The list of calls below is a second layer; the route in front of the archiver publishes the same list.
  The management API changes things with GET (deletePV, renamePV, ...), so only these calls are ever sent.

Hosts, the token location and the names come from the site file (`_site/nsls2.env`, rendered next to the skills by
the deployment), read as data. Redirects are not followed, proxies are ignored and every response is size and time
limited. Nothing is printed until the whole response has been checked.
"""

from __future__ import annotations

import base64
import calendar
import datetime as dt
import http.client
import json
import os
import re
import shlex
import socket
import ssl
import sys
import threading
import time
import urllib.parse
from decimal import Decimal
from pathlib import Path
from typing import Any, TextIO

DEFAULT_MAX_POINTS = 2000  # points a request may return unless --max-points is given
HARD_MAX_POINTS = 10000  # --max-points can never exceed this
MAX_BYTES = 2 * 1024 * 1024  # responses above this are refused
MAX_TIME = 60  # seconds per request, connection and body together
TOKEN_MARGIN = 120  # seconds: a token that expires sooner is treated as expired

SITE_LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=([A-Za-z0-9._:/=,@ -]*)$")
SITE_URL_RE = re.compile(
    r"^https://[a-z0-9-]+(\.[a-z0-9-]+)*\.nsls2\.bnl\.gov(/[A-Za-z0-9._/-]*)?$"
)
LOOPBACK_RE = re.compile(r"^http://127\.0\.0\.1:[0-9]{2,5}(/[A-Za-z0-9._/-]*)?$")
NAMES_RE = re.compile(r"^[a-z0-9,]+$")
ARCHIVER_RE = re.compile(r"^[a-z0-9]{1,8}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SUBPATH_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
JWT_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
TIME_RE = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(\.[0-9]+)?"
    r"(Z|[+-][0-9]{2}:?[0-9]{2})$"
)
PV_RE = re.compile(r"^[][A-Za-z0-9_:.{}<>+=@#%$~|/-]+$")
OP_RE = re.compile(
    r"^(mean|min|max|firstSample|lastSample|count|std|optimized|nth)_([1-9][0-9]*)$"
)

# The management calls that may be sent, with the query each takes. Keep in step with the gateway's access rules
# for the archiver management calls (named in the site notes).
# Everything here was checked in the archiver 2.0.8 source. Not here, on purpose: calls that walk every PV or
# read data files (getAllPVs, rate, time span and dropped event reports, exportConfig) and every write.
CONFIG_PV_RE = re.compile(r"^[][A-Za-z0-9_:.{}<>+=@#$~|/-]{1,200}$")  # no *, ?, , or %
CONFIG_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
CONFIG_NONE = frozenset(
    [
        "getPolicyList",
        "getPolicyText",
        "getTypeInfoKeys",
        "getAllNamedFlags",
        "getApplianceInfo",
        "getAppliancesInCluster",
        "getVersions",
        "getNeverConnectedPVs",
        "getCurrentlyDisconnectedPVs",
        "getPausedPVsReport",
        "getStorageMetrics",
        "getApplianceMetrics",
        "getInstanceMetrics",
    ]
)
CONFIG_PV = frozenset(
    ["getPVStatus", "getPVTypeInfo", "getPVDetails", "getStoresForPV"]
)
CONFIG_LIMIT = frozenset(["getSilentPVsReport", "getLostConnectionsReport"])
CONFIG_NAMED = {"getNamedFlag": "name", "getStorageMetricsForAppliance": "appliance"}
TEXT_CALLS = frozenset({"getPolicyText"})  # answered as plain text, not JSON
REPORTS = {
    "never-connected": ("getNeverConnectedPVs", False),
    "disconnected": ("getCurrentlyDisconnectedPVs", False),
    "paused": ("getPausedPVsReport", False),
    "silent": ("getSilentPVsReport", True),
    "lost-connections": ("getLostConnectionsReport", True),
}

USAGE = """\
Usage: archiver.py [--archiver NAME] [--json] [--max-points N] COMMAND [arguments]
  archivers                         names that --archiver accepts
  search GLOB [LIMIT]               PV names matching a glob (* and ?), LIMIT 1-500, default 50
  search-regex REGEX [LIMIT]        PV names matching a regular expression
  meta PV                           units, description, precision and limits
  count PV START END                number of archived samples in the window
  get PV START END [OPERATOR_N]     data; raw, or binned with OPERATOR_N
  value-at PV TIME                  last archived value at or before TIME

Configuration and status of a beamline archiver (needs --archiver CODE and a token; JSON output):
  status PV | typeinfo PV | details PV | stores PV
                                    archiving state, archive settings, engine details, storage of one PV
  policies | policy                 policy names | the text of the policy file
  flags | flag NAME                 named flags | one named flag
  typeinfo-keys | info | appliances | versions
                                    PV type info field names, this appliance, cluster members, software versions
  report never-connected|disconnected|paused
  report silent|lost-connections [LIMIT]
                                    problem PV reports; LIMIT 1-500, default 50
  storage [APPLIANCE]               storage per appliance, or per storage tier of one appliance
  metrics | instance-metrics        appliance and instance figures (PV counts, rates, uptime)

--archiver NAME: acc (the accelerator, default) or a beamline code such as csx; see archivers.
START, END, TIME: RFC3339 UTC, e.g. 2026-10-16T12:00:00Z
OPERATOR_N: mean_N min_N max_N firstSample_N lastSample_N count_N std_N (N = bin seconds),
            optimized_N (N = number of output points), nth_N (every Nth sample).
get refuses requests expected to return more than 2000 points (raise with --max-points,
up to 10000) and stops responses above 2 MiB or 60 s. Output is TSV; --json prints raw JSON.
"""


class Fail(Exception):
    """An error to print as `archiver.py: message` and exit with `code`."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def die(message: str) -> None:
    raise Fail(message)


# --- JSON in the style of jq -------------------------------------------------------------------------
# Numbers are read as Decimal and printed as written (1.0 stays 1.0), like jq 1.7, so a value is never
# rewritten on the way through.
def parse_json(body: bytes) -> Any:
    try:
        return json.loads(body, parse_float=Decimal)
    except (ValueError, UnicodeError):
        raise Fail("the archiver answered with something that is not JSON") from None


def dump_json(value: Any, indent: int | None = 2, level: int = 0) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, float):  # NaN or infinity from the archiver
        return "null"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, list):
        if not value:
            return "[]"
        if indent is None:
            return "[" + ",".join(dump_json(v, None) for v in value) + "]"
        pad = " " * (indent * (level + 1))
        inner = (",\n").join(pad + dump_json(v, indent, level + 1) for v in value)
        return "[\n" + inner + "\n" + " " * (indent * level) + "]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        if indent is None:
            return (
                "{"
                + ",".join(
                    json.dumps(k, ensure_ascii=False) + ":" + dump_json(v, None)
                    for k, v in value.items()
                )
                + "}"
            )
        pad = " " * (indent * (level + 1))
        inner = (",\n").join(
            pad
            + json.dumps(k, ensure_ascii=False)
            + ": "
            + dump_json(v, indent, level + 1)
            for k, v in value.items()
        )
        return "{\n" + inner + "\n" + " " * (indent * level) + "}"
    return json.dumps(str(value))


def tostring(value: Any) -> str:
    return value if isinstance(value, str) else dump_json(value, None)


def tsv_escape(text: str) -> str:
    """The escapes jq's @tsv makes, so a value can never add a column or a row."""
    return (
        text.replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def tsv_cell(value: Any) -> str:
    return "" if value is None else tsv_escape(tostring(value))


def first(value: Any, *path: Any) -> Any:
    """value[path[0]][path[1]]..., or None when any step is missing (jq's `.a[0].b` on a miss)."""
    for step in path:
        try:
            value = value[step]
        except (KeyError, IndexError, TypeError):
            return None
    return value


# --- Site data and token ---------------------------------------------------------------------------
class Site:
    """The site file, read as data (never run). Every line must be KEY=value with a restricted character set."""

    def __init__(self, path: Path | None, allow_loopback: bool = False):
        if path is None:
            path = Path(__file__).resolve().parent.parent.parent / "_site" / "nsls2.env"
        self.path = path
        self.allow_loopback = allow_loopback
        if not path.is_file():
            raise Fail(
                f"Site file {path} is missing: the site data for these skills is not deployed here. "
                "Ask an administrator; do not guess hosts.",
                1,
            )
        try:
            lines = path.read_text().splitlines()
        except (OSError, UnicodeError):
            raise Fail(
                f"Cannot read the site file {path}; refusing to run.", 1
            ) from None
        self.values: dict[str, str] = {}
        for line in lines:
            if not line or line.startswith("#"):
                continue
            found = SITE_LINE.match(line)
            if not found:
                raise Fail(f"Malformed line in {path}; refusing to run.", 1)
            self.values[found.group(1)] = found.group(2)

    def get(self, key: str, pattern: re.Pattern | None = None) -> str:
        value = self.values.get(key)
        if value is None:
            raise Fail(f"{key} is not set in {self.path}.", 1)
        if pattern is not None and not pattern.match(value):
            raise Fail(
                f"{key} in {self.path} has an unexpected value; refusing to run.", 1
            )
        return value

    def url(self, key: str) -> str:
        """An https URL under the site domain (the token goes nowhere else), without a trailing slash."""
        value = self.get(key)
        ok = SITE_URL_RE.match(value) or (
            self.allow_loopback and LOOPBACK_RE.match(value)
        )
        if not ok:
            raise Fail(
                f"{key} in {self.path} has an unexpected value; refusing to run.", 1
            )
        return value.rstrip("/")


def jwt_expiry(token: str) -> float | None:
    """The `exp` claim of a token, read without checking the signature (the route in front checks it)."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
        exp = claims.get("exp") if isinstance(claims, dict) else None
        return (
            float(exp)
            if isinstance(exp, (int, float)) and not isinstance(exp, bool)
            else None
        )
    except (IndexError, ValueError, TypeError, UnicodeError):
        return None


def load_token(site: Site, env: dict[str, str], sleep=time.sleep) -> str:
    """The Entra access token from the mounted file. Never printed."""
    subpath = site.get("ARCHIVER_CONFIG_TOKEN_SUBPATH", SUBPATH_RE)
    helper = site.get("ARCHIVER_CONFIG_TOKEN_HELPER", NAME_RE)
    role = site.get("ARCHIVER_CONFIG_ROLE", NAME_RE)
    if ".." in subpath:
        raise Fail(
            f"ARCHIVER_CONFIG_TOKEN_SUBPATH in {site.path} has an unexpected value; refusing to run.",
            1,
        )
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    path = (
        Path(env.get("N2SN_CREDS_DIR") or Path(runtime) / "nsls2" / "creds") / subpath
    )

    def read() -> str | None:
        try:
            if path.is_symlink() or not path.is_file():
                return None
            text = "".join(path.read_text().split())
        except (OSError, UnicodeError):
            return None
        return text if JWT_RE.match(text) else None

    token = read()
    if token is None:
        sleep(
            0.2
        )  # the host-side refresh rewrites the file in place; it may have been mid-write
        token = read()
    ask = f"Ask the user to run {helper} on the host (do not try to sign in yourself); the token needs the role {role}."
    if token is None:
        raise Fail(f"The archiver configuration token is missing or unreadable. {ask}")
    expiry = jwt_expiry(token)
    if expiry is None:
        raise Fail(f"The archiver configuration token is unreadable. {ask}")
    if time.time() + TOKEN_MARGIN > expiry:
        raise Fail(
            f"The archiver configuration token has expired or is about to. {ask}"
        )
    return token


# --- HTTP ------------------------------------------------------------------------------------------
def encode(params: list[tuple[str, str]]) -> str:
    """Percent-encode like curl --data-urlencode: everything except A-Z a-z 0-9 - . _ ~."""
    return "&".join(
        f"{urllib.parse.quote(k, safe='')}={urllib.parse.quote(v, safe='')}"
        for k, v in params
    )


def fetch(
    base: str,
    path: str,
    params: list[tuple[str, str]],
    token: str | None = None,
    max_time: float = MAX_TIME,
    max_bytes: int = MAX_BYTES,
    query: str | None = None,
) -> tuple[bytes, str]:
    """GET base+path. Refuse HTTP errors, redirects, slow responses and oversized bodies. Returns (body, type)."""
    parts = urllib.parse.urlsplit(base)
    secure = parts.scheme == "https"
    deadline = time.monotonic() + max_time

    def remaining() -> float:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        return left

    target = parts.path + path
    query = encode(params) if query is None else query
    if query:
        target += "?" + query
    headers = {
        "Accept": "application/json, text/plain",
        "User-Agent": "archiver-appliance-skill",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    conn: http.client.HTTPConnection
    if secure:
        conn = http.client.HTTPSConnection(
            parts.hostname,
            parts.port or 443,
            timeout=max_time,
            context=ssl.create_default_context(),
        )
    else:  # only for the tests, which use a fake server on 127.0.0.1
        conn = http.client.HTTPConnection(
            parts.hostname, parts.port or 80, timeout=max_time
        )
    # A socket timeout limits the wait for each receive, not the whole exchange, so a server that keeps
    # trickling bytes could hold the request open for ever. The watchdog shuts the socket down when the
    # total time is up, which also ends a slow header block, and the checks below refuse whatever was
    # read after that (a shut-down socket looks like the end of the data).
    expired = threading.Event()

    def watchdog() -> None:
        expired.set()
        if conn.sock is not None:
            try:
                conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    timer = threading.Timer(max_time, watchdog)
    timer.daemon = True
    timer.start()
    try:
        try:
            conn.connect()
            sock = conn.sock
            sock.settimeout(remaining())
            conn.request("GET", target, headers=headers)
            resp = conn.getresponse()
            if expired.is_set():
                raise TimeoutError
            length = resp.getheader("Content-Length")
            if length and length.isdigit() and int(length) > max_bytes:
                raise Fail(
                    f"response exceeded the {max_bytes // 1024} KiB cap; use a shorter window or a binned operator"
                )
            chunks: list[bytes] = []
            size = 0
            while not resp.isclosed():
                sock.settimeout(remaining())
                chunk = resp.read1(
                    65536
                )  # one receive, so the deadline is checked after each
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > max_bytes:
                    raise Fail(
                        f"response exceeded the {max_bytes // 1024} KiB cap; use a shorter window or a binned operator"
                    )
            if expired.is_set():
                raise TimeoutError
            remaining()  # the last read can end after the deadline too
            body = b"".join(chunks)
            code = resp.status
            ctype = resp.getheader("Content-Type") or ""
        except TimeoutError:
            raise Fail(f"archiver request timed out after {int(max_time)} s") from None
        except ssl.SSLError as exc:
            if expired.is_set():
                raise Fail(
                    f"archiver request timed out after {int(max_time)} s"
                ) from None
            raise Fail(
                f"archiver request failed (TLS error: {exc.reason or exc})"
            ) from None
        except (OSError, http.client.HTTPException) as exc:
            if expired.is_set():
                raise Fail(
                    f"archiver request timed out after {int(max_time)} s"
                ) from None
            raise Fail(
                f"archiver request failed ({type(exc).__name__}: {exc})"
            ) from None
    finally:
        timer.cancel()
        conn.close()
    if code >= 400:
        raise Fail(error_text(code, body, bool(token)))
    if not 200 <= code < 300:
        raise Fail(
            f"archiver answered HTTP {code} instead of 2xx (redirects are not followed)"
        )
    return body, ctype


def error_text(code: int, body: bytes, with_token: bool) -> str:
    text = body.decode("utf-8", "replace")
    detail = ""
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            detail = str(data.get("error_description") or data.get("error") or "")
    except ValueError:
        pass
    if not detail:
        title = re.search(r"<title>([^<]*)", text)
        detail = title.group(1) if title else text
    detail = re.sub(r"[\x00-\x1f\x7f]+", " ", detail).strip()[:300]
    hint = ""
    if with_token and code in (401, 403):
        hint = " (the token may be expired, or lack the Archiver.Read role, or the call or its parameters are not allowed)"
    return f"archiver request failed (HTTP {code}): {detail}{hint}"


# --- Times ------------------------------------------------------------------------------------------
def parse_time(text: str) -> tuple[str, int]:
    """RFC3339 -> (the archiver's ISO form in UTC with millisecond precision, milliseconds since the epoch)."""
    found = TIME_RE.match(text)
    if not found:
        die(f"time must be RFC3339, e.g. 2026-10-16T12:00:00Z (got: {text})")
    year, month, day, hour, minute, sec, frac, zone = found.groups()
    if frac and len(frac) > 4:  # the dot and three digits
        die(f"time precision finer than one millisecond is not supported (got: {text})")
    try:
        if zone == "Z":
            tz = dt.UTC
        else:
            digits = zone[1:].replace(":", "")
            offset = dt.timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
            tz = dt.timezone(offset if zone[0] == "+" else -offset)
        moment = dt.datetime(
            int(year), int(month), int(day), int(hour), int(minute), int(sec), tzinfo=tz
        ).astimezone(dt.UTC)
    except (ValueError, OverflowError):
        die(f"invalid time: {text}")
    ms = int(((frac or "")[1:] + "000")[:3])
    epoch_ms = calendar.timegm(moment.timetuple()) * 1000 + ms
    iso = (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}T"
        f"{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}.{ms:03d}Z"
    )
    return iso, epoch_ms


def check_pv(pv: str) -> None:
    if not pv or len(pv) > 200 or not PV_RE.match(pv):
        die(f"invalid PV name (letters, digits and _:.{{}}[]<>+=@#%$~|/- only): {pv}")


# --- Commands ----------------------------------------------------------------------------------------
class Ctx:
    """What a command needs: the output streams, the flags and the archiver chosen."""

    def __init__(self, site: Site, env: dict[str, str], out: TextIO, err: TextIO):
        self.site, self.env, self.out, self.err = site, env, out, err
        self.json = False
        self.max_points = DEFAULT_MAX_POINTS
        self.archiver = "acc"
        self.base = ""
        self.script = str(Path(__file__).resolve())
        self.fetch = fetch  # replaced by the tests

    def self_cmd(self) -> str:
        """This script's real path, shell-quoted, for the commands it prints: scripts/ is not on PATH. A
        non-default --archiver is kept, so a printed command queries the same archiver."""
        text = shlex.quote(self.script)
        if self.archiver != "acc":
            text += " --archiver " + shlex.quote(self.archiver)
        return text

    def data(self, pv_param: str, start: str, end: str, *extra: tuple[str, str]) -> Any:
        params = [("pv", pv_param), ("from", start), ("to", end), *extra]
        body, _ = self.fetch(self.base, "/data/getData.json", params)
        return parse_json(body)

    def count_samples(self, pv: str, start: str, end: str) -> int:
        value = first(self.data(f"ncount({pv})", start, end), 0, "data", 0, "val")
        if value is None or value is False:
            me = self.self_cmd()
            if "{" in pv or "}" in pv:
                # A search treats braces specially, so searching the name as typed finds nothing and would
                # wrongly suggest the PV is not archived. Describe the two forms that do match.
                regex = re.sub(r"([][\\.*+?(){}|^$])", r"\\\1", pv)
                die(
                    f"could not count samples for {pv} (is it archived? A search cannot match braces as typed, "
                    f"so search for it in one of these ways):\n"
                    f"  {me} search {shlex.quote(pv.replace('{', '?').replace('}', '?'))}"
                    f"       # each brace replaced by ?\n"
                    f"  {me} search-regex {shlex.quote('^' + regex + '$')}"
                    f"       # or a regular expression with escaped characters"
                )
            die(
                f"could not count samples for {pv} (is it archived? try: {me} search {shlex.quote(pv)})"
            )
        try:
            return int(Decimal(str(value)))
        except ArithmeticError:
            die(f"the archiver returned an unexpected sample count for {pv}")

    def tsv(self, out: Any) -> None:
        lines = ["time\tvalue\tseverity\tstatus"]
        for row in first(out, 0, "data") or []:
            stamp = row.get("secs") if isinstance(row, dict) else None
            if stamp is None:
                continue
            secs, nanos = int(stamp), int(row.get("nanos") or 0)
            when = (
                time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(secs))
                + f".{nanos // 1000000:03d}Z"
            )
            val = row.get("val")
            text = (
                ",".join(tostring(v) for v in val)
                if isinstance(val, list)
                else tostring(val)
            )
            cells = [
                when,
                text,
                tsv_cell(row.get("severity")),
                tsv_cell(row.get("status")),
            ]
            lines.append("\t".join([cells[0], tsv_escape(cells[1]), *cells[2:]]))
        self.out.write("\n".join(lines) + "\n")

    def emit(self, value: Any) -> None:
        self.out.write(dump_json(value) + "\n")

    # data commands
    def cmd_search(self, command: str, args: list[str]) -> None:
        if not args:
            raise Fail(USAGE, 2)
        pattern = args[0]
        limit_text = args[1] if len(args) > 1 else "50"
        if not pattern or len(pattern) > 200:
            die("pattern must be 1-200 characters")
        if not re.fullmatch(r"[1-9][0-9]*", limit_text) or int(limit_text) > 500:
            die("LIMIT must be 1-500")
        limit = int(limit_text)
        key = "regex" if command == "search-regex" else "pv"
        body, _ = self.fetch(
            self.base, "/bpl/getMatchingPVs", [(key, pattern), ("limit", str(limit))]
        )
        names = parse_json(body)
        if self.json:
            self.emit(names)
        elif isinstance(names, list):
            self.out.write("".join(f"{tostring(n)}\n" for n in names))
        if isinstance(names, list) and len(names) >= limit:
            self.err.write(f"# limit of {limit} reached; narrow the pattern\n")

    def cmd_meta(self, args: list[str]) -> None:
        if not args:
            raise Fail(USAGE, 2)
        check_pv(args[0])
        # Zero-width window (as value-at): only the last sample comes back with the metadata.
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        out = self.data(args[0], now, now, ("fetchLatestMetadata", "true"))
        self.emit(first(out, 0, "meta"))

    def cmd_count(self, args: list[str]) -> None:
        if len(args) < 3:
            raise Fail(USAGE, 2)
        check_pv(args[0])
        start, _ = parse_time(args[1])
        end, _ = parse_time(args[2])
        self.out.write(f"{self.count_samples(args[0], start, end)}\n")

    def cmd_value_at(self, args: list[str]) -> None:
        if len(args) < 2:
            raise Fail(USAGE, 2)
        check_pv(args[0])
        at, _ = parse_time(args[1])
        out = self.data(args[0], at, at)
        if not (first(out, 0, "data") or []):
            die(f"no archived value at or before {args[1]}")
        if self.json:
            self.emit(out)
        else:
            self.tsv(out)

    def cmd_get(self, args: list[str]) -> None:
        if len(args) < 3:
            raise Fail(USAGE, 2)
        pv = args[0]
        check_pv(pv)
        start, start_ms = parse_time(args[1])
        end, end_ms = parse_time(args[2])
        spec = args[3] if len(args) > 3 else ""
        ms = end_ms - start_ms
        if ms <= 0:
            die("END must be after START")
        secs = (ms + 999) // 1000
        total = self.count_samples(pv, start, end)

        # Upper bounds on the points returned (estimates only: the real count is checked again after the
        # fetch). Measured on the accelerator archiver: raw data carries one sample from before START;
        # binned data (epoch-aligned bins) can add a partial bin at each edge plus that carried-in sample;
        # optimized_N rounds its bin length down to whole seconds, so it can return more than N.
        def estimate(op: str, k: int) -> int:
            if op == "optimized":
                bin_ = max(secs // k, 1)
                e = (secs + bin_ - 1) // bin_ + 3
            elif op == "nth":
                e = (total + k - 1) // k + 1
            else:
                e = (secs + k - 1) // k + 2
            return min(e, total + 1)

        if not spec:
            est, param = total + 1, pv
        else:
            found = OP_RE.match(spec)
            if not found:
                die(
                    f"unsupported operator '{spec}' (use mean_N, min_N, max_N, firstSample_N, lastSample_N, "
                    "count_N, std_N, optimized_N or nth_N)"
                )
            est = estimate(found.group(1), int(found.group(2)))
            param = f"{spec}({pv})"
        if est > self.max_points:
            bin_ = max((secs + self.max_points - 3) // (self.max_points - 2), 1)
            opt = self.max_points - 3
            while opt >= 1 and estimate("optimized", opt) > self.max_points:
                opt -= 1
            # Keep the options the size check used, so the suggested retry passes it too.
            opts = ("--json " if self.json else "") + (
                f"--max-points {self.max_points} "
                if self.max_points != DEFAULT_MAX_POINTS
                else ""
            )
            # Print runnable commands: this script's real path, shell-quoted values, and the explanations
            # as shell comments, so a line can be copied and run as it is.
            me, qfrom, qto = self.self_cmd(), shlex.quote(args[1]), shlex.quote(args[2])
            lines = [
                (
                    f"refused: about {est} points expected, limit is {self.max_points} "
                    f"({total} raw samples over {secs}s)."
                ),
                "Ask for fewer points, for example:",
                f"  {me} {opts}get '{pv}' {qfrom} {qto} mean_{bin_}      # at most {self.max_points} points, averaged",
            ]
            if opt >= 1:
                lines.append(
                    f"  {me} {opts}get '{pv}' {qfrom} {qto} optimized_{opt}  "
                    f"# about {opt} points with mean/std/min/max/count"
                )
            lines.append(
                f"or raise the limit with --max-points N (at most {HARD_MAX_POINTS})."
            )
            raise Fail("\n".join(lines), 3)
        out = self.data(param, start, end)
        # The estimate is only a bound; check what actually came back before printing anything.
        got = len(first(out, 0, "data") or [])
        if got > self.max_points:
            raise Fail(
                f"refused: the archiver returned {got} points, above the limit of {self.max_points}; "
                "nothing printed. Use a shorter window or a larger bin.",
                3,
            )
        if self.json:
            self.emit(out)
        else:
            self.tsv(out)
            if spec.startswith("optimized_"):
                self.err.write("# optimized: value = mean,std,min,max,count per bin\n")

    # configuration and status commands
    def config_url(self) -> str:
        if self.archiver == "acc":
            die(
                "the accelerator archiver has no configuration route; use --archiver with a beamline code "
                "(see the archivers command)"
            )
        return self.site.url(f"ARCHIVER_CONFIG_URL_{self.archiver.upper()}")

    def config(self, call: str, **params: str) -> None:
        """Send one allowed management call and print the answer. Anything not on the list is refused here,
        before a token is read."""
        query: list[tuple[str, str]] = []
        if call in CONFIG_PV:
            pv = params.get("pv", "")
            if not CONFIG_PV_RE.match(pv):
                die(
                    f"invalid PV name for this command (one exact name, no * ? , or %): {pv}"
                )
            query = [("pv", pv)]
        elif call in CONFIG_LIMIT:
            limit = params.get("limit", "")
            if not re.fullmatch(r"[1-9][0-9]{0,2}", limit) or int(limit) > 500:
                die("LIMIT must be 1-500")
            query = [("limit", limit)]
        elif call in CONFIG_NAMED:
            name = params.get(CONFIG_NAMED[call], "")
            if not CONFIG_NAME_RE.match(name):
                die(
                    f"{CONFIG_NAMED[call]} must be 1-64 characters: letters, digits and _.- only"
                )
            query = [(CONFIG_NAMED[call], name)]
        elif call not in CONFIG_NONE:
            die(f"{call} is not an allowed call")
        base = self.config_url()
        token = load_token(self.site, self.env)
        # Same encoding as curl, but a "~" is sent as %7E: the route accepts only the encoded form.
        body, _ = self.fetch(
            base, "/" + call, query, token, query=encode(query).replace("~", "%7E")
        )
        if call in TEXT_CALLS:
            self.out.write(body.decode("utf-8", "replace").rstrip("\n") + "\n")
        else:
            self.emit(parse_json(body))

    def cmd_config(self, command: str, args: list[str]) -> None:
        def need(n: int, usage: str) -> None:
            if len(args) != n:
                raise Fail(
                    f"usage: archiver.py --archiver CODE {command} {usage}".rstrip(), 2
                )

        simple = {
            "policies": "getPolicyList",
            "policy": "getPolicyText",
            "flags": "getAllNamedFlags",
            "typeinfo-keys": "getTypeInfoKeys",
            "info": "getApplianceInfo",
            "appliances": "getAppliancesInCluster",
            "versions": "getVersions",
            "metrics": "getApplianceMetrics",
            "instance-metrics": "getInstanceMetrics",
        }
        per_pv = {
            "status": "getPVStatus",
            "typeinfo": "getPVTypeInfo",
            "details": "getPVDetails",
            "stores": "getStoresForPV",
        }
        if command in simple:
            need(0, "")
            self.config(simple[command])
        elif command in per_pv:
            need(1, "PV")
            self.config(per_pv[command], pv=args[0])
        elif command == "flag":
            need(1, "NAME")
            self.config("getNamedFlag", name=args[0])
        elif command == "storage":
            if len(args) > 1:
                need(1, "[APPLIANCE]")
            if args:
                self.config("getStorageMetricsForAppliance", appliance=args[0])
            else:
                self.config("getStorageMetrics")
        elif command == "report":
            if not args or args[0] not in REPORTS or len(args) > 2:
                die(
                    "usage: report never-connected|disconnected|paused|silent [LIMIT]|lost-connections [LIMIT]"
                )
            call, takes_limit = REPORTS[args[0]]
            if len(args) == 2 and not takes_limit:
                die(f"report {args[0]} takes no LIMIT")
            if takes_limit:
                self.config(call, limit=args[1] if len(args) == 2 else "50")
            else:
                self.config(call)


CONFIG_COMMANDS = frozenset(
    [
        "status",
        "typeinfo",
        "details",
        "stores",
        "policies",
        "policy",
        "flags",
        "flag",
        "typeinfo-keys",
        "info",
        "appliances",
        "versions",
        "report",
        "storage",
        "metrics",
        "instance-metrics",
    ]
)


def run(
    argv: list[str],
    env: dict[str, str] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    site_file: Path | None = None,
    allow_loopback: bool = False,
    fetcher=None,
) -> int:
    """Run one command line. `site_file`, `allow_loopback` and `fetcher` exist for the tests; the command line
    never sets them, and nothing in the environment can."""
    env = dict(os.environ) if env is None else env
    out, err = out or sys.stdout, err or sys.stderr
    try:
        return _run(argv, env, out, err, site_file, allow_loopback, fetcher)
    except Fail as exc:
        if exc.code == 2 and str(exc) == USAGE:
            err.write(USAGE)
        else:
            err.write(f"archiver.py: {exc}\n")
        return exc.code


def _run(argv, env, out, err, site_file, allow_loopback, fetcher) -> int:
    as_json, max_points, archiver = False, DEFAULT_MAX_POINTS, "acc"
    pos: list[str] = []
    args = list(argv)
    while args:
        arg = args.pop(0)
        if arg == "--json":
            as_json = True
        elif arg == "--archiver":
            value = args.pop(0) if args else ""
            if not ARCHIVER_RE.match(value):
                die(
                    "--archiver needs a name such as acc or csx (see the archivers command)"
                )
            archiver = value
        elif arg == "--max-points":
            value = args.pop(0) if args else ""
            if not re.fullmatch(r"[1-9][0-9]*", value):
                die("--max-points needs a positive integer")
            if int(value) < 3:
                die("--max-points must be at least 3")
            max_points = int(value)
        elif arg in ("-h", "--help"):
            out.write(USAGE)
            return 0
        else:
            pos.append(arg)
    if max_points > HARD_MAX_POINTS:
        die(f"--max-points cannot exceed {HARD_MAX_POINTS}")
    if not pos:
        out.write(USAGE)
        return 0
    command, rest = pos[0], pos[1:]
    site = Site(site_file, allow_loopback)
    if command == "archivers":
        if rest:
            err.write(USAGE)
            return 2
        out.write("\n".join(site.get("ARCHIVER_NAMES", NAMES_RE).split(",")) + "\n")
        return 0
    ctx = Ctx(site, env, out, err)
    if fetcher:
        ctx.fetch = fetcher
    ctx.json, ctx.max_points, ctx.archiver = as_json, max_points, archiver
    known = {
        "search",
        "search-regex",
        "meta",
        "count",
        "get",
        "value-at",
    } | CONFIG_COMMANDS
    if command not in known:
        err.write(f"Unknown command: {command}\n{USAGE}")
        return 2
    # Only a name in the site list is used, for the history commands and the configuration commands
    # alike, so a host (and the token sent to it) always comes from a listed archiver.
    if archiver != "acc" and archiver not in site.get("ARCHIVER_NAMES", NAMES_RE).split(
        ","
    ):
        die(f"unknown archiver '{archiver}'; run the archivers command for the names")
    if command in CONFIG_COMMANDS:
        ctx.cmd_config(command, rest)
        return 0
    if archiver == "acc":
        ctx.base = site.url("ARCHIVER_URL")
    else:
        ctx.base = site.url(f"ARCHIVER_URL_{archiver.upper()}")
    if command in ("search", "search-regex"):
        ctx.cmd_search(command, rest)
    elif command == "meta":
        ctx.cmd_meta(rest)
    elif command == "count":
        ctx.cmd_count(rest)
    elif command == "value-at":
        ctx.cmd_value_at(rest)
    else:
        ctx.cmd_get(rest)
    return 0


def main() -> None:
    try:
        code = run(sys.argv[1:])
        sys.stdout.flush()
    except BrokenPipeError:
        code = 0
    except KeyboardInterrupt:
        code = 130
    sys.exit(code)


if __name__ == "__main__":
    main()
