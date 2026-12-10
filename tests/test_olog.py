"""Tests for skills/olog-legacy/scripts/olog.py (and its olog.sh wrapper).

olog.py is called in the same process with a made-up site file and a fake transport and clock that record the
requests. The expected requests and tables are those of the bash script it replaced, checked against it with a stub
curl before it was removed (79 commands) and, for the tables, against the real accelerator Olog. No network, no
credentials, standard library only:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("olog.py needs Python 3.11 or newer")

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "olog-legacy"
_spec = importlib.util.spec_from_file_location(
    "olog_under_test", _SKILL / "scripts" / "olog.py"
)
olog = importlib.util.module_from_spec(_spec)
sys.modules["olog_under_test"] = olog
_spec.loader.exec_module(olog)

SITE = """\
OLOG_URL=https://olog-acc.example.nsls2.bnl.gov/Olog
OLOG_NAMES=acc,csx,smi
OLOG_URL_CSX=https://epics.example.nsls2.bnl.gov/Olog-csx
OLOG_URL_SMI=https://epics.example.nsls2.bnl.gov/Olog-smi/
"""
NOW = 1_794_000_000
ACC = "olog-acc.example.nsls2.bnl.gov"


class FakeClock:
    def now_ns(self) -> int:
        return NOW * 10**9

    def sleep(self, seconds: float) -> None:
        pass


class FakeTransport:
    """One answer per call (a status and a body), the last repeated. A string answer is a failed connection."""

    def __init__(self, *answers):
        self.answers = answers
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers))
        answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        if isinstance(answer, str):
            raise ConnectionError(answer)
        return answer[0], answer[1].encode(), {}

    def request(self, index: int = 0):
        parts = urllib.parse.urlsplit(self.calls[index][0])
        query = sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
        return parts.netloc, parts.path, query, self.calls[index][1].get("Accept")


def xml_count(n: int):
    return 200, f'<?xml version="1.0"?><logs count="{n}"><log id="1"/></logs>'


def js(data):
    return 200, json.dumps(data)


ENTRY = {
    "id": 1001,
    "createdDate": 1792000000123,
    "owner": "alice",
    "logbooks": [{"name": "Operations"}, {"name": "B"}],
    "tags": [{"name": "Start Shift"}],
    "description": "First line\twith tab\r\nsecond line" + "x" * 200,
}
OTHER = {
    "id": 1002,
    "createdDate": 1792000100000,
    "owner": None,
    "logbooks": {"name": "Solo"},
    "tags": None,
    "description": "",
}
FULL = {
    "id": 1001,
    "createdDate": 1792000000123,
    "modifiedDate": 1792000999999,
    "owner": "alice",
    "source": "web",
    "level": "Info",
    "logbooks": [{"name": "Operations"}],
    "tags": [{"name": "T1"}, {"name": "T2"}],
    "properties": [
        {"name": "Shift", "attributes": {"Id": "77481", "Num": 3, "Ok": True}},
        {"name": "Plain"},
    ],
    "attachments": [{"a": 1}],
    "description": "Line one\nLine two",
}
ATTACHMENTS = (
    "<attachments><attachment><contentType>image/png</contentType><fileName>a &amp; b &lt;1&gt;.png</fileName>"
    "<fileSize>1234</fileSize></attachment><attachment><contentType>text/plain</contentType><fileName>x y.txt</fileName>"
    "<fileSize>5</fileSize></attachment></attachments>"
)
ERROR_PAGE = (
    "<html><body><h1>HTTP Status 500 - Internal Error</h1>"
    "<p><b>description</b>The server encountered an internal error</p></body></html>"
)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="olog-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.site_file = self.root / "nsls2.env"
        self.site_file.write_text(SITE)

    def cli(self, *argv: str, fake: FakeTransport | None = None):
        fake = fake or FakeTransport(js({}))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = olog.run(
                list(argv), site_file=self.site_file, transport=fake, clock=FakeClock()
            )
        return code, out.getvalue(), err.getvalue(), fake


class Requests(Base):
    def test_each_command_makes_the_requests_the_bash_script_made(self):
        end = ("end", str(NOW))
        cases = [
            (
                ["logbooks"],
                js({"logbook": []}),
                [("/Olog/resources/logbooks", [], "application/json")],
            ),
            (
                ["--olog", "csx", "tags"],
                js({"tag": []}),
                [("/Olog-csx/resources/tags", [], "application/json")],
            ),
            (
                ["properties"],
                js({"property": []}),
                [("/Olog/resources/properties", [], "application/json")],
            ),
            (
                ["count"],
                xml_count(5),
                [
                    (
                        "/Olog/resources/logs",
                        [end, ("limit", "1"), ("page", "1")],
                        "application/xml",
                    )
                ],
            ),
            (
                [
                    "count",
                    "--logbook",
                    "Operations",
                    "--property",
                    "Shift",
                    "--attr",
                    "Shift Type.Id=a b",
                ],
                xml_count(5),
                [
                    (
                        "/Olog/resources/logs",
                        [
                            ("Shift Type.Id", "a b"),
                            end,
                            ("limit", "1"),
                            ("logbook", "Operations"),
                            ("page", "1"),
                            ("property", "Shift"),
                        ],
                        "application/xml",
                    )
                ],
            ),
            (
                [
                    "count",
                    "--since",
                    "2026-10-24T00:00:00Z",
                    "--until",
                    "2026-10-25T00:00:00Z",
                ],
                xml_count(1),
                [
                    (
                        "/Olog/resources/logs",
                        [
                            ("end", "1792886400"),
                            ("limit", "1"),
                            ("page", "1"),
                            ("start", "1792800000"),
                        ],
                        "application/xml",
                    )
                ],
            ),
            (
                ["count", "--since", "2026-10-24T05:30:00+0530"],
                xml_count(1),
                [
                    (
                        "/Olog/resources/logs",
                        [end, ("limit", "1"), ("page", "1"), ("start", "1792800000")],
                        "application/xml",
                    )
                ],
            ),
            (
                ["count", "--tag", "Start Shift"],
                xml_count(9),
                [
                    (
                        "/Olog/resources/logs",
                        [end, ("limit", "1"), ("page", "1"), ("tag", "Start Shift")],
                        "application/xml",
                    )
                ],
            ),
            (
                ["count", "--text", "injection"],
                xml_count(9),
                [
                    (
                        "/Olog/resources/logs",
                        [end, ("limit", "1"), ("page", "1"), ("search", "*injection*")],
                        "application/xml",
                    )
                ],
            ),
            (
                ["count", "--text", "inj*"],
                xml_count(9),
                [
                    (
                        "/Olog/resources/logs",
                        [end, ("limit", "1"), ("page", "1"), ("search", "inj*")],
                        "application/xml",
                    )
                ],
            ),
            (
                ["count", "--sort", "created"],
                xml_count(9),
                [
                    (
                        "/Olog/resources/logs",
                        [end, ("limit", "1"), ("page", "1"), ("sort", "created")],
                        "application/xml",
                    )
                ],
            ),
            (
                ["search", "--limit", "5", "--page", "2"],
                None,
                [
                    (
                        "/Olog/resources/logs",
                        [end, ("limit", "1"), ("page", "1")],
                        "application/xml",
                    ),
                    (
                        "/Olog/resources/logs",
                        [end, ("limit", "5"), ("page", "2")],
                        "application/json",
                    ),
                ],
            ),
            (
                ["get", "1001"],
                js(FULL),
                [("/Olog/resources/logs/1001", [], "application/json")],
            ),
            (
                ["attachments", "1001"],
                (200, ATTACHMENTS),
                [("/Olog/resources/attachments/1001", [], "application/xml")],
            ),
        ]
        for argv, answer, expected in cases:
            with self.subTest(argv=argv):
                answers = (xml_count(12), js([ENTRY])) if answer is None else (answer,)
                code, _, err, fake = self.cli(*argv, fake=FakeTransport(*answers))
                self.assertEqual(code, 0, err)
                self.assertEqual(len(fake.calls), len(expected))
                for index, (path, params, accept) in enumerate(expected):
                    self.assertEqual(
                        fake.request(index),
                        (
                            ACC if "csx" not in argv else "epics.example.nsls2.bnl.gov",
                            path,
                            sorted(params),
                            accept,
                        ),
                    )

    def test_a_beamline_log_uses_its_own_url_and_a_trailing_slash_is_dropped(self):
        _, _, _, fake = self.cli(
            "--olog", "smi", "tags", fake=FakeTransport(js({"tag": []}))
        )
        self.assertEqual(
            fake.request()[:2],
            ("epics.example.nsls2.bnl.gov", "/Olog-smi/resources/tags"),
        )

    def test_no_credential_is_sent_and_the_accept_header_names_the_format(self):
        _, _, _, fake = self.cli("tags", fake=FakeTransport(js({"tag": []})))
        self.assertEqual(fake.calls[0][1], {"Accept": "application/json"})

    def test_ologs_lists_the_names_from_the_site_file_without_a_request(self):
        code, out, _, fake = self.cli("ologs")
        self.assertEqual((code, out, fake.calls), (0, "acc\ncsx\nsmi\n", []))

    def test_the_owner_filter_says_what_it_matches(self):
        _, _, err, _ = self.cli(
            "count", "--owner", "alice", fake=FakeTransport(xml_count(1))
        )
        self.assertIn("--owner matches any version of an entry", err)


API = "api.example.nsls2.bnl.gov"
TOKEN_SITE = (
    SITE
    + f"""\
OLOG_API_URL_CSX=https://{API}/Olog-csx
OLOG_API_URL_SMI=https://{API}/Olog-smi
OLOG_API_TOKEN=epics-services
OLOG_API_ROLE=Olog.Read
OLOG_API_TOKEN_SUBPATH=epics-services/token
OLOG_API_TOKEN_HELPER=n2c-token
"""
)


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


class TokenRoute(Base):
    """A beamline logbook is read through the token route when the site file describes it."""

    def setUp(self):
        super().setUp()
        self.site_file.write_text(TOKEN_SITE)
        creds = self.root / "creds" / "epics-services"
        creds.mkdir(parents=True)
        self.token = f"{_b64({'alg': 'none'})}.{_b64({'exp': NOW + 3600})}.sig"
        self.token_file = creds / "token"
        self.token_file.write_text(self.token)
        patcher = mock.patch.dict(
            os.environ, {"N2SN_CREDS_DIR": str(self.root / "creds")}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_beamline_log_goes_to_the_token_route_with_the_token(self):
        _, _, _, fake = self.cli(
            "--olog", "smi", "tags", fake=FakeTransport(js({"tag": []}))
        )
        self.assertEqual(fake.request()[:2], (API, "/Olog-smi/resources/tags"))
        self.assertEqual(
            fake.calls[0][1],
            {"Accept": "application/json", "Authorization": f"Bearer {self.token}"},
        )

    def test_the_second_request_of_a_search_keeps_its_own_accept_header(self):
        code, _, err, fake = self.cli(
            "--olog", "csx", "search", fake=FakeTransport(xml_count(1), js([ENTRY]))
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [call[1]["Accept"] for call in fake.calls],
            ["application/xml", "application/json"],
        )
        for call in fake.calls:
            self.assertEqual(call[1]["Authorization"], f"Bearer {self.token}")

    def test_the_accelerator_log_never_gets_the_token(self):
        _, _, _, fake = self.cli("tags", fake=FakeTransport(js({"tag": []})))
        self.assertEqual(fake.request()[:2], (ACC, "/Olog/resources/tags"))
        self.assertEqual(fake.calls[0][1], {"Accept": "application/json"})

    def test_direct_reads_the_beamline_address_with_no_token(self):
        _, _, _, fake = self.cli(
            "--olog", "smi", "--direct", "tags", fake=FakeTransport(js({"tag": []}))
        )
        self.assertEqual(
            fake.request()[:2],
            ("epics.example.nsls2.bnl.gov", "/Olog-smi/resources/tags"),
        )
        self.assertEqual(fake.calls[0][1], {"Accept": "application/json"})

    def test_a_site_file_without_the_whole_token_route_reads_the_beamline_address(self):
        lines = TOKEN_SITE.splitlines()
        for drop in (
            "OLOG_API_URL_SMI",
            "OLOG_API_TOKEN",
            "OLOG_API_ROLE",
            "OLOG_API_TOKEN_SUBPATH",
            "OLOG_API_TOKEN_HELPER",
        ):
            with self.subTest(missing=drop):
                self.site_file.write_text(
                    "\n".join(x for x in lines if not x.startswith(drop + "=")) + "\n"
                )
                _, _, _, fake = self.cli(
                    "--olog", "smi", "tags", fake=FakeTransport(js({"tag": []}))
                )
                self.assertEqual(fake.request()[0], "epics.example.nsls2.bnl.gov")
                self.assertEqual(fake.calls[0][1], {"Accept": "application/json"})

    def test_a_missing_or_expired_token_stops_before_any_request_and_says_what_to_do(
        self,
    ):
        self.token_file.unlink()
        code, out, err, fake = self.cli("--olog", "smi", "tags")
        self.assertEqual((code, out, fake.calls), (1, "", []))
        for text in (
            "token missing",
            "n2c-token",
            "--n2c-token epics-services",
            "--direct",
        ):
            self.assertIn(text, err)
        self.token_file.write_text(
            f"{_b64({'alg': 'none'})}.{_b64({'exp': NOW + 10})}.sig"
        )
        code, _, err, fake = self.cli("--olog", "smi", "tags")
        self.assertEqual((code, fake.calls), (1, []))
        self.assertIn("expired", err)

    def test_the_server_refusing_the_token_or_the_role_is_explained(self):
        code, _, err, _ = self.cli(
            "--olog",
            "smi",
            "tags",
            fake=FakeTransport((401, '{"error":"invalid_token"}')),
        )
        self.assertEqual(code, 1)
        self.assertIn("Token rejected", err)
        self.assertIn("n2c-token", err)
        self.assertIn("--n2c-token epics-services", err)
        code, _, err, _ = self.cli(
            "--olog", "smi", "tags", fake=FakeTransport((403, '{"error":"forbidden"}'))
        )
        self.assertEqual(code, 1)
        self.assertIn("lacks the Olog.Read role", err)
        self.assertNotIn(
            "--direct", err
        )  # a refused role is not a reason to go round it

    def test_get_reports_a_token_problem_as_it_is_and_not_as_a_missing_entry(self):
        code, _, err, fake = self.cli(
            "--olog",
            "smi",
            "get",
            "5",
            fake=FakeTransport((403, '{"error":"forbidden"}')),
        )
        self.assertEqual(code, 1)
        self.assertIn("lacks the Olog.Read role", err)
        self.assertNotIn("answers 500", err)
        self.token_file.unlink()
        code, _, err, fake = self.cli("--olog", "smi", "get", "5")
        self.assertEqual((code, fake.calls), (1, []))
        self.assertIn("token missing", err)
        self.assertNotIn("answers 500", err)

    def test_a_redirect_is_still_not_followed(self):
        code, _, err, fake = self.cli(
            "--olog", "smi", "tags", fake=FakeTransport((302, "moved"))
        )
        self.assertEqual((code, len(fake.calls)), (2, 1))
        self.assertIn("answered HTTP 302 instead of 2xx", err)

    def test_an_error_page_from_the_token_route_is_not_printed(self):
        echo = (
            f"<h1>Bad request</h1><b>description</b>Authorization: Bearer {self.token}"
        )
        for status in (400, 404, 500):
            with self.subTest(status=status):
                code, out, err, _ = self.cli(
                    "--olog", "smi", "tags", fake=FakeTransport((status, echo))
                )
                self.assertEqual((code, out), (2, ""))
                self.assertIn(f"Olog request failed (HTTP {status})", err)
                self.assertNotIn(self.token, err)
                self.assertNotIn("Bad request", err)
        code, _, err, _ = self.cli(
            "--olog", "smi", "get", "5", fake=FakeTransport((500, echo))
        )
        self.assertEqual(code, 2)
        self.assertIn("answers 500", err)
        self.assertNotIn(self.token, err)

    def test_the_token_is_never_printed(self):
        for argv, answer in (
            (["--olog", "smi", "tags"], js({"tag": []})),
            (["--olog", "smi", "tags"], (403, "")),
            (["--olog", "smi", "get", "5"], (500, ERROR_PAGE)),
        ):
            with self.subTest(argv=argv):
                _, out, err, _ = self.cli(*argv, fake=FakeTransport(answer))
                self.assertNotIn(self.token, out + err)

    def test_a_token_route_url_outside_the_domain_is_refused(self):
        self.site_file.write_text(TOKEN_SITE.replace(API, "evil.example.com"))
        code, _, err, fake = self.cli("--olog", "smi", "tags")
        self.assertEqual((code, fake.calls), (1, []))
        self.assertIn("OLOG_API_URL_SMI", err)

    def test_every_path_is_still_on_the_allow_list(self):
        code, _, _, fake = self.cli("--olog", "smi", "get", "1/../2")
        self.assertEqual((code, fake.calls), (2, []))


class Tables(Base):
    def test_logbooks_tags_and_properties_tables(self):
        logbooks = js(
            {
                "logbook": [
                    {"name": "Operations", "owner": "ops", "state": "Active", "id": 1},
                    {"name": "Tab\tName", "state": "Inactive", "id": 2, "owner": None},
                ]
            }
        )
        _, out, _, _ = self.cli("logbooks", fake=FakeTransport(logbooks))
        self.assertEqual(
            out,
            "name\towner\tstate\tid\nOperations\tops\tActive\t1\nTab\\tName\t\tInactive\t2\n",
        )
        _, out, _, _ = self.cli(
            "logbooks",
            fake=FakeTransport(
                js(
                    {
                        "logbook": {
                            "name": "Only",
                            "owner": "o",
                            "state": "Active",
                            "id": 7,
                        }
                    }
                )
            ),
        )
        self.assertEqual(out, "name\towner\tstate\tid\nOnly\to\tActive\t7\n")
        _, out, _, _ = self.cli(
            "tags",
            fake=FakeTransport(
                js({"tag": [{"name": "Start Shift", "state": "Active", "id": 3}]})
            ),
        )
        self.assertEqual(out, "name\tstate\tid\nStart Shift\tActive\t3\n")
        props = js(
            {
                "property": [
                    {"name": "Shift", "attributes": {"Type": "y", "Id": "x"}, "id": 4},
                    {"name": "Plain", "id": 5},
                    {"name": "N", "attributes": None, "id": 6},
                ]
            }
        )
        _, out, _, _ = self.cli("properties", fake=FakeTransport(props))
        self.assertEqual(
            out, "name\tattributes\tid\nShift\tId,Type\t4\nPlain\t\t5\nN\t\t6\n"
        )

    def test_json_prints_the_answer_pretty(self):
        _, out, _, _ = self.cli(
            "--json", "tags", fake=FakeTransport(js({"tag": [{"name": "é"}]}))
        )
        self.assertEqual(
            out,
            json.dumps({"tag": [{"name": "é"}]}, indent=2, ensure_ascii=False) + "\n",
        )

    def test_search_table_one_line_per_entry_with_text_cut_and_cleaned(self):
        _, out, err, _ = self.cli(
            "search", fake=FakeTransport(xml_count(2), js([ENTRY, OTHER]))
        )
        lines = out.split("\n")
        self.assertEqual(lines[0], "id\tcreated (UTC)\towner\tlogbooks\ttags\ttext")
        first = lines[1].split("\t")
        self.assertEqual(
            first[:5],
            ["1001", "2026-10-14T17:46:40Z", "alice", "Operations,B", "Start Shift"],
        )
        # tab and CR become spaces; only the first line is shown
        self.assertEqual(first[5], "First line with tab ")
        self.assertEqual(lines[2], "1002\t2026-10-14T17:48:20Z\t\tSolo\t\t")
        self.assertEqual(err, "# entries 1-2 of 2, newest first\n")

    def test_search_text_is_cut_at_120_characters(self):
        entry = dict(ENTRY, description="y" * 300)
        _, out, _, _ = self.cli("search", fake=FakeTransport(xml_count(1), js([entry])))
        self.assertEqual(out.split("\n")[1].split("\t")[5], "y" * 120)

    def test_search_says_where_the_page_is_and_how_to_get_the_next(self):
        _, _, err, _ = self.cli(
            "search",
            "--limit",
            "5",
            "--page",
            "2",
            fake=FakeTransport(xml_count(12), js([ENTRY, OTHER])),
        )
        self.assertEqual(
            err, "# entries 6-7 of 12, newest first; --page 3 for the next 5\n"
        )

    def test_search_with_json_prints_the_answer(self):
        _, out, _, _ = self.cli(
            "search", "--json", fake=FakeTransport(xml_count(1), js([ENTRY]))
        )
        self.assertEqual(json.loads(out), [ENTRY])

    def test_search_with_no_match_makes_one_request_and_says_so(self):
        code, out, err, fake = self.cli("search", fake=FakeTransport(xml_count(0)))
        self.assertEqual(
            (code, out, err, len(fake.calls)), (0, "", "# 0 entries match\n", 1)
        )
        _, out, _, _ = self.cli("search", "--json", fake=FakeTransport(xml_count(0)))
        self.assertEqual(out, "[]\n")

    def test_search_past_the_last_page_says_so(self):
        _, out, err, _ = self.cli(
            "search", "--page", "9", fake=FakeTransport(xml_count(2), js([]))
        )
        self.assertEqual(
            (out, err), ("", "# no entries on page 9: 2 match, 20 per page\n")
        )
        _, out, _, _ = self.cli(
            "search",
            "--page",
            "9",
            "--json",
            fake=FakeTransport(xml_count(2), (200, "")),
        )
        self.assertEqual(out, "[]\n")

    def test_a_single_entry_object_counts_as_a_list_of_one(self):
        _, out, _, _ = self.cli(
            "search", "--limit", "1", fake=FakeTransport(xml_count(2), js(ENTRY))
        )
        self.assertEqual(len(out.strip().split("\n")), 2)

    def test_count_prints_the_number(self):
        self.assertEqual(
            self.cli("count", fake=FakeTransport(xml_count(42)))[1], "42\n"
        )

    def test_get_prints_the_entry_in_full(self):
        _, out, _, _ = self.cli("get", "1001", fake=FakeTransport(js(FULL)))
        self.assertEqual(
            out,
            "id: 1001\ncreated: 2026-10-14T17:46:40Z\nmodified: 2026-10-14T18:03:19Z\nowner: alice\nsource: web\n"
            "level: Info\nlogbooks: Operations\ntags: T1, T2\nproperties: Shift(Id=77481, Num=3, Ok=true); Plain()\n"
            "attachments: 1\n\nLine one\nLine two\n",
        )
        _, out, _, _ = self.cli("get", "1001", "--json", fake=FakeTransport(js(FULL)))
        self.assertEqual(json.loads(out), FULL)

    def test_attachments_table_and_json(self):
        _, out, _, _ = self.cli(
            "attachments", "1001", fake=FakeTransport((200, ATTACHMENTS))
        )
        base = f"https://{ACC}/Olog/resources/attachments/1001/"
        self.assertEqual(
            out,
            f"file\tcontent type\tbytes\turl\na & b <1>.png\timage/png\t1234\t{base}a%20%26%20b%20%3C1%3E.png\n"
            f"x y.txt\ttext/plain\t5\t{base}x%20y.txt\n",
        )
        _, out, _, _ = self.cli(
            "attachments", "1001", "--json", fake=FakeTransport((200, ATTACHMENTS))
        )
        self.assertEqual(
            json.loads(out)[1],
            {
                "fileName": "x y.txt",
                "contentType": "text/plain",
                "fileSize": 5,
                "url": f"{base}x%20y.txt",
            },
        )

    def test_no_attachments(self):
        code, out, err, _ = self.cli(
            "attachments", "1", fake=FakeTransport((200, "<attachments/>"))
        )
        self.assertEqual((code, out, err), (0, "", "# entry 1 has no attachments\n"))
        self.assertEqual(
            self.cli(
                "attachments",
                "1",
                "--json",
                fake=FakeTransport((200, "<attachments/>")),
            )[1],
            "[]\n",
        )


class Refusals(Base):
    def test_bad_arguments_exit_2_and_make_no_request(self):
        cases = [
            (["count", "--since", "2026-10-24"], "time must be RFC3339"),
            (["count", "--since", "2026-13-40T00:00:00Z"], "invalid time"),
            (
                [
                    "count",
                    "--since",
                    "2026-10-25T00:00:00Z",
                    "--until",
                    "2026-10-24T00:00:00Z",
                ],
                "--since must not be after --until",
            ),
            (
                ["count", "--tag", "a", "--text", "b"],
                "use at most one of --tag, --text and --owner",
            ),
            (["count", "--logbook"], "--logbook needs a value"),
            (
                ["count", "--logbook", ""],
                "--logbook must be 1-200 printable characters",
            ),
            (
                ["count", "--logbook", "x\ty"],
                "--logbook must be 1-200 printable characters",
            ),
            (["count", "--logbook", "x" * 201], "must be 1-200 printable characters"),
            (
                ["count", "--attr", "novalue"],
                "--attr must look like PROPERTY.ATTRIBUTE=VALUE",
            ),
            (["count", "--attr", "a/b.c=1"], "--attr must look like"),
            (["count", "--bogus"], "unknown option: --bogus"),
            (["count", "x"], "Usage: olog.py"),
            (["search", "--limit", "201"], "--limit cannot exceed 200"),
            (["search", "--limit", "1000"], "--limit cannot exceed 200"),
            (["search", "--limit", "0"], "--limit needs a positive integer"),
            (["search", "--limit", "abc"], "--limit needs a positive integer"),
            (["search", "--page", "0"], "--page needs a positive integer"),
            (
                ["search", "--sort", "bogus"],
                "--sort must be created, modified or eventStart",
            ),
            (["--olog", "BAD", "tags"], "--olog needs a name such as acc or csx"),
            (["--olog", "bogus", "tags"], "unknown olog 'bogus'"),
            (["--olog"], "--olog needs a value"),
            (
                ["tags", "--limit", "5"],
                "filters, --limit, --page and --sort only apply to count and search",
            ),
            (["get", "--logbook", "x", "1"], "only apply to count and search"),
            (["get", "0"], "ID must be a positive integer"),
            (["get", "abc"], "ID must be a positive integer"),
            (["get"], "Usage: olog.py"),
            (["get", "1", "2"], "Usage: olog.py"),
            (["attachments", "x"], "ID must be a positive integer"),
            (["ologs", "x"], "Usage: olog.py"),
            (["bogus"], "Unknown command: bogus"),
        ]
        for argv, text in cases:
            with self.subTest(argv=argv):
                code, _, err, fake = self.cli(*argv)
                self.assertEqual(code, 2)
                self.assertIn(text, err)
                self.assertEqual(fake.calls, [])

    def test_help_and_no_command_print_the_usage_and_exit_0(self):
        self.site_file.unlink()
        for argv in ([], ["--help"], ["count", "--help"], ["--json"]):
            with self.subTest(argv=argv):
                code, out, _, fake = self.cli(*argv)
                self.assertEqual(code, 0)
                self.assertIn("Usage: olog.py", out)
                self.assertEqual(fake.calls, [])

    def test_a_site_url_outside_the_domain_is_refused(self):
        self.site_file.write_text(
            SITE.replace("olog-acc.example.nsls2.bnl.gov", "evil.example.com")
        )
        code, _, err, fake = self.cli("tags")
        self.assertEqual(code, 1)
        self.assertIn("OLOG_URL", err)
        self.assertEqual(fake.calls, [])

    def test_only_the_approved_paths_are_allowed(self):
        good = [
            "/resources/logbooks",
            "/resources/tags",
            "/resources/properties",
            "/resources/logs",
            "/resources/logs/12",
            "/resources/attachments/7",
        ]
        bad = [
            "/resources/logs/0",
            "/resources/logs/abc",
            "/resources/admin",
            "/other",
            "/resources/logs/1/2",
            "/resources/attachments/x",
        ]
        for path in good:
            self.assertTrue(any(p.fullmatch(path) for p in olog.PATHS), path)
        for path in bad:
            self.assertFalse(any(p.fullmatch(path) for p in olog.PATHS), path)


class Failures(Base):
    def test_http_errors_say_what_the_server_said_and_exit_2(self):
        cases = [
            (
                (500, ERROR_PAGE),
                "HTTP 500): HTTP Status 500 - Internal Error (The server encountered an internal error)",
            ),
            ((404, "plain text not found"), "HTTP 404): plain text not found"),
            ((403, ""), "HTTP 403): no error text"),
        ]
        for answer, text in cases:
            with self.subTest(answer=answer):
                code, out, err, fake = self.cli("count", fake=FakeTransport(answer))
                self.assertEqual((code, out, len(fake.calls)), (2, "", 1))
                self.assertIn("olog.py: Olog request failed (", err)
                self.assertIn(text, err)

    def test_a_redirect_is_not_followed_and_is_not_an_empty_answer(self):
        code, _, err, _ = self.cli("count", fake=FakeTransport((302, "moved")))
        self.assertEqual(code, 2)
        self.assertIn("answered HTTP 302 instead of 2xx", err)

    def test_a_failed_connection_exits_2(self):
        code, _, err, _ = self.cli("count", fake=FakeTransport("refused"))
        self.assertEqual(code, 2)
        self.assertIn("Olog request failed: Could not reach", err)

    def test_an_answer_over_two_mebibytes_is_refused(self):
        code, _, err, _ = self.cli(
            "count", fake=FakeTransport((200, "x" * (2 * 2**20 + 1)))
        )
        self.assertEqual(code, 2)
        self.assertIn("exceeded the 2048 KiB cap", err)

    def test_an_answer_without_a_count_is_refused(self):
        code, _, err, _ = self.cli("count", fake=FakeTransport((200, "no count here")))
        self.assertEqual((code, "did not return a match count" in err), (2, True))

    def test_a_missing_entry_is_explained(self):
        code, _, err, _ = self.cli("get", "999", fake=FakeTransport((500, ERROR_PAGE)))
        self.assertEqual(code, 2)
        self.assertIn("for an ID that does not exist the server answers 500", err)

    def test_an_answer_that_is_not_json_is_reported_not_a_traceback(self):
        code, _, err, _ = self.cli("logbooks", fake=FakeTransport((200, "not json")))
        self.assertEqual(code, 2)
        self.assertIn("did not return JSON", err)


class StartUp(unittest.TestCase):
    def test_help_loads_nothing_heavy(self):
        code = (
            "import runpy, sys; sys.argv = sys.argv[1:]\n"
            "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\n"
            "except SystemExit:\n    pass\n"
            "print(sorted(m for m in ('asyncio', 'zoneinfo', 'websockets', 'urllib.request', 'http.client', 'ssl') if m in sys.modules))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(_SKILL / "scripts" / "olog.py"), "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["[]"], result.stderr)


@unittest.skipUnless(shutil.which("uv"), "uv is not installed")
class Wrapper(unittest.TestCase):
    def test_olog_sh_runs_olog_py(self):
        result = subprocess.run(
            [str(_SKILL / "scripts" / "olog.sh"), "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage: olog.py", result.stdout)

    def test_the_scripts_are_executable(self):
        for name in ("olog.py", "olog.sh"):
            self.assertTrue(os.access(_SKILL / "scripts" / name, os.X_OK), name)


if __name__ == "__main__":
    unittest.main()
