"""Tests for skills/mimir-metrics/scripts/mimir.py (and its mimir.sh wrapper).

mimir.py is called in the same process with a made-up site file, an unexpired made-up token and a fake transport
that records the request. The expected requests are those of the bash script it replaced, checked against it with a
stub curl before it was removed. No network, no real credentials, standard library only:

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
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("mimir.py needs Python 3.11 or newer")

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "mimir-metrics"
_spec = importlib.util.spec_from_file_location(
    "mimir_under_test", _SKILL / "scripts" / "mimir.py"
)
mimir = importlib.util.module_from_spec(_spec)
sys.modules["mimir_under_test"] = (
    mimir  # dataclasses and NamedTuple look their module up by name
)
_spec.loader.exec_module(mimir)

SITE = """\
MIMIR_URL=https://mimir.example.nsls2.bnl.gov
PROMETHEUS_NETENG_URL=https://neteng.example.nsls2.bnl.gov
MIMIR_ROLE=Metrics.Read
MIMIR_AGENTS_URL=https://mimir-agents.example.nsls2.bnl.gov
MIMIR_AGENTS_ROLE=AgentAudit.Read
OBS_TOKEN_SUBPATH=observability/token
OBS_TOKEN_HELPER=token-helper.sh
OBS_SCOPE=access_as_user
"""
OK = '{"status":"success","data":["a","b"]}'
MIMIR = ("mimir.example.nsls2.bnl.gov", "/prometheus/api/v1")
NETENG = ("neteng.example.nsls2.bnl.gov", "/api/v1")
AGENTS = ("mimir-agents.example.nsls2.bnl.gov", "/prometheus/api/v1")


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


class FakeTransport:
    def __init__(self, status: int = 200, body: str = OK, headers: dict | None = None):
        self.status, self.body, self.headers = status, body, headers or {}
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers))
        return self.status, self.body.encode(), self.headers

    def request(self) -> tuple[str, str, list[tuple[str, str]]]:
        parts = urllib.parse.urlsplit(self.calls[0][0])
        return (
            parts.netloc,
            parts.path,
            sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True)),
        )


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="mimir-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.site_file = self.root / "nsls2.env"
        self.site_file.write_text(SITE)
        creds = self.root / "creds" / "observability"
        creds.mkdir(parents=True)
        self.token = f"{_b64({'alg': 'none'})}.{_b64({'exp': time.time() + 3600})}.sig"
        (creds / "token").write_text(self.token)
        self.token_file = creds / "token"
        patcher = mock.patch.dict(
            os.environ, {"N2SN_CREDS_DIR": str(self.root / "creds")}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, *argv: str, fake: FakeTransport | None = None):
        fake = fake or FakeTransport()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mimir.run(list(argv), site_file=self.site_file, transport=fake)
        return code, out.getvalue(), err.getvalue(), fake


class Requests(Base):
    def test_each_command_makes_the_request_the_bash_script_made(self):
        cases = [
            (["labels"], MIMIR, "/labels", []),
            (
                ["labels", "2026-01-01T00:00:00Z"],
                MIMIR,
                "/labels",
                [("start", "2026-01-01T00:00:00Z")],
            ),
            (["labels", "", "1700000000"], MIMIR, "/labels", [("end", "1700000000")]),
            (["query", "up"], MIMIR, "/query", [("query", "up")]),
            (
                ["query", 'up{a="b"}', "1700000000"],
                MIMIR,
                "/query",
                [("query", 'up{a="b"}'), ("time", "1700000000")],
            ),
            (["query", ""], MIMIR, "/query", [("query", "")]),
            (
                ["range", "up", "1", "2", "30s", "1000"],
                MIMIR,
                "/query_range",
                [
                    ("end", "2"),
                    ("limit", "1000"),
                    ("query", "up"),
                    ("start", "1"),
                    ("step", "30s"),
                ],
            ),
            (
                ["range", "up", "1", "2", "30s"],
                MIMIR,
                "/query_range",
                [("end", "2"), ("query", "up"), ("start", "1"), ("step", "30s")],
            ),
            (
                ["exemplars", "up", "1", "2"],
                MIMIR,
                "/query_exemplars",
                [("end", "2"), ("query", "up"), ("start", "1")],
            ),
            (
                ["series", "up", "1", "2"],
                MIMIR,
                "/series",
                [("end", "2"), ("match[]", "up"), ("start", "1")],
            ),
            (["values", "job"], MIMIR, "/label/job/values", []),
            (
                ["values", "job", "1", "2"],
                MIMIR,
                "/label/job/values",
                [("end", "2"), ("start", "1")],
            ),
            (["metadata"], MIMIR, "/metadata", []),
            (
                ["metadata", "up", "5"],
                MIMIR,
                "/metadata",
                [("limit", "5"), ("metric", "up")],
            ),
            (["metadata", "", "5"], MIMIR, "/metadata", [("limit", "5")]),
            (["buildinfo"], MIMIR, "/status/buildinfo", []),
            (["card-names"], MIMIR, "/cardinality/label_names", []),
            (
                ["card-names", '{job="x"}', "active", "20"],
                MIMIR,
                "/cardinality/label_names",
                [
                    ("count_method", "active"),
                    ("limit", "20"),
                    ("selector", '{job="x"}'),
                ],
            ),
            (
                ["card-values", "job"],
                MIMIR,
                "/cardinality/label_values",
                [("label_names[]", "job")],
            ),
            (
                ["card-values", "job", "instance"],
                MIMIR,
                "/cardinality/label_values",
                [("label_names[]", "instance"), ("label_names[]", "job")],
            ),
            (
                ["card-values", "job", "--", '{a="b"}', "active", "20"],
                MIMIR,
                "/cardinality/label_values",
                [
                    ("count_method", "active"),
                    ("label_names[]", "job"),
                    ("limit", "20"),
                    ("selector", '{a="b"}'),
                ],
            ),
            (
                ["active-series", '{a="b"}'],
                MIMIR,
                "/cardinality/active_series",
                [("selector", '{a="b"}')],
            ),
            (
                ["--target", "neteng", "query", "up"],
                NETENG,
                "/query",
                [("query", "up")],
            ),
            (["--target", "neteng", "labels"], NETENG, "/labels", []),
            (["--target", "neteng", "values", "job"], NETENG, "/label/job/values", []),
            (["--target", "neteng", "buildinfo"], NETENG, "/status/buildinfo", []),
            (["--target", "mimir", "labels"], MIMIR, "/labels", []),
            (["--target", "agents", "labels"], AGENTS, "/labels", []),
            (
                ["--target", "agents", "query", "up"],
                AGENTS,
                "/query",
                [("query", "up")],
            ),
        ]
        for argv, (host, prefix), path, params in cases:
            with self.subTest(argv=argv):
                code, _, err, fake = self.cli(*argv)
                self.assertEqual(code, 0, err)
                self.assertEqual(len(fake.calls), 1)
                self.assertEqual(fake.request(), (host, prefix + path, sorted(params)))

    def test_the_output_is_the_answer_pretty_printed_with_unicode_kept(self):
        fake = FakeTransport(body='{"a":"é ü","b":[1,2]}')
        code, out, _, _ = self.cli("labels", fake=fake)
        self.assertEqual(code, 0)
        self.assertEqual(
            out,
            json.dumps({"a": "é ü", "b": [1, 2]}, indent=2, ensure_ascii=False) + "\n",
        )

    def test_the_token_is_sent_as_a_bearer_header_and_never_printed(self):
        _, out, err, fake = self.cli("labels")
        self.assertEqual(fake.calls[0][1], {"Authorization": f"Bearer {self.token}"})
        self.assertNotIn(self.token, out + err)
        self.assertNotIn(self.token, fake.calls[0][0])


class Refusals(Base):
    def test_bad_arguments_exit_2_with_the_usage_and_make_no_request(self):
        cases = [
            (["range", "up", "1", "2"], "Usage: mimir.py"),
            (["values"], "Usage: mimir.py"),
            (["card-values"], "Usage: mimir.py"),
            (["active-series"], "Usage: mimir.py"),
            (["bogus"], "Unknown command: bogus"),
            (["--target"], "--target requires mimir, neteng or agents"),
            (
                ["--target", "other", "labels"],
                "Invalid target: other (use mimir, neteng or agents)",
            ),
            (["values", "a/b"], "invalid label name: a/b"),
            (["values", "../x"], "invalid label name"),
            (
                ["card-values", "--", "x"],
                "card-values requires at least one label name",
            ),
            (["card-values", "a b"], "invalid label name: a b"),
            (
                ["--target", "neteng", "card-names"],
                "card-names is not available on the neteng Prometheus",
            ),
            (
                ["--target", "neteng", "card-values", "x"],
                "card-values is not available",
            ),
            (
                ["--target", "neteng", "active-series", "x"],
                "active-series is not available",
            ),
            (
                ["--target", "agents", "card-names"],
                "card-names is not available on the agents Mimir",
            ),
            (
                ["--target", "agents", "buildinfo"],
                "buildinfo is not available on the agents Mimir",
            ),
        ]
        for argv, text in cases:
            with self.subTest(argv=argv):
                code, _, err, fake = self.cli(*argv)
                self.assertEqual(code, 2)
                self.assertIn(text, err)
                self.assertEqual(fake.calls, [])

    def test_help_prints_the_usage_and_needs_no_site_file_or_token(self):
        self.site_file.unlink()
        for argv in (["--help"], ["-h"], [], ["--target", "neteng", "--help"]):
            with self.subTest(argv=argv):
                code, out, _, fake = self.cli(*argv)
                self.assertEqual(code, 0)
                self.assertIn("[--target mimir|neteng|agents]", out)
                self.assertEqual(fake.calls, [])

    def test_the_neteng_refusal_comes_before_the_site_file_is_read(self):
        self.site_file.unlink()
        code, _, err, _ = self.cli("--target", "neteng", "card-names")
        self.assertEqual(code, 2)
        self.assertIn("not available", err)


class Failures(Base):
    def test_http_errors_print_the_body_and_exit_22(self):
        for status, body in (
            (400, '{"status":"error","error":"bad query"}'),
            (500, "plain text"),
            (502, ""),
        ):
            with self.subTest(status=status):
                code, out, err, _ = self.cli("labels", fake=FakeTransport(status, body))
                self.assertEqual(code, 22)
                self.assertIn(f"HTTP {status}", err)
                self.assertEqual(
                    out.strip().replace("\n", "").replace(" ", ""),
                    body.replace(" ", ""),
                )

    def test_an_error_body_served_with_http_200_exits_1(self):
        code, out, _, _ = self.cli(
            "labels", fake=FakeTransport(200, '{"status":"error","error":"bad"}')
        )
        self.assertEqual(code, 1)
        self.assertIn("bad", out)

    def test_auth_answers_name_the_role_the_scope_and_the_helper(self):
        cases = (
            (401, "", "Token rejected"),
            (403, "{}", "lacks the Metrics.Read role"),
            (403, '{"error":"insufficient_scope"}', "lacks the access_as_user scope"),
        )
        for status, body, text in cases:
            with self.subTest(status=status):
                code, _, err, _ = self.cli("labels", fake=FakeTransport(status, body))
                self.assertEqual(code, 1)
                self.assertIn(text, err)

    def test_a_missing_or_expired_token_asks_for_the_helper_and_sends_nothing(self):
        self.token_file.unlink()
        code, _, err, fake = self.cli("labels")
        self.assertEqual(code, 1)
        self.assertIn("token missing", err)
        self.assertIn("token-helper.sh", err)
        self.assertEqual(fake.calls, [])
        self.token_file.write_text(
            f"{_b64({'a': 1})}.{_b64({'exp': time.time() - 10})}.sig"
        )
        code, _, err, fake = self.cli("labels")
        self.assertIn("expired", err)
        self.assertEqual(fake.calls, [])

    def test_a_site_url_outside_the_domain_is_refused_before_any_request(self):
        self.site_file.write_text(
            SITE.replace(
                "https://mimir.example.nsls2.bnl.gov", "https://evil.example.com"
            )
        )
        code, _, err, fake = self.cli("labels")
        self.assertEqual(code, 1)
        self.assertIn("MIMIR_URL", err)
        self.assertEqual(fake.calls, [])

    def test_the_neteng_target_reads_its_own_url_key(self):
        self.site_file.write_text(
            SITE.replace(
                "PROMETHEUS_NETENG_URL=https://neteng.example",
                "OTHER=https://neteng.example",
            )
        )
        code, _, err, _ = self.cli("--target", "neteng", "labels")
        self.assertEqual(code, 1)
        self.assertIn("PROMETHEUS_NETENG_URL is not set", err)
        self.assertEqual(self.cli("labels")[0], 0)

    def test_the_agents_target_reads_its_own_url_key_and_names_its_role(self):
        self.site_file.write_text(SITE.replace("MIMIR_AGENTS_URL", "OTHER_URL"))
        code, _, err, _ = self.cli("--target", "agents", "labels")
        self.assertEqual(code, 1)
        self.assertIn("MIMIR_AGENTS_URL is not set", err)
        self.site_file.write_text(SITE)
        code, _, err, _ = self.cli(
            "--target", "agents", "labels", fake=FakeTransport(403, "{}")
        )
        self.assertNotEqual(code, 0)
        self.assertIn("AgentAudit.Read", err)

    def test_only_the_approved_paths_are_allowed(self):
        patterns = mimir.allowed_paths("/api/v1")
        good = [
            "/api/v1/query",
            "/api/v1/label/job/values",
            "/api/v1/cardinality/label_values",
            "/api/v1/status/buildinfo",
        ]
        bad = [
            "/api/v1/admin/tsdb/delete_series",
            "/api/v1/label/a/b/values",
            "/api/v1/label/../values",
            "/other",
            "/api/v1/query/x",
        ]
        for path in good:
            self.assertTrue(any(p.fullmatch(path) for p in patterns), path)
        for path in bad:
            self.assertFalse(any(p.fullmatch(path) for p in patterns), path)


class StartUp(unittest.TestCase):
    def test_help_loads_nothing_heavy(self):
        code = (
            "import runpy, sys; sys.argv = sys.argv[1:]\n"
            "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\n"
            "except SystemExit:\n    pass\n"
            "print(sorted(m for m in ('asyncio', 'zoneinfo', 'websockets', 'urllib.request') if m in sys.modules))"
        )
        script = str(_SKILL / "scripts" / "mimir.py")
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
    def test_mimir_sh_runs_mimir_py(self):
        result = subprocess.run(
            [str(_SKILL / "scripts" / "mimir.sh"), "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[--target mimir|neteng|agents]", result.stdout)

    def test_the_scripts_are_executable(self):
        for name in ("mimir.py", "mimir.sh"):
            self.assertTrue(os.access(_SKILL / "scripts" / name, os.X_OK), name)


if __name__ == "__main__":
    unittest.main()
