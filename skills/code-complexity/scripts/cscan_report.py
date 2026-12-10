"""Findings, hotspots and the text and JSON output."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from cscan_config import HINTS, SECONDARY, SEVERITY_POINTS, SEVERITY_RANK, severity

ENTITY_METRICS = {
    "function": [
        "cc",
        "cog",
        "nest",
        "params",
        "nloc_fn",
        "halstead_volume",
        "mi_fn",
        "crap",
    ],
    "class": ["dit", "lcom4", "wmc", "cbo"],
    "file": ["nloc_file", "mi_file"],
    "module": ["module_ce"],
}
VALUE_KEY = {"module_ce": "ce"}  # the row field that holds the metric
CYCLE_HIGH = 4  # modules in a cycle from which it counts as high


def cycle_severity(group: list[str]) -> str:
    return "high" if len(group) >= CYCLE_HIGH else "warn"


def flag_row(kind: str, row: dict, limits: dict) -> list[dict]:
    """Mark a row with the metrics beyond a threshold; return its findings."""
    row["points"], row["flags"], found = 0, {}, []
    for metric in ENTITY_METRICS[kind]:
        value = row.get(VALUE_KEY.get(metric, metric))
        sev = severity(metric, value, limits)
        if sev is None:
            continue
        row["flags"][metric] = sev
        if metric not in SECONDARY:
            row["points"] += SEVERITY_POINTS[sev]
        found.append(
            {
                "kind": kind,
                "metric": metric,
                "severity": sev,
                "value": value,
                "warn": limits[metric][0],
                "high": limits[metric][1],
                "path": row["path"],
                "name": row.get("name", row["path"]),
                "line": row.get("line"),
                "hints": HINTS[metric],
            }
        )
        if metric == "params" and row.get("params_defaulted") is not None:
            found[-1]["defaulted"] = row["params_defaulted"]
    if all(m in SECONDARY for m in row["flags"]):
        row["flags"], found = {}, []
    return found


def cycle_findings(cycles: list[list[str]]) -> list[dict]:
    return [
        {
            "kind": "module",
            "metric": "cycle",
            "severity": cycle_severity(group),
            "value": len(group),
            "path": group[0],
            "name": " <-> ".join(group),
            "line": None,
            "hints": HINTS["cycle"],
        }
        for group in cycles
    ]


def finding_rank(kind: str, row: dict, found: dict) -> tuple:
    """Sort key that orders findings like the text tables order their rows:
    by the entity's points, cognitive and cyclomatic complexity, then by the
    finding's own severity, so one entity's findings stay together."""
    return (
        -row["points"],
        -(row.get("cog") or 0),
        -(row.get("cc") or 0),
        kind,
        found["path"],
        found["line"] or 0,
        -SEVERITY_RANK[found["severity"]],
    )


def make_findings(report: dict, limits: dict) -> list[dict]:
    """Every finding, worst first. Also sets 'points' and 'flags' on each row."""
    entities = {
        "function": report["functions"],
        "class": report["classes"],
        "file": report["files"],
        "module": list(report["modules"].values()),
    }
    ranked = []
    for kind, rows in entities.items():
        for row in rows:
            for found in flag_row(kind, row, limits):
                ranked.append((finding_rank(kind, row, found), found))
    for found in cycle_findings(report["cycles"]):
        points = SEVERITY_POINTS[found["severity"]]
        ranked.append(((-points, 0, 0, "module", found["path"], 0, 0), found))
    ranked.sort(key=lambda pair: pair[0])
    return [found for _, found in ranked]


def hotspots(
    files: list[dict], churn: dict[str, int] | None, top: Path | None, root: Path
) -> list[dict]:
    """Files ranked by commits in the window times summed cyclomatic complexity."""
    if not churn or top is None:
        return []
    rows = []
    for row in files:
        if not row.get("in_scope", True):
            continue
        key = os.path.relpath(root / row["path"], top).replace(os.sep, "/")
        commits = churn.get(key, 0)
        row["churn"] = commits
        if commits and row["sum_cc"] > 1:
            rows.append(
                {
                    "path": row["path"],
                    "commits": commits,
                    "sum_cc": row["sum_cc"],
                    "score": commits * row["sum_cc"],
                }
            )
    return sorted(rows, key=lambda r: -r["score"])


def table(headers: list[str], rows: list[list]) -> str:
    cells = [[str(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in cells)) for i, h in enumerate(headers)]
    lines = ["  ".join(h.ljust(w) for h, w in zip(headers, widths, strict=True))]
    lines += [
        "  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip()
        for r in cells
    ]
    return "\n".join(lines)


def flagged(row: dict, metrics: list[str]) -> str:
    """'cc=24* cog=31**': * marks a warn, ** a high. Parameters that have a
    default are counted in brackets: 'params=11* (10 default)'."""
    marks = {"warn": "*", "high": "**"}
    parts = []
    for m in metrics:
        if m not in row["flags"]:
            continue
        text = f"{m}={row.get(VALUE_KEY.get(m, m))}{marks[row['flags'][m]]}"
        if m == "params" and row.get("params_defaulted"):
            text += f" ({row['params_defaulted']} default)"
        parts.append(text)
    return " ".join(parts)


def header_lines(report: dict) -> list[str]:
    s = report["summary"]
    langs = ", ".join(f"{k} {v}" for k, v in s["languages"].items()) or "none"
    totals = (
        f"{s['files']} files ({langs}); {s['functions']} functions, "
        f"{s['classes']} classes, {s['nloc']} NLOC"
    )
    out = [f"code-complexity scan of {report['root']}", totals]
    paths = s.get("paths") or []
    if len(paths) > 1 or (paths and not os.path.isdir(paths[0])):
        more = f" and {len(paths) - 5} more" if len(paths) > 5 else ""
        out.insert(1, f"paths given: {', '.join(paths[:5])}{more}")
    change = s.get("changed_since")
    if change:
        out.append(
            f"changed since {change['ref']} (from {change['base'][:8]}): "
            f"{change['files']} files, {change['touched']} functions touched; "
            f"{change['context_files']} other files read for context (imports, "
            "inheritance, cycles)"
        )
        if change["untouched_flagged"]:
            out.append(
                f"  {change['untouched_flagged']} flagged functions or classes in these "
                "files were not touched and are not listed (--include-untouched)"
            )
    if s["skipped"]:
        out.append(
            "skipped: " + ", ".join(f"{n} {why}" for why, n in s["skipped"].items())
        )
    cov = s["coverage"]
    if cov:
        out.append(
            f"coverage: {cov['file']} ({cov['files_matched']} of "
            f"{cov['files_seen']} files matched): CRAP computed"
        )
    else:
        out.append(
            "coverage: none given: no CRAP scores "
            "(pass --coverage coverage.xml or lcov.info)"
        )
    months = s["churn_months"]
    out.append(
        "churn: "
        + (f"commits in the last {months} months" if months else "not available")
    )
    counts = s["findings"]
    out.append(
        f"findings: {counts.get('high', 0)} high, {counts.get('warn', 0)} warn"
        "  (* warn, ** high)"
    )
    return out


def ranked_section(
    title: str, rows: list[dict], kind: str, label, opts: argparse.Namespace
) -> list[str]:
    """A table of the worst rows of one kind; empty if none is flagged."""
    minimum = SEVERITY_RANK[opts.min_severity]
    untouched_shown = getattr(opts, "include_untouched", False)
    keep = [
        r
        for r in rows
        if r["flags"]
        and max(SEVERITY_RANK[v] for v in r["flags"].values()) >= minimum
        and r.get("in_scope", True)
        and (untouched_shown or r.get("touched", True))
    ]
    if not keep:
        return []
    keep.sort(
        key=lambda r: (
            -r["points"],
            -(r.get("cog") or 0),
            -(r.get("cc") or 0),
            r["path"],
        )
    )
    shown = keep[: opts.top]
    headers, cells = label
    body = [[*cells(r), flagged(r, ENTITY_METRICS[kind])] for r in shown]
    heading = f"{title} ({len(shown)} of {len(keep)} flagged)"
    return ["", heading, table([*headers, "flagged metrics"], body)]


def module_section(report: dict, opts: argparse.Namespace) -> list[str]:
    minimum = SEVERITY_RANK[opts.min_severity]
    rows = sorted(
        (
            m
            for m in report["modules"].values()
            if m["flags"]
            and m.get("in_scope", True)
            and max(SEVERITY_RANK[v] for v in m["flags"].values()) >= minimum
        ),
        key=lambda m: -m["ce"],
    )
    if not rows:
        return []
    body = [[m["path"], m["ce"], m["ca"], m["instability"]] for m in rows[: opts.top]]
    return [
        "",
        "Modules (coupling)",
        table(["module", "Ce", "Ca", "instability"], body),
    ]


def cycle_section(report: dict, opts: argparse.Namespace) -> list[str]:
    minimum = SEVERITY_RANK[opts.min_severity]
    cycles = [
        g for g in report["cycles"] if SEVERITY_RANK[cycle_severity(g)] >= minimum
    ]
    if not cycles:
        return []
    out = ["", f"Import cycles ({len(cycles)})"]
    return out + ["  " + " <-> ".join(g) for g in cycles[: opts.top]]


def hotspot_section(report: dict, top: int) -> list[str]:
    if not report["hotspots"]:
        return []
    body = [
        [h["path"], h["commits"], h["sum_cc"], h["score"]]
        for h in report["hotspots"][:top]
    ]
    return [
        "",
        "Hotspots: commits x summed cyclomatic complexity",
        table(["file", "commits", "sum cc", "score"], body),
    ]


def notes_section(notes: list[str]) -> list[str]:
    if not notes:
        return []
    out = ["", "Notes", *[f"  {n}" for n in notes[:20]]]
    if len(notes) > 20:
        out.append(f"  ... and {len(notes) - 20} more (see --output)")
    return out


def author_text(row: dict) -> str:
    who = row.get("author")
    if not who:
        return "-"
    more = f" +{who['authors'] - 1}" if who["authors"] > 1 else ""
    return f"{who['name']} {round(who['share'] * 100)}%{more}"


def location_columns(rows: list[dict]) -> tuple:
    """Headers and a cell function for the location tables. The author column
    appears when --blame ran, and the changed-lines column for --changed-since."""
    headers = ["location", "name"]
    if any("changed_lines" in r for r in rows):
        headers.append("changed")
    if any(r.get("author") for r in rows):
        headers.append("main author")

    def cells(r: dict) -> list:
        out = [f"{r['path']}:{r['line']}", r["name"]]
        if "changed" in headers:
            out.append(r.get("changed_lines", ""))
        if "main author" in headers:
            out.append(author_text(r))
        return out

    return headers, cells


def render_text(report: dict, opts: argparse.Namespace) -> str:
    s = report["summary"]
    where = (["location", "name"], lambda r: [f"{r['path']}:{r['line']}", r["name"]])
    out = header_lines(report)
    out += ranked_section(
        "Functions",
        report["functions"],
        "function",
        location_columns(report["functions"]),
        opts,
    )
    out += ranked_section("Classes", report["classes"], "class", where, opts)
    files = (["file", "language"], lambda r: [r["path"], r["language"]])
    out += ranked_section("Files", report["files"], "file", files, opts)
    out += module_section(report, opts)
    out += cycle_section(report, opts)
    out += hotspot_section(report, opts.top)
    out += notes_section(s["notes"])
    out += [
        "",
        "Python-only metrics (not computed for other languages): "
        + ", ".join(s["python_only"]),
    ]
    return "\n".join(out)


def render_json(report: dict, opts: argparse.Namespace) -> str:
    """Summary plus the top findings, so the output stays small."""
    minimum = SEVERITY_RANK[opts.min_severity]
    findings = [
        f for f in report["findings"] if SEVERITY_RANK[f["severity"]] >= minimum
    ]
    cycles = [
        g for g in report["cycles"] if SEVERITY_RANK[cycle_severity(g)] >= minimum
    ]
    brief = {
        "root": report["root"],
        "summary": report["summary"],
        "findings": findings[: opts.top * 4],
        "findings_total": len(findings),
        "hotspots": report["hotspots"][: opts.top],
        "cycles": cycles[: opts.top],
        "cycles_total": len(cycles),
    }
    return json.dumps(brief, indent=2)
