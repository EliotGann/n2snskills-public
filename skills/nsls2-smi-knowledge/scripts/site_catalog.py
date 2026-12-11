# SPDX-License-Identifier: BSD-3-Clause
"""Validate and search a bounded source catalog, without making service requests."""

import itertools
import re

ID = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")
PV = re.compile(r"[A-Za-z0-9_:{}.-]{1,160}\Z")
PATTERN = re.compile(r"[A-Za-z0-9_:{}.%\-]{1,200}\Z")
MACRO = re.compile(r"%([A-Z][A-Z0-9_]*)%")
VALUE = re.compile(r"[A-Za-z0-9_.-]{1,40}\Z")
ROLES = {
    "candidate-readback",
    "candidate-status",
    "permit",
    "derived",
    "session-only",
    "derived-or-session-only",
    "command-value-not-readback",
    "unclassified-screen-binding",
}
MAX_RESULTS = 20
MAX_EXPANSIONS = 2000


def text(value, label, maximum=500):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError("invalid catalog " + label)


def expand(family):
    pattern = family.get("pattern")
    values = family.get("values", {})
    if pattern is None:
        if "values" in family:
            raise ValueError("catalog values require a pattern")
        return []
    if not isinstance(pattern, str) or not PATTERN.fullmatch(pattern):
        raise ValueError("invalid catalog pattern")
    if not isinstance(values, dict) or len(values) > 4:
        raise ValueError("invalid catalog expansion values")
    names = set(MACRO.findall(pattern))
    if names != set(values) or "%" in MACRO.sub("", pattern):
        raise ValueError("unresolved catalog pattern")
    count = 1
    for options in values.values():
        if (
            not isinstance(options, list)
            or not options
            or len(options) > 100
            or any(not isinstance(v, str) or not VALUE.fullmatch(v) for v in options)
            or len(options) != len(set(options))
        ):
            raise ValueError("invalid catalog expansion options")
        count *= len(options)
    if count > 256:
        raise ValueError("catalog family expansion exceeds limit")
    keys = sorted(values)
    result = []
    for combination in itertools.product(*(values[key] for key in keys)):
        mapping = dict(zip(keys, combination))
        pv = MACRO.sub(lambda match, mapping=mapping: mapping[match.group(1)], pattern)
        if not PV.fullmatch(pv):
            raise ValueError("invalid expanded catalog expression")
        result.append(pv)
    return result


def validate(catalog):
    if not isinstance(catalog, dict) or set(catalog) != {
        "review",
        "sources",
        "families",
    }:
        raise ValueError("invalid site catalog")
    review = catalog["review"]
    if not isinstance(review, dict) or set(review) != {"reviewer", "date", "scope"}:
        raise ValueError("invalid catalog review")
    for value in review.values():
        text(value, "review")
    sources = catalog["sources"]
    if not isinstance(sources, list) or len(sources) > 50:
        raise ValueError("invalid catalog sources")
    source_ids = set()
    for source in sources:
        if not isinstance(source, dict) or set(source) != {"id", "sha256", "status"}:
            raise ValueError("invalid catalog source")
        if (
            not isinstance(source["id"], str)
            or not ID.fullmatch(source["id"])
            or source["id"] in source_ids
        ):
            raise ValueError("invalid catalog source ID")
        if not isinstance(source["sha256"], str) or not re.fullmatch(
            r"[a-f0-9]{64}", source["sha256"]
        ):
            raise ValueError("invalid catalog source hash")
        text(source["status"], "source status")
        source_ids.add(source["id"])
    families = catalog["families"]
    if not isinstance(families, list) or len(families) > 500:
        raise ValueError("invalid catalog families")
    family_ids = set()
    total = 0
    required = {"id", "component", "label", "role", "source", "basis"}
    optional = {
        "pattern",
        "values",
        "units",
        "dependencies",
        "additional_sources",
        "archive_metadata",
    }
    for family in families:
        if (
            not isinstance(family, dict)
            or not required <= set(family)
            or set(family) - required - optional
        ):
            raise ValueError("invalid catalog family fields")
        identifier = family["id"]
        if (
            not isinstance(identifier, str)
            or not ID.fullmatch(identifier)
            or identifier in family_ids
        ):
            raise ValueError("invalid catalog family ID")
        family_ids.add(identifier)
        if family["role"] not in ROLES or family["source"] not in source_ids:
            raise ValueError("invalid catalog role or source")
        for key in ("component", "label", "basis"):
            text(family[key], key)
        if "units" in family:
            text(family["units"], "units")
        for key in ("dependencies", "additional_sources"):
            values = family.get(key, [])
            if (
                not isinstance(values, list)
                or len(values) > 30
                or any(not isinstance(v, str) or not ID.fullmatch(v) for v in values)
            ):
                raise ValueError("invalid catalog references")
        if any(s not in source_ids for s in family.get("additional_sources", [])):
            raise ValueError("unknown additional catalog source")
        metadata = family.get("archive_metadata")
        if metadata is not None:
            if not isinstance(metadata, dict) or set(metadata) != {
                "as_of",
                "target",
                "units",
                "sample_coverage",
            }:
                raise ValueError("invalid archive metadata")
            for value in metadata.values():
                text(value, "archive metadata")
        total += len(expand(family))
        if total > MAX_EXPANSIONS:
            raise ValueError("catalog expansion exceeds limit")
    if any(
        dep not in family_ids
        for family in families
        for dep in family.get("dependencies", [])
    ):
        raise ValueError("unknown catalog dependency")


def search(catalog, signals, argument):
    if not isinstance(argument, str) or not argument.strip() or len(argument) > 160:
        raise ValueError("catalog search text must be nonempty and bounded")
    needle = argument.casefold()
    matches = []
    for family in catalog["families"]:
        expanded = expand(family)
        haystack = (
            family["id"],
            family["component"],
            family["label"],
            family["role"],
            family["basis"],
            *expanded,
        )
        if any(needle in value.casefold() for value in haystack):
            specific = [value for value in expanded if needle in value.casefold()]
            selected = specific or expanded
            matches.append(
                {
                    **family,
                    "expressions": selected[:MAX_RESULTS],
                    "total_expressions": len(expanded),
                    "expressions_truncated": len(selected) > MAX_RESULTS,
                }
            )
    diagnostics = [
        signal
        for signal in signals
        if signal["status"] != "retired"
        and any(
            needle in signal[key].casefold()
            for key in ("id", "pv", "description", "role")
        )
    ]
    return {
        "scope": "Catalog and diagnostic mappings are not live state, archive sample coverage, query permission or detector protection. No service contacted.",
        "query": argument,
        "families": matches[:MAX_RESULTS],
        "total_families": len(matches),
        "diagnostics": diagnostics[:MAX_RESULTS],
        "total_diagnostics": len(diagnostics),
        "truncated": len(matches) > MAX_RESULTS or len(diagnostics) > MAX_RESULTS,
    }
