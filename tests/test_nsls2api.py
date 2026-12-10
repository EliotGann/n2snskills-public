"""Tests for skills/nsls2api/scripts/nsls2api.py (and its nsls2api.sh wrapper).

nsls2api.py is called in the same process with a made-up site file and a fake transport and clock that record the
requests. The expected requests are those of the bash script it replaced, checked against it with a stub curl
before it was removed (62 commands). No network, no credentials, standard library only:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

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

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("nsls2api.py needs Python 3.11 or newer")

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "nsls2api"
_spec = importlib.util.spec_from_file_location(
    "nsls2api_under_test", _SKILL / "scripts" / "nsls2api.py"
)
api = importlib.util.module_from_spec(_spec)
sys.modules["nsls2api_under_test"] = api
_spec.loader.exec_module(api)

SITE = "NSLS2API_URL=https://api.example.bnl.gov\n"
HOST = "api.example.bnl.gov"
OK = (200, '{"a":1,"b":[1,2]}')


class FakeClock:
    def __init__(self):
        self.now = 1_794_000_000 * 10**9
        self.sleeps: list[float] = []

    def now_ns(self) -> int:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += int(seconds * 1e9)


class FakeTransport:
    """Answers from a list, one answer per call, the last one repeated. A string answer is a failed connection."""

    def __init__(self, *answers):
        self.answers = answers or (OK,)
        self.calls: list[tuple[str, dict]] = []
        self.timeouts: list[float] = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers))
        self.timeouts.append(timeout)
        answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        if isinstance(answer, str):
            raise ConnectionError(answer)
        if isinstance(answer, Exception):
            raise answer
        return answer[0], answer[1].encode(), {}

    def request(self, index: int = 0):
        parts = urllib.parse.urlsplit(self.calls[index][0])
        return (
            parts.netloc,
            parts.path,
            sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True)),
        )


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="api-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.site_file = self.root / "nsls2.env"
        self.site_file.write_text(SITE)
        self.clock = FakeClock()

    def cli(self, *argv: str, fake: FakeTransport | None = None):
        fake = fake or FakeTransport()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = api.run(
                list(argv), site_file=self.site_file, transport=fake, clock=self.clock
            )
        return code, out.getvalue(), err.getvalue(), fake


class Requests(Base):
    def test_each_command_makes_the_request_the_bash_script_made(self):
        cases = [
            (["stats"], "/v1/stats", []),
            (["about"], "/v1/about", []),
            (["beamlines"], "/v1/beamlines", []),
            (["openapi"], "/openapi.json", []),
            (["beamline", "smi"], "/v1/beamline/smi", []),
            (["detectors", "smi"], "/v1/beamline/smi/detectors", []),
            (["services", "smi"], "/v1/beamline/smi/services", []),
            (["directory-skeleton", "smi"], "/v1/beamline/smi/directory-skeleton", []),
            (["facility-cycles", "nsls2"], "/v1/facility/nsls2/cycles", []),
            (["current-cycle", "nsls2"], "/v1/facility/nsls2/cycles/current", []),
            (
                ["cycle-proposals", "nsls2", "2026-2"],
                "/v1/facility/nsls2/cycle/2026-2/proposals",
                [],
            ),
            (
                ["cycle-details", "nsls2", "2026-2"],
                "/v1/facility/nsls2/cycle/2026-2/details",
                [],
            ),
            (["proposal", "12345"], "/v1/proposal/12345", []),
            (["proposal-users", "12345"], "/v1/proposal/12345/users", []),
            (["proposal-pi", "12345"], "/v1/proposal/12345/principal-investigator", []),
            (["proposal-usernames", "12345"], "/v1/proposal/12345/usernames", []),
            (["proposal-directories", "12345"], "/v1/proposal/12345/directories", []),
            (["proposal-by-saf", "99"], "/v1/proposal/saf/99", []),
            (["recent-proposals", "5"], "/v1/proposals/recent/5", []),
            (
                ["recent-proposals", "5", "--beamline", "smi"],
                "/v1/proposals/recent/5",
                [("beamline", "smi")],
            ),
            (["commissioning"], "/v1/proposals/commissioning", []),
            (
                ["commissioning", "--beamline", "smi", "--facility", "nsls2"],
                "/v1/proposals/commissioning",
                [("beamline", "smi"), ("facility", "nsls2")],
            ),
            (["person-username", "jdoe"], "/v1/person/username/jdoe", []),
            (["data-session", "jdoe"], "/v1/data-session/jdoe", []),
            (
                ["person-email", "j.doe+x@bnl.gov"],
                "/v1/person/email/j.doe%2Bx%40bnl.gov",
                [],
            ),
        ]
        for argv, path, params in cases:
            with self.subTest(argv=argv):
                code, _, err, fake = self.cli(*argv)
                self.assertEqual(code, 0, err)
                self.assertEqual(len(fake.calls), 1)
                self.assertEqual(fake.request(), (HOST, path, sorted(params)))

    def test_no_credential_is_ever_sent_and_json_is_asked_for(self):
        _, _, _, fake = self.cli("stats")
        self.assertEqual(fake.calls[0][1], {"Accept": "application/json"})

    def test_the_answer_is_pretty_printed(self):
        _, out, _, _ = self.cli(
            "stats", fake=FakeTransport((200, '{"b":[1,2],"a":"é"}'))
        )
        self.assertEqual(
            out,
            json.dumps({"b": [1, 2], "a": "é"}, indent=2, ensure_ascii=False) + "\n",
        )

    def test_an_answer_that_is_not_json_is_printed_as_it_is_and_an_empty_one_prints_nothing(
        self,
    ):
        self.assertEqual(
            self.cli("stats", fake=FakeTransport((200, "plain")))[1], "plain\n"
        )
        self.assertEqual(
            self.cli("stats", fake=FakeTransport((200, "")))[1:3], ("", "")
        )


class Refusals(Base):
    def test_bad_arguments_exit_2_make_no_request_and_do_not_read_the_site_file(self):
        self.site_file.unlink()
        cases = [
            (["stats", "x"], "Usage: nsls2api.py"),
            (["beamline"], "Usage: nsls2api.py"),
            (["cycle-details", "nsls2"], "Usage: nsls2api.py"),
            (["recent-proposals"], "Usage: nsls2api.py"),
            (["bogus"], "Unknown command: bogus"),
            (["beamline", "a b"], "invalid beamline name: a b"),
            (["beamline", "../x"], "invalid beamline name: ../x"),
            (["beamline", "-x"], "invalid beamline name: -x"),
            (["proposal", "abc"], "invalid proposal id: abc"),
            (["proposal", "12345678901"], "invalid proposal id"),
            (["proposal-by-saf", "x"], "invalid SAF id: x"),
            (["recent-proposals", "x"], "invalid count: x"),
            (["recent-proposals", "5", "--beamline"], "--beamline needs a value"),
            (["recent-proposals", "5", "--bogus", "x"], "unknown option: --bogus"),
            (
                ["recent-proposals", "5", "--facility", "x"],
                "unknown option: --facility",
            ),
            (["commissioning", "x"], "unknown option: x"),
            (["commissioning", "--facility"], "--facility needs a value"),
            (["person-email", "bad"], "invalid e-mail: bad"),
            (["person-email", "a b@x.gov"], "invalid e-mail"),
            (["person-username", "a/b"], "invalid username: a/b"),
        ]
        for argv, text in cases:
            with self.subTest(argv=argv):
                code, _, err, fake = self.cli(*argv)
                self.assertEqual(code, 2)
                self.assertIn(text, err)
                self.assertEqual(fake.calls, [])

    def test_help_needs_no_site_file(self):
        self.site_file.unlink()
        for argv in (["--help"], ["-h"], []):
            with self.subTest(argv=argv):
                code, out, _, fake = self.cli(*argv)
                self.assertEqual(code, 0)
                self.assertIn("COMMAND [arguments]", out)
                self.assertEqual(fake.calls, [])

    def test_a_site_url_that_is_not_a_bare_https_host_under_bnl_gov_is_refused(self):
        for url in (
            "https://api.example.com",
            "http://api.example.bnl.gov",
            "https://api.example.bnl.gov/v1",
            "https://api.example.bnl.gov:8443",
            "https://api.example.bnl.gov.evil.com",
        ):
            with self.subTest(url=url):
                self.site_file.write_text(f"NSLS2API_URL={url}\n")
                code, _, err, fake = self.cli("stats")
                self.assertEqual(code, 1)
                self.assertIn("NSLS2API_URL", err)
                self.assertEqual(fake.calls, [])

    def test_a_missing_site_file_or_key_is_reported(self):
        self.site_file.write_text("OTHER=x\n")
        self.assertIn("NSLS2API_URL is not set", self.cli("stats")[2])
        self.site_file.unlink()
        self.assertIn("is missing", self.cli("stats")[2])

    def test_only_the_approved_paths_are_allowed(self):
        patterns = api.allowed_paths()
        good = [
            "/v1/stats",
            "/openapi.json",
            "/v1/beamline/smi/detectors",
            "/v1/person/email/a%40b.gov",
            "/v1/proposals/recent/5",
        ]
        bad = [
            "/v1/admin",
            "/v1/beamline/smi/../x",
            "/v1/beamline//detectors",
            "/v1/proposal/abc",
            "/other",
            "/v1/stats/x",
        ]
        for path in good:
            self.assertTrue(any(p.fullmatch(path) for p in patterns), path)
        for path in bad:
            self.assertFalse(any(p.fullmatch(path) for p in patterns), path)


class Failures(Base):
    def test_a_4xx_or_5xx_answer_says_so_with_the_detail_and_exits_1(self):
        cases = [
            ((404, '{"detail":"Not found"}'), "HTTP 404 from the API.\nNot found\n"),
            (
                (422, '{"detail":[{"loc":["x"],"msg":"bad"}]}'),
                'HTTP 422 from the API.\n[{"loc":["x"],"msg":"bad"}]\n',
            ),
            ((400, "plain text body"), "HTTP 400 from the API.\nplain text body\n"),
            ((403, ""), "HTTP 403 from the API.\n"),
            ((302, "moved"), "HTTP 302 from the API.\nmoved\n"),
            ((500, "oops"), "HTTP 500 from the API.\noops\n"),
        ]
        for answer, text in cases:
            with self.subTest(answer=answer):
                code, out, err, fake = self.cli("stats", fake=FakeTransport(answer))
                self.assertEqual((code, out, err), (1, "", text))
                self.assertEqual(len(fake.calls), 1)  # stats is not retried

    def test_only_the_first_500_characters_of_a_body_are_shown(self):
        _, _, err, _ = self.cli("stats", fake=FakeTransport((400, "x" * 2000)))
        self.assertEqual(err, "HTTP 400 from the API.\n" + "x" * 500 + "\n")

    def test_a_failed_connection_and_a_time_out_exit_1(self):
        code, _, err, _ = self.cli("stats", fake=FakeTransport("refused"))
        self.assertEqual(code, 1)
        self.assertIn("Could not reach api.example.bnl.gov: refused", err)
        code, _, err, _ = self.cli("stats", fake=FakeTransport(TimeoutError()))
        self.assertEqual(code, 1)
        self.assertIn("timed out", err)

    def test_the_person_routes_are_tried_up_to_three_times_one_second_apart(self):
        for argv in (
            ["person-username", "jdoe"],
            ["data-session", "jdoe"],
            ["person-email", "a@b.gov"],
        ):
            with self.subTest(argv=argv):
                self.clock.sleeps.clear()
                fake = FakeTransport((500, "a"), (500, "b"), (200, '{"ok":true}'))
                code, out, _, _ = self.cli(*argv, fake=fake)
                self.assertEqual((code, len(fake.calls)), (0, 3))
                self.assertEqual(json.loads(out), {"ok": True})
                self.assertEqual([s for s in self.clock.sleeps if s >= 1], [1, 1])

    def test_three_failures_report_the_last_one(self):
        fake = FakeTransport((500, "a"), (500, "b"), (500, "c"))
        code, _, err, _ = self.cli("person-username", "jdoe", fake=fake)
        self.assertEqual((code, len(fake.calls)), (1, 3))
        self.assertIn("c", err)

    def test_failed_connections_are_retried_too(self):
        fake = FakeTransport("refused", "refused", (200, '{"ok":1}'))
        self.assertEqual(self.cli("data-session", "jdoe", fake=fake)[0], 0)
        self.assertEqual(len(fake.calls), 3)
        fake = FakeTransport("refused")
        code, _, err, _ = self.cli("person-username", "jdoe", fake=fake)
        self.assertEqual((code, len(fake.calls)), (1, 3))
        self.assertIn("Could not reach", err)

    def test_a_4xx_answer_is_never_retried(self):
        fake = FakeTransport((404, '{"detail":"no"}'))
        code, _, _, _ = self.cli("person-email", "a@b.gov", fake=fake)
        self.assertEqual((code, len(fake.calls)), (1, 1))

    def test_a_request_is_limited_to_thirty_seconds_as_the_bash_script_did(self):
        _, _, _, fake = self.cli("stats")
        self.assertEqual(fake.timeouts, [30])
        fake = FakeTransport((500, "a"), (200, "{}"))
        self.cli("person-username", "jdoe", fake=fake)
        self.assertEqual(fake.timeouts, [30, 30])

    def test_a_3xx_or_4xx_status_whose_body_was_cut_short_is_an_answer_not_a_retry(
        self,
    ):
        for seen in (302, 404):
            with self.subTest(seen=seen):
                fake = FakeTransport(api.lib.AnswerCutShort("cut", seen))
                code, _, err, _ = self.cli("person-username", "jdoe", fake=fake)
                self.assertEqual((code, len(fake.calls)), (1, 1))
                self.assertIn(f"the API had answered HTTP {seen}.", err)
                self.assertNotIn("Could not reach", err)
        fake = FakeTransport(api.lib.BodyTimeout(404))
        code, _, err, _ = self.cli("data-session", "jdoe", fake=fake)
        self.assertEqual((code, len(fake.calls)), (1, 1))
        self.assertIn("timed out", err)
        self.assertIn("HTTP 404", err)

    def test_a_2xx_or_5xx_status_whose_body_was_cut_short_is_retried(self):
        for seen in (200, 502):
            with self.subTest(seen=seen):
                fake = FakeTransport(api.lib.AnswerCutShort("cut", seen))
                code, _, err, _ = self.cli("person-username", "jdoe", fake=fake)
                self.assertEqual((code, len(fake.calls)), (1, 3))
                self.assertIn(f"HTTP {seen}", err)
        fake = FakeTransport(api.lib.AnswerCutShort("cut", 200), (200, '{"ok":1}'))
        self.assertEqual(self.cli("person-username", "jdoe", fake=fake)[0], 0)

    def test_other_routes_are_not_retried(self):
        fake = FakeTransport((500, "oops"), (200, "{}"))
        code, _, _, _ = self.cli("stats", fake=fake)
        self.assertEqual((code, len(fake.calls)), (1, 1))


class StartUp(unittest.TestCase):
    def test_help_loads_nothing_heavy(self):
        code = (
            "import runpy, sys; sys.argv = sys.argv[1:]\n"
            "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\n"
            "except SystemExit:\n    pass\n"
            "print(sorted(m for m in ('asyncio', 'zoneinfo', 'websockets', 'urllib.request', 'http.client', 'ssl') if m in sys.modules))"
        )
        script = str(_SKILL / "scripts" / "nsls2api.py")
        result = subprocess.run(
            [sys.executable, "-c", code, script, "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["[]"], result.stderr)


@unittest.skipUnless(shutil.which("uv"), "uv is not installed")
class Wrapper(unittest.TestCase):
    def test_nsls2api_sh_runs_nsls2api_py(self):
        result = subprocess.run(
            [str(_SKILL / "scripts" / "nsls2api.sh"), "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("COMMAND [arguments]", result.stdout)

    def test_the_scripts_are_executable(self):
        for name in ("nsls2api.py", "nsls2api.sh"):
            self.assertTrue(os.access(_SKILL / "scripts" / name, os.X_OK), name)


if __name__ == "__main__":
    unittest.main()
