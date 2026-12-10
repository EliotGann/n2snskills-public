"""Tests for bnl-ldap against a small in-memory directory. No network, no real directory, no real people.

The commands run for real; only the single function that starts ldapsearch is replaced by a fake that evaluates the
LDAP filters the script builds. Standard library only, so pre-commit runs them with:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import os
import re
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SKILL = Path(__file__).resolve().parent.parent / "skills" / "bnl-ldap"
_spec = importlib.util.spec_from_file_location(
    "bnl_ldap", _SKILL / "scripts" / "bnl_ldap.py"
)
bl = importlib.util.module_from_spec(_spec)
sys.modules["bnl_ldap"] = bl
_spec.loader.exec_module(bl)

BASE = "DC=bnl,DC=gov"
USERS = "OU=Users,OU=People," + BASE
INACTIVE = "OU=Disabled,OU=People," + BASE
GROUPS = "OU=Groups,OU=Apps," + BASE
DCS = ["exampledc1.bnl.gov", "exampledc2.bnl.gov", "exampledc3.bnl.gov"]
CHAIN = "1.2.840.113556.1.4.1941"
SITE_ENV = """\
# test site data
LDAP_DCS=exampledc1.bnl.gov exampledc2.bnl.gov exampledc3.bnl.gov
LDAP_BASE=DC=bnl,DC=gov
LDAP_INACTIVE_OU=OU=Disabled
LDAP_GROUP_PREFIXES=n2sn- acc-
LDAP_ATTR_DEPT=extensionAttribute3
LDAP_ATTR_BUILDING=extensionAttribute4
LDAP_ATTR_PERSON_TYPE=extensionAttribute5
LDAP_ATTR_GUEST_MAIL=extensionAttribute6
LDAP_ATTR_NOTES=extensionAttribute7
LDAP_ATTR_SSH_KEY=extensionAttribute8
LDAP_LOCAL_DEPT_CODES=LT=Example Users
"""


def sid_bytes(sid: str) -> bytes:
    parts = sid.split("-")
    subs = [int(p) for p in parts[3:]]
    out = bytes([int(parts[1]), len(subs)]) + int(parts[2]).to_bytes(6, "big")
    return out + b"".join(s.to_bytes(4, "little") for s in subs)


def filetime(epoch: int) -> str:
    return str((epoch + 11_644_473_600) * 10_000_000)


def ldif(entries: list[tuple[str, list[tuple[str, object]]]]) -> str:
    blocks = []
    for dn, attrs in entries:
        lines = [f"dn: {dn}"]
        for name, value in attrs:
            if isinstance(value, str) and "\n" in value:
                value = value.encode()
            if isinstance(value, bytes):
                lines.append(f"{name}:: {base64.b64encode(value).decode()}")
            else:
                lines.append(f"{name}: {value}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


class FakeDirectory:
    """Entries by DN, and an ldapsearch stand-in that evaluates the filters the script builds."""

    def __init__(self) -> None:
        self.entries: dict[str, dict[str, list[object]]] = {}
        self.down: set[str] = set()
        self.per_host: dict[tuple[str, str], dict[str, list[object]]] = {}
        self.max_results: int | None = None
        self.calls: list[tuple[str, int, str, str, str, list[str]]] = []

    def add(self, dn: str, **attrs: object) -> str:
        self.entries[dn] = {
            k: v if isinstance(v, list) else [v] for k, v in attrs.items()
        }
        return dn

    def values(self, dn: str, attr: str) -> list[object]:
        low = attr.lower()
        if low == "memberof":
            return [g for g, a in self.entries.items() if dn in a.get("member", [])]
        return next((v for k, v in self.entries[dn].items() if k.lower() == low), [])

    def closure(self, dn: str) -> set[str]:
        seen, todo = set(), [dn]
        while todo:
            for g in self.values(todo.pop(), "memberOf"):
                if g not in seen:
                    seen.add(g)
                    todo.append(g)
        return seen

    # -- filters
    @staticmethod
    def parse(text: str):
        pos = 0

        def node():
            nonlocal pos
            assert text[pos] == "(", text
            pos += 1
            if text[pos] in "&|!":
                op, kids = text[pos], []
                pos += 1
                while text[pos] == "(":
                    kids.append(node())
                assert text[pos] == ")"
                pos += 1
                return (op, kids)
            end = text.index(")", pos)
            item, pos = text[pos:end], end + 1
            return ("=", item)

        tree = node()
        assert pos == len(text), text
        return tree

    def match(self, dn: str, tree) -> bool:
        op, arg = tree
        if op == "&":
            return all(self.match(dn, k) for k in arg)
        if op == "|":
            return any(self.match(dn, k) for k in arg)
        if op == "!":
            return not self.match(dn, arg[0])
        left, _, right = arg.partition("=")
        right = re.sub(r"\\([0-9a-fA-F]{2})", lambda m: chr(int(m[1], 16)), right)
        if left.endswith(f":{CHAIN}:"):
            return (
                right in self.closure(dn) and left.split(":")[0].lower() == "memberof"
            )
        wanted = right.lower()
        for value in self.values(dn, left):
            if isinstance(value, bytes):
                value = bl.sid_from_value(value.decode("utf-8", "surrogateescape"))
            value = str(value).lower()
            if (
                wanted.endswith("*") and value.startswith(wanted[:-1])
            ) or value == wanted:
                return True
        return False

    # -- the ldapsearch stand-in
    def run(
        self, host: str, size: int, base: str, scope: str, filt: str, attrs: list[str]
    ):
        self.calls.append((host, size, base, scope, filt, attrs))
        if host in self.down:
            return 255, "", "Can't contact LDAP server", False
        tree = self.parse(filt)
        pool = [
            dn
            for dn in self.entries
            if (
                dn.lower() == base.lower()
                if scope == "base"
                else dn.lower().endswith(base.lower())
            )
        ]
        hits = [dn for dn in pool if self.match(dn, tree)]
        limit = min(size, self.max_results or size)
        out = []
        for dn in hits[:limit]:
            attrs_here = {**self.entries[dn], **self.per_host.get((host, dn), {})}
            lines = []
            for name, values in attrs_here.items():
                # AD returns a long attribute as "member;range=0-1499" when "member" is asked for
                if (
                    attrs
                    and attrs != ["1.1"]
                    and name.lower().split(";")[0] not in [a.lower() for a in attrs]
                ):
                    continue
                lines += [(name, v) for v in values]
            out.append((dn, lines))
        return (4 if len(hits) > limit else 0), ldif(out), "", False


def make_directory() -> FakeDirectory:
    d = FakeDirectory()
    d.add(BASE, objectClass=["top", "domain"], objectSid=sid_bytes("S-1-5-21-1-2-3"), lockoutThreshold="5",
          lockoutDuration="-9000000000", lockOutObservationWindow="-9000000000")  # fmt: skip
    alice = "CN=Example\\, Alice," + USERS
    bob = "CN=Example\\, Bob," + USERS
    carol = "CN=Example\\, Carol," + INACTIVE
    dan = "CN=Example\\, Dan," + USERS
    common = {
        "objectCategory": "person",
        "objectClass": ["top", "user"],
        "primaryGroupID": "513",
    }
    d.add(alice, sAMAccountName="alice", displayName="Example, Alice", employeeID="100001", mail="alice@bnl.gov",
          extensionAttribute3="PS", description="PS", department="Example Department", extensionAttribute4="0744",
          extensionAttribute5="Employee", userAccountControl="512", whenCreated="20200101000000.0Z",
          pwdLastSet=filetime(1_700_000_000), accountExpires="9223372036854775807", uidNumber="1001", gidNumber="1001",
          objectSid=sid_bytes("S-1-5-21-1-2-3-2001"),
          unixHomeDirectory="/home/alice", loginShell="/bin/bash", distinguishedName=alice, **common)  # fmt: skip
    d.add(bob, sAMAccountName="bob", displayName="Example, Bob", employeeID="100002", mail="bob@bnl.gov",
          extensionAttribute3="PS", extensionAttribute4="0744", extensionAttribute5="Employee",
          userAccountControl="514", manager=alice, distinguishedName=bob, objectSid=sid_bytes("S-1-5-21-1-2-3-2002"),
          **common)  # fmt: skip
    d.add(carol, sAMAccountName="carol", displayName="Example, Carol", employeeID="100003", mail="carol@bnl.gov",
          extensionAttribute3="LT", extensionAttribute5="Other Guest", manager=alice, distinguishedName=carol,
          objectSid=sid_bytes("S-1-5-21-1-2-3-2003"), **common)  # fmt: skip
    d.add(dan, sAMAccountName="dan", displayName="Example, Dan", employeeID="100001", mail="dan@bnl.gov",
          extensionAttribute3="PS", extensionAttribute5="Employee", manager=alice, primaryGroupID="1105",
          objectCategory="person", objectClass=["top", "user"], distinguishedName=dan,
          objectSid=sid_bytes("S-1-5-21-1-2-3-2004"))  # fmt: skip
    team, sub, other = (
        f"CN=n2sn-team,{GROUPS}",
        f"CN=n2sn-sub,{GROUPS}",
        f"CN=other-group,{GROUPS}",
    )
    primary, extra = f"CN=n2sn-primary,{GROUPS}", f"CN=n2sn-extra,{GROUPS}"
    d.add(extra, sAMAccountName="n2sn-extra", objectClass=["top", "group"],
          objectSid=sid_bytes("S-1-5-21-1-2-3-1104"), member=[alice], distinguishedName=extra)  # fmt: skip
    d.add(team, sAMAccountName="n2sn-team", objectClass=["top", "group"], objectSid=sid_bytes("S-1-5-21-1-2-3-1101"),
          member=[alice, bob, sub], description="Team group", whenCreated="20210101000000.0Z",
          whenChanged="20260101000000.0Z", groupType="-2147483646", distinguishedName=team)  # fmt: skip
    d.add(sub, sAMAccountName="n2sn-sub", objectClass=["top", "group"], objectSid=sid_bytes("S-1-5-21-1-2-3-1102"),
          member=[carol], distinguishedName=sub)  # fmt: skip
    d.add(other, sAMAccountName="other-group", objectClass=["top", "group"],
          objectSid=sid_bytes("S-1-5-21-1-2-3-1103"), member=[alice], distinguishedName=other)  # fmt: skip
    d.add(primary, sAMAccountName="n2sn-primary", objectClass=["top", "group"],
          objectSid=sid_bytes("S-1-5-21-1-2-3-1105"), member=[], distinguishedName=primary)  # fmt: skip
    d.add(f"CN=Domain Users,CN=Users,{BASE}", sAMAccountName="Domain Users", objectClass=["top", "group"],
          objectSid=sid_bytes("S-1-5-21-1-2-3-513"))  # fmt: skip
    return d


class DirectoryCase(unittest.TestCase):
    """Runs commands through bl.main() against a FakeDirectory and captures what they print."""

    def setUp(self) -> None:
        self.dir = make_directory()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.site = Path(tmp.name) / "nsls2.env"
        self.site.write_text(SITE_ENV)
        clean = {
            "lockoutTime": ["0"],
            "badPwdCount": ["0"],
            "msDS-User-Account-Control-Computed": ["0"],
        }
        for (
            dn,
            attrs,
        ) in (
            self.dir.entries.items()
        ):  # every account has lockout data on every controller
            if "person" in attrs.get("objectCategory", []):
                for host in DCS:
                    self.dir.per_host[(host, dn)] = dict(clean)
        for patcher in (
            mock.patch.object(bl, "SITE_FILE", self.site),
            mock.patch.object(bl, "run_ldapsearch", self.dir.run),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_cmd(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = bl.main(list(args))
        return rc, out.getvalue(), err.getvalue()


class ParseTests(unittest.TestCase):
    def test_values_comments_references_and_base64(self) -> None:
        text = (
            "# refldaps://other.example/DC=x\n\n"
            "dn: CN=A,DC=x\nmail: a@x\nmember: m1\nmember: m2\nref: ldap://elsewhere/DC=x\n"
            f"displayName:: {base64.b64encode('Zoë'.encode()).decode()}\n\n"
            "mail: no-dn-so-not-an-entry\n"
        )
        entries = bl.parse_ldif(text)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].dn, "CN=A,DC=x")
        self.assertEqual(
            entries[0].first("MAIL"), "a@x"
        )  # attribute names compare without case
        self.assertEqual(entries[0].all("member"), ["m1", "m2"])
        self.assertEqual(entries[0].first("displayName"), "Zoë")
        self.assertEqual(entries[0].first("absent"), "")

    def test_base64_dn_and_range_pages(self) -> None:
        dn = base64.b64encode(b"CN=Z\xc3\xa9,DC=x").decode()
        entries = bl.parse_ldif(
            f"dn:: {dn}\nmember;range=0-1499: a\nmember;range=0-1499: b\n"
        )
        self.assertEqual(entries[0].dn, "CN=Zé,DC=x")
        self.assertEqual(entries[0].ranged("member"), (["a", "b"], True))
        self.assertEqual(
            bl.parse_ldif("dn: x\nmember: a\n")[0].ranged("member"), (["a"], False)
        )

    def test_sid_round_trip_and_garbage(self) -> None:
        text = base64.b64encode(sid_bytes("S-1-5-21-111-222-333-513")).decode()
        entry = bl.parse_ldif(f"dn: x\nobjectSid:: {text}\n")[0]
        self.assertEqual(
            bl.sid_from_value(entry.first("objectSid")), "S-1-5-21-111-222-333-513"
        )
        self.assertEqual(bl.sid_from_value(""), "")
        self.assertEqual(bl.sid_from_value("\x01\x05abc"), "")


class InputTests(unittest.TestCase):
    def test_filter_escaping(self) -> None:
        self.assertEqual(bl.esc(r"a*b(c)d\e"), r"a\2ab\28c\29d\5ce")
        self.assertEqual(bl.esc("CN=Example\\, A,DC=x"), "CN=Example\\5c, A,DC=x")
        self.assertEqual(bl.esc("nul\0"), "nul\\00")

    def test_distinguished_name_escapes(self) -> None:
        cases = {
            "CN=Example\\, Alice,OU=x": "Example, Alice",  # a backslash before the character
            "CN=Example\\2C Alice,OU=x": "Example, Alice",  # RFC 4514 hex escape
            "CN=Zo\\C3\\AB,OU=x": "Zoë",  # two hex escapes make one UTF-8 character
            "CN=Back\\\\slash,OU=x": "Back\\slash",
            "CN=Plain,OU=x": "Plain",
            "CN=Bad\\FF,OU=x": "Bad\ufffd",  # not valid UTF-8: replaced, never an error
        }
        for dn, expected in cases.items():
            with self.subTest(dn):
                self.assertEqual(bl.cn_of(dn), expected)
        self.assertEqual(bl.cn_of("not a dn"), "not a dn")

    def test_checks(self) -> None:
        for kind, good in {
            "user": "jdoe",
            "group": "n2sn-team",
            "id": "123456",
            "code": "PS",
            "int": "50",
        }.items():
            bl.check(kind, good)
        for kind, bad in {
            "user": "a b", "group": "x)(y", "id": "12 3", "code": "PSX", "int": "0",
        }.items():  # fmt: skip
            with self.assertRaises(bl.BadUsage, msg=f"{kind} {bad}") as ctx:
                bl.check(kind, bad)
            self.assertEqual(ctx.exception.code, 2)
        with self.assertRaises(bl.BadUsage):
            bl.check("user", "jdoe\n")  # a trailing newline is not allowed either


class SiteTests(unittest.TestCase):
    def load(self, text: str) -> bl.Site:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nsls2.env"
            path.write_text(text)
            return bl.load_site(path)

    def test_good_file(self) -> None:
        site = self.load(SITE_ENV)
        self.assertEqual(site.dcs, DCS)
        self.assertEqual(
            site.group_filter, "(|(sAMAccountName=n2sn-*)(sAMAccountName=acc-*))"
        )
        self.assertEqual(site.local_codes, "LT=Example Users")
        self.assertEqual(
            self.load(
                SITE_ENV.replace("LDAP_LOCAL_DEPT_CODES=LT=Example Users\n", "")
            ).local_codes,
            "",
        )

    def test_bad_files(self) -> None:
        for text, why in [
            (
                SITE_ENV.replace("exampledc1.bnl.gov", "exampledc1.example.com"),
                "a domain controller outside .bnl.gov",
            ),
            (SITE_ENV + "LDAP_BASE=$(id)\n", "shell syntax in a value"),
            (SITE_ENV.replace("LDAP_BASE=DC=bnl,DC=gov\n", ""), "a missing key"),
            (
                SITE_ENV.replace("extensionAttribute3", "1bad"),
                "an attribute name that is not a name",
            ),
            (SITE_ENV.replace("LT=Example Users", "lt=x"), "a bad local code"),
            (SITE_ENV + "not a key value line\n", "a malformed line"),
        ]:
            with self.subTest(why), self.assertRaises(bl.Fail) as ctx:
                self.load(text)
            self.assertEqual(ctx.exception.code, 1)

    def test_missing_file_says_not_deployed(self) -> None:
        with self.assertRaises(bl.Fail) as ctx:
            bl.load_site(Path("/nonexistent/nsls2.env"))
        self.assertIn("not deployed", str(ctx.exception))


class RunLdapsearchTests(unittest.TestCase):
    """The real run_ldapsearch with a stub in place of ldapsearch: the arguments, the environment and the limits."""

    def stub(self, tmp: str, body: str) -> Path:
        path = Path(tmp) / "ldapsearch"
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def run_stub(self, tmp: str, body: str, **patches):
        path = self.stub(tmp, body)
        with contextlib.ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(bl.shutil, "which", return_value=str(path))
            )
            for name, value in patches.items():
                stack.enter_context(mock.patch.object(bl, name, value))
            return bl.run_ldapsearch(
                "exampledc1.bnl.gov", 7, BASE, "sub", "(a=b)", ["mail", "cn"]
            )

    def test_arguments_environment_and_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            body = f"printf '%s\\n' \"$@\" > {tmp}/args\nenv | sort > {tmp}/env\npwd > {tmp}/pwd\nprintf 'dn: x\\n'\n"
            hostile = {
                "LDAPTLS_REQCERT": "never",
                "LDAPCONF": "/tmp/evil",
                "SECRET_TEST_VAR": "x",
                "HOME": "/root",
            }
            with mock.patch.dict(os.environ, hostile):
                rc, out, _err, too_large = self.run_stub(tmp, body)
            args = (Path(tmp) / "args").read_text().split("\n")
            env = dict(
                line.split("=", 1)
                for line in (Path(tmp) / "env").read_text().splitlines()
                if "=" in line
            )
            self.assertEqual((rc, out, too_large), (0, "dn: x\n", False))
            self.assertEqual(args[:4], ["-x", "-LLL", "-o", "ldif-wrap=no"])
            self.assertIn("ldaps://exampledc1.bnl.gov:636", args)
            self.assertEqual(args[args.index("-z") + 1], "7")
            self.assertEqual(args[-4:-1], ["(a=b)", "mail", "cn"])
            self.assertNotIn("-ZZ", args)
            self.assertFalse(any(a.startswith("ldap://") for a in args))
            self.assertEqual(
                env["LDAPTLS_REQCERT"], "demand"
            )  # the caller's "never" is not passed on
            self.assertEqual(env["LDAPTLS_PROTOCOL_MIN"], "3.3")
            self.assertEqual(env["HOME"], "/nonexistent")
            self.assertNotIn("LDAPCONF", env)
            self.assertNotIn("SECRET_TEST_VAR", env)
            self.assertEqual((Path(tmp) / "pwd").read_text().strip(), "/")

    def test_exit_status_is_passed_on(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_stub(tmp, "echo oops >&2\nexit 4\n")[0], 4)
            rc, _out, err, _large = self.run_stub(tmp, "echo oops >&2\nexit 49\n")
            self.assertEqual((rc, err), (49, "oops\n"))

    def test_a_response_over_the_limit_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _rc, _out, _err, too_large = self.run_stub(
                tmp, "head -c 5000 /dev/zero | tr '\\0' a\n", MAX_BYTES=1000
            )
            self.assertTrue(too_large)

    def test_a_slow_query_is_stopped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rc, _out, _err, _large = self.run_stub(
                tmp, "exec sleep 30\n", TIME_LIMIT=-4
            )  # the timer is TIME_LIMIT + 5
            self.assertEqual(rc, 124)

    def test_missing_ldapsearch(self) -> None:
        with (
            mock.patch.object(bl.shutil, "which", return_value=None),
            self.assertRaises(bl.Fail),
        ):
            bl.run_ldapsearch("exampledc1.bnl.gov", 1, BASE, "sub", "(a=b)", [])


class FailoverTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.object(
            bl, "S", bl.Site(DCS, BASE, "OU=Disabled", "", *["x"] * 6), create=True
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def ldap(self, answers: dict[str, tuple[int, str, str, bool]]):
        calls = []

        def fake(host, size, base, scope, filt, attrs):
            calls.append(host)
            return answers[host]

        with mock.patch.object(bl, "run_ldapsearch", fake):
            return bl.ldap(5, BASE, "sub", "(a=b)"), calls

    def test_the_next_controller_answers_when_one_cannot_be_reached(self) -> None:
        result, calls = self.ldap(
            {
                "exampledc1.bnl.gov": (255, "", "x", False),
                "exampledc2.bnl.gov": (0, "dn: a\n", "", False),
            }
        )
        self.assertEqual([e.dn for e in result.entries], ["a"])
        self.assertEqual(calls, ["exampledc1.bnl.gov", "exampledc2.bnl.gov"])
        self.assertFalse(result.truncated)

    def test_a_timeout_also_tries_the_next(self) -> None:
        result, _calls = self.ldap(
            {
                "exampledc1.bnl.gov": (124, "", "", False),
                "exampledc2.bnl.gov": (0, "dn: a\n", "", False),
            }
        )
        self.assertEqual(len(result.entries), 1)

    def test_a_size_limit_hit_is_marked(self) -> None:
        result, _calls = self.ldap({"exampledc1.bnl.gov": (4, "dn: a\n", "", False)})
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.entries), 1)

    def test_other_failures_stop_at_once_and_show_the_error(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(bl.Fail) as ctx:
            self.ldap({"exampledc1.bnl.gov": (49, "", "Invalid credentials\n", False)})
        self.assertIn("rc 49", str(ctx.exception))
        self.assertIn("Invalid credentials", err.getvalue())

    def test_no_controller_answering_is_an_error(self) -> None:
        down = (255, "", "no route", False)
        with (
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(bl.Fail) as ctx,
        ):
            self.ldap({h: down for h in DCS})
        self.assertIn("no domain controller answered", str(ctx.exception))

    def test_a_response_over_the_limit_is_an_error(self) -> None:
        with self.assertRaises(bl.Fail) as ctx:
            self.ldap({"exampledc1.bnl.gov": (0, "", "", True)})
        self.assertIn("larger than", str(ctx.exception))


class TimeTests(unittest.TestCase):
    def test_times(self) -> None:
        self.assertEqual(bl.ft_epoch(filetime(1_700_000_000)), 1_700_000_000)
        self.assertEqual(
            bl.ft_epoch("1000000000000000000"), 88_355_526_400
        )  # 19 digits is fine
        self.assertIsNotNone(
            bl.ft_epoch("9223372036854775807")
        )  # the largest 64-bit value
        for bad in ("", "0", "abc", "-5", "9223372036854775808", "1" * 20):
            self.assertIsNone(bl.ft_epoch(bad))
        self.assertIsNone(
            bl.try_utc(bl.ft_epoch("9223372036854775807"))
        )  # past the year 9999 cannot be shown
        self.assertEqual(bl.epoch_utc(10**12), "epoch 1000000000000")
        self.assertEqual(bl.epoch_utc(1_700_000_000), "2023-11-14 22:13:20 UTC")
        self.assertEqual(
            (bl.fmt_span(900), bl.fmt_span(7200), bl.fmt_span(90)),
            ("15 min", "2 h", "90 s"),
        )

    def test_lockout_summary(self) -> None:
        when = bl.epoch_utc(1_700_000_000)
        self.assertEqual(bl.lockout_summary(0, "unlocked"), "no")
        self.assertIn(
            f"no (locked out at {when}", bl.lockout_summary(1_700_000_000, "unlocked")
        )
        self.assertIn(f"yes, since {when}", bl.lockout_summary(1_700_000_000, "locked"))
        self.assertEqual(bl.lockout_summary(0, ""), "no")
        self.assertTrue(
            bl.lockout_summary(1_700_000_000, "").startswith("unknown")
        )  # never guessed


class UserTests(DirectoryCase):
    def test_a_person(self) -> None:
        rc, out, err = self.run_cmd("user", "alice")
        self.assertEqual((rc, err.strip().startswith("bnl-ldap")), (0, False), err)
        fields = dict(
            line.split(":", 1)
            for line in out.splitlines()
            if re.match(r"^[A-Za-z/ ]+:", line)
        )
        self.assertEqual(fields["name"].strip(), "Example, Alice")
        self.assertEqual(fields["username"].strip(), "alice")
        self.assertEqual(fields["life/guest number"].strip(), "100001")
        self.assertEqual(
            fields["department code"].strip(),
            "PS (National Synchrotron Light Source II)",
        )
        self.assertEqual(fields["building"].strip(), "0744")
        self.assertEqual(fields["type of person"].strip(), "Employee")
        self.assertEqual(fields["manager"].strip(), "(none recorded)")
        self.assertEqual(fields["account disabled"].strip(), "no")
        self.assertEqual(fields["OU"].strip(), "OU=Users,OU=People")
        self.assertEqual(fields["password set"].strip(), "2023-11-14 22:13:20 UTC")
        self.assertEqual(fields["account expires"].strip(), "never")
        self.assertIn("unix uid/gid:      1001 / 1001", out)
        self.assertIn("login shell:       /bin/bash", out)
        # only the site's groups are listed, from a search on the group side
        self.assertIn("groups:            n2sn-extra n2sn-team\n", out)
        self.assertNotIn("other-group", out)

    def test_account_expiry(self) -> None:
        alice = self.dir.entries["CN=Example\\, Alice," + USERS]
        cases = {
            "0": "never",
            "9223372036854775807": "never",  # the largest 64-bit value
            filetime(1_900_000_000): "2030-03-17 17:46:40 UTC",
            "1000000000000000000": "4769-11-16 09:46:40 UTC",  # 19 digits, still a date
            "3000000000000000000": "unknown (value 3000000000000000000)",  # past the year 9999
            "9223372036854775806": "unknown (value 9223372036854775806)",  # a date too far away to convert is not "never"
        }
        for value, expected in cases.items():
            with self.subTest(value):
                alice["accountExpires"] = [value]
                line = next(
                    x
                    for x in self.run_cmd("user", "alice")[1].splitlines()
                    if x.startswith("account expires:")
                )
                self.assertEqual(line.split(":", 1)[1].strip(), expected)

    def test_manager_line(self) -> None:
        self.assertIn(
            "manager:           Example, Alice (alice)\n",
            self.run_cmd("user", "bob")[1],
        )
        self.assertIn("account disabled:  yes", self.run_cmd("user", "bob")[1])
        self.assertIn("unix attributes:   none set", self.run_cmd("user", "bob")[1])
        # a manager the directory does not return is shown by the name in the DN
        del self.dir.entries["CN=Example\\, Alice," + USERS]
        self.assertIn(
            "manager:           Example, Alice\n", self.run_cmd("user", "bob")[1]
        )

    def test_local_department_code_and_unknown_code(self) -> None:
        self.assertIn(
            "department code:   LT (Example Users (local))",
            self.run_cmd("user", "carol")[1],
        )
        self.dir.entries["CN=Example\\, Alice," + USERS]["extensionAttribute3"] = ["ZZ"]
        self.assertIn(
            "department code:   ZZ (not on the BNL list)",
            self.run_cmd("user", "alice")[1],
        )

    def test_unknown_user_and_bad_input(self) -> None:
        self.assertEqual(
            self.run_cmd("user", "nobody")[:2],
            (0, "No user found for username 'nobody'.\n"),
        )
        self.assertEqual(self.run_cmd("user", "a b")[0], 2)
        self.assertEqual(self.run_cmd("user")[0], 2)
        self.assertEqual(self.run_cmd("user", "alice", "bob")[0], 2)
        self.assertEqual(self.run_cmd("user", "--id")[0], 2)

    def test_one_number_can_be_several_accounts(self) -> None:
        rc, out, _err = self.run_cmd("user", "--id", "100001")
        self.assertEqual(rc, 0)
        self.assertIn("2 accounts with life/guest number 100001", out)
        self.assertIn("alice", out)
        self.assertIn("dan", out)
        self.dir.max_results = (
            1  # a size limit: the list is a lower bound, never complete
        )
        rc, out, err = self.run_cmd("user", "--id", "100001")
        self.assertEqual(rc, 3)
        self.assertIn("at least 1 account", out)
        self.assertIn("incomplete", err)

    def test_a_cut_off_group_list_is_reported(self) -> None:
        self.dir.max_results = 1  # alice is in n2sn-team, and the group search is cut off after the first result
        rc, out, err = self.run_cmd("user", "alice")
        self.assertEqual(rc, 3)
        self.assertIn("(incomplete: size limit reached)", out)
        self.assertIn("groups list is incomplete", err)

    def test_a_multiline_value_cannot_add_output_lines(self) -> None:
        alice = self.dir.entries["CN=Example\\, Alice," + USERS]
        del alice[
            "extensionAttribute3"
        ]  # the department code then comes from description
        alice["description"] = ["PS\naccount disabled:  yes"]
        alice["loginShell"] = ["/bin/bash\nmanager:           injected"]
        rc, out, _err = self.run_cmd("user", "alice")
        lines = out.splitlines()
        self.assertEqual(rc, 0)
        self.assertEqual(sum(line.startswith("account disabled:") for line in lines), 1)
        self.assertEqual(sum(line.startswith("manager:") for line in lines), 1)
        self.assertIn("account disabled:  no", out)

    def test_ssh_key_only_when_asked(self) -> None:
        self.dir.entries["CN=Example\\, Alice," + USERS]["extensionAttribute8"] = [
            "ssh-ed25519 AAAA-test-key"
        ]
        self.assertNotIn("ssh public key", self.run_cmd("user", "alice")[1])
        self.assertIn(
            "ssh public key:    ssh-ed25519 AAAA-test-key",
            self.run_cmd("user", "alice", "--ssh-key")[1],
        )

    def test_account_office_notes_keep_their_lines(self) -> None:
        self.dir.entries["CN=Example\\, Alice," + USERS]["extensionAttribute7"] = [
            "first\nsecond"
        ]
        self.assertIn(
            "account office notes: first\n                      second\n",
            self.run_cmd("user", "alice")[1],
        )


class LockoutTests(DirectoryCase):
    DN = "CN=Example\\, Alice," + USERS

    def lock(self, host: str, **attrs: object) -> None:
        self.dir.per_host[(host, self.DN)] = {k: [v] for k, v in attrs.items()}

    def locked_line(self) -> tuple[int, str, str]:
        rc, out, err = self.run_cmd("user", "alice")
        return (
            rc,
            next(
                line for line in out.splitlines() if line.startswith("account locked:")
            ),
            err,
        )

    def test_never_locked(self) -> None:
        for host in DCS:
            self.lock(
                host,
                lockoutTime="0",
                badPwdCount="0",
                **{"msDS-User-Account-Control-Computed": "0"},
            )
        rc, line, err = self.locked_line()
        self.assertEqual((rc, line.split(":", 1)[1].strip(), err), (0, "no", ""))
        _rc, out, _err = self.run_cmd("user", "alice")
        self.assertIn(
            "domain policy:   locks after 5 failed logins within 15 min; unlocks itself after 15 min",
            out,
        )
        self.assertEqual(out.count("no lockout recorded, failed logins 0"), 3)

    def test_locked_out_now(self) -> None:
        for host in DCS:
            self.lock(host, lockoutTime=filetime(1_700_000_000), badPwdCount="5",
                      badPasswordTime=filetime(1_700_000_000), **{"msDS-User-Account-Control-Computed": "16"})  # fmt: skip
        rc, line, _err = self.locked_line()
        self.assertEqual(rc, 0)
        self.assertIn("yes, since 2023-11-14 22:13:20 UTC", line)

    def test_an_old_lockout_that_the_directory_reports_as_ended(self) -> None:
        for host in DCS:
            self.lock(
                host,
                lockoutTime=filetime(1_700_000_000),
                **{"msDS-User-Account-Control-Computed": "0"},
            )
        self.assertIn("no (locked out at 2023-11-14 22:13:20 UTC; the directory reports that lockout as ended)",
                      self.locked_line()[1])  # fmt: skip

    def test_a_controller_that_does_not_answer_makes_the_check_incomplete(self) -> None:
        for host in DCS[:2]:
            self.lock(
                host, lockoutTime="0", **{"msDS-User-Account-Control-Computed": "0"}
            )
        self.dir.down.add("exampledc3.bnl.gov")
        rc, line, err = self.locked_line()
        self.assertEqual(rc, 1)  # never reported as a clean "no"
        self.assertIn("(incomplete: exampledc3.bnl.gov gave no usable answer)", line)
        self.assertIn("no answer from: exampledc3.bnl.gov", err)

    def test_no_lockout_data_anywhere_is_unknown(self) -> None:
        self.dir.per_host.clear()
        rc, line, err = self.locked_line()
        self.assertEqual(rc, 1)
        self.assertIn(
            "unknown (no domain controller returned usable lockout data)", line
        )
        self.assertIn("could not be determined", err)

    def test_a_controller_without_the_attributes_counts_as_clean_when_another_has_them(
        self,
    ) -> None:
        self.dir.per_host.clear()
        self.lock(
            "exampledc1.bnl.gov",
            lockoutTime="0",
            badPwdCount="0",
            **{"msDS-User-Account-Control-Computed": "0"},
        )
        rc, line, _err = (
            self.locked_line()
        )  # dc2 and dc3 return none of them (AD leaves them out for a clean account)
        self.assertEqual((rc, line.split(":", 1)[1].strip()), (0, "no"))


class ReportsTests(DirectoryCase):
    def test_direct_reports(self) -> None:
        rc, out, err = self.run_cmd("reports", "alice")
        lines = out.splitlines()
        self.assertEqual(rc, 0)
        self.assertEqual(
            lines[0], "direct reports of Example, Alice (alice): 3 (1 in OU=Disabled)"
        )
        self.assertEqual(
            lines[1:],
            [
                "bob\tExample, Bob\tbob@bnl.gov\tEmployee\tOU=Users,OU=People",
                "carol\tExample, Carol\tcarol@bnl.gov\tOther Guest\tOU=Disabled,OU=People",
                "dan\tExample, Dan\tdan@bnl.gov\tEmployee\tOU=Users,OU=People",
            ],
        )
        self.assertIn("direct reports only", err)

    def test_the_manager_dn_is_escaped_in_the_filter(self) -> None:
        self.run_cmd("reports", "alice")
        filters = [c[4] for c in self.dir.calls if "(manager=" in c[4]]
        self.assertEqual(
            filters,
            [
                "(&(objectCategory=person)(objectClass=user)(manager=CN=Example\\5c, Alice,OU=Users,OU=People,DC=bnl,DC=gov))"
            ],
        )

    def test_nobody_reports_to_this_person(self) -> None:
        rc, out, _err = self.run_cmd("reports", "bob")
        self.assertEqual(rc, 0)
        self.assertIn("direct reports of Example, Bob (bob): 0 (0 in OU=Disabled)", out)
        self.assertIn("No one in the directory has bob as manager.", out)

    def test_unknown_user(self) -> None:
        self.assertEqual(
            self.run_cmd("reports", "nobody")[:2],
            (0, "User 'nobody' does not exist.\n"),
        )

    def test_limit(self) -> None:
        rc, out, err = self.run_cmd("reports", "alice", "--limit", "2")
        self.assertEqual((rc, len(out.splitlines())), (0, 3))  # the header and two rows
        self.assertIn("showing 2 of 3", err)
        self.assertEqual(self.run_cmd("reports", "alice", "--limit", "501")[0], 2)
        self.assertEqual(self.run_cmd("reports", "alice", "--limit", "0")[0], 2)

    def test_a_cut_off_list_is_a_lower_bound(self) -> None:
        # the manager lookups take one result each; the reports search is the only one that gets cut off
        self.dir.max_results = 2
        rc, out, err = self.run_cmd("reports", "alice")
        self.assertEqual(rc, 3)
        self.assertIn("at least 2", out.splitlines()[0])
        self.assertIn("lower bounds", err)

    def test_a_cut_off_empty_answer_does_not_say_nobody(self) -> None:
        with mock.patch.object(
            bl, "REPORTS_LIMIT", 0
        ):  # the search returns a size-limit error and no entries
            rc, out, err = self.run_cmd("reports", "alice")
        self.assertEqual(rc, 3)
        self.assertNotIn("No one in the directory", out)
        self.assertIn("at least 0", out)
        self.assertIn("does not show that nobody reports to them", err)

    def test_bad_arguments(self) -> None:
        for args in ([], ["a b"], ["alice", "bob"], ["alice", "--bogus"]):
            self.assertEqual(self.run_cmd("reports", *args)[0], 2, args)


class GroupTests(DirectoryCase):
    def test_group_and_missing_group(self) -> None:
        rc, out, _err = self.run_cmd("group", "n2sn-team")
        self.assertEqual(rc, 0)
        self.assertIn("description:       Team group", out)
        self.assertIn("whenChanged:       20260101000000.0Z", out)
        self.assertEqual(
            self.run_cmd("group", "nope")[1], "Group 'nope' does not exist.\n"
        )

    def test_members_with_their_ous(self) -> None:
        rc, out, err = self.run_cmd("members", "n2sn-team")
        self.assertEqual(rc, 0)
        self.assertEqual(
            out.splitlines(),
            [
                "Example, Alice\tOU=Users,OU=People",
                "Example, Bob\tOU=Users,OU=People",
                "n2sn-sub\tOU=Groups,OU=Apps",
            ],
        )
        self.assertIn("primary group", err)  # members says what it does not include

    def test_member_names_are_decoded_and_stay_on_one_line(self) -> None:
        team = self.dir.entries[f"CN=n2sn-team,{GROUPS}"]
        team["member"] = [
            f"CN=Example\\2C Zed,{USERS}",
            f"CN=Line\\0AFeed,{USERS}",
            f"CN=Zo\\C3\\A9l,{USERS}",
        ]
        rc, out, _err = self.run_cmd("members", "n2sn-team")
        self.assertEqual(rc, 0)
        self.assertEqual(
            out.splitlines(),
            [
                "Example, Zed\tOU=Users,OU=People",
                "Line Feed\tOU=Users,OU=People",
                "Zoél\tOU=Users,OU=People",
            ],
        )

    def test_members_limit_and_a_partial_page(self) -> None:
        rc, out, err = self.run_cmd("members", "n2sn-team", "--limit", "1")
        self.assertEqual((rc, len(out.splitlines())), (0, 1))
        self.assertIn("showing 1 of 3", err)
        self.assertEqual(self.run_cmd("members", "n2sn-team", "--limit", "1501")[0], 2)
        team = self.dir.entries[f"CN=n2sn-team,{GROUPS}"]
        team["member;range=0-1499"] = team.pop("member")
        self.assertIn("more than 1500 members", self.run_cmd("members", "n2sn-team")[2])


class CountTests(DirectoryCase):
    def test_count_of_a_group(self) -> None:
        rc, out, err = self.run_cmd("count", "n2sn-team")
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(
            out.splitlines(),
            [
                "group:                    n2sn-team",
                "user members:             2",
                "  via member/memberOf:    2",
                "  primary group (RID 1101): 0",
                "  in OU=Disabled:         0",
                "  elsewhere (active OUs): 2",
                "nested groups:            1",
            ],
        )

    def test_primary_group_members_are_counted(self) -> None:
        out = self.run_cmd("count", "n2sn-primary")[1]
        self.assertIn(
            "user members:             1", out
        )  # dan, whose primary group it is
        self.assertIn("primary group (RID 1105): 1", out)

    def test_nested_members_and_inactive_accounts(self) -> None:
        rc, out, _err = self.run_cmd("count", "n2sn-team", "--nested")
        self.assertEqual(rc, 0)
        self.assertIn(
            "users incl. nested:       3", out
        )  # alice, bob and carol through n2sn-sub
        out = self.run_cmd("count", "n2sn-sub")[1]
        self.assertIn("in OU=Disabled:         1", out)
        self.assertIn("elsewhere (active OUs): 0", out)

    def test_a_size_limit_is_a_lower_bound(self) -> None:
        self.dir.max_results = 1
        # dn_of and the SID reads each return one entry; the member count of two is cut off
        rc, out, err = self.run_cmd("count", "n2sn-team")
        self.assertEqual(rc, 3)
        self.assertIn("user members:             at least 1", out)
        self.assertIn("lower bounds", err)

    def test_unknown_group_and_unreadable_sid(self) -> None:
        self.assertEqual(
            self.run_cmd("count", "nope")[1], "Group 'nope' does not exist.\n"
        )
        del self.dir.entries[f"CN=n2sn-team,{GROUPS}"]["objectSid"]
        rc, _out, err = self.run_cmd("count", "n2sn-team")
        self.assertEqual(rc, 1)  # never a count that leaves primary-group members out
        self.assertIn("could not read the objectSid", err)


class InGroupTests(DirectoryCase):
    def test_answers(self) -> None:
        self.assertEqual(
            self.run_cmd("in-group", "alice", "n2sn-team")[1],
            "yes: alice is a direct member of n2sn-team\n",
        )
        self.assertEqual(
            self.run_cmd("in-group", "carol", "n2sn-team")[1],
            "yes: carol is a member of n2sn-team through a nested group\n",
        )
        self.assertEqual(
            self.run_cmd("in-group", "dan", "n2sn-primary")[1],
            "yes: n2sn-primary is the primary group of dan\n",
        )
        self.assertEqual(
            self.run_cmd("in-group", "dan", "n2sn-team")[1],
            "no: dan is not a member of n2sn-team\n",
        )

    def test_a_primary_group_nested_in_the_target(self) -> None:
        self.dir.entries[f"CN=n2sn-team,{GROUPS}"]["member"].append(
            f"CN=n2sn-primary,{GROUPS}"
        )
        self.assertEqual(
            self.run_cmd("in-group", "dan", "n2sn-team")[1],
            "yes: dan's primary group is nested inside n2sn-team\n",
        )

    def test_unknown_names(self) -> None:
        self.assertEqual(
            self.run_cmd("in-group", "alice", "nope")[1],
            "Group 'nope' does not exist.\n",
        )
        self.assertEqual(
            self.run_cmd("in-group", "nobody", "n2sn-team")[1],
            "User 'nobody' does not exist.\n",
        )
        self.assertEqual(self.run_cmd("in-group", "alice")[0], 2)

    def test_an_unreadable_primary_group_is_an_error_not_no(self) -> None:
        del self.dir.entries["CN=Example\\, Dan," + USERS]["primaryGroupID"]
        rc, _out, err = self.run_cmd("in-group", "dan", "n2sn-team")
        self.assertEqual(rc, 1)
        self.assertIn("primaryGroupID", err)


class ReplicationTests(DirectoryCase):
    def test_every_controller_is_asked(self) -> None:
        self.dir.entries["CN=Example\\, Alice," + USERS]["whenChanged"] = [
            "20260102030405.0Z"
        ]
        rc, out, _err = self.run_cmd("replication", "alice")
        self.assertEqual(rc, 0)
        self.assertEqual(len(out.splitlines()), 3)
        self.assertIn(
            "exampledc2.bnl.gov changed 20260102030405.0Z  CN=Example\\, Alice,OU=Users,OU=People,DC=bnl,DC=gov",
            out,
        )

    def test_not_found_and_unreachable(self) -> None:
        self.assertEqual(self.run_cmd("replication", "nobody")[1].count("NOT FOUND"), 3)
        self.dir.down.add("exampledc2.bnl.gov")
        rc, out, err = self.run_cmd("replication", "alice")
        self.assertEqual(rc, 1)  # an incomplete check is never a success
        self.assertIn("exampledc2.bnl.gov ERROR", out)
        self.assertIn("incomplete", err)


class DeptTests(DirectoryCase):
    def test_counts_by_type_of_person(self) -> None:
        rc, out, _err = self.run_cmd("dept", "ps")
        self.assertEqual(rc, 0)
        self.assertEqual(
            out.splitlines(),
            [
                "department code: PS (National Synchrotron Light Source II)",
                "accounts:        3 (0 in OU=Disabled)",
                f"  {'Employee:':<22} 3",
            ],
        )
        self.assertEqual(
            self.run_cmd("dept", "LT")[1].splitlines(),
            [
                "department code: LT (Example Users (local))",
                "accounts:        1 (1 in OU=Disabled)",
                f"  {'Other Guest:':<22} 1",
            ],
        )

    def test_list_and_limits(self) -> None:
        out = self.run_cmd("dept", "PS", "--list", "2")[1]
        self.assertEqual(
            out.split("\n\n")[1].splitlines(),
            ["alice\tExample, Alice\tEmployee", "bob\tExample, Bob\tEmployee"],
        )
        self.assertEqual(self.run_cmd("dept", "PS", "--list", "501")[0], 2)
        self.assertEqual(self.run_cmd("dept", "PSX")[0], 2)
        self.assertEqual(self.run_cmd("dept")[0], 2)

    def test_a_size_limit_is_a_lower_bound(self) -> None:
        self.dir.max_results = 2
        rc, out, err = self.run_cmd("dept", "PS")
        self.assertEqual(rc, 3)
        self.assertIn("accounts:        at least 2", out)
        self.assertIn("lower bounds", err)


class CodeAndUsageTests(DirectoryCase):
    def test_code(self) -> None:
        self.assertEqual(
            self.run_cmd("code", "ps")[1], "PS: National Synchrotron Light Source II\n"
        )
        self.assertEqual(self.run_cmd("code", "LT")[1], "LT: Example Users (local)\n")
        self.assertEqual(self.run_cmd("code", "ZZ")[1], "ZZ: not on the BNL list\n")

    def test_usage_and_exit_status(self) -> None:
        rc, out, _err = self.run_cmd("--help")
        self.assertEqual(rc, 0)
        self.assertIn("reports USERNAME", out)
        self.assertEqual(self.run_cmd()[0], 2)
        rc, out, err = self.run_cmd("bogus")
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("unknown command 'bogus'", err)

    def test_help_needs_no_site_file_and_a_missing_one_stops_a_lookup(self) -> None:
        self.site.unlink()
        self.assertEqual(self.run_cmd("--help")[0], 0)
        rc, _out, err = self.run_cmd("user", "alice")
        self.assertEqual(rc, 1)
        self.assertIn("not deployed", err)


class ScriptFileTests(unittest.TestCase):
    def test_the_script_runs_directly_with_uv(self) -> None:
        path = _SKILL / "scripts" / "bnl_ldap.py"
        self.assertTrue(os.access(path, os.X_OK))
        self.assertEqual(
            path.read_text().splitlines()[0], "#!/usr/bin/env -S uv run --script"
        )
        self.assertFalse(
            (_SKILL / "scripts" / "bnl-ldap.sh").exists()
        )  # the old bash script is gone


if __name__ == "__main__":
    unittest.main()
