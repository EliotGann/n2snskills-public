"""Thresholds, labels and refactoring hints for complexity_scan.py."""

from __future__ import annotations

from pathlib import Path

# name: (warn, high, direction). "above" flags value > limit, "below" value < limit.
THRESHOLDS: dict[str, tuple[float, float, str]] = {
    "cc": (10, 20, "above"),  # cyclomatic complexity, per function
    "cog": (15, 25, "above"),  # cognitive complexity, per function
    "nest": (4, 6, "above"),  # nesting depth of control structures
    "params": (5, 8, "above"),  # parameters, self/cls not counted
    "nloc_fn": (50, 100, "above"),  # lines of code in a function
    "nloc_file": (500, 1000, "above"),  # lines of code in a file
    "halstead_volume": (1000, 3000, "above"),  # per function
    "mi_fn": (20, 10, "below"),  # maintainability index of a function, 0-100
    "mi_file": (20, 10, "below"),  # maintainability index of a Python file
    "crap": (30, 100, "above"),  # change risk anti-patterns, needs coverage
    "dit": (4, 6, "above"),  # depth of inheritance
    "lcom4": (2, 3, "above"),  # connected components of a class
    "wmc": (50, 100, "above"),  # summed cyclomatic complexity of the methods
    "cbo": (14, 20, "above"),  # distinct project/third-party names a class uses
    "module_ce": (15, 25, "above"),  # distinct modules a Python module imports
}

LABELS = {
    "cc": "cyclomatic",
    "cog": "cognitive",
    "nest": "nesting",
    "params": "parameters",
    "nloc_fn": "NLOC",
    "nloc_file": "file NLOC",
    "halstead_volume": "Halstead volume",
    "mi_fn": "MI (function)",
    "mi_file": "MI (file)",
    "crap": "CRAP",
    "dit": "inheritance depth",
    "lcom4": "LCOM4",
    "wmc": "WMC",
    "cbo": "class coupling",
    "module_ce": "module coupling",
    "cycle": "import cycle",
}

# Keys of the sections in references/refactorings.md.
HINTS = {
    "cc": ["dispatch-table", "decompose-conditional", "extract-function"],
    "cog": ["guard-clauses", "flatten-nesting", "extract-function"],
    "nest": ["guard-clauses", "flatten-nesting", "extract-function"],
    "params": ["parameter-object"],
    "nloc_fn": ["split-long-function", "extract-function"],
    "halstead_volume": ["simplify-expressions", "extract-function"],
    "mi_fn": ["split-long-function", "extract-function"],
    "mi_file": ["split-module"],
    "crap": ["test-first", "extract-function"],
    "dit": ["composition-over-inheritance"],
    "lcom4": ["split-class"],
    "wmc": ["split-class"],
    "cbo": ["reduce-coupling"],
    "module_ce": ["reduce-coupling", "split-module"],
    "nloc_file": ["split-module"],
    "cycle": ["break-import-cycle"],
}

# Secondary metrics are shown with a function only when another metric flags it,
# and add nothing to its rank: Halstead volume measures size and rises when code
# is split into several small, clear helpers, so alone it says little.
SECONDARY = frozenset({"halstead_volume"})

SEVERITY_POINTS = {"warn": 1, "high": 2}
SEVERITY_RANK = {"warn": 1, "high": 2}


def parse_threshold(text: str) -> tuple[str, tuple[float, float, str]]:
    """Parse NAME=WARN or NAME=WARN:HIGH into a threshold entry."""
    name, sep, value = text.partition("=")
    if not sep or name not in THRESHOLDS:
        raise ValueError(
            f"unknown threshold {name!r}; known: {', '.join(sorted(THRESHOLDS))}"
        )
    warn_text, _, high_text = value.partition(":")
    direction = THRESHOLDS[name][2]
    try:
        warn = float(warn_text)
        high = float(high_text) if high_text else THRESHOLDS[name][1]
    except ValueError:
        raise ValueError(f"threshold {text!r}: numbers expected") from None
    worse_first = high < warn if direction == "above" else high > warn
    if worse_first:
        raise ValueError(f"threshold {text!r}: high must be worse than warn")
    return name, (warn, high, direction)


def read_config(path: Path) -> dict | None:
    """The [tool.code-complexity] table of a pyproject.toml, or None if absent."""
    import tomllib

    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return data.get("tool", {}).get("code-complexity")


def find_config(start: Path, stop: Path | None) -> tuple[dict, Path | None]:
    """The nearest pyproject.toml with a [tool.code-complexity] table.

    Looks in start, then each parent, ending at stop (the git top level) when
    there is one, so scanning a subdirectory uses the repository's settings.
    """
    for folder in (start, *start.parents):
        table = read_config(folder / "pyproject.toml")
        if table is not None:
            return table, folder / "pyproject.toml"
        if folder == stop:
            break
    return {}, None


def merged_limits(
    config: dict, overrides: list[str], notes: list[str]
) -> dict[str, tuple[float, float, str]]:
    """Defaults, then the repository's pyproject.toml, then command-line values."""
    limits = dict(THRESHOLDS)
    for name, value in config.get("thresholds", {}).items():
        try:
            key, entry = parse_threshold(f"{name}={value}")
        except ValueError as exc:
            notes.append(f"pyproject.toml: {exc}")
        else:
            limits[key] = entry
    for item in overrides:
        key, entry = parse_threshold(item)
        limits[key] = entry
    return limits


def severity(name: str, value: float | None, limits: dict) -> str | None:
    """'high', 'warn' or None for a measured value."""
    if value is None:
        return None
    warn, high, direction = limits[name]
    if direction == "above":
        return "high" if value > high else "warn" if value > warn else None
    return "high" if value < high else "warn" if value < warn else None
