#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only NSLS-II facility API helper: anonymous GET requests to a fixed list of paths.

The site file and the HTTP requests come from the shared library in skills/_lib (see its docstring for what it
guarantees); no credential is ever sent. This script adds the API part: the commands, the checks on their arguments
(made before the site file is read or any request is built) and the retries for the routes that fail now and then.
It replaces nsls2api.sh and keeps its commands, arguments, output and exit codes.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

# The site URL is a bare https host under .bnl.gov (no path), so a local edit cannot send requests elsewhere.
API_URL_RE = re.compile(r"https://[a-z0-9-]+(\.[a-z0-9-]+)*\.bnl\.gov")
NAME = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
)  # beamline, facility, cycle, username
ID = re.compile(r"[0-9]{1,10}")  # proposal id, SAF id
COUNT = re.compile(r"[0-9]{1,4}")  # recent-proposals count
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+")
RETRY_PAUSE = 1  # seconds between attempts
REQUEST_TIMEOUT = 30  # seconds for one request, the answer included
BODY_SHOWN = 500  # characters of an error body that are printed


class Kind(NamedTuple):
    label: str  # how the argument is named in the error message
    pattern: re.Pattern[str]
    in_path: (
        str  # what the argument may look like once it is in the path (the allow list)
    )


BEAMLINE = Kind("beamline name", NAME, r"[A-Za-z0-9][A-Za-z0-9._-]*")
FACILITY = Kind("facility", NAME, r"[A-Za-z0-9][A-Za-z0-9._-]*")
CYCLE = Kind("cycle", NAME, r"[A-Za-z0-9][A-Za-z0-9._-]*")
PROPOSAL = Kind("proposal id", ID, r"[0-9]+")
SAF = Kind("SAF id", ID, r"[0-9]+")
USERNAME = Kind("username", NAME, r"[A-Za-z0-9][A-Za-z0-9._-]*")
EMAIL_KIND = Kind("e-mail", EMAIL, r"[A-Za-z0-9._~%-]+")  # percent-encoded in the path


class Command(NamedTuple):
    path: str  # `{}` stands for an argument, in order
    args: tuple[Kind, ...] = ()
    tries: int = 1  # attempts in all, after a server error or a failed connection


COMMANDS = {
    "stats": Command("/v1/stats"),
    "about": Command("/v1/about"),
    "beamlines": Command("/v1/beamlines"),
    "openapi": Command("/openapi.json"),  # served at the root, not under /v1
    "beamline": Command("/v1/beamline/{}", (BEAMLINE,)),
    "detectors": Command("/v1/beamline/{}/detectors", (BEAMLINE,)),
    "services": Command("/v1/beamline/{}/services", (BEAMLINE,)),
    "directory-skeleton": Command("/v1/beamline/{}/directory-skeleton", (BEAMLINE,)),
    "facility-cycles": Command("/v1/facility/{}/cycles", (FACILITY,)),
    "current-cycle": Command("/v1/facility/{}/cycles/current", (FACILITY,)),
    "cycle-proposals": Command("/v1/facility/{}/cycle/{}/proposals", (FACILITY, CYCLE)),
    "cycle-details": Command("/v1/facility/{}/cycle/{}/details", (FACILITY, CYCLE)),
    "proposal": Command("/v1/proposal/{}", (PROPOSAL,)),
    "proposal-users": Command("/v1/proposal/{}/users", (PROPOSAL,)),
    "proposal-pi": Command("/v1/proposal/{}/principal-investigator", (PROPOSAL,)),
    "proposal-usernames": Command("/v1/proposal/{}/usernames", (PROPOSAL,)),
    "proposal-directories": Command("/v1/proposal/{}/directories", (PROPOSAL,)),
    "proposal-by-saf": Command("/v1/proposal/saf/{}", (SAF,)),
    # these routes intermittently return HTTP 500 on the first call
    "person-username": Command("/v1/person/username/{}", (USERNAME,), tries=3),
    "data-session": Command("/v1/data-session/{}", (USERNAME,), tries=3),
    "person-email": Command("/v1/person/email/{}", (EMAIL_KIND,), tries=3),
}
RECENT = Command("/v1/proposals/recent/{}")  # recent-proposals COUNT [--beamline B]
COMMISSIONING = Command(
    "/v1/proposals/commissioning"
)  # commissioning [--beamline B] [--facility F]
OPTIONS = {
    "recent-proposals": {"--beamline": BEAMLINE},
    "commissioning": {"--beamline": BEAMLINE, "--facility": FACILITY},
}

USAGE = """\
Usage: nsls2api.py COMMAND [arguments]   (read-only, anonymous GET requests only)
  stats                                  about                       openapi
  beamlines                              beamline NAME
  detectors NAME                         services NAME
  directory-skeleton NAME
  facility-cycles FACILITY               current-cycle FACILITY
  cycle-proposals FACILITY CYCLE         cycle-details FACILITY CYCLE
  proposal ID                            proposal-users ID
  proposal-pi ID                         proposal-usernames ID
  proposal-directories ID                proposal-by-saf SAFID
  recent-proposals COUNT [--beamline B]
  commissioning [--beamline B] [--facility F]
  person-username USERNAME               person-email EMAIL
  data-session USERNAME
"""


def usage_error(message: str = "") -> lib.Exit:
    return lib.Exit(2, f"{message}\n{USAGE}".strip() if message else USAGE.rstrip())


def check(kind: Kind, value: str) -> str:
    if not kind.pattern.fullmatch(value) or ".." in value:
        lib.die(f"invalid {kind.label}: {value}", 2)
    return value


def build_request(
    command: str, args: list[str]
) -> tuple[Command, str, list[tuple[str, str]]]:
    """Check the arguments and return the command, its path and its query parameters. Nothing is sent."""
    if command in OPTIONS:
        spec = RECENT if command == "recent-proposals" else COMMISSIONING
        path = spec.path
        if command == "recent-proposals":
            if not args:
                raise usage_error()
            path = path.format(check(Kind("count", COUNT, ""), args[0]))
            args = args[1:]
        params: list[tuple[str, str]] = []
        while args:
            option = args[0]
            if option not in OPTIONS[command]:
                lib.die(f"unknown option: {option}", 2)
            if len(args) < 2:
                lib.die(f"{option} needs a value", 2)
            params.append((option[2:], check(OPTIONS[command][option], args[1])))
            args = args[2:]
        return spec, path, params
    spec = COMMANDS[command]
    if len(args) != len(spec.args):
        raise usage_error()
    values = [check(kind, value) for kind, value in zip(spec.args, args)]
    if spec.args == (EMAIL_KIND,):
        values = [quote(values[0], safe="")]
    return spec, spec.path.format(*values), []


def allowed_paths() -> list[re.Pattern[str]]:
    """The only paths a request may use: every command's path, with its arguments as they may look in a path."""
    out = []
    for spec in [*COMMANDS.values(), RECENT, COMMISSIONING]:
        parts = spec.path.split("{}")
        kinds = [k.in_path for k in spec.args] or [r"[0-9]+"] * (len(parts) - 1)
        pattern = re.escape(parts[0]) + "".join(
            k + re.escape(rest) for k, rest in zip(kinds, parts[1:])
        )
        out.append(re.compile(pattern))
    return out


def fetch(
    client: lib.Client, path: str, params: list[tuple[str, str]], tries: int
) -> lib.Reply:
    """GET with up to `tries` attempts in all, one second apart, after a server error, a time out or a failed
    connection. A 4xx answer is never retried, and neither is a 3xx or 4xx status whose body was cut short: that is
    an answer, not a transport problem."""
    for attempt in range(1, tries + 1):
        try:
            reply = client.get(path, params, REQUEST_TIMEOUT)
        except (lib.RequestFailed, lib.Unreachable) as exc:
            if attempt == tries or 300 <= exc.seen < 500:
                raise
        else:
            if reply.status < 500 or attempt == tries:
                return reply
        client.clock.sleep(RETRY_PAUSE)
    raise AssertionError("not reached")


def cut_short(message: str, seen: int) -> str:
    """A failure message, saying which status the API had already sent when there was one."""
    return f"{message}; the API had answered HTTP {seen}." if seen else f"{message}."


def show(reply: lib.Reply) -> int:
    """Print a 2xx answer, or say what went wrong. Returns the exit code."""
    if 200 <= reply.status < 300:
        if reply.body:
            try:
                lib.dump(json.loads(reply.body))
            except ValueError:
                print(reply.body)
        return 0
    lib.warn(f"HTTP {reply.status} from the API.")
    detail = None
    try:
        value = json.loads(reply.body).get("detail")
        detail = (
            value
            if isinstance(value, str)
            else (None if value is None else json.dumps(value, separators=(",", ":")))
        )
    except (ValueError, AttributeError):
        pass
    if detail:
        lib.warn(detail)
    elif reply.body:
        lib.warn(reply.body[:BODY_SHOWN])
    return 1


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
        if command not in COMMANDS and command not in OPTIONS:
            raise usage_error(f"Unknown command: {command}")
        spec, path, params = build_request(
            command, args
        )  # checked before the site file is read
        where = lib.endpoint(
            lib.SiteFile(site_file), "NSLS2API_URL", token=False, url_pattern=API_URL_RE
        )
        client = lib.Client(
            where,
            clock,
            transport,
            allowed_paths(),
            headers={"Accept": "application/json"},
        )
        try:
            return show(fetch(client, path, params, spec.tries))
        except lib.RequestFailed as exc:
            lib.warn(
                cut_short(
                    "Request timed out before a complete answer was received", exc.seen
                )
            )
            return 1
    except lib.Unreachable as exc:
        lib.warn(cut_short(exc.message or "Request failed", exc.seen))
        return 1
    except lib.Exit as exc:
        if exc.message:
            lib.warn(exc.message)
        return exc.code
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
