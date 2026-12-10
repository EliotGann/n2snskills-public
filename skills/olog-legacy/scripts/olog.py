#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only helper for the NSLS-II accelerator and beamline legacy Olog (olog-service, GlassFish).

The site file and the HTTP requests come from the shared library in skills/_lib (see its docstring for what it
guarantees). The accelerator logbook takes no credential. A beamline logbook is read through the token route
(OLOG_API_URL_<BL>, the user's Entra token, role Olog.Read) when the site file describes it, and from its own address
(OLOG_URL_<BL>, no credential, only from the beamline's own network) with --direct or when the site file has no token
route. It only sends GET requests to the fixed /resources paths below. The service also
has write routes (POST, PUT, DELETE); this script never uses them. Every entry search is bounded: it always sends a
limit, because the server has no limit of its own and would return every match. It replaces olog.sh and keeps its
commands, arguments, output (tables and --json) and exit codes.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

DEFAULT_LIMIT = 20  # entries per page unless --limit is given
HARD_LIMIT = 200  # --limit can never exceed this
MAX_BYTES = 2 * 2**20  # a longer answer is refused
NAMES_RE = re.compile(r"[a-z0-9,]+")
OLOG_RE = re.compile(r"[a-z0-9]{1,8}")
TIME_RE = re.compile(
    r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(\.\d+)?(Z|[+-]\d\d:?\d\d)"
)
ATTR_RE = re.compile(r"[A-Za-z0-9_ -]+\.[A-Za-z0-9_ -]+")
ID_RE = re.compile(r"[1-9][0-9]{0,11}")
COUNT_RE = re.compile(r'<logs count="([0-9]+)"')
ATTACHMENT_RE = re.compile(
    r"<contentType>([^<]*)</contentType><fileName>([^<]*)</fileName><fileSize>([0-9]*)</fileSize>"
)
# every path the script may request, below /resources
PATHS = [
    re.compile(r"/resources/(logbooks|tags|properties|logs)"),
    re.compile(r"/resources/logs/[1-9][0-9]{0,11}"),
    re.compile(r"/resources/attachments/[1-9][0-9]{0,11}"),
]

USAGE = """\
Usage: olog.py [--olog NAME] [--json] COMMAND [arguments]
  ologs                               names that --olog accepts
  logbooks | tags | properties        names defined on the server
  count  [FILTERS]                    number of entries that match
  search [FILTERS] [--limit N] [--page P] [--sort created|modified|eventStart]
                                      matching entries, newest first (default 20, at most 200)
  get ID                              one entry in full
  attachments ID                      file names, types, sizes and URLs of an entry's attachments

--olog NAME: acc (the accelerator, default) or a beamline code such as csx; see ologs.
--direct: read a beamline logbook from its own address with no token (works only from the beamline's own network).

FILTERS
  --logbook NAME                      entries in this logbook (exact name, or * and ? wildcards)
  --property NAME                     entries that have this property
  --attr PROP.ATTR=VALUE              entries whose property attribute matches, e.g. Shift.Id=77481
  --since TIME  --until TIME          created time window, RFC3339 UTC, e.g. 2026-10-24T00:00:00Z
  --tag NAME | --text WORDS | --owner USER
                                      at most ONE of these three per query (see the skill)
--text WORDS matches anywhere in the entry text unless it contains * or ?.
Output is TSV (get: text); --json prints the raw JSON.
"""


def die(message: str) -> lib.Exit:
    return lib.Exit(2, f"olog.py: {message}")


class Options(NamedTuple):
    json: bool = False
    olog: str = "acc"
    direct: bool = False
    limit: int = DEFAULT_LIMIT
    page: int = 1
    sort: str = ""
    logbook: str = ""
    property: str = ""
    attr: str = ""
    since: int | None = None
    until: int | None = None
    tag: str = ""
    text: str = ""
    owner: str = ""
    filters: int = 0  # how many of the filters were given
    exclusive: int = 0  # how many of --tag, --text and --owner


def epoch(text: str) -> int:
    """RFC 3339 to whole seconds, which is what the server expects for start and end."""
    match = TIME_RE.fullmatch(text)
    if not match:
        raise die(f"time must be RFC3339, e.g. 2026-10-24T12:00:00Z (got: {text})")
    year, month, day, hour, minute, second, _fraction, zone = match.groups()
    zone = (
        "+00:00"
        if zone == "Z"
        else (zone if ":" in zone else zone[:3] + ":" + zone[3:])
    )
    try:
        moment = datetime.fromisoformat(
            f"{year}-{month}-{day}T{hour}:{minute}:{second}{zone}"
        )
    except ValueError:
        raise die(f"invalid time: {text}") from None
    return int(moment.timestamp())


def check_val(name: str, value: str) -> str:
    """Free-text values are URL-encoded on the way out; this only keeps them short and printable."""
    if (
        not value
        or len(value) > 200
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise die(f"{name} must be 1-200 printable characters")
    return value


def parse_options(argv: list[str]) -> tuple[Options, list[str]]:
    """Options may come anywhere among the positional arguments. Returns the options and the positionals."""
    values: dict[str, Any] = {}
    positional: list[str] = []
    filters = exclusive = 0
    args = list(argv)

    def value_of(option: str) -> str:
        if not args:
            raise die(f"{option} needs a value")
        return args.pop(0)

    while args:
        arg = args.pop(0)
        if arg == "--json":
            values["json"] = True
        elif arg == "--direct":
            values["direct"] = True
        elif arg == "--olog":
            name = value_of(arg)
            if not OLOG_RE.fullmatch(name):
                raise die(
                    "--olog needs a name such as acc or csx (see the ologs command)"
                )
            values["olog"] = name
        elif arg == "--limit":
            text = value_of(arg)
            if not re.fullmatch(r"[1-9][0-9]*", text):
                raise die("--limit needs a positive integer")
            if len(text) > 3 or int(text) > HARD_LIMIT:
                raise die(f"--limit cannot exceed {HARD_LIMIT}")
            values["limit"] = int(text)
        elif arg == "--page":
            text = value_of(arg)
            if not re.fullmatch(r"[1-9][0-9]{0,5}", text):
                raise die("--page needs a positive integer")
            values["page"] = int(text)
        elif arg == "--sort":
            text = value_of(arg)
            if text not in ("created", "modified", "eventStart"):
                raise die("--sort must be created, modified or eventStart")
            values["sort"] = text
        elif arg in ("--logbook", "--property", "--tag", "--text", "--owner"):
            values[arg[2:]] = check_val(arg, value_of(arg))
            filters += 1
            exclusive += arg in ("--tag", "--text", "--owner")
        elif arg == "--attr":
            text = value_of(arg)
            if "=" not in text or not ATTR_RE.fullmatch(text.split("=", 1)[0]):
                raise die("--attr must look like PROPERTY.ATTRIBUTE=VALUE")
            check_val("--attr", text.split("=", 1)[1])
            values["attr"] = text
            filters += 1
        elif arg in ("--since", "--until"):
            values[arg[2:]] = epoch(value_of(arg))
            filters += 1
        elif arg in ("-h", "--help"):
            print(USAGE, end="")
            raise lib.Exit(0)
        elif arg.startswith("-"):
            raise die(f"unknown option: {arg}")
        else:
            positional.append(arg)
    return Options(**values, filters=filters, exclusive=exclusive), positional


# --- Output helpers ----------------------------------------------------------------------------------------------
def arr(value: Any) -> list[Any]:
    """The server's JSON writes a one-element list as a plain object in some places."""
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def text_of(value: Any) -> str:
    """A value as jq prints it inside a string: text as it is, null as empty in a table and null in a sentence."""
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def field(value: Any) -> str:
    """One table cell, as jq's @tsv writes it."""
    cell = "" if value is None else text_of(value)
    return (
        cell.replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def row(*cells: Any) -> str:
    return "\t".join(field(cell) for cell in cells)


def when(millis: Any) -> str:
    return (
        lib.iso_sec(int(millis // 1000) * 10**9)
        if isinstance(millis, (int, float))
        else ""
    )


def names(items: Any) -> list[str]:
    """The `name` of each item of a list, where a missing name is empty."""
    return [
        text_of(item.get("name") or "") for item in arr(items) if isinstance(item, dict)
    ]


def error_text(body: str) -> str:
    """One line of readable text from an HTML or XML error page."""
    heading = re.search(r"<h1>([^<]*)", body)
    description = re.search(r"<b>description</b>([^<]*)", body)
    parts = (heading.group(1) if heading else "") or "no error text"
    return parts + (
        f" ({description.group(1)[:300]})"
        if description and description.group(1)
        else ""
    )


# --- Requests ----------------------------------------------------------------------------------------------------
def fetch(
    client: lib.Client, path: str, accept: str, params: list[tuple[str, str]]
) -> str:
    """GET one Olog path; refuse HTTP errors, redirects, slow answers and oversized bodies."""
    client.headers["Accept"] = accept
    try:
        status, body, _ = client.get(f"/resources{path}", params)
    except lib.RequestFailed:
        raise die("Olog request failed: the request timed out") from None
    except lib.Unreachable as exc:
        raise die(f"Olog request failed: {exc.message}") from None
    if len(body.encode()) > MAX_BYTES:
        raise die(
            f"response exceeded the {MAX_BYTES // 1024} KiB cap; use a smaller --limit or narrower filters"
        )
    if status >= 400:
        if client.where.token_file is not None:
            # An authenticated request: print no text from the server, in case it echoes the request headers.
            raise die(f"Olog request failed (HTTP {status})")
        message = error_text(body)
        if message == "no error text":
            message = body[:300] or message
        raise die(f"Olog request failed (HTTP {status}): {message}")
    if not 200 <= status < 300:
        raise die(
            f"Olog answered HTTP {status} instead of 2xx (a 3xx is a redirect, such as a login page; "
            "redirects are not followed)"
        )
    return body


TOKEN_ROUTE_KEYS = (
    "OLOG_API_TOKEN",
    "OLOG_API_ROLE",
    "OLOG_API_TOKEN_SUBPATH",
    "OLOG_API_TOKEN_HELPER",
)


def beamline_client(
    site: lib.SiteFile,
    options: Options,
    clock: lib.Clock | None,
    transport: lib.Transport | None,
) -> tuple[lib.Endpoint, lib.Client]:
    """The endpoint and client for a beamline logbook: the token route unless --direct is given or the site file
    does not describe it (then the beamline's own address, which only answers on the beamline's network)."""
    suffix = options.olog.upper()
    api_key = f"OLOG_API_URL_{suffix}"
    if not options.direct and api_key in site.values and all(
        key in site.values for key in TOKEN_ROUTE_KEYS
    ):  # fmt: skip
        where = lib.endpoint(
            site,
            api_key,
            "OLOG_API_ROLE",
            subpath_key="OLOG_API_TOKEN_SUBPATH",
            helper_key="OLOG_API_TOKEN_HELPER",
            scope_key="",
        )
        # Every token message, the 401 one included, names the helper and the mount the session needs.
        where = where._replace(
            ask_user=f"{where.ask_user} and start the session with --n2c-token {site.get('OLOG_API_TOKEN')}"
        )
        direct = "; if this session is on the beamline's own network, --direct reads it without a token"
        client = lib.Client(
            where,
            clock,
            transport,
            PATHS,
            token_label="Olog",
            token_messages={
                "missing": f"Olog token missing. {{ask}} (do not try to sign in yourself){direct}.",
                "unreadable": f"Olog token unreadable. {{ask}} (do not try to sign in yourself){direct}.",
                "expired": f"Olog token expired or about to expire. {{ask}}{direct}.",
            },
        )
        return where, client
    where = lib.endpoint(site, f"OLOG_URL_{suffix}", token=False)
    return where, lib.Client(where, clock, transport, PATHS)


def build_query(options: Options, now: int) -> list[tuple[str, str]]:
    """The query for count and search. The end of the window is always sent: with no start or end the server adds
    no time test at all, and a future event time (--sort eventStart) would match."""
    params: list[tuple[str, str]] = []
    if options.logbook:
        params.append(("logbook", options.logbook))
    if options.property:
        params.append(("property", options.property))
    if options.attr:
        key, value = options.attr.split("=", 1)
        params.append((key, value))  # a property attribute name is the parameter name
    if options.since is not None:
        params.append(("start", str(options.since)))
    params.append(("end", str(options.until if options.until is not None else now)))
    if options.tag:
        params.append(("tag", options.tag))
    if options.owner:
        params.append(("owner", options.owner))
    if options.text:
        # Without * or ? the server matches the whole entry text, so wrap plain words.
        plain = "*" not in options.text and "?" not in options.text
        params.append(("search", f"*{options.text}*" if plain else options.text))
    if options.sort:
        params.append(("sort", options.sort))
    if options.owner:
        # Measured: the server matches an owner against every saved version of an entry, so entries that
        # someone else edited later are included and the owner column shows the current version.
        lib.warn(
            "# --owner matches any version of an entry, so the owner column can show someone else (the last editor)"
        )
    return params


def count_entries(client: lib.Client, params: list[tuple[str, str]]) -> int:
    """Total matches. The XML form carries a count attribute that the JSON form lacks; limit=1 keeps it small."""
    body = fetch(
        client, "/logs", "application/xml", [*params, ("limit", "1"), ("page", "1")]
    )
    match = COUNT_RE.search(body)
    if not match:
        raise die("the server did not return a match count")
    return int(match.group(1))


def parse_json(body: str) -> Any:
    try:
        return json.loads(body)
    except ValueError:
        raise die("the server did not return JSON") from None


# --- Commands ----------------------------------------------------------------------------------------------------
def cmd_list(client: lib.Client, options: Options, command: str) -> None:
    data = parse_json(fetch(client, f"/{command}", "application/json", []))
    if options.json:
        lib.dump(data)
        return
    key = {"logbooks": "logbook", "tags": "tag", "properties": "property"}[command]
    items = (
        [item for item in arr(data.get(key)) if isinstance(item, dict)]
        if isinstance(data, dict)
        else []
    )
    if command == "logbooks":
        print(row("name", "owner", "state", "id"))
        for item in items:
            print(
                row(
                    item.get("name"),
                    item.get("owner") or "",
                    item.get("state"),
                    text_of(item.get("id")),
                )
            )
    elif command == "tags":
        print(row("name", "state", "id"))
        for item in items:
            print(row(item.get("name"), item.get("state"), text_of(item.get("id"))))
    else:
        print(row("name", "attributes", "id"))
        for item in items:
            attributes = item.get("attributes") or {}
            print(
                row(
                    item.get("name"),
                    ",".join(sorted(attributes)),
                    text_of(item.get("id")),
                )
            )


def cmd_search(client: lib.Client, options: Options, now: int) -> None:
    params = build_query(options, now)
    total = count_entries(client, params)
    if total == 0:
        if options.json:
            print("[]")
        lib.warn("# 0 entries match")
        return
    body = fetch(
        client,
        "/logs",
        "application/json",
        [*params, ("limit", str(options.limit)), ("page", str(options.page))],
    )
    data = parse_json(body) if body else []
    entries = arr(data)
    if not entries:
        if options.json:
            print("[]")
        lib.warn(
            f"# no entries on page {options.page}: {total} match, {options.limit} per page"
        )
        return
    if options.json:
        lib.dump(data)
    else:
        print(row("id", "created (UTC)", "owner", "logbooks", "tags", "text"))
        for entry in entries:
            first = text_of(entry.get("description") or "").split("\n")[0]
            first = first.replace("\t", " ").replace("\r", " ")[:120]
            print(
                row(
                    text_of(entry.get("id")),
                    when(entry.get("createdDate")),
                    entry.get("owner") or "",
                    ",".join(names(entry.get("logbooks"))),
                    ",".join(names(entry.get("tags"))),
                    first,
                )
            )
    first_number = (options.page - 1) * options.limit + 1
    last_number = first_number + len(entries) - 1
    more = (
        f"; --page {options.page + 1} for the next {options.limit}"
        if last_number < total
        else ""
    )
    lib.warn(f"# entries {first_number}-{last_number} of {total}, newest first{more}")


def cmd_get(client: lib.Client, options: Options, entry_id: str) -> None:
    if not ID_RE.fullmatch(entry_id):
        raise die("ID must be a positive integer")
    try:
        body = fetch(client, f"/logs/{entry_id}", "application/json", [])
    except lib.Exit as exc:
        if (
            exc.code == 1
        ):  # a token problem or a refused answer, not a missing entry: say it as it is
            raise
        lib.warn(exc.message or "")
        lib.warn(
            "olog.py: for an ID that does not exist the server answers 500; check the ID with search."
        )
        raise lib.Exit(2) from None
    data = parse_json(body)
    if options.json:
        lib.dump(data)
        return
    properties = []
    for prop in arr(data.get("properties")):
        attributes = prop.get("attributes") or {}
        pairs = ", ".join(f"{k}={text_of(v)}" for k, v in attributes.items())
        properties.append(f"{prop.get('name') or ''}({pairs})")
    lines = [
        f"id: {text_of(data.get('id'))}",
        f"created: {when(data.get('createdDate'))}",
        f"modified: {when(data.get('modifiedDate'))}",
        f"owner: {data.get('owner') or ''}",
        f"source: {data.get('source') or ''}",
        f"level: {data.get('level') or ''}",
        f"logbooks: {', '.join(names(data.get('logbooks')))}",
        f"tags: {', '.join(names(data.get('tags')))}",
        f"properties: {'; '.join(properties)}",
        f"attachments: {len(arr(data.get('attachments')))}",
        "",
        text_of(data.get("description") or ""),
    ]
    print("\n".join(lines))


ENTITIES = (
    ("&lt;", "<"),
    ("&gt;", ">"),
    ("&quot;", '"'),
    ("&apos;", "'"),
    ("&amp;", "&"),
)


def clean(text: str) -> str:
    """The five XML entities undone, then control characters (but not tab or newline) removed."""
    for entity, char in ENTITIES:
        text = text.replace(entity, char)
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)


def cmd_attachments(
    client: lib.Client, options: Options, entry_id: str, base: str
) -> None:
    if not ID_RE.fullmatch(entry_id):
        raise die("ID must be a positive integer")
    # The JSON form of this endpoint drops the file details, so read the XML form.
    body = fetch(client, f"/attachments/{entry_id}", "application/xml", [])
    found = []
    for chunk in body.split("</attachment>"):
        matches = ATTACHMENT_RE.findall(chunk)
        if matches:
            content_type, name, size = matches[-1]
            found.append((clean(name), clean(content_type), size))
    if not found:
        lib.warn(f"# entry {entry_id} has no attachments")
        if options.json:
            print("[]")
        return
    rows = [
        (
            name,
            ctype,
            size,
            f"{base}/resources/attachments/{entry_id}/{quote(name, safe='')}",
        )
        for name, ctype, size in found
    ]
    if options.json:
        lib.dump(
            [
                {"fileName": n, "contentType": c, "fileSize": int(s), "url": u}
                for n, c, s, u in rows
            ]
        )
    else:
        print("file\tcontent type\tbytes\turl")
        for cells in rows:
            print("\t".join(cells))


def run(
    argv: list[str],
    site_file: Path | None = None,
    transport: lib.Transport | None = None,
    clock: lib.Clock | None = None,
) -> int:
    """Run one command and return the exit code. `site_file`, `transport` and `clock` are for the tests only."""
    try:
        options, positional = parse_options(argv)
        if not positional:
            print(USAGE, end="")
            return 0
        command, args = positional[0], positional[1:]
        if options.exclusive > 1:
            raise die(
                "use at most one of --tag, --text and --owner: the server ORs them, so the result would grow "
                "instead of narrow. Filter the other one yourself in the output."
            )
        if (
            options.since is not None
            and options.until is not None
            and options.since > options.until
        ):
            raise die("--since must not be after --until")
        if command not in ("count", "search") and (
            options.filters
            or options.limit != DEFAULT_LIMIT
            or options.page != 1
            or options.sort
        ):
            raise die(
                "filters, --limit, --page and --sort only apply to count and search"
            )
        site = lib.SiteFile(site_file)
        if command == "ologs":
            if args:
                raise lib.Exit(2, USAGE.rstrip())
            print("\n".join(site.get("OLOG_NAMES", NAMES_RE).split(",")))
            return 0
        if command not in (
            "logbooks",
            "tags",
            "properties",
            "count",
            "search",
            "get",
            "attachments",
        ):
            raise lib.Exit(2, f"Unknown command: {command}\n{USAGE}".rstrip())
        if options.olog == "acc":
            where = lib.endpoint(site, "OLOG_URL", token=False)
            client = lib.Client(where, clock, transport, PATHS)
        else:
            # Only a name in the site list is used, so the key and host always come from the site file.
            if options.olog not in site.get("OLOG_NAMES", NAMES_RE).split(","):
                raise die(
                    f"unknown olog '{options.olog}'; run the ologs command for the names"
                )
            where, client = beamline_client(site, options, clock, transport)
        if command in ("logbooks", "tags", "properties"):
            if args:
                raise lib.Exit(2, USAGE.rstrip())
            cmd_list(client, options, command)
        elif command in ("count", "search"):
            if args:
                raise lib.Exit(2, USAGE.rstrip())
            now = (clock or lib.Clock()).now_ns() // 10**9
            if command == "count":
                print(count_entries(client, build_query(options, now)))
            else:
                cmd_search(client, options, now)
        else:
            if len(args) != 1:
                raise lib.Exit(2, USAGE.rstrip())
            if command == "get":
                cmd_get(client, options, args[0])
            else:
                cmd_attachments(client, options, args[0], where.base)
    except lib.Exit as exc:
        if exc.message:
            lib.warn(exc.message)
        return exc.code
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
