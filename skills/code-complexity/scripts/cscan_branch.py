"""What git and the project's manifests say about the scanned code (read-only).

For scans of a branch: which lines changed since a revision, who wrote a
function, how young the history is, which test tools the project names, and
which flagged functions are the same code in two languages. Nothing here runs or
imports the scanned code.

Git is the one other program the scan starts, and git reads the settings of the
repository it runs in; those can name programs. Every git command goes through
cscan_files.run_git, which turns off the settings known to start one, diff and
blame also refuse textconv and external diff drivers, and on git 2.40 or later
they read attributes from the empty tree so that no clean filter is selected.
That is hardening, not a guarantee: the attributes in .git/info/attributes or in
core.attributesFile are not covered, and the list of settings that can start a
program is not closed. The supported rule is to scan only repositories whose
.git directory you trust (see SKILL.md).
"""

from __future__ import annotations

import os
import re
import time
from collections import Counter
from pathlib import Path

from cscan_files import run_git

# When git reads a file from the working tree (`git diff <commit>`, `git blame`) a
# clean filter selected by a .gitattributes file in the repository runs for every
# file it compares. Reading the attributes from the empty tree instead selects
# no filter. git before 2.40 cannot do this and reads the working tree as usual.
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
ATTR_SOURCE = f"--attr-source={EMPTY_TREE}"
_attr_source_supported: dict[str, bool] = {}

REVISION = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./~^@{}-]*$")
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
WHOLE_FILE = (1, 10**9)
BLAME_LIMIT = 40


class ChangeError(Exception):
    """The change since a revision could not be read; the message says why."""


def can_ignore_filters(top: Path) -> bool:
    """True if this git can read attributes from the empty tree (git 2.40 or later)."""
    key = str(top)
    if key not in _attr_source_supported:
        out = run_git(top, ATTR_SOURCE, "rev-parse", "--git-dir", timeout=15)
        _attr_source_supported[key] = out is not None
    return _attr_source_supported[key]


def filter_note(top: Path) -> str | None:
    """A note for scans that read the working tree through git on a git that cannot
    ignore a repository's filter settings, else None."""
    if can_ignore_filters(top):
        return None
    return (
        "this git is older than 2.40 and cannot ignore a repository's filter "
        "settings when it reads the working tree: scan only repositories whose "
        ".git directory you trust"
    )


def attr_args(top: Path) -> list[str]:
    return [ATTR_SOURCE] if can_ignore_filters(top) else []


def check_revision(text: str) -> str:
    """The revision, or ValueError: one name or hash, never an option or a range."""
    if not REVISION.match(text) or ".." in text:
        raise ValueError(f"{text!r} is not a single branch, tag or commit")
    return text


def resolve_base(top: Path, ref: str) -> str:
    """The commit the change is measured from: where the branch left REF.

    That is the merge base of REF and HEAD, so a branch is compared with the
    point it forked from and not with the tip of a REF that has moved on. If
    there is no merge base the revision itself is used.
    """
    out = run_git(top, "merge-base", ref, "HEAD", timeout=30)
    if out and out.strip():
        return out.strip()
    out = run_git(top, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if out and out.strip():
        return out.strip()
    raise ChangeError(f"{ref!r} is not a branch, tag or commit in this repository")


C_ESCAPES = {
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    '"': '"',
}


def header_path(text: str) -> str:
    """The path in a `+++` header of git diff.

    Git puts a tab after a name that contains a space, and writes a name that
    has a double quote, a backslash or a control character in C style between
    double quotes (octal escapes for other bytes). Without this such files
    vanish from the change set and their functions look untouched.
    """
    text = text.split("\t", 1)[0]
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return text
    body, out, i = text[1:-1], bytearray(), 0
    while i < len(body):
        char = body[i]
        i += 1
        if char != "\\" or i >= len(body):
            out += char.encode()
            continue
        escape = body[i]
        if escape in C_ESCAPES:
            out += C_ESCAPES[escape].encode()
            i += 1
        elif body[i : i + 3].isdigit() and all(
            c in "01234567" for c in body[i : i + 3]
        ):
            out.append(int(body[i : i + 3], 8) & 0xFF)
            i += 3
        else:
            out += ("\\" + escape).encode()
            i += 1
    return out.decode("utf-8", "replace")


def parse_diff(text: str) -> dict[str, list[tuple[int, int]]]:
    """New-side line ranges per file from `git diff --unified=0`.

    Hunk bodies are skipped by their line counts, so a changed line that happens
    to read "++ b/other.py" cannot pass for a file header. A hunk that only
    deletes marks the line before and the line after the gap.
    """
    ranges: dict[str, list[tuple[int, int]]] = {}
    lines = text.splitlines()
    current, i = None, 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if line.startswith("+++ "):
            name = header_path(line[4:])
            current = name[2:] if name.startswith("b/") else None
            if current is not None:
                ranges.setdefault(current, [])
            continue
        hunk = HUNK.match(line)
        if not hunk or current is None:
            continue
        removed = int(hunk.group(1)) if hunk.group(1) is not None else 1
        start = int(hunk.group(2))
        added = int(hunk.group(3)) if hunk.group(3) is not None else 1
        # a pure deletion has no new lines: mark the lines on either side of the gap
        last = start + added - 1 if added else start + 1
        ranges[current].append((start, last))
        skip = removed + added
        while skip > 0 and i < len(lines):
            if not lines[i].startswith("\\"):
                skip -= 1
            i += 1
    return ranges


def changed_lines(
    top: Path, base: str, scanned: list[str]
) -> dict[str, list[tuple[int, int]]]:
    """{path relative to top: line ranges} changed since base, including edits not
    yet committed and files git does not track (all their lines)."""
    spec = scanned or ["."]
    out = run_git(
        top,
        *attr_args(top),
        "-c",
        "core.quotepath=false",
        "diff",
        "--unified=0",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        base,
        "--",
        *spec,
        timeout=120,
    )
    if out is None:
        raise ChangeError(f"git could not diff against {base[:12]}")
    ranges = parse_diff(out)
    new = run_git(top, "ls-files", "-z", "-o", "--exclude-standard", "--", *spec)
    for name in (new or "").split("\0"):
        if name:
            ranges[name] = [WHOLE_FILE]
    return ranges


def overlap(ranges: list[tuple[int, int]], first: int, last: int) -> int:
    """How many lines of first..last fall inside the ranges."""
    return sum(max(0, min(last, b) - max(first, a) + 1) for a, b in ranges if a <= last)


def mark_touched(rows: list[dict], root: Path, top: Path, ranges: dict) -> int:
    """Set 'changed_lines' and 'touched' on rows that have a path, line and end line."""
    touched = 0
    for row in rows:
        rel = os.path.relpath(root / row["path"], top).replace(os.sep, "/")
        n = overlap(
            ranges.get(rel, []), row["line"], row.get("end_line") or row["line"]
        )
        row["changed_lines"], row["touched"] = n, n > 0
        touched += n > 0
    return touched


def author_name(raw: str) -> str:
    """A commit author's name made safe to print: the name comes from the
    repository, so it is data and could carry text meant for a reader."""
    cleaned = re.sub(r"[^\w .'-]", "?", raw.strip(), flags=re.UNICODE)
    return cleaned[:30] or "?"


def blame(top: Path, rel: str, first: int, last: int) -> dict | None:
    """The author of most lines of first..last: {name, share, authors}, or None."""
    out = run_git(
        top,
        *attr_args(top),
        "blame",
        "--line-porcelain",
        "-w",
        "--no-textconv",
        "-L",
        f"{first},{last}",
        "--",
        rel,
        timeout=60,
    )
    if not out:
        return None
    counts = Counter(
        author_name(line[7:]) for line in out.splitlines() if line.startswith("author ")
    )
    total = sum(counts.values())
    if not total:
        return None
    name, lines = counts.most_common(1)[0]
    return {
        "name": "(not committed)" if name == "Not Committed Yet" else name,
        "share": round(lines / total, 2),
        "authors": len(counts),
    }


def blame_rows(
    rows: list[dict], root: Path, top: Path, limit: int = BLAME_LIMIT
) -> int:
    """Set 'author' on up to limit rows; returns how many were blamed."""
    done = 0
    for row in rows[:limit]:
        rel = os.path.relpath(root / row["path"], top).replace(os.sep, "/")
        row["author"] = blame(top, rel, row["line"], row.get("end_line") or row["line"])
        done += row["author"] is not None
    return done


def history_note(top: Path, months: int) -> str | None:
    """A note when the repository is younger than the churn window, else None."""
    out = run_git(top, "log", "--max-parents=0", "--format=%ct", "--no-show-signature")
    stamps = [int(w) for w in (out or "").split() if w.isdigit()]
    if not stamps:
        return None
    days = int((time.time() - min(stamps)) / 86400)
    if days >= months * 30:
        return None
    return (
        f"the history is only {days} days old, shorter than the {months}-month churn "
        "window: the hotspot table mostly ranks files by how many commits they have, "
        "not by how often they change (--churn-months 0 turns it off)"
    )


MANIFESTS = (
    "pyproject.toml",
    "pixi.toml",
    "package.json",
    "requirements-dev.txt",
    "requirements.txt",
    "tox.ini",
)
TEST_TOOLS = ("pytest", "vitest", "jest")
COVERAGE_TOOLS = ("pytest-cov", "coverage", "@vitest/coverage-v8", "c8", "nyc")
MANIFEST_BYTES = 200_000


def tool_pattern(name: str) -> re.Pattern:
    return re.compile(rf"(?<![\w@/.-]){re.escape(name)}(?![\w-])")


def manifest_folders(root: Path, top: Path | None) -> list[Path]:
    """The scanned folder, its parents up to the git top, and project folders just below."""
    folders = [root]
    for parent in root.parents:
        folders.append(parent)
        if parent == top:
            break
    for base in (root, root / "packages"):
        try:
            folders += sorted(p for p in base.iterdir() if p.is_dir())[:20]
        except OSError:
            continue
    return list(dict.fromkeys(folders))[:40]


def tooling_note(root: Path, top: Path | None) -> str | None:
    """Which test and coverage tools the project's manifests name, as one line."""
    found_in: dict[str, set[str]] = {}
    for folder in manifest_folders(root, top):
        for name in MANIFESTS:
            path = folder / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                with open(path, "rb") as handle:
                    text = handle.read(MANIFEST_BYTES).decode("utf-8", "replace")
            except OSError:
                continue
            for tool in (*TEST_TOOLS, *COVERAGE_TOOLS):
                if tool_pattern(tool).search(text):
                    found_in.setdefault(tool, set()).add(name)
    tests = [t for t in TEST_TOOLS if t in found_in]
    coverage = [t for t in COVERAGE_TOOLS if t in found_in]
    if not tests and not coverage:
        return None
    files = sorted({f for names in found_in.values() for f in names})
    return (
        f"test tools named in {', '.join(files)}: {', '.join(tests) or 'none'}; "
        f"coverage tools named: {', '.join(coverage) or 'none'} "
        "(a coverage report needs one: add it to the project or ask the user how they measure coverage)"
    )


def normalised(name: str) -> str:
    """snake_case and camelCase names of the same function compare equal."""
    return name.rsplit(".", 1)[-1].replace("_", "").lower()


def twin_notes(functions: list[dict], limit: int = 5) -> list[str]:
    """Notes for flagged functions that share a name across languages."""
    groups: dict[str, list[dict]] = {}
    for row in functions:
        key = normalised(row["name"])
        if row.get("flags") and len(key) >= 5 and not key.startswith("anonymous"):
            groups.setdefault(key, []).append(row)
    notes = []
    for rows in groups.values():
        if len({r["language"] for r in rows}) < 2:
            continue
        shown = ", ".join(
            f"`{r['name']}` ({r['language']}, {r['path']}:{r['line']})"
            for r in rows[:4]
        )
        notes.append(
            f"same name in more than one language: {shown}. If they are the same "
            "algorithm, treat them as one finding and change them together"
        )
    return notes[:limit]
