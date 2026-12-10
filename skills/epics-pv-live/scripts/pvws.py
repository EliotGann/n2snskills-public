#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["websockets==17.3"]
# ///
"""Read live EPICS PV values from a PVWS web socket (read-only): get, watch, ping."""

import argparse
import asyncio
import base64
import hashlib
import json
import math
import operator
import os
import re
import struct
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

# Hosts and names come from _site/nsls2.env, which Ansible deploys beside the skills (this script
# is in <skills>/<skill>/scripts/; its path is resolved through symbolic links first). It is
# read as data, never executed: every line must be KEY=value with a restricted character set,
# and the URL must be an https host under .nsls2.bnl.gov, so the bearer token cannot be sent
# anywhere else even if a local copy is edited.
SITE_LINE = re.compile(r"([A-Z][A-Z0-9_]*)=([A-Za-z0-9._:/=,@ -]*)")
URL_RE = re.compile(
    r"https://[a-z0-9-]+(\.[a-z0-9-]+)*\.nsls2\.bnl\.gov(/[A-Za-z0-9._/-]*)?"
)
DIRECT_RE = re.compile(r"wss://[a-z0-9-]+(\.[a-z0-9-]+)*\.nsls2\.bnl\.gov/pvws/pv")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SUBPATH_RE = re.compile(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")
TOKEN_RE = re.compile(r"^[^.]+\.[^.]+\.[^.]+$")
PV_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_:{}.$\[\]<>-]{0,127}")
COND_RE = re.compile(r"\s*(value|text|severity)\s*(<=|>=|==|!=|<|>)\s*(\S.*?)\s*")

WS_PATH = "/pvws/pv"
META_KEYS = ("vtype", "units", "precision")
MAX_PVS = 20
GET_TIMEOUT, GET_TIMEOUT_MAX = 5.0, 15.0
WATCH_SECONDS, WATCH_SECONDS_MAX = 60.0, 300.0
MAX_UPDATES = 1000
MAX_MESSAGE_BYTES = 2 * 1024 * 1024
SUMMARY_ABOVE = 100
FULL_MAX = 10000
OPEN_TIMEOUT = 10
EXIT_NOT_CONNECTED = 3
EXIT_NOT_MET = 4

# little-endian element format and size, as written by PVWS (Vtype2Json)
ARRAY_KEYS = {
    "b64dbl": ("d", 8),
    "b64flt": ("f", 4),
    "b64srt": ("h", 2),
    "b64byt": ("b", 1),
    "b64int": ("i", 4),
}
ALLOWED_SEND = {"subscribe", "clear", "echo"}
OPS = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
}


@dataclass(frozen=True)
class Target:
    uri: str
    token: str | None = None
    role: str = ""
    scope: str = ""
    ask_user: str = ""


def die(message: str) -> NoReturn:
    print(message, file=sys.stderr)
    raise SystemExit(1)


def note(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def site_values() -> dict[str, str]:
    path = Path(__file__).resolve().parents[2] / "_site" / "nsls2.env"
    try:
        text = path.read_text()
    except OSError:
        die(
            f"Site file {path} is missing: the site data for these skills is not deployed "
            "here. Ask an administrator; do not guess hosts."
        )
    values: dict[str, str] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = SITE_LINE.fullmatch(line)
        if match is None:
            die(f"Malformed line in {path}; refusing to run.")
        values[match.group(1)] = match.group(2)
    return values


def load_site() -> dict[str, str]:
    values = site_values()

    def get(key: str, pattern: re.Pattern[str]) -> str:
        value = values.get(key)
        if value is None:
            die(f"{key} is not set in the site file.")
        if pattern.fullmatch(value) is None:
            die(f"{key} in the site file has an unexpected value; refusing to run.")
        return value

    url = get("PVWS_URL", URL_RE)
    subpath = get("PVWS_TOKEN_SUBPATH", SUBPATH_RE)
    if ".." in subpath:
        die(
            "PVWS_TOKEN_SUBPATH in the site file has an unexpected value; refusing to run."
        )
    return {
        "uri": "wss://" + url[len("https://") :].rstrip("/") + WS_PATH,
        "role": get("PVWS_ROLE", NAME_RE),
        "scope": get("PVWS_SCOPE", NAME_RE),
        "ask_user": f"Ask the user to run {get('PVWS_TOKEN_HELPER', NAME_RE)} on the host",
        "subpath": subpath,
    }


def token_path(subpath: str) -> Path:
    creds = os.environ.get("N2SN_CREDS_DIR") or os.path.join(
        os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
        "nsls2",
        "creds",
    )
    return Path(creds) / subpath


def read_token(path: Path) -> str | None:
    try:
        tok = "".join(path.read_text().split())
    except (OSError, UnicodeDecodeError):
        return None
    return tok if TOKEN_RE.match(tok) else None


def load_token(path: Path, ask_user: str) -> str:
    """Return a well-formed, unexpired token; never prints the token or its claims."""
    if not path.exists():
        die(f"EPICS token missing. {ask_user} (do not try to sign in yourself).")
    tok = read_token(path)
    if tok is None:
        time.sleep(0.2)  # the host-side refresh rewrites the file in place
        tok = read_token(path)
    if tok is None:
        what = "unreadable" if path.exists() and path.stat().st_size else "missing"
        die(f"EPICS token {what}. {ask_user} (do not try to sign in yourself).")
    try:
        payload = tok.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))[
            "exp"
        ]
        if isinstance(exp, bool) or not isinstance(exp, (int, float)):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        # never chain or print: the cause could quote claims
        die(f"EPICS token unreadable. {ask_user} (do not try to sign in yourself).")
    if exp - time.time() < 120:
        die(f"EPICS token expired or about to expire. {ask_user}.")
    return tok


def resolve_target(direct: str | None) -> Target:
    if direct is not None:
        if DIRECT_RE.fullmatch(direct) is None:
            die(
                "--direct must be wss://<host>.nsls2.bnl.gov/pvws/pv; "
                "it connects without a token and is for testing only."
            )
        return Target(uri=direct)
    site = load_site()
    token = load_token(token_path(site["subpath"]), site["ask_user"])
    return Target(
        uri=site["uri"],
        token=token,
        role=site["role"],
        scope=site["scope"],
        ask_user=site["ask_user"],
    )


def valid_pv(name: str) -> str:
    if PV_RE.fullmatch(name) is None:
        raise argparse.ArgumentTypeError(
            f"{name!r} is not a plain PV name (letters, digits and _:{{}}.$[]<>- only; "
            "no URL prefixes such as sim:// or pva://)"
        )
    return name


def bounded_float(low: float, high: float):
    def parse(text: str) -> float:
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
        if not (low <= value <= high):
            raise argparse.ArgumentTypeError(f"must be between {low:g} and {high:g}")
        return value

    return parse


def bounded_int(low: int, high: int):
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text!r} is not an integer") from None
        if not (low <= value <= high):
            raise argparse.ArgumentTypeError(f"must be between {low} and {high}")
        return value

    return parse


def parse_condition(text: str) -> tuple[str, str, float | str]:
    match = COND_RE.fullmatch(text)
    if match is None:
        raise argparse.ArgumentTypeError(
            "use '<value|text|severity> <op> <operand>' with op one of < <= > >= == !="
        )
    field, op, raw = match.groups()
    operand: float | str
    text_operand = raw[1:-1] if len(raw) > 1 and raw[0] == raw[-1] in "'\"" else raw
    if field != "value":
        # text and severity are strings: keep a numeric-looking operand as written,
        # so 'text == 1' matches the text "1"
        if op not in ("==", "!="):
            raise argparse.ArgumentTypeError(f"{op} is only allowed on value")
        return field, op, text_operand
    try:
        operand = float(raw)
        if not math.isfinite(operand):
            raise ValueError
    except ValueError:
        operand = text_operand
    if op not in ("==", "!=") and not isinstance(operand, float):
        raise argparse.ArgumentTypeError(f"{op} needs a number on the right")
    return field, op, operand


def condition_met(cond: tuple[str, str, float | str], state: dict[str, Any]) -> bool:
    field, op, operand = cond
    current = state.get(field)
    if not state.get("connected") or current is None:
        return False
    if isinstance(operand, float):
        if isinstance(current, bool) or not isinstance(current, (int, float)):
            return False
        return OPS[op](float(current), operand)
    return OPS[op](str(current), operand)


def decode_array(key: str, encoded: str) -> list[float | int]:
    code, size = ARRAY_KEYS[key]
    raw = base64.b64decode(encoded, validate=True)
    if len(raw) % size:
        raise ValueError(f"{key} length {len(raw)} is not a multiple of {size}")
    return list(struct.unpack(f"<{len(raw) // size}{code}", raw))


def decode_text(array: list[float | int]) -> str:
    """Long-string PVs (names ending in $) arrive as a byte array, ended by a NUL."""
    raw = bytes(b & 0xFF for b in array)
    return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")


def merge(state: dict[str, Any], message: dict[str, Any]) -> None:
    """Fold an update into the PV state: metadata arrives once, later updates are partial."""
    has_data = False
    new_type = message.get("vtype")
    if new_type is not None and state.get("vtype") not in (None, new_type):
        # the IOC came back with another type: drop everything cached for the old type
        # (payload and metadata such as units and precision), so none of it can be
        # printed as the new type or satisfy a condition
        for key in [k for k in state if k not in ("pv", "connected")]:
            del state[key]
    for key, val in message.items():
        if key in ("type", "pv"):
            continue
        if key in ARRAY_KEYS:
            state["array"] = decode_array(key, val)
            if state["pv"].endswith("$"):
                state["text"] = decode_text(state["array"])  # so --until text works
            has_data = True
        elif key in ("value", "text"):
            state[key] = val
            has_data = True
        else:
            state[key] = val
    # PVWS sends no value, text or array while a PV is disconnected or not served
    state["connected"] = has_data


def iso_time(state: dict[str, Any]) -> str | None:
    seconds, nanos = state.get("seconds"), state.get("nanos")
    if not isinstance(seconds, int) or not isinstance(nanos, int) or seconds <= 0:
        return None
    try:
        stamp = datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, ValueError, OSError):
        return None
    stamp = stamp.replace(microsecond=min(nanos // 1000, 999999))
    return stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def plain(number: Any) -> Any:
    if isinstance(number, float) and not math.isfinite(number):
        return (
            "NaN" if math.isnan(number) else ("Infinity" if number > 0 else "-Infinity")
        )
    return number


def record(
    state: dict[str, Any], full: bool = False, meta: bool = True
) -> dict[str, Any]:
    out: dict[str, Any] = {"pv": state["pv"], "connected": state["connected"]}
    if not state["connected"]:
        out["note"] = (
            "disconnected"
            if "vtype" in state
            else "no value: unknown PV, not on the gateway allowlist, or its IOC is down"
        )
    for key in ("vtype", "severity", "units", "precision"):
        if (key == "severity" or meta) and state.get(key) is not None:
            out[key] = state[key]
    when = iso_time(state) if state["connected"] else None
    if when is not None:
        out["time"] = when
    if state["connected"]:
        array = state.get("array")
        if array is not None and state["pv"].endswith("$"):
            out["text"] = decode_text(array)
        elif array is not None:
            out["length"] = len(array)
            if full or len(array) <= SUMMARY_ABOVE:
                out["value"] = [plain(x) for x in array[:FULL_MAX]]
                if len(array) > FULL_MAX:
                    out["truncated"] = True
            elif array:
                out["array_summary"] = {
                    "min": plain(min(array)),
                    "max": plain(max(array)),
                    "first": [plain(x) for x in array[:10]],
                    "hint": "use --full to print every element (at most 10000)",
                }
        else:
            for key in ("value", "text"):
                if key in state:
                    out[key] = plain(state[key])
    return out


@asynccontextmanager
async def session(target: Target):
    headers = {"Authorization": f"Bearer {target.token}"} if target.token else None
    try:
        async with NoRedirectConnect(
            target.uri,
            proxy=None,
            additional_headers=headers,
            max_size=MAX_MESSAGE_BYTES,
            open_timeout=OPEN_TIMEOUT,
        ) as ws:
            yield ws
    except InvalidStatus as exc:
        status = exc.response.status_code
        if status == 401:
            die(f"Token rejected (invalid or expired). {target.ask_user}.")
        if status == 403:
            if b"insufficient_scope" in (exc.response.body or b""):
                die(f"Access denied: the token lacks the {target.scope} scope.")
            die(f"Access denied: your account lacks the {target.role} role.")
        if status == 404:
            die(
                "PVWS endpoint not found (HTTP 404): the PVWS rule is probably not "
                "deployed on the gateway yet. Report it; retrying will not help."
            )
        die(f"PVWS handshake failed with HTTP {status}.")
    except ConnectionClosed as exc:
        die(f"PVWS closed the connection ({exc}).")
    except (OSError, TimeoutError, WebSocketException) as exc:
        die(f"Cannot use PVWS at {target.uri}: {type(exc).__name__}: {exc}")


class NoRedirectConnect(connect):
    # Reject redirects so a compromised/proxy endpoint cannot leave the allowlisted URI.
    def process_redirect(self, exc):
        return exc


async def send(ws, kind: str, pvs: list[str] | None = None, body: str | None = None):
    """The only messages this client ever sends; never a write."""
    if kind not in ALLOWED_SEND:
        raise ValueError(f"refusing to send {kind!r}")
    message: dict[str, Any] = {"type": kind}
    if pvs is not None:
        message["pvs"] = pvs
    if body is not None:
        message["body"] = body
    await ws.send(json.dumps(message))


async def clear(ws, pvs: list[str]) -> None:
    try:
        await send(ws, "clear", pvs)
    except ConnectionClosed:
        pass


def parse_message(raw: str | bytes) -> dict[str, Any]:
    try:
        message = json.loads(raw)
    except ValueError:
        return {}
    return message if isinstance(message, dict) else {}


def fresh_states(pvs: list[str]) -> dict[str, dict[str, Any]]:
    return {pv: {"pv": pv, "connected": False} for pv in pvs}


def apply_update(states: dict[str, dict[str, Any]], message: dict[str, Any]):
    """Merge an update; return the PV state, or None for other messages."""
    if message.get("type") == "error":
        note(f"PVWS error: {message.get('message')}")
        return None
    if message.get("type") != "update":
        return None
    state = states.get(message.get("pv"))
    if state is None:
        return None
    try:
        merge(state, message)
    except ValueError as exc:
        note(f"Ignoring malformed update for {state['pv']}: {exc}")
        return None
    return state


async def cmd_get(target: Target, pvs: list[str], timeout: float, full: bool) -> int:
    states = fresh_states(pvs)
    waiting = set(pvs)
    async with session(target) as ws:
        await send(ws, "subscribe", pvs)
        try:
            async with asyncio.timeout(timeout):
                async for raw in ws:
                    state = apply_update(states, parse_message(raw))
                    if state is None:
                        continue
                    # a PV that loses its value again is waiting again, so the exit
                    # status matches the records printed below
                    if state["connected"]:
                        waiting.discard(state["pv"])
                    else:
                        waiting.add(state["pv"])
                    if not waiting:
                        break
        except TimeoutError:
            pass
        await clear(ws, pvs)
    for pv in pvs:
        print(json.dumps(record(states[pv], full)), flush=True)
    if waiting:
        note(
            f"{len(waiting)} PV(s) had no value within {timeout:g} s: {' '.join(sorted(waiting))}"
        )
        return EXIT_NOT_CONNECTED
    return 0


async def cmd_watch(
    target: Target,
    pvs: list[str],
    seconds: float,
    max_updates: int,
    cond: tuple[str, str, float | str] | None,
    changes: bool,
    full: bool,
) -> int:
    states = fresh_states(pvs)
    last: dict[str, str] = {}
    described: dict[str, tuple] = {}  # metadata last printed per PV
    printed = 0
    outcome = "time"
    async with session(target) as ws:
        await send(ws, "subscribe", pvs)
        try:
            async with asyncio.timeout(seconds):
                async for raw in ws:
                    state = apply_update(states, parse_message(raw))
                    if state is None:
                        continue
                    # PVWS repeats the first update with the same time and value; with
                    # --changes, updates that differ only in time are skipped too
                    compact = record(state, full, meta=False)
                    if changes:
                        compact.pop("time", None)
                    # a reconnect can change type, units or precision: that counts as a
                    # change even when the value is the same
                    meta_now = tuple(state.get(k) for k in META_KEYS)
                    compact["_meta"] = list(meta_now)
                    # the printed array can be a summary or capped: compare the whole
                    # array too, so a change in an element that is not printed counts
                    # (long strings are compared by their decoded text)
                    array = state.get("array")
                    if array is not None and not state["pv"].endswith("$"):
                        compact["_array"] = hashlib.blake2b(
                            repr(array).encode(), digest_size=16
                        ).hexdigest()
                    key = json.dumps(compact, sort_keys=True)
                    if last.get(state["pv"]) == key:
                        continue
                    last[state["pv"]] = key
                    # type, units and precision are printed when first seen and again
                    # whenever they change
                    rec = record(
                        state, full, meta=described.get(state["pv"]) != meta_now
                    )
                    if state["connected"]:
                        described[state["pv"]] = meta_now
                    print(json.dumps(rec), flush=True)
                    printed += 1
                    if cond is not None and condition_met(cond, state):
                        outcome = "until"
                        break
                    if printed >= max_updates:
                        outcome = "max"
                        break
                else:
                    outcome = "closed"
        except TimeoutError:
            outcome = "time"
        await clear(ws, pvs)
    reasons = {
        "until": "condition met",
        "max": f"reached {max_updates} updates",
        "time": f"{seconds:g} s elapsed",
        "closed": "server closed the connection",
    }
    note(f"watch: stopped, {reasons[outcome]}; {printed} update(s) printed")
    if outcome == "closed":
        return 1
    if cond is not None and outcome != "until":
        return EXIT_NOT_MET
    return 0


async def cmd_ping(target: Target) -> int:
    async with session(target) as ws:
        start = time.monotonic()
        await send(ws, "echo", body="epics-pv-live")
        try:
            async with asyncio.timeout(5):
                async for raw in ws:
                    if parse_message(raw).get("type") == "echo":
                        rtt = (time.monotonic() - start) * 1000
                        print(json.dumps({"ok": True, "rtt_ms": round(rtt, 1)}))
                        return 0
        except TimeoutError:
            pass
    die("No echo reply from PVWS within 5 s.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pvws.py",
        description="Read-only live EPICS PV values over PVWS. Never writes a PV.",
        epilog="Exit codes: 0 ok; 1 error; 3 get: a PV had no value; "
        "4 watch --until: condition not met in time.",
    )
    parser.add_argument(
        "--direct",
        metavar="WSS_URL",
        help="testing only: connect without a token to wss://<host>.nsls2.bnl.gov/pvws/pv",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    get = sub.add_parser("get", help="print the current value of each PV, then exit")
    get.add_argument("pvs", nargs="+", type=valid_pv, metavar="PV")
    get.add_argument(
        "--timeout",
        type=bounded_float(1, GET_TIMEOUT_MAX),
        default=GET_TIMEOUT,
        help=f"seconds to wait for values (default {GET_TIMEOUT:g}, at most {GET_TIMEOUT_MAX:g})",
    )
    get.add_argument("--full", action="store_true", help="print whole arrays")

    watch = sub.add_parser("watch", help="print one JSON line per update")
    watch.add_argument("pvs", nargs="+", type=valid_pv, metavar="PV")
    watch.add_argument(
        "--for",
        dest="seconds",
        type=bounded_float(1, WATCH_SECONDS_MAX),
        default=WATCH_SECONDS,
        help=f"seconds to watch (default {WATCH_SECONDS:g}, at most {WATCH_SECONDS_MAX:g})",
    )
    watch.add_argument(
        "--max-updates",
        type=bounded_int(1, MAX_UPDATES),
        default=MAX_UPDATES,
        help=f"stop after this many printed updates (default and maximum {MAX_UPDATES})",
    )
    watch.add_argument(
        "--until",
        type=parse_condition,
        metavar="COND",
        help="stop when met, for one PV only, e.g. 'value > 300' or 'text == On'",
    )
    watch.add_argument(
        "--changes",
        action="store_true",
        help="skip updates whose value, severity and connection are unchanged",
    )
    watch.add_argument("--full", action="store_true", help="print whole arrays")

    sub.add_parser("ping", help="check the round trip to PVWS")
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in ("get", "watch"):
        args.pvs = list(dict.fromkeys(args.pvs))
        if len(args.pvs) > MAX_PVS:
            parser.error(f"at most {MAX_PVS} PVs per run")
    if args.command == "watch" and args.until is not None and len(args.pvs) != 1:
        parser.error("--until needs exactly one PV")
    target = resolve_target(args.direct)
    if args.command == "get":
        code = asyncio.run(cmd_get(target, args.pvs, args.timeout, args.full))
    elif args.command == "watch":
        code = asyncio.run(
            cmd_watch(
                target,
                args.pvs,
                args.seconds,
                args.max_updates,
                args.until,
                args.changes,
                args.full,
            )
        )
    else:
        code = asyncio.run(cmd_ping(target))
    raise SystemExit(code)


if __name__ == "__main__":
    main()
