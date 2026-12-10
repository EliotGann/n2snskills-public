"""Tests for skills/loki-logs/scripts/loki.py (and its loki.sh and loki-tail.py wrappers).

loki.py is called in the same process with a made-up site file, an unexpired made-up token, a fake clock that only
moves when told to sleep, and a fake transport that records each request instead of sending it. No network, no
real credentials, standard library only:

    python3 -m unittest discover -s tests

The tail tests that open a connection are not here: they need the websockets package and a server.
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
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest(
        "loki.py needs Python 3.11 or newer; "
        "run: uv run --python 3.12 python -m unittest discover -s tests"
    )

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "loki-logs"
_spec = importlib.util.spec_from_file_location(
    "loki_under_test", _SKILL / "scripts" / "loki.py"
)
loki = importlib.util.module_from_spec(_spec)
sys.modules["loki_under_test"] = loki  # dataclasses look their module up by name
_spec.loader.exec_module(loki)

SITE = """\
LOKI_URL=https://loki-logs.example.nsls2.bnl.gov
LOKI_ROLE=Logs.Read
LOKI_PUTLOG_URL=https://loki-putlog.example.nsls2.bnl.gov
LOKI_PUTLOG_ROLE=PutLog.Read
LOKI_BLUESKY_URL=https://loki-bluesky.example.nsls2.bnl.gov
LOKI_BLUESKY_ROLE=BlueskyLogs.Read
LOKI_TILED_URL=https://loki-tiled.example.nsls2.bnl.gov
LOKI_TILED_ROLE=TiledLogs.Read
LOKI_AGENTS_URL=https://loki-agents.example.nsls2.bnl.gov
LOKI_AGENTS_ROLE=AgentAudit.Read
OBS_TOKEN_SUBPATH=observability/token
OBS_TOKEN_HELPER=token-helper.sh
OBS_SCOPE=access_as_user
"""

NOW = 1_794_000_000 * 10**9  # a fixed "now": 2026-11-06T21:20:00Z
HOUR = 3600 * 10**9


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def fake_token(exp: float | None = None) -> str:
    exp = NOW / 1e9 + 3600 if exp is None else exp
    return f"{_b64({'alg': 'none'})}.{_b64({'exp': exp})}.sig"


def rfc(ns: int) -> str:
    return dt.datetime.fromtimestamp(ns // 10**9, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeClock:
    def __init__(self, now: int = NOW):
        self.now = now
        self.sleeps: list[float] = []

    def now_ns(self) -> int:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += int(seconds * 1e9)


class Call:
    def __init__(self, url: str, headers: dict[str, str], timeout: float):
        parts = urllib.parse.urlsplit(url)
        self.url = url
        self.host = parts.netloc
        self.path = parts.path
        self.params = urllib.parse.parse_qs(parts.query)
        self.headers = headers
        self.timeout = timeout

    def one(self, name: str) -> str:
        return self.params[name][0]


Handler = Callable[[Call], "tuple[int, Any, dict[str, str]] | tuple[int, Any]"]


def ok(data: Any = None) -> tuple[int, Any]:
    return 200, {"status": "success", "data": [] if data is None else data}


def streams(*items: tuple[dict[str, str], list[tuple[int, str]]]) -> tuple[int, Any]:
    result = [
        {"stream": labels, "values": [[str(ts), line] for ts, line in values]}
        for labels, values in items
    ]
    return 200, {
        "status": "success",
        "data": {"resultType": "streams", "result": result},
    }


class Fake:
    """The transport: records every request and answers with `handler(call)`."""

    def __init__(self, handler: Handler | None = None):
        self.handler = handler or (lambda call: ok())
        self.calls: list[Call] = []

    def __call__(self, url: str, headers: dict[str, str], timeout: float):
        call = Call(url, headers, timeout)
        self.calls.append(call)
        answer = self.handler(call)
        status, body = answer[0], answer[1]
        extra = answer[2] if len(answer) > 2 else {}
        if not isinstance(body, (str, bytes)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        return status, body, {k.lower(): v for k, v in extra.items()}


class Base(unittest.TestCase):
    site = SITE

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="loki-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.site_file = self.root / "nsls2.env"
        self.site_file.write_text(self.site)
        creds = self.root / "creds" / "observability"
        creds.mkdir(parents=True)
        self.token = fake_token()
        (creds / "token").write_text(self.token)
        self.token_file = creds / "token"
        patcher = mock.patch.dict(
            os.environ, {"N2SN_CREDS_DIR": str(self.root / "creds")}
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = FakeClock()
        self.fake = Fake()

    def cli(self, *argv: str, fake: Fake | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = loki.run(
                    list(argv),
                    site_file=self.site_file,
                    transport=fake or self.fake,
                    clock=self.clock,
                )
            except SystemExit as exc:  # argparse
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def json(self, *argv: str, fake: Fake | None = None) -> Any:
        code, out, err = self.cli(*argv, fake=fake)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def lines(self, *argv: str, fake: Fake | None = None) -> list[Any]:
        code, out, err = self.cli(*argv, fake=fake)
        self.assertEqual(code, 0, err)
        return [json.loads(line) for line in out.splitlines()]


class Targets(Base):
    def test_default_target_is_the_main_endpoint(self):
        self.json("labels")
        (call,) = self.fake.calls
        self.assertEqual(call.host, "loki-logs.example.nsls2.bnl.gov")
        self.assertEqual(call.path, "/loki/api/v1/labels")

    def test_explicit_main_target_is_the_same_as_the_default(self):
        self.json("--target", "main", "labels")
        self.assertEqual(self.fake.calls[0].host, "loki-logs.example.nsls2.bnl.gov")

    def test_putlog_target_uses_the_put_log_endpoint(self):
        self.json("--target", "putlog", "labels")
        self.assertEqual(self.fake.calls[0].host, "loki-putlog.example.nsls2.bnl.gov")

    def test_bluesky_target_uses_the_bluesky_endpoint(self):
        self.json("--target", "bluesky", "values", "service")
        (call,) = self.fake.calls
        self.assertEqual(call.host, "loki-bluesky.example.nsls2.bnl.gov")
        self.assertEqual(call.path, "/loki/api/v1/label/service/values")

    def test_tiled_target_uses_the_tiled_endpoint(self):
        self.json("--target", "tiled", "labels")
        (call,) = self.fake.calls
        self.assertEqual(call.host, "loki-tiled.example.nsls2.bnl.gov")
        self.assertEqual(call.path, "/loki/api/v1/labels")

    def test_agents_target_uses_the_agents_endpoint(self):
        self.json("--target", "agents", "labels")
        (call,) = self.fake.calls
        self.assertEqual(call.host, "loki-agents.example.nsls2.bnl.gov")
        self.assertEqual(call.path, "/loki/api/v1/labels")

    def test_a_403_names_the_role_of_the_target(self):
        fake = Fake(lambda call: (403, "{}"))
        for target, role in (
            ("main", "Logs.Read"),
            ("putlog", "PutLog.Read"),
            ("bluesky", "BlueskyLogs.Read"),
            ("tiled", "TiledLogs.Read"),
            ("agents", "AgentAudit.Read"),
        ):
            with self.subTest(target=target):
                code, _, err = self.cli("--target", target, "labels", fake=fake)
                self.assertNotEqual(code, 0)
                self.assertIn(f"lacks the {role} role", err)

    def test_unknown_target_fails_before_any_request(self):
        code, _, _ = self.cli("--target", "everything", "labels")
        self.assertEqual(code, 2)
        self.assertEqual(self.fake.calls, [])

    def test_target_without_a_value_fails(self):
        code, _, _ = self.cli("--target")
        self.assertEqual(code, 2)
        self.assertEqual(self.fake.calls, [])

    def test_help_lists_the_option_and_needs_no_site_file(self):
        self.site_file.unlink()
        code, out, _ = self.cli("--help")
        self.assertEqual(code, 0)
        self.assertIn("--target main|putlog|bluesky|tiled|agents", out)

    def test_no_command_prints_usage_and_exits_zero(self):
        code, out, _ = self.cli()
        self.assertEqual(code, 0)
        self.assertIn("Read-only Loki helper", out)

    def test_a_scoped_target_is_not_chosen_by_environment(self):
        with mock.patch.dict(os.environ, {"LOKI_TARGET": "putlog", "TARGET": "putlog"}):
            self.json("labels")
        self.assertIn("loki-logs.", self.fake.calls[0].host)

    def test_unknown_command_is_refused(self):
        code, _, _ = self.cli("delete")
        self.assertEqual(code, 2)
        self.assertEqual(self.fake.calls, [])

    def test_bluesky_commands_refuse_another_target(self):
        code, _, err = self.cli(
            "--target", "putlog", "bluesky", "runs", "h", "now-1h", "now"
        )
        self.assertEqual(code, 2)
        self.assertIn("only the bluesky tenant", err)
        self.assertEqual(self.fake.calls, [])


class SiteChecks(Base):
    def reload(self, site: str) -> None:
        self.site_file.write_text(site)

    def test_a_url_outside_the_site_domain_is_refused(self):
        self.reload(
            SITE.replace(
                "https://loki-putlog.example.nsls2.bnl.gov", "https://evil.example.com"
            )
        )
        code, _, err = self.cli("--target", "putlog", "labels")
        self.assertEqual(code, 1)
        self.assertIn("LOKI_PUTLOG_URL", err)
        self.assertIn("unexpected value", err)
        self.assertEqual(self.fake.calls, [])

    def test_an_http_url_is_refused(self):
        self.reload(SITE.replace("https://loki-logs", "http://loki-logs"))
        code, _, _ = self.cli("labels")
        self.assertEqual(code, 1)
        self.assertEqual(self.fake.calls, [])

    def test_a_missing_key_stops_that_target_only(self):
        self.reload(
            "".join(
                line
                for line in SITE.splitlines(keepends=True)
                if not line.startswith("LOKI_BLUESKY_URL")
            )
        )
        code, _, err = self.cli("--target", "bluesky", "labels")
        self.assertEqual(code, 1)
        self.assertIn("LOKI_BLUESKY_URL is not set", err)
        self.assertEqual(self.fake.calls, [])
        self.json("labels")

    def test_a_site_file_without_the_tiled_keys_serves_the_other_targets(self):
        """A site file deployed before the tiled target was added has no LOKI_TILED_* keys."""
        self.reload(
            "".join(
                line
                for line in SITE.splitlines(keepends=True)
                if not line.startswith("LOKI_TILED_")
            )
        )
        code, _, err = self.cli("--target", "tiled", "labels")
        self.assertEqual(code, 1)
        self.assertIn("LOKI_TILED_URL is not set", err)
        self.assertEqual(self.fake.calls, [])
        self.json("--target", "putlog", "labels")

    def test_a_role_with_a_bad_value_is_refused(self):
        self.reload(SITE.replace("PutLog.Read", "Put Log;Read"))
        code, _, _ = self.cli("--target", "putlog", "labels")
        self.assertEqual(code, 1)
        self.assertEqual(self.fake.calls, [])

    def test_a_malformed_line_is_refused(self):
        self.reload(SITE + "$(touch /tmp/x)\n")
        code, _, err = self.cli("labels")
        self.assertEqual(code, 1)
        self.assertIn("Malformed line", err)

    def test_a_token_path_that_climbs_out_is_refused(self):
        self.reload(SITE.replace("observability/token", "../token"))
        code, _, _ = self.cli("labels")
        self.assertEqual(code, 1)

    def test_a_missing_site_file_says_so(self):
        self.site_file.unlink()
        code, _, err = self.cli("labels")
        self.assertEqual(code, 1)
        self.assertIn("is missing", err)

    def test_a_trailing_slash_does_not_double_the_slash(self):
        self.reload(SITE.replace("bnl.gov\nLOKI_ROLE", "bnl.gov/\nLOKI_ROLE"))
        self.json("labels")
        self.assertEqual(self.fake.calls[0].path, "/loki/api/v1/labels")


class Auth(Base):
    def test_the_token_is_sent_as_a_bearer_header_and_never_printed(self):
        code, out, err = self.cli("labels")
        self.assertEqual(code, 0)
        self.assertEqual(
            self.fake.calls[0].headers, {"Authorization": f"Bearer {self.token}"}
        )
        self.assertNotIn(self.token, out + err)
        self.assertNotIn(self.token, self.fake.calls[0].url)

    def test_a_missing_token_asks_for_the_helper_and_sends_nothing(self):
        self.token_file.unlink()
        code, _, err = self.cli("labels")
        self.assertEqual(code, 1)
        self.assertIn("token missing", err)
        self.assertIn("token-helper.sh", err)
        self.assertEqual(self.fake.calls, [])

    def test_an_expired_token_asks_for_the_helper(self):
        self.token_file.write_text(fake_token(exp=NOW / 1e9 - 10))
        code, _, err = self.cli("labels")
        self.assertEqual(code, 1)
        self.assertIn("expired", err)
        self.assertEqual(self.fake.calls, [])

    def test_a_token_that_expires_within_two_minutes_counts_as_expired(self):
        self.token_file.write_text(fake_token(exp=NOW / 1e9 + 60))
        code, _, _ = self.cli("labels")
        self.assertEqual(code, 1)

    def test_an_unreadable_token_is_reported_without_quoting_it(self):
        self.token_file.write_text("a.b.c")
        code, out, err = self.cli("labels")
        self.assertEqual(code, 1)
        self.assertIn("unreadable", err)
        self.assertNotIn("a.b.c", out + err)

    def test_a_401_asks_for_a_new_token(self):
        code, _, err = self.cli("labels", fake=Fake(lambda call: (401, "")))
        self.assertEqual(code, 1)
        self.assertIn("Token rejected", err)

    def test_a_403_for_scope_names_the_scope(self):
        fake = Fake(lambda call: (403, {"error": "insufficient_scope"}))
        code, _, err = self.cli("labels", fake=fake)
        self.assertEqual(code, 1)
        self.assertIn("lacks the access_as_user scope", err)

    def test_a_redirect_is_a_failure_not_followed(self):
        fake = Fake(lambda call: (302, "", {"Location": "https://evil.example.com/"}))
        code, _, err = self.cli("labels", fake=fake)
        self.assertEqual(code, 22)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("HTTP 302", err)


class Times(unittest.TestCase):
    def test_rfc3339_with_z_offset_and_fraction(self):
        self.assertEqual(
            loki.parse_time("2026-01-01T00:00:00Z", NOW), 1767225600 * 10**9
        )
        self.assertEqual(
            loki.parse_time("2026-01-01T01:00:00+01:00", NOW), 1767225600 * 10**9
        )
        self.assertEqual(
            loki.parse_time("2026-01-01T00:00:00.123456789Z", NOW),
            1767225600 * 10**9 + 123456789,
        )
        self.assertEqual(
            loki.parse_time("2026-01-01T00:00:00.5Z", NOW),
            1767225600 * 10**9 + 5 * 10**8,
        )

    def test_now_and_relative(self):
        self.assertEqual(loki.parse_time("now", NOW), NOW)
        self.assertEqual(loki.parse_time("now-90m", NOW), NOW - 90 * 60 * 10**9)
        self.assertEqual(loki.parse_time("now-2d", NOW), NOW - 2 * 86400 * 10**9)

    def test_integers_are_nanoseconds_and_seconds_give_a_warning(self):
        self.assertEqual(loki.parse_time(str(NOW), NOW), NOW)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(loki.parse_time("1794000000", NOW), 1794000000)
        self.assertIn("looks like Unix seconds", err.getvalue())

    def test_float_seconds(self):
        self.assertEqual(
            loki.parse_time("1794000000.5", NOW), 1794000000 * 10**9 + 5 * 10**8
        )

    def test_a_bad_time_exits_with_2(self):
        for text in ("yesterday", "2026-01-01", "2026-13-01T00:00:00Z", "now+1h", ""):
            with self.subTest(text=text), self.assertRaises(loki.Exit) as cm:
                loki.parse_time(text, NOW)
            self.assertEqual(cm.exception.code, 2)

    def test_durations(self):
        self.assertEqual(loki.parse_duration("3h", "--window"), 3 * HOUR)
        self.assertEqual(loki.parse_duration("0", "--window", allow_zero=True), 0)
        for text in ("0", "3", "h", "1w"):
            with self.subTest(text=text), self.assertRaises(loki.Exit):
                loki.parse_duration(text, "--window")

    def test_windows_are_oldest_first_and_cover_the_range(self):
        windows = loki.split_windows(0, 7 * HOUR, 3 * HOUR)
        self.assertEqual(
            windows, [(0, 3 * HOUR), (3 * HOUR, 6 * HOUR), (6 * HOUR, 7 * HOUR)]
        )
        self.assertEqual(loki.split_windows(0, HOUR, 3 * HOUR), [(0, HOUR)])
        self.assertEqual(loki.split_windows(0, 9 * HOUR, 0), [(0, 9 * HOUR)])
        with self.assertRaises(loki.Exit):
            loki.split_windows(HOUR, HOUR, HOUR)

    def test_eastern_time(self):
        moment = dt.datetime(2026, 11, 10, 20, 41, 22, tzinfo=dt.UTC)
        text = loki.eastern(moment)
        if text is not None:  # no time zone data on some hosts
            self.assertEqual(text, "2026-11-10 15:41:22 EST")
        summer = loki.eastern(dt.datetime(2026, 7, 1, 16, 0, 0, tzinfo=dt.UTC))
        if summer is not None:
            self.assertEqual(summer, "2026-07-01 12:00:00 EDT")


class SingleRequests(Base):
    def one(self, *argv: str) -> Call:
        self.fake = Fake()
        self.json(*argv, fake=self.fake)
        (call,) = self.fake.calls
        return call

    def test_query(self):
        call = self.one("query", 'sum(rate({a="b"}[5m]))', "2026-01-01T00:00:00Z")
        self.assertEqual(call.path, "/loki/api/v1/query")
        self.assertEqual(call.one("query"), 'sum(rate({a="b"}[5m]))')
        self.assertEqual(call.one("time"), str(1767225600 * 10**9))

    def test_query_without_time_sends_none(self):
        self.assertNotIn("time", self.one("query", '{a="b"}').params)

    def test_labels_and_values_take_optional_times(self):
        call = self.one("labels", "now-1h", "now")
        self.assertEqual(call.one("start"), str(NOW - HOUR))
        self.assertEqual(call.one("end"), str(NOW))
        self.assertEqual(self.one("labels").params, {})
        call = self.one("values", "host", "now-1h")
        self.assertEqual(call.path, "/loki/api/v1/label/host/values")
        self.assertNotIn("end", call.params)

    def test_series_uses_match_array_parameter(self):
        call = self.one("series", '{a="b"}', "now-1h", "now")
        self.assertEqual(call.path, "/loki/api/v1/series")
        self.assertEqual(call.params["match[]"], ['{a="b"}'])

    def test_index_commands(self):
        for name, path in (
            ("stats", "/loki/api/v1/index/stats"),
            ("volume", "/loki/api/v1/index/volume"),
            ("volume-range", "/loki/api/v1/index/volume_range"),
        ):
            with self.subTest(command=name):
                call = self.one(name, '{a="b"}', "now-1h", "now")
                self.assertEqual(call.path, path)
                self.assertEqual(call.one("query"), '{a="b"}')

    def test_fields_patterns_and_field_values(self):
        self.assertEqual(
            self.one("fields", '{a="b"}', "now-1h", "now").path,
            "/loki/api/v1/detected_fields",
        )
        self.assertEqual(
            self.one("patterns", '{a="b"}', "now-1h", "now").path,
            "/loki/api/v1/patterns",
        )
        call = self.one("field-values", "level", '{a="b"}', "now-1h", "now")
        self.assertEqual(call.path, "/loki/api/v1/detected_field/level/values")

    def test_a_label_name_that_is_not_a_name_is_refused(self):
        for argv in (("values", "a/b"), ("values", "../x"), ("values", "a b")):
            with self.subTest(argv=argv):
                self.fake = Fake()
                code, _, err = self.cli(*argv, fake=self.fake)
                self.assertEqual(code, 2)
                self.assertIn("invalid label or field name", err)
                self.assertEqual(self.fake.calls, [])

    def test_only_the_fixed_paths_are_used(self):
        self.assertTrue(all(p.startswith("/loki/api/v1/") for p in loki.PATHS.values()))

    def test_the_server_message_is_printed_on_an_error(self):
        fake = Fake(lambda call: (400, "parse error at line 1"))
        code, out, err = self.cli("query", "{bad", fake=fake)
        self.assertEqual(code, 22)
        self.assertIn("HTTP 400", err)
        self.assertIn("parse error at line 1", out)

    def test_an_error_body_with_http_200_exits_non_zero(self):
        fake = Fake(lambda call: (200, {"status": "error", "error": "boom"}))
        code, out, _ = self.cli("labels", fake=fake)
        self.assertEqual(code, 1)
        self.assertIn("boom", out)

    def test_a_timeout_exits_with_28(self):
        def handler(call: Call):
            raise TimeoutError

        code, _, err = self.cli("labels", fake=Fake(handler))
        self.assertEqual(code, 28)
        self.assertIn("timed out", err)

    def test_the_node_that_answered_is_named_on_a_server_error(self):
        fake = Fake(lambda call: (500, "oops", {"Served-By": "node-1"}))
        _, _, err = self.cli("labels", fake=fake)
        self.assertIn("Answered by Loki node: node-1", err)

    def test_a_full_disk_on_the_server_is_called_out(self):
        fake = Fake(lambda call: (500, "mkdir /DATA/x: no space left on device"))
        code, _, err = self.cli("labels", fake=fake)
        self.assertEqual(code, 22)
        self.assertIn("disk is full", err)

    def test_requests_are_at_least_a_tenth_of_a_second_apart(self):
        self.cli("range", '{a="b"}', "now-6h", "now", "10", "--window", "1h")
        self.assertGreaterEqual(len(self.fake.calls), 3)
        self.assertGreaterEqual(len(self.clock.sleeps), 1)
        self.assertTrue(all(s >= 0.099 for s in self.clock.sleeps))


Q = '{service="bluesky"}'


def entry_at(ts: int, line: str = "x", **labels: str):
    return ({"host": "h", **labels}, [(ts, line)])


class Range(Base):
    def store(self, entries: list[tuple[int, str]]) -> Fake:
        """A Loki holding `entries` in one stream; it honours start, end, limit and direction."""

        def handler(call: Call):
            start, end = int(call.one("start")), int(call.one("end"))
            limit = int(call.params.get("limit", ["100"])[0])
            hit = [(ts, line) for ts, line in entries if start <= ts < end]
            hit.sort(
                reverse=call.params.get("direction", ["backward"])[0] == "backward"
            )
            return streams(({"host": "h"}, hit[:limit]))

        return Fake(handler)

    def test_a_short_range_is_one_request_and_prints_lokis_answer(self):
        fake = self.store([(NOW - 60, "a"), (NOW - 30, "b")])
        data = self.json("range", Q, rfc(NOW - HOUR), rfc(NOW), "10", fake=fake)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(
            data["data"]["result"][0]["values"],
            [[str(NOW - 30), "b"], [str(NOW - 60), "a"]],
        )

    def test_the_request_carries_query_times_limit_and_direction(self):
        fake = self.store([])
        self.json("range", Q, "now-1h", "now", "7", "forward", fake=fake)
        call = fake.calls[0]
        self.assertEqual(call.path, "/loki/api/v1/query_range")
        self.assertEqual(call.one("query"), Q)
        self.assertEqual(call.one("start"), str(NOW - HOUR))
        self.assertEqual(call.one("end"), str(NOW))
        self.assertEqual(call.one("limit"), "7")
        self.assertEqual(call.one("direction"), "forward")

    def test_the_default_limit_and_direction(self):
        fake = self.store([])
        self.json("range", Q, "now-1h", "now", fake=fake)
        self.assertEqual(fake.calls[0].one("limit"), "100")
        self.assertEqual(fake.calls[0].one("direction"), "backward")

    def test_a_long_range_is_read_in_windows_newest_first_and_stops_at_the_limit(self):
        entries = [(NOW - h * HOUR, f"line{h}") for h in (1, 4, 7, 10)]
        fake = self.store(entries)
        data = self.json("range", Q, "now-12h", "now", "3", fake=fake)
        values = [v for r in data["data"]["result"] for v in r["values"]]
        self.assertEqual([v[1] for v in values], ["line1", "line4", "line7"])
        self.assertEqual(len(fake.calls), 3)  # not all four windows
        self.assertEqual(
            [int(c.one("end")) for c in fake.calls],
            [NOW, NOW - 3 * HOUR, NOW - 6 * HOUR],
        )
        self.assertEqual([c.one("limit") for c in fake.calls], ["3", "2", "1"])

    def test_the_limit_asked_of_each_window_is_what_is_left(self):
        entries = [(NOW - 10, "a"), (NOW - 20, "b"), (NOW - 3 * HOUR - 5, "c")]
        fake = self.store(entries)
        self.json("range", Q, "now-12h", "now", "5", fake=fake)
        self.assertEqual([c.one("limit") for c in fake.calls][:2], ["5", "3"])

    def test_forward_reads_the_oldest_window_first(self):
        fake = self.store([(NOW - 11 * HOUR, "old"), (NOW - 10, "new")])
        data = self.json("range", Q, "now-12h", "now", "1", "forward", fake=fake)
        self.assertEqual(data["data"]["result"][0]["values"][0][1], "old")
        self.assertEqual(int(fake.calls[0].one("start")), NOW - 12 * HOUR)

    def test_an_entry_on_a_window_edge_is_not_printed_twice(self):
        edge = NOW - 3 * HOUR
        fake = Fake(lambda call: streams(({"host": "h"}, [(edge, "same")])))
        data = self.json("range", Q, "now-6h", "now", "10", fake=fake)
        values = [v for r in data["data"]["result"] for v in r["values"]]
        self.assertEqual(len(values), 1)

    def test_window_zero_reads_the_whole_range_in_one_request(self):
        fake = self.store([])
        self.json("range", Q, "now-24h", "now", "--window", "0", fake=fake)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(int(fake.calls[0].one("start")), NOW - 24 * HOUR)

    def test_jsonl_prints_one_object_per_line_in_time_order(self):
        fake = self.store([(NOW - 20, "a"), (NOW - 10, "b")])
        rows = self.lines("range", Q, "now-1h", "now", "--output", "jsonl", fake=fake)
        self.assertEqual([r["line"] for r in rows], ["b", "a"])
        self.assertEqual(rows[0]["ts"], str(NOW - 10))
        self.assertEqual(rows[0]["time"], rfc(NOW - 10))
        self.assertEqual(rows[0]["stream"], {"host": "h"})

    def test_a_failing_window_is_tried_again_as_two_halves(self):
        seen: list[tuple[int, int]] = []

        def handler(call: Call):
            span = (int(call.one("start")), int(call.one("end")))
            seen.append(span)
            if span[1] - span[0] == HOUR:
                return 500, "boom"
            return streams(({"host": "h"}, [(span[1] - 1, f"in{len(seen)}")]))

        code, out, err = self.cli("range", Q, "now-1h", "now", "5", fake=Fake(handler))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(seen), 3)
        self.assertIn("trying the two halves", err)
        values = [v for r in json.loads(out)["data"]["result"] for v in r["values"]]
        self.assertEqual(len(values), 2)

    def test_a_half_that_fails_is_not_cut_again(self):
        fake = Fake(lambda call: (500, "boom"))
        code, _, err = self.cli("range", Q, "now-1h", "now", "5", fake=fake)
        self.assertEqual(code, 22)
        self.assertEqual(len(fake.calls), 2)  # the window, then the first half
        self.assertIn("HTTP 500", err)

    def test_the_second_half_is_skipped_when_the_first_has_enough_lines(self):
        seen: list[tuple[int, int]] = []

        def handler(call: Call):
            span = (int(call.one("start")), int(call.one("end")))
            seen.append(span)
            if span[1] - span[0] == HOUR:
                return 500, "boom"
            return streams(({"host": "h"}, [(span[1] - 1, "newest")]))

        code, out, err = self.cli("range", Q, "now-1h", "now", "1", fake=Fake(handler))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(seen), 2)  # the window, then only the newer half
        self.assertEqual(seen[1][1], NOW)
        values = [v for r in json.loads(out)["data"]["result"] for v in r["values"]]
        self.assertEqual([v[1] for v in values], ["newest"])

    def test_the_halves_ask_only_for_the_lines_still_missing(self):
        limits = []

        def handler(call: Call):
            span = (int(call.one("start")), int(call.one("end")))
            limits.append(call.one("limit"))
            if span[1] - span[0] == HOUR:
                return 500, "boom"
            return streams(({"host": "h"}, [(span[1] - 1, "x")]))

        self.cli("range", Q, "now-1h", "now", "5", fake=Fake(handler))
        self.assertEqual(limits, ["5", "5", "4"])

    def test_no_halving_after_the_time_limit(self):
        def handler(call: Call):
            self.clock.now += 200 * 10**9
            return 500, "boom"

        fake = Fake(handler)
        code, _, _ = self.cli(
            "range", Q, "now-1h", "now", "--max-time", "100", fake=fake
        )
        self.assertEqual(code, 22)
        self.assertEqual(len(fake.calls), 1)

    def test_a_metric_query_is_not_rebuilt_from_halves(self):
        def handler(call: Call):
            if int(call.one("end")) - int(call.one("start")) == HOUR:
                return 500, "boom"
            return 200, {
                "status": "success",
                "data": {
                    "resultType": "matrix",
                    "result": [{"metric": {}, "values": [[1, "2"]]}],
                },
            }

        code, out, _ = self.cli(
            "range", 'sum(rate({a="b"}[5m]))', "now-1h", "now", fake=Fake(handler)
        )
        self.assertEqual(code, 22)
        self.assertNotIn('"streams"', out)

    def test_a_query_that_starts_with_a_minus_is_passed_on_after_a_double_dash(self):
        self.json("query", "--", '-1*sum(rate({a="b"}[5m]))')
        self.assertEqual(self.fake.calls[-1].one("query"), '-1*sum(rate({a="b"}[5m]))')

    def test_a_timeout_is_also_tried_as_two_halves(self):
        calls = []

        def handler(call: Call):
            calls.append(call)
            if len(calls) == 1:
                raise TimeoutError
            return streams()

        code, _, _ = self.cli("range", Q, "now-1h", "now", fake=Fake(handler))
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 3)

    def test_a_full_disk_is_not_retried(self):
        fake = Fake(lambda call: (500, "mkdir x: no space left on device"))
        code, _, err = self.cli("range", Q, "now-1h", "now", fake=fake)
        self.assertEqual(code, 22)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("disk is full", err)

    def test_a_bad_query_is_not_retried(self):
        fake = Fake(lambda call: (400, "parse error"))
        code, out, _ = self.cli("range", "{bad", "now-1h", "now", fake=fake)
        self.assertEqual(code, 22)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("parse error", out)

    def test_a_too_large_range_is_refused_before_any_request(self):
        code, _, err = self.cli("range", Q, "now-30d", "now", fake=self.fake)
        self.assertEqual(code, 2)
        self.assertIn("windows", err)
        self.assertEqual(self.fake.calls, [])

    def test_a_metric_query_over_many_windows_is_asked_once_for_the_whole_range(self):
        def handler(call: Call):
            return 200, {
                "status": "success",
                "data": {
                    "resultType": "matrix",
                    "result": [{"metric": {}, "values": []}],
                },
            }

        fake = Fake(handler)
        data = self.json(
            "range", 'sum(count_over_time({a="b"}[5m]))', "now-12h", "now", fake=fake
        )
        self.assertEqual(data["data"]["resultType"], "matrix")
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(int(fake.calls[1].one("start")), NOW - 12 * HOUR)

    def test_running_out_of_time_returns_what_was_read_and_says_so(self):
        def handler(call: Call):
            self.clock.now += 50 * 10**9
            return streams(({"host": "h"}, [(int(call.one("end")) - 1, "x")]))

        code, out, err = self.cli(
            "range", Q, "now-12h", "now", "100", "--max-time", "100", fake=Fake(handler)
        )
        self.assertEqual(code, 0)
        self.assertIn("incomplete", err)
        data = json.loads(out)
        self.assertEqual(data["incomplete"], {"windows_read": 2, "windows_total": 4})

    def test_jsonl_refuses_a_metric_result_instead_of_printing_nothing(self):
        def handler(call: Call):
            return 200, {
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [{"metric": {}, "value": [1, "5"]}],
                },
            }

        code, out, err = self.cli(
            "range",
            'sum(count_over_time({a="b"}[5m]))',
            "now-1h",
            "now",
            "--output",
            "jsonl",
            fake=Fake(handler),
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("metric result (vector)", err)

    def test_a_huge_range_of_tiny_windows_is_refused_before_they_are_built(self):
        started = time.monotonic()
        with self.assertRaises(loki.Exit) as cm:
            loki.split_windows(0, 365 * 86400 * 10**9, 10**9)
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("31536000 windows", cm.exception.message)
        self.assertLess(time.monotonic() - started, 1)
        code, _, err = self.cli("range", Q, "now-365d", "now", "--window", "1s")
        self.assertEqual(code, 2)
        self.assertIn("the most is 48", err)
        self.assertEqual(self.fake.calls, [])

    def test_find_also_counts_the_windows_first(self):
        code, _, err = self.cli("find", Q, "now-365d", "now", "--window", "1s")
        self.assertEqual(code, 2)
        self.assertIn("the most is 48", err)
        self.assertEqual(self.fake.calls, [])

    def test_a_timeout_that_uses_up_the_budget_keeps_the_lines_already_read(self):
        calls = []

        def handler(call: Call):
            calls.append(call)
            if len(calls) == 1:
                return streams(({"host": "h"}, [(NOW - 10, "kept")]))
            self.clock.now += 200 * 10**9
            raise TimeoutError

        code, out, err = self.cli(
            "range", Q, "now-6h", "now", "--max-time", "100", fake=Fake(handler)
        )
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["data"]["result"][0]["values"][0][1], "kept")
        self.assertEqual(data["incomplete"], {"windows_read": 1, "windows_total": 2})
        self.assertIn("incomplete", err)

    def test_a_timeout_that_leaves_budget_is_still_an_error(self):
        calls = []

        def handler(call: Call):
            calls.append(call)
            if len(calls) == 1:
                return streams(({"host": "h"}, [(NOW - 10, "x")]))
            raise TimeoutError

        code, _, err = self.cli("range", Q, "now-6h", "now", fake=Fake(handler))
        self.assertEqual(code, 28)
        self.assertIn("timed out", err)

    def test_a_bad_direction_or_limit_is_refused(self):
        for argv in (("0",), ("x",), ("5", "sideways")):
            with self.subTest(argv=argv):
                code, _, _ = self.cli("range", Q, "now-1h", "now", *argv)
                self.assertEqual(code, 2)
        self.assertEqual(self.fake.calls, [])


class Find(Base):
    def test_streams_are_listed_with_the_windows_they_were_seen_in(self):
        def handler(call: Call):
            start = int(call.one("start"))
            hours = (start - (NOW - 12 * HOUR)) // HOUR
            if hours in (3, 4):  # windows are 1 hour
                return ok([{"host": "a", "log_type": "log"}])
            if hours == 8:
                return ok([{"host": "a", "log_type": "log"}, {"host": "b"}])
            return ok([])

        data = self.json(
            "find", Q, "now-12h", "now", "--window", "1h", fake=Fake(handler)
        )
        by_host = {s["stream"]["host"]: s["seen_in"] for s in data["streams"]}
        self.assertEqual(
            by_host["a"],
            [
                [rfc(NOW - 9 * HOUR), rfc(NOW - 7 * HOUR)],
                [rfc(NOW - 4 * HOUR), rfc(NOW - 3 * HOUR)],
            ],
        )
        self.assertEqual(by_host["b"], [[rfc(NOW - 4 * HOUR), rfc(NOW - 3 * HOUR)]])
        self.assertEqual(data["windows"], 12)
        self.assertEqual(data["windows_read"], 12)

    def test_a_stream_in_both_halves_of_a_retried_window_is_counted_once(self):
        def handler(call: Call):
            if int(call.one("end")) - int(call.one("start")) == HOUR:
                return 500, "boom"
            return ok([{"host": "a"}])

        data = self.json(
            "find", Q, "now-1h", "now", "--window", "1h", fake=Fake(handler)
        )
        (stream,) = data["streams"]
        self.assertEqual(stream["seen_in"], [[rfc(NOW - HOUR), rfc(NOW)]])

    def test_window_zero_asks_series_once_for_the_whole_range(self):
        self.json("find", Q, "now-24h", "now", "--window", "0")
        self.assertEqual(len(self.fake.calls), 1)

    def test_find_uses_the_series_endpoint(self):
        self.json("find", Q, "now-6h", "now")
        self.assertTrue(all(c.path == "/loki/api/v1/series" for c in self.fake.calls))
        self.assertEqual(self.fake.calls[0].params["match[]"], [Q])

    def test_a_window_that_cannot_be_read_is_listed_and_the_rest_continues(self):
        def handler(call: Call):
            if int(call.one("start")) == NOW - 2 * HOUR:
                return 500, "boom"
            return ok([{"host": "a"}])

        code, out, err = self.cli(
            "find", Q, "now-3h", "now", "--window", "1h", fake=Fake(handler)
        )
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(len(data["failed_windows"]), 1)
        self.assertEqual(data["windows_read"], 2)
        self.assertIn("could not be read", err)


class Follow(Base):
    def run_follow(self, store: list[tuple[int, str]], *argv: str):
        def handler(call: Call):
            start, end = int(call.one("start")), int(call.one("end"))
            limit = int(call.one("limit"))
            hit = sorted((e for e in store if start <= e[0] <= end), key=lambda e: e[0])
            return streams(({"app": "x"}, hit[:limit]))

        fake = Fake(handler)
        code, out, err = self.cli("follow", Q, *argv, fake=fake)
        self.assertEqual(code, 0, err)
        return [json.loads(line) for line in out.splitlines()], err, fake

    def test_every_entry_is_printed_once_in_order(self):
        store = [(NOW - 20 * 10**9 + i, f"l{i}") for i in range(5)]
        rows, _, fake = self.run_follow(store, "20", "5", "30")
        self.assertEqual([r["line"] for r in rows], [f"l{i}" for i in range(5)])
        self.assertGreater(len(fake.calls), 1)

    def test_entries_sharing_the_boundary_timestamp_are_not_repeated(self):
        ts = NOW - 20 * 10**9
        store = [(ts, "a"), (ts, "b")]
        rows, _, _ = self.run_follow(store, "20", "2", "30")
        self.assertEqual(sorted(r["line"] for r in rows), ["a", "b"])

    def test_the_lag_window_before_the_start_is_included(self):
        store = [(NOW - 29 * 10**9, "inside lag")]
        rows, _, _ = self.run_follow(store, "10", "2", "30")
        self.assertEqual([r["line"] for r in rows], ["inside lag"])

    def test_a_second_page_is_read_when_the_first_is_full(self):
        store = [(NOW - 25 * 10**9 + i, f"l{i}") for i in range(1500)]
        rows, _, fake = self.run_follow(store, "20", "5", "30")
        self.assertEqual(len(rows), 1500)
        self.assertEqual(len({r["line"] for r in rows}), 1500)
        self.assertEqual(fake.calls[0].one("limit"), "1000")

    def test_follow_never_runs_past_its_duration(self):
        start = self.clock.now
        self.run_follow([], "9", "5", "0")
        self.assertLessEqual(self.clock.now - start, 9 * 10**9 + 5 * 10**8)

    def test_follow_arguments_are_checked(self):
        for argv in (("0",), ("x",), ("10", "0"), ("10", "5", "601"), ("10", "5", "x")):
            with self.subTest(argv=argv):
                code, _, _ = self.cli("follow", Q, *argv)
                self.assertEqual(code, 2)
        self.assertEqual(self.fake.calls, [])

    def test_follow_prints_time_ts_stream_and_line(self):
        ts = NOW - 28 * 10**9
        rows, _, _ = self.run_follow([(ts, "hello")], "6", "2", "30")
        self.assertEqual(
            rows[0],
            {"time": rfc(ts), "ts": str(ts), "stream": {"app": "x"}, "line": "hello"},
        )


def doc(kind: str, ts: int, **fields: Any) -> str:
    when = dt.datetime.fromtimestamp(ts / 1e9, dt.UTC).isoformat(
        timespec="microseconds"
    )
    return json.dumps({"time": when, "document": kind, **fields, "run_uids": ""})


def logrec(
    ts: int, level: str, message: str, traceback: str = "", **fields: Any
) -> str:
    when = dt.datetime.fromtimestamp(ts / 1e9, dt.UTC).isoformat(
        timespec="microseconds"
    )
    return json.dumps(
        {
            "time": when,
            "level": level,
            "logger": "bluesky",
            "message": message,
            "traceback": traceback,
            "run_uids": "",
            **fields,
        }
    )


FILE = "/var/log/bluesky/user-4242.documents.jsonl"
LOGFILE = "/var/log/bluesky/user-4242.log.jsonl"
HOST = "xf00id1-ws1.nsls2.bnl.local"
T0 = NOW - 5 * HOUR


class Bluesky(Base):
    def lines_handler(self, rows: list[tuple[int, str]], **labels: str) -> Fake:
        stream = {"host": HOST, "service": "bluesky", **labels}

        def handler(call: Call):
            start, end = int(call.one("start")), int(call.one("end"))
            return streams(
                (stream, [(t, line) for t, line in rows if start <= t < end])
            )

        return Fake(handler)

    def test_runs_pairs_start_and_stop_and_reports_the_exit_status(self):
        rows = [
            (T0, doc("start", T0, uid="r1", scan_id=1)),
            (
                T0 + 200 * 10**9,
                doc(
                    "stop",
                    T0 + 200 * 10**9,
                    uid="s1",
                    run_start="r1",
                    exit_status="success",
                    reason="",
                ),
            ),
            (T0 + HOUR, doc("start", T0 + HOUR, uid="r2", scan_id=2)),
            (
                T0 + HOUR + 60 * 10**9,
                doc(
                    "stop",
                    T0 + HOUR + 60 * 10**9,
                    uid="s2",
                    run_start="r2",
                    exit_status="abort",
                    reason="",
                ),
            ),
            (T0 + 2 * HOUR, doc("start", T0 + 2 * HOUR, uid="r3", scan_id=3)),
        ]
        fake = self.lines_handler(rows, filename=FILE, log_type="documents")
        data = self.json("bluesky", "runs", HOST, "now-6h", "now", fake=fake)
        runs = data["runs"]
        self.assertEqual([r["scan_id"] for r in runs], [1, 2, 3])
        self.assertEqual(
            [r["state"] for r in runs], ["success", "abort", "no_stop_seen"]
        )
        self.assertEqual(runs[0]["duration_s"], 200.0)
        self.assertEqual(runs[0]["session"], "user-4242")
        self.assertEqual(runs[0]["host"], HOST)
        self.assertIsNone(runs[2]["stop"])
        self.assertEqual(data["states"], {"success": 1, "abort": 1, "no_stop_seen": 1})
        self.assertTrue(runs[0]["start"].endswith("+00:00"))

    def test_a_stop_whose_start_is_before_the_range_is_marked(self):
        rows = [
            (
                T0,
                doc(
                    "stop",
                    T0,
                    uid="s9",
                    run_start="old",
                    exit_status="fail",
                    reason="x",
                ),
            )
        ]
        fake = self.lines_handler(rows, filename=FILE)
        run = self.json("bluesky", "runs", HOST, "now-6h", "now", fake=fake)["runs"][0]
        self.assertEqual(run["state"], "start_outside_range")
        self.assertEqual(run["exit_status"], "fail")
        self.assertEqual(run["reason"], "x")
        self.assertIsNone(run["scan_id"])

    def test_runs_asks_for_start_and_stop_documents_in_the_bluesky_tenant(self):
        fake = self.lines_handler([])
        self.json("bluesky", "runs", HOST, "now-1h", "now", fake=fake)
        call = fake.calls[0]
        self.assertEqual(call.host, "loki-bluesky.example.nsls2.bnl.gov")
        query = call.one("query")
        self.assertIn('service="bluesky"', query)
        self.assertIn('log_type="documents"', query)
        self.assertIn("(start|stop)", query)
        self.assertEqual(call.one("direction"), "forward")

    def test_a_host_name_without_a_domain_also_matches_the_full_name(self):
        fake = self.lines_handler([])
        self.json("bluesky", "runs", "xf00id1-ws1", "now-1h", "now", fake=fake)
        query = fake.calls[0].one("query")
        self.assertIn("host=~`xf00id1\\-ws1(\\..*)?`", query)
        fake = self.lines_handler([])
        self.json("bluesky", "runs", HOST, "now-1h", "now", fake=fake)
        self.assertNotIn("(\\..*)?", fake.calls[0].one("query"))

    def test_all_hosts(self):
        fake = self.lines_handler([])
        self.json("bluesky", "runs", "all", "now-1h", "now", fake=fake)
        self.assertNotIn("host=", fake.calls[0].one("query"))

    def test_a_host_with_odd_characters_is_refused(self):
        for host in ('x"}', "a b", "x`y", "a|b"):
            with self.subTest(host=host):
                fake = Fake()
                code, _, _ = self.cli(
                    "bluesky", "runs", host, "now-1h", "now", fake=fake
                )
                self.assertEqual(code, 2)
                self.assertEqual(fake.calls, [])

    def test_runs_reads_a_long_range_in_windows(self):
        fake = self.lines_handler([])
        self.json("bluesky", "runs", HOST, "now-9h", "now", fake=fake)
        self.assertEqual(len(fake.calls), 3)

    def test_errors_marks_an_abort_and_its_side_effect(self):
        trace = (
            "Traceback (most recent call last):\n"
            '  File "x.py", line 1, in wait\n'
            "    yield Msg()\n"
            "    ^^^^^^^^^^^\n"
            "bluesky.utils.RequestAbort"
        )
        rows = [
            (T0, logrec(T0, "WARNING", "No open traces left to close!")),
            (T0 + 1, logrec(T0 + 1, "ERROR", "Run aborted", trace)),
            (
                T0 + 2,
                logrec(
                    T0 + 2, "ERROR", "Detector failed", "Traceback\nValueError: bad"
                ),
            ),
            (T0 + 3, logrec(T0 + 3, "WARNING", "Slow motor")),
        ]
        fake = self.lines_handler(rows, filename=LOGFILE, log_type="log")
        data = self.json(
            "bluesky",
            "errors",
            HOST,
            "now-6h",
            "now",
            "--traceback-lines",
            "2",
            fake=fake,
        )
        kinds = [r["kind"] for r in data["records"]]
        self.assertEqual(kinds, ["abort_side_effect", "abort", "error", "warning"])
        self.assertEqual(data["kinds"]["abort"], 1)
        abort = data["records"][1]
        self.assertEqual(
            abort["traceback_tail"], ["    yield Msg()", "bluesky.utils.RequestAbort"]
        )
        self.assertNotIn("    ^^^^^^^^^^^", abort["traceback_tail"])
        self.assertEqual(
            data["records"][2]["traceback_tail"], ["Traceback", "ValueError: bad"]
        )
        self.assertEqual(abort["session"], "user-4242")
        query = fake.calls[0].one("query")
        self.assertIn('log_type="log"', query)
        self.assertIn("WARNING|ERROR|CRITICAL", query)

    def test_an_error_that_is_not_an_abort_is_never_called_one(self):
        rows = [(T0, logrec(T0, "ERROR", "Run aborted", "Traceback\nValueError: real"))]
        fake = self.lines_handler(rows, filename=LOGFILE)
        data = self.json("bluesky", "errors", HOST, "now-6h", "now", fake=fake)
        self.assertEqual(data["records"][0]["kind"], "error")

    def test_errors_splits_the_open_run_uids(self):
        rows = [(T0, logrec(T0, "ERROR", "boom", run_uids="aa bb"))]
        fake = self.lines_handler(rows, filename=LOGFILE)
        data = self.json("bluesky", "errors", HOST, "now-6h", "now", fake=fake)
        self.assertEqual(data["records"][0]["run_uids"], ["aa", "bb"])

    def test_lines_that_are_not_json_are_counted_not_fatal(self):
        rows = [(T0, "not json"), (T0 + 1, logrec(T0 + 1, "ERROR", "boom"))]
        fake = self.lines_handler(rows, filename=LOGFILE)
        data = self.json("bluesky", "errors", HOST, "now-6h", "now", fake=fake)
        self.assertEqual(data["unparsed_lines"], 1)
        self.assertEqual(data["count"], 1)

    def test_session_filters_on_the_file_name_by_pid(self):
        rows = [(T0, logrec(T0, "INFO", "hello", traceback="", module="m"))]
        fake = self.lines_handler(rows, filename=LOGFILE)
        out = self.lines("bluesky", "session", HOST, "4242", "now-6h", "now", fake=fake)
        query = fake.calls[0].one("query")
        self.assertIn("| filename=~`.*-4242\\.log\\.jsonl`", query)
        self.assertEqual(out[0]["message"], "hello")
        self.assertEqual(out[0]["session"], "user-4242")
        self.assertNotIn("traceback", out[0])

    def test_session_by_full_name_and_documents(self):
        fake = self.lines_handler([])
        self.cli(
            "bluesky",
            "session",
            HOST,
            "user-4242",
            "now-1h",
            "now",
            "--type",
            "documents",
            fake=fake,
        )
        query = fake.calls[0].one("query")
        self.assertIn('log_type="documents"', query)
        self.assertIn("/user\\-4242\\.documents\\.jsonl", query)

    def test_a_bad_session_is_refused(self):
        for session in ('x"', "a b", "..", "1;2", ""):
            with self.subTest(session=session):
                fake = Fake()
                code, _, _ = self.cli(
                    "bluesky", "session", HOST, session, "now-1h", "now", fake=fake
                )
                self.assertEqual(code, 2)
                self.assertEqual(fake.calls, [])

    def test_a_cut_off_read_is_not_reported_as_complete_and_open_runs_are_unknown(self):
        rows = [
            (T0, doc("start", T0, uid="r1", scan_id=1)),
            (T0 + 1, doc("start", T0 + 1, uid="r2", scan_id=2)),
        ]
        fake = self.lines_handler(rows, filename=FILE)
        data = self.json(
            "bluesky", "runs", HOST, "now-6h", "now", "--limit", "2", fake=fake
        )
        self.assertFalse(data["complete"])
        self.assertTrue(data["limit_reached"])
        self.assertEqual(
            [r["state"] for r in data["runs"]], ["unknown_read_incomplete"] * 2
        )

    def test_a_read_that_ran_out_of_time_says_so_in_the_result(self):
        def handler(call: Call):
            self.clock.now += 60 * 10**9
            return streams(({"host": HOST, "filename": FILE}, []))

        code, out, _ = self.cli(
            "bluesky",
            "runs",
            HOST,
            "now-12h",
            "now",
            "--max-time",
            "100",
            fake=Fake(handler),
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertFalse(data["complete"])
        self.assertEqual(data["incomplete"], {"windows_read": 2, "windows_total": 4})

    def test_a_complete_read_says_so(self):
        fake = self.lines_handler(
            [(T0, doc("start", T0, uid="r1", scan_id=1))], filename=FILE
        )
        data = self.json("bluesky", "runs", HOST, "now-6h", "now", fake=fake)
        self.assertTrue(data["complete"])
        self.assertEqual(data["runs"][0]["state"], "no_stop_seen")
        fake = self.lines_handler([(T0, logrec(T0, "ERROR", "x"))], filename=LOGFILE)
        data = self.json("bluesky", "errors", HOST, "now-6h", "now", fake=fake)
        self.assertTrue(data["complete"])

    def test_reaching_the_limit_is_reported(self):
        rows = [(T0 + i, logrec(T0 + i, "ERROR", f"e{i}")) for i in range(3)]
        fake = self.lines_handler(rows, filename=LOGFILE)
        code, out, err = self.cli(
            "bluesky", "errors", HOST, "now-6h", "now", "--limit", "3", fake=fake
        )
        self.assertEqual(code, 0)
        self.assertIn("limit of 3 lines was reached", err)
        self.assertEqual(json.loads(out)["count"], 3)


class Tail(Base):
    def endpoint(self, target: str):
        url_key, role_key = loki.TARGETS[target]
        return loki.lib.endpoint(loki.lib.SiteFile(self.site_file), url_key, role_key)

    def test_the_websocket_url_is_built_from_the_site_url(self):
        where = self.endpoint("putlog")
        url = loki.ws_url(where, '{log_type="putlog"}')
        self.assertTrue(
            url.startswith("wss://loki-putlog.example.nsls2.bnl.gov/loki/api/v1/tail?")
        )
        self.assertIn("query=%7Blog_type%3D%22putlog%22%7D", url)

    def test_each_target_selects_its_websocket_host(self):
        for target, host in (
            ("main", "loki-logs"),
            ("putlog", "loki-putlog"),
            ("bluesky", "loki-bluesky"),
            ("tiled", "loki-tiled"),
            ("agents", "loki-agents"),
        ):
            with self.subTest(target=target):
                where = self.endpoint(target)
                self.assertEqual(
                    loki.ws_url(where, '{a="b"}').split("?")[0],
                    f"wss://{host}.example.nsls2.bnl.gov/loki/api/v1/tail",
                )

    def test_tail_needs_exactly_one_selector(self):
        for argv in (("tail",), ("tail", '{a="b"}', '{c="d"}')):
            with self.subTest(argv=argv):
                code, _, _ = self.cli(*argv)
                self.assertEqual(code, 2)

    def test_tail_without_the_websockets_package_says_so_when_it_cannot_install_it(
        self,
    ):
        real_import = __import__

        def blocked(name, *args, **kwargs):
            if name.startswith("websockets"):
                raise ImportError(name)
            return real_import(name, *args, **kwargs)

        with (
            mock.patch.dict(os.environ, {loki.REEXEC_VARIABLE: "1"}),
            mock.patch("builtins.__import__", blocked),
        ):
            code, _, err = self.cli("tail", '{a="b"}')
        self.assertEqual(code, 1)
        self.assertIn("websockets", err)


class StartUp(unittest.TestCase):
    HEAVY = ("asyncio", "zoneinfo", "websockets", "urllib.request")

    def loaded(self, *argv: str) -> list[str]:
        code = (
            "import runpy, sys; sys.argv = sys.argv[1:]\n"
            "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\n"
            "except SystemExit:\n    pass\n"
            f"print(sorted(m for m in {self.HEAVY!r} if m in sys.modules))"
        )
        script = str(_SKILL / "scripts" / "loki.py")
        result = subprocess.run(
            [sys.executable, "-c", code, script, *argv],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        return result.stdout.strip().splitlines()[-1:]

    def test_help_loads_nothing_that_only_tail_or_eastern_times_need(self):
        self.assertEqual(self.loaded("--help"), ["[]"])
        self.assertEqual(self.loaded("range", "--help"), ["[]"])


@unittest.skipUnless(shutil.which("uv"), "uv is not installed")
class Wrappers(unittest.TestCase):
    def run_script(self, name: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(_SKILL / "scripts" / name), *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )

    def test_loki_sh_runs_loki_py(self):
        result = self.run_script("loki.sh", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--target main|putlog|bluesky|tiled|agents", result.stdout)

    def test_loki_tail_py_runs_the_tail_command(self):
        result = self.run_script("loki-tail.py", "--target", "putlog", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage: loki.py tail", result.stdout)

    def test_the_scripts_are_executable(self):
        for name in ("loki.py", "loki.sh", "loki-tail.py"):
            with self.subTest(name=name):
                self.assertTrue(os.access(_SKILL / "scripts" / name, os.X_OK))


if __name__ == "__main__":
    unittest.main()
