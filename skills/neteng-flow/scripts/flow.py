#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only network flow helper (ElastiFlow data in the network engineering Elasticsearch).

The site file, the token and the HTTP requests come from the shared library in skills/_lib (see its docstring for what
it guarantees). It exposes only approved searches: every query is built here from validated parameters, so no query
body, field name, script, URL, path or header can be supplied by the caller. It replaces flow.sh and keeps its
commands, options, output and exit codes (1 for a failure, 2 for a bad argument).
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

URL_RE = re.compile(
    r"https://[a-z0-9-]+(\.[a-z0-9-]+)*\.nsls2\.bnl\.gov"
)  # a bare host: no path
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
GROUP_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
V4_RE = re.compile(r"([0-9]{1,3}\.){3}[0-9]{1,3}(/[0-9]{1,2})?")
V6_RE = re.compile(r"[0-9A-Fa-f:]{2,39}(/[0-9]{1,3})?")
WINDOW_RE = re.compile(r"([0-9]{1,4})([mh])")
MAX_CIDRS = 256
MAX_WINDOW_MIN = 1440
MAX_ANSWER = 4 * 2**20  # a longer answer is refused
SEARCH_PATH = re.compile(r"/[a-z0-9][a-z0-9._-]{0,120}/_search")
ALLOWED = [re.compile(r"/_cluster/health"), SEARCH_PATH]
AS_CAUTION = (
    "A record can carry more than one AS (several networks originate the same prefix), so it counts toward each of "
    "them and the shares can total more than 100 percent."
)
APPROXIMATE = (
    "total_gb is exact. The ranked rows and their shares are estimates: each shard ranks its own top keys, so on a "
    "stream spread over several shards the busiest key can be missed and a key can be undercounted."
)
TOP_FIELDS = {
    "source": ("source.ip", ""),
    "destination": ("destination.ip", ""),
    "src-as": ("flow.src.as.label", AS_CAUTION),
    "dst-as": ("flow.dst.as.label", AS_CAUTION),
    "port": ("flow.server.l4.port.name", ""),
    "protocol": ("network.transport", ""),
    "exporter": ("host.name", ""),
}

USAGE = """\
Usage: flow.py COMMAND [options]      (read-only; one search per run)
  groups                              list the address groups from the site data (no request)
  vantages                            list the vantage points: stream, exporters, sampling (no request)
  health                              cluster health
  top --vantage V --by FIELD [filters] [--window W] [--top N]
        FIELD: source destination src-as dst-as port protocol exporter
  bandwidth --vantage V [filters] [--window W] [--by-exporter] [--points]
filters (each may be repeated, each takes a group name or "internal"):
  --src G        source address in group G         --not-src G   source not in G
  --dst G        destination address in group G    --not-dst G   destination not in G
  --any G        source or destination in G
  --exclude-src ADDR[,ADDR...]   drop flows from these addresses or CIDRs
window: 5m to 24h, for example 15m, 1h (default), 6h, 24h.
Every result names the vantage and its sampling. Never add results from different vantages.
"""


def bad(message: str) -> lib.Exit:
    """A value the caller typed is wrong: exit 2."""
    return lib.Exit(2, message)


def key_of(name: str) -> str:
    """A group or vantage name as it appears in a site file key: upper case, with _ for -."""
    return name.upper().replace("-", "_")


# --- Address ranges ----------------------------------------------------------------------------------------------
def check_cidr(text: str, code: int) -> None:
    """The address and the prefix length must both be valid, so a malformed range is refused here instead of
    failing in the remote query. `code` is 1 for site data and 2 for a value the caller typed."""
    addr, _, prefix = text.partition("/")
    has_prefix = "/" in text
    if ":" in addr:
        if not V6_RE.fullmatch(text):
            raise lib.Exit(code, f"invalid address range: {text}")
        try:
            ipaddress.IPv6Address(addr)
        except ValueError:
            raise lib.Exit(code, f"invalid address range: {text}") from None
        if has_prefix and int(prefix) > 128:
            raise lib.Exit(code, f"invalid prefix length: {text}")
    else:
        if not V4_RE.fullmatch(text) or any(
            int(octet) > 255 for octet in addr.split(".")
        ):
            raise lib.Exit(code, f"invalid address range: {text}")
        if has_prefix and int(prefix) > 32:
            raise lib.Exit(code, f"invalid prefix length: {text}")


def csv_ranges(csv: str, code: int) -> list[str]:
    """The sorted, de-duplicated address ranges of a comma separated list, each checked."""
    items = csv.split(",")
    if items and items[-1] == "":
        items.pop()
    if len(items) > MAX_CIDRS:
        raise lib.Exit(code, f"too many address ranges (more than {MAX_CIDRS})")
    found = set()
    for item in items:
        item = item.replace(" ", "")
        if item:
            check_cidr(item, code)
            found.add(item)
    return sorted(found)


class Site:
    """The site file, with the flow keys: address groups and vantage points."""

    def __init__(self, site_file: Path | None):
        self.file = lib.SiteFile(site_file)

    def get(self, key: str, pattern: str) -> str:
        return self.file.get(key, re.compile(pattern))

    def has(self, key: str) -> bool:
        return key in self.file.values

    def ranges(self, key: str) -> list[str]:
        """The ranges of a site value. An empty group is refused: it would let a --not-src filter exclude nothing."""
        found = csv_ranges(self.get(key, r"[0-9A-Fa-f.:/, -]*"), 1)
        if not found:
            raise lib.Exit(
                1, f"{key} in {self.file.path} has no address ranges; refusing to run."
            )
        return found

    def group(self, name: str) -> list[str]:
        """The ranges of a group, or the union of the internal groups."""
        if not GROUP_RE.fullmatch(name):
            raise bad(f"invalid group name: {name}")
        if name == "internal":
            names = self.get("FLOW_INTERNAL_GROUPS", r"[a-z0-9,-]+").split(",")
            return sorted(
                {r for g in names for r in self.ranges(f"FLOW_RANGES_{key_of(g)}")}
            )
        key = f"FLOW_RANGES_{key_of(name)}"
        if not self.has(key):
            raise bad(f"unknown group: {name} (run: flow.py groups)")
        return self.ranges(key)

    def vantage(self, name: str) -> Vantage:
        if not GROUP_RE.fullmatch(name):
            raise bad(f"invalid vantage: {name}")
        key = key_of(name)
        if not self.has(f"FLOW_VANTAGE_{key}_STREAM"):
            raise bad(f"unknown vantage: {name} (run: flow.py vantages)")
        stream = self.get(f"FLOW_VANTAGE_{key}_STREAM", r"[a-z0-9][a-z0-9._-]{0,120}")
        sampling = int(self.get(f"FLOW_VANTAGE_{key}_SAMPLING", r"[1-9][0-9]{0,5}"))
        hosts = self.get(f"FLOW_VANTAGE_{key}_HOSTS", r"[A-Za-z0-9._,-]+").split(",")
        for host in hosts:
            if host and not NAME_RE.fullmatch(host):
                raise lib.Exit(1, f"Site data holds an invalid exporter name: {host}")
        return Vantage(stream, [h for h in hosts if h], sampling)


class Vantage(NamedTuple):
    stream: str
    hosts: list[str]
    sampling: int


# --- Commands that need no request -------------------------------------------------------------------------------
def list_groups(site: Site) -> None:
    values = site.file.values
    for key in sorted(k for k in values if k.startswith("FLOW_RANGES_")):
        count = len([item for item in values[key].split(",") if item])
        name = key[len("FLOW_RANGES_") :].lower().replace("_", "-")
        print(f"{name:<18} {count:>3} ranges")
    if "FLOW_INTERNAL_GROUPS" in values:
        print(f"{'internal':<18} = {values['FLOW_INTERNAL_GROUPS']}")


def list_vantages(site: Site) -> None:
    values = site.file.values
    for key in sorted(k for k in values if re.fullmatch(r"FLOW_VANTAGE_.*_STREAM", k)):
        name = key[len("FLOW_VANTAGE_") : -len("_STREAM")]
        sampling = values.get(f"FLOW_VANTAGE_{name}_SAMPLING", "")
        shown = "unsampled" if sampling == "1" else f"1 in {sampling or '?'}"
        hosts = values.get(f"FLOW_VANTAGE_{name}_HOSTS") or "?"
        print(
            f"{name.lower().replace('_', '-'):<18} stream={values[key]} exporters={hosts} sampling={shown}"
        )


# --- The search --------------------------------------------------------------------------------------------------
class Options(NamedTuple):
    vantage: str
    by: str
    window: str
    top: int
    by_exporter: bool
    points: bool
    src: list[list[str]]
    dst: list[list[str]]
    any: list[list[str]]
    not_src: list[list[str]]
    not_dst: list[list[str]]
    exclude_src: list[str]


def parse_options(site: Site, args: list[str]) -> Options:
    """The options of top and bandwidth. A group is looked up as it is read, so a bad one is reported first."""
    vantage = by = ""
    window = "1h"
    top = "10"
    by_exporter = points = False
    groups: dict[str, list[list[str]]] = {
        "--src": [],
        "--dst": [],
        "--any": [],
        "--not-src": [],
        "--not-dst": [],
    }
    exclude: set[str] = set()
    args = list(args)
    while args:
        option = args.pop(0)
        if option == "--by-exporter":
            by_exporter = True
            continue
        if option == "--points":
            points = True
            continue
        needs = {
            "--vantage": "a value",
            "--by": "a value",
            "--window": "a value",
            "--top": "a value",
        }
        if option in groups:
            needs[option] = "a group"
        elif option == "--exclude-src":
            needs[option] = "addresses"
        if option not in needs:
            raise bad(f"unknown option: {option}")
        if not args:
            raise bad(f"{option} needs {needs[option]}")
        value = args.pop(0)
        if option == "--vantage":
            vantage = value
        elif option == "--by":
            by = value
        elif option == "--window":
            window = value
        elif option == "--top":
            top = value
        elif option == "--exclude-src":
            exclude.update(csv_ranges(value, 2))
        else:
            groups[option].append(site.group(value))
    if not vantage:
        raise bad("--vantage is required (run: flow.py vantages)")
    if not re.fullmatch(r"[0-9]{1,2}", top) or not 1 <= int(top) <= 50:
        raise bad("--top must be 1 to 50")
    if any(len(g) > 4 for g in groups.values()):
        raise bad("at most 4 of each filter")
    if len(exclude) > MAX_CIDRS:
        raise bad(f"too many excluded address ranges (more than {MAX_CIDRS})")
    return Options(
        vantage, by, window, int(top), by_exporter, points,
        groups["--src"], groups["--dst"], groups["--any"], groups["--not-src"], groups["--not-dst"], sorted(exclude),
    )  # fmt: skip


def window_minutes(window: str) -> int:
    match = WINDOW_RE.fullmatch(window)
    if not match:
        raise bad(f"invalid window: {window} (use 5m to 24h, for example 1h)")
    minutes = int(match.group(1)) * (60 if match.group(2) == "h" else 1)
    if not 5 <= minutes <= MAX_WINDOW_MIN:
        raise bad("window must be between 5m and 24h")
    return minutes


def terms(field: str, values: list[str]) -> dict[str, Any]:
    return {"terms": {field: values}}


def search_query(
    range_: dict[str, Any], hosts: list[str], options: Options, aggs: dict[str, Any]
) -> dict[str, Any]:
    """Exporters are matched by their exact name, or by that name followed by a dot (the same host written as a full
    domain name). A plain prefix would also take router-10 for router-1."""
    should = [
        clause
        for h in hosts
        for clause in ({"term": {"host.name": h}}, {"prefix": {"host.name": h + "."}})
    ]
    filters: list[dict[str, Any]] = [
        {"range": {"@timestamp": range_}},
        {"bool": {"should": should, "minimum_should_match": 1}},
    ]
    filters += [terms("source.ip", g) for g in options.src]
    filters += [terms("destination.ip", g) for g in options.dst]
    filters += [
        {
            "bool": {
                "should": [terms("source.ip", g), terms("destination.ip", g)],
                "minimum_should_match": 1,
            }
        }
        for g in options.any
    ]
    must_not = [terms("source.ip", g) for g in options.not_src] + [
        terms("destination.ip", g) for g in options.not_dst
    ]
    if options.exclude_src:
        must_not.append(terms("source.ip", options.exclude_src))
    return {
        "size": 0,
        "track_total_hits": False,
        "query": {"bool": {"filter": filters, "must_not": must_not}},
        "aggs": aggs,
    }


def sum_bytes() -> dict[str, Any]:
    return {"sum": {"field": "network.bytes"}}


def histogram(interval: str, first: str, last: str) -> dict[str, Any]:
    return {
        "date_histogram": {
            "field": "@timestamp",
            "fixed_interval": interval,
            "min_doc_count": 0,
            "extended_bounds": {"min": first, "max": last},
        },
        "aggs": {"bytes": sum_bytes()},
    }


# --- Rounding as jq does it --------------------------------------------------------------------------------------
def num(value: float) -> float | int:
    """A number as jq prints it: a whole number without a decimal point."""
    return int(value) if value == int(value) else value


def rounded(value: float, digits: int) -> float | int:
    """Round half up to `digits` decimals (jq's round), for the non-negative values here."""
    scale = 10**digits
    return num(math.floor(value * scale + 0.5) / scale)


# --- Requests ----------------------------------------------------------------------------------------------------
def request(
    client: lib.Client,
    path: str,
    body: dict[str, Any] | None = None,
    params: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """One search or health request. No retries: a failure is reported."""
    data = None if body is None else json.dumps(body, separators=(",", ":")).encode()
    try:
        status, text, _ = client.get(path, params or (), None, data)
    except lib.RequestFailed:
        raise lib.Exit(
            1, "Request failed before a complete answer was received (it timed out)."
        ) from None
    except lib.Unreachable as exc:
        raise lib.Exit(
            1, f"Request failed before a complete answer was received. {exc.message}"
        ) from None
    if status == 429:
        raise lib.Exit(
            1,
            "The service is rate limiting requests (HTTP 429). Wait and try once more later; do not loop.",
        )
    if len(text.encode()) > MAX_ANSWER:
        raise lib.Exit(
            1,
            "Request failed before a complete answer was received: the answer is larger than 4 MiB.",
        )
    if not 200 <= status < 300:
        reason = ""
        try:
            error = json.loads(text).get("error")
            if isinstance(error, dict):
                reason = str(error.get("reason") or error.get("type") or "")[:300]
        except (ValueError, AttributeError):
            pass
        raise lib.Exit(1, f"HTTP {status} from the flow service.\n{reason}")
    try:
        parsed = json.loads(text)
    except ValueError:
        raise lib.Exit(1, "The flow service sent something that is not JSON.") from None
    return parsed if isinstance(parsed, dict) else {}


def run_search(
    client: lib.Client, site: Site, command: str, options: Options, now: int
) -> dict[str, Any]:
    minutes = window_minutes(options.window)
    # From here on use the checked value, not the text that was typed: the query and the result show the window
    # that passed the limit.
    window = f"{minutes // 60}h" if minutes % 60 == 0 else f"{minutes}m"
    vantage = site.vantage(options.vantage)
    interval, step = (
        ("1m", 60) if minutes <= 60 else ("5m", 300) if minutes <= 360 else ("15m", 900)
    )
    covers = first = last = ""
    # bandwidth divides each bucket's bytes by the bucket length, so a bucket the window only partly covers would
    # give a wrong rate. Its window therefore runs from fixed whole-bucket boundaries on this host's clock (chrony
    # synced), ending at the last complete bucket and holding as many whole buckets as fit in the requested window;
    # the mean divides by exactly that duration. top has no buckets and uses the server's own clock.
    if command == "bandwidth":
        end = now // step * step
        window_seconds = minutes * 60 // step * step
        start = end - window_seconds
        range_: dict[str, Any] = {
            "gte": start * 1000,
            "lt": end * 1000,
            "format": "epoch_millis",
        }
        covers = f"{lib.iso_sec(start * 10**9)} to {lib.iso_sec(end * 10**9)}"
        # First and last bucket start, so the histograms also list quiet buckets at either end of the window.
        first = lib.iso_sec(start * 10**9)[:-1] + ".000Z"
        last = lib.iso_sec((end - step) * 10**9)[:-1] + ".000Z"
    else:
        window_seconds = minutes * 60
        range_ = {"gte": f"now-{minutes}m", "lte": "now"}
    caution = ""
    if command == "top":
        if options.by not in TOP_FIELDS:
            raise bad(
                "--by must be one of: source destination src-as dst-as port protocol exporter"
            )
        field, caution = TOP_FIELDS[options.by]
        aggs: dict[str, Any] = {
            "total": sum_bytes(),
            "by": {"terms": {"field": field, "size": options.top, "order": {"bytes": "desc"}}, "aggs": {"bytes": sum_bytes()}},
        }  # fmt: skip
    else:
        if options.by:
            raise bad("--by is only for top")
        if options.by_exporter:
            # One filter per configured exporter instead of a terms aggregation: terms ranks the top keys of each
            # shard separately and can leave out some of a key's records, which would understate its rates. A filter
            # counts every matching record exactly.
            if len(vantage.hosts) > 10:
                raise lib.Exit(
                    1,
                    "This vantage lists more than 10 exporters; --by-exporter is not offered for it.",
                )
            per_host = {
                h: {"bool": {"should": [{"term": {"host.name": h}}, {"prefix": {"host.name": h + "."}}], "minimum_should_match": 1}}
                for h in vantage.hosts
            }  # fmt: skip
            hist = histogram(interval, first, last)
            aggs = {
                "by": {
                    "filters": {"filters": per_host},
                    "aggs": {"total": sum_bytes(), "t": hist},
                }
            }
        else:
            aggs = {"total": sum_bytes(), "t": histogram(interval, first, last)}
    query = search_query(range_, vantage.hosts, options, aggs)
    answer = request(client, f"/{vantage.stream}/_search", query, [("timeout", "45s")])
    return summarise(
        answer,
        command,
        options,
        vantage,
        window,
        covers,
        caution,
        interval,
        step,
        window_seconds,
    )


def summarise(
    answer: dict[str, Any],
    command: str,
    options: Options,
    vantage: Vantage,
    window: str,
    covers: str,
    caution: str,
    interval: str,
    step: int,
    window_seconds: int,
) -> dict[str, Any]:
    error = answer.get("error")
    if error:
        reason = (
            error.get("reason") or error.get("type")
            if isinstance(error, dict)
            else error
        )
        raise lib.Exit(1, f"The search failed: {str(reason)[:300]}")
    warning = ""
    if answer.get("timed_out"):
        warning = "The search timed out, so these numbers are partial."
    elif (answer.get("_shards") or {}).get("failed", 0) > 0:
        warning = "Some shards failed, so these numbers are partial."
    sampling = (
        "unsampled"
        if vantage.sampling == 1
        else f"sampled 1 in {vantage.sampling}: byte counts are scaled estimates"
    )
    common: dict[str, Any] = {
        "vantage": options.vantage,
        "stream": vantage.stream,
        "sampling": sampling,
        "window": window,
        "filters": {
            "src_groups": len(options.src),
            "dst_groups": len(options.dst),
            "any_groups": len(options.any),
            "not_src_groups": len(options.not_src),
            "not_dst_groups": len(options.not_dst),
            "excluded_sources": len(options.exclude_src),
        },
    }  # fmt: skip
    if covers:
        common["covers_utc"] = covers
    if warning:
        common["warning"] = warning
    if caution:
        common["caution"] = caution
    common["note"] = (
        "Figures are for this vantage only. Do not add them to figures from another vantage."
    )
    aggregations = answer.get("aggregations") or {}
    if command == "top":
        total = (aggregations.get("total") or {}).get("value") or 0
        rows = [
            {
                "key": b.get("key"),
                "gb": rounded(b["bytes"]["value"] / 1e9, 2),
                "share_percent": num(
                    math.floor(b["bytes"]["value"] / total * 1000 + 0.5) / 10
                )
                if total > 0
                else 0,
            }
            for b in (aggregations.get("by") or {}).get("buckets", [])
        ]
        return {
            **common,
            "approximate": APPROXIMATE,
            "total_gb": rounded(total / 1e9, 2),
            "rows": rows,
        }

    def stats(buckets: list[dict[str, Any]], total: float | None) -> dict[str, Any]:
        mbps = [b["bytes"]["value"] * 8 / step / 1e6 for b in buckets]
        out: dict[str, Any] = {
            "peak_mbps": rounded(max(mbps, default=0), 1),
            "mean_mbps": rounded((total or 0) * 8 / window_seconds / 1e6, 1),
            "buckets": len(buckets),
        }
        if options.points:
            out["points"] = [
                {"t": lib.iso_sec(int(b["key"]) // 1000 * 10**9), "mbps": rounded(v, 1)}
                for b, v in zip(buckets, mbps)
            ]
        return out

    if "by" in aggregations:
        series = [
            {"exporter": name, **stats(entry["t"]["buckets"], entry["total"]["value"])}
            for name, entry in aggregations["by"]["buckets"].items()
        ]
    else:
        series = [stats(aggregations["t"]["buckets"], aggregations["total"]["value"])]
    return {**common, "interval": interval, "series": series}


def run(
    argv: list[str],
    site_file: Path | None = None,
    transport: lib.Transport | None = None,
    clock: lib.Clock | None = None,
) -> int:
    """Run one command and return the exit code. `site_file`, `transport` and `clock` are for the tests only."""
    try:
        if not argv or argv[0] in ("-h", "--help"):
            print(USAGE, end="")
            return 0
        command, args = argv[0], argv[1:]
        if command not in ("groups", "vantages", "health", "top", "bandwidth"):
            lib.warn(USAGE.rstrip())
            raise bad(f"Unknown command: {command}")
        site = Site(site_file)
        if command == "groups":
            list_groups(site)
            return 0
        if command == "vantages":
            list_vantages(site)
            return 0
        clock = clock or lib.Clock()
        where = lib.endpoint(
            site.file, "KIBANA_NETENG_URL", "KIBANA_NETENG_ROLE", url_pattern=URL_RE
        )
        client = lib.Client(
            where, clock, transport, ALLOWED, headers={"Accept": "application/json"},
            forbidden_note=", or this host is not an allowed caller",
        )  # fmt: skip
        if command == "health":
            if args:
                raise bad("health takes no arguments")
            health = request(client, "/_cluster/health")
            keys = (
                "cluster_name",
                "status",
                "number_of_nodes",
                "number_of_data_nodes",
                "unassigned_shards",
                "active_shards_percent_as_number",
            )
            lib.dump({k: health.get(k) for k in keys})
            return 0
        options = parse_options(site, args)
        lib.dump(run_search(client, site, command, options, clock.now_ns() // 10**9))
    except lib.Exit as exc:
        if exc.message:
            lib.warn(exc.message)
        return exc.code
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
