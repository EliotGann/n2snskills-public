"""Tests for skills/_lib/n2sn_skills.py, the code the skill scripts share.

The site file, token and client are tested with made-up files and a fake transport and clock. The real transport is
tested against a small HTTP server on 127.0.0.1 (the tests ask for `tls=False`; nothing a user can set does). No
network, no real credentials, standard library only:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import gzip
import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("n2sn_skills.py needs Python 3.11 or newer")

_LIB = Path(__file__).resolve().parents[1] / "skills" / "_lib"
_spec = importlib.util.spec_from_file_location(
    "n2sn_skills_under_test", _LIB / "n2sn_skills.py"
)
lib = importlib.util.module_from_spec(_spec)
sys.modules["n2sn_skills_under_test"] = lib
_spec.loader.exec_module(lib)

SITE = """\
# a comment
EXAMPLE_URL=https://api.example.nsls2.bnl.gov/
EXAMPLE_ROLE=Example.Read
OBS_TOKEN_SUBPATH=observability/token
OBS_TOKEN_HELPER=token-helper.sh
OBS_SCOPE=access_as_user
"""
NOW = 1_794_000_000 * 10**9
HOUR = 3600 * 10**9


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def fake_token(exp: float | None = None) -> str:
    exp = NOW / 1e9 + 3600 if exp is None else exp
    return f"{_b64({'alg': 'none'})}.{_b64({'exp': exp})}.sig"


class FakeClock:
    def __init__(self, now: int = NOW):
        self.now = now
        self.sleeps: list[float] = []

    def now_ns(self) -> int:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += int(seconds * 1e9)


class Tree(unittest.TestCase):
    """A temporary site file and token directory."""

    site = SITE

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="lib-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.site_file = self.root / "nsls2.env"
        self.site_file.write_text(self.site)
        creds = self.root / "creds" / "observability"
        creds.mkdir(parents=True)
        self.token_file = creds / "token"
        self.token_file.write_text(fake_token())
        patcher = mock.patch.dict(
            os.environ, {"N2SN_CREDS_DIR": str(self.root / "creds")}
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = FakeClock()

    def endpoint(self, **kwargs):
        return lib.endpoint(
            lib.SiteFile(self.site_file), "EXAMPLE_URL", "EXAMPLE_ROLE", **kwargs
        )

    def exit_of(self, call, *args, **kwargs) -> lib.Exit:
        with self.assertRaises(lib.Exit) as cm:
            call(*args, **kwargs)
        return cm.exception


class SiteFile(Tree):
    def test_values_urls_and_optional_keys(self):
        site = lib.SiteFile(self.site_file)
        self.assertEqual(site.url("EXAMPLE_URL"), "https://api.example.nsls2.bnl.gov")
        self.assertEqual(site.get("EXAMPLE_ROLE"), "Example.Read")
        self.assertIsNone(site.optional("NOT_THERE"))
        self.assertEqual(site.optional("EXAMPLE_ROLE"), "Example.Read")

    def test_a_missing_file_is_reported_without_guessing(self):
        self.site_file.unlink()
        exc = self.exit_of(lib.SiteFile, self.site_file)
        self.assertEqual(exc.code, 1)
        self.assertIn("is missing", exc.message)
        self.assertIn("do not guess hosts", exc.message)

    def test_a_malformed_line_is_refused(self):
        for line in ("$(touch /tmp/x)", "A=b;c", "a=b", "KEY = value", "KEY=`id`"):
            with self.subTest(line=line):
                self.site_file.write_text(SITE + line + "\n")
                self.assertIn(
                    "Malformed line", self.exit_of(lib.SiteFile, self.site_file).message
                )

    def test_a_url_must_be_https_under_the_site_domain(self):
        for url in (
            "https://evil.example.com",
            "http://api.example.nsls2.bnl.gov",
            "https://api.example.nsls2.bnl.gov.evil.com",
            "https://user@api.example.nsls2.bnl.gov",
            "https://api.example.nsls2.bnl.gov:8443",
            "https://127.0.0.1",
        ):
            with self.subTest(url=url):
                self.site_file.write_text(
                    SITE.replace("https://api.example.nsls2.bnl.gov/", url)
                )
                exc = self.exit_of(lib.SiteFile(self.site_file).url, "EXAMPLE_URL")
                self.assertIn("unexpected value", exc.message)

    def test_a_missing_key_names_the_key(self):
        exc = self.exit_of(lib.SiteFile(self.site_file).get, "NOT_THERE")
        self.assertIn("NOT_THERE is not set", exc.message)

    def test_a_role_with_odd_characters_is_refused(self):
        self.site_file.write_text(SITE.replace("Example.Read", "Put Log Read"))
        self.assertIn("unexpected value", self.exit_of(self.endpoint).message)

    def test_a_token_path_that_climbs_out_is_refused(self):
        self.site_file.write_text(SITE.replace("observability/token", "../token"))
        self.assertIn("unexpected value", self.exit_of(self.endpoint).message)

    def test_the_default_site_file_is_beside_the_skills(self):
        self.assertEqual(lib.default_site_file(), _LIB.parent / "_site" / "nsls2.env")


class EndpointAndToken(Tree):
    def test_the_endpoint_names_the_role_the_helper_and_the_token_file(self):
        where = self.endpoint()
        self.assertEqual(where.base, "https://api.example.nsls2.bnl.gov")
        self.assertEqual((where.role, where.scope), ("Example.Read", "access_as_user"))
        self.assertEqual(
            where.ask_user, "Ask the user to run token-helper.sh on the host"
        )
        self.assertEqual(
            where.token_file, self.root / "creds" / "observability" / "token"
        )

    def test_without_a_token_nothing_about_it_is_read(self):
        self.site_file.write_text("EXAMPLE_URL=https://api.example.nsls2.bnl.gov\n")
        where = self.endpoint(token=False)
        self.assertIsNone(where.token_file)

    def test_the_default_credentials_directory_follows_the_runtime_directory(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/run/user/1"}):
            os.environ.pop("N2SN_CREDS_DIR")
            self.assertEqual(
                self.endpoint().token_file,
                Path("/run/user/1/nsls2/creds/observability/token"),
            )

    def test_a_good_token_is_returned(self):
        self.assertEqual(
            lib.load_token(self.endpoint(), self.clock), self.token_file.read_text()
        )

    def test_a_missing_token_asks_for_the_helper(self):
        self.token_file.unlink()
        exc = self.exit_of(lib.load_token, self.endpoint(), self.clock)
        self.assertIn("Observability token missing", exc.message)
        self.assertIn("token-helper.sh", exc.message)
        self.assertIn("do not try to sign in yourself", exc.message)

    def test_the_label_can_be_changed(self):
        self.token_file.unlink()
        exc = self.exit_of(lib.load_token, self.endpoint(), self.clock, "Docs")
        self.assertIn("Docs token missing", exc.message)

    def test_a_token_that_is_being_rewritten_is_read_again_once(self):
        self.token_file.write_text("")
        reads = []

        def sleep(seconds):
            reads.append(seconds)
            self.token_file.write_text(fake_token())

        self.clock.sleep = sleep
        lib.load_token(self.endpoint(), self.clock)
        self.assertEqual(reads, [0.2])

    def test_an_expired_token_and_one_about_to_expire(self):
        for exp in (NOW / 1e9 - 10, NOW / 1e9 + 60):
            with self.subTest(exp=exp):
                self.token_file.write_text(fake_token(exp=exp))
                exc = self.exit_of(lib.load_token, self.endpoint(), self.clock)
                self.assertIn("expired or about to expire", exc.message)

    def test_a_token_whose_expiry_is_not_a_finite_number_is_unreadable(self):
        for exp in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(exp=exp):
                payload = (
                    base64.urlsafe_b64encode(f'{{"exp": {exp}}}'.encode())
                    .decode()
                    .rstrip("=")
                )
                self.token_file.write_text(f"{_b64({'a': 1})}.{payload}.sig")
                self.assertIn(
                    "unreadable",
                    self.exit_of(lib.load_token, self.endpoint(), self.clock).message,
                )

    def test_an_unreadable_token_is_reported_without_quoting_it(self):
        self.token_file.write_text("a.b.c")
        exc = self.exit_of(lib.load_token, self.endpoint(), self.clock)
        self.assertIn("unreadable", exc.message)
        self.assertNotIn("a.b.c", exc.message)

    def test_a_token_whose_claims_are_not_a_number_is_unreadable(self):
        for claims in ({"exp": "soon"}, {"exp": True}, {}, {"exp": [1]}):
            with self.subTest(claims=claims):
                self.token_file.write_text(f"{_b64({'a': 1})}.{_b64(claims)}.sig")
                self.assertIn(
                    "unreadable",
                    self.exit_of(lib.load_token, self.endpoint(), self.clock).message,
                )


class GitHubToken(unittest.TestCase):
    """github_env: which token a gh child process gets, and when the read-only App token file may be used."""

    APP = "ghu_" + "a" * 36
    PAT = "ghp_" + "b" * 36

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "github").mkdir()
        self.file = self.dir / "github" / "token"
        self.file.write_text(self.APP)
        self.env = {
            "N2SN_CREDS_DIR": str(self.dir),
            "PATH": "/usr/bin",
            "GH_TOKEN_NSLS2": self.PAT,
        }
        patcher = mock.patch.object(lib.time, "sleep", lambda s: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def sandbox(self, **extra):
        return dict(self.env, BWRAP_SANDBOX="bwopencode2", **extra)

    def test_a_suffix_picks_that_variable(self):
        child, source = lib.github_env("NSLS2", environ=self.env)
        self.assertEqual((child["GH_TOKEN"], source), (self.PAT, "$GH_TOKEN_NSLS2"))

    def test_a_missing_suffix_lists_names_but_never_values(self):
        with self.assertRaises(lib.GitHubTokenError) as ctx:
            lib.github_env("NOPE", environ=self.env)
        self.assertIn("NSLS2", str(ctx.exception))
        self.assertNotIn(self.PAT, str(ctx.exception))

    def test_a_bad_suffix_is_refused(self):
        for bad in ("a b", "x/y", "-X"):
            with self.assertRaises(lib.GitHubTokenError):
                lib.github_env(bad, environ=self.env)

    def test_app_names_the_token_file_even_on_the_host(self):
        child, source = lib.github_env("app", environ=self.env)
        self.assertEqual(child["GH_TOKEN"], self.APP)
        self.assertIn("App token", source)

    def test_app_is_refused_for_a_step_that_may_write(self):
        with self.assertRaises(lib.GitHubTokenError):
            lib.github_env("app", allow_file=False, environ=self.env)

    def test_the_file_is_the_default_only_inside_a_sandbox(self):
        child, _source = lib.github_env(environ=self.sandbox())
        self.assertEqual(child["GH_TOKEN"], self.APP)
        host_child, host_source = lib.github_env(environ=self.env)
        self.assertNotIn("GH_TOKEN", host_child)
        self.assertEqual(host_source, "gh's own login")

    def test_a_step_that_may_write_never_gets_the_file_by_default(self):
        child, source = lib.github_env(allow_file=False, environ=self.sandbox())
        self.assertNotIn("GH_TOKEN", child)
        self.assertEqual(source, "gh's own login")

    def test_an_existing_gh_token_wins_over_the_file(self):
        child, source = lib.github_env(environ=self.sandbox(GH_TOKEN=self.PAT))
        self.assertEqual((child["GH_TOKEN"], source), (self.PAT, "$GH_TOKEN"))

    def test_an_empty_or_malformed_file_is_not_a_default_and_is_an_error_for_app(self):
        for text in ("", "not a token", "ghu_short"):
            self.file.write_text(text)
            _child, source = lib.github_env(environ=self.sandbox())
            self.assertEqual(source, "gh's own login", text)
            with self.assertRaises(lib.GitHubTokenError) as ctx:
                lib.github_env("app", environ=self.env)
            self.assertIn("github-token login", str(ctx.exception))

    def test_a_missing_file_costs_no_wait_in_a_sandbox(self):
        self.file.unlink()
        slept = []
        with mock.patch.object(lib.time, "sleep", slept.append):
            lib.github_env(environ=self.sandbox())
        self.assertEqual(slept, [])

    def test_a_file_caught_empty_while_the_host_rewrites_it_is_read_again(self):
        reads = iter(["", self.APP])
        with mock.patch.object(Path, "read_text", lambda self_: next(reads)):
            self.assertEqual(lib.read_github_token(self.file), self.APP)

    def test_the_caller_environment_is_not_changed(self):
        before = dict(self.env)
        lib.github_env("NSLS2", environ=self.env)
        self.assertEqual(self.env, before)

    def test_default_file_path(self):
        env = {"XDG_RUNTIME_DIR": "/run/user/1000"}
        self.assertEqual(
            lib.github_token_file(env), Path("/run/user/1000/nsls2/creds/github/token")
        )


class FakeTransport:
    def __init__(self, handler=None):
        self.handler = handler or (
            lambda url, headers, timeout: (200, b'{"status":"success"}', {})
        )
        self.calls: list[tuple[str, dict, float]] = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers, timeout))
        return self.handler(url, headers, timeout)


class ClientTests(Tree):
    def client(self, handler=None, **kwargs):
        self.fake = FakeTransport(handler)
        return lib.Client(self.endpoint(), self.clock, self.fake, **kwargs)

    def test_a_request_carries_the_bearer_header_and_the_encoded_query(self):
        data = self.client().get_json("/a/b", [("q", 'x y{"}'), ("n", "1")])
        self.assertEqual(data, {"status": "success"})
        url, headers, _ = self.fake.calls[0]
        self.assertEqual(
            url, "https://api.example.nsls2.bnl.gov/a/b?q=x+y%7B%22%7D&n=1"
        )
        self.assertEqual(
            headers, {"Authorization": f"Bearer {self.token_file.read_text()}"}
        )

    def test_the_token_is_read_once_per_client(self):
        client = self.client()
        client.get_json("/a")
        self.token_file.unlink()
        client.get_json("/b")
        self.assertEqual(len(self.fake.calls), 2)

    def test_a_service_without_a_token_sends_no_header(self):
        where = lib.Endpoint("https://api.example.nsls2.bnl.gov", "", "", "", None)
        fake = FakeTransport()
        lib.Client(where, self.clock, fake).get_json("/a")
        self.assertEqual(fake.calls[0][1], {})

    def test_the_allow_list_stops_other_paths_before_any_request(self):
        client = self.client(allow=[re.compile(r"/ok/[a-z]+")])
        client.get_json("/ok/abc")
        for path in ("/other", "/ok/", "/ok/abc/def", "/ok/ABC"):
            with self.subTest(path=path):
                exc = self.exit_of(client.get_json, path)
                self.assertEqual(exc.code, 2)
                self.assertIn("not on the allow list", exc.message)
        self.assertEqual(len(self.fake.calls), 1)

    def test_the_first_two_requests_go_back_to_back_then_a_tenth_of_a_second_apart(
        self,
    ):
        client = self.client()
        client.get_json("/a")
        client.get_json("/b")
        self.assertEqual(self.clock.sleeps, [])
        client.get_json("/c")
        self.assertEqual(len(self.clock.sleeps), 1)
        self.assertAlmostEqual(self.clock.sleeps[0], 0.1, places=3)
        self.clock.now += (
            200 * 10**6
        )  # a request that comes late is not delayed further
        client.get_json("/d")
        self.assertEqual(len(self.clock.sleeps), 1)

    def test_warn_flushes_standard_output_first_so_the_order_is_kept(self):
        out = io.StringIO()
        out.flush = mock.Mock()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            lib.warn("x")
        out.flush.assert_called()

    def test_the_request_time_limit_is_clamped_to_the_overall_deadline(self):
        client = self.client()
        client.get_json("/a")
        self.assertEqual(self.fake.calls[0][2], lib.REQUEST_TIMEOUT)
        client.deadline_ns = self.clock.now + 10 * 10**9
        client.get_json("/b")
        self.assertLessEqual(self.fake.calls[1][2], 10)
        client.deadline_ns = (
            self.clock.now - 10**9
        )  # already passed: still at least a second
        client.get_json("/c")
        self.assertEqual(self.fake.calls[2][2], 1.0)
        client.get_json("/d", timeout=5)
        self.assertEqual(self.fake.calls[3][2], 1.0)

    def test_a_401_and_the_two_kinds_of_403(self):
        cases = (
            (401, b"", "Token rejected"),
            (403, b"{}", "lacks the Example.Read role"),
            (403, b'{"error":"forbidden"}', "lacks the Example.Read role"),
            (403, b'{"error":"insufficient_scope"}', "lacks the access_as_user scope"),
            (403, b"not json", "lacks the Example.Read role"),
        )
        for status, body, text in cases:
            with self.subTest(status=status, body=body):
                client = self.client(lambda *a, s=status, b=body: (s, b, {}))
                exc = self.exit_of(client.get_json, "/a")
                self.assertEqual(exc.code, 1)
                self.assertIn(text, exc.message)

    def test_auth_answers_do_not_apply_to_a_service_without_a_token(self):
        where = lib.Endpoint("https://api.example.nsls2.bnl.gov", "", "", "", None)
        fake = FakeTransport(lambda *a: (403, b"denied", {}))
        with self.assertRaises(lib.RequestFailed) as cm:
            lib.Client(where, self.clock, fake).get_json("/a")
        self.assertEqual(cm.exception.status, 403)

    def test_http_errors_a_timeout_and_a_redirect_raise_request_failed(self):
        cases = (
            ((500, b"boom", {"Served-By": "n1"}), 500, 22),
            ((302, b"", {"location": "https://evil.example.com"}), 302, 22),
            ((200, b"not json", {}), 200, 1),
            ((200, b'{"status":"error"}', {}), 200, 1),
        )
        for answer, status, code in cases:
            with self.subTest(status=status, body=answer[1]):
                client = self.client(
                    lambda *a, r=answer: (
                        r[0],
                        r[1],
                        {k.lower(): v for k, v in r[2].items()},
                    )
                )
                with self.assertRaises(lib.RequestFailed) as cm:
                    client.get_json("/a")
                self.assertEqual(
                    (cm.exception.status, cm.exception.exit_code), (status, code)
                )
        self.assertEqual(len(self.fake.calls), 1)

    def test_a_server_error_names_the_node_that_answered(self):
        client = self.client(lambda *a: (500, b"x", {"served-by": "node-1"}))
        with self.assertRaises(lib.RequestFailed) as cm:
            client.get_json("/a")
        self.assertEqual(cm.exception.served_by, "node-1")

    def test_a_timeout_is_status_zero_with_exit_28(self):
        def handler(*args):
            raise TimeoutError

        with self.assertRaises(lib.RequestFailed) as cm:
            self.client(handler).get_json("/a")
        self.assertEqual((cm.exception.status, cm.exception.exit_code), (0, 28))
        self.assertTrue(cm.exception.retryable)
        self.assertEqual(cm.exception.describe(), "a time out")

    def test_only_server_errors_and_timeouts_are_retryable(self):
        self.assertTrue(
            all(lib.RequestFailed(s).retryable for s in (500, 502, 503, 504, 0))
        )
        self.assertFalse(
            any(lib.RequestFailed(s).retryable for s in (400, 404, 429, 302))
        )

    def test_a_connection_failure_stops_the_command_with_the_host_named(self):
        def handler(*args):
            raise ConnectionError("refused")

        exc = self.exit_of(self.client(handler).get_json, "/a")
        self.assertEqual(exc.code, 1)
        self.assertIn("Could not reach api.example.nsls2.bnl.gov: refused", exc.message)

    def test_a_request_never_leaves_the_endpoints_own_host(self):
        client = self.client()
        for path in (
            "@evil.example/x",
            ".evil.example/x",
            ":8443/x",
            "x",
            "",
            "?x=1",
        ):
            with self.subTest(path=path):
                exc = self.exit_of(client.get, path)
                self.assertEqual(exc.code, 2)
                self.assertIn("would not go to api.example.nsls2.bnl.gov", exc.message)
        self.assertEqual(self.fake.calls, [])
        client.get(
            "//evil.example/x"
        )  # a path that starts with two slashes stays a path on this host
        self.assertTrue(
            self.fake.calls[0][0].startswith(
                "https://api.example.nsls2.bnl.gov//evil.example/x"
            )
        )

    def test_get_returns_the_status_body_and_headers_without_judging_them(self):
        client = self.client(lambda *a: (404, b"nope", {"x-a": "b"}))
        self.assertEqual(client.get("/a"), lib.Reply(404, "nope", {"x-a": "b"}))

    def test_get_still_stops_for_an_auth_answer(self):
        client = self.client(lambda *a: (401, b"", {}))
        self.assertIn("Token rejected", self.exit_of(client.get, "/a").message)

    def test_extra_headers_are_sent_with_and_without_a_token(self):
        client = self.client(headers={"Accept": "application/json"})
        client.get_json("/a")
        self.assertEqual(self.fake.calls[0][1]["Accept"], "application/json")
        self.assertIn("Authorization", self.fake.calls[0][1])
        where = lib.Endpoint("https://api.example.nsls2.bnl.gov", "", "", "", None)
        fake = FakeTransport()
        lib.Client(where, self.clock, fake, headers={"Accept": "application/json"}).get(
            "/a"
        )
        self.assertEqual(fake.calls[0][1], {"Accept": "application/json"})

    def test_a_header_changed_between_requests_is_sent_with_the_token(self):
        client = self.client(headers={"Accept": "application/xml"})
        client.get_json("/a")
        client.headers["Accept"] = "application/json"
        client.get_json("/b")
        for call, accept in zip(
            self.fake.calls, ("application/xml", "application/json"), strict=True
        ):
            self.assertEqual(call[1]["Accept"], accept)
            self.assertIn("Authorization", call[1])

    def test_a_body_is_sent_as_json_to_a_transport_that_takes_one(self):
        seen = []

        def handler(url, headers, timeout, body=None):
            seen.append((headers, body))
            return 200, b"{}", {}

        client = lib.Client(self.endpoint(), self.clock, handler)
        client.get("/a", body=b'{"q":1}')
        headers, body = seen[0]
        self.assertEqual(
            (headers["Content-Type"], body), ("application/json", b'{"q":1}')
        )
        client.get(
            "/b"
        )  # no body: the transport is called with three arguments, as before
        self.assertEqual(len(seen), 2)
        self.assertNotIn("Content-Type", seen[1][0])

    def test_the_forbidden_note_is_added_to_the_403_message(self):
        client = self.client(
            lambda *a: (403, b"{}", {}), forbidden_note=", or this host is not allowed"
        )
        self.assertIn(
            "lacks the Example.Read role, or this host is not allowed.",
            self.exit_of(client.get, "/a").message,
        )

    def test_a_failed_connection_is_unreachable_which_is_an_exit(self):
        def handler(*args):
            raise ConnectionError("refused")

        exc = self.exit_of(self.client(handler).get, "/a")
        self.assertIsInstance(exc, lib.Unreachable)
        self.assertEqual(exc.code, 1)

    def test_another_url_pattern_can_be_given_for_a_service_under_bnl_gov(self):
        self.site_file.write_text("API_URL=https://api.example.bnl.gov\n")
        site = lib.SiteFile(self.site_file)
        self.assertIn("unexpected value", self.exit_of(site.url, "API_URL").message)
        pattern = re.compile(r"https://[a-z0-9-]+(\.[a-z0-9-]+)*\.bnl\.gov")
        self.assertEqual(site.url("API_URL", pattern), "https://api.example.bnl.gov")
        where = lib.endpoint(site, "API_URL", token=False, url_pattern=pattern)
        self.assertEqual(where.base, "https://api.example.bnl.gov")

    def test_show_failure_prints_the_body_and_the_node_and_exits_with_the_code(self):
        err = io.StringIO()
        out = io.StringIO()
        failure = lib.RequestFailed(400, '{"error": "bad"}', served_by="n2")
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            exc = self.exit_of(lib.show_failure, failure, "Example")
        self.assertEqual(exc.code, 22)
        self.assertIn("Example request failed (HTTP 400)", err.getvalue())
        self.assertIn("Answered by Example node: n2", err.getvalue())
        self.assertEqual(json.loads(out.getvalue()), {"error": "bad"})

    def test_show_failure_adds_the_hint_after_the_node(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            self.exit_of(
                lib.show_failure,
                lib.RequestFailed(500, "x", served_by="n3"),
                "Example",
                "Try later.",
            )
        self.assertLess(
            err.getvalue().index("node: n3"), err.getvalue().index("Try later.")
        )

    def test_show_failure_for_a_timeout_and_a_body_that_is_not_json(self):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            self.exit_of(lib.show_failure, lib.RequestFailed(0, "", 28))
            self.exit_of(lib.show_failure, lib.RequestFailed(500, "plain text"))
        self.assertIn("timed out", err.getvalue())
        self.assertIn("plain text", out.getvalue())


class Times(unittest.TestCase):
    def test_rfc3339_with_z_offset_and_fraction(self):
        self.assertEqual(
            lib.parse_time("2026-01-01T00:00:00Z", NOW), 1767225600 * 10**9
        )
        self.assertEqual(
            lib.parse_time("2026-01-01T01:00:00+01:00", NOW), 1767225600 * 10**9
        )
        self.assertEqual(
            lib.parse_time("2026-01-01T00:00:00.123456789Z", NOW),
            1767225600 * 10**9 + 123456789,
        )
        self.assertEqual(
            lib.parse_time("2026-01-01T00:00:00.5Z", NOW),
            1767225600 * 10**9 + 5 * 10**8,
        )

    def test_now_and_relative(self):
        self.assertEqual(lib.parse_time("now", NOW), NOW)
        self.assertEqual(lib.parse_time("now-90m", NOW), NOW - 90 * 60 * 10**9)
        self.assertEqual(lib.parse_time("now-2d", NOW), NOW - 2 * 86400 * 10**9)

    def test_integers_are_nanoseconds_and_seconds_give_a_warning(self):
        self.assertEqual(lib.parse_time(str(NOW), NOW), NOW)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(lib.parse_time("1794000000", NOW), 1794000000)
        self.assertIn("looks like Unix seconds", err.getvalue())

    def test_float_seconds(self):
        self.assertEqual(
            lib.parse_time("1794000000.5", NOW), 1794000000 * 10**9 + 5 * 10**8
        )

    def test_a_bad_time_exits_with_2(self):
        for text in ("yesterday", "2026-01-01", "2026-13-01T00:00:00Z", "now+1h", ""):
            with self.subTest(text=text), self.assertRaises(lib.Exit) as cm:
                lib.parse_time(text, NOW)
            self.assertEqual(cm.exception.code, 2)

    def test_durations(self):
        self.assertEqual(lib.parse_duration("3h", "--window"), 3 * HOUR)
        self.assertEqual(lib.parse_duration("0", "--window", allow_zero=True), 0)
        for text in ("0", "3", "h", "1w"):
            with self.subTest(text=text), self.assertRaises(lib.Exit):
                lib.parse_duration(text, "--window")

    def test_iso_helpers(self):
        self.assertEqual(lib.iso_sec(1767225600 * 10**9 + 999), "2026-01-01T00:00:00Z")
        self.assertEqual(lib.iso_to_datetime("2026-01-01T00:00:00+00:00").year, 2026)
        self.assertEqual(lib.iso_to_datetime("2026-01-01T00:00:00").tzinfo, dt.UTC)
        self.assertIsNone(lib.iso_to_datetime("nonsense"))
        self.assertIsNone(lib.iso_to_datetime(5))

    def test_eastern_time(self):
        winter = lib.eastern(dt.datetime(2026, 11, 10, 20, 41, 22, tzinfo=dt.UTC))
        summer = lib.eastern(dt.datetime(2026, 7, 1, 16, 0, 0, tzinfo=dt.UTC))
        if winter is not None:  # no time zone data on some hosts
            self.assertEqual(winter, "2026-11-10 15:41:22 EST")
            self.assertEqual(summer, "2026-07-01 12:00:00 EDT")


class RunMain(unittest.TestCase):
    def run_it(self, main):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as cm:
            lib.run_main(main)
        return cm.exception.code, err.getvalue()

    def test_the_return_value_is_the_exit_code(self):
        self.assertEqual(self.run_it(lambda: 0), (0, ""))
        self.assertEqual(self.run_it(lambda: 3), (3, ""))

    def test_an_exit_prints_its_message_and_uses_its_code(self):
        def main():
            lib.die("bad thing", 7)

        self.assertEqual(self.run_it(main), (7, "bad thing\n"))

    def test_a_closed_pipe_is_not_an_error(self):
        def main():
            raise BrokenPipeError

        self.assertEqual(self.run_it(main), (0, ""))


# --- the real transport, against a server on 127.0.0.1 ---------------------------------------------------------
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, status, body, extra=None):
        self.send_response(status)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.requests.append((self.path, dict(self.headers)))
        path = self.path.split("?")[0]
        if path == "/ok":
            self.reply(
                200, b'{"status":"success"}', {"Content-Type": "application/json"}
            )
        elif path == "/gzip":
            self.reply(
                200,
                gzip.compress(b'{"big":"' + b"x" * 5000 + b'"}'),
                {"Content-Encoding": "gzip"},
            )
        elif path == "/bomb":
            self.reply(
                200, gzip.compress(b"0" * 2_000_000), {"Content-Encoding": "gzip"}
            )
        elif path == "/redirect":
            self.reply(302, b"", {"Location": "https://evil.example.com/"})
        elif path == "/close":
            self.reply(200, b"{}", {"Connection": "close"})
        elif path == "/stale":
            self.reply(200, b"{}")
            self.close_connection = True  # closed without saying so: the client's next request meets a dead socket
        elif path == "/slow":
            time.sleep(1.5)
            self.reply(200, b"{}")
        elif path == "/trickle":
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            for _ in range(100):
                try:
                    self.wfile.write(b"x")
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.05)
        elif path == "/big":
            self.reply(200, b"x" * 300_000)
        elif path == "/short":
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"only ten b")
            self.close_connection = True
        elif path == "/cut404":
            self.send_response(404)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"only ten b")
            self.close_connection = True
        elif path == "/slow404":
            self.send_response(404)
            self.send_header("Content-Length", "100")
            self.end_headers()
            for _ in range(100):
                try:
                    self.wfile.write(b"x")
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.05)
        elif path == "/gzcut":
            data = gzip.compress(b'{"a":"' + b"y" * 5000 + b'"}')
            self.reply(200, data[: len(data) // 2], {"Content-Encoding": "gzip"})
        elif path == "/echo":
            length = int(self.headers.get("Content-Length", 0))
            self.reply(200, self.rfile.read(length), {"X-Method": self.command})
        elif path == "/served":
            self.reply(500, b"oops", {"Served-By": "node-9"})
        else:
            self.reply(404, b"no")


class CountingServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        self.requests: list = []
        self.connections = 0
        super().__init__(*args, **kwargs)

    def handle_error(self, request, client_address):
        pass  # a client that gave up (the time out tests) is not an error here

    def get_request(self):
        request = super().get_request()
        self.connections += 1
        return request


class RealTransport(unittest.TestCase):
    server: ClassVar[CountingServer]

    @classmethod
    def setUpClass(cls):
        cls.server = CountingServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.server.requests.clear()
        self.server.connections = 0
        self.transport = lib.Transport(tls=False)
        self.addCleanup(self.transport.close)

    def get(self, path, timeout=5, headers=None):
        return self.transport(self.base + path, headers or {}, timeout)

    def test_a_request_returns_status_body_and_lower_case_headers(self):
        status, body, headers = self.get("/ok?a=1")
        self.assertEqual((status, body), (200, b'{"status":"success"}'))
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(self.server.requests[0][0], "/ok?a=1")

    def test_one_connection_serves_all_the_requests_of_a_command(self):
        for _ in range(5):
            self.get("/ok")
        self.assertEqual(self.server.connections, 1)

    def test_a_gzip_answer_is_asked_for_and_decompressed(self):
        status, body, _ = self.get("/gzip")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["big"], "x" * 5000)
        self.assertEqual(self.server.requests[0][1]["Accept-Encoding"], "gzip")

    def test_a_decompression_bomb_is_refused_not_cut_short(self):
        with (
            mock.patch.object(lib, "MAX_BODY", 100_000),
            self.assertRaises(lib.AnswerTooLarge),
        ):
            self.get("/bomb")
        self.assertEqual(
            self.get("/ok")[0], 200
        )  # the connection was dropped, the next request still works

    def test_an_answer_over_the_limit_is_refused_not_cut_short(self):
        with (
            mock.patch.object(lib, "MAX_BODY", 100_000),
            self.assertRaises(lib.AnswerTooLarge),
        ):
            self.get("/big")

    def test_a_client_turns_a_refused_answer_into_a_clear_exit(self):
        where = lib.Endpoint(self.base, "R", "S", "ask", None)
        client = lib.Client(where, transport=self.transport)
        with (
            mock.patch.object(lib, "MAX_BODY", 100_000),
            self.assertRaises(lib.Exit) as cm,
        ):
            client.get("/big")
        self.assertIn("was refused: the answer is larger than", cm.exception.message)
        self.assertNotIsInstance(cm.exception, lib.Unreachable)

    def test_a_body_that_ends_before_its_stated_length_is_an_error_not_a_short_file(
        self,
    ):
        with self.assertRaises(ConnectionError) as cm:
            self.get("/short")
        self.assertIn("before its stated length", str(cm.exception))

    def test_a_body_cut_short_after_a_status_keeps_the_status(self):
        with self.assertRaises(lib.AnswerCutShort) as cm:
            self.get("/cut404")
        self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(lib.BodyTimeout) as cm:
            self.get("/slow404", timeout=0.5)
        self.assertEqual(cm.exception.status, 404)

    def test_a_client_passes_the_status_seen_before_the_failure_on(self):
        where = lib.Endpoint(self.base, "R", "S", "ask", None)
        client = lib.Client(where, transport=self.transport)
        with self.assertRaises(lib.Unreachable) as cm:
            client.get("/cut404")
        self.assertEqual(cm.exception.seen, 404)
        self.assertIn("Could not read the answer", cm.exception.message)
        with self.assertRaises(lib.RequestFailed) as cm2:
            client.get("/slow404", timeout=0.5)
        self.assertEqual((cm2.exception.status, cm2.exception.seen), (0, 404))
        with self.assertRaises(lib.Unreachable) as cm3:
            client.get("/short")  # a 200 cut short
        self.assertEqual(cm3.exception.seen, 200)

    def test_a_gzip_answer_that_is_cut_short_is_an_error(self):
        with self.assertRaises(ConnectionError) as cm:
            self.get("/gzcut")
        self.assertIn("incomplete", str(cm.exception))

    def test_a_character_the_request_cannot_carry_is_reported_without_its_value(self):
        for path in ("/na\u00efve", "/a\r\nX: y"):
            with self.subTest(path=path), self.assertRaises(ConnectionError) as cm:
                self.get(path)
            self.assertEqual(
                str(cm.exception), "the request could not be sent as it is"
            )

    def test_plain_http_is_refused_for_any_host_but_this_one(self):
        for host in ("example.nsls2.bnl.gov", "192.0.2.1", "127.0.0.2.evil.example"):
            with self.subTest(host=host), self.assertRaises(ConnectionError):
                self.transport(f"http://{host}/ok", {}, 2)

    def test_the_headers_given_are_sent(self):
        self.get("/ok", headers={"Authorization": "Bearer abc"})
        self.assertEqual(self.server.requests[0][1]["Authorization"], "Bearer abc")

    def test_a_get_request_can_carry_a_body(self):
        status, body, headers = self.transport(
            self.base + "/echo",
            {"Content-Type": "application/json"},
            5,
            b'{"query":{"match_all":{}}}',
        )
        self.assertEqual(
            (status, body, headers["x-method"]),
            (200, b'{"query":{"match_all":{}}}', "GET"),
        )

    def test_a_redirect_is_returned_not_followed(self):
        status, _, headers = self.get("/redirect")
        self.assertEqual(status, 302)
        self.assertEqual(headers["location"], "https://evil.example.com/")
        self.assertEqual(len(self.server.requests), 1)

    def test_an_error_status_comes_back_with_its_body_and_headers(self):
        status, body, headers = self.get("/served")
        self.assertEqual((status, body, headers["served-by"]), (500, b"oops", "node-9"))

    def test_a_server_that_closes_the_connection_gets_a_new_one_next_time(self):
        self.get("/close")
        self.get("/ok")
        self.assertEqual(self.server.connections, 2)

    def test_a_kept_connection_the_server_closed_meanwhile_is_replaced_once(self):
        self.get("/stale")
        status, body, _ = self.get("/ok")
        self.assertEqual((status, body), (200, b'{"status":"success"}'))
        self.assertEqual(self.server.connections, 2)

    def test_the_overall_time_limit_covers_a_slow_answer(self):
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            self.get("/slow", timeout=0.4)
        self.assertLess(time.monotonic() - started, 1.2)

    def test_the_overall_time_limit_covers_a_slow_trickle_of_bytes(self):
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            self.get("/trickle", timeout=1)
        self.assertLess(
            time.monotonic() - started, 2.5
        )  # the trickle itself would take 5 s

    def test_a_connection_after_a_timeout_is_not_reused(self):
        with self.assertRaises(TimeoutError):
            self.get("/slow", timeout=0.3)
        self.assertEqual(self.get("/ok")[0], 200)

    def test_a_refused_connection_is_a_connection_error(self):
        with self.assertRaises(ConnectionError):
            self.transport("http://127.0.0.1:1/ok", {}, 2)

    def test_only_https_is_accepted_by_default_and_only_http_in_the_tests(self):
        with self.assertRaises(ConnectionError):
            lib.Transport()(self.base + "/ok", {}, 2)
        with self.assertRaises(ConnectionError):
            self.transport("https://127.0.0.1/ok", {}, 2)
        with self.assertRaises(ConnectionError):
            self.transport("ftp://127.0.0.1/ok", {}, 2)

    def test_environment_proxies_are_ignored(self):
        env = {
            "http_proxy": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "all_proxy": "http://127.0.0.1:1",
        }
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self.get("/ok")[0], 200)

    def test_a_client_over_the_real_transport(self):
        where = lib.Endpoint(self.base, "R", "S", "ask", None)
        client = lib.Client(where, transport=self.transport)
        self.assertEqual(client.get_json("/ok"), {"status": "success"})
        with self.assertRaises(lib.RequestFailed) as cm:
            client.get_json("/served")
        self.assertEqual((cm.exception.status, cm.exception.served_by), (500, "node-9"))
        self.assertEqual(self.server.connections, 1)


class StartUp(unittest.TestCase):
    def test_importing_the_library_loads_nothing_heavy(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import n2sn_skills; "
            "print(sorted(m for m in ('asyncio', 'zoneinfo', 'websockets', 'urllib.request', "
            "'argparse', 'http.client', 'ssl') if m in sys.modules))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(_LIB)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "[]")

    def test_the_library_is_skipped_by_the_skill_validator(self):
        validator = (
            Path(__file__).resolve().parents[1] / "scripts" / "validate_skills.py"
        )
        result = subprocess.run(
            [sys.executable, str(validator), str(_LIB.parent)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
