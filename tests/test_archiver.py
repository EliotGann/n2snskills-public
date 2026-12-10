"""Tests for archiver-appliance against a fake archiver on 127.0.0.1. No network, no real credentials.

Standard library only, so pre-commit and CI run them with:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import base64
import http.server
import importlib.util
import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from typing import ClassVar

_SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "skills"
    / "archiver-appliance"
    / "scripts"
    / "archiver.py"
)
_spec = importlib.util.spec_from_file_location("archiver", _SCRIPT)
ar = importlib.util.module_from_spec(_spec)
sys.modules["archiver"] = ar
_spec.loader.exec_module(ar)


def make_jwt(exp: float | None = None) -> str:
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    payload = {"exp": time.time() + 3600 if exp is None else exp}
    return f"{part({'alg': 'RS256'})}.{part(payload)}.c2lnbmF0dXJl"


TOKEN = make_jwt()
PV = "XX:Dev{A}I:Real-I"
START, END = "2026-10-16T00:00:00Z", "2026-10-16T00:10:00Z"


class Handler(http.server.BaseHTTPRequestHandler):
    """Records every request; answers from `routes`, a dict set by each test (path -> (status, type, body))."""

    seen: ClassVar[list[dict]] = []
    routes: ClassVar[dict] = {}
    delay = 0.0

    def log_message(self, *args):
        pass

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        Handler.seen.append(
            {
                "path": parts.path,
                "query": parts.query,
                "params": urllib.parse.parse_qs(parts.query, keep_blank_values=True),
                "auth": self.headers.get("Authorization"),
            }
        )
        if Handler.delay:
            time.sleep(Handler.delay)
        route = Handler.routes.get(parts.path)
        if callable(route):
            route = route(Handler.seen[-1])
        if route is None:
            route = (
                404,
                "text/html",
                b"<html><title>HTTP Status 404 \xe2\x80\x93 Not Found</title></html>",
            )
        status, ctype, body = route
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if status in (301, 302):
            self.send_header("Location", "http://127.0.0.1:9/elsewhere")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def sample(secs: int, nanos: int, val, severity=0, status=0) -> dict:
    return {
        "secs": secs,
        "nanos": nanos,
        "val": val,
        "severity": severity,
        "status": status,
    }


def getdata(rows: list, meta: dict | None = None) -> bytes:
    return json.dumps(
        [{"meta": meta or {"name": PV, "EGU": "mA"}, "data": rows}]
    ).encode()


class QuietServer(http.server.ThreadingHTTPServer):
    def handle_error(
        self, request, client_address
    ):  # clients that give up are part of the tests
        pass


class Base(unittest.TestCase):
    server: http.server.ThreadingHTTPServer
    tmp: tempfile.TemporaryDirectory

    @classmethod
    def setUpClass(cls):
        cls.server = QuietServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        port = cls.server.server_address[1]
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.creds = root / "creds"
        (cls.creds / "epics").mkdir(parents=True)
        cls.token_file = cls.creds / "epics" / "token"
        cls.token_file.write_text(TOKEN)
        cls.site = root / "nsls2.env"
        cls.site.write_text(
            "\n".join(
                [
                    "# test site file",
                    "ARCHIVER_NAMES=acc,csx,xyz",
                    f"ARCHIVER_URL=http://127.0.0.1:{port}/retrieval/",
                    f"ARCHIVER_URL_CSX=http://127.0.0.1:{port}/csx_archiver/data",
                    f"ARCHIVER_URL_XYZ=http://127.0.0.1:{port}/xyz_archiver/data",
                    "ARCHIVER_CONFIG_ROLE=Archiver.Read",
                    "ARCHIVER_CONFIG_TOKEN_SUBPATH=epics/token",
                    "ARCHIVER_CONFIG_TOKEN_HELPER=n2c-token",
                    f"ARCHIVER_CONFIG_URL_CSX=http://127.0.0.1:{port}/csx_archiver/config",
                    f"ARCHIVER_CONFIG_URL_ZZZ=http://127.0.0.1:{port}/zzz_archiver/config",
                    "",
                ]
            )
        )

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        Handler.seen = []
        Handler.routes = {}
        Handler.delay = 0.0
        self.token_file.unlink(missing_ok=True)
        self.token_file.write_text(TOKEN)

    def run_cli(self, *argv: str, site: Path | None = None):
        out, err = io.StringIO(), io.StringIO()
        code = ar.run(
            list(argv),
            env={"N2SN_CREDS_DIR": str(self.creds)},
            out=out,
            err=err,
            site_file=site or self.site,
            allow_loopback=True,
        )
        self.assertNotIn(TOKEN, out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue()


class TestSiteFile(Base):
    def test_archivers(self):
        code, out, _ = self.run_cli("archivers")
        self.assertEqual((code, out), (0, "acc\ncsx\nxyz\n"))

    def test_missing_site_file(self):
        code, _, err = self.run_cli("archivers", site=Path(self.tmp.name) / "nope.env")
        self.assertEqual(code, 1)
        self.assertIn("is missing", err)

    def test_malformed_line_refuses(self):
        bad = Path(self.tmp.name) / "bad.env"
        bad.write_text("ARCHIVER_NAMES=acc\nrm -rf /\n")
        code, _, err = self.run_cli("archivers", site=bad)
        self.assertEqual(code, 1)
        self.assertIn("Malformed line", err)

    def test_url_must_be_under_site_domain(self):
        # without allow_loopback, a loopback or foreign URL is refused
        out, err = io.StringIO(), io.StringIO()
        code = ar.run(["search", "x"], env={}, out=out, err=err, site_file=self.site)
        self.assertEqual(code, 1)
        self.assertIn("unexpected value", err.getvalue())
        foreign = Path(self.tmp.name) / "foreign.env"
        foreign.write_text(
            "ARCHIVER_NAMES=acc\nARCHIVER_URL=https://evil.example.com/retrieval\n"
        )
        code = ar.run(
            ["search", "x"],
            env={},
            out=out,
            err=err,
            site_file=foreign,
            allow_loopback=True,
        )
        self.assertEqual(code, 1)

    def test_unknown_archiver(self):
        code, _, err = self.run_cli("--archiver", "nosuch", "search", "x")
        self.assertEqual(code, 2)
        self.assertIn("unknown archiver", err)

    def test_bad_archiver_name(self):
        code, _, err = self.run_cli("--archiver", "CSX", "search", "x")
        self.assertEqual(code, 2)
        self.assertIn("needs a name", err)


class TestData(Base):
    def test_search(self):
        Handler.routes["/retrieval/bpl/getMatchingPVs"] = (
            200,
            "application/json",
            b'["A:1","B:2"]',
        )
        code, out, err = self.run_cli("search", "A*", "2")
        self.assertEqual((code, out), (0, "A:1\nB:2\n"))
        self.assertIn("limit of 2 reached", err)
        self.assertEqual(Handler.seen[0]["params"], {"pv": ["A*"], "limit": ["2"]})
        self.assertIsNone(Handler.seen[0]["auth"], "data requests carry no token")

    def test_search_regex_and_json(self):
        Handler.routes["/retrieval/bpl/getMatchingPVs"] = (
            200,
            "application/json",
            b'["A:1"]',
        )
        code, out, _ = self.run_cli("--json", "search-regex", "^A", "5")
        self.assertEqual((code, out), (0, '[\n  "A:1"\n]\n'))
        self.assertEqual(Handler.seen[0]["params"]["regex"], ["^A"])

    def test_search_limits(self):
        for limit in ("0", "501", "x"):
            self.assertEqual(self.run_cli("search", "A", limit)[0], 2)
        self.assertEqual(Handler.seen, [])

    def test_beamline_base(self):
        Handler.routes["/csx_archiver/data/bpl/getMatchingPVs"] = (
            200,
            "application/json",
            b"[]",
        )
        self.assertEqual(self.run_cli("--archiver", "csx", "search", "A")[0], 0)

    def test_pv_name_encoding(self):
        Handler.routes["/retrieval/data/getData.json"] = (
            200,
            "application/json",
            getdata([sample(1, 0, 1)]),
        )
        self.run_cli("value-at", PV, END)
        self.assertEqual(Handler.seen[0]["params"]["pv"], [PV])
        self.assertIn("pv=XX%3ADev%7BA%7DI%3AReal-I", Handler.seen[0]["query"])

    def test_invalid_pv(self):
        for pv in ("", "a b", "x;y", "a" * 201, "a*b", "a,b", "a'b"):
            self.assertEqual(self.run_cli("meta", pv)[0], 2, pv)
        self.assertEqual(Handler.seen, [])

    def test_count(self):
        Handler.routes["/retrieval/data/getData.json"] = (
            200,
            "application/json",
            getdata([sample(0, 0, 4.0)]),
        )
        code, out, _ = self.run_cli("count", PV, START, END)
        self.assertEqual((code, out), (0, "4\n"))
        self.assertEqual(Handler.seen[0]["params"]["pv"], [f"ncount({PV})"])
        self.assertEqual(
            Handler.seen[0]["params"]["from"], ["2026-10-16T00:00:00.000Z"]
        )

    def test_count_zero_is_not_missing(self):
        Handler.routes["/retrieval/data/getData.json"] = (
            200,
            "application/json",
            getdata([sample(0, 0, 0)]),
        )
        self.assertEqual(self.run_cli("count", PV, START, END)[1], "0\n")

    def test_count_missing_explains_braces(self):
        Handler.routes["/retrieval/data/getData.json"] = (
            200,
            "application/json",
            getdata([]),
        )
        code, _, err = self.run_cli("count", PV, START, END)
        self.assertEqual(code, 2)
        self.assertIn("could not count samples", err)
        self.assertIn("search 'XX:Dev?A?I:Real-I'", err)
        self.assertIn("search-regex '^XX:Dev\\{A\\}I:Real-I$'", err)

    def test_times(self):
        Handler.routes["/retrieval/data/getData.json"] = (
            200,
            "application/json",
            getdata([sample(0, 0, 1)]),
        )
        self.run_cli(
            "count", PV, "2026-10-16T01:00:00.5+01:00", "2026-10-16T00:10:00-0000"
        )
        self.assertEqual(
            Handler.seen[0]["params"]["from"], ["2026-10-16T00:00:00.500Z"]
        )
        for bad in (
            "2026-10-16",
            "2026-10-16T00:00:00",
            "2026-13-01T00:00:00Z",
            "2026-10-16T00:00:00.1234Z",
            "x",
        ):
            self.assertEqual(self.run_cli("count", PV, bad, END)[0], 2, bad)
        self.assertEqual(self.run_cli("get", PV, END, START)[0], 2)

    def test_get_raw_tsv(self):
        rows = [
            sample(1760572800, 123456789, 400.25),
            sample(1760572801, 5000000, [1, 2.0, 3]),
            sample(1760572802, 0, "text\twith tab", 1, 2),
        ]

        def route(req):
            if req["params"]["pv"][0].startswith("ncount("):
                return 200, "application/json", getdata([sample(0, 0, 3)])
            return 200, "application/json", getdata(rows)

        Handler.routes["/retrieval/data/getData.json"] = route
        code, out, _ = self.run_cli("get", PV, START, END)
        self.assertEqual(code, 0)
        self.assertEqual(
            out.splitlines(),
            [
                "time\tvalue\tseverity\tstatus",
                "2025-10-16T00:00:00.123Z\t400.25\t0\t0",
                "2025-10-16T00:00:01.005Z\t1,2.0,3\t0\t0",
                "2025-10-16T00:00:02.000Z\ttext\\twith tab\t1\t2",
            ],
        )

    def test_get_operator_parameter_and_optimized_note(self):
        Handler.routes["/retrieval/data/getData.json"] = (
            200,
            "application/json",
            getdata([sample(0, 0, 1)]),
        )
        code, _, err = self.run_cli("get", PV, START, END, "optimized_10")
        self.assertEqual(code, 0)
        self.assertIn("optimized: value = mean,std,min,max,count", err)
        self.assertEqual(Handler.seen[-1]["params"]["pv"], [f"optimized_10({PV})"])

    def test_get_bad_operator(self):
        for op in ("bogus_5", "mean_0", "mean_", "mean", "mean_1.5", "MEAN_5"):
            self.assertEqual(self.run_cli("get", PV, START, END, op)[0], 2, op)

    def test_get_refuses_large_requests_and_suggests_commands(self):
        Handler.routes["/retrieval/data/getData.json"] = (
            200,
            "application/json",
            getdata([sample(0, 0, 600000)]),
        )
        code, out, err = self.run_cli(
            "get", PV, "2026-10-09T00:00:00Z", "2026-10-16T00:00:00Z"
        )
        self.assertEqual((code, out), (3, ""))
        self.assertIn(
            "refused: about 600001 points expected, limit is 2000 (600000 raw samples over 604800s)",
            err,
        )
        self.assertIn(" mean_303 ", err)
        self.assertIn("optimized_", err)
        self.assertIn("at most 10000", err)
        self.assertEqual(len(Handler.seen), 1, "only the count was requested")
        code, _, err = self.run_cli(
            "--json",
            "--max-points",
            "5000",
            "get",
            PV,
            "2026-10-09T00:00:00Z",
            "2026-10-16T00:00:00Z",
        )
        self.assertEqual(code, 3)
        self.assertIn("--json --max-points 5000 get", err)

    def test_get_refuses_when_more_points_come_back(self):
        rows = [sample(i, 0, i) for i in range(30)]

        def route(req):
            if req["params"]["pv"][0].startswith("ncount("):
                return 200, "application/json", getdata([sample(0, 0, 2)])
            return 200, "application/json", getdata(rows)

        Handler.routes["/retrieval/data/getData.json"] = route
        code, out, err = self.run_cli("--max-points", "10", "get", PV, START, END)
        self.assertEqual((code, out), (3, ""))
        self.assertIn("returned 30 points, above the limit of 10; nothing printed", err)

    def test_max_points_limits(self):
        for value in ("2", "0", "x", "10001"):
            self.assertEqual(
                self.run_cli("--max-points", value, "get", PV, START, END)[0], 2, value
            )

    def test_value_at(self):
        Handler.routes["/retrieval/data/getData.json"] = (
            200,
            "application/json",
            getdata([sample(1760572800, 0, 0.16)]),
        )
        code, out, _ = self.run_cli("value-at", PV, "2026-10-16T18:43:00Z")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines()[1], "2025-10-16T00:00:00.000Z\t0.16\t0\t0")
        self.assertEqual(
            Handler.seen[0]["params"]["from"], Handler.seen[0]["params"]["to"]
        )

    def test_value_at_nothing(self):
        Handler.routes["/retrieval/data/getData.json"] = (
            200,
            "application/json",
            getdata([]),
        )
        code, _, err = self.run_cli("value-at", PV, END)
        self.assertEqual(code, 2)
        self.assertIn("no archived value at or before", err)

    def test_meta_is_pretty_json_with_numbers_as_written(self):
        meta = b'[{"meta":{"name":"X","PREC":"3","HOPR":1.0,"LOPR":1.5E-7,"EGU":"\xc2\xb5A"},"data":[]}]'
        Handler.routes["/retrieval/data/getData.json"] = (200, "application/json", meta)
        code, out, _ = self.run_cli("meta", PV)
        self.assertEqual(code, 0)
        self.assertEqual(
            out,
            '{\n  "name": "X",\n  "PREC": "3",\n  "HOPR": 1.0,\n  "LOPR": 1.5E-7,\n  "EGU": "\u00b5A"\n}\n',
        )
        self.assertEqual(Handler.seen[0]["params"]["fetchLatestMetadata"], ["true"])


class TestHttpLimits(Base):
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def test_http_error(self):
        code, _, err = self.run_cli("search", "A")
        self.assertEqual(code, 2)
        self.assertIn("HTTP 404", err)
        self.assertIn("Not Found", err)

    def test_redirect_is_not_followed(self):
        Handler.routes["/retrieval/bpl/getMatchingPVs"] = (302, "text/html", b"moved")
        code, out, err = self.run_cli("search", "A")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("redirects are not followed", err)
        self.assertEqual(len(Handler.seen), 1)

    def test_not_json(self):
        Handler.routes["/retrieval/bpl/getMatchingPVs"] = (
            200,
            "text/html",
            b"<html>login</html>",
        )
        code, out, err = self.run_cli("search", "A")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("not JSON", err)

    def test_body_cap(self):
        big = b"[" + b'"A",' * 600000 + b'"A"]'
        Handler.routes["/retrieval/bpl/getMatchingPVs"] = (200, "application/json", big)
        code, out, err = self.run_cli("search", "A")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("exceeded the 2048 KiB cap", err)

    def test_body_cap_without_content_length(self):
        # fetch() itself stops reading at the cap even when the length is not announced
        class Chunked(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                try:
                    for _ in range(40):
                        self.wfile.write(b"x" * 65536)
                except OSError:
                    pass

        srv = QuietServer(("127.0.0.1", 0), Chunked)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with self.assertRaises(ar.Fail) as ctx:
                ar.fetch(f"http://127.0.0.1:{srv.server_address[1]}", "/x", [])
            self.assertIn("cap", str(ctx.exception))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_timeout(self):
        Handler.delay = 1.5
        Handler.routes["/x"] = (200, "application/json", b"[]")
        started = time.monotonic()
        with self.assertRaises(ar.Fail) as ctx:
            ar.fetch(self.base(), "/x", [], max_time=0.4)
        self.assertIn("timed out", str(ctx.exception))
        self.assertLess(time.monotonic() - started, 1.4)

    def test_trickled_body_hits_the_total_deadline(self):
        # bytes arrive every 0.2 s, so no single receive times out, but the total takes 4 s
        class Trickle(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "20")
                self.end_headers()
                try:
                    for _ in range(20):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        time.sleep(0.2)
                except OSError:
                    pass

        srv = QuietServer(("127.0.0.1", 0), Trickle)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            started = time.monotonic()
            with self.assertRaises(ar.Fail) as ctx:
                ar.fetch(
                    f"http://127.0.0.1:{srv.server_address[1]}", "/x", [], max_time=0.7
                )
            self.assertIn("timed out", str(ctx.exception))
            self.assertLess(time.monotonic() - started, 2.0)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_trickled_headers_hit_the_total_deadline(self):
        class SlowHeaders(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                try:
                    self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                    for i in range(20):
                        self.wfile.write(f"X-Slow-{i}: y\r\n".encode())
                        self.wfile.flush()
                        time.sleep(0.2)
                    self.wfile.write(b"Content-Length: 2\r\n\r\n[]")
                except OSError:
                    pass

        srv = QuietServer(("127.0.0.1", 0), SlowHeaders)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            started = time.monotonic()
            with self.assertRaises(ar.Fail) as ctx:
                ar.fetch(
                    f"http://127.0.0.1:{srv.server_address[1]}", "/x", [], max_time=0.7
                )
            self.assertIn("timed out", str(ctx.exception))
            self.assertLess(time.monotonic() - started, 2.0)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_fast_response_is_not_cut_short(self):
        Handler.routes["/x"] = (200, "application/json", b"[1]")
        body, _ = ar.fetch(self.base(), "/x", [], max_time=5)
        self.assertEqual(body, b"[1]")

    def test_connection_refused(self):
        with self.assertRaises(ar.Fail) as ctx:
            ar.fetch("http://127.0.0.1:9", "/x", [], max_time=2)
        self.assertIn("archiver request failed", str(ctx.exception))


class TestConfig(Base):
    def route(
        self, call: str, body=b'{"ok": true}', status=200, ctype="application/json"
    ):
        Handler.routes[f"/csx_archiver/config/{call}"] = (status, ctype, body)

    def test_allowed_calls_and_queries(self):
        cases = [
            (("status", PV), "getPVStatus", f"pv={urllib.parse.quote(PV, safe='')}"),
            (
                ("typeinfo", PV),
                "getPVTypeInfo",
                f"pv={urllib.parse.quote(PV, safe='')}",
            ),
            (("details", PV), "getPVDetails", f"pv={urllib.parse.quote(PV, safe='')}"),
            (("stores", PV), "getStoresForPV", f"pv={urllib.parse.quote(PV, safe='')}"),
            (("policies",), "getPolicyList", ""),
            (("flags",), "getAllNamedFlags", ""),
            (("flag", "my_flag"), "getNamedFlag", "name=my_flag"),
            (("typeinfo-keys",), "getTypeInfoKeys", ""),
            (("info",), "getApplianceInfo", ""),
            (("appliances",), "getAppliancesInCluster", ""),
            (("versions",), "getVersions", ""),
            (("report", "never-connected"), "getNeverConnectedPVs", ""),
            (("report", "disconnected"), "getCurrentlyDisconnectedPVs", ""),
            (("report", "paused"), "getPausedPVsReport", ""),
            (("report", "silent"), "getSilentPVsReport", "limit=50"),
            (("report", "silent", "500"), "getSilentPVsReport", "limit=500"),
            (
                ("report", "lost-connections", "7"),
                "getLostConnectionsReport",
                "limit=7",
            ),
            (("storage",), "getStorageMetrics", ""),
            (
                ("storage", "appliance0"),
                "getStorageMetricsForAppliance",
                "appliance=appliance0",
            ),
            (("metrics",), "getApplianceMetrics", ""),
            (("instance-metrics",), "getInstanceMetrics", ""),
        ]
        for argv, call, query in cases:
            Handler.seen = []
            self.route(call)
            code, out, err = self.run_cli("--archiver", "csx", *argv)
            self.assertEqual((code, out), (0, '{\n  "ok": true\n}\n'), f"{argv}: {err}")
            self.assertEqual(Handler.seen[0]["path"], f"/csx_archiver/config/{call}")
            self.assertEqual(Handler.seen[0]["query"], query)
            self.assertEqual(Handler.seen[0]["auth"], "Bearer " + TOKEN)

    def test_the_allowed_list_has_21_calls(self):
        allowed = ar.CONFIG_NONE | ar.CONFIG_PV | ar.CONFIG_LIMIT | set(ar.CONFIG_NAMED)
        self.assertEqual(len(allowed), 21)
        self.assertFalse(
            allowed & {"deletePV", "archivePV", "getAllPVs", "exportConfig", "renamePV"}
        )

    def test_policy_text_is_plain_text(self):
        self.route(
            "getPolicyText",
            b"def determinePolicy(pvInfoDict):\n    pass\n",
            ctype="text/plain",
        )
        code, out, _ = self.run_cli("--archiver", "csx", "policy")
        self.assertEqual(
            (code, out), (0, "def determinePolicy(pvInfoDict):\n    pass\n")
        )

    def test_tilde_is_sent_encoded(self):
        self.route("getPVStatus")
        self.run_cli("--archiver", "csx", "status", "A:b~c")
        self.assertEqual(Handler.seen[0]["query"], "pv=A%3Ab%7Ec")

    def test_refused_before_any_request(self):
        bad = [
            ("status", "*"),
            ("status", "A:*"),
            ("status", "a?b"),
            ("status", "a,b"),
            ("status", "a%2Cb"),
            ("status", ""),
            ("status", "a" * 201),
            ("flag", "a b"),
            ("flag", "../x"),
            ("flag", "x" * 65),
            ("storage", "a;b"),
            ("report", "silent", "0"),
            ("report", "silent", "501"),
            ("report", "silent", "010"),
            ("report", "silent", "-1"),
            ("report", "paused", "10"),
            ("report", "everything"),
            ("report",),
            ("status",),
            ("status", "a", "b"),
            ("policies", "extra"),
        ]
        for argv in bad:
            code, _, _ = self.run_cli("--archiver", "csx", *argv)
            self.assertEqual(code, 2, argv)
        self.assertEqual(Handler.seen, [])

    def test_calls_outside_the_list_are_refused_by_config(self):
        ctx = ar.Ctx(
            ar.Site(self.site, True),
            {"N2SN_CREDS_DIR": str(self.creds)},
            io.StringIO(),
            io.StringIO(),
        )
        ctx.archiver = "csx"
        for call in (
            "deletePV",
            "archivePV",
            "pauseArchivingPV",
            "renamePV",
            "changeArchivalParameters",
            "getAllPVs",
            "getAllExpandedPVNames",
            "getAllAliases",
            "exportConfig",
            "getApplianceProperties",
            "getStorageRateReport",
            "getPVsByStorageConsumed",
            "getTimeSpanReport",
            "getMetaGets",
            "getPVStatus;/../deletePV",
            "../x",
            "",
        ):
            with self.assertRaises(ar.Fail, msg=call):
                ctx.config(call, pv="A")
        self.assertEqual(Handler.seen, [])

    def test_accelerator_has_no_config_route(self):
        code, _, err = self.run_cli("status", PV)
        self.assertEqual(code, 2)
        self.assertIn("accelerator archiver has no configuration route", err)
        self.assertEqual(Handler.seen, [])

    def test_beamline_without_config_url(self):
        code, _, err = self.run_cli("--archiver", "xyz", "info")
        self.assertEqual(code, 1)
        self.assertIn("ARCHIVER_CONFIG_URL_XYZ is not set", err)

    def test_archiver_not_in_the_list_gets_no_token(self):
        # ZZZ has a configuration URL in the site file but is not in ARCHIVER_NAMES
        Handler.routes["/zzz_archiver/config/getApplianceInfo"] = (
            200,
            "application/json",
            b"{}",
        )
        code, out, err = self.run_cli("--archiver", "zzz", "info")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("unknown archiver 'zzz'", err)
        self.assertEqual(Handler.seen, [])

    def test_missing_token(self):
        self.token_file.unlink()
        code, _, err = self.run_cli("--archiver", "csx", "info")
        self.assertEqual(code, 2)
        self.assertIn("missing or unreadable", err)
        self.assertIn("n2c-token", err)
        self.assertIn("Archiver.Read", err)
        self.assertEqual(Handler.seen, [])

    def test_expired_and_garbled_token(self):
        self.token_file.write_text(make_jwt(exp=time.time() + 30))
        code, _, err = self.run_cli("--archiver", "csx", "info")
        self.assertEqual(code, 2)
        self.assertIn("expired", err)
        self.token_file.write_text("not a token")
        code, _, err = self.run_cli("--archiver", "csx", "info")
        self.assertEqual(code, 2)
        self.assertIn("missing or unreadable", err)
        self.assertEqual(Handler.seen, [])

    def test_symlinked_token_is_refused(self):
        real = self.creds / "real"
        real.write_text(TOKEN)
        self.token_file.unlink()
        self.token_file.symlink_to(real)
        code, _, _err = self.run_cli("--archiver", "csx", "info")
        self.assertEqual(code, 2)
        self.assertEqual(Handler.seen, [])

    def test_401_and_403_explained(self):
        body = b'{"error":"forbidden","error_description":"A required app role is missing"}'
        self.route("getApplianceInfo", body, status=403)
        code, out, err = self.run_cli("--archiver", "csx", "info")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("HTTP 403", err)
        self.assertIn("A required app role is missing", err)
        self.assertIn("Archiver.Read", err)

    def test_redirect_never_carries_the_token_elsewhere(self):
        self.route("getApplianceInfo", b"moved", status=302, ctype="text/html")
        code, _, err = self.run_cli("--archiver", "csx", "info")
        self.assertEqual(code, 2)
        self.assertIn("redirects are not followed", err)
        self.assertEqual(len(Handler.seen), 1)

    def test_data_commands_never_send_the_token(self):
        Handler.routes["/csx_archiver/data/bpl/getMatchingPVs"] = (
            200,
            "application/json",
            b"[]",
        )
        self.run_cli("--archiver", "csx", "search", "A")
        self.assertIsNone(Handler.seen[0]["auth"])

    def test_not_json(self):
        self.route("getApplianceInfo", b"<html>", ctype="text/html")
        code, _, err = self.run_cli("--archiver", "csx", "info")
        self.assertEqual(code, 2)
        self.assertIn("not JSON", err)


class TestUsage(Base):
    def test_help_and_empty(self):
        for argv in (("-h",), ()):
            code, out, _ = self.run_cli(*argv)
            self.assertEqual(code, 0)
            self.assertIn("Usage: archiver.py", out)

    def test_unknown_command(self):
        code, _, err = self.run_cli("bogus")
        self.assertEqual(code, 2)
        self.assertIn("Unknown command: bogus", err)

    def test_missing_arguments_print_usage(self):
        for argv in (
            ("search",),
            ("meta",),
            ("count", PV),
            ("get", PV, START),
            ("value-at", PV),
        ):
            code, out, err = self.run_cli(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("Usage: archiver.py", err)
            self.assertEqual(out, "")


class TestJson(unittest.TestCase):
    def test_round_trip_like_jq(self):
        text = b'{"a":[1,2.0,{"b":null,"c":true}],"d":{},"e":[],"f":"\xc3\xa9\\n","g":1E-7}'
        value = ar.parse_json(text)
        self.assertEqual(
            ar.dump_json(value),
            '{\n  "a": [\n    1,\n    2.0,\n    {\n      "b": null,\n      "c": true\n    }\n  ],\n'
            '  "d": {},\n  "e": [],\n  "f": "\u00e9\\n",\n  "g": 1E-7\n}',
        )
        self.assertEqual(ar.dump_json(value["a"], None), '[1,2.0,{"b":null,"c":true}]')

    def test_tostring(self):
        self.assertEqual(ar.tostring("x"), "x")
        self.assertEqual(ar.tostring(None), "null")
        self.assertEqual(ar.tostring(ar.parse_json(b"1.50")), "1.50")
        self.assertEqual(ar.tostring(ar.parse_json(b'[1,"a"]')), '[1,"a"]')


if __name__ == "__main__":
    unittest.main()
