#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only Mimir helper: GET requests to a fixed list of Prometheus API paths.

The site file, the token and the HTTP requests come from the shared library in skills/_lib (see its docstring for
what it guarantees). This script adds the Mimir part: the approved paths and the commands that use them. It replaces
mimir.sh and keeps its commands, arguments, output and exit codes.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

# target -> (site file key of its URL, API prefix, site file key of its role)
TARGETS = {
    "mimir": ("MIMIR_URL", "/prometheus/api/v1", "MIMIR_ROLE"),
    "neteng": ("PROMETHEUS_NETENG_URL", "/api/v1", "MIMIR_ROLE"),
    "agents": ("MIMIR_AGENTS_URL", "/prometheus/api/v1", "MIMIR_AGENTS_ROLE"),
}
LABEL_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class Command(NamedTuple):
    path: str  # after the API prefix; `{label}` is the first argument
    required: tuple[
        str, ...
    ] = ()  # request parameters filled from the arguments, in order
    optional: tuple[str, ...] = ()  # the same, when given


COMMANDS = {
    "query": Command("/query", ("query",), ("time",)),
    "range": Command("/query_range", ("query", "start", "end", "step"), ("limit",)),
    "exemplars": Command("/query_exemplars", ("query", "start", "end")),
    "series": Command("/series", ("match[]", "start", "end")),
    "labels": Command("/labels", (), ("start", "end")),
    "values": Command("/label/{label}/values", ("label",), ("start", "end")),
    "metadata": Command("/metadata", (), ("metric", "limit")),
    "buildinfo": Command("/status/buildinfo"),
    "card-names": Command(
        "/cardinality/label_names", (), ("selector", "count_method", "limit")
    ),
    "active-series": Command("/cardinality/active_series", ("selector",)),
}
CARDINALITY_ONLY = (
    "card-names",
    "card-values",
    "active-series",
)  # the Mimir cardinality API

# the agents route allows only the query, label, series and metadata paths
NOT_AVAILABLE = {
    "neteng": ("the neteng Prometheus", CARDINALITY_ONLY),
    "agents": ("the agents Mimir", (*CARDINALITY_ONLY, "buildinfo")),
}

USAGE = """\
Usage: mimir.py [--target mimir|neteng|agents] COMMAND [arguments]
  --target neteng queries the network Prometheus (default: mimir); the card-names, card-values
  and active-series commands are not available there.
  --target agents queries the coding agent usage metrics (role AgentAudit.Read); the cardinality
  commands and buildinfo are not available there.
  query QUERY [TIME]                    range QUERY START END STEP [LIMIT]
  exemplars QUERY START END              series MATCHER START END
  labels [START] [END]                   values LABEL [START] [END]
  metadata [METRIC] [LIMIT]              buildinfo
  card-names [SELECTOR] [COUNT_METHOD] [LIMIT]
  card-values LABEL [LABEL ...] [-- SELECTOR [COUNT_METHOD] [LIMIT]]
  active-series SELECTOR
"""


def allowed_paths(prefix: str) -> list[re.Pattern[str]]:
    """The only paths a request may use: every command's path under the API prefix."""
    paths = [spec.path for spec in COMMANDS.values()] + ["/cardinality/label_values"]
    return [
        re.compile(re.escape(prefix + p).replace(r"\{label\}", LABEL_RE.pattern))
        for p in paths
    ]


def usage_error(message: str = "") -> lib.Exit:
    return lib.Exit(2, f"{message}\n{USAGE}".strip() if message else USAGE.rstrip())


def label_name(text: str) -> str:
    if not LABEL_RE.fullmatch(text):
        lib.die(f"invalid label name: {text}", 2)
    return text


def card_values(args: list[str]) -> tuple[str, list[tuple[str, str]]]:
    """card-values LABEL [LABEL ...] [-- SELECTOR [COUNT_METHOD] [LIMIT]]"""
    if "--" in args:
        split = args.index("--")
        labels, rest = args[:split], args[split + 1 :]
    else:
        labels, rest = args, []
    if not labels:
        lib.die("card-values requires at least one label name", 2)
    params = [("label_names[]", label_name(label)) for label in labels]
    params += [
        (key, value)
        for key, value in zip(("selector", "count_method", "limit"), rest)
        if value
    ]
    return "/cardinality/label_values", params


def build_request(command: str, args: list[str]) -> tuple[str, list[tuple[str, str]]]:
    """The path (after the API prefix) and the parameters for a command and its arguments."""
    if command == "card-values":
        if not args:
            raise usage_error()
        return card_values(args)
    spec = COMMANDS[command]
    if len(args) < len(spec.required):
        raise usage_error()
    path = spec.path
    names = [*spec.required, *spec.optional]
    given = zip(names, args)
    # a required argument is always sent; an optional one only when it is not empty
    params = [(name, value) for name, value in given if value or name in spec.required]
    if "{label}" in path:
        path = path.format(label=label_name(args[0]))
        params = params[1:]
    return path, params


def run(
    argv: list[str],
    site_file: Path | None = None,
    transport: lib.Transport | None = None,
    clock: lib.Clock | None = None,
) -> int:
    """Run one command and return the exit code. `site_file`, `transport` and `clock` are for the tests only."""
    try:
        args = list(argv)
        target = "mimir"
        if args[:1] == ["--target"]:
            if len(args) < 2:
                raise usage_error("--target requires mimir, neteng or agents")
            target, args = args[1], args[2:]
        if target not in TARGETS:
            raise usage_error(f"Invalid target: {target} (use mimir, neteng or agents)")
        if not args or args[0] in ("-h", "--help"):
            print(USAGE, end="")
            return 0
        command, args = args[0], args[1:]
        if command not in COMMANDS and command != "card-values":
            raise usage_error(f"Unknown command: {command}")
        if target in NOT_AVAILABLE and command in NOT_AVAILABLE[target][1]:
            lib.die(f"{command} is not available on {NOT_AVAILABLE[target][0]}", 2)
        path, params = build_request(command, args)
        url_key, prefix, role_key = TARGETS[target]
        where = lib.endpoint(lib.SiteFile(site_file), url_key, role_key)
        client = lib.Client(where, clock, transport, allowed_paths(prefix))
        try:
            lib.dump(client.get_json(prefix + path, params))
        except lib.RequestFailed as exc:
            lib.show_failure(exc, "Mimir")
    except lib.Exit as exc:
        if exc.message:
            lib.warn(exc.message)
        return exc.code
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
