#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Decode and check NSLS-II PV names against the Nomenclature Standard.

Rules: NSLSII-DPT-STD-002 Rev. 4, Table 2. Codes: the naming workbook
LT-PRJ-STD-CO-NAM-001 (references/codes.json). Offline, standard library only.

  pvname.py decode PV [PV ...]    split a name and look up each code
  pvname.py check PV [PV ...]     check it against the rules (exit 1 on error)
  pvname.py lookup CODE           what does this code mean?
  pvname.py search WORD [WORD...] which code is for ...?

With no PV on the command line, decode and check read one per line from stdin.
A name that is not in the standard's code lists is a warning, not an error.
"""

import argparse
import json
import re
import sys
from pathlib import Path

CODES = Path(__file__).resolve().parent.parent / "references" / "codes.json"
ALLOWED = re.compile(r"[A-Za-z0-9_\-:\[\]<>;{}]")
MAX_LENGTH = 60  # STD-002 Table 2, rule 3
WORKBOOK_LENGTH = 36  # workbook sheet "Draft Entry Development"
VIRTUAL = re.compile(r"^V:[^-:{}]+-")

with open(CODES, encoding="utf-8") as f:
    D = json.load(f)


def tables():
    """Every table as (kind, level, {code: entry})."""
    s = D["systems"]
    yield "system", "virtual", s["virtual"]
    yield "system", "primary", s["primary"]
    yield "system", "secondary", s["secondary"]
    yield "device", "device", D["devices"]
    yield "signal", "signal", D["signals"]
    yield "domain", "domain", D["domains"]
    yield "modifier", "instance modifier", D["modifiers"]


def lookup(kind, code, level=None):
    """Entries for code (exact, case-sensitive), as (kind, level, entry)."""
    return [
        (k, lv, t[code])
        for k, lv, t in tables()
        if k == kind and (level is None or lv == level) and code in t
    ]


def removed(kind, code):
    return D["removed"].get(kind + "s", {}).get(code)


def case_variants(kind, code):
    return [
        c
        for k, _, t in tables()
        if k == kind
        for c in t
        if c.lower() == code.lower() and c != code
    ]


class Result:
    def __init__(self, pv):
        self.pv = pv
        self.issues = []  # (severity, text)
        self.rows = []  # (part, text, meaning)

    def add(self, severity, text):
        self.issues.append((severity, text))

    def row(self, part, text, meaning=""):
        self.rows.append((part, text, meaning))

    def errors(self):
        return [t for s, t in self.issues if s == "error"]

    def warnings(self):
        return [t for s, t in self.issues if s == "warning"]


def describe(e):
    out = e["desc"]
    if e.get("notes"):
        out += " (" + e["notes"] + ")"
    return out


def explain_code(r, kind, code, level=None, where=""):
    """Look a code up, record a row and any issue; return the meaning."""
    found = lookup(kind, code, level)
    if found:
        return describe(found[0][2])
    old = removed(kind, code)
    if old:
        new = old.get("replaced_by")
        r.add(
            "warning",
            f"{kind} code '{code}' {where}was removed or renamed in the workbook"
            + (f": use {new}" if new else ""),
        )
        return "removed: " + old["desc"]
    if level and lookup(kind, code):
        other = lookup(kind, code)[0][1]
        r.add("error", f"'{code}' {where}is a {other} code, not a {level} code")
        return describe(lookup(kind, code)[0][2])
    alt = case_variants(kind, code)
    hint = f" (codes are case-sensitive; the list has {', '.join(alt)})" if alt else ""
    r.add("warning", f"{kind} code '{code}' {where}is not in the workbook lists{hint}")
    return "not in the code lists"


def split_element(r, text, where):
    """'CODE' or 'CODE:INSTANCE' -> (code, instance or None)."""
    if text.count(":") > 1:
        r.add("error", f"{where} '{text}': more than one ':' (reserved delimiter)")
    code, _, inst = text.partition(":")
    if not code:
        r.add("error", f"{where} '{text}': no code before ':'")
    if ":" in text and not inst.strip(":"):
        r.add("error", f"{where} '{text}': ':' with no instance")
    return code, (inst or None)


def parse_levels(r, text, names, kind, where):
    """Split a part at '-' into levels and look each code up."""
    levels = text.split("-") if text else []
    seen = set()
    for i, lv in enumerate(levels):
        if not lv:
            r.add("error", f"{where}: empty element between '-' delimiters")
            continue
        if lv in seen:
            r.add(
                "error",
                f"{where}: element '{lv}' is repeated; elements are unique "
                "within a part (section 4)",
            )
        seen.add(lv)
        code, inst = split_element(r, lv, where)
        if not code:
            continue
        name = names[i] if i < len(names) else f"level {i + 1}"
        level = {
            "primary system": "primary",
            "secondary system": "secondary",
            "tertiary system": "secondary",
        }.get(name)
        meaning = explain_code(r, kind, code, level, where=f"({name}) ")
        label = f"{name} {code}" + (f", instance {inst}" if inst else "")
        r.row(label, lv, meaning)


def analyse(pv):
    r = Result(pv)
    name = pv
    if pv != pv.strip() or not pv:
        r.add("error", "empty name or leading/trailing whitespace")
        return r
    bad = sorted({c for c in pv if not ALLOWED.fullmatch(c)})
    if bad:
        r.add(
            "error",
            "characters not allowed (Table 2, rule 1): "
            + " ".join(repr(c) for c in bad),
        )
    n = len(pv)
    if n > MAX_LENGTH:
        r.add("error", f"{n} characters; the limit is {MAX_LENGTH} (Table 2, rule 3)")
    elif n > WORKBOOK_LENGTH:
        r.add(
            "warning",
            f"{n} characters; the standard allows {MAX_LENGTH}, but the workbook's "
            f"Draft Entry Development sheet says {WORKBOOK_LENGTH} or less",
        )

    virtual = VIRTUAL.match(name)
    if virtual:
        r.row("virtual", virtual.group(0), "simulation prefix (workbook: V, Virtual)")
        name = name[virtual.end() :]

    if name.count("{") > 1 or name.count("}") > 1:
        r.add("error", "more than one '{' or '}' (reserved delimiters)")
        return r
    opens, closes = name.find("{"), name.find("}")
    if (opens < 0) != (closes < 0) or closes < opens:
        r.add("error", "'{' and '}' must both be present, in that order")
        return r

    if opens < 0:
        system, device, signal, braces = name, "", "", False
    else:
        system, device, signal, braces = (
            name[:opens],
            name[opens + 1 : closes],
            name[closes + 1 :],
            True,
        )
    if virtual and not system:
        r.add("error", "a virtual prefix must be followed by a primary system")
    if not system and not braces:
        r.add("error", "no name")
        return r
    if not braces:
        r.add(
            "note",
            "no {device} part; the minimum for a device-less name is "
            "a system (Table 2, rule 5c)",
        )

    parse_levels(
        r,
        system,
        ["primary system", "secondary system", "tertiary system"],
        "system",
        "system part",
    )
    if system.count("-") >= 3:
        r.add(
            "error",
            "more than three system levels; the system part is "
            "Primary-Secondary-Tertiary (Table 2, rule 2)",
        )
    if braces and not system and not device:
        r.add(
            "error",
            "neither a system nor a device: the minimum name is {Dev} "
            "or a primary system (Table 2, rule 5)",
        )
    if system.count("-") >= 2:
        r.add(
            "warning",
            "tertiary system: the workbook lists no tertiary system codes; a "
            "secondary system must be present first (Table 2, rule 5d)",
        )
    parse_levels(
        r,
        device,
        ["device", "sub-device", "sub-sub-device"],
        "device",
        "device part",
    )
    if braces and not device:
        r.row("device", "{}", "empty: the system part describes the source (rule 5c)")

    if signal:
        parse_signal(r, signal)
    elif braces and device:
        r.add("note", "no signal part: this names the device")
    return r


def parse_signal(r, signal):
    if signal.count("-") > 1:
        r.add(
            "error",
            "signal part has more than one '-' (reserved delimiter): "
            "only signal instance-domain may be separated",
        )
    sg, dash, domain = signal.rpartition("-")
    if not dash:
        sg, domain = signal, ""
        r.add(
            "warning",
            "no signal domain; the minimum signal part is the domain "
            "(Table 2, rule 5c)",
        )
    if sg:
        code, inst = split_element(r, sg, "signal part")
        if code:
            meaning = explain_code(r, "signal", code)
            r.row("signal" + (f", instance {inst}" if inst else ""), sg, meaning)
            if inst and lookup("modifier", inst):
                r.row(
                    "instance modifier", inst, describe(lookup("modifier", inst)[0][2])
                )
    if dash:
        if not domain:
            r.add("error", "'-' with no signal domain")
        elif ":" in domain:
            r.add(
                "error",
                f"signal domain '{domain}' has a ':'; a domain has no instance "
                "(Table 2, rule 2)",
            )
        else:
            r.row("domain", "-" + domain, explain_code(r, "domain", domain))


def report(r, strict=False, full=True):
    print(f"{r.pv}  ({len(r.pv)} characters)")
    if full:
        for part, text, meaning in r.rows:
            print(f"  {part:<34} {text:<16} {meaning}")
    for sev in ("error", "warning", "note"):
        for s, t in r.issues:
            if s == sev:
                print(f"  {sev.upper()}: {t}")
    if not r.issues:
        print("  OK: no rule broken, every code is in the workbook lists")


def pvs_from(args):
    names = args.pv or [ln.strip("\n") for ln in sys.stdin if ln.strip()]
    if not names:
        sys.exit("no PV names given")
    return names


def run(args, full):
    status = 0
    for i, pv in enumerate(pvs_from(args)):
        if i:
            print()
        r = analyse(pv)
        report(r, full=full)
        if r.errors() or (args.strict and r.warnings()):
            status = 1
    return status


def cmd_lookup(args):
    code = args.code
    hits = []
    for k, lv, t in tables():
        for c, e in t.items():
            if c == code or c.lower() == code.lower():
                hits.append((k, lv, c, e))
    for k in ("system", "device", "signal", "domain"):
        old = removed(k, code)
        if old:
            hits.append((k, "removed", code, old))
    if not hits:
        print(f"'{code}' is not in the workbook lists")
        return 1
    for k, lv, c, e in hits:
        exact = "" if c == code else "  (different case)"
        extra = (
            f"; replaced by {e['replaced_by']}"
            if lv == "removed" and e.get("replaced_by")
            else ""
        )
        print(f"{c:<10} {lv:<18} {describe(e)}{extra}{exact}")
    return 0


def cmd_search(args):
    words = [w.lower() for w in args.words]
    found = 0
    for k, lv, t in tables():
        for c, e in t.items():
            hay = " ".join(
                [c, e["desc"], e.get("notes", ""), e.get("group", "")]
            ).lower()
            if all(w in hay for w in words):
                print(f"{c:<10} {lv:<18} {describe(e)}")
                found += 1
    if not found:
        print("nothing found")
    return 0 if found else 1


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("decode", "check"):
        s = sub.add_parser(name)
        s.add_argument("pv", nargs="*", help="PV name; quote it, it contains {}")
        s.add_argument("--strict", action="store_true", help="warnings also fail")
    s = sub.add_parser("lookup")
    s.add_argument("code")
    s = sub.add_parser("search")
    s.add_argument("words", nargs="+")
    a = p.parse_args(argv)
    if a.cmd == "lookup":
        return cmd_lookup(a)
    if a.cmd == "search":
        return cmd_search(a)
    return run(a, full=a.cmd == "decode")


if __name__ == "__main__":
    sys.exit(main())
