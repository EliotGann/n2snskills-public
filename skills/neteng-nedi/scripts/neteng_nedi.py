#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only NeDi helper for the opencode sandbox.

NeDi is the network engineering discovery database: devices, ports, links, VLANs, and the switch port each MAC address
was last seen on. This script sends only GET requests to `/query.php` on the `neteng-nedi` host named in the site file.
HAProxy there checks the user's Entra access token and its Network.Read role, limits the request shape, and adds the
read-only NeDi account itself, so no NeDi credential exists on this machine. The token is the Observability token the
user refreshes on the host; it is read into memory, sent in a header, and never printed, put on a command line or
written anywhere. Redirects are not followed.

Every request is built here from checked values: a fixed table list, fixed columns per table, and values that match a
strict pattern. There is no way to pass a free-form query. NeDi returns every column of a table, and the `devices`
table holds SNMP community strings, so every command prints only an allow-list of columns and a last filter drops any
column whose name looks like a credential. Output is JSON.
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import datetime as dt
import difflib
import ipaddress
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zoneinfo
from pathlib import Path

LOOPBACK = re.compile(
    r"^http://127\.0\.0\.1:[0-9]{2,5}$"
)  # tests only: a fake server on this machine
SITE_LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=([A-Za-z0-9._:/=,@ -]*)$")
SITE_URL_RE = re.compile(r"^https://[a-z0-9-]+(\.[a-z0-9-]+)*\.nsls2\.bnl\.gov$")
SITE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
DEVICE_PREFIX_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,15}$")
SITE_SUBPATH_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
SITE_FILE_DEFAULT = Path("/etc/opencode/skills/_site/nsls2.env")
JWT_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
TOKEN_MARGIN = 120  # seconds: a token that expires sooner is treated as expired
TIMEZONE = zoneinfo.ZoneInfo("America/New_York")

DEVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")  # an exact device name
WORD_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._:/ -]{0,59}$"
)  # part of a name, port, alias, location or type
VLAN_RE = re.compile(r"^[0-9]{1,4}$")
MAC_RE = re.compile(r"^[0-9a-f]{12}$")
Q_LIMIT = 200  # characters of the encoded filter that HAProxy accepts

MAX_REQUESTS = 6  # per run; a command needing more is a sign to narrow the question
WIDE_BUDGET = 8  # where, port and inventory combine several tables
MAC_PROBES = 3  # where: looking for MACs that start with what was typed, on top of the command's own requests
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
FETCH_CAP = 500  # rows fetched when a filter has to be applied here instead of in NeDi
PAUSE = 0.2
RESPONSE_LIMIT = 4_194_304

# Tables HAProxy lets through, and the columns a filter or sort may use. `users`, `configs` and the rest are not here.
TABLES: dict[str, tuple[str, ...]] = {
    "devices": (
        "device",
        "devip",
        "location",
        "type",
        "vendor",
        "serial",
        "lastdis",
        "firstdis",
    ),
    "interfaces": ("device", "ifname", "alias", "ifstat", "pvid", "lastchg", "comment"),
    "nodes": ("mac", "device", "ifname", "vlanid", "lastseen", "firstseen"),
    "nodarp": ("mac", "nodip", "aname"),
    "links": ("device", "neighbor", "nbrifname", "linkdesc"),
    "modules": ("device", "serial", "model", "slot"),
    "vlans": ("device", "vlanid"),
    "networks": ("device", "ifip"),
    "iftrack": ("mac", "device", "ifname", "vlanid", "ifupdate"),
    "iptrack": ("mac", "nodip", "arpdevice", "ipupdate"),
    "nodnd": ("mac", "nddevice", "nodip6"),
    "events": ("source", "class", "level", "time", "device", "info"),
}
# Added to the proxy list after the first release; until that change is deployed the proxy answers 403 for them.
LATER_TABLES = ("iftrack", "iptrack", "nodnd", "events")
OPERATORS = ("=", "LIKE", ">", "<")

# Columns that are printed, per table. Anything else NeDi returns, including a credential column that a later NeDi
# version might add, is dropped.
SHOW: dict[str, tuple[str, ...]] = {
    "devices": (
        "device",
        "devip",
        "type",
        "vendor",
        "devos",
        "location",
        "serial",
        "devgroup",
        "firstdis",
        "lastdis",
    ),
    "device": (
        "device",
        "devip",
        "type",
        "vendor",
        "devos",
        "bootimage",
        "description",
        "location",
        "contact",
        "serial",
        "sysobjid",
        "snmpversion",
        "devgroup",
        "stack",
        "cfgstatus",
        "cfgchange",
        "cpu",
        "temp",
        "totmac",
        "totarp",
        "firstdis",
        "lastdis",
    ),
    "interfaces": (
        "ifname",
        "alias",
        "ifstat",
        "speed",
        "duplex",
        "pvid",
        "iftype",
        "poe",
        "inerr",
        "outerr",
        "indis",
        "outdis",
        "lastchg",
    ),
    "nodes": (
        "mac",
        "device",
        "ifname",
        "vlanid",
        "oui",
        "nodesc",
        "firstseen",
        "lastseen",
    ),
    "nodarp": ("mac", "nodip", "aname", "arpdevice", "arpifname", "srvos", "ipupdate"),
    "links": (
        "device",
        "ifname",
        "neighbor",
        "nbrifname",
        "bandwidth",
        "linktype",
        "linkdesc",
        "nbrvlanid",
        "time",
    ),
    "modules": (
        "device",
        "slot",
        "modclass",
        "moddesc",
        "model",
        "serial",
        "hw",
        "fw",
        "sw",
    ),
    "vlans": ("device", "vlanid", "vlanname"),
    "networks": ("device", "ifname", "ifip", "prefix", "vrfname"),
    "iftrack": ("mac", "device", "ifname", "vlanid", "ifupdate"),
    "iptrack": ("mac", "nodip", "arpdevice", "arpifname", "ipupdate"),
    "events": ("time", "level", "class", "source", "device", "info"),
    "nodnd": (
        "mac",
        "nodip6",
        "aaaaname",
        "nddevice",
        "ndifname",
        "srv6os",
        "ip6update",
    ),
}
TIME_FIELDS = {
    "firstdis",
    "lastdis",
    "cfgchange",
    "firstseen",
    "lastseen",
    "lastchg",
    "ipupdate",
    "ifupdate",
    "time",
    "ip6update",
}
IPV6_SITE_NOTE = "NeDi covers the whole laboratory, so an IPv6 address can belong to another network; the site notes say where this site uses IPv6."
IPV6_NOTE = (
    "IPv6 addresses cannot be searched through this route (NeDi stores them in a form it cannot match); look the host up "
    "by MAC address instead: `where MAC` lists its IPv6 addresses."
)
# Per-interface change since NeDi's previous discovery of the device, under clearer names.
LAST_CYCLE = {
    "in_bytes_last": "dinoct",
    "out_bytes_last": "doutoct",
    "in_errors_last": "dinerr",
    "out_errors_last": "douterr",
    "in_discards_last": "dindis",
    "out_discards_last": "doutdis",
}
# NeDi event levels (the NeDi guide). An acknowledged event has its level divided by 10.
EVENT_LEVELS = {
    30: "other",
    50: "info",
    100: "notice",
    150: "warning",
    200: "alert",
    250: "critical",
}
LEVEL_FILTER = {name: level for level, name in EVENT_LEVELS.items()}
_QUOTED = r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'"  # a quoted value; a backslash escapes the next character
_SECRET_WORDS = r"communit(?:y|ies)|passw(?:or)?d|secret|token|api[_-]?key"
# `password: value` and `password=value`: the whole value is masked, to the end of the line when it is not quoted,
# because where a value with spaces or commas ends cannot be known. `login: name` is masked here too.
SECRET_FIELD = re.compile(
    r"(?i)\b(" + _SECRET_WORDS + r"|login)\b(\s+(?:string|name))?"
    r"(\s*[=:]\s*)(?:" + _QUOTED + r"|(?!\s*\[redacted\])[^\n]*)"
)
# `community string public`: no separator, so the next word is the value (but never the word "string" itself).
SECRET_PHRASE = re.compile(
    r"(?i)\b(" + _SECRET_WORDS + r")\b(\s+string)?"
    r"(\s+)(?!string\b|\[redacted\]|[=:])(" + _QUOTED + r"|\S+)"
)
SINCE_RE = re.compile(r"^([0-9]{1,3})([hd])$")
IP_FIELDS = {"devip", "nodip", "ifip"}
# The last line of defence: nothing with one of these words in its name is ever printed, whatever the allow-list says.
SENSITIVE_KEY = re.compile(
    r"(comm$|pass|secret|token|private|cred|key|^login$)", re.IGNORECASE
)

# ifstat is a bit field. The values below match the NeDi guide (0 admin down, 128 unknown) and the data seen on the
# production server (3 has link speed on most ports, 1 on none); see references/nedi.md.
STATE = {0: "admin-down", 1: "down", 3: "up", 128: "unknown"}
STATE_FILTER = {"up": (3,), "down": (1,), "admin-down": (0,)}


class Fail(Exception):
    """An error for the user (never contains the token)."""

    def __init__(self, message: str = "", optional: bool = False):
        super().__init__(message)
        self.optional = optional  # True only for a table the proxy does not publish yet


# --- Site data and token ----------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Site:
    url: str  # the neteng-nedi host; the token is sent nowhere else
    role: str
    scope: str
    helper: str
    token_file: Path
    network_devices: re.Pattern | None = (
        None  # names of switches, routers and firewalls; optional site key
    )


def _site_path() -> Path:
    """The site file: next to the skills, or at the deployed path. Nothing in the environment can point elsewhere:
    the file decides where the token is sent, so only the two places the deployment writes are read."""
    candidates = [
        Path(__file__).resolve().parent.parent.parent / "_site" / "nsls2.env",
        SITE_FILE_DEFAULT,
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise Fail(
        "The site file nsls2.env is missing: the site data for these skills is not deployed here. Ask an administrator; "
        "do not guess hosts."
    )


def load_site(env: dict[str, str]) -> Site:
    """Read the site file as data (never run it); every value must match a strict pattern."""
    path = _site_path()
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        found = SITE_LINE.match(line)
        if not found:
            raise Fail(f"Malformed line in {path}; refusing to run.")
        values[found.group(1)] = found.group(2).strip()

    def get(key: str, pattern: re.Pattern | None) -> str:
        value = values.get(key)
        if value is None:
            raise Fail(f"{key} is not set in {path}.")
        if pattern is not None and not pattern.match(value):
            raise Fail(f"{key} in {path} has an unexpected value; refusing to run.")
        return value

    url = get("NEDI_NETENG_URL", None).rstrip("/")
    if not (SITE_URL_RE.match(url) or LOOPBACK.match(url)):
        raise Fail(
            f"NEDI_NETENG_URL in {path} has an unexpected value; refusing to run."
        )
    subpath = get("OBS_TOKEN_SUBPATH", SITE_SUBPATH_RE)
    if ".." in subpath:
        raise Fail(
            f"OBS_TOKEN_SUBPATH in {path} has an unexpected value; refusing to run."
        )
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    creds = Path(env.get("N2SN_CREDS_DIR") or Path(runtime) / "nsls2" / "creds")
    prefixes = values.get("NEDI_NETWORK_DEVICE_PREFIXES", "")
    network_devices = None
    if prefixes:
        names = prefixes.split(",")
        if not all(DEVICE_PREFIX_RE.match(name) for name in names):
            raise Fail(
                f"NEDI_NETWORK_DEVICE_PREFIXES in {path} has an unexpected value; refusing to run."
            )
        network_devices = re.compile(
            "^(?:" + "|".join(re.escape(name) for name in names) + ")[0-9]",
            re.IGNORECASE,
        )
    return Site(
        url=url,
        role=get("NEDI_NETENG_ROLE", SITE_NAME_RE),
        scope=get("OBS_SCOPE", SITE_NAME_RE),
        helper=get("OBS_TOKEN_HELPER", SITE_NAME_RE),
        token_file=creds / subpath,
        network_devices=network_devices,
    )


def jwt_expiry(token: str) -> float | None:
    """The `exp` claim of a token, read without checking the signature (HAProxy checks it)."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
        exp = claims.get("exp")
        return (
            float(exp)
            if isinstance(exp, (int, float)) and not isinstance(exp, bool)
            else None
        )
    except (IndexError, ValueError, TypeError, UnicodeError):
        return None


def load_token(site: Site, sleep=time.sleep) -> tuple[str, float]:
    """The Entra access token from the mounted file, and when it expires. Never printed."""

    def read() -> str | None:
        path = site.token_file
        if path.is_symlink() or not path.is_file():
            return None
        text = "".join(path.read_text().split())
        return text if JWT_RE.match(text) else None

    token = read()
    if token is None:
        sleep(
            0.2
        )  # the host-side refresh rewrites the file in place; it may have been mid-write
        token = read()
    ask = f"Ask the user to run {site.helper} on the host (do not try to sign in yourself)."
    if token is None:
        missing = not site.token_file.exists() or not site.token_file.stat().st_size
        raise Fail(
            f"Observability token {'missing' if missing else 'unreadable'}. {ask}"
        )
    expiry = jwt_expiry(token)
    if expiry is None:
        raise Fail(f"Observability token unreadable. {ask}")
    if time.time() + TOKEN_MARGIN > expiry:
        raise Fail(f"Observability token expired or about to expire. {ask}")
    return token, expiry


# --- Values: checked, converted to what NeDi stores ---------------------------------------------------
def valid(value: str, pattern: re.Pattern, label: str) -> str:
    if not pattern.match(value):
        raise Fail(f"invalid {label}: {value[:40]!r}")
    return value


def ip_to_int(text: str) -> int:
    """NeDi stores IPv4 addresses as integers."""
    try:
        return int(ipaddress.IPv4Address(text.strip()))
    except ValueError:
        raise Fail(
            f"invalid IPv4 address: {text[:40]!r} (IPv6 addresses are not supported)"
        ) from None


def int_to_ip(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    try:
        return str(ipaddress.IPv4Address(value))
    except ValueError:
        return None


def norm_mac(text: str) -> str:
    """NeDi stores a MAC address as 12 hex digits without separators."""
    mac = re.sub(r"[:.\-\s]", "", text.strip()).lower()
    if not MAC_RE.match(mac):
        raise Fail(
            f"invalid MAC address: {text[:40]!r} (use 12 hex digits, with or without : . - separators)"
        )
    return mac


def looks_like_ip(text: str) -> bool:
    return bool(re.match(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}$", text.strip()))


def limited(value: int | None, default: int = DEFAULT_LIMIT) -> int:
    chosen = default if value is None else value
    if chosen < 1:
        raise Fail("the number must be at least 1")
    return min(chosen, MAX_LIMIT)


def when(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return dt.datetime.fromtimestamp(value, TIMEZONE).strftime("%Y-%m-%d %H:%M %Z")


def shape(table: str, row: dict, kind: str | None = None) -> dict:
    """The printed form of one row: allow-listed columns, IPs dotted, times in Eastern, no credential column."""
    out: dict = {}
    for key in SHOW[kind or table]:
        if key not in row or SENSITIVE_KEY.search(key):
            continue
        value = row[key]
        if key in IP_FIELDS:
            value = int_to_ip(value)
        elif key in TIME_FIELDS:
            value = when(value)
        elif key == "ifstat":
            out["state"] = STATE.get(value, f"other({value})")
        elif key == "info" and isinstance(value, str):
            value = mask_text(value)[:300]
        out[key] = value
    return out


def mask_text(text: str) -> str:
    """Second layer for free text from NeDi: the value after a credential-looking word is replaced by [redacted]."""
    text = SECRET_FIELD.sub(
        lambda found: (
            f"{found.group(1)}{found.group(2) or ''}{found.group(3)}[redacted]"
        ),
        text,
    )
    return SECRET_PHRASE.sub(
        lambda found: (
            f"{found.group(1)}{found.group(2) or ''}{found.group(3)}[redacted]"
        ),
        text,
    )


def lldp_names(comment) -> list[str]:
    """The LLDP neighbour names in a port comment (`LLDP:name`, repeated when a port has more than one neighbour)."""
    if not isinstance(comment, str) or not comment.startswith("LLDP:"):
        return []
    return [part.strip()[:80] for part in comment.split("LLDP:") if part.strip()]


def number(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def interface_names(rows: list[dict]) -> dict[int, str]:
    return {
        row["ifidx"]: row["ifname"]
        for row in rows
        if isinstance(row.get("ifidx"), int) and isinstance(row.get("ifname"), str)
    }


def interface_view(row: dict, names: dict[int, str]) -> dict:
    """One port: the printed columns, the LLDP neighbour, the LAG it belongs to, and the change since the last discovery."""
    out = shape("interfaces", row)
    neighbours = lldp_names(row.get("comment"))
    if neighbours:
        out["lldp"] = neighbours[0] if len(neighbours) == 1 else neighbours
    lag = number(row.get("lagidx"))
    if lag > 0:
        out["lag"] = names.get(lag, f"index {lag}")
    for key, column in LAST_CYCLE.items():
        if isinstance(row.get(column), int) and not isinstance(row.get(column), bool):
            out[key] = row[column]
    return out


def untagged_vlan(
    row: dict, by_name: dict, names: dict[int, str]
) -> tuple[int | None, str | None]:
    """A port's untagged VLAN. A LAG member takes the VLAN of its port-channel, where it is configured.

    The second value names the port-channel when that is where the VLAN came from.
    """
    lag = number(row.get("lagidx"))
    parent = by_name.get(names.get(lag)) if lag > 0 else None
    if parent is not None and number(parent.get("pvid")) > 0:
        return parent["pvid"], parent["ifname"]
    pvid = number(row.get("pvid"))
    return (pvid if pvid > 0 else None), None


# --- Request ------------------------------------------------------------------------------------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


class Client:
    """A read-only NeDi client: GET /query.php with a fixed table list, the token in a header only."""

    def __init__(self, site: Site, token: str, expiry: float = 0.0, sleep=time.sleep):
        self._auth = "Bearer " + token
        self._sleep, self.site, self.expiry, self.requests = sleep, site, expiry, 0
        self.budget = MAX_REQUESTS

    def query(
        self,
        table: str,
        cond: tuple[str, str, str] | None = None,
        order: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        """Rows of one table. NeDi allows one condition: column, operator (= LIKE > <), and a value."""
        if table not in TABLES:
            raise Fail(f"refusing a table that is not on the list: {table}")
        parts = [("t", table)]
        if cond:
            column, operator, value = cond
            if column not in TABLES[table] or operator not in OPERATORS:
                raise Fail(
                    f"refusing a filter that is not on the list: {table}.{column} {operator}"
                )
            if not re.match(r"^[A-Za-z0-9._:/ %-]{1,80}$", str(value)):
                raise Fail("invalid filter value")
            if (
                " " in str(value)
            ):  # NeDi rejects a value with a space (ERR400); a space in LIKE text is a wildcard, checked again here
                if operator != "LIKE":
                    raise Fail("a filter value with a space can only be used with LIKE")
                value = re.sub(r" +", "%", str(value).strip())
            parts.append(("q", f"{column} {operator} {value}"))
        if order:
            if (
                not re.match(r"^-?[a-z0-9_]{1,32}$", order)
                or order.lstrip("-") not in TABLES[table]
            ):
                raise Fail(f"refusing to sort {table} by {order}")
            parts.append(("o", order))
        if limit is not None:
            parts.append(("l", str(int(limit))))
        encoded = [(key, urllib.parse.quote(value, safe="")) for key, value in parts]
        if len(dict(encoded).get("q", "")) > Q_LIMIT:
            raise Fail("the filter is too long")
        if self.requests >= self.budget:
            raise Fail(
                f"This command would need more than {self.budget} requests to NeDi. Ask a narrower question."
            )
        if self.requests:
            self._sleep(PAUSE)
        self.requests += 1
        url = f"{self.site.url}/query.php?" + "&".join(
            f"{key}={value}" for key, value in encoded
        )
        request = urllib.request.Request(
            url,
            headers={"Authorization": self._auth, "Accept": "application/json"},
            method="GET",
        )
        try:
            with _opener.open(request, timeout=40) as response:
                raw = response.read(RESPONSE_LIMIT + 1)
        except urllib.error.HTTPError as err:
            raise self._explain(err.code, err.read(65536), table) from None
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            reason = getattr(err, "reason", err)
            raise Fail(
                f"Could not reach NeDi ({type(reason).__name__}). Check the network and the host name."
            ) from None
        if len(raw) > RESPONSE_LIMIT:
            raise Fail(
                "The answer is too large. Ask a narrower question (a filter, or a smaller limit)."
            )
        return self._rows(raw)

    @staticmethod
    def _rows(raw: bytes) -> list[dict]:
        text = raw.decode("utf-8", errors="replace")
        if text.startswith("ERR"):
            code = text[:6]
            if code == "ERR401":
                raise Fail(
                    "NeDi refused the account that the proxy uses (ERR401). Refreshing your own token will not help. "
                    "Tell the user; the administrators of the HAProxy balancers must renew the NeDi account."
                )
            if code == "ERR400":
                raise Fail(
                    "NeDi did not accept the query (ERR400). This is a fault in the skill, not in your request; "
                    "report it with the command you ran."
                )
            raise Fail(f"NeDi reported an error: {mask_text(text)[:120]}")
        try:
            data = json.loads(text)
        except ValueError:
            raise Fail("NeDi sent something that is not JSON.") from None
        if (
            not isinstance(data, list)
            or not data
            or not all(isinstance(row, dict) for row in data)
        ):
            raise Fail("NeDi sent an unexpected answer.")
        return data[1:]  # the first element describes the NeDi host

    def _explain(self, status: int, body: bytes, table: str = "") -> Fail:
        site = self.site
        try:
            error = json.loads(body).get("error")
        except (ValueError, AttributeError):
            error = None
        ask = f"Ask the user to run {site.helper} on the host (do not try to sign in yourself)."
        if status == 401:
            return Fail(f"Token rejected (invalid or expired). {ask}")
        if status == 403 and error == "insufficient_scope":
            return Fail(f"Access denied: the token lacks the {site.scope} scope. {ask}")
        if status == 403 and error == "forbidden":
            return Fail(
                f"Access denied: your account lacks the {site.role} role. Ask an administrator; retrying will not help."
            )
        if status == 403 and table in LATER_TABLES:
            return Fail(
                f"The proxy does not publish the {table} table yet (403): the change that adds it may not be deployed. Tell the "
                "user; do not try another route. (A blocked word in the filter gives the same answer.)",
                optional=True,
            )
        if status == 403:
            return Fail(
                "The proxy refused this request (403): the table, filter or a word in it is not allowed. A device or port "
                "name that contains a blocked SQL word cannot be searched. Report it; retrying will not help."
            )
        if status == 404:
            return Fail(
                "The NeDi route is not served by the proxy (404). It may not be deployed yet; tell the user."
            )
        if status == 405:
            return Fail(
                "The proxy refused the method (405). Only GET is allowed; this is a fault in the skill."
            )
        if status == 429:
            return Fail(
                "The proxy is rate limiting requests (429). Wait and try once later; do not loop."
            )
        if status == 503:
            return Fail(
                "NeDi is unavailable (503): the proxy reports the backend as down. Say so; do not hammer it."
            )
        if 300 <= status < 400:
            return Fail(
                f"The proxy redirected the request ({status}); redirects are not followed. Check NEDI_NETENG_URL."
            )
        return Fail(f"NeDi proxy error {status}.")


# --- Commands -----------------------------------------------------------------------------------------
def summary(rows: list[dict], cap: int) -> dict:
    return {"count": len(rows), "maybe_more": len(rows) >= cap}


def like(value: str) -> tuple[str, str]:
    return ("LIKE", f"%{valid(value, WORD_RE, 'search text')}%")


def contains(row: dict, key: str, text: str) -> bool:
    return text.lower() in str(row.get(key) or "").lower()


def cmd_status(client: Client, args) -> dict:
    client.query("devices", limit=1)
    return {
        "ok": True,
        "role": client.site.role,
        "valid_until": when(client.expiry),
        "note": "NeDi answered a one-row query through the proxy.",
    }


def cmd_devices(client: Client, args) -> dict:
    limit = limited(args.limit)
    filters = {
        "devip": args.ip,
        "device": args.name,
        "location": args.location,
        "type": args.type,
        "vendor": args.vendor,
    }
    given = {key: value for key, value in filters.items() if value}
    if not given:
        raise Fail(
            "give at least one of --name, --ip, --location, --type, --vendor (listing every device is not offered)"
        )
    cond = None
    given_primary = None
    if args.ip:  # an exact IP is the most selective filter; the rest are applied here
        cond = ("devip", "=", str(ip_to_int(args.ip)))
        given.pop("devip")
    else:
        column = next(iter(given))
        text = given.pop(column)
        operator, value = like(text)
        cond = (column, operator, value)
        if " " in text or "_" in text:
            # a space is sent as % and _ is a LIKE wildcard: keep only rows that contain the exact text
            given_primary = (column, text)
    for value in given.values():
        valid(value, WORD_RE, "search text")
    fetch = FETCH_CAP if (given or given_primary) else limit
    order = (("-" if args.desc else "") + args.sort) if args.sort else None
    rows = client.query("devices", cond, order=order, limit=fetch)
    capped = (
        fetch > limit and len(rows) >= fetch
    )  # NeDi stopped at its cap: later rows were never checked
    for column, value in given.items():
        rows = [row for row in rows if contains(row, column, value)]
    if given_primary:
        rows = [
            row for row in rows if contains(row, given_primary[0], given_primary[1])
        ]
    shown = rows[:limit]
    notes = []
    if len(rows) > limit:
        notes.append(f"{len(rows)} matched; showing {limit}")
    if capped:
        notes.append(
            f"NeDi returned its {fetch} row maximum before the other filters were applied, so more matches may exist: narrow the first filter"
        )
    return {
        **summary(shown, limit),
        **({"maybe_more": True} if capped else {}),
        "devices": [shape("devices", row) for row in shown],
        **({"note": "; ".join(notes)} if notes else {}),
    }


def cmd_device(client: Client, args) -> dict:
    name = valid(args.name, DEVICE_RE, "device name")
    rows = client.query("devices", ("device", "=", name), limit=2)
    if not rows:
        return {
            "found": False,
            "note": f"No device named {name}. Names are exact; try `devices --name PART`.",
        }
    modules = client.query(
        "modules", ("device", "=", name), order="slot", limit=MAX_LIMIT
    )
    shown = modules if args.all_modules else modules[:10]
    return {
        "found": True,
        **shape("devices", rows[0], kind="device"),
        "modules": [shape("modules", row) for row in shown],
        "modules_total": len(modules),
        "modules_shown": len(shown),
        "modules_maybe_more": len(modules) >= MAX_LIMIT,
    }


def cmd_interfaces(client: Client, args) -> dict:
    name = valid(args.device, DEVICE_RE, "device name")
    limit = limited(args.limit)
    rows = client.query(
        "interfaces", ("device", "=", name), order="ifname", limit=FETCH_CAP
    )
    names = interface_names(rows)
    totals: dict[str, int] = {}
    for row in rows:
        label = STATE.get(row.get("ifstat"), f"other({row.get('ifstat')})")
        totals[label] = totals.get(label, 0) + 1
    if args.state:
        wanted = STATE_FILTER[args.state]
        rows = [row for row in rows if row.get("ifstat") in wanted]
    if args.port:
        rows = [
            row
            for row in rows
            if contains(row, "ifname", valid(args.port, WORD_RE, "port text"))
        ]
    if args.alias:
        rows = [
            row
            for row in rows
            if contains(row, "alias", valid(args.alias, WORD_RE, "alias text"))
        ]
    shown = rows[:limit]
    return {
        "device": name,
        "ports_by_state": totals,
        "matched": len(rows),
        "shown": len(shown),
        "all_ports_fetched": sum(totals.values()) < FETCH_CAP,
        "interfaces": [interface_view(row, names) for row in shown],
    }


def is_network_device(site: Site, name) -> bool:
    """Whether a neighbour is a switch, router or firewall, by the name prefixes the site file lists (no prefixes, no answer)."""
    return bool(
        site.network_devices
        and isinstance(name, str)
        and site.network_devices.match(name)
    )


PORT_PREFIXES = (
    ("tengigabitethernet", "te"),  # codespell:ignore te
    ("twentyfivegige", "twe"),
    ("hundredgige", "hu"),
    ("gigabitethernet", "gi"),
    ("fastethernet", "fa"),
    ("port-channel", "po"),
    ("portchannel", "po"),
    ("ethernet", "et"),
    ("eth", "et"),
    ("loopback", "lo"),
    ("management", "ma"),
    ("vlan", "vl"),
)
VIRTUAL_PORT = re.compile(
    r"^(po|vl|lo|ma|mgmt|nu|vx|irb|vlan|ae|bme|jsrv|em|fxp|me|null|tunnel|cpu)",
    re.IGNORECASE,
)


def vlan_of(interface) -> int | None:
    """The VLAN in an SVI name: Vl759, vlan22, irb.350."""
    found = re.search(
        r"(?:^|[^A-Za-z])(?:vl|vlan|irb\.)([0-9]{1,4})$",
        str(interface or ""),
        re.IGNORECASE,
    )
    return int(found.group(1)) if found else None


def port_key(text: str) -> str:
    """Compare port names the way people write them: Ethernet1 and Et1 and eth1 are one port."""
    low = re.sub(r"\s+", "", str(text).lower())
    for long, short in PORT_PREFIXES:
        if low.startswith(long):
            return short + low[len(long) :]
    return low


def physical(name: str) -> bool:
    return not VIRTUAL_PORT.match(name) and "." not in name


def is_mac_text(text: str) -> bool:
    return bool(re.fullmatch(r"[0-9A-Fa-f:.\- ]+", text)) and bool(
        MAC_RE.match(re.sub(r"[:.\- ]", "", text).lower())
    )


def fmt_mac(mac: str) -> str:
    return ":".join(mac[i : i + 2] for i in range(0, 12, 2))


MAC_SIX_GROUPS = re.compile(
    r"^[0-9A-Fa-f]{1,2}([:-])(?:[0-9A-Fa-f]{1,2}\1){4}[0-9A-Fa-f]{1,2}$"
)
MAC_CUT_SHORT = re.compile(
    r"^(?:[0-9A-Fa-f]{1,4}(?:[:.\-][0-9A-Fa-f]{1,4}){2,}|[0-9A-Fa-f]{8,11})$"
)


def padded_mac(text: str) -> str | None:
    """`98:b7:85:25:13:0` has six groups: macOS `arp` drops leading zeros, so each group is padded to two digits."""
    text = text.strip()
    if not MAC_SIX_GROUPS.match(text):
        return None
    return "".join(group.zfill(2) for group in re.split(r"[:-]", text)).lower()


def cut_short_mac(text: str) -> str | None:
    """The hex digits of a MAC address that was cut short (8 to 11 digits), or None."""
    text = text.strip()
    if not MAC_CUT_SHORT.match(text):
        return None
    digits = re.sub(r"[^0-9A-Fa-f]", "", text).lower()
    return digits if 8 <= len(digits) <= 11 else None


def mac_candidates(client: Client, digits: str) -> list[dict]:
    """The MACs that start with these hex digits and where NeDi has them (three requests). Candidates, not answers."""
    found: dict[str, dict] = {}
    client.budget += MAC_PROBES  # the probes are extra: a host name that only looks like hex must still be answered
    for table, column, label in (
        ("nodes", "mac", "mac-table"),
        ("nodarp", "mac", "arp"),
        ("links", "nbrifname", "lldp-port-id"),
    ):
        for row in client.query(table, (column, "LIKE", digits + "%"), limit=20):
            mac = row.get(column)
            if not (isinstance(mac, str) and len(mac) == 12 and mac.startswith(digits)):
                continue
            entry = found.setdefault(mac, {"mac": fmt_mac(mac), "seen_in": []})
            entry["seen_in"].append(label)
            if "switch" not in entry and row.get("device") and row.get("ifname"):
                entry["switch"], entry["port"] = row["device"], row["ifname"]
    return sorted(found.values(), key=lambda entry: entry["mac"])[:10]


def best_effort(call):
    """Only a table the proxy does not publish yet may be missing from an answer built from several.

    Any other failure (rate limit, sign-in, network, the request budget) stops the command at once.
    """
    try:
        return call(), None
    except Fail as err:
        if not err.optional:
            raise
        return [], str(err)


def link_location(row: dict, source: str) -> dict:
    out = {
        "switch": row.get("device"),
        "port": row.get("ifname"),
        "source": [source],
        "neighbour": row.get("neighbor"),
        "neighbour_port": row.get("nbrifname") or None,
        **neighbour_details(row.get("linkdesc")),
    }
    if when(row.get("time")):
        out["last_seen"] = when(row.get("time"))
    return out


def node_location(row: dict) -> dict:
    out = {
        "switch": row.get("device"),
        "port": row.get("ifname"),
        "source": ["mac-table"],
        "last_seen": when(row.get("lastseen")),
    }
    if number(row.get("vlanid")) > 0:
        out["vlan"] = row["vlanid"]
    return out


def merge_locations(items: list[dict]) -> list[dict]:
    merged: dict[tuple, dict] = {}
    for item in items:
        if not (
            isinstance(item.get("switch"), str) and isinstance(item.get("port"), str)
        ):
            continue
        key = (item["switch"], item["port"])
        if key not in merged:
            merged[key] = {**item, "source": list(item["source"])}
            continue
        merged[key]["source"] += [
            src for src in item["source"] if src not in merged[key]["source"]
        ]
        for name, value in item.items():
            if name != "source" and merged[key].get(name) is None and value is not None:
                merged[key][name] = value
    return [
        {k: v for k, v in entry.items() if v is not None} for entry in merged.values()
    ]


def address_list(history: list[dict], current: list[dict]) -> list[dict]:
    """Every address a MAC has had, with the VLAN of the interface that learned it, newest first."""
    found: dict[tuple, dict] = {}
    for row in [*history, *current]:
        ip = int_to_ip(row.get("nodip"))
        if not ip:
            continue
        item = found.setdefault(
            (ip, row.get("arpifname")),
            {
                "ip": ip,
                "interface": row.get("arpifname"),
                "vlan": vlan_of(row.get("arpifname")),
                "ts": 0,
                "seen": 0,
            },
        )
        item["seen"] += 1 if row in history else 0
        item["ts"] = max(item["ts"], number(row.get("ipupdate")))
    now = {int_to_ip(row.get("nodip")) for row in current}
    out = []
    for item in sorted(found.values(), key=lambda entry: -entry["ts"]):
        view = {
            "ip": item["ip"],
            "vlan": item["vlan"],
            "interface": item["interface"],
            "last_seen": when(item["ts"]),
            "current": item["ip"] in now,
        }
        if item["seen"]:
            view["times_seen"] = item["seen"]
        out.append({k: v for k, v in view.items() if v is not None})
    return out


def port_detail(row: dict, names: dict[int, str], site: Site) -> dict:
    view = interface_view(row, names)
    out = {
        key: view[key]
        for key in ("alias", "state", "speed", "lag", "lldp")
        if key in view
    }
    neighbours = view.get("lldp")
    first = neighbours[0] if isinstance(neighbours, list) else neighbours
    if is_network_device(site, first):
        out["uplink"] = True
    return {k: v for k, v in out.items() if v not in ("", None)}


def examine_mac(client: Client, mac: str) -> dict:
    """Everything NeDi holds about one MAC address: four tables and the IPv6 neighbours."""
    nodes = client.query("nodes", ("mac", "=", mac), limit=3)
    lldp = client.query(
        "links", ("nbrifname", "=", mac), limit=5
    )  # hosts that send their MAC as the LLDP port ID
    current = client.query("nodarp", ("mac", "=", mac), limit=10)
    history, why_history = best_effort(
        lambda: client.query("iptrack", ("mac", "=", mac), order="-ipupdate", limit=60)
    )
    found6, why_ipv6 = best_effort(
        lambda: client.query("nodnd", ("mac", "=", mac), limit=10)
    )
    ipv6 = [row for row in found6 if not link_local(row.get("nodip6"))]
    return {
        "nodes": nodes,
        "lldp": lldp,
        "current": current,
        "history": history,
        "ipv6": ipv6,
        "omitted": len(found6) - len(ipv6),
        "why_history": why_history,
        "why_ipv6": why_ipv6,
    }


def cmd_where(client: Client, args) -> dict:
    client.budget = WIDE_BUDGET
    target = args.target.strip()
    try:
        ipaddress.IPv6Address(target)
    except ValueError:
        pass
    else:
        raise Fail(IPV6_NOTE)
    notes: list[str] = []
    arp_rows: list[dict] = []
    direct: list[dict] = []
    search_capped = False
    reading = None
    prefix = None
    candidates: list[dict] = []
    if looks_like_ip(target):
        kind = "ip"
        value = str(ip_to_int(target))
        arp_rows = client.query("nodarp", ("nodip", "=", value), limit=10)
        history, why = best_effort(
            lambda: client.query(
                "iptrack", ("nodip", "=", value), order="-ipupdate", limit=20
            )
        )
        if why:
            notes.append(f"ARP history not checked: {why}")
        macs = list(
            dict.fromkeys(
                row["mac"]
                for row in [*arp_rows, *history]
                if isinstance(row.get("mac"), str)
            )
        )
        if not macs:  # data-center hosts have no ARP in NeDi, but their LLDP description carries the management IP
            advertised = re.compile(rf"^IP:{re.escape(target)}(\s|$)")
            direct += [
                link_location(row, "lldp-advertised-ip")
                for row in client.query(
                    "links", ("linkdesc", "LIKE", f"IP:{target}%"), limit=20
                )
                if advertised.match(str(row.get("linkdesc") or ""))
            ]
    elif is_mac_text(target):
        kind, macs = "mac", [norm_mac(target)]
    elif padded_mac(target):
        kind, macs = "mac", [padded_mac(target)]
        typed = re.sub(r"[:-]", "", target.strip()).lower()
        prefix = typed if 8 <= len(typed) <= 11 else None
        reading = f"Read as {fmt_mac(macs[0])}: macOS arp drops leading zeros, so each group was padded to two digits."
    elif (prefix := cut_short_mac(target)) and (
        candidates := mac_candidates(client, prefix)
    ):
        kind, macs = "mac", []
        reading = f"Not a complete MAC address: {len(prefix)} of 12 hex digits."
    elif re.fullmatch(r"[0-9.]+", target):
        raise Fail(f"invalid IPv4 address: {target[:40]!r}")
    else:
        kind = "name"
        words = name_words(target)
        arp_rows = client.query(
            "nodarp", ("aname", "LIKE", "%" + "%".join(words) + "%"), limit=20
        )
        links = client.query(
            "links", ("neighbor", "LIKE", f"%{max(words, key=len)}%"), limit=FETCH_CAP
        )
        search_capped = len(links) >= FETCH_CAP
        direct += [
            link_location(row, "lldp-name")
            for row in links
            if all(
                word.lower() in str(row.get("neighbor") or "").lower() for word in words
            )
        ]
        macs = list(
            dict.fromkeys(
                row["mac"] for row in arp_rows if isinstance(row.get("mac"), str)
            )
        )
    if kind != "mac":
        prefix = None  # a cut-short MAC with no candidates was searched for as a name
    host = None
    locations = list(direct)
    if macs:
        seen = examine_mac(client, macs[0])
        locations += [node_location(row) for row in seen["nodes"]] + [
            link_location(row, "lldp-port-id") for row in seen["lldp"]
        ]
        names = list(
            dict.fromkeys(
                [
                    *(str(row["aname"]) for row in seen["current"] if row.get("aname")),
                    *(
                        str(row["neighbor"])
                        for row in seen["lldp"]
                        if row.get("neighbor")
                    ),
                ]
            )
        )
        host = {
            "mac": macs[0],
            "names": names,
            "addresses": address_list(seen["history"], seen["current"]),
        }
        if seen["ipv6"]:
            host["ipv6"] = [shape("nodnd", row) for row in seen["ipv6"]]
            notes.append(IPV6_SITE_NOTE)
        if seen["omitted"]:
            host["ipv6_link_local_omitted"] = seen["omitted"]
        if seen["why_history"]:
            notes.append(f"ARP history not checked: {seen['why_history']}")
        if seen["why_ipv6"]:
            notes.append(f"IPv6 not checked: {seen['why_ipv6']}")
        vlans = sorted({a["vlan"] for a in host["addresses"] if a.get("vlan")})
        if len(vlans) > 1:
            notes.append(
                f"This MAC has had addresses on VLANs {', '.join(map(str, vlans))}: usually several VLANs are tagged on its port. "
                "NeDi does not hold the port configuration, so confirm it with network engineering."
            )
    if host and not (host["names"] or host["addresses"] or host.get("ipv6")):
        host = None  # NeDi holds nothing about this MAC
    locations = merge_locations(locations)
    if locations:  # one more request: what the first port is (description, state, LLDP neighbour, whether it is an uplink)
        first = locations[0]
        rows = client.query(
            "interfaces",
            ("device", "=", first["switch"]),
            order="ifname",
            limit=FETCH_CAP,
        )
        names_by_idx = interface_names(rows)
        row = next((r for r in rows if r.get("ifname") == first["port"]), None)
        if row:
            first["port_detail"] = port_detail(row, names_by_idx, client.site)
            if first["port_detail"].get("uplink"):
                notes.append(
                    "The first port is an uplink to another switch, so the host is further away: follow it with `links` or `lldp-find`."
                )
    notes.append(
        "Locations come from the MAC table (where NeDi last learned the MAC) and from LLDP (a host that sends its MAC as the port ID). "
        "A host NeDi never learned has no location even when it is up."
    )
    if prefix and not candidates and not locations and not host:
        candidates = mac_candidates(
            client, prefix
        )  # the macOS reading found nothing: maybe the MAC was cut short
    if search_capped:
        notes.append(
            f"NeDi returned its {FETCH_CAP} row maximum for the neighbour search, so the host may be among rows that were not checked: use a longer or more specific name."
        )
    summary_text = where_summary(target, locations, host)
    if candidates and not locations:
        summary_text = suggestion_summary(target, reading, prefix, candidates)
    if search_capped and not locations:
        summary_text = f"The search for {target} was incomplete (NeDi stopped at {FETCH_CAP} neighbours); this is not proof that it is absent."
    return {
        "query": target,
        "kind": kind,
        "summary": summary_text,
        **({"maybe_more": True} if search_capped else {}),
        **({"reading": reading} if reading else {}),
        **({"did_you_mean": candidates} if candidates and not locations else {}),
        "locations": locations,
        "hosts": [host] if host else [],
        **({"other_macs": macs[1:]} if len(macs) > 1 else {}),
        "notes": notes,
    }


def suggestion_summary(
    target: str, reading: str | None, prefix: str, candidates: list[dict]
) -> str:
    """A candidate is never an answer: it must be confirmed with the user."""
    head = (
        f"NeDi has no host at {target}"
        if reading and reading.startswith("Read as")
        else f"{target} is not a complete MAC address"
    )
    if len(candidates) == 1:
        found = candidates[0]
        place = (
            f" (seen on {found['switch']} {found['port']})"
            if found.get("switch")
            else ""
        )
        return (
            f"{head}. One MAC starts with those digits: {found['mac']}{place}. "
            "That is a suggestion, not an answer: confirm it is the MAC meant, then ask again with the full address."
        )
    return (
        f"{head}. {len(candidates)} MACs start with {prefix}: "
        + ", ".join(entry["mac"] for entry in candidates[:5])
        + ". These are suggestions, not answers: ask for the full address."
    )


def where_summary(target: str, locations: list[dict], host: dict | None) -> str:
    if locations:
        first = locations[0]
        text = f"{target} is on {first['switch']} {first['port']}"
        if first.get("vlan"):
            text += f" (VLAN {first['vlan']})"
        text += f", from {' and '.join(first['source'])}"
        if first.get("neighbour"):
            text += f"; LLDP neighbour {first['neighbour']}"
        if len(locations) > 1:
            text += f"; {len(locations) - 1} more location(s)"
        return text + "."
    if host:
        count = len(host["addresses"])
        return f"No switch port is recorded for {target}, but NeDi has its MAC {host['mac']} and {count} address(es)."
    return f"NeDi has nothing for {target}."


def link_local(text) -> bool:
    try:
        return ipaddress.IPv6Address(str(text)).is_link_local
    except ValueError:
        return False


LLDP_NOTE = (
    "LLDP as last discovered: a host that does not send LLDP will not be found. A match by `words` ignores the order of the words. "
    "did_you_mean entries are suggestions, not results: confirm the name with the user before saying where a host is."
)
SEPARATORS = re.compile(r"[\s._:/-]+")


def name_words(name: str) -> list[str]:
    words = [word for word in SEPARATORS.split(name.strip()) if word]
    if (
        not words
        or len(words) > 6
        or len(name) > 60
        or any(not re.match(r"^[A-Za-z0-9]{1,40}$", word) for word in words)
    ):
        raise Fail(
            f"invalid name: {name[:40]!r} (up to 6 words of letters and digits, separated by space . _ : / or -)"
        )
    return words


def neighbour_details(linkdesc) -> dict:
    """`IP:192.0.2.1 Arista Networks EOS ...` becomes the management IP and the rest."""
    found = re.match(r"^IP:\s*([0-9.]*)\s*(.*)$", str(linkdesc or ""), re.DOTALL)
    if not found:
        return {}
    out: dict = {}
    try:
        out["neighbour_ip"] = str(ipaddress.IPv4Address(found.group(1)))
    except ValueError:
        pass
    if found.group(2).strip():
        out["neighbour_info"] = " ".join(found.group(2).split())[:80]
    return out


def cmd_lldp_find(client: Client, args) -> dict:
    limit = limited(args.limit)
    if args.exact:
        name = valid(args.name.strip(), DEVICE_RE, "name")
        words = [name]
    else:
        words = name_words(args.name)
    longest = max(words, key=len)
    pattern = f"%{longest}%"

    def classify(text: str) -> str | None:
        low = text.lower()
        if args.exact:
            return (
                "name"
                if low == name.lower() or low.startswith(name.lower() + ".")
                else None
            )
        if re.search(".*".join(re.escape(word.lower()) for word in words), low):
            return "name"
        return "words" if all(word.lower() in low for word in words) else None

    links = client.query("links", ("neighbor", "LIKE", pattern), limit=FETCH_CAP)
    ports = client.query("interfaces", ("comment", "LIKE", pattern), limit=FETCH_CAP)
    found: dict[tuple[str, str], dict] = {}
    for row in links:
        kind = classify(str(row.get("neighbor") or ""))
        if (
            kind
            and isinstance(row.get("device"), str)
            and isinstance(row.get("ifname"), str)
        ):
            entry = found.setdefault(
                (row["device"], row["ifname"]),
                {"switch": row["device"], "port": row["ifname"], "matched": kind},
            )
            entry.update(
                neighbour=row.get("neighbor"),
                neighbour_port=row.get("nbrifname") or None,
                source="links",
                bandwidth_mbps=number(row.get("bandwidth")) // 1_000_000 or None,
                **neighbour_details(row.get("linkdesc")),
            )
    for row in ports:
        names = [text for text in lldp_names(row.get("comment")) if classify(text)]
        if (
            names
            and isinstance(row.get("device"), str)
            and isinstance(row.get("ifname"), str)
        ):
            entry = found.setdefault(
                (row["device"], row["ifname"]),
                {
                    "switch": row["device"],
                    "port": row["ifname"],
                    "matched": classify(names[0]),
                    "neighbour": names[0],
                },
            )
            entry["source"] = "both" if entry.get("source") == "links" else "port"
            view = interface_view(row, {})
            entry.update(
                {
                    key: view[key]
                    for key in ("alias", "state", "speed", "pvid")
                    if key in view
                }
            )
            if len(lldp_names(row.get("comment"))) > 1:
                entry["all_neighbours_on_port"] = lldp_names(row.get("comment"))
    results = sorted(
        found.values(),
        key=lambda entry: (
            entry["matched"] != "name",
            natural(entry["switch"]),
            natural(entry["port"]),
        ),
    )
    out = {
        "query": args.name,
        "match": results[0]["matched"] if results else "none",
        "count": len(results),
        "maybe_more": len(links) >= FETCH_CAP or len(ports) >= FETCH_CAP,
    }
    if results:
        out["results"] = [
            {key: value for key, value in entry.items() if value is not None}
            for entry in results[:limit]
        ]
        if len(results) > limit:
            out["note"] = f"{len(results)} matched; showing {limit}. " + LLDP_NOTE
        else:
            out["note"] = LLDP_NOTE
        return out
    prefix = re.sub(r"[^A-Za-z0-9]", "", words[0])[:3]
    suggestions: list[str] = []
    if (
        len(prefix) == 3
    ):  # one more request: neighbour names that start the same way, ranked by similarity
        near = client.query(
            "links", ("neighbor", "LIKE", f"{prefix}%"), limit=FETCH_CAP
        )
        labels: dict[str, str] = {}
        for row in near:
            full = str(row.get("neighbor") or "")
            if full:
                labels.setdefault(full.split(".")[0].lower(), full.split(".")[0])
        for label in difflib.get_close_matches(
            "-".join(words).lower(), list(labels), n=5, cutoff=0.6
        ):
            suggestions.append(labels[label])
    out["results"] = []
    if suggestions:
        out["did_you_mean"] = suggestions
    out["note"] = LLDP_NOTE
    return out


def cmd_links(client: Client, args) -> dict:
    name = valid(args.device, DEVICE_RE, "device name")
    near = client.query("links", ("device", "=", name), limit=MAX_LIMIT)
    far = client.query("links", ("neighbor", "=", name), limit=MAX_LIMIT)
    return {
        "device": name,
        "count": len(near) + len(far),
        "maybe_more": max(len(near), len(far)) >= MAX_LIMIT,
        "links": [shape("links", row) for row in near + far],
    }


PORT_VLANS_NOTE = (
    "This is evidence, not configuration: it shows the untagged VLAN (pvid) and the VLANs of the MAC addresses NeDi "
    "learned on each port. NeDi does not hold a port's tagged or allowed VLANs or its access/trunk mode, and there is no "
    "login to the switches from here, so only network engineering can say what is configured."
)


def natural(text: str) -> list:
    """Sort key that puts Et2 before Et10."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def cmd_port_vlans(client: Client, args) -> dict:
    name = valid(args.device, DEVICE_RE, "device name")
    port_filter = valid(args.port, WORD_RE, "port text") if args.port else None
    interfaces = client.query(
        "interfaces", ("device", "=", name), order="ifname", limit=FETCH_CAP
    )
    nodes = client.query("nodes", ("device", "=", name), limit=FETCH_CAP)
    seen: dict[str, dict[str, int]] = {}
    for row in nodes:  # only the count per VLAN is kept; no MAC address is printed
        vlan = row.get("vlanid")
        if (
            isinstance(row.get("ifname"), str)
            and isinstance(vlan, int)
            and not isinstance(vlan, bool)
        ):
            seen.setdefault(row["ifname"], {})
            seen[row["ifname"]][str(vlan)] = seen[row["ifname"]].get(str(vlan), 0) + 1
    by_port = {
        row.get("ifname"): row
        for row in interfaces
        if isinstance(row.get("ifname"), str)
    }
    names = interface_names(interfaces)
    ports, no_macs, several = [], [], []
    for ifname in sorted(set(by_port) | set(seen), key=natural):
        row = by_port.get(ifname)
        state = (
            STATE.get(row.get("ifstat"), f"other({row.get('ifstat')})")
            if row
            else "not in the NeDi interface list"
        )
        learned = seen.get(ifname, {})
        if not (args.all or learned or state == "up"):
            continue
        if port_filter and port_filter.lower() not in ifname.lower():
            continue
        untagged, untagged_from = (
            untagged_vlan(row, by_port, names) if row else (None, None)
        )
        entry = {
            "ifname": ifname,
            "alias": (row or {}).get("alias", ""),
            "state": state,
            "untagged_vlan": untagged,
            **({"untagged_vlan_from": untagged_from} if untagged_from else {}),
            "learned_vlans": dict(
                sorted(learned.items(), key=lambda item: int(item[0]))
            ),
            "macs": sum(learned.values()),
        }
        other = sorted(
            int(vlan)
            for vlan in learned
            if untagged is not None and int(vlan) != untagged
        )
        if other:
            entry["other_vlans_seen"] = other
        if row:
            extra = interface_view(row, names)
            for key in ("lldp", "lag"):
                if key in extra:
                    entry[key] = extra[key]
        if len(learned) > 1:
            several.append(ifname)
        if state == "up" and not learned:
            no_macs.append(ifname)
        ports.append(entry)
    return {
        "device": name,
        "ports": ports,
        "up_ports_without_a_learned_mac": no_macs,
        "ports_with_several_vlans": several,
        "nodes_capped": len(nodes) >= FETCH_CAP,
        "all_ports_fetched": len(interfaces) < FETCH_CAP,
        "note": PORT_VLANS_NOTE,
    }


def cmd_vlans(client: Client, args) -> dict:
    if not (args.device or args.vlan):
        raise Fail("give --device or --vlan (listing every VLAN is not offered)")
    limit = limited(args.limit)
    device = valid(args.device, DEVICE_RE, "device name") if args.device else None
    vlan = int(valid(args.vlan, VLAN_RE, "VLAN number")) if args.vlan else None
    cond = ("device", "=", device) if device else ("vlanid", "=", str(vlan))
    both = device is not None and vlan is not None
    fetch = FETCH_CAP if both else limit
    rows = client.query("vlans", cond, order="vlanid", limit=fetch)
    capped = both and len(rows) >= fetch
    if (
        both
    ):  # NeDi takes one condition: the device goes to NeDi, the VLAN is applied here
        rows = [row for row in rows if number(row.get("vlanid")) == vlan]
    shown = rows[:limit]
    return {
        **summary(shown, limit),
        **({"maybe_more": True} if capped else {}),
        "vlans": [shape("vlans", row) for row in shown],
    }


def cmd_networks(client: Client, args) -> dict:
    if not (args.device or args.ip):
        raise Fail("give --device or --ip (listing every network is not offered)")
    limit = limited(args.limit)
    device = valid(args.device, DEVICE_RE, "device name") if args.device else None
    address = ip_to_int(args.ip) if args.ip else None
    cond = ("device", "=", device) if device else ("ifip", "=", str(address))
    both = device is not None and address is not None
    fetch = FETCH_CAP if both else limit
    rows = client.query("networks", cond, limit=fetch)
    capped = both and len(rows) >= fetch
    if both:  # the device goes to NeDi, the address is applied here
        rows = [row for row in rows if row.get("ifip") == address]
    shown = rows[:limit]
    return {
        **summary(shown, limit),
        **({"maybe_more": True} if capped else {}),
        "networks": [shape("networks", row) for row in shown],
    }


def cmd_errors(client: Client, args) -> dict:
    name = valid(args.device, DEVICE_RE, "device name")
    limit = limited(args.limit, 10)
    rows = client.query(
        "interfaces", ("device", "=", name), order="ifname", limit=FETCH_CAP
    )
    discovered = client.query("devices", ("device", "=", name), limit=1)
    names = interface_names(rows)

    def last(row: dict) -> int:
        return sum(
            number(row.get(column))
            for column in ("dinerr", "douterr", "dindis", "doutdis")
        )

    def total(row: dict) -> int:
        return sum(
            number(row.get(column)) for column in ("inerr", "outerr", "indis", "outdis")
        )

    recent = sorted((row for row in rows if last(row) > 0), key=last, reverse=True)
    worst = sorted((row for row in rows if total(row) > 0), key=total, reverse=True)
    return {
        "device": name,
        "last_full_discovery": when(discovered[0].get("lastdis"))
        if discovered
        else None,
        "ports_with_errors_last_cycle": len(recent),
        "ports_with_errors_in_total": len(worst),
        "last_cycle": [interface_view(row, names) for row in recent[:limit]],
        "highest_totals": [interface_view(row, names) for row in worst[:limit]],
        "all_ports_fetched": len(rows) < FETCH_CAP,
        "note": "*_last values are the change since the previous time NeDi read the counters; the interval is not in the data, and "
        "it is not the same job as last_full_discovery, which can be a day old. inerr, outerr, indis and outdis are "
        "cumulative totals. Output discards usually mean the port is congested. Per-port counters over time may be in "
        "Mimir (mimir-metrics --target neteng).",
    }


def cmd_history(client: Client, args) -> dict:
    target = args.target.strip()
    try:
        ipaddress.IPv6Address(target)
    except ValueError:
        pass
    else:
        raise Fail(IPV6_NOTE)
    limit = limited(args.limit)
    ips: list[dict] = []
    if looks_like_ip(target):
        ips = client.query(
            "iptrack",
            ("nodip", "=", str(ip_to_int(target))),
            order="-ipupdate",
            limit=limit,
        )
        macs = list(
            dict.fromkeys(row["mac"] for row in ips if isinstance(row.get("mac"), str))
        )[:2]
        moves: list[dict] = []
        for mac in macs:
            moves += client.query(
                "iftrack", ("mac", "=", mac), order="-ifupdate", limit=limit
            )
    else:
        mac = norm_mac(target)
        moves = client.query(
            "iftrack", ("mac", "=", mac), order="-ifupdate", limit=limit
        )
        ips = client.query("iptrack", ("mac", "=", mac), order="-ipupdate", limit=limit)
    return {
        "query": target,
        "ip_changes": [shape("iptrack", row) for row in ips],
        "port_moves": [shape("iftrack", row) for row in moves],
        "note": "iftrack records a MAC address moving between switch ports, and iptrack an IP address changing hands in ARP. "
        "A host that never moved has no rows, so an empty result is not evidence that it was never there.",
    }


def cmd_events(client: Client, args) -> dict:
    limit = limited(args.limit)
    if args.text and not (args.source or args.klass or args.since):
        raise Fail(
            "--text scans the whole event log and can time out: add --source, --class or --since"
        )
    tests: list[
        tuple[tuple[str, str, str] | None, object]
    ] = []  # (the NeDi condition or None, the same test applied here)
    if args.source:
        source = valid(args.source, DEVICE_RE, "source name")
        tests.append(
            (
                ("source", "=", source),
                lambda row: str(row.get("source", "")).lower() == source.lower(),
            )
        )
    if args.klass:
        klass = valid(args.klass, re.compile(r"^[a-z]{1,8}$"), "event class")
        tests.append(
            (
                ("class", "LIKE", f"{klass}%"),
                lambda row: str(row.get("class", "")).startswith(klass),
            )
        )
    if args.level:
        floor = LEVEL_FILTER[args.level]
        # An acknowledged event is stored at a tenth of its level (15 for a warning), so NeDi cannot filter
        # on level with one condition: the level is compared here, after undoing the scaling.
        tests.append(
            (
                None,
                lambda row: (
                    (
                        number(row.get("level")) * 10
                        if 0 < number(row.get("level")) < 30
                        else number(row.get("level"))
                    )
                    >= floor
                ),
            )
        )
    if args.since:
        found = SINCE_RE.match(args.since)
        if not found:
            raise Fail("invalid --since: use hours or days, for example 6h or 2d")
        cutoff = int(time.time()) - int(found.group(1)) * (
            3600 if found.group(2) == "h" else 86400
        )
        tests.append(
            (("time", ">", str(cutoff)), lambda row: number(row.get("time")) >= cutoff)
        )
    if args.text:
        text = valid(args.text, WORD_RE, "search text")
        tests.append(
            (
                ("info", "LIKE", f"%{text}%"),
                lambda row: text.lower() in str(row.get("info", "")).lower(),
            )
        )
    first = next((t for t in tests if t[0] is not None), None)
    cond = first[0] if first else None
    local_tests = [t for t in tests if t is not first]
    fetch = FETCH_CAP if local_tests else limit
    rows = client.query("events", cond, order="-time", limit=fetch)
    capped = (
        fetch > limit and len(rows) >= fetch
    )  # NeDi stopped at its cap: older events were never checked
    for _, test in local_tests:
        rows = [row for row in rows if test(row)]
    shown = rows[:limit]
    events = []
    for row in shown:
        view = shape("events", row)
        level = number(row.get("level"))
        acknowledged = 0 < level < 30
        view["level_name"] = EVENT_LEVELS.get(
            level * 10 if acknowledged else level, f"other({level})"
        )
        if acknowledged:
            view["acknowledged"] = True
        events.append(view)
    return {
        **summary(shown, limit),
        **({"maybe_more": True} if capped else {}),
        "events": events,
        "note": "Newest first. A level below 30 means the event was acknowledged (the level is divided by 10)."
        + (
            f" NeDi returned its {fetch} event maximum before the other filters were applied, so older matches may exist: narrow --source, --class or --since."
            if capped
            else ""
        ),
    }


PORT_NOT_IN_NEDI = (
    "Not in NeDi: the port's allowed or tagged VLANs, access or trunk mode, configured speed and duplex, and LACP "
    "mode. There is no switch login from here, so ask network engineering."
)


def cmd_port(client: Client, args) -> dict:
    client.budget = WIDE_BUDGET
    switch = valid(args.switch, DEVICE_RE, "switch name")
    wanted = port_key(
        valid(
            args.port, re.compile(r"^[A-Za-z0-9][A-Za-z0-9./:_ -]{0,39}$"), "port name"
        )
    )
    rows = client.query(
        "interfaces", ("device", "=", switch), order="ifname", limit=FETCH_CAP
    )
    names = interface_names(rows)
    by_key = {
        port_key(row["ifname"]): row
        for row in rows
        if isinstance(row.get("ifname"), str)
    }
    row = by_key.get(wanted)
    if not row:
        close = difflib.get_close_matches(wanted, list(by_key), n=5, cutoff=0.6)
        return {
            "switch": switch,
            "found": False,
            "did_you_mean": [by_key[key]["ifname"] for key in close],
            "note": f"No port matching {args.port!r} on {switch}"
            + ("" if rows else " (the switch is not in NeDi, or has no interfaces)")
            + ". Port names are compared the way people write them (Ethernet1, Et1 and eth1 are one port)."
            + (
                f" NeDi returned its {FETCH_CAP} row maximum of interfaces for this switch, so the port may exist outside the rows that were fetched."
                if len(rows) >= FETCH_CAP
                else ""
            ),
            **(
                {"data_maybe_incomplete": ["interfaces"]}
                if len(rows) >= FETCH_CAP
                else {}
            ),
        }
    port = row["ifname"]
    all_links = client.query("links", ("device", "=", switch), limit=FETCH_CAP)
    all_nodes = client.query("nodes", ("device", "=", switch), limit=FETCH_CAP)
    capped = [
        name
        for name, found in (
            ("interfaces", rows),
            ("links", all_links),
            ("nodes", all_nodes),
        )
        if len(found) >= FETCH_CAP
    ]
    links = [r for r in all_links if r.get("ifname") == port]
    nodes = [r for r in all_nodes if r.get("ifname") == port]
    macs = list(
        dict.fromkeys(
            [
                *(r["mac"] for r in nodes if isinstance(r.get("mac"), str)),
                *(
                    r["nbrifname"]
                    for r in links
                    if isinstance(r.get("nbrifname"), str)
                    and MAC_RE.match(r["nbrifname"])
                ),
            ]
        )
    )
    seen: dict[int, int] = {}
    asked = 0
    why = None
    for mac in macs[:3]:
        history, why = best_effort(
            lambda mac=mac: client.query(
                "iptrack", ("mac", "=", mac), order="-ipupdate", limit=60
            )
        )
        asked += 1
        for entry in history:
            vlan = vlan_of(entry.get("arpifname"))
            if vlan:
                seen[vlan] = seen.get(vlan, 0) + 1
        if why:
            break
    pattern = re.compile(rf"(?<![A-Za-z0-9/.]){re.escape(port)}(?![0-9/])")
    log, why_events = best_effort(
        lambda: client.query(
            "events", ("source", "=", switch), order="-time", limit=FETCH_CAP
        )
    )
    recent = []
    for event in log:
        if pattern.search(str(event.get("info") or "")):
            view = shape("events", event)
            level = number(event.get("level"))
            view["level_name"] = EVENT_LEVELS.get(
                level * 10 if 0 < level < 30 else level, f"other({level})"
            )
            recent.append(
                {
                    key: view[key]
                    for key in ("time", "class", "level_name", "info")
                    if key in view
                }
            )
        if len(recent) >= 8:
            break
    view = interface_view(row, names)
    untagged, untagged_from = untagged_vlan(
        row, {r.get("ifname"): r for r in rows}, names
    )
    learned: dict[str, int] = {}
    for entry in nodes:
        if number(entry.get("vlanid")) > 0:
            learned[str(entry["vlanid"])] = learned.get(str(entry["vlanid"]), 0) + 1
    neighbours = [
        {
            "neighbour": r.get("neighbor"),
            "neighbour_port": r.get("nbrifname") or None,
            "bandwidth_mbps": number(r.get("bandwidth")) // 1_000_000 or None,
            **neighbour_details(r.get("linkdesc")),
        }
        for r in links
    ]
    out = {
        "switch": switch,
        "port": port,
        "found": True,
        "description": row.get("alias") or None,
        "state": view.get("state"),
        "speed_mbps": number(row.get("speed")) // 1_000_000 or None,
        "duplex": row.get("duplex")
        if row.get("duplex") not in (None, "", "-")
        else None,
        "untagged_vlan": untagged,
        "untagged_vlan_from": untagged_from,
        "lag": view.get("lag"),
        "lldp": neighbours or view.get("lldp"),
        "counters": {
            key: view[key]
            for key in (
                "inerr",
                "outerr",
                "indis",
                "outdis",
                "in_errors_last",
                "out_errors_last",
                "in_discards_last",
                "out_discards_last",
                "in_bytes_last",
                "out_bytes_last",
            )
            if key in view
        },
        "learned_macs": len(nodes),
        "vlans_of_learned_macs": learned,
        "vlans_seen_in_arp_history": dict(sorted(seen.items())),
        "macs_checked_for_history": asked,
        "last_change": view.get("lastchg"),
        "recent_events": recent,
        "not_in_nedi": PORT_NOT_IN_NEDI,
    }
    other = sorted(vlan for vlan in seen if untagged is not None and vlan != untagged)
    out["other_vlans_seen"] = other or None
    notes = []
    if other:
        notes.append(
            f"Hosts on this port have had addresses on VLAN(s) {', '.join(map(str, other))} besides the untagged VLAN {untagged}: "
            "usually they are tagged on the port. NeDi cannot confirm the configuration."
        )
    if why or why_events:
        notes.append(f"Not checked: {why or why_events}")
    if capped:
        out["data_maybe_incomplete"] = capped
        notes.append(
            f"NeDi returned its {FETCH_CAP} row maximum for this switch's {', '.join(capped)}, so what is shown for this port may be missing rows: "
            "do not read a zero count or an empty list as proof that nothing is there."
        )
    elif not macs:
        notes.append(
            "NeDi has no MAC learned on this port and no LLDP MAC for it, so the VLANs seen cannot be derived."
        )
    out["notes"] = notes
    return {k: v for k, v in out.items() if v is not None}


def port_rows(client: Client, switch: str) -> tuple[list[dict], dict[int, str]]:
    rows = client.query(
        "interfaces", ("device", "=", switch), order="ifname", limit=FETCH_CAP
    )
    return rows, interface_names(rows)


def cmd_free_ports(client: Client, args) -> dict:
    switch = valid(args.switch, DEVICE_RE, "switch name")
    rows, names = port_rows(client, switch)
    nodes = client.query("nodes", ("device", "=", switch), limit=FETCH_CAP)
    used = {entry.get("ifname") for entry in nodes}
    free, described, disabled, unknown = [], [], [], []
    for row in sorted(rows, key=lambda r: natural(str(r.get("ifname")))):
        name = str(row.get("ifname") or "")
        if not name or not physical(name):
            continue
        view = interface_view(row, names)
        if view.get("state") not in ("down", "admin-down"):
            if view.get("state") != "up":
                unknown.append({"port": name, "state": view.get("state")})
            continue
        if "lldp" in view or name in used:
            continue
        entry = {
            "port": name,
            "state": view.get("state"),
            **({"description": row["alias"]} if row.get("alias") else {}),
        }
        (
            disabled
            if view.get("state") == "admin-down"
            else described
            if row.get("alias")
            else free
        ).append(entry)
    return {
        "switch": switch,
        "likely_free": free,
        "down_but_described": described,
        "admin_down": disabled,
        "state_unknown": unknown,
        "counts": {
            "likely_free": len(free),
            "down_but_described": len(described),
            "admin_down": len(disabled),
            "state_unknown": len(unknown),
        },
        "all_ports_fetched": len(rows) < FETCH_CAP,
        "nodes_capped": len(nodes) >= FETCH_CAP,
        "note": "Likely free: no link, no description, no LLDP neighbour and no learned MAC. NeDi does not record how long a port has been down or "
        "whether it is patched, so check before using one. Described ports may be reserved; admin-down ports are disabled on purpose. "
        "Only ports NeDi reports as down or admin-down are candidates; a port with an unknown state is listed apart.",
    }


def cmd_vlan_members(client: Client, args) -> dict:
    switch = valid(args.switch, DEVICE_RE, "switch name")
    vlan = int(valid(args.vlan, VLAN_RE, "VLAN number"))
    rows, names = port_rows(client, switch)
    nodes = client.query("nodes", ("device", "=", switch), limit=FETCH_CAP)
    learned: dict[str, int] = {}
    for entry in nodes:
        if entry.get("vlanid") == vlan and isinstance(entry.get("ifname"), str):
            learned[entry["ifname"]] = learned.get(entry["ifname"], 0) + 1
    untagged = []
    by_name = {r.get("ifname"): r for r in rows}
    for row in sorted(rows, key=lambda r: natural(str(r.get("ifname")))):
        member_vlan, via_lag = untagged_vlan(row, by_name, names)
        if member_vlan == vlan:
            view = interface_view(row, names)
            untagged.append(
                {
                    k: v
                    for k, v in {
                        "port": row["ifname"],
                        "state": view.get("state"),
                        "via_lag": via_lag,
                        "description": row.get("alias") or None,
                        "lldp": view.get("lldp"),
                        "learned_macs": learned.get(row["ifname"], 0),
                    }.items()
                    if v is not None
                }
            )
    elsewhere = {
        port: count
        for port, count in sorted(learned.items(), key=lambda kv: natural(kv[0]))
        if not any(u["port"] == port for u in untagged)
    }
    return {
        "switch": switch,
        "vlan": vlan,
        "untagged_ports": untagged,
        "ports_with_learned_macs_in_this_vlan_but_not_untagged": elsewhere,
        "all_ports_fetched": len(rows) < FETCH_CAP,
        "nodes_capped": len(nodes) >= FETCH_CAP,
        "note": "Untagged ports are those whose untagged VLAN (pvid) is this one. A port that carries the VLAN tagged shows only if a host's MAC "
        "was learned in it (the second list); NeDi does not hold the allowed-VLAN list.",
    }


UNUSED_LABEL = re.compile(
    r"not in use|unused|spare", re.IGNORECASE
)  # the site labels free ports "** NOT IN USE **"
APPEARED = re.compile(
    r"appeared on (\S+)\s.*?\bVl([0-9]{1,4})\b"
)  # class secn: Node MAC (vendor) appeared on Et23 name Vl752 (net)
HISTORY_PORTS = 10  # ports whose ARP history `ports --history` reads, one request each
ARP_REQUESTS = 8  # `ports --ips`: ARP reads in all, one per VLAN subnet, then one per host on a VLAN with no subnet name
HOST_TOKEN = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")


def short_name(name) -> str:
    return str(name or "").split(".")[0].lower()


def description_mismatch(description, host_names: list[str]) -> list[str]:
    """Host names in a port description that match none of the names the host itself reports (LLDP name, DNS name)."""
    tokens = [
        t
        for t in re.split(r"[,\s]+", str(description or "").lower())
        if len(t) >= 3 and HOST_TOKEN.match(t) and re.search(r"[-0-9]", t)
    ]
    names = [short_name(n) for n in host_names if n]
    if not tokens or not names:
        return []

    def same(token: str, name: str) -> bool:
        return (
            token == name
            or token.startswith(name + "-")
            or name.startswith(token + "-")
        )

    return [] if any(same(t, n) for t in tokens for n in names) else tokens


def subnet_of(name) -> ipaddress.IPv4Network | None:
    try:
        net = ipaddress.IPv4Network(str(name), strict=False)
    except ValueError:
        return None
    return net if net.prefixlen >= 16 else None


def arp_in_subnet(
    client: Client, net: ipaddress.IPv4Network
) -> tuple[list[dict], bool]:
    """ARP rows whose address is in the subnet (one request: NeDi sorts by the integer address), and whether the 500 row cap was reached."""
    rows = client.query(
        "nodarp",
        ("nodip", ">", str(int(net.network_address) - 1)),
        order="nodip",
        limit=FETCH_CAP,
    )
    inside = [
        r
        for r in rows
        if isinstance(r.get("nodip"), int) and ipaddress.IPv4Address(r["nodip"]) in net
    ]
    return inside, len(rows) >= FETCH_CAP and len(inside) == len(rows)


def speed_label(bits) -> str | None:
    value = number(bits)
    for unit, size in (("G", 10**9), ("M", 10**6), ("k", 10**3)):
        if value >= size:
            return f"{value / size:g}{unit}"
    return str(value) if value > 0 else None


def port_use(row: dict, view: dict, learned: dict, site: Site) -> tuple[str, list[str]]:
    """What a port looks like from NeDi's data: a status and the reasons. It is a reading of evidence, not a configuration."""
    state, alias = view.get("state"), str(row.get("alias") or "")
    labelled_free = bool(UNUSED_LABEL.search(alias))
    first = view.get("lldp")
    first = first[0] if isinstance(first, list) else first
    ever = number(row.get("inoct")) + number(row.get("outoct")) > 0
    flags: list[str] = []
    if number(row.get("iftype")) == 161:
        return (f"LAG ({state})"), flags
    if state == "admin-down":
        return "disabled", flags
    if state == "up":
        if is_network_device(site, first):
            status = "uplink"
        elif first or learned:
            status = "in use"
        else:
            status = "up, no host seen"
        if labelled_free:
            flags.append("labelled not in use, but the link is up")
        return status, flags
    if state == "down":
        if labelled_free:
            if learned:
                flags.append("labelled not in use, but a MAC was learned here")
            return "free", flags
        if alias:
            return "down (described)", flags
        return ("down (was used)" if learned or ever else "free"), flags
    return str(state), flags


def ip_addresses(
    client: Client, vlan_names: dict, macs_by_vlan: dict, notes: list[str]
) -> dict[str, list[dict]]:
    """MAC -> addresses in NeDi's ARP table, in at most ARP_REQUESTS requests.

    One request per VLAN whose name is an IPv4 subnet, then one per host on a VLAN that has no such name
    (or no VLAN at all). Hosts that do not fit are named in a note.
    """
    found: dict[str, list[dict]] = {}
    wanted = set().union(*macs_by_vlan.values()) if macs_by_vlan else set()

    def add(row: dict, vlan) -> None:
        ip = int_to_ip(row.get("nodip"))
        if (
            ip
            and row.get("mac") in wanted
            and not any(a["ip"] == ip for a in found.get(row["mac"], []))
        ):
            entry = {
                "ip": ip,
                "name": row.get("aname") or None,
                "vlan": vlan,
                "last_seen": when(row.get("ipupdate")),
            }
            found.setdefault(row["mac"], []).append(
                {k: v for k, v in entry.items() if v is not None}
            )

    subnets = [
        (vlan, net)
        for vlan in sorted(v for v in macs_by_vlan if v is not None)
        if (net := subnet_of(vlan_names.get(vlan))) is not None
    ]
    plain = sorted(
        {
            mac
            for vlan, macs in macs_by_vlan.items()
            if vlan is None or subnet_of(vlan_names.get(vlan)) is None
            for mac in macs
        }
    )
    spent = 0
    for vlan, net in subnets[:ARP_REQUESTS]:
        rows, capped = arp_in_subnet(client, net)
        spent += 1
        for row in rows:
            add(row, vlan)
        if capped:
            notes.append(
                f"The ARP table for {net} hit the {FETCH_CAP} row cap, so some addresses may be missing."
            )
    if len(subnets) > ARP_REQUESTS:
        notes.append(
            f"ARP was read for {ARP_REQUESTS} of {len(subnets)} VLAN subnets; hosts on the others show no address."
        )
    uncovered = [mac for mac in plain if mac not in found]
    room = max(ARP_REQUESTS - spent, 0)
    for mac in uncovered[:room]:
        for row in client.query("nodarp", ("mac", "=", mac), limit=5):
            add(row, vlan_of(row.get("arpifname")))
    if len(uncovered) > room:
        plain_vlans = sorted(
            str(vlan)
            for vlan in macs_by_vlan
            if vlan is not None and subnet_of(vlan_names.get(vlan)) is None
        )
        notes.append(
            f"{len(uncovered)} hosts are on VLANs whose name is not a subnet ({', '.join(plain_vlans) or 'VLAN unknown'}); "
            f"{room} were looked up one by one within the {ARP_REQUESTS} ARP requests allowed, the rest show no address."
        )
    return found


def cmd_ports(client: Client, args) -> dict:
    switch = valid(args.switch, DEVICE_RE, "switch name")
    client.budget = (
        4
        + (1 if args.history or args.ips else 0)
        + (HISTORY_PORTS if args.history else 0)
        + (ARP_REQUESTS if args.ips else 0)
    )
    rows, names = port_rows(client, switch)
    if not rows:
        return {
            "switch": switch,
            "found": False,
            "note": f"NeDi has no interfaces for {switch}: the name is wrong or the switch is not discovered. Use `devices --name` to find it.",
        }
    nodes = client.query("nodes", ("device", "=", switch), limit=FETCH_CAP)
    log, why_events = best_effort(
        lambda: client.query(
            "events", ("source", "=", switch), order="-time", limit=FETCH_CAP
        )
    )
    vlan_rows, why_vlans = best_effort(
        lambda: client.query(
            "vlans", ("device", "=", switch), order="vlanid", limit=FETCH_CAP
        )
    )
    vlan_names = {
        number(r.get("vlanid")): str(r.get("vlanname") or "")
        for r in vlan_rows
        if number(r.get("vlanid"))
    }
    evidence: dict[str, dict[int, set]] = {}  # port -> VLAN -> where it was seen

    def seen(port, vlan, source):
        if isinstance(port, str) and number(vlan) > 0:
            evidence.setdefault(port, {}).setdefault(number(vlan), set()).add(source)

    learned: dict[str, dict[int, int]] = {}
    last_mac: dict[str, int] = {}
    port_macs: dict[str, set] = {}
    for node in nodes:
        port = node.get("ifname")
        if isinstance(port, str):
            learned.setdefault(port, {})
            if isinstance(node.get("mac"), str):
                port_macs.setdefault(port, set()).add(node["mac"])
            if number(node.get("vlanid")) > 0:
                learned[port][number(node["vlanid"])] = (
                    learned[port].get(number(node["vlanid"]), 0) + 1
                )
                seen(port, node["vlanid"], "mac-table")
            last_mac[port] = max(last_mac.get(port, 0), number(node.get("lastseen")))
    for event in log:
        found = (
            APPEARED.search(str(event.get("info") or ""))
            if event.get("class") == "secn"
            else None
        )
        if found:
            seen(found.group(1), int(found.group(2)), "first-seen-event")
    notes: list[str] = []
    asked = 0
    links: list[dict] = []
    why_links = None
    if args.history or args.ips:
        links, why_links = best_effort(
            lambda: client.query("links", ("device", "=", switch), limit=FETCH_CAP)
        )
        if why_links:
            notes.append(f"LLDP details not read: {why_links}")
    macs = {
        r.get("ifname"): r["nbrifname"]
        for r in links
        if isinstance(r.get("nbrifname"), str) and MAC_RE.match(r["nbrifname"])
    }
    lldp_ip = {
        r.get("ifname"): ip
        for r in links
        if (ip := neighbour_details(r.get("linkdesc")).get("neighbour_ip"))
    }
    for port, mac in macs.items():
        if isinstance(port, str):
            port_macs.setdefault(port, set()).add(mac)
    if args.history:
        wanted = [name for name in sorted(macs, key=natural) if not learned.get(name)][
            :HISTORY_PORTS
        ]
        for port in wanted:
            history, why = best_effort(
                lambda mac=macs[port]: client.query(
                    "iptrack", ("mac", "=", mac), order="-ipupdate", limit=60
                )
            )
            asked += 1
            for entry in history:
                seen(port, vlan_of(entry.get("arpifname")), "arp-history")
            if why:
                notes.append(f"ARP history not checked: {why}")
                break
        skipped = len([name for name in macs if not learned.get(name)]) - len(wanted)
        if skipped > 0:
            notes.append(
                f"ARP history was read for {len(wanted)} ports; {skipped} more have an LLDP MAC. Use `port SWITCH PORT` for those."
            )
    ports, counts = [], {}
    by_name = {row.get("ifname"): row for row in rows}
    for row in sorted(rows, key=lambda r: natural(str(r.get("ifname")))):
        name = str(row.get("ifname") or "")
        if not name or not (
            args.all
            or number(row.get("iftype")) in (6, 161)
            or re.fullmatch(r"(po|ae)[0-9]+", name, re.IGNORECASE)
        ):
            continue  # Ethernet (type 6) and LAGs; not VLAN, loopback, tunnel or internal interfaces
        view = interface_view(row, names)
        status, flags = port_use(row, view, learned.get(name, {}), client.site)
        counts[status] = counts.get(status, 0) + 1
        untagged, untagged_from = untagged_vlan(row, by_name, names)
        others = [
            {"vlan": vlan, "seen_by": sorted(found)}
            for vlan, found in sorted(evidence.get(name, {}).items())
            if vlan != untagged
        ]
        entry = {
            "port": name,
            "description": row.get("alias") or None,
            "state": view.get("state"),
            "speed": speed_label(row.get("speed")),
            "untagged_vlan": untagged,
            "untagged_vlan_from": untagged_from,
            "other_vlans_seen": others or None,
            "lag": view.get("lag"),
            "lldp": view.get("lldp"),
            "macs_learned": sum(learned.get(name, {}).values()),
            "macs": [fmt_mac(mac) for mac in sorted(port_macs.get(name, ()))[:4]]
            or None,
            "more_macs": max(len(port_macs.get(name, ())) - 4, 0) or None,
            "status": status,
            "flags": flags or None,
            "traffic_last_cycle": number(row.get("dinoct")) + number(row.get("doutoct"))
            > 0
            if view.get("state") == "up"
            else None,
            "errors_last_cycle": number(row.get("dinerr")) + number(row.get("douterr"))
            or None,
            "discards_last_cycle": number(row.get("dindis"))
            + number(row.get("doutdis"))
            or None,
            "ever_carried_traffic": number(row.get("inoct")) + number(row.get("outoct"))
            > 0,
        }
        if view.get("state") != "up" and last_mac.get(name):
            entry["last_mac_seen"] = when(last_mac[name])
        ports.append({k: v for k, v in entry.items() if v is not None})
    used = {entry["untagged_vlan"] for entry in ports if "untagged_vlan" in entry} | {
        o["vlan"] for e in ports for o in e.get("other_vlans_seen", [])
    }
    if args.ips:
        macs_by_vlan: dict = {}
        for entry in ports:
            if not port_macs.get(entry["port"]):
                continue  # nothing to look up: a port without a MAC must not use up an ARP request
            vlans = {
                entry.get("untagged_vlan"),
                *(o["vlan"] for o in entry.get("other_vlans_seen", [])),
            } - {None}
            for vlan in vlans or {None}:
                macs_by_vlan.setdefault(vlan, set()).update(
                    port_macs.get(entry["port"], ())
                )
        addresses = ip_addresses(client, vlan_names, macs_by_vlan, notes)
        for entry in ports:
            found = [
                a
                for mac in sorted(port_macs.get(entry["port"], ()))
                for a in addresses.get(mac, [])
            ]
            if found:
                entry["addresses"] = found[:4]
                if len(found) > 4:
                    entry["more_addresses"] = len(found) - 4
            if lldp_ip.get(entry["port"]) and lldp_ip[entry["port"]] not in {
                a["ip"] for a in found
            }:
                entry["lldp_ip"] = lldp_ip[entry["port"]]
    for entry in ports:  # the label against the names the host itself reports
        if entry["status"] in ("uplink",) or entry["status"].startswith("LAG"):
            continue
        neighbour = entry.get("lldp")
        host_names = [
            *(
                neighbour
                if isinstance(neighbour, list)
                else [neighbour]
                if neighbour
                else []
            ),
            *(a["name"] for a in entry.get("addresses", []) if a.get("name")),
        ]
        wrong = description_mismatch(entry.get("description"), host_names)
        if wrong:
            entry.setdefault("flags", []).append(
                "description does not match the host: "
                + ", ".join(sorted({short_name(n) for n in host_names}))
            )
    for (
        entry
    ) in ports:  # who is on the port: what the host says (LLDP), else its DNS name
        neighbour = entry.get("lldp")
        names = (
            neighbour
            if isinstance(neighbour, list)
            else [neighbour]
            if neighbour
            else []
        )
        if names:
            entry["host"], entry["host_source"] = ", ".join(names), "lldp"
            continue
        dns = [
            short_name(a["name"]) for a in entry.get("addresses", []) if a.get("name")
        ]
        if dns:
            entry["host"], entry["host_source"] = ", ".join(dict.fromkeys(dns)), "dns"
        elif entry.get("status") == "down (described)" and entry.get("description"):
            # Nothing is connected, so neither LLDP nor ARP can say what belongs here: the label is the only clue.
            entry["host"], entry["host_source"] = entry["description"], "label"
    blind = [
        e["port"]
        for e in ports
        if e.get("host_source") == "lldp"
        and e["status"] == "in use"
        and not e.get("macs_learned")
    ]
    if blind and not args.history:
        notes.append(
            f"{len(blind)} ports have a host that identifies itself by LLDP but whose MAC NeDi never learned there "
            f"({', '.join(blind[:6])}{', …' if len(blind) > 6 else ''}). For these only the untagged VLAN is known, so an empty "
            "Other VLANs means not seen, not none. --history checks each host's ARP history (one request per port, up to 10) and may show tagged VLANs; "
            "a VLAN that hosts use only at layer 2 shows even then only if something made the switch ARP for the host."
        )
    if why_events:
        notes.append(f"First-seen events not read: {why_events}")
    if why_vlans:
        notes.append(f"VLAN names not read: {why_vlans}")
    if len(nodes) >= FETCH_CAP or len(log) >= FETCH_CAP or len(rows) >= FETCH_CAP:
        notes.append(
            f"A table hit the {FETCH_CAP} row cap, so the list may be incomplete."
        )
    return {
        "switch": switch,
        "found": True,
        "ips": bool(args.ips),
        "description_shown": bool(getattr(args, "description", False)),
        "ports": ports,
        "counts": dict(sorted(counts.items())),
        "vlan_names": {str(v): vlan_names[v] for v in sorted(used) if v in vlan_names},
        "arp_history_ports_read": asked,
        "notes": notes,
        "how_to_read": "untagged_vlan is NeDi's pvid (a LAG member takes the VLAN of its port-channel, shown in untagged_vlan_from). other_vlans_seen are VLANs of MACs learned on the port (mac-table), of first-seen events "
        "(first-seen-event) and, with --history, of the ARP history of the LLDP neighbour's MAC (arp-history): evidence of "
        "tagged VLANs, not the configuration. status is a reading of the evidence: a port can be in use and show neither an "
        "LLDP neighbour nor a MAC. "
        + (
            "addresses are what NeDi's ARP tables hold (the last time a router saw the MAC), not DHCP or the "
            "host's own settings; lldp_ip is the management address the host advertises. "
            if args.ips
            else ""
        )
        + PORT_NOT_IN_NEDI,
    }


def table_cell(value, width: int = 40) -> str:
    text = mask_text(str(value)) if value not in (None, "") else "-"
    text = text.replace("|", "/").replace("\n", " ")
    return text if len(text) <= width else text[: width - 1] + "…"


def render_ports_table(result: dict) -> str:
    """The `ports` answer as a Markdown table, built from the already scrubbed result."""
    if not result.get("found"):
        return result.get("note", "")
    ips = bool(result.get("ips"))
    described = bool(result.get("description_shown"))
    columns = [
        ("Port", 40),
        ("State", 40),
        ("Speed", 40),
        ("Untagged VLAN", 40),
        ("Other VLANs seen", 40),
        ("Use", 40),
        ("Host", 40),
        ("MAC", 60),
    ]
    if ips:
        columns.append(("IP (name)", 60))
    if described:
        columns.append(("Description", 40))
    columns.append(("Notes", 100))
    lines = [
        f"**{result['switch']}**: {len(result['ports'])} ports. "
        + ", ".join(f"{count} {status}" for status, count in result["counts"].items())
        + ".",
        "",
        "| " + " | ".join(name for name, _ in columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for entry in result["ports"]:
        host = entry.get("host")
        if host and entry.get("host_source") == "dns":
            host = f"{host} (DNS)"
        elif host and entry.get("host_source") == "label":
            host = f"{host} (label)"  # not seen: it is only what the port was labelled
        other = ", ".join(str(o["vlan"]) for o in entry.get("other_vlans_seen", []))
        notes = [
            flag
            for flag in entry.get("flags", [])
            if described or not flag.startswith("description does not match")
        ]
        if entry.get("lag"):
            notes.append(f"in {entry['lag']}")
        if entry.get("macs_learned"):
            notes.append(f"{entry['macs_learned']} MAC learned")
        if entry.get("traffic_last_cycle") is False:
            notes.append("no traffic last cycle")
        if entry.get("errors_last_cycle"):
            notes.append(f"{entry['errors_last_cycle']} errors last cycle")
        if entry.get("discards_last_cycle"):
            notes.append(f"{entry['discards_last_cycle']} discards last cycle")
        if entry.get("last_mac_seen"):
            notes.append(f"last MAC {entry['last_mac_seen']}")
        untagged = entry.get("untagged_vlan")
        if untagged is not None and entry.get("untagged_vlan_from"):
            untagged = f"{untagged} ({entry['untagged_vlan_from']})"
        macs = ", ".join(entry.get("macs", []))
        if entry.get("more_macs"):
            macs += f" +{entry['more_macs']} more"
        cells = [
            entry["port"],
            entry.get("state"),
            entry.get("speed"),
            untagged,
            other,
            entry["status"],
            host,
            macs,
        ]
        if ips:
            parts = [
                a["ip"] + (f" ({short_name(a['name'])})" if a.get("name") else "")
                for a in entry.get("addresses", [])
            ]
            if entry.get("more_addresses"):
                parts.append(f"+{entry['more_addresses']} more")
            if entry.get("lldp_ip"):
                parts.append(f"LLDP {entry['lldp_ip']}")
            cells.append(", ".join(parts))
        if described:
            cells.append(entry.get("description"))
        cells.append("; ".join(notes))
        lines.append(
            "| "
            + " | ".join(
                table_cell(cell, columns[index][1]) for index, cell in enumerate(cells)
            )
            + " |"
        )
    if result.get("vlan_names"):
        lines += [
            "",
            "VLANs: "
            + "; ".join(
                f"{vlan} = {name}" for vlan, name in result["vlan_names"].items()
            ),
        ]
    lines += [
        "",
        *(f"Note: {note}" for note in result.get("notes", [])),
        "",
        result["how_to_read"],
    ]
    return "\n".join(lines)


def cmd_inventory(client: Client, args) -> dict:
    client.budget = WIDE_BUDGET
    text = valid(args.location, WORD_RE, "location text")
    devices = client.query(
        "devices", ("location", "LIKE", f"%{text}%"), order="device", limit=FETCH_CAP
    )
    capped = (
        len(devices) >= FETCH_CAP
    )  # NeDi stopped at its cap: later devices were never checked
    devices = [
        row
        for row in devices
        if text.lower().replace(" ", "")
        in str(row.get("location") or "").lower().replace(" ", "")
        or all(
            word.lower() in str(row.get("location") or "").lower()
            for word in text.split()
        )
    ]
    shown = devices[: WIDE_BUDGET - 1]
    out = []
    for device_row in shown:
        rows, _names = port_rows(client, device_row["device"])
        states: dict[str, int] = {}
        for row in rows:
            if physical(str(row.get("ifname") or "")):
                label = STATE.get(row.get("ifstat"), f"other({row.get('ifstat')})")
                states[label] = states.get(label, 0) + 1
        lldp = sum(
            1
            for row in rows
            if lldp_names(row.get("comment")) and physical(str(row.get("ifname") or ""))
        )
        busy = sum(
            1
            for row in rows
            if sum(
                number(row.get(c)) for c in ("dindis", "doutdis", "dinerr", "douterr")
            )
            > 0
        )
        view = shape("devices", device_row)
        out.append(
            {
                "device": view["device"],
                "type": view.get("type"),
                "vendor": view.get("vendor"),
                "location": (view.get("location") or "")[:60],
                "last_full_discovery": view.get("lastdis"),
                "ports": states,
                "ports_with_lldp_neighbour": lldp,
                "ports_with_errors_last_cycle": busy,
            }
        )
    return {
        "location": text,
        "devices_found": len(devices),
        "shown": len(out),
        **({"maybe_more": True} if capped else {}),
        "inventory": out,
        **(
            {
                "note": f"Showing the first {len(out)} of {len(devices)} devices (each needs one request): narrow the location text."
            }
            if len(devices) > len(out)
            else {}
        ),
        **(
            {
                "cap_note": f"NeDi returned its {FETCH_CAP} row maximum before the location text was checked here, so more devices may exist: narrow the location text."
            }
            if capped
            else {}
        ),
    }


def final_scrub(value):
    """Nothing with a credential-looking key leaves this program, whatever a command built."""
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, dict):
        return {
            key: final_scrub(item)
            for key, item in value.items()
            if not (isinstance(key, str) and SENSITIVE_KEY.search(key))
        }
    if isinstance(value, list):
        return [final_scrub(item) for item in value]
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="neteng-nedi",
        description="Read-only access to the NeDi network database (JSON output).",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler, help_text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(handler=handler)
        return sub

    def limit(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--limit",
            type=int,
            help=f"rows to show, up to {MAX_LIMIT} (default {DEFAULT_LIMIT})",
        )

    add("status", cmd_status, "check the token, its role and the route to NeDi")
    sub = add("devices", cmd_devices, "find devices; give at least one filter")
    sub.add_argument("--name", help="part of the device name")
    sub.add_argument("--ip", help="exact IPv4 address of the device")
    sub.add_argument("--location", help="part of the location")
    sub.add_argument("--type", help="part of the device type")
    sub.add_argument("--vendor", help="part of the vendor")
    sub.add_argument(
        "--sort", choices=TABLES["devices"], help="sort column, for example lastdis"
    )
    sub.add_argument(
        "--desc", action="store_true", help="sort from the highest value down"
    )
    limit(sub)
    sub = add(
        "device",
        cmd_device,
        "one device (exact name) with its first 10 modules (line cards, power supplies, optics)",
    )
    sub.add_argument("name")
    sub.add_argument(
        "--all-modules", action="store_true", help="print every module, up to 100"
    )
    sub = add(
        "interfaces",
        cmd_interfaces,
        "ports of one device with state, speed, VLAN and errors",
    )
    sub.add_argument("device")
    sub.add_argument(
        "--state", choices=tuple(STATE_FILTER), help="only ports in this state"
    )
    sub.add_argument("--port", help="part of the port name")
    sub.add_argument("--alias", help="part of the port description")
    limit(sub)
    add(
        "where",
        cmd_where,
        "where a MAC, IPv4 address or host name is: switch and port, from the MAC table, LLDP, ARP now and in history",
    ).add_argument("target", help="a MAC, an IPv4 address or part of a host name")
    add(
        "links", cmd_links, "CDP/LLDP neighbours of a device, both directions"
    ).add_argument("device")
    sub = add(
        "port-vlans",
        cmd_port_vlans,
        "per port: the untagged VLAN and the VLANs of the MAC addresses learned on it (counts only)",
    )
    sub.add_argument("device")
    sub.add_argument("--port", help="part of the port name")
    sub.add_argument(
        "--all",
        action="store_true",
        help="also list ports that are down and have no learned MAC",
    )
    sub = add(
        "port",
        cmd_port,
        "one port of a switch: state, VLANs (untagged, learned and seen in ARP history), LLDP neighbour, counters, events",
    )
    sub.add_argument("switch")
    sub.add_argument(
        "port",
        help="Et1, Ethernet1, eth1, Gi1/0/1, GigabitEthernet1/0/1, ge-0/0/1 ... (compared the way people write them)",
    )
    sub = add(
        "ports",
        cmd_ports,
        "every port of a switch in one table: state, speed, VLANs (untagged and seen), use, LLDP neighbour, description",
    )
    sub.add_argument("switch")
    sub.add_argument(
        "--table", action="store_true", help="print a Markdown table instead of JSON"
    )
    sub.add_argument(
        "--history",
        action="store_true",
        help=f"also read the ARP history of up to {HISTORY_PORTS} LLDP hosts to find tagged VLANs",
    )
    sub.add_argument(
        "--ips",
        action="store_true",
        help=f"add the IP addresses and DNS names from NeDi's ARP tables (one request per VLAN subnet, up to {ARP_REQUESTS})",
    )
    sub.add_argument(
        "--description",
        action="store_true",
        help="add the port description column (it is often stale: the Host column comes from LLDP)",
    )
    sub.add_argument(
        "--all",
        action="store_true",
        help="include virtual interfaces (VLAN, loopback, VXLAN)",
    )
    sub.set_defaults(render=render_ports_table)
    sub = add(
        "free-ports",
        cmd_free_ports,
        "ports of a switch that look unused: no link, no description, no LLDP neighbour, no learned MAC",
    )
    sub.add_argument("switch")
    sub = add(
        "vlan-members",
        cmd_vlan_members,
        "the ports of a switch whose untagged VLAN is N, and where MACs were learned in N",
    )
    sub.add_argument("switch")
    sub.add_argument("vlan")
    sub = add(
        "inventory",
        cmd_inventory,
        "the devices at a location with port counts, LLDP coverage and error ports (one request per device)",
    )
    sub.add_argument(
        "--location",
        required=True,
        help="part of the location text, for example a beamline name",
    )
    sub = add(
        "errors",
        cmd_errors,
        "ports of a device ranked by errors and discards, last cycle and total, with the LLDP neighbour",
    )
    sub.add_argument("device")
    limit(sub)
    sub = add(
        "history",
        cmd_history,
        "where a MAC address has moved and which IPv4 addresses it had, or the history of an IPv4 address",
    )
    sub.add_argument("target", help="a MAC or an IPv4 address")
    limit(sub)
    sub = add(
        "events",
        cmd_events,
        "the NeDi event log, newest first (discovery failures, ARP poison warnings, link events)",
    )
    sub.add_argument(
        "--source", help="exact source name, usually the device that raised the event"
    )
    sub.add_argument(
        "--class", dest="klass", help="class prefix, for example ned, sec, ln, if"
    )
    sub.add_argument("--text", help="part of the message")
    sub.add_argument(
        "--level", choices=tuple(LEVEL_FILTER), help="this level and above"
    )
    sub.add_argument("--since", help="hours or days, for example 6h or 2d")
    limit(sub)
    sub = add(
        "lldp-find",
        cmd_lldp_find,
        "which switch port a host, switch or PDU is on, from its LLDP name (soft matching)",
    )
    sub.add_argument(
        "name",
        help="part of the neighbour name; spaces and . _ : / - between words are interchangeable",
    )
    sub.add_argument(
        "--exact",
        action="store_true",
        help="the name must equal NAME, or NAME followed by a dot and a domain",
    )
    limit(sub)
    sub = add("vlans", cmd_vlans, "VLANs of a device, or the devices that carry a VLAN")
    sub.add_argument("--device")
    sub.add_argument("--vlan")
    limit(sub)
    sub = add(
        "networks",
        cmd_networks,
        "IP networks on a device's interfaces, or the interface that holds an IP",
    )
    sub.add_argument("--device")
    sub.add_argument("--ip")
    limit(sub)
    return parser


def main(
    argv: list[str] | None = None, env: dict[str, str] | None = None, sleep=time.sleep
) -> int:
    args = build_parser().parse_args(argv)
    environment = dict(os.environ if env is None else env)
    try:
        site = load_site(environment)
        token, expiry = load_token(site, sleep=sleep)
        client = Client(site, token, expiry, sleep=sleep)
        result = final_scrub(args.handler(client, args))
        render = getattr(args, "render", None)
        print(
            render(result)
            if render and getattr(args, "table", False)
            else json.dumps(result, indent=2, ensure_ascii=False)
        )
    except Fail as err:
        print(f"neteng-nedi: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
