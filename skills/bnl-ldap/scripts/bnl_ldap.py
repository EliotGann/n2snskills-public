#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only, anonymous lookups in BNL Active Directory over LDAPS only.

Talks to the domain controllers named in the site file on port 636 with certificate checks enforced; never plain LDAP
or StartTLS. Only fixed queries on one person, group or department are possible, every query has size and time limits,
and only the attributes listed in this file are printed. The queries are run by `ldapsearch` (openldap-clients) from a
cleared environment, so no ldaprc, ldap.conf or LDAPTLS_* setting of the caller can weaken the TLS settings.

Site data (domain controllers, search base, OU and group names, attribute names) is not in this script. It comes from
`_site/nsls2.env`, which Ansible deploys beside the skills; this script's path is resolved through symbolic links first.
The file is read as data, never run: every line must be KEY=value with a restricted character set, and every domain
controller must be a host under .bnl.gov. A missing or malformed file stops the script.

Exit status: 0 success, 1 a query or the site data failed, 2 bad usage, 3 an answer is incomplete (a size limit was hit
and the numbers are lower bounds).
"""

from __future__ import annotations

import base64
import binascii
import dataclasses
import datetime as dt
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

PROG = "bnl-ldap"
SKILL_DIR = Path(__file__).resolve().parent.parent
SITE_FILE = SKILL_DIR.parent / "_site" / "nsls2.env"
CODES_FILE = SKILL_DIR / "references" / "department-codes.md"

TIME_LIMIT = 30  # seconds, per query (server side and client side)
COUNT_LIMIT = 100000  # entries per counting query; a hit is reported as a lower bound, never as exact
MAX_BYTES = (
    16 * 1024 * 1024
)  # bytes per LDAP response; a larger response is refused, never parsed as complete
REPORTS_LIMIT = 1500  # direct reports read per query
NESTED_GROUPS = (
    "1.2.840.113556.1.4.1941"  # LDAP_MATCHING_RULE_IN_CHAIN: recursive membership
)

USAGE = """\
Usage: bnl_ldap.py COMMAND [arguments]
  user USERNAME [--ssh-key]       one person by BNL username, with manager, account locked state (per
                                  domain controller), password age and unix attributes
  user --id NUMBER [--ssh-key]    one person by life number / guest number (employeeID)
  reports USERNAME [--limit N]    the people whose manager is USERNAME (direct reports only; default 200,
                                  at most 500)
  group GROUP                     group details (DN, description, created, changed)
  members GROUP [--limit N]       direct members of a group (default 200, at most 1500)
  count GROUP [--nested]          range-proof user count (active, inactive, nested groups)
  in-group USERNAME GROUP         is the user in the group, directly or through nesting
  replication NAME                is the user or group on every domain controller, and when it changed
  dept CODE [--list [N]]          people with a department code: count by type of person;
                                  --list prints up to N (default 50, at most 500)
  code CODE                       the name for a department code

Anonymous, read-only, LDAPS only (the domain controllers in the site file, port 636,
certificate verified).
"""


class Fail(Exception):
    """Stops the command: the message goes to stderr and the script exits with `code`."""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


class BadUsage(Fail):
    """A wrong command line: the message and the usage text go to stderr, exit status 2."""

    def __init__(self, message: str) -> None:
        super().__init__(message, 2)


def warn(message: str) -> None:
    print(f"{PROG}: {message}", file=sys.stderr)


# --- site data ----------------------------------------------------------------------------------------------------
SITE_LINE = re.compile(r"([A-Z][A-Z0-9_]*)=([A-Za-z0-9._:/=,@ -]*)")
NAME_RE = r"[A-Za-z][A-Za-z0-9]{0,63}"


@dataclasses.dataclass
class Site:
    dcs: list[str]
    base: str
    inactive_ou: str
    group_filter: str
    attr_dept: str
    attr_building: str
    attr_ptype: str
    attr_gmail: str
    attr_notes: str
    attr_ssh: str
    local_codes: str = ""


S: Site  # set by load_site(); every command reads the site data from here


def load_site(path: Path | None = None) -> Site:
    path = path or SITE_FILE
    try:
        text = path.read_text()
    except OSError:
        raise Fail(
            f"site file {path} is missing: the site data for this skill is not deployed here. "
            "Ask an administrator; do not guess servers."
        ) from None
    values: dict[str, str] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        match = SITE_LINE.fullmatch(line)
        if not match:
            raise Fail(f"malformed line in {path}; refusing to run.")
        values[match[1]] = match[2]

    def get(key: str, pattern: str, optional: bool = False) -> str:
        if key not in values:
            if optional:
                return ""
            raise Fail(f"{key} is not set in {path}.")
        if not re.fullmatch(pattern, values[key]):
            raise Fail(f"{key} in {path} has an unexpected value; refusing to run.")
        return values[key]

    prefixes = get(
        "LDAP_GROUP_PREFIXES", r"[A-Za-z0-9][A-Za-z0-9-]*( [A-Za-z0-9][A-Za-z0-9-]*)*"
    ).split()
    return Site(
        dcs=get("LDAP_DCS", r"[a-z0-9-]+\.bnl\.gov( [a-z0-9-]+\.bnl\.gov)*").split(),
        base=get("LDAP_BASE", r"DC=[A-Za-z0-9-]+(,DC=[A-Za-z0-9-]+)+"),
        inactive_ou=get("LDAP_INACTIVE_OU", r"OU=[A-Za-z0-9 -]+"),
        group_filter="(|" + "".join(f"(sAMAccountName={p}*)" for p in prefixes) + ")",
        attr_dept=get("LDAP_ATTR_DEPT", NAME_RE),
        attr_building=get("LDAP_ATTR_BUILDING", NAME_RE),
        attr_ptype=get("LDAP_ATTR_PERSON_TYPE", NAME_RE),
        attr_gmail=get("LDAP_ATTR_GUEST_MAIL", NAME_RE),
        attr_notes=get("LDAP_ATTR_NOTES", NAME_RE),
        attr_ssh=get("LDAP_ATTR_SSH_KEY", NAME_RE),
        # CODE=Name pairs separated by commas for department codes that are not on the public BNL list.
        local_codes=get(
            "LDAP_LOCAL_DEPT_CODES",
            r"[A-Z]{2}=[A-Za-z0-9 ._:/@-]+(,[A-Z]{2}=[A-Za-z0-9 ._:/@-]+)*",
            optional=True,
        ),
    )


# --- input checks and filter escaping ---------------------------------------------------------------------------
CHECKS = {
    "user": r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}",
    "group": r"[A-Za-z0-9][A-Za-z0-9._ -]{0,127}",
    "id": r"[A-Za-z0-9]{1,16}",
    "code": r"[A-Za-z]{2}",
    "int": r"[1-9][0-9]{0,4}",
}


def check(kind: str, value: str) -> None:
    if not re.fullmatch(CHECKS[kind], value):
        raise BadUsage(f"invalid {kind}: '{value}'")


def esc(value: str) -> str:
    """Escape a value for use inside an LDAP filter (RFC 4515)."""
    return "".join(
        {"\\": "\\5c", "*": "\\2a", "(": "\\28", ")": "\\29", "\0": "\\00"}.get(c, c)
        for c in value
    )


def flat(value: str) -> str:
    return re.sub(r"[\t\r\n]+", " ", value)


# --- LDAPS query with failover ----------------------------------------------------------------------------------
@dataclasses.dataclass
class Entry:
    dn: str
    items: list[
        tuple[str, str]
    ]  # attribute names as the server wrote them, one pair per value

    def all(self, name: str) -> list[str]:
        return [v for k, v in self.items if k.lower() == name.lower()]

    def first(self, name: str) -> str:
        values = self.all(name)
        return values[0] if values else ""

    def ranged(self, name: str) -> tuple[list[str], bool]:
        """All values of a multi-valued attribute, and whether AD returned it as a partial `name;range=` page."""
        kind = re.compile(re.escape(name) + r"(;range=.*)?", re.IGNORECASE)
        values, partial = [], False
        for k, v in self.items:
            if kind.fullmatch(k):
                values.append(v)
                partial = partial or ";" in k
        return values, partial


@dataclasses.dataclass
class Result:
    entries: list[Entry]
    truncated: bool = (
        False  # a size limit was hit: the entries are a part of the answer
    )


LDIF_LINE = re.compile(r"([A-Za-z0-9][A-Za-z0-9;=-]*)(::?) (.*)")


def parse_ldif(text: str) -> list[Entry]:
    """Entries from ldapsearch -LLL output. Base64 values are decoded to text (binary values keep their bytes through
    surrogateescape, see sid_from_value). Comments and search references are not entries."""
    entries: list[Entry] = []
    dn, items = None, []
    for line in [*text.splitlines(), ""]:
        if not line:
            if dn is not None:
                entries.append(Entry(dn, items))
            dn, items = None, []
            continue
        if line.startswith("#"):
            continue
        match = LDIF_LINE.fullmatch(line)
        if not match:
            continue
        key, colons, value = match.groups()
        if colons == "::":
            try:
                value = base64.b64decode(value, validate=True).decode(
                    "utf-8", "surrogateescape"
                )
            except (binascii.Error, ValueError):
                value = ""
        if key.lower() == "ref":
            continue
        if key.lower() == "dn":
            dn = value
        else:
            items.append((key, value))
    return entries


def run_ldapsearch(
    host: str, size: int, base: str, scope: str, filt: str, attrs: list[str]
) -> tuple[int, str, str, bool]:
    """One ldapsearch run: (exit status, stdout, stderr, response too large). Status 124 means it timed out."""
    tool = shutil.which("ldapsearch")
    if not tool:
        raise Fail("ldapsearch not found (install openldap-clients)")
    # A cleared environment, HOME pointing nowhere and the working directory / mean no ldaprc, ldap.conf override or
    # LDAPTLS_* setting can weaken TLS.
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/nonexistent",
        "LANG": "C",
        "LDAPTLS_REQCERT": "demand",
        "LDAPTLS_PROTOCOL_MIN": "3.3",
    }
    cmd = [
        os.path.abspath(tool), "-x", "-LLL", "-o", "ldif-wrap=no", "-o", "nettimeout=10",
        "-H", f"ldaps://{host}:636", "-l", str(TIME_LIMIT), "-z", str(size), "-E", "pr=500/noprompt",
        "-b", base, "-s", scope, filt, *attrs,
    ]  # fmt: skip
    expired: list[bool] = []
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(  # a fixed argument list, no shell
            cmd,
            cwd="/",
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=err,
        )

        def expire() -> None:
            expired.append(True)
            proc.kill()

        timer = threading.Timer(TIME_LIMIT + 5, expire)
        timer.start()
        try:
            data = proc.stdout.read(MAX_BYTES + 1)
            too_large = len(data) > MAX_BYTES
            if too_large:
                proc.kill()
            proc.wait()
        finally:
            timer.cancel()
            proc.stdout.close()
        err.seek(0)
        stderr = err.read().decode("utf-8", "replace")
    return (
        (124 if expired else proc.returncode),
        data.decode("utf-8", "surrogateescape"),
        stderr,
        too_large,
    )


def ldap(
    size: int, base: str, scope: str, filt: str, attrs: list[str] | tuple[str, ...] = ()
) -> Result:
    """Run a query on the first domain controller that answers. A size-limit hit returns what came back with
    truncated=True, so callers can tell a partial result from an exact one. Any other failure raises Fail."""
    stderr = ""
    for host in S.dcs:
        rc, out, stderr, too_large = run_ldapsearch(
            host, size, base, scope, filt, list(attrs)
        )
        if too_large:
            raise Fail(
                f"response from {host} is larger than {MAX_BYTES} bytes; narrow the query"
            )
        if rc in (0, 4):
            return Result(parse_ldif(out), rc == 4)
        if (
            rc not in (255, 124)
        ):  # 255: cannot connect (includes a TLS or certificate failure); try the next one
            sys.stderr.write(stderr)
            raise Fail(f"query failed on {host} (rc {rc})")
    sys.stderr.write(stderr)
    raise Fail(f"no domain controller answered over LDAPS (tried {' '.join(S.dcs)})")


def sid_from_value(value: str) -> str:
    """objectSid as S-1-5-21-...; empty when absent or not a SID."""
    raw = value.encode("utf-8", "surrogateescape")
    if len(raw) < 8 or len(raw) < 8 + 4 * raw[1]:
        return ""
    authority = int.from_bytes(raw[2:8], "big")
    subs = [
        int.from_bytes(raw[8 + 4 * i : 12 + 4 * i], "little") for i in range(raw[1])
    ]
    return "-".join(["S", str(raw[0]), str(authority), *map(str, subs)])


def object_sid(dn: str) -> str:
    entries = ldap(2, dn, "base", "(objectClass=*)", ["objectSid"]).entries
    return sid_from_value(entries[0].first("objectSid")) if entries else ""


def group_sid(dn: str) -> str:
    entries = ldap(2, dn, "base", "(objectClass=group)", ["objectSid"]).entries
    return sid_from_value(entries[0].first("objectSid")) if entries else ""


def dn_of(kind: str, name: str) -> str:
    """The DN of a user or group, or an empty string."""
    if kind == "user":
        filt = (
            f"(&(objectCategory=person)(objectClass=user)(sAMAccountName={esc(name)}))"
        )
    else:
        filt = f"(&(objectClass=group)(sAMAccountName={esc(name)}))"
    result = ldap(2, S.base, "sub", filt, ["distinguishedName"])
    # A size-limit hit means the answer may be incomplete: report that, never "does not exist".
    if result.truncated:
        raise Fail(
            f"looking up {kind} {name} hit the size limit; the result is incomplete", 3
        )
    return next(
        (
            e.first("distinguishedName")
            for e in result.entries
            if e.first("distinguishedName")
        ),
        "",
    )


def ou_of(dn: str) -> str:
    """The OU part of a DN, without the leading CN and the base suffix."""
    ou = re.sub(r"^CN=(?:[^,\\]|\\.)*,", "", dn)
    suffix = "," + S.base
    return ou.removesuffix(suffix)


def unescape_dn(value: str) -> str:
    """Undo RFC 4514 escaping: a backslash and two hex digits is one byte of a UTF-8 character (`\\C3\\A9` is é, `\\2C`
    is a comma), and a backslash before any other character stands for that character (`\\,`)."""
    raw = value.encode("utf-8", "surrogateescape")
    out, i = bytearray(), 0
    while i < len(raw):
        if raw[i] == 0x5C and i + 1 < len(raw):
            if re.fullmatch(rb"[0-9A-Fa-f]{2}", raw[i + 1 : i + 3]):
                out.append(int(raw[i + 1 : i + 3], 16))
                i += 3
            else:
                out.append(raw[i + 1])
                i += 2
        else:
            out.append(raw[i])
            i += 1
    return out.decode("utf-8", "replace")


def cn_of(dn: str) -> str:
    """The common name of a DN as text. It can hold any character, a newline included: flatten it before printing."""
    match = re.match(r"CN=((?:[^,\\]|\\.)*)", dn)
    return unescape_dn(match[1]) if match else dn


def in_inactive_ou(dn: str) -> bool:
    return (S.inactive_ou + ",").lower() in dn.lower()


def code_name(code: str) -> str:
    """The name of a department code: the public list in references/department-codes.md, then the local codes."""
    code = code.upper()
    try:
        for line in CODES_FILE.read_text().splitlines():
            parts = line.split("|")
            if len(parts) > 2 and parts[1].replace(" ", "") == code:
                return parts[2].strip()
    except OSError:
        pass
    for pair in S.local_codes.split(","):
        key, _, name = pair.partition("=")
        if key == code and name:
            return f"{name} (local)"
    return "not on the BNL list"


# --- time, password and lockout state (used by "user") -------------------------------------------------------------
FILETIME_MAX = 9223372036854775807  # the largest 64-bit value: the "never" marker of accountExpires


def ft_epoch(value: str) -> int | None:
    """An AD time (100 ns steps since 1601-01-01 UTC) as epoch seconds; None unless it is a positive 64-bit number."""
    if re.fullmatch(r"[1-9][0-9]{0,18}", value) and int(value) <= FILETIME_MAX:
        return int(value) // 10_000_000 - 11_644_473_600
    return None


def try_utc(epoch: int) -> str | None:
    """An epoch time as text, or None when it cannot be shown (Python dates end in the year 9999, AD times do not)."""
    try:
        return dt.datetime.fromtimestamp(epoch, dt.UTC).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        )
    except (OverflowError, OSError, ValueError):
        return None


def epoch_utc(epoch: int) -> str:
    return try_utc(epoch) or f"epoch {epoch}"


def fmt_span(seconds: int) -> str:
    if seconds % 3600 == 0:
        return f"{seconds // 3600} h"
    if seconds % 60 == 0:
        return f"{seconds // 60} min"
    return f"{seconds} s"


def lockout_summary(latest: int, computed: str) -> str:
    """The "account locked" answer. `latest` is the newest lockoutTime seen on any controller (0: none). `computed` is
    what the directory itself reports in msDS-User-Account-Control-Computed (bit 16): "locked", "unlocked", or empty
    when not every usable controller returned it. That value already applies the domain policy or any fine-grained
    password policy of the account, so the domain policy is not used to work out whether an old lockout has ended."""
    if computed == "locked":
        if latest > 0:
            return f"yes, since {epoch_utc(latest)} (the directory reports it as locked out)"
        return "yes (the directory reports it as locked out)"
    if computed == "unlocked":
        if latest > 0:
            return f"no (locked out at {epoch_utc(latest)}; the directory reports that lockout as ended)"
        return "no"
    if latest == 0:
        return "no"
    return f"unknown (locked out at {epoch_utc(latest)}; the directory did not report whether it is still in force)"


def lock_policy_text() -> str:
    """The domain default lockout policy, from the domain root of the first controller that returns it."""
    thr = dur = win = ""
    for host in S.dcs:
        rc, out, _err, too_large = run_ldapsearch(
            host, 2, S.base, "base", "(objectClass=*)",
            ["lockoutDuration", "lockoutThreshold", "lockOutObservationWindow"],
        )  # fmt: skip
        if too_large or rc not in (0, 4):
            continue
        entries = parse_ldif(out)
        if entries:
            dur, thr = (
                entries[0].first("lockoutDuration"),
                entries[0].first("lockoutThreshold"),
            )
            win = entries[0].first("lockOutObservationWindow")
        if dur and thr:
            break
    if not (re.fullmatch(r"[0-9]+", thr) and re.fullmatch(r"-?[0-9]+", dur)):
        return "  domain policy:   not readable"
    if int(thr) == 0:
        return "  domain policy:   lockout is off"
    span = f"locks after {thr} failed logins"
    if re.fullmatch(r"-[1-9][0-9]{0,17}", win):
        span += f" within {fmt_span(int(win[1:]) // 10_000_000)}"
    if dur in ("0", "-9223372036854775808"):
        span += "; an administrator must unlock"
    elif re.fullmatch(r"-[1-9][0-9]{0,17}", dur):
        span += f"; unlocks itself after {fmt_span(int(dur[1:]) // 10_000_000)}"
    return f"  domain policy:   {span}"


def lockout_report(user_dn: str) -> tuple[str, str, str]:
    """(summary, per-controller detail lines, problem). `problem` is empty when the answer is complete: every domain
    controller answered with usable lockout data and the state could be worked out. lockoutTime replicates, but
    badPwdCount and badPasswordTime are kept by each controller, so every one is asked. AD leaves these attributes out
    for an account that was never locked or never failed a login on that controller, so a controller that returns none
    of them counts as "no lockout" only if another controller returned at least one (which shows they are readable)."""
    rows = []  # (host, entry or None)
    for host in S.dcs:
        rc, out, _err, too_large = run_ldapsearch(
            host, 2, user_dn, "base", "(objectClass=*)",
            ["lockoutTime", "badPwdCount", "badPasswordTime", "msDS-User-Account-Control-Computed"],
        )  # fmt: skip
        entries = parse_ldif(out) if (rc in (0, 4) and not too_large) else []
        rows.append((host, entries[0] if entries else None))
    fields = [
        "lockoutTime",
        "badPwdCount",
        "badPasswordTime",
        "msDS-User-Account-Control-Computed",
    ]
    proof = any(e is not None and any(e.first(f) for f in fields) for _h, e in rows)

    detail = [lock_policy_text()]
    latest, usable, seen, anylocked = 0, 0, 0, False
    down, bad = [], []
    for host, entry in rows:
        if entry is None:
            detail.append(f"  {host:<15} unreachable or account not returned")
            down.append(host)
            continue
        lock, failed = entry.first("lockoutTime"), entry.first("badPwdCount")
        failed_at, computed = (
            entry.first("badPasswordTime"),
            entry.first("msDS-User-Account-Control-Computed"),
        )
        line = ""
        if lock == "0":
            line = "no lockout recorded"
        elif lock:
            when = ft_epoch(lock)
            if when is not None:
                line = f"lockout at {epoch_utc(when)}"
                latest = max(latest, when)
        elif proof:
            line = "no lockout recorded"
        if not line:
            detail.append(f"  {host:<15} lockout data missing or not readable")
            bad.append(host)
            continue
        usable += 1
        if re.fullmatch(r"[0-9]{1,10}", computed):
            seen += 1
            if int(computed) & 16:
                anylocked = True
                line += ", directory says locked out"
        line += f", failed logins {flat(failed) or 0}"
        last = ft_epoch(failed_at)
        if last is not None:
            line += f" (last {epoch_utc(last)})"
        detail.append(f"  {host:<15} {line}")

    if usable == 0:
        summary = "unknown (no domain controller returned usable lockout data)"
    else:
        summary = lockout_summary(
            latest, "locked" if anylocked else "unlocked" if seen == usable else ""
        )
    problem = ""
    if down:
        problem += f"no answer from: {' '.join(down)}. "
    if bad:
        problem += f"no usable lockout data from: {' '.join(bad)}. "
    if summary.startswith("unknown"):
        problem += 'the lockout state could not be determined (see "account locked"). '
    elif down or bad:
        summary += f" (incomplete: {' '.join(down + bad)} gave no usable answer)"
    return summary, "\n".join(detail), problem


# --- commands -------------------------------------------------------------------------------------------------------
def pop_limit(
    args: list[str], default: int, maximum: int, what: str
) -> tuple[list[str], int]:
    """Remove `--limit N` from args; return the other arguments and the limit."""
    rest, limit, i = [], default, 0
    while i < len(args):
        if args[i] == "--limit":
            value = args[i + 1] if i + 1 < len(args) else ""
            check("int", value)
            limit, i = int(value), i + 2
        else:
            rest.append(args[i])
            i += 1
    if limit > maximum:
        raise BadUsage(f"--limit is at most {maximum}{what}")
    return rest, limit


def person_text(dn: str) -> str:
    """A person as "Name (username)": one base-scope read of the entry; the CN if that fails."""
    try:
        entries = ldap(
            2, dn, "base", "(objectClass=*)", ["sAMAccountName", "displayName"]
        ).entries
    except Fail:
        entries = []
    if entries and entries[0].first("sAMAccountName"):
        name = entries[0].first("displayName") or cn_of(dn)  # flattened below
        return f"{flat(name)} ({flat(entries[0].first('sAMAccountName'))})"
    return flat(cn_of(dn))


def manager_text(manager_dn: str) -> str:
    return person_text(manager_dn) if manager_dn else "(none recorded)"


def cmd_user(args: list[str]) -> int:
    by, val, ssh, i = "", "", False, 0
    while i < len(args):
        arg = args[i]
        if arg == "--id":
            if i + 1 >= len(args):
                raise BadUsage("--id needs a number")
            by, val, i = "id", args[i + 1], i + 2
        elif arg == "--ssh-key":
            ssh, i = True, i + 1
        elif arg.startswith("-"):
            raise BadUsage(f"unknown option {arg}")
        else:
            if val:
                raise BadUsage("one user at a time")
            by, val, i = "user", arg, i + 1
    if not val:
        raise BadUsage("user needs a USERNAME or --id NUMBER")
    check(by, val)
    key = "employeeID" if by == "id" else "sAMAccountName"
    filt = f"(&(objectCategory=person)(objectClass=user)({key}={esc(val)}))"
    attrs = [
        "distinguishedName", "sAMAccountName", "displayName", "employeeID", "mail", S.attr_gmail, S.attr_dept,
        "description", "department", S.attr_building, S.attr_ptype, S.attr_notes, "userAccountControl",
        "whenCreated", "pwdLastSet", "accountExpires", "uidNumber", "gidNumber", "unixHomeDirectory", "loginShell",
        "manager",
    ]  # fmt: skip
    if ssh:
        attrs.append(S.attr_ssh)
    # One life/guest number can belong to several accounts (personal, -Admin, beamline/service).
    result = ldap(50 if by == "id" else 5, S.base, "sub", filt, attrs)
    entries = result.entries
    if not entries:
        if result.truncated:
            warn(
                "size limit reached before any account was returned; the lookup is incomplete"
            )
            return 3
        print(f"No user found for {'username' if by == 'user' else 'id'} '{val}'.")
        return 0
    # A truncated response always takes the list path, even with one account, so the "at least" warning and exit
    # status 3 are never lost.
    if len(entries) > 1 or result.truncated:
        bound = "at least " if result.truncated else ""
        print(f"{bound}{len(entries)} {'account' if len(entries) == 1 else 'accounts'} with life/guest number {val}"
              " (personal, admin and sponsored service accounts);")  # fmt: skip
        print("run 'bnl_ldap.py user USERNAME' for details of one.")
        print()
        for e in entries:
            ptype = flat(e.first(S.attr_ptype)) or "-"
            dn = flat(e.first("distinguishedName") or e.dn)
            print(
                f"{flat(e.first('sAMAccountName')):<16} {flat(e.first('displayName')):<32} {ptype:<16} {ou_of(dn)}"
            )
        if result.truncated:
            warn("size limit reached; the account list is incomplete")
            return 3
        return 0

    entry = entries[0]
    user_dn = entry.first("distinguishedName") or entry.dn
    if not user_dn:
        raise Fail(f"could not read the distinguishedName of '{val}'")
    # Groups come from a filtered search on the group side (member=<user DN>), not from the user's memberOf: AD
    # range-limits a multi-valued attribute above 1500 values (memberOf;range=0-1499), which would silently hide
    # groups. Filters are evaluated on the DC, so no such limit applies.
    rc, gnote = 0, ""
    groups = ldap(
        500,
        S.base,
        "sub",
        f"(&(objectClass=group)(member={esc(user_dn)}){S.group_filter})",
        ["sAMAccountName"],
    )
    site_groups = sorted(
        {
            flat(e.first("sAMAccountName"))
            for e in groups.entries
            if e.first("sAMAccountName")
        }
    )
    if groups.truncated:
        gnote, rc = "(incomplete: size limit reached)", 3
        warn("size limit reached; the groups list is incomplete")

    pwd_set, pwd_exp, uac = (
        entry.first("pwdLastSet"),
        entry.first("accountExpires"),
        entry.first("userAccountControl"),
    )
    if not pwd_set:
        pwd_line = "unknown (not returned)"
    elif pwd_set == "0":
        pwd_line = "must be changed at the next login"
    else:
        when = ft_epoch(pwd_set)
        pwd_line = epoch_utc(when) if when is not None else "unknown"
    if not pwd_exp:
        exp_line = "unknown (not returned)"
    elif pwd_exp in (
        "0",
        "9223372036854775807",
    ):  # 0 and the largest 64-bit value both mean never
        exp_line = "never"
    else:
        when = ft_epoch(pwd_exp)
        shown = try_utc(when) if when is not None else None
        exp_line = shown or f"unknown (value {flat(pwd_exp)})"

    locked, lock_detail, lock_problem = lockout_report(user_dn)
    if lock_problem:
        warn(f"the lockout check is incomplete or unknown: {lock_problem.strip()}")
        if rc == 0:
            rc = 1

    code = flat(entry.first(S.attr_dept) or entry.first("description"))
    disabled = "unknown (userAccountControl not returned)" if not re.fullmatch(r"[0-9]+", uac) else (
        "yes" if (int(uac) // 2) % 2 else "no"
    )  # fmt: skip
    out = [
        f"name:              {flat(entry.first('displayName'))}",
        f"username:          {flat(entry.first('sAMAccountName'))}",
        f"life/guest number: {flat(entry.first('employeeID'))}",
        f"email:             {flat(entry.first('mail'))}",
    ]
    if entry.first(S.attr_gmail):
        out.append(f"guest email:       {flat(entry.first(S.attr_gmail))}")
    out += [
        f"department code:   {code} ({code_name(code) if code else ''})",
        f"department:        {flat(entry.first('department'))}",
        f"building:          {flat(entry.first(S.attr_building))}",
        f"type of person:    {flat(entry.first(S.attr_ptype))}",
        f"manager:           {manager_text(entry.first('manager'))}",
        f"account disabled:  {disabled}",
        f"account locked:    {locked}",
        f"OU:                {ou_of(user_dn)}",
        f"created:           {flat(entry.first('whenCreated'))}",
        f"password set:      {pwd_line}",
        f"account expires:   {exp_line}",
        f"lockout details:\n{lock_detail}",
    ]
    unix = {
        k: flat(entry.first(k))
        for k in ("uidNumber", "gidNumber", "unixHomeDirectory", "loginShell")
    }
    if not any(unix.values()):
        out.append("unix attributes:   none set")
    else:
        out += [
            f"unix uid/gid:      {unix['uidNumber'] or '-'} / {unix['gidNumber'] or '-'}",
            f"unix home:         {unix['unixHomeDirectory'] or '-'}",
            f"login shell:       {unix['loginShell'] or '-'}",
        ]
    notes = entry.first(S.attr_notes)
    if notes:
        out.append(
            "account office notes: "
            + notes.replace("\r", "").replace("\n", "\n                      ")
        )
    group_line = "groups:           " + "".join(f" {g}" for g in site_groups)
    if gnote:
        group_line += f" {gnote}"
    elif not site_groups:
        group_line += " (none)"
    out.append(group_line)
    if ssh:
        out.append(f"ssh public key:    {flat(entry.first(S.attr_ssh)) or '(none)'}")
    print("\n".join(out))
    print()
    return rc


def cmd_reports(args: list[str]) -> int:
    args, limit = pop_limit(args, 200, 500, "")
    if len(args) != 1 or args[0].startswith("-"):
        raise BadUsage(
            "reports needs one USERNAME"
            if not args
            else f"unexpected argument {args[-1]}"
        )
    check("user", args[0])
    dn = dn_of("user", args[0])
    if not dn:
        print(f"User '{args[0]}' does not exist.")
        return 0
    filt = f"(&(objectCategory=person)(objectClass=user)(manager={esc(dn)}))"
    result = ldap(
        REPORTS_LIMIT,
        S.base,
        "sub",
        filt,
        ["sAMAccountName", "displayName", "mail", S.attr_ptype, "distinguishedName"],
    )
    bound = "at least " if result.truncated else ""
    rows = sorted(
        (
            (flat(e.first("sAMAccountName")), flat(e.first("displayName")), flat(e.first("mail")),
             flat(e.first(S.attr_ptype)) or "-", ou_of(flat(e.first("distinguishedName") or e.dn)))
            for e in result.entries
        ),
        key=lambda row: row[0].lower(),
    )  # fmt: skip
    inactive = sum(
        1
        for e in result.entries
        if in_inactive_ou(e.first("distinguishedName") or e.dn)
    )
    print(
        f"direct reports of {person_text(dn)}: {bound}{len(rows)} ({bound}{inactive} in {S.inactive_ou})"
    )
    for row in rows[:limit]:
        print("\t".join(row))
    if not rows and not result.truncated:
        print(f"No one in the directory has {args[0]} as manager.")
    if len(rows) > limit:
        warn(f"showing {limit} of {len(rows)}; raise --limit (max 500)")
    warn(
        "direct reports only, as the directory's manager field records them; it can lag a reorganisation"
    )
    if result.truncated:
        warn(
            "a size limit was reached; the list and counts marked 'at least' are lower bounds"
            + (
                "; no account was returned, so this does not show that nobody reports to them"
                if not rows
                else ""
            )
        )
        return 3
    return 0


def cmd_group(args: list[str]) -> int:
    if len(args) != 1:
        raise BadUsage("group needs one GROUP")
    check("group", args[0])
    attrs = [
        "distinguishedName",
        "description",
        "whenCreated",
        "whenChanged",
        "managedBy",
        "groupType",
    ]
    entries = ldap(
        2,
        S.base,
        "sub",
        f"(&(objectClass=group)(sAMAccountName={esc(args[0])}))",
        attrs,
    ).entries
    if not entries:
        print(f"Group '{args[0]}' does not exist.")
        return 0
    for name, value in entries[0].items:
        print(f"{name + ':':<18} {flat(value)}")
    return 0


def cmd_members(args: list[str]) -> int:
    args, limit = pop_limit(args, 200, 1500, " (use count for big groups)")
    if len(args) != 1 or args[0].startswith("-"):
        raise BadUsage(
            "members needs a GROUP" if not args else f"unknown option {args[0]}"
        )
    group = args[0]
    check("group", group)
    entries = ldap(
        2,
        S.base,
        "sub",
        f"(&(objectClass=group)(sAMAccountName={esc(group)}))",
        ["member"],
    ).entries
    if not entries:
        print(f"Group '{group}' does not exist.")
        return 0
    members, partial = entries[0].ranged("member")
    if partial:
        warn(f"'{group}' has more than 1500 members; AD returned only a partial page.")
        warn(f"use 'bnl_ldap.py count {group}' for an exact count.")
    rows = sorted((flat(cn_of(dn)), ou_of(flat(dn))) for dn in members)
    for cn, ou in rows[:limit]:
        print(f"{cn}\t{ou}")
    warn(
        "members lists the member attribute only; it does not include users whose primary group this is (see count)"
    )
    if len(members) > limit:
        warn(
            f"showing {limit} of {len(members)}; raise --limit (max 1500) or use count"
        )
    return 0


PERSON = "(objectCategory=person)(objectClass=user)"


def cmd_count(args: list[str]) -> int:
    group, nested = "", False
    for arg in args:
        if arg == "--nested":
            nested = True
        elif arg.startswith("-"):
            raise BadUsage(f"unknown option {arg}")
        else:
            group = arg
    if not group:
        raise BadUsage("count needs a GROUP")
    check("group", group)
    dn = dn_of("group", group)
    if not dn:
        print(f"Group '{group}' does not exist.")
        return 0
    esc_dn = esc(dn)
    sid = group_sid(dn)
    # An empty SID means objectSid was not readable, not that the group is non-domain.
    if not sid:
        raise Fail(
            f"could not read the objectSid of '{group}'; cannot count primary-group members"
        )
    domain = object_sid(S.base)
    if not domain:
        raise Fail("could not read the domain SID")
    rid = (
        sid.rsplit("-", 1)[1] if sid.startswith(domain + "-") else ""
    )  # empty for Builtin and foreign groups
    partial = False

    # Direct members via memberOf (no 1500-value limit), plus users whose primary group this is (AD leaves the
    # primary group out of memberOf).
    direct = ldap(
        COUNT_LIMIT, S.base, "sub", f"(&{PERSON}(memberOf={esc_dn}))", ["1.1"]
    )
    partial |= direct.truncated
    primary = Result([])
    if rid:
        primary = ldap(
            COUNT_LIMIT, S.base, "sub", f"(&{PERSON}(primaryGroupID={rid}))", ["1.1"]
        )
        partial |= primary.truncated
    all_dns = {e.dn for e in direct.entries} | {e.dn for e in primary.entries}
    total = len(all_dns)
    inactive = sum(1 for d in all_dns if in_inactive_ou(d))
    subgroups = ldap(
        COUNT_LIMIT,
        S.base,
        "sub",
        f"(&(objectClass=group)(memberOf={esc_dn}))",
        ["1.1"],
    )
    partial |= subgroups.truncated

    bound = "at least " if partial else ""
    print(f"group:                    {group}")
    print(f"user members:             {bound}{total}")
    print(f"  via member/memberOf:    {bound}{len(direct.entries)}")
    if rid:
        print(f"  primary group (RID {rid}): {bound}{len(primary.entries)}")
    else:
        print(
            "  primary group:          n/a (not a domain group, so it cannot be a primary group)"
        )
    print(f"  in {S.inactive_ou}:         {bound}{inactive}")
    print(f"  elsewhere (active OUs): {bound}{total - inactive}")
    print(f"nested groups:            {bound}{len(subgroups.entries)}")
    if nested:
        # Users reached through nested groups (recursive memberOf), plus users whose primary group is the group itself
        # or any group nested inside it.
        recursive = ldap(
            COUNT_LIMIT,
            S.base,
            "sub",
            f"(&{PERSON}(memberOf:{NESTED_GROUPS}:={esc_dn}))",
            ["1.1"],
        )
        inner = ldap(
            COUNT_LIMIT,
            S.base,
            "sub",
            f"(&(objectClass=group)(memberOf:{NESTED_GROUPS}:={esc_dn}))",
            ["objectSid"],
        )
        partial |= recursive.truncated or inner.truncated
        sids = [sid_from_value(e.first("objectSid")) for e in inner.entries]
        if not all(sids):
            raise Fail(
                f"could not read the objectSid of {sids.count('')} nested group(s); cannot count primary-group members"
            )
        rids = [s.rsplit("-", 1)[1] for s in sids if s.startswith(domain + "-")]
        if rid:
            rids.append(rid)
        everyone = {e.dn for e in recursive.entries}
        for i in range(0, len(rids), 50):
            chunk = "".join(f"(primaryGroupID={r})" for r in rids[i : i + 50])
            part = ldap(COUNT_LIMIT, S.base, "sub", f"(&{PERSON}(|{chunk}))", ["1.1"])
            partial |= part.truncated
            everyone |= {e.dn for e in part.entries}
        print(
            f"users incl. nested:       {'at least ' if partial else ''}{len(everyone)}"
        )
    if partial:
        warn("a size limit was reached; totals marked 'at least' are lower bounds")
        return 3
    return 0


def cmd_ingroup(args: list[str]) -> int:
    if len(args) != 2:
        raise BadUsage("in-group needs USERNAME GROUP")
    user, group = args
    check("user", user)
    check("group", group)
    group_dn = dn_of("group", group)
    if not group_dn:
        print(f"Group '{group}' does not exist.")
        return 0
    user_dn = dn_of("user", user)
    if not user_dn:
        print(f"User '{user}' does not exist.")
        return 0
    esc_dn = esc(group_dn)
    person = f"{PERSON}(sAMAccountName={esc(user)})"

    if ldap(2, S.base, "sub", f"(&{person}(memberOf={esc_dn}))", ["1.1"]).entries:
        print(f"yes: {user} is a direct member of {group}")
        return 0

    # Primary group: not listed in memberOf, and recursive memberOf does not follow it either. primaryGroupID is a RID
    # in the user's own domain, so build the primary group's SID from the user's objectSid (not from the target group,
    # which may be Builtin, e.g. S-1-5-32-545).
    target_sid, user_sid = group_sid(group_dn), object_sid(user_dn)
    entries = ldap(2, user_dn, "base", "(objectClass=user)", ["primaryGroupID"]).entries
    primary_id = entries[0].first("primaryGroupID") if entries else ""
    # Missing attributes mean they could not be read; answering "no" would be a guess.
    if not target_sid:
        raise Fail(
            f"could not read the objectSid of group '{group}'; cannot check primary-group membership"
        )
    if not user_sid:
        raise Fail(
            f"could not read the objectSid of '{user}'; cannot check primary-group membership"
        )
    if not re.fullmatch(r"[0-9]+", primary_id):
        raise Fail(
            f"could not read a numeric primaryGroupID for '{user}'; cannot check primary-group membership"
        )
    primary_sid = f"{user_sid.rsplit('-', 1)[0]}-{primary_id}"
    if target_sid == primary_sid:
        print(f"yes: {group} is the primary group of {user}")
        return 0

    if ldap(
        2, S.base, "sub", f"(&{person}(memberOf:{NESTED_GROUPS}:={esc_dn}))", ["1.1"]
    ).entries:
        print(f"yes: {user} is a member of {group} through a nested group")
        return 0

    # The user's primary group may itself be nested (at any depth) inside the target group.
    nested_primary = f"(&(objectClass=group)(objectSid={primary_sid})(memberOf:{NESTED_GROUPS}:={esc_dn}))"
    if ldap(2, S.base, "sub", nested_primary, ["1.1"]).entries:
        print(f"yes: {user}'s primary group is nested inside {group}")
        return 0
    print(f"no: {user} is not a member of {group}")
    return 0


def cmd_replication(args: list[str]) -> int:
    if len(args) != 1:
        raise BadUsage("replication needs one NAME")
    check("group", args[0])
    filt = f"(&(|(objectClass=group)(&{PERSON}))(sAMAccountName={esc(args[0])}))"
    failed = False
    for host in S.dcs:
        # Check every controller, but remember any failure so the exit status shows the check was incomplete. Status
        # 4 (size limit, two objects with this name) still returns results.
        rc, out, _err, too_large = run_ldapsearch(
            host, 2, S.base, "sub", filt, ["distinguishedName", "whenChanged"]
        )
        if too_large or rc not in (0, 4):
            print(f"{host:<13} ERROR (no LDAPS answer, rc {rc})")
            failed = True
            continue
        entries = parse_ldif(out)
        if not entries:
            print(f"{host:<13} NOT FOUND")
        else:
            last = entries[-1]
            print(
                f"{host:<13} changed {flat(last.first('whenChanged'))}  {flat(last.first('distinguishedName'))}"
            )
    if failed:
        warn(
            "replication check incomplete: at least one domain controller did not answer"
        )
        return 1
    return 0


def cmd_dept(args: list[str]) -> int:
    code, listing, count, i = "", False, 50, 0
    while i < len(args):
        arg = args[i]
        if arg == "--list":
            listing, i = True, i + 1
            if i < len(args) and re.fullmatch(r"[0-9]+", args[i]):
                check("int", args[i])
                count, i = int(args[i]), i + 1
        elif arg.startswith("-"):
            raise BadUsage(f"unknown option {arg}")
        else:
            code, i = arg, i + 1
    if not code:
        raise BadUsage("dept needs a CODE")
    check("code", code)
    code = code.upper()
    if count > 500:
        raise BadUsage("--list is at most 500")
    filt = f"(&{PERSON}(|({S.attr_dept}={code})(description={code})))"
    result = ldap(
        COUNT_LIMIT,
        S.base,
        "sub",
        filt,
        ["sAMAccountName", "displayName", S.attr_ptype, "distinguishedName"],
    )
    bound = "at least " if result.truncated else ""
    people = [e for e in result.entries if e.first("sAMAccountName")]
    types: dict[str, int] = {}
    for e in people:
        kind = flat(e.first(S.attr_ptype)) or "(none)"
        types[kind] = types.get(kind, 0) + 1
    inactive = sum(
        1 for e in people if in_inactive_ou(e.first("distinguishedName") or e.dn)
    )
    print(f"department code: {code} ({code_name(code)})")
    print(
        f"accounts:        {bound}{len(people)} ({bound}{inactive} in {S.inactive_ou})"
    )
    for kind in sorted(types):
        print(f"  {kind + ':':<22} {bound}{types[kind]}")
    if listing:
        print()
        rows = sorted(
            (
                flat(e.first("sAMAccountName")),
                flat(e.first("displayName")),
                flat(e.first(S.attr_ptype)),
            )
            for e in people
        )
        for row in rows[:count]:
            print("\t".join(row))
    if result.truncated:
        warn("a size limit was reached; counts marked 'at least' are lower bounds")
        return 3
    return 0


def cmd_code(args: list[str]) -> int:
    if len(args) != 1:
        raise BadUsage("code needs one CODE")
    check("code", args[0])
    print(f"{args[0].upper()}: {code_name(args[0])}")
    return 0


COMMANDS = {
    "user": cmd_user,
    "reports": cmd_reports,
    "group": cmd_group,
    "members": cmd_members,
    "count": cmd_count,
    "in-group": cmd_ingroup,
    "replication": cmd_replication,
    "dept": cmd_dept,
    "code": cmd_code,
}


def main(argv: list[str] | None = None) -> int:
    global S
    argv = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if not argv:
        sys.stderr.write(USAGE)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd in ("-h", "--help", "help"):
        sys.stdout.write(USAGE)
        return 0
    try:
        if cmd not in COMMANDS:
            raise BadUsage(f"unknown command '{cmd}'")
        S = load_site()
        return COMMANDS[cmd](args) or 0
    except BadUsage as exc:
        warn(str(exc))
        sys.stderr.write(USAGE)
        return exc.code
    except Fail as exc:
        warn(str(exc))
        return exc.code
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
