"""Coverage reports (Cobertura XML, lcov) and the CRAP score."""

from __future__ import annotations

from pathlib import Path

MAX_COVERAGE_BYTES = 100_000_000


def crap(cc: float, coverage: float) -> float:
    """Change Risk Anti-Patterns: cc^2 * (1 - coverage)^3 + cc."""
    return cc**2 * (1 - coverage) ** 3 + cc


def load_coverage(path: Path) -> dict[str, dict[int, int]]:
    """Line hits per file from a Cobertura XML or lcov file."""
    if path.stat().st_size > MAX_COVERAGE_BYTES:
        raise ValueError("coverage file is larger than 100 MB")
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.lstrip().startswith("<"):
        return parse_cobertura(path)
    return parse_lcov(text)


def parse_cobertura(path: Path) -> dict[str, dict[int, int]]:
    """Line hits per file. A relative filename is also recorded under each
    <source> root, so a file can be matched by its full path."""
    import xml.etree.ElementTree as ET

    root = ET.parse(path).getroot()
    sources = [e.text.strip() for e in root.iter("source") if e.text and e.text.strip()]
    result: dict[str, dict[int, int]] = {}
    for cls in root.iter("class"):
        name = cls.get("filename")
        if not name:
            continue
        hits = result.setdefault(name, {})
        for line in cls.iter("line"):
            try:
                number, count = int(line.get("number")), int(line.get("hits", "0"))
            except (TypeError, ValueError):
                continue
            hits[number] = max(count, hits.get(number, 0))
        if not name.startswith("/"):
            for src in sources:
                result.setdefault(f"{src}/{name}", hits)  # same dict: one file
    return result


def parse_lcov(text: str) -> dict[str, dict[int, int]]:
    result: dict[str, dict[int, int]] = {}
    current: dict[int, int] | None = None
    for line in text.splitlines():
        if line.startswith("SF:"):
            current = result.setdefault(line[3:].strip(), {})
        elif line.startswith("DA:") and current is not None:
            number, _, rest = line[3:].partition(",")
            hits = rest.partition(",")[0]
            if number.isdigit() and hits.lstrip("-").isdigit():
                current[int(number)] = max(int(hits), current.get(int(number), 0))
        elif line.startswith("end_of_record"):
            current = None
    return result


def normalise(name: str) -> str:
    norm = name.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def ends_path(path: str, key: str) -> bool:
    return path == key or path.endswith("/" + key)


def exact_matches(
    keys: dict[str, dict[int, int]], files: dict[str, str]
) -> dict[str, dict[int, int]]:
    """Files whose absolute path, then relative path, is a report name.

    A coverage entry goes to one file only: a root file util.py must not take the
    entry that belongs to /r/pkg1/util.py just because both end in util.py.
    """
    assigned: dict[str, dict[int, int]] = {}
    claimed: set[int] = set()  # id() of the entries already given to a file
    for use_absolute in (True, False):
        for rel, absolute in files.items():
            lines = keys.get(absolute.lstrip("/") if use_absolute else rel)
            if rel in assigned or lines is None or id(lines) in claimed:
                continue
            assigned[rel] = lines
            claimed.add(id(lines))
    return assigned


def suffix_matches(
    keys: dict[str, dict[int, int]], files: dict[str, str], taken: dict
) -> tuple[dict[str, dict[int, int]], set[str]]:
    """Files matched by a report name that only ends their path.

    A name must end exactly one scanned file; otherwise it is ambiguous and none
    of those files gets its coverage. Entries already given to a file are out.
    """
    used = {id(lines) for lines in taken.values()}
    ends = {
        key: [
            r
            for r, a in files.items()
            if ends_path(r, key) or ends_path(a.lstrip("/"), key)
        ]
        for key, lines in keys.items()
        if id(lines) not in used
    }
    assigned: dict[str, dict[int, int]] = {}
    ambiguous: set[str] = set()
    for rel in files:
        if rel in taken:
            continue
        options = [key for key, owners in ends.items() if rel in owners]
        unique = [key for key in options if len(ends[key]) == 1]
        if unique:
            assigned[rel] = keys[max(unique, key=len)]
        elif options:
            ambiguous.add(rel)
    return assigned, ambiguous


def assign_coverage(
    coverage: dict[str, dict[int, int]], files: dict[str, str]
) -> tuple[dict[str, dict[int, int]], set[str]]:
    """Coverage entry for each scanned file, and the files that match ambiguously.

    files maps a path relative to the scan root to its absolute path. Exact paths
    are matched first (absolute, then relative), then names that only end a path.
    """
    keys = {normalise(name): lines for name, lines in coverage.items()}
    assigned = exact_matches(keys, files)
    by_suffix, ambiguous = suffix_matches(keys, files, assigned)
    return {**assigned, **by_suffix}, ambiguous


def function_coverage(
    lines: dict[int, int],
    start: int,
    end: int,
    skip_first: bool = True,
    ranges: list[tuple[int, int]] | None = None,
) -> float | None:
    """Share of measured lines of a function that ran, or None.

    ranges, when given, are the exact line ranges of the function (Python, from
    the syntax tree) and replace start and end. Otherwise the first line is left
    out by default: a def line runs on import even if the body never does. Pass
    skip_first=False when that does not apply, for example a language without
    such a line.
    """
    if ranges is None:
        first = start + 1 if skip_first else start
        ranges = [(first, end)]
    body = [h for n, h in lines.items() if any(a <= n <= b for a, b in ranges)]
    if not body:
        return None
    return sum(1 for h in body if h > 0) / len(body)


def attach_coverage(
    functions: list[dict], coverage: dict, root: Path
) -> tuple[int, int, int]:
    """Add coverage and CRAP to function rows.

    Returns (files matched, files seen, files with an ambiguous match).
    """
    files = {fn["path"]: (root / fn["path"]).as_posix() for fn in functions}
    assigned, ambiguous = assign_coverage(coverage, files)
    for fn in functions:
        lines = assigned.get(fn["path"])
        cov = (
            None
            if lines is None
            else function_coverage(
                lines,
                fn["line"],
                fn["end_line"],
                skip_first=fn["language"] == "Python",
                ranges=fn.get("own_ranges"),
            )
        )
        fn["coverage"] = None if cov is None else round(cov, 2)
        fn["crap"] = None if cov is None else round(crap(fn["cc"], cov), 1)
    return len(assigned), len(files), len(ambiguous)
