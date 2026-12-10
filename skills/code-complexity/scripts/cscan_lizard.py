"""Per-function and per-file measurements from lizard (all languages) and radon."""

from __future__ import annotations

import math
import re
from pathlib import Path

from cscan_python import parse_python

LIZARD_ERRORS = (
    OSError,
    ValueError,
    LookupError,
    AttributeError,
    TypeError,
    RecursionError,
)


# JSX markup lines (a tag, a closing bracket or a quoted or braced attribute) are
# data, not procedure, so they are left out of a React component's line count.
JSX_LANGUAGES = {"TSX"}
SOURCE_LANGUAGES = {"TSX", "TypeScript", "JavaScript"}
MARKUP_LINE = re.compile(r"^(<|/>|>)|^[A-Za-z_][\w:.-]*=(\{|\"|')")
CALLEE = re.compile(
    r"([A-Za-z_$][\w$.]*)\s*\(\s*(?:async\s*)?(?:function\b|\(|[A-Za-z_$][\w$]*\s*=>)"
)

# Lizard extensions: nesting depth, cognitive complexity, Halstead.
LIZARD_EXTENSIONS = ["nd", "cognitive", "halstead"]  # codespell:ignore nd


def mi_function(volume: float, cc: float, nloc: float) -> float:
    """Maintainability index of a function on 0-100, without the comment term."""
    raw = (
        171 - 5.2 * math.log(max(volume, 1)) - 0.23 * cc - 16.2 * math.log(max(nloc, 1))
    )
    return max(0.0, raw * 100 / 171)


def radon_file_metrics(source: str) -> dict:
    """Maintainability index and Halstead totals of Python source, from radon."""
    from radon.metrics import h_visit, mi_visit
    from radon.raw import analyze

    try:
        raw = analyze(source)
        total = h_visit(source).total
        return {
            "mi_file": round(mi_visit(source, True), 1),
            "comment_ratio": round(raw.comments / raw.sloc, 2) if raw.sloc else 0.0,
            "halstead_file": {
                "volume": round(total.volume, 1),
                "difficulty": round(total.difficulty, 1),
                "effort": round(total.effort),
                "bugs": round(total.bugs, 3),
            },
        }
    except (SyntaxError, ValueError, RecursionError):
        return {}


def anonymous_name(lines: list[str], start: int) -> str:
    """A name for a function lizard calls (anonymous): the call it is passed to."""
    text = lines[start - 1] if 0 < start <= len(lines) else ""
    match = CALLEE.search(text)
    return f"{match.group(1)} callback" if match else "anonymous function"


def markup_lines(lines: list[str], start: int, end: int) -> int:
    return sum(1 for text in lines[start - 1 : end] if MARKUP_LINE.match(text.strip()))


def function_row(
    fn, rel: str, lang: str, py: dict | None, lines: list[str] | None = None
) -> dict:
    """One function as measured by lizard, with Python facts from the syntax tree.

    lines is the source of a JavaScript or TypeScript file: it gives an
    anonymous function a name and, for JSX, the lines that are markup.
    """
    qualified = py["functions"] if py else {}
    nesting = py["nesting"] if py else {}
    own = py["own_ranges"] if py else {}
    parameters = py["parameters"] if py else {}
    name = qualified.get(fn.start_line, fn.name)
    if lines and name.startswith("(anonymous"):
        name = anonymous_name(lines, fn.start_line)
    markup = (
        markup_lines(lines, fn.start_line, fn.end_line)
        if lines and lang in JSX_LANGUAGES
        else 0
    )
    params = fn.parameter_count
    first = fn.full_parameters[0].strip() if fn.full_parameters else ""
    if lang == "Python" and first in {"self", "cls"}:
        params -= 1
    volume = float(fn.halstead_volume)
    row = {
        "path": rel,
        "name": name,
        "line": fn.start_line,
        "end_line": fn.end_line,
        "language": lang,
        "own_ranges": own.get(fn.start_line),
        "cc": fn.cyclomatic_complexity,
        "cog": fn.cognitive_complexity,
        "nest": nesting.get(fn.start_line, fn.max_nesting_depth),
        "params": params,
        "nloc_fn": max(1, fn.nloc - markup),
        "halstead_volume": round(volume, 1),
        "halstead_difficulty": round(float(fn.halstead_difficulty), 1),
        "halstead_effort": round(float(fn.halstead_effort)),
        "halstead_bugs": round(float(fn.halstead_bugs), 3),
        "mi_fn": round(mi_function(volume, fn.cyclomatic_complexity, fn.nloc), 1),
    }
    if markup:
        row["nloc_fn_raw"], row["markup_lines"] = fn.nloc, markup
    if lang == "Python" and fn.start_line in parameters:
        row["params_defaulted"] = parameters[fn.start_line]["defaulted"]
        row["params_keyword_only"] = parameters[fn.start_line]["keyword_only"]
    return row


def analyse_file(path: Path, rel: str, lang: str, extensions) -> tuple:
    """(file row, function rows, parsed Python or None, failure note or None)."""
    import lizard

    try:
        info = next(iter(lizard.analyze_files([str(path)], exts=extensions)))
    except LIZARD_ERRORS as exc:
        return None, [], None, f"lizard failed: {type(exc).__name__}"
    py, source, note = None, "", None
    if lang == "Python":
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
            py = parse_python(source, rel)
        except (SyntaxError, ValueError, RecursionError) as exc:
            note = f"not parsed as Python ({type(exc).__name__}); no class metrics"
    lines = None
    if lang in SOURCE_LANGUAGES:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = None
    rows = [function_row(fn, rel, lang, py, lines) for fn in info.function_list]
    file_row = {
        "path": rel,
        "language": lang,
        "nloc_file": info.nloc,
        "functions": len(rows),
        "sum_cc": sum(r["cc"] for r in rows),
        "max_cc": max((r["cc"] for r in rows), default=0),
    }
    if py is not None:
        file_row.update(radon_file_metrics(source))
    return file_row, rows, py, note


def analyse_files(files: list[tuple[Path, str]], root: Path) -> tuple[list, list, dict]:
    """File rows, function rows, and {'parsed': Python parses, 'failed': notes}."""
    import lizard

    extensions = lizard.get_extensions(LIZARD_EXTENSIONS)
    file_rows: list[dict] = []
    function_rows: list[dict] = []
    parsed: dict[str, dict] = {}
    failed: dict[str, str] = {}
    for path, lang in files:
        rel = path.relative_to(root).as_posix()
        file_row, rows, py, note = analyse_file(path, rel, lang, extensions)
        if note:
            failed[rel] = note
        if file_row is None:
            continue
        file_rows.append(file_row)
        function_rows += rows
        if py is not None:
            parsed[rel] = py
    return file_rows, function_rows, {"parsed": parsed, "failed": failed}
