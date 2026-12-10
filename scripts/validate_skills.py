#!/usr/bin/env python3
"""Validate the skills tree against the OpenCode / Agent Skills rules.

Usage: validate_skills.py [SKILLS_DIR]   (default: ../skills)

Every top-level entry in <SKILLS_DIR> must be a skill directory: a stray
top-level file or a hidden directory is rejected, because the whole tree is
published and a published top-level entry without a SKILL.md is not a skill.
A directory whose name starts with "_" (``_site``) holds deployed site files, is
not a skill, and is skipped.

Checks every <SKILLS_DIR>/<dir>/SKILL.md:
  - it starts with YAML frontmatter containing ``name`` and ``description``
  - ``name`` equals the directory name and matches ^[a-z0-9]+(-[a-z0-9]+)*$
    (1-64 characters)
  - ``description`` is 1-1024 characters
  - the frontmatter is well-formed enough for a YAML loader: every line is a
    top-level ``key: value`` pair or an indented continuation, and an unquoted
    (plain) value does not contain ``: `` or end in ``:``, on its first line or
    on a continuation line. A trailing ``# comment`` is ignored; a ``#`` that is
    not preceded by whitespace is part of the value. Quoted values, block
    scalars (``>`` and ``|``), flow collections and nested mappings may contain
    colons. A flow collection (``[...]`` or ``{...}``) may span several lines
    and close at any indentation, and the body of a block scalar may contain
    anything; their lines are not checked. A list item at column 0 is only
    accepted directly under a key that has no value.

Uses only the standard library (no PyYAML) so it runs on any host; the YAML
checks above are therefore a targeted subset, not a full parse.
Exits non-zero and prints one line per problem if any check fails.
"""

import re
import sys
from pathlib import Path

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
KEY_RE = re.compile(r"""^(?:[A-Za-z0-9_-]+|"[^"]*"|'[^']*'):(\s|$)""")
COMMENT_RE = re.compile(r"(^|\s)#.*$")
COLON_RE = re.compile(r":(\s|$)")


def frontmatter(text):
    """Return the lines between the first two '---' lines, or None."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return lines[1:i]
    return None


def strip_comment(text):
    """Drop a trailing YAML comment: a '#' at the start or after whitespace."""
    return COMMENT_RE.sub("", text).rstrip()


def flow_depth(text, depth=0, quote=""):
    """Return ``(depth, quote)``: the flow-collection nesting depth and the open
    quote character ('' if none) after scanning TEXT.

    Brackets and braces inside quoted text and after a comment marker are not
    counted. A quote only opens a quoted string at the start, or after one of
    ``[ { , :``, so an apostrophe inside a plain word is not a quote. DEPTH and
    QUOTE are the state at the start of TEXT; pass back the returned values to
    scan the next line of a value that continues over several lines.
    """
    prev = ""  # the previous non-space character
    i = 0
    while i < len(text):
        c = text[i]
        if quote:
            if quote == '"' and c == "\\":
                i += 1  # skip the escaped character
            elif c == quote:
                if quote == "'" and text[i + 1 : i + 2] == "'":
                    i += 1  # '' is an escaped quote
                else:
                    quote = ""
        elif c in "\"'" and (not prev or prev in "[{,:"):
            quote = c
        elif c == "#" and (i == 0 or text[i - 1].isspace()):
            break
        elif c in "[{":
            depth += 1
        elif c in "]}":
            depth = max(depth - 1, 0)
        if not c.isspace():
            prev = c
        i += 1
    return depth, quote


VALUE_RE = re.compile(r"^\s*(?:-\s+)?(?:[^\s:#][^:]*:\s+)?(?P<value>.*)$")


def quoted_end(text):
    """Return the index just past the closing quote of the string TEXT starts
    with, or -1 if the string does not close on this line."""
    quote = text[0]
    i = 1
    while i < len(text):
        if quote == '"' and text[i] == "\\":
            i += 1  # skip the escaped character
        elif text[i] == quote:
            if quote == "'" and text[i + 1 : i + 2] == "'":
                i += 1  # '' is an escaped quote
            else:
                return i + 1
        i += 1
    return -1


def value_of(line):
    """Return the value on LINE, after any list dash and ``key:``.

    A quoted string is a key only if its closing quote is followed by ``:`` and
    a space (or the end of the line); otherwise the whole quoted string is the
    value, so a ``: `` inside it is not taken as a key separator.
    """
    text = line.strip()
    if text.startswith("- "):
        text = text[2:].lstrip()
    if text[:1] in ('"', "'"):
        end = quoted_end(text)
        if end > 0 and COLON_RE.match(text[end:]):
            return text[end + 1 :].strip()
        return text
    return VALUE_RE.match(text).group("value")


def scalar(lines, key):
    """Return the value of a top-level ``key:`` (plain, quoted or block)."""
    for i, line in enumerate(lines):
        if not line.startswith(key + ":"):
            continue
        value = line[len(key) + 1 :].strip()
        if value[:1] in (">", "|"):
            body = []
            for cont in lines[i + 1 :]:
                if cont and not cont[0].isspace():
                    break
                body.append(cont.strip())
            return " ".join(part for part in body if part)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif value[:1] not in ('"', "'"):
            value = strip_comment(value)
        return value
    return None


def indent(line):
    return len(line) - len(line.lstrip())


PLAIN_NOT = "[{\"'>|-#&*!?%@`"  # a value starting with one of these is not plain


def starts_plain(value):
    """True if VALUE is plain text: it can continue on the next lines."""
    value = strip_comment(value)
    return bool(value) and value[0] not in PLAIN_NOT and not COLON_RE.search(value)


def yaml_problems(lines):
    """Catch the common ways hand-wrapped frontmatter stops being valid YAML.

    Line numbers are file lines (the opening '---' is line 1). Only an unquoted
    (plain) value is checked for ': ', and a plain value can continue on the
    lines after it that are indented more than it is; block scalars, quoted and
    flow values and nested mappings are left alone. While a multi-line flow
    collection is open or inside the body of a block scalar, lines are skipped:
    they may hold anything, and a flow collection may close at column 0.
    """
    problems = []
    plain = False  # the last value is a plain scalar that may continue
    plain_at = 0  # the indent of the line that started that plain scalar
    depth = 0  # open flow collections ([ or {) carried over from earlier lines
    quote = ""  # a quote left open at the end of the last line, else ""
    flow = False  # the open value is a flow collection (else a quoted scalar)
    block = None  # indent of the line that opened a block scalar, else None
    under = None  # what follows the last top-level key: None, "empty" (no
    #  value yet), "list" (column-0 list items) or "nested" (indented lines)
    for number, line in enumerate(lines, start=2):
        if depth or quote:
            depth, quote = flow_depth(line, depth, quote)
            if not flow:
                depth = 0  # brackets after a quoted scalar are not collections
            continue
        text = line.strip()
        if block is not None:
            if not text or indent(line) > block:
                continue  # blank, or part of the block scalar body
            block = None
        if not text or text.startswith("#"):
            continue
        here = indent(line)
        if plain and here > plain_at:
            if COLON_RE.search(strip_comment(text)):
                problems.append(
                    f"frontmatter line {number}: a line that continues an "
                    "unquoted value must not contain ': ' (quote the value or "
                    "use a '>' block)"
                )
            continue  # more text of the plain value
        plain = False
        item = text.startswith("- ") or text == "-"
        if here:
            if under == "empty":
                under = "nested"
                if not item and starts_plain(text):
                    plain, plain_at = True, 0  # a plain value on the next lines
                    continue
            raw = value_of(line)
        elif item:
            if under in ("empty", "list"):
                under = "list"
            else:
                problems.append(
                    f"frontmatter line {number}: a list item at column 0 must "
                    "directly follow a key that has no value"
                )
            raw = value_of(line)
        else:
            match = KEY_RE.match(line)
            if not match:
                problems.append(
                    f"frontmatter line {number} is neither 'key: value' nor an "
                    "indented continuation (wrapped text must be indented, or "
                    "the value kept on one line)"
                )
                under = None
                continue
            raw = line[match.end() :].strip()
            value = strip_comment(raw)
            under = None if value else "empty"
            plain, plain_at = starts_plain(value), 0
            if value[:1] not in ("", "'", '"', ">", "|", "[", "{") and COLON_RE.search(
                value
            ):
                problems.append(
                    f"frontmatter line {number}: an unquoted value must not "
                    "contain ': ' (quote the value)"
                )
        if item:
            plain, plain_at = starts_plain(text[1:].strip()), here
        # A value that opens a flow collection or a block scalar.
        first = raw[:1]
        if first in ("[", "{", '"', "'"):
            # raw: a '#' inside quotes is not a comment
            depth, quote = flow_depth(raw)
            flow = first in ("[", "{")
            if not flow:
                depth = 0  # a quoted scalar: only the open quote carries over
        elif first in (">", "|"):
            block = here
    if quote:
        problems.append(
            "frontmatter ends inside an unclosed quoted string"
            + (" in a flow collection" if flow else "")
        )
    elif depth:
        problems.append(
            "frontmatter ends inside an unclosed '[' or '{' (a flow "
            "collection is not closed)"
        )
    return problems


def check(skill_md):
    problems = []
    fm = frontmatter(skill_md.read_text(encoding="utf-8"))
    if fm is None:
        return ["missing YAML frontmatter"]
    problems.extend(yaml_problems(fm))
    name = scalar(fm, "name")
    desc = scalar(fm, "description")
    if not name:
        problems.append("missing 'name'")
    else:
        if name != skill_md.parent.name:
            problems.append(f"name '{name}' != directory '{skill_md.parent.name}'")
        if not NAME_RE.match(name) or len(name) > 64:
            problems.append(f"invalid name '{name}'")
    if not desc:
        problems.append("missing 'description'")
    elif len(desc) > 1024:
        problems.append(f"description is {len(desc)} characters (max 1024)")
    return problems


def main():
    root = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(__file__).resolve().parent.parent / "skills"
    )
    failed = 0
    skills = []
    for p in sorted(root.iterdir()):
        if p.name.startswith("."):
            print(
                f"ERROR: {p.name}: hidden top-level entry is not a skill directory",
                file=sys.stderr,
            )
            failed += 1
        elif p.is_dir() and p.name.startswith("_"):
            continue
        elif not p.is_dir():
            print(
                f"ERROR: {p.name}: top-level file is not a skill directory",
                file=sys.stderr,
            )
            failed += 1
        else:
            skills.append(p)
    if not skills:
        print(f"ERROR: no skills found in {root}", file=sys.stderr)
        return 1
    for d in skills:
        skill_md = d / "SKILL.md"
        problems = check(skill_md) if skill_md.is_file() else ["missing SKILL.md"]
        for problem in problems:
            print(f"ERROR: {d.name}: {problem}", file=sys.stderr)
        failed += bool(problems)
    if failed:
        return 1
    print(f"OK: {len(skills)} skills valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
