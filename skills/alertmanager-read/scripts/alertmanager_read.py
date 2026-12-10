#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only Alertmanager helper: GET requests to a fixed list of Alertmanager API paths.

The site file, the token and the HTTP requests come from the shared library in skills/_lib (see its docstring for
what it guarantees). This script adds the Alertmanager part: the approved paths, the commands that use them and
the text output. Nothing here can create, change or expire a silence, or send an alert: only GET is ever made.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

UUID = r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
# The only paths a request may use. The path_reg list of the gateway's access rule for this skill (named in the
# site notes) is the same list: change both together. /api/v2/status is left out on purpose (it returns the running configuration).
ALLOWED = [
    re.compile(p)
    for p in (
        r"/-/healthy",
        r"/api/v2/alerts",
        r"/api/v2/alerts/groups",
        r"/api/v2/silences",
        r"/api/v2/receivers",
        rf"/api/v2/silence/{UUID}",
    )
]
LABEL_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# A label name is a plain identifier or, as matchers_text() prints a name that is not one, a double-quoted string
# with \\ and \" escapes.
QUOTED_NAME = r'"(?:[^"\\\x00-\x1f\x7f]|\\[^\x00-\x1f\x7f])+"'
MATCHER_RE = re.compile(
    rf"([A-Za-z_][A-Za-z0-9_]*|{QUOTED_NAME})(=~|!~|!=|=)[^\x00-\x1f\x7f]{{1,200}}"
)
RECEIVER_RE = re.compile(r"[A-Za-z0-9_.*+?|()^$ \[\]{}\\,-]{1,100}")
UUID_RE = re.compile(UUID)
MAX_FILTERS = 10
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
SEVERITY_RANK = {"critical": 0, "warning": 1}
SUMMARY_WIDTH = 200
DISTINCT_WIDTH = 120  # the labels that tell look-alike alerts apart
MAX_GROUP_ALERTS = 20  # alerts printed per group; a PagerDuty group can hold hundreds
SILENCE_STATES = {
    "current": ("active", "pending"),
    "active": ("active",),
    "pending": ("pending",),
    "expired": ("expired",),
    "all": ("active", "pending", "expired"),
}


class Parser(argparse.ArgumentParser):
    """argparse that stops with an Exit instead of calling sys.exit, so the tests and run() see the code."""

    def error(self, message: str):
        raise lib.Exit(2, f"{self.format_usage()}{self.prog}: error: {message}")

    def exit(self, status: int = 0, message: str | None = None):
        raise lib.Exit(status, message.rstrip() if message else None)


def matcher(text: str) -> str:
    if not MATCHER_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(
            f'not a matcher such as alertname="Name" or severity=~"crit.*": {text}'
        )
    return text


def receiver(text: str) -> str:
    if not RECEIVER_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(f"not a receiver name or pattern: {text}")
    return text


def silence_id(text: str) -> str:
    if not UUID_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(f"not a silence ID (a UUID): {text}")
    return text.lower()


def limit(text: str) -> int:
    if not text.isdigit() or not 1 <= int(text) <= MAX_LIMIT:
        raise argparse.ArgumentTypeError(f"must be a number from 1 to {MAX_LIMIT}")
    return int(text)


def build_parser() -> Parser:
    parser = Parser(
        prog="alertmanager_read.py",
        description="Read-only Alertmanager: alerts, alert groups, silences and receivers.",
    )
    parser.add_argument(
        "--json", action="store_true", help="print the answer as JSON, not as text"
    )
    sub = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text, description=help_text)
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        return p

    def alert_options(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--filter", action="append", type=matcher, default=[], metavar="MATCHER",
            help='label matcher such as alertname="Name" (repeat for more; all must match)',
        )  # fmt: skip
        p.add_argument(
            "--receiver", type=receiver, help="only alerts sent to this receiver (a regular expression)"
        )  # fmt: skip
        p.add_argument(
            "--silenced", action="store_true", help="include silenced alerts"
        )
        p.add_argument(
            "--inhibited", action="store_true", help="include inhibited alerts"
        )
        p.add_argument("--limit", type=limit, default=DEFAULT_LIMIT, help=f"at most this many (default {DEFAULT_LIMIT})")  # fmt: skip

    add("health", "is Alertmanager answering (GET /-/healthy)")
    alerts = add(
        "alerts",
        "alerts that are firing (add --silenced or --inhibited to see those too)",
    )
    alert_options(alerts)
    shape = alerts.add_mutually_exclusive_group()
    shape.add_argument(
        "--labels", action="store_true", help="print every label of each alert"
    )
    shape.add_argument(
        "--summary", action="store_true",
        help="one line per alert name and severity: how many, and when the oldest and newest started",
    )  # fmt: skip
    groups = add("groups", "alerts as Alertmanager groups them for each receiver")
    alert_options(groups)
    silences = add(
        "silences", "silences (active and pending unless --state says otherwise)"
    )
    silences.add_argument("--state", choices=sorted(SILENCE_STATES), default="current")
    silences.add_argument("--filter", action="append", type=matcher, default=[], metavar="MATCHER",
                          help="only silences holding this exact matcher: same name, operator and value "
                               "(repeat for more); it does not test which alerts a silence covers")  # fmt: skip
    silences.add_argument("--limit", type=limit, default=DEFAULT_LIMIT, help=f"at most this many (default {DEFAULT_LIMIT})")  # fmt: skip
    silence = add("silence", "one silence by its ID")
    silence.add_argument("id", type=silence_id)
    add("receivers", "the names of the receivers Alertmanager sends to")
    return parser


# --- Output ----------------------------------------------------------------------------------------------------
def when(text: Any) -> str:
    """A time from Alertmanager in US Eastern with the zone written out (UTC where the host has no zone data)."""
    moment = lib.iso_to_datetime(text)
    if moment is None:
        return "-"
    return lib.eastern(moment) or moment.astimezone(UTC).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def age(text: Any, now: datetime) -> str:
    moment = lib.iso_to_datetime(text)
    if moment is None:
        return "?"
    seconds = max(0, int((now - moment).total_seconds()))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days}d{hours:02d}h"
    return f"{hours}h{minutes:02d}m" if hours else f"{minutes}m"


def short(text: Any, width: int = SUMMARY_WIDTH) -> str:
    one = " ".join(str(text).split())
    return one if len(one) <= width else one[: width - 1] + "…"


def clip(text: Any, width: int = SUMMARY_WIDTH) -> str:
    """Like short() but keeps every space (they matter in a matcher value); a line break is shown as \\n."""
    one = str(text).replace("\n", "\\n")
    return one if len(one) <= width else one[: width - 1] + "…"


def severity_of(alert: dict[str, Any]) -> str:
    return str((alert.get("labels") or {}).get("severity", "-"))


def sort_alerts(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def key(a: dict[str, Any]):
        labels = a.get("labels") or {}
        return (
            SEVERITY_RANK.get(severity_of(a), 2),
            str(labels.get("alertname", "")),
            str(labels.get("instance", "")),
            sorted((str(k), str(v)) for k, v in labels.items()),
        )

    return sorted(alerts, key=key)


def where_of(alert: dict[str, Any]) -> str:
    labels = alert.get("labels") or {}
    return str(labels.get("instance") or labels.get("host") or labels.get("job") or "-")


def tell_apart(alerts: list[dict[str, Any]]) -> dict[int, str]:
    """For alerts that share an alertname and place, the labels whose values differ (by id() of the alert).

    One host can fire the same alert for several disks, interfaces or scrape jobs; without these labels the lines
    look identical.
    """
    sets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for alert in alerts:
        name = str((alert.get("labels") or {}).get("alertname", "?"))
        sets.setdefault((name, where_of(alert)), []).append(alert)
    out: dict[int, str] = {}
    for members in sets.values():
        if len(members) < 2:
            continue
        all_labels = [m.get("labels") or {} for m in members]
        keys = sorted(
            k
            for k in set().union(*all_labels)
            if len({str(labels.get(k, "")) for labels in all_labels}) > 1
        )
        for member, labels in zip(members, all_labels):
            if keys:
                out[id(member)] = clip(
                    ", ".join(f"{k}={labels.get(k, '')}" for k in keys), DISTINCT_WIDTH
                )
    return out


def alert_lines(
    alert: dict[str, Any],
    now: datetime,
    all_labels: bool,
    indent: str = "",
    distinct: str = "",
) -> list[str]:
    labels = alert.get("labels") or {}
    status = alert.get("status") or {}
    state = str(status.get("state", "?"))
    where = where_of(alert) + (f" ({distinct})" if distinct else "")
    line = (
        f"{indent}{state:<11} {severity_of(alert):<9} {labels.get('alertname', '?')}  {where}  "
        f"since {when(alert.get('startsAt'))} ({age(alert.get('startsAt'), now)})"
    )
    notes = []
    if status.get("silencedBy"):
        notes.append("silenced by " + ", ".join(status["silencedBy"]))
    if status.get("inhibitedBy"):
        notes.append(f"inhibited by {len(status['inhibitedBy'])} alert(s)")
    if status.get("mutedBy"):
        notes.append("muted by time interval " + ", ".join(status["mutedBy"]))
    receivers = [r.get("name", "?") for r in alert.get("receivers") or []]
    if receivers:
        notes.append("receivers " + ", ".join(receivers))
    lines = [line + (f"  [{'; '.join(notes)}]" if notes else "")]
    annotations = alert.get("annotations") or {}
    text = annotations.get("summary") or annotations.get("description")
    if text:
        lines.append(f"{indent}    {short(text)}")
    if all_labels:
        lines.append(
            f"{indent}    labels: "
            + ", ".join(f"{k}={v}" for k, v in sorted(labels.items()))
        )
    return lines


def summary_line(alerts: list[dict[str, Any]], noun: str = "alert") -> str:
    counts: dict[str, int] = {}
    for alert in alerts:
        counts[severity_of(alert)] = counts.get(severity_of(alert), 0) + 1
    parts = ", ".join(
        f"{n} {s}"
        for s, n in sorted(
            counts.items(), key=lambda kv: (SEVERITY_RANK.get(kv[0], 2), kv[0])
        )
    )
    return f"{len(alerts)} {noun}{'' if len(alerts) == 1 else 's'}" + (
        f" ({parts})" if parts else ""
    )


def summarise(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Count alerts by alertname and severity, worst first, then most first; keep the oldest and newest start."""
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for alert in alerts:
        name = str((alert.get("labels") or {}).get("alertname", "?"))
        severity = severity_of(alert)
        row = rows.setdefault(
            (name, severity),
            {"alertname": name, "severity": severity, "count": 0, "suppressed": 0,
             "oldestStartsAt": None, "newestStartsAt": None},
        )  # fmt: skip
        row["count"] += 1
        if (alert.get("status") or {}).get("state") == "suppressed":
            row["suppressed"] += 1
        started = alert.get("startsAt")
        moment = lib.iso_to_datetime(started)
        if moment is None:
            continue
        oldest = lib.iso_to_datetime(row["oldestStartsAt"])
        newest = lib.iso_to_datetime(row["newestStartsAt"])
        if oldest is None or moment < oldest:
            row["oldestStartsAt"] = started
        if newest is None or moment > newest:
            row["newestStartsAt"] = started
    return sorted(
        rows.values(),
        key=lambda r: (
            SEVERITY_RANK.get(r["severity"], 2),
            -r["count"],
            r["alertname"],
        ),
    )


def summary_row(row: dict[str, Any], now: datetime) -> str:
    newest, oldest = row["newestStartsAt"], row["oldestStartsAt"]
    held = f" ({row['suppressed']} suppressed)" if row["suppressed"] else ""
    text = (
        f"{row['count']:>5}  {row['severity']:<9} {row['alertname']}{held}  "
        f"newest {when(newest)} ({age(newest, now)})"
    )
    if row["count"] > 1 and oldest != newest:
        text += f", oldest {when(oldest)} ({age(oldest, now)})"
    return text


def matchers_text(silence: dict[str, Any]) -> str:
    parts = []
    for m in silence.get("matchers") or []:
        op = (
            ("=~" if m.get("isRegex") else "=")
            if m.get("isEqual", True)
            else ("!~" if m.get("isRegex") else "!=")
        )
        name = str(m.get("name", "?"))
        if not LABEL_NAME_RE.fullmatch(name):
            name = quoted(name)
        parts.append(f"{name}{op}{quoted(m.get('value', ''))}")
    return ", ".join(parts) or "-"


def quoted(text: Any) -> str:
    """A matcher value as Alertmanager writes it: in double quotes, with \\, " and line breaks escaped.

    Unquoted, a value holding ", " or "=" reads as several matchers and misstates what a silence covers.
    """
    escaped = str(text).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def silence_lines(silence: dict[str, Any], full: bool = False) -> list[str]:
    """One silence; `full` (a single silence asked for by ID) keeps long matchers and comments whole."""
    state = str((silence.get("status") or {}).get("state", "?"))
    # The full view keeps every character of the matchers and the comment (spaces in a value matter); lines after
    # the first are indented so they stay under the silence.
    whole = lambda text: str(text).replace("\n", "\n      ")
    lines = [
        f"{silence.get('id', '?')}  {state:<8} {when(silence.get('startsAt'))} to {when(silence.get('endsAt'))}",
        f"    matchers: {(whole if full else clip)(matchers_text(silence))}",
        f"    by {silence.get('createdBy', '?')}: {(whole if full else short)(silence.get('comment', ''))}",
    ]
    return lines


# --- Requests --------------------------------------------------------------------------------------------------
def alert_params(args: argparse.Namespace) -> list[tuple[str, str]]:
    params = [
        ("active", "true"),
        ("silenced", "true" if args.silenced else "false"),
        ("inhibited", "true" if args.inhibited else "false"),
    ]
    if args.receiver:
        params.append(("receiver", args.receiver))
    params += [("filter", f) for f in args.filter]
    return params


def warn_if_empty(found: int, args: argparse.Namespace, noun: str = "alerts") -> None:
    """An empty answer is easy to misread as "not firing": say what was left out."""
    if found:
        return
    hints = []
    if not (args.silenced and args.inhibited):
        hints.append(
            "silenced and inhibited alerts are left out unless --silenced and --inhibited are given"
        )
    if args.receiver:
        hints.append(
            "--receiver must match a whole receiver name (add .* to match part of one; the receivers command "
            "lists them)"
        )
    if hints:
        lib.warn(f"No {noun} found; " + "; ".join(hints) + ".")


def not_found() -> lib.Exit:
    """A 404 that is not Alertmanager's own JSON is the balancer's page: say what it means, without the page."""
    return lib.Exit(
        22,
        "Alertmanager request failed (HTTP 404). Either the path is not published by the API or the "
        "gateway's access rule for Alertmanager is not deployed (or its DNS name does not exist) yet.",
    )


def get(client: lib.Client, path: str, params: list[tuple[str, str]]) -> Any:
    try:
        return client.get_json(path, params)
    except lib.RequestFailed as exc:
        get_failed(exc)


def get_failed(exc: lib.RequestFailed) -> NoReturn:
    if exc.status == 404 and not exc.body.lstrip().startswith(("{", '"')):
        raise not_found() from None
    lib.show_failure(exc, "Alertmanager")


def command_health(client: lib.Client, args: argparse.Namespace) -> None:
    try:
        reply = client.get("/-/healthy")
    except lib.RequestFailed as exc:
        get_failed(exc)
    if reply.status >= 300:
        get_failed(lib.RequestFailed(reply.status, reply.body))
    text = reply.body.strip() or "OK"
    if args.json:
        lib.dump({"healthy": True, "answer": text})
    else:
        print(text)


def command_alerts(client: lib.Client, args: argparse.Namespace, now: datetime) -> None:
    alerts = get(client, "/api/v2/alerts", alert_params(args))
    if not isinstance(alerts, list):
        lib.die("Unexpected answer from Alertmanager (not a list of alerts).")
    warn_if_empty(len(alerts), args)
    if args.summary:
        rows = summarise(alerts)
        shown_rows = rows[: args.limit]
        if args.json:
            lib.dump(shown_rows)
        else:
            for row in shown_rows:
                print(summary_row(row, now))
            print(summary_line(alerts))
        if len(rows) > len(shown_rows):
            lib.warn(
                f"{len(rows) - len(shown_rows)} more alert names not shown (raise --limit or add --filter)."
            )
        return
    alerts = sort_alerts(alerts)
    shown = alerts[: args.limit]
    if args.json:
        lib.dump(shown)
    else:
        distinct = {} if args.labels else tell_apart(alerts)
        for alert in shown:
            print(
                "\n".join(
                    alert_lines(
                        alert, now, args.labels, "", distinct.get(id(alert), "")
                    )
                )
            )
        print(summary_line(alerts))
    if len(alerts) > len(shown):
        lib.warn(
            f"{len(alerts) - len(shown)} more not shown (raise --limit or add --filter)."
        )


def command_groups(client: lib.Client, args: argparse.Namespace, now: datetime) -> None:
    groups = get(client, "/api/v2/alerts/groups", alert_params(args))
    if not isinstance(groups, list):
        lib.die("Unexpected answer from Alertmanager (not a list of groups).")
    warn_if_empty(len(groups), args, "groups")
    shown = groups[: args.limit]
    omitted = 0
    if args.json:
        out = []
        for group in shown:
            members = sort_alerts(group.get("alerts") or [])
            extra = max(0, len(members) - MAX_GROUP_ALERTS)
            omitted += extra
            out.append({**group, "alerts": members[:MAX_GROUP_ALERTS], "alertsTotal": len(members),
                        "alertsOmitted": extra})  # fmt: skip
        lib.dump(out)
    else:
        for group in shown:
            name = (group.get("receiver") or {}).get("name", "?")
            labels = ", ".join(
                f"{k}={v}" for k, v in sorted((group.get("labels") or {}).items())
            )
            members = sort_alerts(group.get("alerts") or [])
            print(f"receiver {name}  {{{labels}}}  {summary_line(members)}")
            distinct = tell_apart(members)
            for alert in members[:MAX_GROUP_ALERTS]:
                print(
                    "\n".join(
                        alert_lines(
                            alert, now, False, "  ", distinct.get(id(alert), "")
                        )
                    )
                )
            if len(members) > MAX_GROUP_ALERTS:
                omitted += len(members) - MAX_GROUP_ALERTS
                print(
                    f"  … {len(members) - MAX_GROUP_ALERTS} more alerts in this group"
                )
        print(f"{len(groups)} group{'' if len(groups) == 1 else 's'}")
    if len(groups) > len(shown):
        lib.warn(
            f"{len(groups) - len(shown)} more groups not shown (raise --limit or add --filter)."
        )
    if omitted:
        lib.warn(
            f"{omitted} alerts not shown: at most {MAX_GROUP_ALERTS} per group (use alerts --receiver and --filter)."
        )


def command_silences(client: lib.Client, args: argparse.Namespace) -> None:
    wanted = SILENCE_STATES[args.state]
    params = [
        (state, "true" if state in wanted else "false")
        for state in ("active", "pending", "expired")
    ]
    params += [("filter", f) for f in args.filter]
    silences = get(client, "/api/v2/silences", params)
    if not isinstance(silences, list):
        lib.die("Unexpected answer from Alertmanager (not a list of silences).")
    kept = [s for s in silences if (s.get("status") or {}).get("state") in wanted]
    if not kept and args.filter:
        lib.warn(
            "No silences found; --filter finds only silences with an identical matcher (same name, operator and "
            "value), not every silence that would cover such an alert. To see whether an alert is silenced, use "
            "alerts --silenced --inhibited --filter ... and read 'silenced by'."
        )
    kept.sort(key=lambda s: str(s.get("endsAt", "")), reverse=True)
    shown = kept[: args.limit]
    if args.json:
        lib.dump(shown)
    else:
        for silence in shown:
            print("\n".join(silence_lines(silence)))
        print(f"{len(kept)} silence{'' if len(kept) == 1 else 's'} ({args.state})")
    if len(kept) > len(shown):
        lib.warn(f"{len(kept) - len(shown)} more not shown (raise --limit).")


def command_silence(client: lib.Client, args: argparse.Namespace) -> None:
    try:
        silence = client.get_json(f"/api/v2/silence/{args.id}", [])
    except lib.RequestFailed as exc:
        # Alertmanager answers an unknown silence ID with 404 and an empty body; the balancer's 404 is a page.
        if exc.status == 404 and not exc.body.strip():
            raise lib.Exit(
                22,
                f"No silence with ID {args.id}. Alertmanager forgets expired silences after its retention "
                "period (120 hours unless changed).",
            ) from None
        get_failed(exc)
    if args.json:
        lib.dump(silence)
    else:
        print("\n".join(silence_lines(silence, full=True)))


def command_receivers(client: lib.Client, args: argparse.Namespace) -> None:
    receivers = get(client, "/api/v2/receivers", [])
    if not isinstance(receivers, list):
        lib.die("Unexpected answer from Alertmanager (not a list of receivers).")
    if args.json:
        lib.dump(receivers)
    else:
        for item in receivers:
            print(item.get("name", "?"))


def make_client(
    args: argparse.Namespace,
    site_file: Path | None,
    transport: lib.Transport | None,
    clock: lib.Clock,
) -> lib.Client:
    headers = {"Accept": "application/json"}
    where = lib.endpoint(
        lib.SiteFile(site_file), "ALERTMANAGER_API_URL", "ALERTMANAGER_API_ROLE"
    )
    return lib.Client(where, clock, transport, ALLOWED, headers=headers)


def run(
    argv: list[str],
    site_file: Path | None = None,
    transport: lib.Transport | None = None,
    clock: lib.Clock | None = None,
) -> int:
    """Run one command and return the exit code. `site_file`, `transport` and `clock` are for the tests only."""
    try:
        args = build_parser().parse_args(argv)
        if len(getattr(args, "filter", [])) > MAX_FILTERS:
            raise lib.Exit(
                2,
                f"At most {MAX_FILTERS} --filter options; this asked for {len(args.filter)}.",
            )
        clock = clock or lib.Clock()
        client = make_client(args, site_file, transport, clock)
        now = datetime.fromtimestamp(clock.now_ns() / 1e9, UTC)
        if args.command == "health":
            command_health(client, args)
        elif args.command == "alerts":
            command_alerts(client, args, now)
        elif args.command == "groups":
            command_groups(client, args, now)
        elif args.command == "silences":
            command_silences(client, args)
        elif args.command == "silence":
            command_silence(client, args)
        elif args.command == "receivers":
            command_receivers(client, args)
    except lib.Exit as exc:
        if exc.message:
            lib.warn(exc.message)
        return exc.code
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
