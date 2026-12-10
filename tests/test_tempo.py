"""Tests for skills/tempo-traces/scripts/tempo.py.

tempo.py is called in the same process with a made-up site file, an unexpired made-up token, a fixed clock and a
fake transport that records the request and answers with bodies in the shape Tempo 2.10 returns (checked against a
real Tempo). No network, no real credentials, standard library only:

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
    raise unittest.SkipTest("tempo.py needs Python 3.11 or newer")

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "tempo-traces"
_spec = importlib.util.spec_from_file_location(
    "tempo_under_test", _SKILL / "scripts" / "tempo.py"
)
tempo = importlib.util.module_from_spec(_spec)
sys.modules["tempo_under_test"] = tempo
_spec.loader.exec_module(tempo)

SITE = """\
TEMPO_URL=https://tempo-traces.example.nsls2.bnl.gov
TEMPO_ROLE=Traces.Read
OBS_TOKEN_SUBPATH=observability/token
OBS_TOKEN_HELPER=token-helper.sh
OBS_SCOPE=access_as_user
"""
HOST = "tempo-traces.example.nsls2.bnl.gov"
NOW = 1_794_000_000  # 2026-11-06T21:20:00Z
NOW_NS = NOW * 10**9
TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
REQUEST_ID = "1ac3a3c15d24ff99"
SHORT_ID = (
    "bb21ea888f6ab0e8e8f3ef0037a4710"  # 31 digits: how Tempo's search shows 0bb21ea8...
)
T0 = 1_793_999_000 * 10**9  # the trace's start, 1000 s before NOW


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def _kv(key: str, value) -> dict:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    return {"key": key, "value": {"stringValue": value}}


def _span(
    sid: str,
    name: str,
    start: int,
    dur_ms: int,
    parent: str = "",
    attrs=(),
    error: str | None = None,
) -> dict:
    span = {
        "spanId": sid,
        "name": name,
        "kind": "SPAN_KIND_SERVER",
        "startTimeUnixNano": str(start),
        "endTimeUnixNano": str(start + dur_ms * 10**6),
        "attributes": list(attrs),
    }
    if parent:
        span["parentSpanId"] = parent
    if error is not None:
        span["status"] = {"code": "STATUS_CODE_ERROR", "message": error}
    return span


# A Tiled request as Tempo 2.10 returns it from /api/v2/traces/{id} (the `batches` shape).
TRACE = {
    "trace": {
        "batches": [
            {
                "resource": {"attributes": [_kv("service.name", "tiled")]},
                "scopeSpans": [
                    {
                        "spans": [
                            _span(
                                "aaaa000000000001",
                                "GET /api/v1/metadata/{path:path}",
                                T0,
                                120,
                                attrs=[
                                    _kv("http.method", "GET"),
                                    _kv("http.target", "/api/v1/metadata/x"),
                                    _kv("http.status_code", 200),
                                    _kv("tiled.request_id", REQUEST_ID),
                                    _kv(
                                        "http.request.header.authorization", "REDACTED"
                                    ),
                                ],
                            ),
                            _span(
                                "aaaa000000000002",
                                "tiled.app",
                                T0 + 2 * 10**6,
                                110,
                                "aaaa000000000001",
                            ),
                            _span(
                                "aaaa000000000003",
                                "SELECT nodes",
                                T0 + 5 * 10**6,
                                40,
                                "aaaa000000000002",
                                attrs=[
                                    _kv("db.system", "postgresql"),
                                    _kv(
                                        "db.statement",
                                        "SELECT nodes.id\nFROM nodes\nWHERE nodes.key = $1",
                                    ),
                                    _kv("peer.service", "tiled_catalog_prod"),
                                ],
                            ),
                            {
                                **_span(
                                    "aaaa000000000004",
                                    "tiled.read",
                                    T0 + 50 * 10**6,
                                    30,
                                    "aaaa000000000002",
                                    error="file vanished",
                                ),
                                # OpenTelemetry records an exception as an event
                                "events": [
                                    {
                                        "name": "exception",
                                        "attributes": [
                                            _kv("exception.type", "FileNotFoundError"),
                                            _kv("exception.message", "/data/x.h5"),
                                            _kv(
                                                "exception.stacktrace", "Traceback ..."
                                            ),
                                        ],
                                    }
                                ],
                            },
                        ]
                    }
                ],
            }
        ]
    },
    "metrics": {},
}
SEARCH = {
    "traces": [
        {
            "traceID": TRACE_ID,
            "rootServiceName": "tiled",
            "rootTraceName": "GET /api/v1/metadata/{path:path}",
            "startTimeUnixNano": str(T0),
            "durationMs": 120,
            "spanSets": [
                {
                    "spans": [
                        {
                            "spanID": "aaaa000000000001",
                            "durationNanos": str(120 * 10**6),
                            "attributes": [_kv("status", "error")],
                        }
                    ],
                    "matched": 50,  # more than the spans returned
                }
            ],
        }
    ],
    "metrics": {"inspectedTraces": 7, "completedJobs": 3, "totalJobs": 3},
}
METRICS_INSTANT = {
    "series": [{"labels": [_kv("__name__", "count_over_time")], "value": 10}],
    "metrics": {"completedJobs": 1, "totalJobs": 1},
}
METRICS_RANGE = {
    "series": [
        {
            "labels": [_kv("__name__", "rate"), _kv("resource.service.name", "tiled")],
            "samples": [
                {
                    "timestampMs": str((NOW - 120) * 1000)
                },  # a zero: Tempo leaves the value out
                {"timestampMs": str((NOW - 60) * 1000), "value": 0.25},
            ],
        }
    ],
    "metrics": {"completedJobs": 1, "totalJobs": 1},
}


class FakeClock:
    def now_ns(self) -> int:
        return NOW_NS

    def sleep(self, seconds: float) -> None:
        pass


class FakeTransport:
    """Answers every request with one body, or with the body chosen by a function of the path."""

    def __init__(
        self, body=None, status: int = 200, bodies=None, headers: dict | None = None
    ):
        self.status, self.headers = status, headers or {}
        self.body = body if body is not None else {"ok": True}
        self.bodies = bodies  # path prefix -> body
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers))
        body = self.body
        if self.bodies:
            path = urllib.parse.urlsplit(url).path
            for prefix, candidate in self.bodies.items():
                if path.startswith(prefix):
                    body = candidate
        text = body if isinstance(body, str) else json.dumps(body)
        return self.status, text.encode(), self.headers

    def request(self, index: int = 0) -> tuple[str, str, list[tuple[str, str]]]:
        parts = urllib.parse.urlsplit(self.calls[index][0])
        return (
            parts.netloc,
            parts.path,
            sorted(urllib.parse.parse_qsl(parts.query, keep_blank_values=True)),
        )


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="tempo-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.site_file = self.root / "nsls2.env"
        self.site_file.write_text(SITE)
        creds = self.root / "creds" / "observability"
        creds.mkdir(parents=True)
        self.token = f"{_b64({'alg': 'none'})}.{_b64({'exp': time.time() + 3600})}.sig"
        (creds / "token").write_text(self.token)
        patcher = mock.patch.dict(
            os.environ, {"N2SN_CREDS_DIR": str(self.root / "creds")}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, *argv: str, fake: FakeTransport | None = None):
        fake = fake or FakeTransport()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tempo.run(
                list(argv), site_file=self.site_file, transport=fake, clock=FakeClock()
            )
        return code, out.getvalue(), err.getvalue(), fake


class Requests(Base):
    """Each command GETs the approved path with the parameters Tempo expects: times in Unix seconds."""

    def test_each_command_makes_the_expected_request(self):
        hour_ago, now = str(NOW - 3600), str(NOW)
        cases = [
            (["echo"], "/api/echo", []),
            (
                ["search", "{ status = error }"],
                "/api/search",
                [
                    ("end", now),
                    ("limit", "20"),
                    ("q", "{ status = error }"),
                    ("start", hour_ago),
                ],
            ),
            (
                ["search", "{ }", "now-2h", "now-1h", "5"],
                "/api/search",
                [
                    ("end", hour_ago),
                    ("limit", "5"),
                    ("q", "{ }"),
                    ("start", str(NOW - 7200)),
                ],
            ),
            (
                ["search", "{ }", "2026-11-06T19:20:00Z", "1794000000000000000"],
                "/api/search",
                [
                    ("end", now),
                    ("limit", "20"),
                    ("q", "{ }"),
                    ("start", str(NOW - 7200)),
                ],
            ),
            (["trace", TRACE_ID], f"/api/v2/traces/{TRACE_ID}", []),
            (["trace", SHORT_ID], f"/api/v2/traces/0{SHORT_ID}", []),
            (
                ["trace", f"00-{TRACE_ID}-00f067aa0ba902b7-01"],
                f"/api/v2/traces/{TRACE_ID}",
                [],
            ),
            (
                ["trace", TRACE_ID.upper(), "now-1d"],
                f"/api/v2/traces/{TRACE_ID}",
                [("end", now), ("start", str(NOW - 86400))],
            ),
            (["tags"], "/api/v2/search/tags", [("end", now), ("start", hour_ago)]),
            (
                ["tags", "span"],
                "/api/v2/search/tags",
                [("end", now), ("scope", "span"), ("start", hour_ago)],
            ),
            (
                ["values", "resource.service.name"],
                "/api/v2/search/tag/resource.service.name/values",
                [("end", now), ("start", hour_ago)],
            ),
            (
                [
                    "values",
                    "span.http.response.status_code",
                    '{ resource.service.name = "tiled" }',
                ],
                "/api/v2/search/tag/span.http.response.status_code/values",
                [
                    ("end", now),
                    ("q", '{ resource.service.name = "tiled" }'),
                    ("start", hour_ago),
                ],
            ),
            (
                ["metrics", "{ } | rate()"],
                "/api/metrics/query",
                [("end", now), ("q", "{ } | rate()"), ("start", hour_ago)],
            ),
            (
                ["metrics", "{ } | rate()", "now-1h", "now", "5m"],
                "/api/metrics/query_range",
                [
                    ("end", now),
                    ("q", "{ } | rate()"),
                    ("start", hour_ago),
                    ("step", "5m"),
                ],
            ),
        ]
        for argv, path, params in cases:
            with self.subTest(argv=argv):
                code, _, err, fake = self.cli(
                    *argv,
                    fake=FakeTransport(
                        body=TRACE if "trace" in argv[0] else METRICS_INSTANT
                    ),
                )
                self.assertEqual(code, 0, err)
                self.assertEqual(len(fake.calls), 1)
                self.assertEqual(fake.request(), (HOST, path, params))

    def test_the_token_goes_in_the_header_only(self):
        _, out, _, fake = self.cli("echo")
        self.assertEqual(fake.calls[0][1]["Authorization"], f"Bearer {self.token}")
        self.assertNotIn(self.token, out)
        self.assertNotIn(self.token, fake.calls[0][0])

    def test_tiled_with_a_request_id_searches_then_fetches(self):
        fake = FakeTransport(bodies={"/api/search": SEARCH, "/api/v2/traces/": TRACE})
        code, out, err, fake = self.cli("tiled", REQUEST_ID, fake=fake)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(
            fake.request(0),
            (
                HOST,
                "/api/search",
                [
                    ("end", str(NOW)),
                    ("limit", "1"),
                    ("q", f'{{ span.tiled.request_id = "{REQUEST_ID}" }}'),
                    ("start", str(NOW - 7 * 86400)),
                ],
            ),
        )
        # the trace is fetched with no window, as `trace` does, so it is complete
        self.assertEqual(fake.request(1), (HOST, f"/api/v2/traces/{TRACE_ID}", []))
        self.assertIn(f"trace {TRACE_ID}: 4 spans", out)

    def test_find_searches_the_attribute_then_fetches_the_trace(self):
        fake = FakeTransport(bodies={"/api/search": SEARCH, "/api/v2/traces/": TRACE})
        code, out, err, fake = self.cli(
            "find", "span.app.request_id", "a1b2c3d4", fake=fake
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            fake.request(0),
            (
                HOST,
                "/api/search",
                [
                    ("end", str(NOW)),
                    ("limit", "1"),
                    ("q", '{ span.app.request_id = "a1b2c3d4" }'),
                    ("start", str(NOW - 7 * 86400)),
                ],
            ),
        )
        self.assertEqual(fake.request(1), (HOST, f"/api/v2/traces/{TRACE_ID}", []))
        self.assertIn(f"trace {TRACE_ID}: 4 spans", out)

    def test_find_quotes_the_value_as_a_traceql_string(self):
        fake = FakeTransport(body={"traces": []})
        code, out, _, fake = self.cli(
            "find", "resource.job.name", 'say "hi" \\ bye', "now-1h", "now", fake=fake
        )
        self.assertEqual(code, 1)
        self.assertEqual(
            dict(fake.request(0)[2])["q"],
            '{ resource.job.name = "say \\"hi\\" \\\\ bye" }',
        )
        self.assertIn("no trace with resource.job.name = ", out)
        self.assertIn("tags span", out)

    def test_find_and_tiled_request_id_ask_the_same_question(self):
        bodies = {"/api/search": SEARCH, "/api/v2/traces/": TRACE}
        _, out_find, _, find = self.cli(
            "find",
            "span.tiled.request_id",
            REQUEST_ID,
            fake=FakeTransport(bodies=bodies),
        )
        _, out_tiled, _, tiled = self.cli(
            "tiled", REQUEST_ID, fake=FakeTransport(bodies=bodies)
        )
        self.assertEqual(find.calls, tiled.calls)
        self.assertEqual(out_find, out_tiled)

    def test_tiled_with_a_request_id_takes_a_window(self):
        fake = FakeTransport(bodies={"/api/search": SEARCH, "/api/v2/traces/": TRACE})
        code, _, err, fake = self.cli(
            "tiled",
            REQUEST_ID,
            "2026-11-01T00:00:00Z",
            "2026-11-02T00:00:00Z",
            fake=fake,
        )
        self.assertEqual(code, 0, err)
        params = dict(fake.request(0)[2])
        self.assertEqual((params["start"], params["end"]), ("1793491200", "1793577600"))
        self.assertEqual(fake.request(1), (HOST, f"/api/v2/traces/{TRACE_ID}", []))

    def test_tiled_pads_the_trace_id_a_search_found(self):
        found = {"traces": [{**SEARCH["traces"][0], "traceID": SHORT_ID}]}
        fake = FakeTransport(bodies={"/api/search": found, "/api/v2/traces/": TRACE})
        code, out, err, fake = self.cli("tiled", REQUEST_ID, fake=fake)
        self.assertEqual(code, 0, err)
        self.assertEqual(fake.request(1)[1], f"/api/v2/traces/0{SHORT_ID}")
        self.assertIn(f"trace 0{SHORT_ID}: 4 spans", out)

    def test_tiled_with_a_trace_id_fetches_directly(self):
        # with no window, like `trace`: a trace ID resolves however old the trace is
        code, _, _, fake = self.cli("tiled", TRACE_ID, fake=FakeTransport(body=TRACE))
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.request(), (HOST, f"/api/v2/traces/{TRACE_ID}", []))
        # a window narrows it when given
        code, _, _, fake = self.cli(
            "tiled", TRACE_ID, "now-1d", fake=FakeTransport(body=TRACE)
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            fake.request(),
            (
                HOST,
                f"/api/v2/traces/{TRACE_ID}",
                [("end", str(NOW)), ("start", str(NOW - 86400))],
            ),
        )
        # a trace ID without its leading zeros, as a search shows it, is a trace ID, not a request ID
        code, _, _, fake = self.cli("tiled", SHORT_ID, fake=FakeTransport(body=TRACE))
        self.assertEqual(code, 0)
        self.assertEqual(fake.request(), (HOST, f"/api/v2/traces/0{SHORT_ID}", []))

    def test_tiled_with_no_match_says_so(self):
        code, out, _, fake = self.cli(
            "tiled", REQUEST_ID, fake=FakeTransport(body={"traces": [], "metrics": {}})
        )
        self.assertEqual(code, 1)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn(
            f"no trace with span.tiled.request_id = {REQUEST_ID} between 2026-10-30T21:20:00Z and 2026-11-06T21:20:00Z",
            out,
        )


class Rendering(Base):
    def test_trace_summary_is_an_indented_tree_with_durations_errors_and_key_attributes(
        self,
    ):
        code, out, _, _ = self.cli("trace", TRACE_ID, fake=FakeTransport(body=TRACE))
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(
            lines[0],
            f"trace {TRACE_ID}: 4 spans, 120.0ms, 2026-11-06T21:03:20Z, services: tiled, 1 error span(s)",
        )
        self.assertTrue(
            lines[1].startswith(
                "tiled: GET /api/v1/metadata/{path:path}  120.0ms +0us  "
            )
        )
        self.assertIn("http.method=GET", lines[1])
        self.assertIn("http.target=/api/v1/metadata/x", lines[1])
        self.assertIn("http.status_code=200", lines[1])
        self.assertIn(f"tiled.request_id={REQUEST_ID}", lines[1])
        self.assertNotIn(
            "authorization", lines[1]
        )  # not in the shown set: headers are noise here
        self.assertEqual(lines[2], "  tiled: tiled.app  110.0ms +2.0ms")
        self.assertEqual(
            lines[3],
            # a statement over several lines stays on the span's line
            "    tiled: SELECT nodes  40.0ms +5.0ms  db.system=postgresql"
            " db.statement=SELECT nodes.id FROM nodes WHERE nodes.key = $1 peer.service=tiled_catalog_prod",
        )
        self.assertEqual(
            lines[4],
            "    tiled: tiled.read  30.0ms +50.0ms ERROR (file vanished)"
            "  exception.type=FileNotFoundError exception.message=/data/x.h5",
        )

    def test_trace_summary_shows_any_request_id_and_joins_arrays(self):
        span = _span(
            "bbbb000000000001",
            "POST /jobs",
            T0,
            5,
            attrs=[
                _kv("app.request_id", "a1b2c3d4"),
                {
                    "key": "http.request.header.request_id",
                    "value": {"arrayValue": {"values": [{"stringValue": "r-1"}]}},
                },
                _kv("http.request.header.cookie", "REDACTED"),
                _kv("rpc.system", "grpc"),
            ],
        )
        body = {
            "trace": {
                "batches": [
                    {
                        "resource": {"attributes": [_kv("service.name", "jobs")]},
                        "scopeSpans": [{"spans": [span]}],
                    }
                ]
            }
        }
        code, out, _, _ = self.cli("trace", TRACE_ID, fake=FakeTransport(body=body))
        self.assertEqual(code, 0)
        self.assertEqual(
            out.splitlines()[1],
            "jobs: POST /jobs  5.0ms +0us  rpc.system=grpc"
            " app.request_id=a1b2c3d4 http.request.header.request_id=r-1",
        )

    def test_trace_output_json_is_the_answer_unchanged(self):
        code, out, _, _ = self.cli(
            "trace", TRACE_ID, "--output", "json", fake=FakeTransport(body=TRACE)
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), TRACE)

    def test_a_trace_tempo_does_not_have_is_reported_with_exit_1(self):
        # Tempo's v2 endpoint answers HTTP 200 with an empty trace for an unknown ID
        empty = {"trace": {}, "metrics": {}}
        code, out, _, _ = self.cli("trace", TRACE_ID, fake=FakeTransport(body=empty))
        self.assertEqual(code, 1)
        self.assertIn("not found", out)
        # the same exit code with the raw answer, for both commands that fetch a trace
        for argv in (
            ["trace", TRACE_ID, "--output", "json"],
            ["tiled", TRACE_ID, "--output", "json"],
        ):
            with self.subTest(argv=argv):
                code, out, _, _ = self.cli(*argv, fake=FakeTransport(body=empty))
                self.assertEqual(code, 1)
                self.assertEqual(json.loads(out), empty)

    def test_a_partial_trace_is_flagged(self):
        partial = {**TRACE, "status": "PARTIAL", "message": "trace exceeds max size"}
        _, out, _, _ = self.cli("trace", TRACE_ID, fake=FakeTransport(body=partial))
        self.assertIn("PARTIAL result: trace exceeds max size", out)
        partial_search = {
            **SEARCH,
            "status": "PARTIAL",
            "message": "some blocks failed",
        }
        _, out, _, _ = self.cli(
            "search", "{ }", fake=FakeTransport(body=partial_search)
        )
        self.assertIn("PARTIAL result: some blocks failed", out)
        partial_metrics = {
            **METRICS_INSTANT,
            "status": "PARTIAL",
            "message": "some blocks failed",
        }
        _, out, _, _ = self.cli(
            "metrics", "{ } | rate()", fake=FakeTransport(body=partial_metrics)
        )
        self.assertIn("PARTIAL result: some blocks failed", out)

    def test_search_summary_lists_traces_and_matching_spans(self):
        code, out, _, _ = self.cli(
            "search", "{ status = error }", fake=FakeTransport(body=SEARCH)
        )
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "1 trace(s), 7 inspected, 3/3 jobs")
        self.assertEqual(
            lines[1],
            f"{TRACE_ID}  2026-11-06T21:03:20Z  120ms  tiled: GET /api/v1/metadata/{{path:path}}  (50 matching span(s))",
        )
        self.assertEqual(lines[2], "      120.0ms  status=error")

    def test_search_summary_prints_trace_ids_with_all_32_digits(self):
        short = {"traces": [{**SEARCH["traces"][0], "traceID": SHORT_ID}]}
        _, out, _, _ = self.cli("search", "{ }", fake=FakeTransport(body=short))
        self.assertTrue(out.splitlines()[1].startswith(f"0{SHORT_ID}  "))

    def test_metrics_summary_instant_and_range(self):
        _, out, _, _ = self.cli(
            "metrics",
            "{ } | count_over_time()",
            fake=FakeTransport(body=METRICS_INSTANT),
        )
        self.assertEqual(
            out.splitlines(), ["1 series, 1/1 jobs", "count_over_time  10"]
        )
        _, out, _, _ = self.cli(
            "metrics",
            "{ } | rate()",
            "now-1h",
            "now",
            "1m",
            fake=FakeTransport(body=METRICS_RANGE),
        )
        self.assertEqual(
            out.splitlines(),
            [
                "1 series, 1/1 jobs",
                'rate{resource.service.name="tiled"}  2 samples  2026-11-06T21:18:00Z=0 2026-11-06T21:19:00Z=0.25',
            ],
        )

    def test_other_commands_print_json(self):
        body = {"scopes": [{"name": "span", "tags": ["db.system"]}]}
        code, out, _, _ = self.cli("tags", "span", fake=FakeTransport(body=body))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), body)


class Arguments(Base):
    def test_help_prints_usage_and_makes_no_request(self):
        for argv in (["--help"], ["-h"], []):
            code, out, _, fake = self.cli(*argv)
            self.assertEqual(code, 0)
            self.assertIn("Usage: tempo.py", out)
            self.assertEqual(fake.calls, [])

    def test_bad_arguments_exit_2_without_a_request(self):
        cases = [
            ["frobnicate"],
            ["buildinfo"],  # the ingress does not publish /api/status/buildinfo (404)
            ["search"],
            ["search", "{ }", "now", "now-1h"],  # start after end
            ["search", "{ }", "now-1h", "now", "0"],
            ["trace"],
            ["trace", "not-hex"],
            ["trace", "a" * 33],
            ["tags", "universe"],
            ["values"],
            ["values", "bad tag"],
            ["metrics"],
            ["tiled"],
            ["tiled", "abc"],
            ["tiled", "a" * 15],
            ["find"],
            ["find", "span.app.request_id"],
            ["find", "app.request_id", "x"],  # TraceQL needs the scope
            ["find", "span.x/../y", "x"],
            ["find", 'span.x" || true', "x"],
            ["find", "span.app.request_id", ""],
            ["find", "span.app.request_id", "a\nb"],
            ["find", "span.app.request_id", "x" * 513],
            ["trace", "00-zz-00f067aa0ba902b7-01"],
            ["tiled", "a" * 33],
            ["search", "{ }", "--output", "yaml"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, _, err, fake = self.cli(*argv)
                self.assertEqual(code, 2, err)
                self.assertEqual(fake.calls, [])

    def test_a_tag_name_cannot_escape_its_path(self):
        # a dot segment anywhere: an ingress that normalises them would route the request to another path
        for tag in (
            "../../admin",
            "span.x/../../../../admin",
            "a/./b",
            ".",
            "..",
            "span.http.a/..",
        ):
            with self.subTest(tag=tag):
                code, _, _, fake = self.cli("values", tag)
                self.assertEqual(code, 2)
                self.assertEqual(fake.calls, [])
        # dots inside a segment are ordinary tag characters
        code, _, _, fake = self.cli(
            "values", "span.http.response.status_code", fake=FakeTransport(body={})
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)


class Failures(Base):
    def test_http_error_prints_the_server_message_and_exits_22(self):
        fake = FakeTransport(
            status=400, body="invalid TraceQL query: parse error at line 1, col 3"
        )
        code, out, err, _ = self.cli("search", "{ bad", fake=fake)
        self.assertEqual(code, 22)
        self.assertIn("Tempo request failed (HTTP 400)", err)
        self.assertIn("parse error", out)

    def test_401_asks_for_the_token_helper(self):
        code, _, err, _ = self.cli("echo", fake=FakeTransport(status=401, body=""))
        self.assertNotEqual(code, 0)
        self.assertIn("token-helper.sh", err)

    def test_403_names_the_role(self):
        code, _, err, _ = self.cli("echo", fake=FakeTransport(status=403, body=""))
        self.assertNotEqual(code, 0)
        self.assertIn("Traces.Read", err)

    def test_served_by_is_shown_on_a_server_error(self):
        fake = FakeTransport(status=500, body="boom", headers={"served-by": "monitor2"})
        code, _, err, _ = self.cli("echo", fake=fake)
        self.assertEqual(code, 22)
        self.assertIn("monitor2", err)


class StartUp(unittest.TestCase):
    HEAVY = (
        "asyncio",
        "zoneinfo",
        "subprocess",
        "urllib.request",
        "http.client",
        "ssl",
    )

    def test_help_imports_no_heavy_module(self):
        code = (
            "import runpy, sys; sys.argv = sys.argv[1:]\n"
            "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\n"
            "except SystemExit:\n    pass\n"
            f"print(sorted(m for m in {self.HEAVY!r} if m in sys.modules))"
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                code,
                str(_SKILL / "scripts" / "tempo.py"),
                "--help",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["[]"], result.stderr)


@unittest.skipUnless(shutil.which("uv"), "uv is not installed")
class UvRun(unittest.TestCase):
    def test_help_runs_under_uv(self):
        result = subprocess.run(
            [str(_SKILL / "scripts" / "tempo.py"), "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage: tempo.py", result.stdout)


if __name__ == "__main__":
    unittest.main()
