"""Check the wording of a deck against its STYLE.md (report only, never edits).

Reads the .pptx, so it sees what the audience sees: bold, italic (a quotation),
code font and the speaker notes. Checks per slide:

  LONG_BULLET   a bullet over the word limit (soft)
  LONG_TITLE    a title over the word limit (soft)
  TITLE_CASE    a title in title case when the style says sentence case
  MIXED_STOPS   some bullets of one list end in a full stop and some do not
  BOLD_LEADS    too many bullets start with a bold lead phrase (deck level)
  SPELLING      US/UK spelling mix and common misspellings (codespell, Harper)
  GRAMMAR       agreement, sound-alike words, commas (Harper, optional)

Quotations (italic text and text in quotation marks), code and URLs are not
checked for wording. The style guide is the first STYLE.md found in the deck's
folder or a parent folder (up to the repository root); its `prose:` block sets
the numbers. Without one the defaults below are used.

Grammar uses harper-cli (Automattic/harper), a Rust program downloaded once to
~/.cache/bnl-pptx/ and checked against a pinned SHA-256. If it cannot be had,
grammar is skipped with a note. Spelling uses codespell when it is on PATH.

usage: prose_deck.py deck.pptx [--style STYLE.md] [--grammar auto|off] [--json PATH]
exit status: 0 always when the deck can be read (findings are warnings), 2 = bad usage
"""

import argparse
import hashlib
import io
import json
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

import yaml
from _common import CACHE, is_title, temp_beside
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER

HERE = Path(__file__).resolve().parent
CODE_FONT = "Courier New"
SKIP_PLACEHOLDERS = (
    PP_PLACEHOLDER.SLIDE_NUMBER,
    PP_PLACEHOLDER.FOOTER,
    PP_PLACEHOLDER.DATE,
)
TITLE_LAYOUTS = ("Title Slide", "Section Header", "1_Title Slide", "1_Section Header")

DEFAULTS = {
    "dialect": "us",
    "bullet_words_warn": 25,
    "title_words_warn": 8,
    "title_case": "sentence",  # sentence | any
    "bold_lead_share_warn": 0.25,
    "oxford_comma": True,
    # Harper rules switched off because they misfire on technical writing (names are shown in each message)
    "harper_ignore": [
        "SplitWords",
        "CompoundNouns",
        "LitotesDirectPositive",
        "MassNouns",
        "AvoidCurses",
        "ThinkKnowOff",
        "TheProperNounPossessive",
    ],
    # Harper lint kinds not reported: opinions (Enhancement, Readability) and the noisy ones on technical text
    "harper_skip_kinds": [
        "Enhancement",
        "Readability",
        "Capitalization",
        "Formatting",
        "Miscellaneous",
    ],
}

# Harper v3.1.0 (https://github.com/Automattic/harper). musl builds run on any Linux.
HARPER_VERSION = "3.1.0"
HARPER_URL = "https://github.com/Automattic/harper/releases/download/v{v}/{name}"
HARPER_ASSETS = {
    "x86_64": (
        "harper-cli-x86_64-unknown-linux-musl.tar.gz",
        "74b66183422e510c475c455623b60c60d1630c13c6f9ab3c0b73d07b32e9347e",
    ),
    "aarch64": (
        "harper-cli-aarch64-unknown-linux-musl.tar.gz",
        "36543f8db4634822e99dd45accc9a769d4cd9516ee1df038826a992891bfbce6",
    ),
}
MAX_HARPER_BYTES = 40 * 1024 * 1024

# UK forms that codespell's en-GB list misses (a US spelling is the style default).
UK_EXTRA = {
    "tunnelling": "tunneling",
    "tunnelled": "tunneled",
    "judgement": "judgment",
    "modelling": "modeling",
    "modelled": "modeled",
    "labelled": "labeled",
    "labelling": "labeling",
    "travelling": "traveling",
    "travelled": "traveled",
    "cancelled": "canceled",
    "fulfil": "fulfill",
    "grey": "gray",
    "whilst": "while",
    "amongst": "among",
    "programme": "program",
    "catalogue": "catalog",
    "artefact": "artifact",
    "artefacts": "artifacts",
    "sceptical": "skeptical",
    "aluminium": "aluminum",
    "colour": "color",
    "colours": "colors",
    "favourite": "favorite",
    "neighbour": "neighbor",
    "honour": "honor",
}

QUOTED = re.compile(r'"[^"]*"|\u201c[^\u201d]*\u201d')
URL = re.compile(r"https?://[^\s,;)\]]+")
CODEISH = re.compile(r"[0-9/_\\@=]|[A-Za-z]\.[A-Za-z]|^--?[A-Za-z]")
EDGE = "()[]{}\"'.,;:!?"


# ---------- style guide ----------


def find_style(start):
    """The first STYLE.md in `start` or a parent folder, stopping at the repository root."""
    d = Path(start).resolve()
    d = d if d.is_dir() else d.parent
    for folder in [d, *d.parents]:
        if (folder / "STYLE.md").is_file():
            return folder / "STYLE.md"
        if (folder / ".git").exists() or folder == Path.home():
            break
    return None


def load_config(style):
    cfg = dict(DEFAULTS)
    if style and Path(style).is_file():
        text = style.read_text(encoding="utf-8")
        for block in re.findall(r"```ya?ml\n(.*?)```", text, re.DOTALL):
            try:
                data = yaml.safe_load(block)
            except yaml.YAMLError:
                continue
            if isinstance(data, dict) and isinstance(data.get("prose"), dict):
                cfg.update({k: v for k, v in data["prose"].items() if k in DEFAULTS})
    return cfg


def word_list(style):
    """Words the checkers must accept: the skill's list, then the style folder's STYLE-words.txt."""
    files = [HERE.parent / "references" / "prose-words.txt"]
    if style:
        files.append(style.with_name("STYLE-words.txt"))
    words = []
    for f in files:
        if f.is_file():
            words += [
                w.strip()
                for w in f.read_text(encoding="utf-8").splitlines()
                if w.strip() and not w.startswith("#")
            ]
    return words


# ---------- reading the deck ----------


class Item:
    """One paragraph: where it is, what kind, and its text for counting and for the checkers."""

    def __init__(
        self, slide, kind, text, lint, bold_lead=False, shape=None, quote=False
    ):
        self.slide, self.kind, self.text, self.lint = slide, kind, text, lint
        self.bold_lead, self.shape, self.quote = bold_lead, shape, quote


def one_line(s):
    return re.sub(r"\s+", " ", s.replace("\v", " ").replace("\n", " ")).strip()


def codeish(match):
    tok = match.group(0)
    core = tok.strip(EDGE)
    if not core or not CODEISH.search(core):
        return tok
    start = tok.index(core[0])
    return tok[:start] + "code" + tok[start + len(core) :]


def mask(text):
    """For the checkers: a quotation, a link, a file name or a command is not the speaker's wording."""
    text = re.sub(r"\S+", codeish, URL.sub("link", QUOTED.sub("Quoted", text)))
    return one_line(
        re.sub(r"\blink +([,;.])", r"link\1", text)
    )  # a space after a link is there on purpose


def uk_us(a, b):
    """True if b is the US spelling of the UK spelling a (organisation/organization, centre/center, behaviour/behavior)."""

    def norm(w):
        w = w.lower().replace("'s", "")
        for uk, us in (
            ("isation", "ization"),
            ("ise", "ize"),
            ("yse", "yze"),  # codespell:ignore yse
            ("our", "or"),
            ("tre", "ter"),  # codespell:ignore tre
            ("ence", "ense"),
            ("lled", "led"),
            ("lling", "ling"),
            ("ement", "ment"),  # codespell:ignore ment
        ):
            w = w.replace(uk, us)
        return w

    return a.lower() != b.lower() and norm(a) == norm(b)


def analyse(par):
    """(text, lint_text, count_text, bold_lead, kind, has_quote) of a paragraph; kind is 'text', 'quote' or 'code'."""
    runs = [r for r in par.runs if r.text]
    if not runs:
        return None
    if all(r.font.name == CODE_FONT for r in runs):
        return "", "", "", False, "code", False
    if all(r.font.italic for r in runs):
        return "", "", "", False, "quote", True
    plain, count = [], []
    for r in runs:
        if r.font.italic:
            if not plain or plain[-1] != "Quoted":
                plain.append("Quoted")
            continue
        piece = "code" if r.font.name == CODE_FONT else r.text
        plain.append(piece)
        count.append(piece)
    text = one_line("".join(r.text for r in runs))
    first = runs[0]
    bold_lead = (
        bool(first.font.bold)
        and len(first.text.strip()) < len(text)
        and not all(r.font.bold for r in runs)
    )
    return (
        text,
        mask("".join(plain)),
        mask("".join(count)),
        bold_lead,
        "text",
        any(r.font.italic for r in runs),
    )


def read_deck(path):
    items = []
    prs = Presentation(str(path))
    for n, slide in enumerate(prs.slides, 1):
        lname = slide.slide_layout.name
        for sh in slide.shapes:
            if not sh.has_text_frame or not sh.text_frame.text.strip():
                continue
            if sh.is_placeholder and sh.placeholder_format.type in SKIP_PLACEHOLDERS:
                continue
            if is_title(sh):
                text = one_line(sh.text_frame.text)
                # code and quotation runs are exempt from the wording checks, as in the body
                lint = " ".join(
                    got[1]
                    for got in (analyse(p) for p in sh.text_frame.paragraphs)
                    if got and got[4] == "text"
                )
                items.append(Item(n, "title", text, lint, shape=sh.shape_id))
            elif lname in TITLE_LAYOUTS:
                continue
            else:
                for par in sh.text_frame.paragraphs:
                    got = analyse(par)
                    if got and got[4] == "text":
                        items.append(
                            Item(
                                n, "bullet", got[2], got[1], got[3], sh.shape_id, got[5]
                            )
                        )
                    elif got:
                        items.append(Item(n, got[4], "", "", False, sh.shape_id))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            for line in slide.notes_slide.notes_text_frame.text.splitlines():
                if line.strip():
                    items.append(Item(n, "note", one_line(line), mask(line)))
    return items


# ---------- the checks ----------


def words(text):
    return re.findall(r"\S+", text)


def sig_words(title):
    out = []
    for w in title.split()[1:]:
        w = w.strip("\"'()[]:;,.?!")
        if len(w) > 3 and w.isalpha() and not w.isupper() and w == w[0] + w[1:].lower():
            out.append(w)
    return out


def check_lengths_and_case(items, cfg, add):
    for it in items:
        n = len(words(it.text))
        if it.kind == "bullet" and n > cfg["bullet_words_warn"]:
            add(
                it.slide,
                "LONG_BULLET",
                f'{n}-word bullet (soft limit {cfg["bullet_words_warn"]}): "{it.text[:50]}..."',
                "split it into two or three bullets, or move the reasoning to the notes",
            )
        if it.kind == "title":
            if n > cfg["title_words_warn"]:
                add(
                    it.slide,
                    "LONG_TITLE",
                    f"{n}-word title (soft limit {cfg['title_words_warn']})",
                    "shorten the title",
                )
            if cfg["title_case"] == "sentence":
                sig = sig_words(it.text)
                caps = [w for w in sig if w[0].isupper()]
                if len(caps) >= 2 and len(caps) / len(sig) >= 0.6:
                    add(
                        it.slide,
                        "TITLE_CASE",
                        f'title looks like title case: "{it.text}"',
                        "use sentence case: capitalize the first word and proper names only",
                    )


def check_stops(items, add):
    groups = {}
    for it in items:
        if (
            it.kind == "bullet" and it.text.strip() and not it.quote
        ):  # a bullet with a quotation ends on its credit
            groups.setdefault((it.slide, it.shape), []).append(it.text.rstrip())
    for (slide, _), texts in groups.items():
        marks = [t[-1] for t in texts if t[-1] not in ":?!"]
        stops = sum(m == "." for m in marks)
        if len(marks) >= 2 and 0 < stops < len(marks):
            add(
                slide,
                "MIXED_STOPS",
                f"{stops} of {len(marks)} bullets end in a full stop",
                "full stop on full sentences only, and the same throughout the slide",
            )


def check_bold_leads(items, cfg, add):
    bullets = [it for it in items if it.kind == "bullet"]
    bold = [it for it in bullets if it.bold_lead]
    if bullets and len(bold) / len(bullets) > cfg["bold_lead_share_warn"]:
        slides = sorted({it.slide for it in bold})
        shown = ", ".join(map(str, slides[:12])) + (" ..." if len(slides) > 12 else "")
        add(
            slides[0] if slides else 1,
            "BOLD_LEADS",
            f"{len(bold)} of {len(bullets)} bullets ({round(100 * len(bold) / len(bullets))}%) start with a bold lead; "
            f"the style asks for {round(100 * cfg['bold_lead_share_warn'])}% or fewer (slides {shown})",
            "keep a bold lead only where it helps the eye find the bullet",
        )


def lint_lines(items):
    """The paragraphs the wording checkers see: one line each, with the item index."""
    return [
        (i, it)
        for i, it in enumerate(items)
        if it.lint and it.kind in ("title", "bullet", "note")
    ]


US_DIALECTS = {"us", "usa", "american", "en-us", "en_us"}


def is_us_dialect(dialect):
    return str(dialect).strip().lower() in US_DIALECTS


def check_codespell(items, dictionary, add, notes, us=True):
    """Typos, and (for the US dialect only) UK spellings. Another dialect keeps the
    ordinary typo check; its spelling is left to Harper, which is given the dialect."""
    exe = shutil.which("codespell")
    rows = lint_lines(items)
    seen = set()
    accepted = {w.lower() for w in dictionary}
    for it_i, it in rows if us else []:  # extra UK forms
        for w in re.findall(r"[A-Za-z]+", it.lint):
            if (
                w.lower() in UK_EXTRA
                and w.lower() not in accepted
                and (it.slide, w.lower()) not in seen
            ):
                seen.add((it.slide, w.lower()))
                add(
                    it.slide,
                    "SPELLING",
                    f"'{w}' is a UK spelling",
                    f"use '{UK_EXTRA[w.lower()]}'",
                    seen_key=(it.slide, w.lower()),
                )
    if not exe:
        notes.append(
            "codespell is not on PATH: only the built-in UK spelling list ran"
            if us
            else "codespell is not on PATH: no typo check ran"
        )
        return
    builtin = "clear,rare,en-GB_to_en-US" if us else "clear,rare"
    with tempfile.TemporaryDirectory() as tmp:
        text, ign = Path(tmp) / "deck.txt", Path(tmp) / "ignore.txt"
        text.write_text("\n".join(it.lint for _, it in rows) + "\n", encoding="utf-8")
        ign.write_text(
            "\n".join(w.lower() for w in dictionary) + "\n", encoding="utf-8"
        )
        r = subprocess.run(
            [exe, "--builtin", builtin, "-I", str(ign), str(text)],
            capture_output=True,
            check=False,
            text=True,
            timeout=120,
        )
    for line in r.stdout.splitlines():
        m = re.match(r".*?:(\d+): (\S+) ==> (.+)$", line)
        if m:
            it = rows[int(m.group(1)) - 1][1]
            key = (it.slide, m.group(2).lower())
            if key not in seen:
                seen.add(key)
                add(
                    it.slide,
                    "SPELLING",
                    f"'{m.group(2)}'",
                    f"use '{m.group(3).split(',')[0].strip()}'",
                    seen_key=key,
                )


def harper_binary(download=True, force=False):
    """(path or None, reason). Downloads the pinned release on first use and checks its SHA-256.

    `force` downloads it again even when a copy is cached (a damaged cache entry).
    """
    exe = CACHE / "harper" / f"v{HARPER_VERSION}" / "harper-cli"
    if exe.exists() and not force:
        return exe, ""
    if platform.system() != "Linux" or platform.machine() not in HARPER_ASSETS:
        return None, f"no harper-cli build for {platform.system()} {platform.machine()}"
    if not download:
        return None, "harper-cli is not cached (run: bnl-pptx fetch harper)"
    name, digest = HARPER_ASSETS[platform.machine()]
    try:
        req = urllib.request.Request(
            HARPER_URL.format(v=HARPER_VERSION, name=name),
            headers={"User-Agent": "bnl-pptx-skill/1.0"},
        )
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read(MAX_HARPER_BYTES + 1)
    except Exception as e:  # noqa: BLE001
        return None, f"harper-cli download failed ({type(e).__name__})"
    if len(data) > MAX_HARPER_BYTES or hashlib.sha256(data).hexdigest() != digest:
        return (
            None,
            "harper-cli download did not match the pinned checksum; refusing it",
        )
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            member = next(
                m
                for m in tar.getmembers()
                if m.isfile() and m.name.rsplit("/", 1)[-1] == "harper-cli"
            )
            body = tar.extractfile(member).read()
    except Exception:  # noqa: BLE001
        return None, "harper-cli archive could not be read"
    exe.parent.mkdir(parents=True, exist_ok=True)
    with temp_beside(exe) as tmp:
        tmp.write_bytes(body)
        tmp.chmod(0o755)
        tmp.replace(exe)
    return exe, ""


def check_harper(items, cfg, dictionary, add, notes, binary=None):
    exe, why = (binary, "") if binary else harper_binary()
    if not exe:
        notes.append(f"grammar not checked: {why}")
        return
    rows = lint_lines(items)
    ignore = list(cfg["harper_ignore"]) + (
        [] if cfg["oxford_comma"] else ["OxfordComma"]
    )
    with tempfile.TemporaryDirectory() as tmp:
        text, words_file, filedict = (
            Path(tmp) / "deck.txt",
            Path(tmp) / "words.txt",
            Path(tmp) / "filedicts",
        )
        filedict.mkdir()
        text.write_text("\n\n".join(it.lint for _, it in rows) + "\n", encoding="utf-8")
        words_file.write_text("\n".join(dictionary) + "\n", encoding="utf-8")
        cmd = [
            str(exe),
            "lint",
            "--format",
            "json",
            "--quiet",
            "--dialect",
            cfg["dialect"],
            "-u",
            str(words_file),
            "-f",
            str(filedict),
        ]
        if ignore:
            cmd += ["--ignore", ",".join(ignore)]
        try:
            r = subprocess.run(
                cmd + [str(text)],
                capture_output=True,
                check=False,
                text=True,
                timeout=180,
            )
            data = json.loads(r.stdout)
        except Exception as e:  # noqa: BLE001
            notes.append(f"grammar not checked: harper-cli failed ({type(e).__name__})")
            return
    seen = set()
    for f in data:
        for lint in f.get("lints", []):
            if lint["kind"] in cfg["harper_skip_kinds"]:
                continue
            index = (lint["line"] - 1) // 2
            if index >= len(rows):
                continue
            it = rows[index][1]
            col = lint["column"] - 1
            width = lint["span"]["char_end"] - lint["span"]["char_start"]
            shown = it.lint[col : col + width]
            kind, key = lint["kind"], (it.slide, lint["rule"], shown.lower())
            if key in seen:
                continue
            seen.add(key)
            hint = (lint.get("suggestions") or [""])[0]
            if (
                kind == "Spelling"
            ):  # codespell does the typos; Harper's list is too noisy on technical words
                us = hint.replace("Replace with: ", "").strip("\u201c\u201d")
                if uk_us(shown, us):
                    add(
                        it.slide,
                        "SPELLING",
                        f"'{shown}' is a UK spelling",
                        f"use '{us}'",
                        seen_key=(it.slide, shown.lower()),
                    )
            else:
                add(
                    it.slide,
                    "GRAMMAR",
                    f'{lint["rule"]}: {lint["message"]} ("{it.lint[max(0, col - 15) : col + width + 15]}")',
                    hint or None,
                )


# ---------- entry points ----------


def run(deck, grammar="auto", style=None, harper=None):
    """Report: {'style': path or None, 'config': dict, 'findings': {slide: [finding]}, 'notes': [str]}."""
    style = Path(style) if style else find_style(Path(deck).resolve().parent)
    cfg = load_config(style)
    dictionary = word_list(style)
    items = read_deck(deck)
    findings, notes, done = {}, [], set()

    def add(slide, code, message, fix=None, seen_key=None):
        if seen_key:
            if seen_key in done:
                return
            done.add(seen_key)
        findings.setdefault(slide, []).append(
            {
                "level": "WARN",
                "code": code,
                "message": message,
                "fix_layout": None,
                "fix_content": fix,
            }
        )

    check_lengths_and_case(items, cfg, add)
    check_stops(items, add)
    check_bold_leads(items, cfg, add)
    check_codespell(items, dictionary, add, notes, us=is_us_dialect(cfg["dialect"]))
    if grammar != "off":
        check_harper(items, cfg, dictionary, add, notes, harper)
    else:
        notes.append("grammar check is off")
    return {
        "style": str(style) if style else None,
        "config": cfg,
        "findings": findings,
        "notes": notes,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("deck")
    ap.add_argument(
        "--style", help="a style guide to use instead of the nearest STYLE.md"
    )
    ap.add_argument("--grammar", choices=["auto", "off"], default="auto")
    ap.add_argument("--json", help="where to write the findings")
    a = ap.parse_args()
    if not Path(a.deck).exists():
        print(f"no such deck: {a.deck}", file=sys.stderr)
        sys.exit(2)
    if a.style and not Path(a.style).is_file():
        print(f"no such style guide: {a.style}", file=sys.stderr)
        sys.exit(2)
    rep = run(a.deck, a.grammar, a.style)
    print(f"style guide: {rep['style'] or 'none found (defaults)'}")
    total = 0
    for slide in sorted(rep["findings"]):
        print(f"slide {slide}")
        for f in rep["findings"][slide]:
            total += 1
            print(f"  WARN  {f['code']}: {f['message']}")
            if f["fix_content"]:
                print(f"        fix (content, ask the user first): {f['fix_content']}")
    for n in rep["notes"]:
        print(f"note: {n}")
    print(f"{total} prose warning(s) on {len(rep['findings'])} slide(s)")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(f"findings: {a.json}")


if __name__ == "__main__":
    main()
