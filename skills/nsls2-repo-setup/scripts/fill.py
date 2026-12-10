#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Fill __PLACEHOLDER__ markers in a template: fill.py VALUES TEMPLATE > OUTPUT

VALUES is a file of KEY=value lines (for example the output of
latest_versions.py plus REPO_NAME=...). Exits 2 and lists any placeholder left
unfilled or given an empty value, and then writes nothing to stdout, so a
half-filled file is never produced. The output goes to stdout only: render into
a scratch file, check it, then merge it into the repository; never redirect
straight onto an existing file. In TOML templates (*.toml*) every value is
escaped for a double-quoted TOML string, which is where all their placeholders
sit.
"""

from __future__ import annotations

import re
import sys
import textwrap
from pathlib import Path

MARK = re.compile(r"__([A-Z](?:[A-Z0-9_]*[A-Z0-9])?)__")


def read_values(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value
    return values


def toml_str(value: str) -> str:
    value = value.replace("\\", "\\\\").replace('"', '\\"')
    return "".join(c if c >= " " and c != "\x7f" else f"\\u{ord(c):04X}" for c in value)


def rewrap(text: str) -> str:
    """Rewrap Markdown lines over 80 columns (MD013) that filled values made long.

    Only lines outside front matter, code blocks and tables are touched, and
    list indentation is kept.
    """
    out: list[str] = []
    fence = front = False
    for i, line in enumerate(text.split("\n")):
        if i == 0 and line == "---":
            front = True
        elif front and line == "---":
            front = False
            out.append(line)
            continue
        if line.lstrip().startswith("```"):
            fence = not fence
        if (
            front
            or fence
            or len(line) <= 80
            or line.lstrip().startswith("|")
            or line.startswith("#")
        ):
            out.append(line)
            continue
        first = re.match(r"^(\s*(?:[-*]|\d+\.)\s+|\s*)", line).group(1)
        out.extend(
            textwrap.wrap(
                line[len(first) :],
                80,
                initial_indent=first,
                subsequent_indent=" " * len(first),
                break_long_words=False,
                break_on_hyphens=False,
            )
        )
    return "\n".join(out)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: fill.py VALUES TEMPLATE > OUTPUT\n")
        return 2
    values = read_values(argv[0])
    template = argv[1]
    text = Path(template).read_text(encoding="utf-8")
    is_toml = ".toml" in Path(template).name
    empty: set[str] = set()

    def sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            return match.group(0)
        if values[key].strip() == "":
            empty.add(key)
        return toml_str(values[key]) if is_toml else values[key]

    text = MARK.sub(sub, text)
    if template.endswith(".md.tmpl"):
        text = rewrap(text)
    left = sorted(set(MARK.findall(text)))
    if empty:
        sys.stderr.write("fill.py: empty value: " + " ".join(sorted(empty)) + "\n")
    if left:
        sys.stderr.write("fill.py: unfilled: " + " ".join(left) + "\n")
    if empty or left:
        return 2
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
