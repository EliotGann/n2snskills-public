#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
# SPDX-License-Identifier: BSD-3-Clause
"""Read reviewed, non-secret SMI site mappings; never contact a service.

Site facts are optional and independently managed. A result is not live state,
an operating procedure, a PV security policy or authorization to perform a read.
"""

import argparse
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import site_catalog

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

SITE = lib.default_site_file().with_name("smi.json")
MAX_BYTES = 2 * 1024 * 1024
MAX_SIGNALS = 2000
MAX_BUNDLE = 20
MAX_RESULTS = 20
ID = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")
PV = re.compile(r"[A-Za-z0-9_:{}.-]{1,160}\Z")
ROLES = {
    "current",
    "ready",
    "permit",
    "shutter-position",
    "intensity",
    "foil-position",
    "temperature",
    "pressure",
    "other-readback",
}
COMMAND = re.compile(r"(?:-Cmd|:Cmd|\.PROC|\.VAL|(?:-|:)SP|_SP)$", re.IGNORECASE)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate site configuration field")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("nonfinite value in site configuration")


def load(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("site configuration exceeds size limit")
    return json.loads(
        raw, object_pairs_hook=unique_keys, parse_constant=reject_constant
    )


def indexed(items, label, maximum):
    if not isinstance(items, list) or len(items) > maximum:
        raise ValueError("invalid or oversized " + label)
    out = {}
    for item in items:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not ID.fullmatch(item["id"])
        ):
            raise ValueError("invalid " + label + " ID")
        if item["id"] in out:
            raise ValueError("duplicate " + label + " ID")
        out[item["id"]] = item
    return out


def validate(data):
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data.get("schema_version") not in (1, 2)
        or data.get("site") != "smi"
    ):
        raise ValueError("unsupported SMI site configuration")
    if set(data) - {
        "schema_version",
        "site",
        "signals",
        "bundles",
        "workstation_context",
        "catalog",
    }:
        raise ValueError("unrecognized site configuration field")
    if "workstation_context" in data:
        if data["schema_version"] != 2:
            raise ValueError("workstation context requires site schema 2")
        # A separate consumer owns the workstation policy. No value from this
        # section is used for lookup, returned, or interpreted as permission.
        if not isinstance(data["workstation_context"], dict):
            raise ValueError("invalid workstation context section")
    if "catalog" in data:
        if data["schema_version"] != 2:
            raise ValueError("catalog requires site schema 2")
        site_catalog.validate(data["catalog"])
    signals = indexed(data.get("signals"), "signals", MAX_SIGNALS)
    bundles = indexed(data.get("bundles"), "bundles", 100)
    for item in signals.values():
        if set(item) - {
            "id",
            "status",
            "role",
            "pv",
            "archiver",
            "endstations",
            "description",
            "source",
            "limitations",
            "review",
        }:
            raise ValueError("unrecognized signal field")
        if item.get("status") not in ("candidate", "reviewed", "retired"):
            raise ValueError("invalid signal review status")
        if item.get("role") not in ROLES:
            raise ValueError("invalid signal role")
        if not isinstance(item.get("pv"), str) or not PV.fullmatch(item["pv"]):
            raise ValueError("invalid signal PV syntax")
        if COMMAND.search(item["pv"]):
            raise ValueError(
                "command/setpoint-looking PV cannot be a diagnostic mapping"
            )
        if item.get("archiver") not in ("smi", "acc", None):
            raise ValueError("invalid Archiver target")
        endstations = item.get("endstations")
        if (
            not isinstance(endstations, list)
            or not endstations
            or any(x not in ("shared", "swaxs", "opls") for x in endstations)
        ):
            raise ValueError("invalid endstation scope")
        for key in ("description", "source", "limitations"):
            if (
                not isinstance(item.get(key), str)
                or not item[key].strip()
                or len(item[key]) > 500
            ):
                raise ValueError("signal requires bounded " + key)
        if item["status"] == "reviewed" or "review" in item:
            review = item.get("review")
            if (
                not isinstance(review, dict)
                or not isinstance(review.get("reviewer"), str)
                or not review["reviewer"].strip()
            ):
                raise ValueError("reviewed signal requires a named reviewer")
            optional = {
                "owner",
                "configuration",
                "source_revision",
                "audience",
                "verification_scope",
            }
            if (
                not {"reviewer", "date"} <= set(review)
                or set(review) - {"reviewer", "date"} - optional
            ):
                raise ValueError("invalid signal review fields")
            for key in optional & set(review):
                if (
                    not isinstance(review[key], str)
                    or not review[key].strip()
                    or len(review[key]) > 500
                ):
                    raise ValueError("invalid bounded review metadata")
            try:
                text = review.get("date", "")
                if not isinstance(text, str) or not re.fullmatch(
                    r"\d{4}-\d{2}-\d{2}", text
                ):
                    raise ValueError("invalid date")
                reviewed = date.fromisoformat(text)
            except (TypeError, ValueError):
                raise ValueError("reviewed signal requires an ISO review date")
            # Review dates use the UTC calendar on every consumer/controller.
            today = datetime.now(timezone.utc).date()  # noqa: UP017 -- controller Python 3.9 compatibility
            if reviewed > today:
                raise ValueError("signal review date is in the future")
    for bundle in bundles.values():
        if set(bundle) != {"id", "signals"}:
            raise ValueError("unrecognized bundle field")
        members = bundle.get("signals")
        if (
            not isinstance(members, list)
            or not members
            or len(members) > MAX_BUNDLE
            or len(members) != len(set(members))
        ):
            raise ValueError("invalid bundle members or over 20-signal limit")
        if any(member not in signals for member in members):
            raise ValueError("bundle references an unknown signal")
        if len({signals[member]["pv"] for member in members}) != len(members):
            raise ValueError("bundle has duplicate PV mappings")
    return signals, bundles


def query(data, command, argument, endstation="swaxs"):
    if endstation not in ("swaxs", "opls"):
        raise ValueError("unknown endstation")
    signals, bundles = validate(data)
    if command == "catalog":
        if "catalog" not in data:
            raise ValueError("site catalog unavailable")
        return site_catalog.search(data["catalog"], list(signals.values()), argument)
    if command == "bundle":
        if argument not in bundles:
            raise ValueError("unknown bundle")
        selected = [signals[key] for key in bundles[argument]["signals"]]
    elif command == "find":
        if not argument or not argument.strip():
            raise ValueError("search text must not be empty")
        needle = argument.casefold()
        selected = [
            item
            for item in signals.values()
            if any(
                needle in item[key].casefold() for key in ("id", "description", "role")
            )
        ]
    else:
        raise ValueError("unknown operation")
    accepted = [
        item
        for item in selected
        if item["status"] == "reviewed"
        and (endstation in item["endstations"] or "shared" in item["endstations"])
    ]
    omitted = [
        {
            "id": item["id"],
            "reason": "not-reviewed"
            if item["status"] != "reviewed"
            else "endstation-mismatch",
        }
        for item in selected
        if item not in accepted
    ]
    return {
        "scope": "Reviewed configuration facts only; no service was contacted and no live state or read authorization is implied.",
        "query": argument,
        "endstation": endstation,
        "signals": accepted[:MAX_RESULTS],
        "total_reviewed": len(accepted),
        "omitted": omitted[:MAX_RESULTS],
        "total_omitted": len(omitted),
        "truncated": len(accepted) > MAX_RESULTS or len(omitted) > MAX_RESULTS,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("bundle", "find", "catalog"))
    parser.add_argument("argument")
    parser.add_argument("--endstation", choices=("swaxs", "opls"), default="swaxs")
    parser.add_argument(
        "--site", type=Path, default=SITE, help="optional explicit offline site file"
    )
    args = parser.parse_args(argv)
    try:
        result = query(load(args.site), args.command, args.argument, args.endstation)
    except (OSError, ValueError, TypeError, RecursionError) as error:
        print(f"SMI site mapping unavailable: {error}", file=sys.stderr)
        return 1
    lib.dump(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
