#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["lizard==1.26.1", "radon==6.0.1"]
# ///
"""Measure code complexity of a repository, directory or script, statically.

Read-only: it parses source text and never imports, runs or builds the code.
The only other program it runs is read-only `git` (list files, count commits).

  complexity_scan.py PATH [PATH ...]            ranked summary on stdout
  complexity_scan.py PATH --output scan.json    also write every measurement
  complexity_scan.py PATH --coverage coverage.xml   adds CRAP scores
  complexity_scan.py PATH --changed-since main  only the code a branch changed

Per function, in every language lizard reads: cyclomatic and cognitive
complexity, nesting depth, parameter count, NLOC, Halstead measures and a
function-level maintainability index. For Python also: file maintainability
index (radon), depth of inheritance, LCOM4 cohesion, weighted methods per
class, class and module coupling, and import cycles. CRAP needs a coverage
report (Cobertura XML or lcov); without one, git churn gives hotspots instead.
Definitions and thresholds: references/metrics.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cscan_branch as branch
import cscan_config as config
import cscan_report as reporting

PYTHON_ONLY = ["mi_file", "dit", "lcom4", "wmc", "cbo", "module_ce", "cycle"]


def positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"{text} is not a positive whole number")
    return value


def count_int(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"{text} is negative")
    return value


def revision(text: str) -> str:
    try:
        return branch.check_revision(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="complexity_scan.py",
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("paths", nargs="+", help="files or directories to scan")
    p.add_argument("--format", choices=("text", "json"), default="text")
    p.add_argument("--output", help="write every measurement as JSON to this file")
    p.add_argument(
        "--top", type=positive_int, default=15, help="rows per table (default 15)"
    )
    p.add_argument("--min-severity", choices=("warn", "high"), default="warn")
    p.add_argument("--include-tests", action="store_true", help="also scan test files")
    p.add_argument(
        "--include-generated",
        action="store_true",
        help="also scan generated or minified files",
    )
    p.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="skip paths matching GLOB (repeatable)",
    )
    p.add_argument(
        "--coverage", metavar="FILE", help="Cobertura XML or lcov file, for CRAP"
    )
    p.add_argument(
        "--churn-months",
        type=count_int,
        default=12,
        help="git history window; 0 turns it off (default 12)",
    )
    p.add_argument(
        "--threshold",
        action="append",
        default=[],
        metavar="NAME=WARN[:HIGH]",
        help="override a threshold (repeatable)",
    )
    p.add_argument(
        "--changed-since",
        type=revision,
        metavar="REF",
        help="only files changed since the branch left REF (a branch, tag or "
        "commit; uncommitted edits count), and in them only the functions and "
        "classes whose lines changed",
    )
    p.add_argument(
        "--include-untouched",
        action="store_true",
        help="with --changed-since: also list flagged code that was not changed",
    )
    p.add_argument(
        "--blame",
        action="store_true",
        help="add the main author (from git blame) to the top functions",
    )
    p.add_argument("--max-files", type=positive_int, default=3000)
    p.add_argument(
        "--fail-on",
        choices=("warn", "high"),
        help="exit 1 if a finding of this severity exists",
    )
    return p


def coverage_for(opts: argparse.Namespace, functions: list, root: Path, notes: list):
    """Attach coverage and CRAP to the functions; return the summary entry."""
    import cscan_coverage

    try:
        coverage = cscan_coverage.load_coverage(Path(opts.coverage))
    except (OSError, ValueError, SyntaxError) as exc:  # SyntaxError: bad XML
        notes.append(f"coverage report not used: {exc}")
        return None
    matched, seen, ambiguous = cscan_coverage.attach_coverage(functions, coverage, root)
    if ambiguous:
        notes.append(
            f"{ambiguous} scanned files match a coverage name that fits more than "
            "one file, so they have no CRAP score; give the report full paths"
        )
    if seen and matched < seen:
        notes.append(
            f"{seen - matched} of {seen} scanned files are not in the coverage "
            "report; their CRAP is left out, not scored as 0% coverage"
        )
    if seen and not matched:
        notes.append("no scanned file matched a path in the coverage report")
    return {"file": opts.coverage, "files_matched": matched, "files_seen": seen}


def churn_for(opts: argparse.Namespace, top: Path | None, notes: list):
    import cscan_files

    if not opts.churn_months or top is None:
        return None
    churn = cscan_files.git_churn(top, opts.churn_months)
    if churn is None:
        notes.append("git history could not be read; no churn hotspots")
    else:
        young = branch.history_note(top, opts.churn_months)
        if young:
            notes.append(young)
    return churn


def compute_changes(opts, top: Path | None) -> dict:
    """The base commit and the changed line ranges per file (relative to the git
    top) since the branch left opts.changed_since; raises ChangeError if git
    cannot say."""
    if top is None:
        raise branch.ChangeError("--changed-since needs a git repository")
    base = branch.resolve_base(top, opts.changed_since)
    given = sorted({os.path.relpath(Path(p).resolve(), top) for p in opts.paths})
    ranges = branch.changed_lines(top, base, given)
    return {"ref": opts.changed_since, "base": base, "ranges": ranges}


def restrict_to_scope(report: dict, scope: set[str]) -> None:
    """Keep the findings that concern the changed files.

    The whole tree was measured, so coupling, cycles and inheritance see the
    modules the branch did not change; only what is reported is narrowed. The
    cycles were narrowed before the findings were made, so every cycle finding
    left is one that includes a changed module.
    """
    report["findings"] = [
        f for f in report["findings"] if f["metric"] == "cycle" or f["path"] in scope
    ]


def hide_untouched(report: dict, opts, change: dict) -> int:
    """Drop findings on code the change did not touch; return how many entities."""
    rows = [r for r in report["functions"] + report["classes"] if r["in_scope"]]
    untouched = {(r["path"], r["line"]) for r in rows if not r["touched"]}
    gone = [
        f
        for f in report["findings"]
        if f["kind"] in ("function", "class") and (f["path"], f["line"]) in untouched
    ]
    if not opts.include_untouched:
        ids = {id(f) for f in gone}
        report["findings"] = [f for f in report["findings"] if id(f) not in ids]
    return len({(f["path"], f["line"]) for f in gone})


def blame_top(report: dict, opts, root: Path, top: Path | None, notes: list) -> None:
    """Add the main author to the highest-ranked flagged functions."""
    if top is None:
        notes.append("--blame needs a git repository")
        return
    shown = [
        r
        for r in report["functions"]
        if r["flags"]
        and r.get("in_scope", True)
        and (opts.include_untouched or r.get("touched", True))
    ]
    shown.sort(key=lambda r: (-r["points"], -r["cog"], -r["cc"], r["path"]))
    limit = min(branch.BLAME_LIMIT, opts.top * 2)
    done = branch.blame_rows(shown, root, top, limit)
    notes.append(
        f"main author (share of the function's lines) from git blame, whitespace "
        f"ignored, for the top {done} functions; names come from the repository"
    )


def in_scope(rows: list[dict]) -> list[dict]:
    """The rows of the changed files (all rows when no change was asked for)."""
    return [r for r in rows if r.get("in_scope", True)]


def summarise(report: dict, skipped: Counter, limits: dict, notes: list, extra: dict):
    files = in_scope(report["files"])
    languages = Counter(f["language"] for f in files)
    return {
        "files": len(files),
        "languages": dict(languages.most_common()),
        "functions": len(in_scope(report["functions"])),
        "classes": len(in_scope(report["classes"])),
        "nloc": sum(f["nloc_file"] for f in files),
        "skipped": dict(skipped),
        "coverage": extra["coverage"],
        "churn_months": extra["churn_months"],
        "config_file": str(extra["config_file"]) if extra["config_file"] else None,
        "findings": dict(Counter(f["severity"] for f in report["findings"])),
        "thresholds": {
            k: f"warn {w:g}, high {h:g}" + (" (lower is worse)" if d == "below" else "")
            for k, (w, h, d) in limits.items()
        },
        "python_only": PYTHON_ONLY,
        "paths": extra["paths"],
        "changed_since": extra["changed_since"],
        "notes": notes,
    }


def class_weights(classes: list[dict], functions: list[dict]) -> None:
    """Set 'wmc' on each class: the summed cyclomatic complexity of its methods."""
    by_line = {(f["path"], f["line"]): f["cc"] for f in functions}
    for cls in classes:
        cls["wmc"] = sum(
            by_line.get((cls["path"], line), 0) for line in cls["method_lines"]
        )


def build_report(opts: argparse.Namespace) -> dict:
    import cscan_files
    import cscan_lizard
    import cscan_project

    changes: dict = {}

    def prepare(top: Path | None, _root: Path):
        if not opts.changed_since:
            return None
        changes.update(compute_changes(opts, top))
        return {top / rel for rel in changes["ranges"]}

    files, skipped, root, top, notes = cscan_files.discover(
        [Path(p) for p in opts.paths], opts, prepare=prepare
    )
    change = changes or None
    scope = None
    if change:
        scope = {
            os.path.relpath(top / rel, root).replace(os.sep, "/")
            for rel in change["ranges"]
        }
    settings, config_file = config.find_config(root, top)
    limits = config.merged_limits(settings, opts.threshold, notes)
    file_rows, function_rows, extra = cscan_lizard.analyse_files(files, root)
    parsed = extra["parsed"]
    names = cscan_project.package_names(root, list(parsed))
    project = cscan_project.analyse_python_project(parsed, names)
    class_weights(project["classes"], function_rows)
    touched = 0
    if change:
        ranges = change["ranges"]
        touched = branch.mark_touched(function_rows, root, top, ranges)
        branch.mark_touched(project["classes"], root, top, ranges)
        for rows in (
            file_rows,
            function_rows,
            project["classes"],
            list(project["modules"].values()),
        ):
            for row in rows:
                row["in_scope"] = row["path"] in scope
        project["cycles"] = [g for g in project["cycles"] if any(p in scope for p in g)]
    report = {
        "root": str(root),
        "files": file_rows,
        "functions": function_rows,
        "classes": project["classes"],
        "modules": project["modules"],
        "cycles": project["cycles"],
    }
    coverage = coverage_for(opts, function_rows, root, notes) if opts.coverage else None
    churn = churn_for(opts, top, notes)
    report["hotspots"] = reporting.hotspots(file_rows, churn, top, root)
    report["findings"] = reporting.make_findings(report, limits)
    untouched = 0
    if change:
        restrict_to_scope(report, scope)
        untouched = hide_untouched(report, opts, change)
        if any(k.startswith("over the --max-files") for k in skipped):
            notes.append(
                "project metrics (coupling, cycles, inheritance) may be incomplete: "
                "the --max-files limit left some unchanged files unread"
            )
    if (change or opts.blame) and top is not None:
        note = branch.filter_note(top)
        if note:
            notes.append(note)
    if opts.blame:
        blame_top(report, opts, root, top, notes)
    if not opts.coverage:
        tools = branch.tooling_note(root, top)
        if tools:
            notes.append(f"no coverage report: {tools}")
    notes += branch.twin_notes(function_rows)
    notes += [f"{path}: {why}" for path, why in extra["failed"].items()]
    months = opts.churn_months if churn is not None else None
    changed = (
        {
            "ref": change["ref"],
            "base": change["base"],
            "files": sum(1 for r in file_rows if r["in_scope"]),
            "context_files": sum(1 for r in file_rows if not r["in_scope"]),
            "touched": touched,
            "untouched_flagged": untouched,
        }
        if change
        else None
    )
    report["summary"] = summarise(
        report,
        skipped,
        limits,
        notes,
        {
            "coverage": coverage,
            "churn_months": months,
            "config_file": config_file,
            "paths": list(opts.paths),
            "changed_since": changed,
        },
    )
    return report


def check_args(parser: argparse.ArgumentParser, opts: argparse.Namespace) -> None:
    """Exit with a usage error for a bad threshold or a missing path."""
    for item in opts.threshold:
        try:
            config.parse_threshold(item)
        except ValueError as exc:
            parser.error(str(exc))
    missing = [p for p in opts.paths if not os.path.exists(p)]
    if missing:
        print(f"complexity_scan.py: no such path: {missing[0]}", file=sys.stderr)
        sys.exit(2)


def exit_status(report: dict, opts: argparse.Namespace) -> int:
    """1 when --fail-on is set and a finding is at least that severe."""
    if not opts.fail_on:
        return 0
    floor = config.SEVERITY_RANK[opts.fail_on]
    worst = max(
        (config.SEVERITY_RANK[f["severity"]] for f in report["findings"]), default=0
    )
    return 1 if worst >= floor else 0


def run(argv: list[str] | None = None) -> int:
    parser = build_parser()
    opts = parser.parse_args(argv)
    check_args(parser, opts)
    try:
        report = build_report(opts)
    except branch.ChangeError as exc:
        print(f"complexity_scan.py: {exc}", file=sys.stderr)
        return 2
    if not report["files"]:
        print(
            "complexity_scan.py: no source files to analyse under the given paths",
            file=sys.stderr,
        )
        if report["summary"]["skipped"]:
            print(
                "skipped: " + json.dumps(report["summary"]["skipped"]), file=sys.stderr
            )
        return 2
    if opts.output:
        Path(opts.output).write_text(json.dumps(report, indent=1), encoding="utf-8")
    render = reporting.render_json if opts.format == "json" else reporting.render_text
    print(render(report, opts))
    return exit_status(report, opts)


if __name__ == "__main__":
    sys.exit(run())
