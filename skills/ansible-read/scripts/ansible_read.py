#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only Ansible Automation Platform helper: GET requests to a fixed list of automation controller paths.

The site file, the token and the HTTP requests come from the shared library in skills/_lib (see its docstring for
what it guarantees). This script adds the AAP part: the approved paths, the commands that use them, the whitelist of
fields that are printed and the masking of free text. Nothing here can launch, relaunch, cancel, create or change
anything: only GET is ever made.

Only fields named in this file are printed, never the raw answer, because the controller returns `extra_vars`,
`job_env`, `job_args` and host `variables` in the same records as the fields that are wanted.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

PREFIX = "/api/controller/v2"
ID = r"[0-9]{1,10}"
# The only paths a request may use. The path_reg list of the gateway's access rule for this skill (named in the site
# notes) is the same list: change both together. Lists of objects whose detail holds variables (hosts, projects, schedules, inventory
# sources) are list paths only, and nothing under /api/gateway/ is on it.
ALLOWED = [
    re.compile(p)
    for p in (
        rf"{PREFIX}/ping/",
        rf"{PREFIX}/jobs/",
        rf"{PREFIX}/jobs/{ID}/",
        rf"{PREFIX}/jobs/{ID}/job_events/",
        rf"{PREFIX}/jobs/{ID}/job_host_summaries/",
        rf"{PREFIX}/jobs/{ID}/stdout/",
        rf"{PREFIX}/workflow_jobs/{ID}/",
        rf"{PREFIX}/workflow_jobs/{ID}/workflow_nodes/",
        rf"{PREFIX}/job_templates/",
        rf"{PREFIX}/job_templates/{ID}/",
        rf"{PREFIX}/workflow_job_templates/",
        rf"{PREFIX}/workflow_job_templates/{ID}/",
        rf"{PREFIX}/schedules/",
        rf"{PREFIX}/projects/",
        rf"{PREFIX}/project_updates/",
        rf"{PREFIX}/inventory_sources/",
        rf"{PREFIX}/hosts/",
        rf"{PREFIX}/hosts/{ID}/job_host_summaries/",
        rf"{PREFIX}/instances/",
    )
]
SEARCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:@/-]{0,99}")
HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,251}")
USER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,99}")
JOB_STATES = (
    "pending",
    "waiting",
    "running",
    "successful",
    "failed",
    "error",
    "canceled",
)
FAILED_STATES = ("failed", "error")
ACTIVE_STATES = ("pending", "waiting", "running")
FAILED_EVENTS = (
    "runner_on_failed",
    "runner_on_unreachable",
    "runner_item_on_failed",
    "runner_on_async_failed",
    "error",
)
CONTEXT_LINES = 100  # lines read before a console output window, so that a private key that starts above it is masked
DEFAULT_MAX = 25
MAX_ITEMS = 200  # the controller's own page limit
DEFAULT_LINES = 100
MAX_LINES = 1000
TEXT_WIDTH = 300  # one message in the text output
TRACEBACK_WIDTH = 2000


class Parser(argparse.ArgumentParser):
    """argparse that stops with an Exit instead of calling sys.exit, so the tests and run() see the code."""

    def error(self, message: str):
        raise lib.Exit(2, f"{self.format_usage()}{self.prog}: error: {message}")

    def exit(self, status: int = 0, message: str | None = None):
        raise lib.Exit(status, message.rstrip() if message else None)


# --- Masking ---------------------------------------------------------------------------------------------------
# Free text from a job (an error message, a task result, console output, a description) can hold a secret that no_log
# did not hide. The patterns below are a convenience, not a guarantee; the role that opens this skill is the control.
_WORDS = (
    r"pass(?:word|wd|phrase)?|pwd|secret|token|authtok|api[_-]?key|subscription[_-]?key|session[_-]?(?:id|key)"
    r"|credential|psk|private[_-]?key"
)
_KEY_BEGIN = r"-----BEGIN [A-Z ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)?-----"
_KEY_END = r"-----END [A-Z ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)?-----"
KEY_BEGIN_RE = re.compile(_KEY_BEGIN)
KEY_END_RE = re.compile(_KEY_END)
# One command line argument: pieces in double quotes (escapes allowed), in single quotes or bare, joined as a shell
# joins them ('alpha'"'"'beta gamma'), or up to the next white space; a quote that never closes takes the rest of the
# line
ARG = r"""(?:(?:"(?:\\.|[^"\\\n])*"|'[^'\n]*'|[^\s'"]+)+\S*|["'][^\n]*|\S+)"""
# A command that a failed task printed as a list ("cmd": ["app", "--password", "alpha beta"]): the element after the
# option is one whole quoted string, spaces included, so it is masked as a whole and the list keeps its shape
LIST_ELEMENT = r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
LIST_NEXT = r"\s*,\s*"
MASKS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(_KEY_BEGIN + r".*?(?:" + _KEY_END + r"|\Z)", re.DOTALL),
        "[redacted private key]",
    ),
    (
        re.compile(r"\$ANSIBLE_VAULT;[^\n]*(?:\n[ \t]*[0-9a-fA-F]{20,}[ \t]*)*"),
        "[redacted vault]",
    ),
    (re.compile(r"(?i)\b(Bearer)[ \t]+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [redacted]"),
    (
        re.compile(
            r"(?i)(\bauthorization\\*[\"']?[ \t]*[=:][ \t]*\\*[\"']?)[^\n\"'\\]+"
        ),
        r"\1[redacted]",
    ),
    (  # a whole Cookie or Set-Cookie value (several name=value pairs)
        re.compile(
            r"(?i)(\b(?:set-)?cookie\\*[\"']?[ \t]*:[ \t]*\\*[\"']?)[^\n\"'\\]+"
        ),
        r"\1[redacted]",
    ),
    (
        re.compile(
            r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"
        ),
        "[redacted token]",
    ),
    # the user part of a web URL, a token alone as well as user:password
    (re.compile(r"(?i)\b(https?|ftps?)://[^\s/@]+@"), r"\1://[redacted]@"),
    (re.compile(r"(://[^\s/:@]*:)[^\s/@]+(@)"), r"\1[redacted]\2"),
    # a long token as the user part of another scheme (a short user name such as git@ stays)
    (re.compile(r"(://)[A-Za-z0-9_.%-]{20,}(@)"), r"\1[redacted]\2"),
    # a password given as a command line option
    (
        re.compile(
            r"(?i)(--(?:[A-Za-z0-9]+-){0,3}(?:" + _WORDS + r")s?[ \t]+)(?!-)" + ARG
        ),
        r"\1[redacted]",
    ),
    (re.compile(r"(\bsshpass\b[^\n|]{0,300}?[ \t]-p[ \t]*)" + ARG), r"\1[redacted]"),
    (
        re.compile(r"(?i)(\bcurl\b[^\n|]{0,300}?[ \t](?:-u|--user)[ \t=]+)" + ARG),
        r"\1[redacted]",
    ),
    (
        re.compile(r"(?i)(\bmysql\w*\b[^\n|]{0,200}?[ \t]-p)(?![ \t-])" + ARG),
        r"\1[redacted]",
    ),
    # the same options in a list: the element after the option (or the attached -pSECRET element)
    (
        re.compile(
            r"(?i)([\"']--(?:[A-Za-z0-9]+-){0,3}(?:"
            + _WORDS
            + r")s?[\"']"
            + LIST_NEXT
            + r")"
            + LIST_ELEMENT
        ),
        r'\1"[redacted]"',
    ),
    (
        re.compile(
            r"([\"'](?:[A-Za-z0-9_./-]*/)?sshpass[\"'][^\]\n]{0,300}?[\"']-p[\"']"
            + LIST_NEXT
            + r")"
            + LIST_ELEMENT
        ),
        r'\1"[redacted]"',
    ),
    (
        re.compile(
            r"(?i)([\"'](?:[A-Za-z0-9_./-]*/)?curl[\"'][^\]\n]{0,300}?[\"'](?:-u|--user)[\"']"
            + LIST_NEXT
            + r")"
            + LIST_ELEMENT
        ),
        r'\1"[redacted]"',
    ),
    (
        re.compile(
            r"(?i)([\"'](?:[A-Za-z0-9_./-]*/)?login[\"'][^\]\n]{0,300}?[\"']-p[\"']"
            + LIST_NEXT
            + r")"
            + LIST_ELEMENT
        ),
        r'\1"[redacted]"',
    ),
    (
        re.compile(
            r"(?i)([\"'](?:[A-Za-z0-9_./-]*/)?mysql\w*[\"'][^\]\n]{0,300}?[\"']-p)(?:\\.|[^\"'\\])+([\"'])"
        ),
        r"\1[redacted]\2",
    ),
    (re.compile(r"(?i)(\blogin\b[^\n|]{0,200}?[ \t]-p[ \t]+)" + ARG), r"\1[redacted]"),
    (  # the indented lines under `password: |` or `password: >`
        re.compile(
            r"(?im)^([ \t]*[A-Za-z0-9_.-]{0,60}(?:"
            + _WORDS
            + r")[A-Za-z0-9_.-]{0,30}[\"']?[ \t]*:[ \t]*[|>][+-]?[ \t]*\n)(?:[ \t]+[^\n]*(?:\n|\Z))+"
        ),
        r"\1    [redacted]\n",
    ),
)
# A secret word as a name or inside one (PGPASSWORD, userPassword), with a prefix or a short suffix (SECRET_KEY,
# password_confirm), then = : => := or ==, and a YAML tag such as !unsafe
ASSIGN = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?:[A-Za-z0-9]{1,30}[_.-]){0,3}[A-Za-z0-9]{0,30}(?:"
    + _WORDS
    + r")s?(?:[_.-][A-Za-z0-9]{1,20}){0,2}"
    r"\\*[\"']?[ \t]*(?:=>|:=|==|[=:])[ \t]*(?:![A-Za-z!]+[ \t]+)?"
)
QUOTE = re.compile(
    r"(?<!\\)(\\*)([\"'])"
)  # a quote and the backslashes before it, from the first backslash
# The rest of a value: the pieces a shell would join into one word (see ARG), spaces inside quotes included
BARE = re.compile(ARG)
MULTILINE = 1000  # how far a quoted value may reach over line breaks
OPENING = " \t\n[{(,:="  # what may stand before a quote that opens a string (an apostrophe in don't does not)
SHELL_END = " \t\r\n;|&)<>"  # what ends a shell word after the quote that closes a string of shell text
VALUE_END = " \t\r\n,;)}]"  # what ends a value after its own closing quote
WORD_END = re.compile(r"\s")
# Terminal colour and other escape sequences, then the other control characters (a line break and a tab stay)
ANSI = re.compile(
    r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[@-Z\\-_]"
)
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
LEADING_VAULT = re.compile(r"\A(?:[ \t]*[0-9a-fA-F]{20,}[ \t]*(?:\n|\Z))+")
# Three or more lines of base64 at the start of a window: the body of a private key whose BEGIN line is above it
LEADING_BASE64 = re.compile(r"\A(?:[ \t]*[A-Za-z0-9+/]{40,}={0,2}[ \t]*(?:\n|\Z)){3,}")


def closing_quote(
    text: str, begin: int, limit: int, quote: str, slashes: int
) -> re.Match[str] | None:
    """The quote that closes the one that opened before `begin`, before `limit`, or None. A plain quote is closed
    by a quote with an even number of backslashes before it (an odd number escapes it). A quote written as \\" in
    escaped JSON is closed by the same number of backslashes and a quote; a longer run is an escaped quote inside."""
    for run in QUOTE.finditer(text, begin, limit):
        if run.group(2) != quote:
            continue
        count = len(run.group(1))
        if (count % 2 == 0) if slashes == 0 else (count == slashes):
            return run
    return None


class Quotes:
    """Which string a position of the text is inside. A value that a command printed inside a JSON or Python string
    ends where that string ends, whatever shell quoting it holds: a shell word is never read across the quote that
    closes the string around it (`{"msg": "run password=abc", "token": "alpha beta"}` has two strings, and `beta`
    is not part of the first value). Positions must not go down; the text is read forward once, a line at a time,
    and where a string ends is looked up once for each string, however long it is."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.index = 0
        self.quote: str | None = None
        self.start = -1  # where the open string began
        self.serialized = (
            False  # whether it was written by a serializer (see enclosing)
        )
        self.ends: tuple[int, tuple[str, int, int | None] | None] | None = None

    def enclosing(self, pos: int) -> tuple[str, int, int | None] | None:
        """The quote that is open at `pos`, the index of the quote that closes it, and where the shell word that the
        closing quote is part of ends, or None when `pos` is outside a string or the string never closes on the line.
        The last is None for a string that a serializer wrote. A string opened right after `{ [ ( , :` or at the
        start of a line is taken to be serialized, and its closing quote ends it. A string opened after anything
        else (`env "PGPASSWORD=alpha"`) is shell text, which goes on after the closing quote unless white space,
        `; | & ) < >` or the end of the text follows (`"--password alpha"beta`, `"PGPASSWORD=alpha",beta`,
        `"PGPASSWORD=alpha"'beta gamma'`); a value that reaches that quote is all of the word."""
        text = self.text
        i, quote = self.index, self.quote
        while i < pos:
            char = text[i]
            if char == "\n":
                quote = None
            elif char == "\\" and text[i + 1 : i + 2] != "\n":
                i += 1
            elif quote is None:
                if char in "\"'" and (i == 0 or text[i - 1] in OPENING):
                    quote, self.start = char, i
                    before = i - 1
                    while before >= 0 and text[before] in " \t":
                        before -= 1
                    self.serialized = before < 0 or text[before] in "\n{[(,:"
            elif char == quote:
                quote = None
            i += 1
        self.index, self.quote = i, quote
        if quote is None:
            return None
        if self.ends is None or self.ends[0] != self.start:
            self.ends = (self.start, self.find_end(pos, quote))
        return self.ends[1]

    def find_end(self, pos: int, quote: str) -> tuple[str, int, int | None] | None:
        text = self.text
        k = pos
        while k < len(text) and text[k] != "\n":
            if text[k] == "\\" and text[k + 1 : k + 2] != "\n":
                k += 2
            elif text[k] == quote:
                after = text[k + 1 : k + 2]
                if self.serialized or not after or after in SHELL_END:
                    return quote, k, None
                joined = BARE.match(text, k + 1)
                return quote, k, joined.end() if joined else k + 1
            else:
                k += 1
        return None


def escaped_quote_in_word(text: str, start: int, limit: int, quote: str) -> bool:
    """Whether the first word of a value that runs to `limit` holds the escaped form of the quote around it
    (`pre\\"alpha beta\\"post` in a JSON string): a shell word written in there cannot be told from the string's
    own end, so all of the string is the value."""
    space = WORD_END.search(text, start, limit)
    return text.find("\\" + quote, start, space.start() if space else limit) != -1


def mask_arguments(
    pattern: re.Pattern[str], replacement: str, text: str, lines: bool
) -> str:
    """`pattern.sub` for a rule whose value is a command line argument (it ends in ARG). A value is masked up to the
    end of the string that holds it, not on into the next one."""
    parts: list[str] = []
    pos = 0  # the text before it is done
    search = 0
    quotes = Quotes(text)
    while True:
        found = pattern.search(text, search)
        if found is None:
            break
        start = found.end(1)
        inside = quotes.enclosing(start)
        end = value_end = found.end()
        tail = (
            ""  # the closing quote and a mask for the shell word that goes on after it
        )
        if inside is not None:
            quote, limit, piece = inside
            if start >= limit:  # the string ends before any value
                search = max(start, found.start() + 1)
                continue
            if end > limit or escaped_quote_in_word(text, start, limit, quote):
                end = value_end = limit
            if (
                piece is not None and end >= limit
            ):  # the word goes on after the quote: all of it is the value
                tail, end = text[limit] + "[redacted]", piece
                value_end = limit
        new = found.expand(replacement)
        if lines:
            new = keep_lines(
                new, text.count("\n", found.start(), value_end) - new.count("\n")
            )
        parts.append(text[pos : found.start()])
        parts.append(new + tail)
        pos = search = end
    parts.append(text[pos:])
    return "".join(parts)


def element_end(text: str, start: int, begin: int) -> int | None:
    """Where the quoted list element that holds an assignment ends (the index of its closing quote), or None. For
    `["app", "--password=alpha beta"]` the value is the whole element, spaces included. An assignment inside a
    shell command line has no such element: there it ends at the next white space."""
    i = start
    while i > 0 and text[i - 1] == "-":
        i -= 1
    if i < 1 or text[i - 1] not in "\"'":
        return None
    quote = text[i - 1]
    if i >= 2 and text[i - 2] not in "[, \t\n":
        return None
    k = begin
    limit = min(len(text), begin + MULTILINE)
    while k < limit and text[k] != "\n":
        if text[k] == "\\":
            k += 2
            continue
        if text[k] == quote:
            return k
        k += 1
    return None


def keep_lines(new: str, lost: int) -> str:
    """`new` followed by one more marker line for each of `lost` line breaks that a mask swallowed, so that the
    number of lines (and so a count of lines from the end) is the one of the text that was read."""
    if lost <= 0:
        return new
    marker = next(
        (l.strip() for l in reversed(new.splitlines()) if l.strip()), "[redacted]"
    )
    return (
        new + (marker + "\n") * lost
        if new.endswith("\n")
        else new + ("\n" + marker) * lost
    )


def mask_sub(pattern: re.Pattern[str], replacement: str, text: str, lines: bool) -> str:
    if not lines:
        return pattern.sub(replacement, text)

    def swallow(found: re.Match[str]) -> str:
        new = found.expand(replacement)
        return keep_lines(new, found.group(0).count("\n") - new.count("\n"))

    return pattern.sub(swallow, text)


def mask_assignments(text: str, lines: bool = False) -> str:
    """Mask the value after `password=`, `"secret": "..."` and the like. A quoted value is masked up to its closing
    quote (spaces, commas, semicolons, escaped quotes and, within 1000 characters, line breaks included, and the
    escaped quotes of JSON in JSON too) and so is any text that a shell would join to it ('a'"b"); another value is
    masked up to the next white space."""
    parts: list[str] = []
    pos = 0
    line_end = -1  # the end of the line being read, found once per line so that a long line is not scanned again
    quotes = Quotes(text)
    for found in ASSIGN.finditer(text):
        if found.start() < pos:
            continue
        begin = found.end()
        inside = quotes.enclosing(begin)  # the string that holds the value, if any
        limit = inside[1] if inside else None
        quote = QUOTE.match(text, begin)
        if quote:
            begin = quote.end()
        if (
            text.startswith("[redacted", begin)
            and not (inside and inside[2] is not None)
        ):  # before any scan: a run of masked values must not be read again (unless a word goes on after the quote)
            continue
        close = None
        if quote:
            slashes = len(quote.group(1))
            close = closing_quote(
                text, begin, min(len(text), begin + MULTILINE), quote.group(2), slashes
            )
            if close is None:  # never closed: the rest of the line
                if line_end < begin:
                    line_end = text.find("\n", begin)
                    line_end = len(text) if line_end == -1 else line_end
                end = resume = line_end
            else:
                # backslashes before a plain closing quote belong to the value; before an escaped one they do not
                end = close.start() + (len(close.group(1)) if slashes == 0 else 0)
                resume = close.end()
        else:
            bare = BARE.match(text, begin, len(text) if limit is None else limit)
            if bare is None:
                continue
            end = resume = bare.end()
            if inside and (
                (
                    inside[2] is not None and end >= inside[1]
                )  # the shell word goes on after the quote
                or escaped_quote_in_word(text, begin, inside[1], inside[0])
            ):
                end = resume = inside[1]
            wrapped = element_end(text, found.start(), begin)
            if wrapped is not None:
                end = resume = wrapped
        parts.append(text[pos:begin])
        parts.append(
            keep_lines("[redacted]", text.count("\n", begin, end))
            if lines
            else "[redacted]"
        )
        parts.append(text[end:resume])  # the closing quote, if there was one
        pos = resume
        if inside and inside[2] is not None and end == inside[1] and close is None:
            parts.append(
                text[inside[1]] + "[redacted]"
            )  # the quote stays, the word after it is masked
            pos = inside[2]
        elif (
            inside
            and inside[2] is not None
            and close is not None
            and resume <= inside[1]
            and text[resume : resume + 1] not in VALUE_END
        ):
            if resume < inside[1]:
                parts.append("[redacted]")
            parts.append(text[inside[1]] + "[redacted]")
            pos = inside[2]
        elif close is not None and resume < len(text) and text[resume] not in VALUE_END:
            if (
                inside
                and resume < inside[1]
                and escaped_quote_in_word(text, resume, inside[1], inside[0])
            ):
                joined_end: int | None = inside[1]
            else:  # 'alpha'"'"'bravo': the rest of the shell word, but not past the string that holds it
                joined = BARE.match(
                    text,
                    resume,
                    len(text) if limit is None or limit < resume else limit,
                )
                joined_end = joined.end() if joined else None
            if joined_end is not None:
                parts.append("[redacted]")
                pos = joined_end
    parts.append(text[pos:])
    return "".join(parts)


def scrub(text: Any, window: bool = False, lines: bool = False) -> str:
    """Free text with terminal codes removed and secret-looking values masked. Masking comes before any cut, so that
    a cut can never leave half of a secret behind. `window` is for a piece of console output that may start inside a
    private key or a vault block: whatever of one is at its start is masked too. `lines` keeps the number of lines:
    a mask that swallows line breaks (a private key, a vault block) leaves one marker line for each line it took, so
    that the last N lines of the result are the last N lines of the text."""
    out = CONTROL.sub("", ANSI.sub("", str(text if text is not None else "")))
    if window:
        end = KEY_END_RE.search(out)
        if end and not KEY_BEGIN_RE.search(out, 0, end.start()):
            lost = out.count("\n", 0, end.end())
            out = (
                keep_lines("[redacted private key]", lost)
                if lines
                else "[redacted private key]"
            ) + out[end.end() :]
        out = LEADING_VAULT.sub(
            lambda m: (
                keep_lines("[redacted vault]\n", m.group(0).count("\n") - 1)
                if lines
                else "[redacted vault]\n"
            ),
            out,
        )
        out = LEADING_BASE64.sub(
            lambda m: (
                keep_lines("[redacted key material]\n", m.group(0).count("\n") - 1)
                if lines
                else "[redacted key material]\n"
            ),
            out,
        )
    for pattern, replacement in MASKS:
        if pattern.pattern.endswith(ARG):
            out = mask_arguments(pattern, replacement, out, lines)
        else:
            out = mask_sub(pattern, replacement, out, lines)
    return mask_assignments(out, lines)


def clean(value: Any) -> Any:
    """A value from AAP with every string in it masked (lists and objects are followed); anything else as it is."""
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    return value


def short(text: Any, width: int = TEXT_WIDTH) -> str:
    one = " ".join(scrub(text).split())
    return one if len(one) <= width else one[: width - 1] + "…"


# --- Arguments -------------------------------------------------------------------------------------------------
def pattern_type(regex: re.Pattern[str], what: str):
    def check(text: str) -> str:
        if not regex.fullmatch(text):
            raise argparse.ArgumentTypeError(f"not a valid {what}: {text}")
        return text

    return check


def number(maximum: int, what: str):
    def check(text: str) -> int:
        if not text.isdigit() or not 1 <= int(text) <= maximum:
            raise argparse.ArgumentTypeError(
                f"{what} must be a number from 1 to {maximum}"
            )
        return int(text)

    return check


def object_id(text: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,9}", text):
        raise argparse.ArgumentTypeError(f"not an ID (a number, 1 or more): {text}")
    return int(text)


def duration(text: str) -> str:
    if not re.fullmatch(r"[0-9]{1,4}[mhd]", text):
        raise argparse.ArgumentTypeError(
            f"must be a duration such as 90m, 6h or 2d: {text}"
        )
    return text


def build_parser() -> Parser:
    parser = Parser(
        prog="ansible_read.py",
        description="Read-only Ansible Automation Platform: jobs, failures, hosts, templates, schedules and projects.",
    )
    parser.add_argument(
        "--json", action="store_true", help="print the answer as JSON, not as text"
    )
    sub = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text, description=help_text)
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        return p

    def count(p: argparse.ArgumentParser, default: int = DEFAULT_MAX) -> None:
        p.add_argument(
            "--max", type=number(MAX_ITEMS, "--max"), default=default, dest="max",
            help=f"at most this many (default {default}, at most {MAX_ITEMS})",
        )  # fmt: skip

    add("status", "is AAP answering: version, nodes and capacity")
    jobs = add("jobs", "recent playbook jobs, newest first")
    jobs.add_argument("--status", action="append", choices=JOB_STATES, default=[], help="only this state (repeat for more)")  # fmt: skip
    jobs.add_argument(
        "--failed",
        action="store_true",
        help="shorthand for --status failed --status error",
    )
    jobs.add_argument(
        "--running",
        action="store_true",
        help="shorthand for --status pending, waiting and running",
    )
    jobs.add_argument(
        "--template",
        type=object_id,
        metavar="ID",
        help="only jobs of this job template",
    )
    jobs.add_argument(
        "--name",
        type=pattern_type(SEARCH_RE, "name"),
        help="job name contains this text",
    )
    jobs.add_argument("--host", type=pattern_type(HOST_RE, "host name"), help="the job's own limit field contains this text (a job without a limit does not match; use the host command for a host's history)")  # fmt: skip
    jobs.add_argument(
        "--user", type=pattern_type(USER_RE, "user name"), help="launched by this user"
    )
    jobs.add_argument(
        "--since",
        type=duration,
        metavar="DURATION",
        help="created in the last 90m, 6h or 2d",
    )
    count(jobs)
    job = add(
        "job",
        "one job: template, inventory, limit, who launched it, result and host counts",
    )
    job.add_argument("id", type=object_id)
    events = add(
        "job-events", "task results of one job (the failed and unreachable ones)"
    )
    events.add_argument("id", type=object_id)
    count(events, 50)
    hosts = add(
        "job-hosts", "per-host results of one job; failed and unreachable hosts first"
    )
    hosts.add_argument("id", type=object_id)
    hosts.add_argument("--all", action="store_true", help="list every host (up to 200), not only the failed and unreachable ones")  # fmt: skip
    count(hosts, 100)
    out = add(
        "job-stdout",
        "the end (or start) of the console output of one job, size-capped and masked",
    )
    out.add_argument("id", type=object_id)
    out.add_argument("--lines", type=number(MAX_LINES, "--lines"), default=DEFAULT_LINES, help=f"lines to print (default {DEFAULT_LINES}, at most {MAX_LINES})")  # fmt: skip
    out.add_argument(
        "--head", action="store_true", help="the first lines, not the last"
    )
    workflow = add("workflow-job", "one workflow run and how each node ended")
    workflow.add_argument("id", type=object_id)
    host = add("host", "a host in AAP and its recent job results")
    host.add_argument("name", type=pattern_type(HOST_RE, "host name"))
    count(host, 10)
    templates = add(
        "templates", "job templates (or workflow templates with --workflows)"
    )
    templates.add_argument(
        "--search", type=pattern_type(SEARCH_RE, "text"), help="name contains this text"
    )
    templates.add_argument(
        "--workflows", action="store_true", help="workflow job templates"
    )
    count(templates)
    template = add(
        "template", "one job template (or workflow template with --workflow)"
    )
    template.add_argument("id", type=object_id)
    template.add_argument(
        "--workflow", action="store_true", help="the ID is a workflow job template"
    )
    schedules = add("schedules", "schedules, soonest next run first")
    schedules.add_argument(
        "--all", action="store_true", help="include disabled schedules"
    )
    count(schedules)
    projects = add("projects", "projects and the state of their last sync")
    projects.add_argument(
        "--search", type=pattern_type(SEARCH_RE, "text"), help="name contains this text"
    )
    count(projects)
    updates = add(
        "project-updates",
        "recent project syncs (a failed sync keeps playbooks from updating)",
    )
    updates.add_argument(
        "--project", type=object_id, metavar="ID", help="only this project"
    )
    updates.add_argument("--failed", action="store_true", help="only failed syncs")
    count(updates, 10)
    sources = add(
        "inventory-sources", "inventory sources and the state of their last sync"
    )
    sources.add_argument(
        "--search", type=pattern_type(SEARCH_RE, "text"), help="name contains this text"
    )
    count(sources)
    add("instances", "the nodes that run jobs: type, capacity, running jobs and errors")
    return parser


# --- Output helpers --------------------------------------------------------------------------------------------
def when(text: Any) -> str:
    """A time from AAP in US Eastern with the zone written out (UTC where the host has no zone data)."""
    moment = lib.iso_to_datetime(text)
    if moment is None:
        return "-"
    return lib.eastern(moment) or moment.astimezone(UTC).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )


def span(seconds: Any) -> str:
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, (int, float))
        or seconds < 0
    ):
        return "-"
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    return f"{minutes}m{secs:02d}s" if minutes else f"{secs}s"


def sub(record: dict[str, Any], *names: str) -> dict[str, Any]:
    """record["summary_fields"][name] for the first name that holds an object, with its strings masked."""
    fields = record.get("summary_fields") or {}
    for name in names:
        value = fields.get(name)
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
    return {}


def pick(record: dict[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    return {name: clean(record.get(name)) for name in names}


def credential_free_url(url: Any) -> str:
    """A source control URL without the user name and password some people put in it."""
    return re.sub(r"(://)[^/\s]*@", r"\1", scrub(url))


# --- Requests --------------------------------------------------------------------------------------------------
def explain(reply: lib.Reply, path: str, where: lib.Endpoint) -> NoReturn:
    """Stop with a message for an error answer. HAProxy (the sign-in in front) and AAP both answer 401 and 403, and
    mean different things: the first is about the person, the second about the read-only user AAP runs as. Nothing
    of the answer is printed except a masked, cut `detail` (or `error`, or the start of a body that is not JSON), and
    that goes to standard error."""
    status = reply.status
    try:
        body = json.loads(reply.body)
    except ValueError:
        body = None
    error = body.get("error") if isinstance(body, dict) else None
    detail = body.get("detail") if isinstance(body, dict) else None
    ask = f"{where.ask_user} (do not try to sign in yourself)"
    if status == 401 and detail is None:
        raise lib.Exit(1, f"Token rejected (invalid or expired). {ask}.")
    if status == 401:
        raise lib.Exit(
            1,
            "AAP refused the credential that the API uses for its read-only user (401): its token has probably "
            "expired. Refreshing your own token will not help. Tell the user; the AAP administrators renew it "
            '(site notes nsls2.md, section "Ansible Automation Platform").',
        )
    if status == 403 and error == "insufficient_scope":
        raise lib.Exit(
            1, f"Access denied: the token lacks the {where.scope} scope. {ask}."
        )
    if status == 403 and error == "forbidden":
        raise lib.Exit(
            1,
            f"Access denied: your account lacks the {where.role} role. Ask an administrator; retrying will not help.",
        )
    if status == 403 and detail is not None:
        raise lib.Exit(
            1,
            "AAP denied this request (403): its read-only user's roles do not cover it. "
            f"{short(detail, 200)} Report it to the user; retrying will not help.",
        )
    if status == 403:  # neither the balancer's own answer nor AAP's: do not guess which
        raise lib.Exit(
            1,
            "Access denied (403) by the API in front of AAP, or by something else on the way; it did not say why. "
            f"If you were not given the {where.role} role, ask an administrator. Retrying will not help; report it.",
        )
    if 300 <= status < 400:
        raise lib.Exit(1, f"The API redirected the request ({status}); redirects are not followed. Check AAP_API_URL in the site file.")  # fmt: skip
    if status == 404 and body is None:
        raise lib.Exit(
            22,
            "AAP request failed (HTTP 404). Either the path is not published by the API or the gateway's "
            "access rule for AAP is not deployed (or its DNS name does not exist) yet.",
        )
    if status == 404:
        raise lib.Exit(
            22,
            f"Not found: {path}. Check the ID; the read-only user sees only what it was granted.",
        )
    if status == 429:
        raise lib.Exit(
            1, "The API's rate limit was reached; wait a minute and ask for less."
        )
    said = short(
        detail if detail is not None else error if error is not None else reply.body,
        200,
    )
    raise lib.Exit(
        22,
        f"AAP request failed (HTTP {status})." + (f" It said: {said}" if said else ""),
    )


def get(
    client: lib.Client, path: str, params: list[tuple[str, str]] | None = None
) -> dict[str, Any]:
    try:
        reply = client.get(path, params or [])
    except lib.RequestFailed as exc:  # the library raises it only for a time out
        raise lib.Exit(exc.exit_code, "AAP request timed out.") from None
    if reply.status >= 300:
        explain(reply, path, client.where)
    try:
        data = json.loads(reply.body)
    except ValueError:
        lib.die("Unexpected answer from AAP (not JSON).")
    if not isinstance(data, dict):
        lib.die("Unexpected answer from AAP (not an object).")
    return data


def get_list(
    client: lib.Client, path: str, params: list[tuple[str, str]], limit: int
) -> tuple[list[dict[str, Any]], int]:
    """One page of a list: the records and the total the controller says exists."""
    data = get(client, path, [*params, ("page_size", str(limit))])
    results = data.get("results")
    if not isinstance(results, list):
        lib.die("Unexpected answer from AAP (no list of results).")
    total = data.get("count")
    return [r for r in results if isinstance(r, dict)], total if isinstance(
        total, int
    ) else len(results)


def more(shown: int, total: int, hint: str = "raise --max or add a filter") -> None:
    if total > shown:
        lib.warn(f"{total - shown} more not shown ({hint}).")


def emit(args: argparse.Namespace, data: Any, lines: list[str]) -> None:
    """Print the answer. Whatever the commands built, every string in it is masked once more here, so that a field
    that a command passed on as it was cannot reach the output with a secret in it."""
    if args.json:
        lib.dump(clean(data))
    else:
        print("\n".join(scrub(line) for line in lines))


# --- Commands --------------------------------------------------------------------------------------------------
JOB_FIELDS = ("id", "name", "status", "failed", "started", "finished", "elapsed", "launch_type", "job_type", "limit",
              "playbook", "scm_branch", "scm_revision", "execution_node", "controller_node", "forks", "verbosity",
              "job_explanation")  # fmt: skip


def project_job(job: dict[str, Any], detail: bool = False) -> dict[str, Any]:
    names = JOB_FIELDS if detail else JOB_FIELDS[:10]
    out = pick(job, names)
    out["job_explanation"] = short(job.get("job_explanation") or "", 500) or None
    template = sub(job, "job_template") or sub(job, "workflow_job_template")
    out["template"] = {"id": template.get("id"), "name": template.get("name")}
    out["inventory"] = sub(job, "inventory").get("name")
    out["project"] = sub(job, "project").get("name")
    out["launched_by"] = sub(job, "created_by").get("username")
    if detail:
        counts = sub(job, "host_status_counts")
        if not counts and isinstance(job.get("host_status_counts"), dict):
            counts = job["host_status_counts"]
        out["host_status_counts"] = counts or None
        out["workflow_job_id"] = sub(job, "source_workflow_job").get("id") or job.get(
            "workflow_job_id"
        )
        out["instance_group"] = sub(job, "instance_group").get("name")
        traceback = job.get("result_traceback")
        out["result_traceback"] = (
            short(traceback, TRACEBACK_WIDTH) if traceback else None
        )
    return out


def job_line(job: dict[str, Any]) -> str:
    limit = f"  limit={short(job['limit'], 60)}" if job.get("limit") else ""
    who = (
        f"  by {job['launched_by']}"
        if job.get("launched_by")
        else f"  ({job.get('launch_type') or '?'})"
    )
    return (
        f"{job['id']:>7}  {job.get('status')!s:<10} {when(job.get('started')):<24} {span(job.get('elapsed')):>7}  "
        f"{short(job.get('name'), 60)}{limit}{who}"
    )


def command_status(client: lib.Client, args: argparse.Namespace, now: datetime) -> None:
    ping = get(client, f"{PREFIX}/ping/")
    nodes = [n for n in ping.get("instances") or [] if isinstance(n, dict)]
    data = {
        "version": ping.get("version"),
        "ha": ping.get("ha"),
        "active_node": ping.get("active_node"),
        "instances": [
            pick(n, ("node", "node_type", "capacity", "version", "heartbeat"))
            for n in nodes
        ],
        "instance_groups": [
            pick(g, ("name", "capacity", "instances"))
            for g in ping.get("instance_groups") or []
            if isinstance(g, dict)
        ],
    }
    lines = [
        f"AAP controller {data['version']}, active node {data['active_node']}, HA {data['ha']}"
    ]
    for node in data["instances"]:
        beat = lib.iso_to_datetime(node.get("heartbeat"))
        age = f"{max(0, int((now - beat).total_seconds()))}s ago" if beat else "?"
        lines.append(
            f"  {node.get('node')}  {node.get('node_type')}  capacity {node.get('capacity')}  heartbeat {age}"
        )
    for group in data["instance_groups"]:
        lines.append(f"  group {group.get('name')}  capacity {group.get('capacity')}")
    emit(args, data, lines)


def command_jobs(client: lib.Client, args: argparse.Namespace, now: datetime) -> None:
    states = list(args.status)
    if args.failed:
        states += list(FAILED_STATES)
    if args.running:
        states += list(ACTIVE_STATES)
    params = [("order_by", "-id")]
    if states:
        params.append(("status__in", ",".join(dict.fromkeys(states))))
    if args.template:
        params.append(("job_template", str(args.template)))
    if args.name:
        params.append(("name__icontains", args.name))
    if args.host:
        params.append(("limit__icontains", args.host))
    if args.user:
        params.append(("created_by__username", args.user))
    if args.since:
        seconds = (
            int(args.since[:-1]) * {"m": 60, "h": 3600, "d": 86400}[args.since[-1]]
        )
        params.append(
            (
                "created__gt",
                (now - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        )
    records, total = get_list(client, f"{PREFIX}/jobs/", params, args.max)
    jobs = [project_job(r) for r in records]
    emit(
        args,
        jobs,
        [job_line(j) for j in jobs] + [f"{total} job{'' if total == 1 else 's'} match"],
    )
    more(len(jobs), total)


def command_job(client: lib.Client, args: argparse.Namespace) -> None:
    job = project_job(get(client, f"{PREFIX}/jobs/{args.id}/"), detail=True)
    lines = [
        job_line(job),
        f"    template {job['template']['name']} (id {job['template']['id']}), inventory {job['inventory']}, project {job['project']}",
        (
            f"    playbook {job.get('playbook')} at {str(job.get('scm_revision') or '-')[:12]} "
            f"({job.get('scm_branch') or '-'}), controller {job.get('controller_node')}, "
            f"executed on {job.get('execution_node')}"
        ),
        f"    finished {when(job.get('finished'))}",
    ]
    if job.get("workflow_job_id"):
        lines.append(f"    part of workflow job {job['workflow_job_id']}")
    counts = job.get("host_status_counts")
    if counts:
        lines.append(
            "    hosts: "
            + ", ".join(
                f"{name} {v}"
                for name, v in sorted(
                    ("unreachable" if k == "dark" else k, v) for k, v in counts.items()
                )
            )
        )
    if job.get("job_explanation"):
        lines.append(f"    explanation: {job['job_explanation']}")
    if job.get("result_traceback"):
        lines.append(f"    traceback: {job['result_traceback']}")
    emit(args, job, lines)


def project_event(event: dict[str, Any]) -> dict[str, Any]:
    data = event.get("event_data") if isinstance(event.get("event_data"), dict) else {}
    res = data.get("res") if isinstance(data.get("res"), dict) else {}
    return {
        "counter": event.get("counter"),
        "event": event.get("event"),
        "host": clean(event.get("host_name") or data.get("host")),
        "play": short(event.get("play") or "", 80) or None,
        "role": short(event.get("role") or "", 80) or None,
        "task": short(event.get("task") or "", 120) or None,
        "ignored": bool(data.get("ignore_errors")),
        "censored": "censored" in res,
        "rc": res.get("rc") if isinstance(res.get("rc"), int) else None,
        "msg": short(
            res.get("msg")
            or data.get("msg")
            or (event.get("stdout") if event.get("event") == "error" else ""),
            TEXT_WIDTH,
        )
        or None,
        "stderr": short(res.get("stderr") or "", TEXT_WIDTH) or None,
    }


def command_job_events(client: lib.Client, args: argparse.Namespace) -> None:
    records, total = get_list(
        client,
        f"{PREFIX}/jobs/{args.id}/job_events/",
        [("event__in", ",".join(FAILED_EVENTS)), ("order_by", "counter")],
        args.max,
    )
    events = [project_event(r) for r in records if r.get("event") in FAILED_EVENTS]
    lines = []
    for e in events:
        flag = " (ignored)" if e["ignored"] else ""
        lines.append(
            f"#{e['counter']} {e['event']}{flag} host={e['host']} role={e['role'] or '-'} task={e['task'] or '-'}"
        )
        if e["censored"]:
            lines.append("    result hidden by no_log")
        for key in ("msg", "stderr"):
            if e[key]:
                lines.append(f"    {key}: {e[key]}")
        if e["rc"] is not None:
            lines.append(f"    rc={e['rc']}")
    lines.append(
        f"{len(events)} failed or unreachable task result{'' if len(events) == 1 else 's'} shown"
    )
    emit(args, events, lines)
    more(len(records), total, "raise --max")
    if not events and total == 0:
        lib.warn("No failed events: the job may have succeeded, may still be running, or its events may have been cleaned up.")  # fmt: skip


def host_row(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "host": clean(r.get("host_name") or sub(r, "host").get("name")),
        "failed": bool(r.get("failed")),
        "unreachable": int(r.get("dark") or 0),
        "ok": int(r.get("ok") or 0),
        "changed": int(r.get("changed") or 0),
        "failures": int(r.get("failures") or 0),
        "skipped": int(r.get("skipped") or 0),
    }


def command_job_hosts(client: lib.Client, args: argparse.Namespace) -> None:
    path = f"{PREFIX}/jobs/{args.id}/job_host_summaries/"
    if args.all:
        records, total = get_list(client, path, [("order_by", "host_name")], MAX_ITEMS)
        rows = [host_row(r) for r in records]
        rows.sort(key=lambda r: (not (r["failed"] or r["unreachable"]), str(r["host"])))
        problems = sum(1 for r in rows if r["failed"] or r["unreachable"])
        shown = rows[: args.max]
    else:
        # the controller marks a host failed when it failed or was unreachable, so this finds both, whatever the name
        records, problems = get_list(
            client, path, [("failed", "true"), ("order_by", "host_name")], args.max
        )
        _, total = get_list(client, path, [], 1)
        rows = shown = [host_row(r) for r in records]
    lines = [
        f"{r['host']:<45} {'UNREACHABLE' if r['unreachable'] else ('FAILED' if r['failed'] else 'ok'):<12} "
        f"ok {r['ok']}  changed {r['changed']}  failures {r['failures']}  unreachable {r['unreachable']}"
        for r in shown
    ]
    lines.append(f"{total} host{'' if total == 1 else 's'}: {problems} failed or unreachable" + ("" if args.all else " (--all lists every host)"))  # fmt: skip
    emit(args, shown, lines)
    more(len(shown), len(rows) if args.all else problems, "raise --max")
    if args.all and total > len(rows):
        lib.warn(
            f"Only the first {len(rows)} of {total} hosts were read; the problem count may be low."
        )


def cut(line: str, width: int = 500) -> str:
    return line if len(line) <= width else line[: width - 1] + "…"


def command_job_stdout(client: lib.Client, args: argparse.Namespace) -> None:
    path = f"{PREFIX}/jobs/{args.id}/stdout/"
    probe = get(
        client, path, [("format", "json"), ("start_line", "0"), ("end_line", "1")]
    )
    window = probe.get("range") if isinstance(probe.get("range"), dict) else {}
    last = window.get("absolute_end")
    if not isinstance(last, int):
        lib.die(
            "The controller did not say how long the output is; refusing to read all of it."
        )
    if (
        last <= 1
        and "standard output too large" in str(probe.get("content") or "").lower()
    ):
        lib.die(
            "AAP refuses to show the console output of this job (it is larger than the controller's display limit). "
            f"Use job-events {args.id} for the failed tasks."
        )
    if last == 0:
        if args.json:
            lib.dump(
                {
                    "id": args.id,
                    "total_lines": 0,
                    "position": "start" if args.head else "end",
                    "lines": [],
                }
            )
        lib.warn("This job has no console output (yet).")
        return
    if args.head:
        first, end = 0, min(args.lines, last)
    else:
        # lines before the window too, so that a private key that starts above it is seen whole and masked
        first, end = max(0, last - args.lines - CONTEXT_LINES), last
    if (first, end) == (0, 1):
        data = probe
    else:
        data = get(
            client,
            path,
            [("format", "json"), ("start_line", str(first)), ("end_line", str(end))],
        )
    text = scrub(data.get("content") or "", window=first > 0, lines=True)
    pieces = text.split("\n")
    if pieces and pieces[-1] == "":
        pieces.pop()
    kept = pieces[: args.lines] if args.head else pieces[-args.lines :]
    shown = [cut(line) for line in kept]
    where = "first" if args.head else "last"
    if args.json:
        lib.dump(
            {
                "id": args.id,
                "total_lines": last,
                "position": "start" if args.head else "end",
                "lines": shown,
            }
        )
    else:
        print("\n".join(shown))
        lib.warn(
            f"The {where} {len(shown)} lines of {last}; masked, and cut at 500 characters a line."
        )


def command_workflow_job(client: lib.Client, args: argparse.Namespace) -> None:
    flow = get(client, f"{PREFIX}/workflow_jobs/{args.id}/")
    records, total = get_list(
        client,
        f"{PREFIX}/workflow_jobs/{args.id}/workflow_nodes/",
        [("order_by", "id")],
        MAX_ITEMS,
    )
    nodes = []
    for r in records:
        job = sub(r, "job")
        nodes.append({
            "node": r.get("id"),
            "template": sub(r, "unified_job_template").get("name"),
            "type": sub(r, "unified_job_template").get("unified_job_type"),
            "job_id": job.get("id") or r.get("job"),
            "status": job.get("status") or ("not run" if r.get("do_not_run") else "-"),
            "elapsed": job.get("elapsed"),
        })  # fmt: skip
    head = project_job(flow)
    lines = [job_line(head)]
    for n in nodes:
        lines.append(
            f"  node {n['node']}  {short(n['template'], 50):<50} {n['type'] or ''!s:<14} job {n['job_id'] or '-':<8} "
            f"{n['status']:<11} {span(n['elapsed'])}"
        )
    lines.append(f"{total} node{'' if total == 1 else 's'}")
    emit(args, {"workflow_job": head, "nodes": nodes}, lines)
    more(len(nodes), total, "more than one page: use the web interface")


def command_host(client: lib.Client, args: argparse.Namespace) -> None:
    found, count = get_list(
        client, f"{PREFIX}/hosts/", [("name", args.name), ("order_by", "id")], 5
    )
    if not found:
        found, total = get_list(
            client,
            f"{PREFIX}/hosts/",
            [("name__icontains", args.name), ("order_by", "name")],
            10,
        )
        names = sorted({str(clean(h.get("name"))) for h in found})
        if args.json:
            lib.dump({"found": False, "similar": names})
        else:
            print(
                f"No host named {args.name} in AAP."
                + (f" Similar: {', '.join(names)}" if names else "")
            )
        return
    matches = [
        {"id": h.get("id"), "inventory": sub(h, "inventory").get("name")} for h in found
    ]
    if count > 1:
        lib.warn(
            f"{count} hosts are named {args.name} (inventories: {', '.join(str(m['inventory']) for m in matches)}); "
            "showing the first. A host name is unique only inside one inventory."
        )
    host = found[0]
    summaries, total = get_list(
        client,
        f"{PREFIX}/hosts/{host['id']}/job_host_summaries/",
        [("order_by", "-id")],
        args.max,
    )
    rows = []
    for r in summaries:
        job = sub(r, "job")
        rows.append({
            "job_id": job.get("id") or r.get("job"), "name": job.get("name"), "status": job.get("status"),
            # the summary's job record has no finish time: the time the result was recorded stands for it
            "recorded": job.get("finished") or r.get("modified") or r.get("created"), "failed": bool(r.get("failed")),
            "ok": r.get("ok"), "changed": r.get("changed"), "unreachable": r.get("dark"), "failures": r.get("failures"),
        })  # fmt: skip
    info = {
        "id": host.get("id"), "name": clean(host.get("name")), "inventory": sub(host, "inventory").get("name"),
        "enabled": host.get("enabled"), "has_active_failures": host.get("has_active_failures"),
        "last_job_id": host.get("last_job"),
    }  # fmt: skip
    lines = [
        (
            f"{info['name']} (id {info['id']}) in inventory {info['inventory']}, enabled {info['enabled']}, "
            f"active failures {info['has_active_failures']}, last job {info['last_job_id']}"
        )
    ]
    for r in rows:
        mark = (
            "UNREACHABLE"
            if r["unreachable"]
            else "FAILED"
            if r["failed"]
            else (r["status"] or "-")
        )
        lines.append(
            f"{r['job_id']!s:>7}  {mark:<11} {when(r['recorded']):<24} {short(r['name'], 50)}  "
            f"ok {r['ok']} changed {r['changed']} failures {r['failures']} unreachable {r['unreachable']}"
        )
    emit(args, {"host": info, "matches": matches, "jobs": rows}, lines)
    more(len(rows), total, "raise --max")


def project_template(t: dict[str, Any], detail: bool = False) -> dict[str, Any]:
    out = pick(
        t,
        (
            "id",
            "name",
            "job_type",
            "playbook",
            "limit",
            "status",
            "last_job_run",
            "last_job_failed",
            "next_job_run",
        ),
    )
    out["description"] = short(t.get("description") or "", 200) or None
    out["inventory"] = sub(t, "inventory").get("name")
    out["project"] = sub(t, "project").get("name")
    if detail:
        out.update(pick(t, ("forks", "verbosity", "become_enabled", "survey_enabled", "ask_limit_on_launch",
                            "ask_variables_on_launch", "ask_inventory_on_launch", "timeout")))  # fmt: skip
        fields = t.get("summary_fields") or {}
        # the names of the credentials only: a credential's values are never in this answer and never asked for
        out["credentials"] = [
            clean(c.get("name"))
            for c in fields.get("credentials") or []
            if isinstance(c, dict)
        ]
        labels = fields.get("labels") if isinstance(fields.get("labels"), dict) else {}
        out["labels"] = [
            str(clean(x.get("name")))
            for x in labels.get("results") or []
            if isinstance(x, dict)
        ]
    return out


def template_line(t: dict[str, Any]) -> str:
    failed = " FAILED" if t.get("last_job_failed") else ""
    return (
        f"{t['id']:>5}  {short(t['name'], 50):<50} {t.get('playbook') or '-'!s:<30} inventory {t.get('inventory') or '-'}  "
        f"last run {when(t.get('last_job_run'))}{failed}"
    )


def command_templates(client: lib.Client, args: argparse.Namespace) -> None:
    kind = "workflow_job_templates" if args.workflows else "job_templates"
    params = [("order_by", "name")]
    if args.search:
        params.append(("name__icontains", args.search))
    records, total = get_list(client, f"{PREFIX}/{kind}/", params, args.max)
    rows = [project_template(r) for r in records]
    emit(
        args,
        rows,
        [template_line(r) for r in rows]
        + [f"{total} template{'' if total == 1 else 's'} match"],
    )
    more(len(rows), total)


def command_template(client: lib.Client, args: argparse.Namespace) -> None:
    kind = "workflow_job_templates" if args.workflow else "job_templates"
    t = project_template(get(client, f"{PREFIX}/{kind}/{args.id}/"), detail=True)
    lines = [
        template_line(t),
        (
            f"    project {t.get('project')}, type {t.get('job_type')}, limit {t.get('limit') or '-'}, "
            f"forks {t.get('forks')}, verbosity {t.get('verbosity')}, become {t.get('become_enabled')}"
        ),
        (
            f"    next run {when(t.get('next_job_run'))}; survey {t.get('survey_enabled')}; asks at launch: "
            f"limit {t.get('ask_limit_on_launch')}, variables {t.get('ask_variables_on_launch')}, "
            f"inventory {t.get('ask_inventory_on_launch')}"
        ),
    ]
    if t.get("credentials"):
        lines.append(
            "    credentials (names only): " + ", ".join(map(str, t["credentials"]))
        )
    if t.get("description"):
        lines.append(f"    {t['description']}")
    emit(args, t, lines)


def command_schedules(client: lib.Client, args: argparse.Namespace) -> None:
    params = [("order_by", "next_run")]
    if not args.all:
        params.append(("enabled", "true"))
    records, total = get_list(client, f"{PREFIX}/schedules/", params, args.max)
    rows = []
    for r in records:
        template = sub(r, "unified_job_template")
        rows.append({
            "id": r.get("id"), "name": clean(r.get("name")), "enabled": r.get("enabled"), "next_run": r.get("next_run"),
            "template": template.get("name"), "type": template.get("unified_job_type"), "rrule": short(r.get("rrule") or "", 160),
        })  # fmt: skip
    lines = []
    for r in rows:
        lines.append(
            f"{r['id']:>5}  {short(r['name'], 40):<40} {'on ' if r['enabled'] else 'off'} next {when(r['next_run'])}  runs {short(r['template'], 40)}"
        )
        lines.append(f"       {r['rrule']}")
    lines.append(f"{total} schedule{'' if total == 1 else 's'}")
    emit(args, rows, lines)
    more(len(rows), total)


def command_projects(client: lib.Client, args: argparse.Namespace) -> None:
    params = [("order_by", "name")]
    if args.search:
        params.append(("name__icontains", args.search))
    records, total = get_list(client, f"{PREFIX}/projects/", params, args.max)
    rows = []
    for r in records:
        row = pick(
            r,
            (
                "id",
                "name",
                "scm_type",
                "scm_branch",
                "status",
                "last_job_run",
                "last_job_failed",
            ),
        )
        row["scm_url"] = credential_free_url(r.get("scm_url") or "") or None
        row["revision"] = str(r.get("scm_revision") or "")[:12] or None
        rows.append(row)
    lines = [
        f"{r['id']:>5}  {short(r['name'], 40):<40} {r['status']!s:<11} {r['scm_type'] or '-'} {r['scm_branch'] or '-'} "
        f"{r['revision'] or '-'}  synced {when(r['last_job_run'])}{' FAILED' if r['last_job_failed'] else ''}"
        for r in rows
    ]
    emit(args, rows, lines + [f"{total} project{'' if total == 1 else 's'}"])
    more(len(rows), total)


def command_project_updates(client: lib.Client, args: argparse.Namespace) -> None:
    params = [("order_by", "-id")]
    if args.project:
        params.append(("project", str(args.project)))
    if args.failed:
        params.append(("status__in", ",".join(FAILED_STATES)))
    records, total = get_list(client, f"{PREFIX}/project_updates/", params, args.max)
    rows = []
    for r in records:
        row = pick(
            r, ("id", "name", "status", "failed", "started", "finished", "elapsed")
        )
        row["job_explanation"] = short(r.get("job_explanation") or "", 500) or None
        row["project"] = sub(r, "project").get("name")
        rows.append(row)
    lines = []
    for r in rows:
        lines.append(
            f"{r['id']:>7}  {r['status']!s:<10} {when(r['started']):<24} {span(r['elapsed']):>7}  {short(r['project'], 50)}"
        )
        if r["job_explanation"]:
            lines.append(f"         {r['job_explanation']}")
    emit(args, rows, lines + [f"{total} project sync{'' if total == 1 else 's'} match"])
    more(len(rows), total)


def command_inventory_sources(client: lib.Client, args: argparse.Namespace) -> None:
    params = [("order_by", "name")]
    if args.search:
        params.append(("name__icontains", args.search))
    records, total = get_list(client, f"{PREFIX}/inventory_sources/", params, args.max)
    rows = []
    for r in records:
        row = pick(
            r, ("id", "name", "source", "status", "last_updated", "last_job_failed")
        )
        row["inventory"] = sub(r, "inventory").get("name")
        rows.append(row)
    lines = [
        f"{r['id']:>5}  {short(r['name'], 40):<40} {r['source']!s:<12} {r['status']!s:<11} inventory {r['inventory']}  "
        f"synced {when(r['last_updated'])}{' FAILED' if r['last_job_failed'] else ''}"
        for r in rows
    ]
    emit(args, rows, lines + [f"{total} inventory source{'' if total == 1 else 's'}"])
    more(len(rows), total)


def command_instances(client: lib.Client, args: argparse.Namespace) -> None:
    records, total = get_list(
        client, f"{PREFIX}/instances/", [("order_by", "hostname")], MAX_ITEMS
    )
    rows = []
    for r in records:
        row = pick(
            r,
            (
                "id",
                "hostname",
                "node_type",
                "enabled",
                "capacity",
                "consumed_capacity",
                "percent_capacity_remaining",
                "jobs_running",
                "version",
            ),
        )
        row["errors"] = short(r.get("errors") or "", 200) or None
        rows.append(row)
    lines = [
        f"{r['hostname']:<40} {r['node_type']!s:<10} {'enabled ' if r['enabled'] else 'disabled'} capacity {r['capacity']}, "
        f"{r['percent_capacity_remaining']}% free, {r['jobs_running']} running"
        + (f"  ERROR: {r['errors']}" if r["errors"] else "")
        for r in rows
    ]
    emit(args, rows, lines + [f"{total} node{'' if total == 1 else 's'}"])
    if not rows:
        lib.warn(
            "No nodes listed: the read-only role may not see /instances/. `status` lists the nodes from ping "
            "(capacity, heartbeat)."
        )
    more(len(rows), total, "more than one page: use the web interface")


# --- Run -------------------------------------------------------------------------------------------------------
def make_client(
    site_file: Path | None, transport: lib.Transport | None, clock: lib.Clock
) -> lib.Client:
    where = lib.endpoint(lib.SiteFile(site_file), "AAP_API_URL", "AAP_API_ROLE")
    # check_auth=False: HAProxy and AAP both answer 401 and 403, and explain() tells them apart.
    return lib.Client(
        where,
        clock,
        transport,
        ALLOWED,
        headers={"Accept": "application/json"},
        check_auth=False,
    )


def run(
    argv: list[str],
    site_file: Path | None = None,
    transport: lib.Transport | None = None,
    clock: lib.Clock | None = None,
) -> int:
    """Run one command and return the exit code. `site_file`, `transport` and `clock` are for the tests only."""
    try:
        args = build_parser().parse_args(argv)
        clock = clock or lib.Clock()
        client = make_client(site_file, transport, clock)
        now = datetime.fromtimestamp(clock.now_ns() / 1e9, UTC)
        name = args.command
        if name == "status":
            command_status(client, args, now)
        elif name == "jobs":
            command_jobs(client, args, now)
        elif name == "job":
            command_job(client, args)
        elif name == "job-events":
            command_job_events(client, args)
        elif name == "job-hosts":
            command_job_hosts(client, args)
        elif name == "job-stdout":
            command_job_stdout(client, args)
        elif name == "workflow-job":
            command_workflow_job(client, args)
        elif name == "host":
            command_host(client, args)
        elif name == "templates":
            command_templates(client, args)
        elif name == "template":
            command_template(client, args)
        elif name == "schedules":
            command_schedules(client, args)
        elif name == "projects":
            command_projects(client, args)
        elif name == "project-updates":
            command_project_updates(client, args)
        elif name == "inventory-sources":
            command_inventory_sources(client, args)
        elif name == "instances":
            command_instances(client, args)
    except lib.Exit as exc:
        if exc.message:
            lib.warn(exc.message)
        return exc.code
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
