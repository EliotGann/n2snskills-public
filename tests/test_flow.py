"""Tests for skills/neteng-flow/scripts/flow.py (and its flow.sh wrapper).

flow.py is called in the same process with a made-up site file, an unexpired made-up token and a fake transport and
clock that record the request. The expected queries and results are those of the bash script it replaced, checked
against it with a stub curl and a fixed clock before it was removed (82 commands), and against the real service.
No network, no real credentials, standard library only:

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
    raise unittest.SkipTest("flow.py needs Python 3.11 or newer")

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "neteng-flow"
_spec = importlib.util.spec_from_file_location(
    "flow_under_test", _SKILL / "scripts" / "flow.py"
)
flow = importlib.util.module_from_spec(_spec)
sys.modules["flow_under_test"] = flow
_spec.loader.exec_module(flow)

SITE = """\
KIBANA_NETENG_URL=https://kibana.example.nsls2.bnl.gov
KIBANA_NETENG_ROLE=Logs.Read
OBS_TOKEN_SUBPATH=observability/token
OBS_TOKEN_HELPER=token-helper.sh
OBS_SCOPE=access_as_user
FLOW_VANTAGE_INSIDE_FW_STREAM=flow-inside
FLOW_VANTAGE_INSIDE_FW_HOSTS=fw-01
FLOW_VANTAGE_INSIDE_FW_SAMPLING=1
FLOW_VANTAGE_EDGE_SW_STREAM=flow-edge
FLOW_VANTAGE_EDGE_SW_HOSTS=sw-01,sw-02
FLOW_VANTAGE_EDGE_SW_SAMPLING=16384
FLOW_INTERNAL_GROUPS=lobs,dmz
FLOW_RANGES_LOBS=10.169.0.0/19,10.165.224.0/20
FLOW_RANGES_DMZ=198.51.100.0/25,2001:db8:f000:1::/64
FLOW_RANGES_BEAMLINE_MGMT=10.171.0.0/16
FLOW_RANGES_EMPTY=
"""
NOW = 1_794_000_123  # 2026-11-06T21:22:03Z: not on a bucket boundary


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


class FakeClock:
    def now_ns(self) -> int:
        return NOW * 10**9

    def sleep(self, seconds: float) -> None:
        pass


class FakeTransport:
    def __init__(self, status: int = 200, body=None):
        self.status = status
        self.body = (
            body
            if isinstance(body, str)
            else json.dumps(body if body is not None else {})
        )
        self.calls: list[tuple[str, dict, bytes | None]] = []

    def __call__(self, url, headers, timeout, data=None):
        self.calls.append((url, headers, data))
        return self.status, self.body.encode(), {}

    def query(self):
        return json.loads(self.calls[0][2])

    def path(self):
        return urllib.parse.urlsplit(self.calls[0][0]).path


def top_answer(rows, total=5e9):
    return {
        "aggregations": {
            "total": {"value": total},
            "by": {"buckets": [{"key": k, "bytes": {"value": v}} for k, v in rows]},
        }
    }


def buckets(values, step=60):
    first = NOW // step * step - step * len(values)
    return {
        "buckets": [
            {"key": (first + step * i) * 1000, "bytes": {"value": v}}
            for i, v in enumerate(values)
        ]
    }


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="flow-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.site_file = self.root / "nsls2.env"
        self.site_file.write_text(SITE)
        creds = self.root / "creds" / "observability"
        creds.mkdir(parents=True)
        self.token = f"{_b64({'a': 1})}.{_b64({'exp': time.time() + 3600})}.sig"
        (creds / "token").write_text(self.token)
        patcher = mock.patch.dict(
            os.environ, {"N2SN_CREDS_DIR": str(self.root / "creds")}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, *argv: str, fake: FakeTransport | None = None):
        fake = fake or FakeTransport(200, top_answer([]))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = flow.run(
                list(argv), site_file=self.site_file, transport=fake, clock=FakeClock()
            )
        return code, out.getvalue(), err.getvalue(), fake

    def json(self, *argv, fake=None):
        code, out, err, fake = self.cli(*argv, fake=fake)
        self.assertEqual(code, 0, err)
        return json.loads(out), fake


class Listings(Base):
    def test_groups_lists_each_group_with_its_number_of_ranges_and_the_internal_union(
        self,
    ):
        code, out, _, fake = self.cli("groups")
        self.assertEqual(
            out,
            "beamline-mgmt        1 ranges\ndmz                  2 ranges\nempty                0 ranges\n"
            "lobs                 2 ranges\ninternal           = lobs,dmz\n",
        )
        self.assertEqual((code, fake.calls), (0, []))

    def test_vantages_lists_stream_exporters_and_sampling(self):
        _, out, _, fake = self.cli("vantages")
        self.assertEqual(
            out,
            "edge-sw            stream=flow-edge exporters=sw-01,sw-02 sampling=1 in 16384\n"
            "inside-fw          stream=flow-inside exporters=fw-01 sampling=unsampled\n",
        )
        self.assertEqual(fake.calls, [])

    def test_health_prints_the_chosen_fields_and_nothing_else(self):
        health = {
            "cluster_name": "c",
            "status": "green",
            "number_of_nodes": 3,
            "extra": 1,
            "active_shards_percent_as_number": 100.0,
        }
        data, fake = self.json("health", fake=FakeTransport(200, health))
        self.assertEqual(
            data,
            {
                "cluster_name": "c",
                "status": "green",
                "number_of_nodes": 3,
                "number_of_data_nodes": None,
                "unassigned_shards": None,
                "active_shards_percent_as_number": 100,
            },
        )
        self.assertEqual(fake.path(), "/_cluster/health")


class Queries(Base):
    def test_top_by_source_asks_for_the_ranked_sum_inside_the_window_and_exporters(
        self,
    ):
        _, fake = self.json(
            "top",
            "--vantage",
            "inside-fw",
            "--by",
            "source",
            "--window",
            "15m",
            "--top",
            "3",
            fake=FakeTransport(200, top_answer([])),
        )
        self.assertEqual(fake.path(), "/flow-inside/_search")
        self.assertEqual(urllib.parse.urlsplit(fake.calls[0][0]).query, "timeout=45s")
        query = fake.query()
        self.assertEqual(query["size"], 0)
        self.assertEqual(
            query["query"]["bool"]["filter"][0],
            {"range": {"@timestamp": {"gte": "now-15m", "lte": "now"}}},
        )
        self.assertEqual(
            query["query"]["bool"]["filter"][1],
            {
                "bool": {
                    "should": [
                        {"term": {"host.name": "fw-01"}},
                        {"prefix": {"host.name": "fw-01."}},
                    ],
                    "minimum_should_match": 1,
                }
            },
        )
        self.assertEqual(
            query["aggs"],
            {
                "total": {"sum": {"field": "network.bytes"}},
                "by": {
                    "terms": {
                        "field": "source.ip",
                        "size": 3,
                        "order": {"bytes": "desc"},
                    },
                    "aggs": {"bytes": {"sum": {"field": "network.bytes"}}},
                },
            },
        )

    def test_each_by_field_maps_to_its_elasticsearch_field(self):
        fields = {
            "source": "source.ip", "destination": "destination.ip", "src-as": "flow.src.as.label",
            "dst-as": "flow.dst.as.label", "port": "flow.server.l4.port.name", "protocol": "network.transport",
            "exporter": "host.name",
        }  # fmt: skip
        for by, field in fields.items():
            with self.subTest(by=by):
                _, fake = self.json("top", "--vantage", "inside-fw", "--by", by)
                self.assertEqual(fake.query()["aggs"]["by"]["terms"]["field"], field)

    def test_the_as_fields_carry_a_caution(self):
        for by, cautioned in (("src-as", True), ("dst-as", True), ("source", False)):
            data, _ = self.json("top", "--vantage", "inside-fw", "--by", by)
            self.assertEqual("caution" in data, cautioned)

    def test_filters_become_terms_clauses_from_the_site_groups(self):
        _, fake = self.json(
            "top", "--vantage", "inside-fw", "--by", "source", "--src", "lobs", "--dst", "dmz", "--any", "lobs", "--not-src", "dmz", "--not-dst", "lobs",
            "--exclude-src", "10.1.2.3, 10.0.0.0/8,10.1.2.3",
        )  # fmt: skip
        bool_ = fake.query()["query"]["bool"]
        lobs = ["10.165.224.0/20", "10.169.0.0/19"]
        dmz = ["198.51.100.0/25", "2001:db8:f000:1::/64"]
        self.assertEqual(bool_["filter"][2:], [
            {"terms": {"source.ip": lobs}},
            {"terms": {"destination.ip": dmz}},
            {"bool": {"should": [{"terms": {"source.ip": lobs}}, {"terms": {"destination.ip": lobs}}], "minimum_should_match": 1}},
        ])  # fmt: skip
        self.assertEqual(bool_["must_not"], [
            {"terms": {"source.ip": dmz}}, {"terms": {"destination.ip": lobs}}, {"terms": {"source.ip": ["10.0.0.0/8", "10.1.2.3"]}},
        ])  # fmt: skip

    def test_internal_is_the_union_of_the_internal_groups(self):
        _, fake = self.json(
            "top", "--vantage", "inside-fw", "--by", "source", "--src", "internal"
        )
        self.assertEqual(
            fake.query()["query"]["bool"]["filter"][2],
            {
                "terms": {
                    "source.ip": [
                        "10.165.224.0/20",
                        "10.169.0.0/19",
                        "198.51.100.0/25",
                        "2001:db8:f000:1::/64",
                    ]
                }
            },
        )

    def test_a_group_name_with_a_hyphen_reads_the_underscore_key(self):
        _, fake = self.json(
            "top", "--vantage", "inside-fw", "--by", "source", "--src", "beamline-mgmt"
        )
        self.assertEqual(
            fake.query()["query"]["bool"]["filter"][2],
            {"terms": {"source.ip": ["10.171.0.0/16"]}},
        )

    def test_bandwidth_uses_whole_buckets_ending_at_the_last_complete_one(self):
        _, fake = self.json(
            "bandwidth",
            "--vantage",
            "inside-fw",
            fake=FakeTransport(
                200, {"aggregations": {"total": {"value": 0}, "t": {"buckets": []}}}
            ),
        )
        end = NOW // 60 * 60
        query = fake.query()
        self.assertEqual(
            query["query"]["bool"]["filter"][0]["range"]["@timestamp"],
            {"gte": (end - 3600) * 1000, "lt": end * 1000, "format": "epoch_millis"},
        )
        histogram = query["aggs"]["t"]["date_histogram"]
        self.assertEqual(histogram["fixed_interval"], "1m")
        self.assertEqual(
            histogram["extended_bounds"],
            {"min": "2026-11-06T20:22:00.000Z", "max": "2026-11-06T21:21:00.000Z"},
        )

    def test_the_bucket_size_grows_with_the_window(self):
        for window, interval in (
            ("5m", "1m"),
            ("1h", "1m"),
            ("90m", "5m"),
            ("6h", "5m"),
            ("7h", "15m"),
            ("24h", "15m"),
        ):
            with self.subTest(window=window):
                _, fake = self.json(
                    "bandwidth",
                    "--vantage",
                    "inside-fw",
                    "--window",
                    window,
                    fake=FakeTransport(
                        200,
                        {"aggregations": {"total": {"value": 0}, "t": {"buckets": []}}},
                    ),
                )
                self.assertEqual(
                    fake.query()["aggs"]["t"]["date_histogram"]["fixed_interval"],
                    interval,
                )

    def test_by_exporter_uses_one_filter_per_exporter(self):
        answer = {
            "aggregations": {
                "by": {
                    "buckets": {
                        "sw-01": {"total": {"value": 4e9}, "t": buckets([1e9, 3e9])},
                        "sw-02": {"total": {"value": 0}, "t": buckets([0, 0])},
                    }
                }
            }
        }
        data, fake = self.json(
            "bandwidth",
            "--vantage",
            "edge-sw",
            "--by-exporter",
            fake=FakeTransport(200, answer),
        )
        filters = fake.query()["aggs"]["by"]["filters"]["filters"]
        self.assertEqual(list(filters), ["sw-01", "sw-02"])
        self.assertEqual(
            filters["sw-02"]["bool"]["should"][1], {"prefix": {"host.name": "sw-02."}}
        )
        self.assertEqual([s["exporter"] for s in data["series"]], ["sw-01", "sw-02"])

    def test_the_request_carries_the_token_and_asks_for_json(self):
        _, fake = self.json("top", "--vantage", "inside-fw", "--by", "source")
        headers = fake.calls[0][1]
        self.assertEqual(headers["Authorization"], f"Bearer {self.token}")
        self.assertEqual(
            (headers["Accept"], headers["Content-Type"]),
            ("application/json", "application/json"),
        )
        self.assertNotIn(self.token, json.dumps(fake.query()))


class Results(Base):
    def test_top_rows_are_rounded_the_way_jq_rounds(self):
        answer = top_answer(
            [("10.165.1.1", 3.123456e9), ("10.165.1.2", 1.0e9), ("2001:db8::1", 5e8)]
        )
        data, _ = self.json(
            "top",
            "--vantage",
            "inside-fw",
            "--by",
            "source",
            fake=FakeTransport(200, answer),
        )
        self.assertEqual(data["total_gb"], 5)
        self.assertEqual(data["rows"], [
            {"key": "10.165.1.1", "gb": 3.12, "share_percent": 62.5},
            {"key": "10.165.1.2", "gb": 1, "share_percent": 20},
            {"key": "2001:db8::1", "gb": 0.5, "share_percent": 10},
        ])  # fmt: skip

    def test_top_names_the_vantage_its_sampling_and_the_filters(self):
        data, _ = self.json(
            "top",
            "--vantage",
            "edge-sw",
            "--by",
            "port",
            "--window",
            "90m",
            "--src",
            "lobs",
        )
        self.assertEqual(data["vantage"], "edge-sw")
        self.assertEqual(data["stream"], "flow-edge")
        self.assertEqual(
            data["sampling"], "sampled 1 in 16384: byte counts are scaled estimates"
        )
        self.assertEqual(data["window"], "90m")
        self.assertEqual(data["filters"]["src_groups"], 1)
        self.assertIn("this vantage only", data["note"])

    def test_the_window_shown_is_the_checked_one(self):
        data, _ = self.json(
            "top", "--vantage", "inside-fw", "--by", "source", "--window", "08h"
        )
        self.assertEqual(data["window"], "8h")

    def test_bandwidth_peak_mean_and_points(self):
        answer = {
            "aggregations": {"total": {"value": 9.5e9}, "t": buckets([1e9, 5.5e9, 3e9])}
        }
        data, _ = self.json(
            "bandwidth",
            "--vantage",
            "inside-fw",
            "--points",
            fake=FakeTransport(200, answer),
        )
        (series,) = data["series"]
        self.assertEqual((series["peak_mbps"], series["buckets"]), (733.3, 3))
        self.assertEqual(
            series["mean_mbps"], 21.1
        )  # the total over the whole hour, quiet minutes included
        self.assertEqual([p["mbps"] for p in series["points"]], [133.3, 733.3, 400])
        self.assertEqual(series["points"][0]["t"], "2026-11-06T21:19:00Z")
        self.assertEqual(data["interval"], "1m")
        self.assertEqual(
            data["covers_utc"], "2026-11-06T20:22:00Z to 2026-11-06T21:22:00Z"
        )

    def test_an_empty_answer_gives_zeros(self):
        data, _ = self.json(
            "bandwidth",
            "--vantage",
            "inside-fw",
            fake=FakeTransport(
                200, {"aggregations": {"total": {"value": 0}, "t": {"buckets": []}}}
            ),
        )
        self.assertEqual(
            data["series"], [{"peak_mbps": 0, "mean_mbps": 0, "buckets": 0}]
        )
        data, _ = self.json(
            "top",
            "--vantage",
            "inside-fw",
            "--by",
            "source",
            fake=FakeTransport(200, top_answer([], 0)),
        )
        self.assertEqual((data["total_gb"], data["rows"]), (0, []))

    def test_a_timed_out_or_partly_failed_search_says_the_numbers_are_partial(self):
        answer = dict(top_answer([]), timed_out=True)
        self.assertIn(
            "timed out",
            self.json(
                "top",
                "--vantage",
                "inside-fw",
                "--by",
                "source",
                fake=FakeTransport(200, answer),
            )[0]["warning"],
        )
        answer = dict(top_answer([]), _shards={"failed": 2})
        self.assertIn(
            "shards failed",
            self.json(
                "top",
                "--vantage",
                "inside-fw",
                "--by",
                "source",
                fake=FakeTransport(200, answer),
            )[0]["warning"],
        )


class Refusals(Base):
    def test_bad_arguments_exit_2_and_make_no_request(self):
        base = ["top", "--vantage", "inside-fw", "--by", "source"]
        cases = [
            (["bogus"], "Unknown command: bogus"),
            (["health", "x"], "health takes no arguments"),
            (["top", "--by", "source"], "--vantage is required"),
            (["top", "--vantage", "nope", "--by", "source"], "unknown vantage: nope"),
            (["top", "--vantage", "Bad_V", "--by", "source"], "invalid vantage: Bad_V"),
            (["top", "--vantage", "inside-fw"], "--by must be one of"),
            (["top", "--vantage", "inside-fw", "--by", "bogus"], "--by must be one of"),
            (
                ["bandwidth", "--vantage", "inside-fw", "--by", "source"],
                "--by is only for top",
            ),
            ([*base, "--window", "4m"], "window must be between 5m and 24h"),
            ([*base, "--window", "25h"], "window must be between 5m and 24h"),
            ([*base, "--window", "1d"], "invalid window: 1d"),
            ([*base, "--top", "0"], "--top must be 1 to 50"),
            ([*base, "--top", "51"], "--top must be 1 to 50"),
            ([*base, "--top", "x"], "--top must be 1 to 50"),
            ([*base, "--src", "nope"], "unknown group: nope"),
            ([*base, "--src", "Bad_G"], "invalid group name: Bad_G"),
            ([*base, "--bogus"], "unknown option: --bogus"),
            ([*base, "--src"], "--src needs a group"),
            ([*base, "--exclude-src"], "--exclude-src needs addresses"),
            ([*base, "--window"], "--window needs a value"),
            ([*base, "--exclude-src", "300.1.1.1"], "invalid address range: 300.1.1.1"),
            (
                [*base, "--exclude-src", "10.0.0.0/33"],
                "invalid prefix length: 10.0.0.0/33",
            ),
            ([*base, "--exclude-src", "::1/129"], "invalid prefix length: ::1/129"),
            ([*base, "--exclude-src", "1::2::3"], "invalid address range"),
            ([*base, "--exclude-src", ":1:2:3:4:5:6:7"], "invalid address range"),
            ([*base, "--exclude-src", "1:2:3:4:5:6:7:8:9"], "invalid address range"),
            ([*base, "--exclude-src", "::ffff:1.2.3.4"], "invalid address range"),
            ([*base, "--exclude-src", "abc"], "invalid address range: abc"),
            ([*base, "--exclude-src", "a b"], "invalid address range"),
        ]
        for argv, text in cases:
            with self.subTest(argv=argv[-3:]):
                code, out, err, fake = self.cli(*argv)
                self.assertEqual(code, 2, err)
                self.assertIn(text, err)
                self.assertEqual((out, fake.calls), ("", []))

    def test_a_group_with_no_ranges_is_site_data_gone_wrong_and_is_refused(self):
        code, _, err, fake = self.cli(
            "top", "--vantage", "inside-fw", "--by", "source", "--not-src", "empty"
        )
        self.assertEqual((code, fake.calls), (1, []))
        self.assertIn("has no address ranges; refusing to run", err)

    def test_valid_address_ranges_are_accepted(self):
        for text in (
            "10.1.2.3",
            "10.0.0.0/8",
            "010.001.001.001",
            "2001:db8::/32",
            "::1",
            "::",
            "1::",
            "1:2:3:4:5:6:7:8",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    self.cli(
                        "top",
                        "--vantage",
                        "inside-fw",
                        "--by",
                        "source",
                        "--exclude-src",
                        text,
                    )[0],
                    0,
                )

    def test_at_most_four_of_each_filter(self):
        args = ["top", "--vantage", "inside-fw", "--by", "source"]
        self.assertEqual(self.cli(*args, *["--src", "lobs"] * 4)[0], 0)
        code, _, err, _ = self.cli(*args, *["--src", "lobs"] * 5)
        self.assertEqual((code, "at most 4 of each filter" in err), (2, True))

    def test_too_many_excluded_ranges_are_refused(self):
        many = ",".join(f"10.{i // 256}.{i % 256}.0/24" for i in range(300))
        code, _, err, _ = self.cli(
            "top", "--vantage", "inside-fw", "--by", "source", "--exclude-src", many
        )
        self.assertEqual((code, "too many address ranges" in err), (2, True))

    def test_by_exporter_is_refused_for_more_than_ten_exporters(self):
        hosts = ",".join(f"sw-{i:02d}" for i in range(11))
        self.site_file.write_text(SITE.replace("sw-01,sw-02", hosts))
        code, _, err, _ = self.cli("bandwidth", "--vantage", "edge-sw", "--by-exporter")
        self.assertEqual((code, "more than 10 exporters" in err), (1, True))

    def test_help_and_no_command_print_the_usage_without_the_site_file(self):
        self.site_file.unlink()
        for argv in ([], ["--help"], ["-h"]):
            code, out, _, fake = self.cli(*argv)
            self.assertEqual((code, fake.calls), (0, []))
            self.assertIn("Usage: flow.py COMMAND [options]", out)

    def test_bad_site_data_is_refused_not_turned_into_an_empty_group(self):
        self.site_file.write_text(
            SITE.replace(
                "FLOW_RANGES_LOBS=10.169.0.0/19,10.165.224.0/20",
                "FLOW_RANGES_LOBS=10.169.0.0/99",
            )
        )
        code, _, err, _ = self.cli(
            "top", "--vantage", "inside-fw", "--by", "source", "--not-src", "lobs"
        )
        self.assertEqual(code, 1)
        self.assertIn("invalid prefix length", err)
        self.site_file.write_text(
            SITE.replace(
                "FLOW_VANTAGE_INSIDE_FW_SAMPLING=1", "FLOW_VANTAGE_INSIDE_FW_SAMPLING=0"
            )
        )
        code, _, err, _ = self.cli("top", "--vantage", "inside-fw", "--by", "source")
        self.assertEqual((code, "unexpected value" in err), (1, True))

    def test_a_site_url_with_a_path_or_outside_the_domain_is_refused(self):
        for url in (
            "https://kibana.example.nsls2.bnl.gov/x",
            "https://kibana.example.com",
            "http://kibana.example.nsls2.bnl.gov",
        ):
            with self.subTest(url=url):
                self.site_file.write_text(
                    SITE.replace("https://kibana.example.nsls2.bnl.gov", url)
                )
                code, _, err, fake = self.cli("health")
                self.assertEqual((code, fake.calls), (1, []))
                self.assertIn("KIBANA_NETENG_URL", err)

    def test_only_the_cluster_health_and_search_paths_are_allowed(self):
        self.assertTrue(any(p.fullmatch("/flow-inside/_search") for p in flow.ALLOWED))
        self.assertTrue(any(p.fullmatch("/_cluster/health") for p in flow.ALLOWED))
        for path in (
            "/_cat/indices",
            "/flow/_delete_by_query",
            "/flow/_search/extra",
            "/_all/_search/../x",
            "//_search",
        ):
            self.assertFalse(any(p.fullmatch(path) for p in flow.ALLOWED), path)


class Failures(Base):
    def test_auth_and_rate_limit_answers(self):
        cases = [
            (401, "Token rejected"),
            (403, "lacks the Logs.Read role, or this host is not an allowed caller."),
            (429, "rate limiting requests (HTTP 429)"),
        ]
        for status, text in cases:
            with self.subTest(status=status):
                code, _, err, _ = self.cli("health", fake=FakeTransport(status, {}))
                self.assertEqual(code, 1)
                self.assertIn(text, err)

    def test_other_http_errors_show_the_reason_or_the_type(self):
        code, _, err, _ = self.cli(
            "health",
            fake=FakeTransport(500, {"error": {"reason": "boom", "type": "t"}}),
        )
        self.assertEqual(
            (code, err.startswith("HTTP 500 from the flow service.\nboom")), (1, True)
        )
        _, _, err, _ = self.cli(
            "health", fake=FakeTransport(500, {"error": {"type": "only type"}})
        )
        self.assertIn("only type", err)
        code, _, err, _ = self.cli("health", fake=FakeTransport(502, "<html>"))
        self.assertEqual(
            (code, err.startswith("HTTP 502 from the flow service.")), (1, True)
        )

    def test_an_error_inside_a_200_answer_is_reported(self):
        code, out, err, _ = self.cli(
            "top",
            "--vantage",
            "inside-fw",
            "--by",
            "source",
            fake=FakeTransport(200, {"error": {"reason": "bad thing", "type": "x"}}),
        )
        self.assertEqual((code, out, err), (1, "", "The search failed: bad thing\n"))

    def test_a_failed_connection_and_an_answer_that_is_not_json(self):
        def refuse(*args):
            raise ConnectionError("refused")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = flow.run(
                ["health"],
                site_file=self.site_file,
                transport=refuse,
                clock=FakeClock(),
            )
        self.assertEqual(code, 1)
        self.assertIn(
            "Request failed before a complete answer was received", err.getvalue()
        )
        code, _, err, _ = self.cli("health", fake=FakeTransport(200, "not json"))
        self.assertEqual((code, "not JSON" in err), (1, True))

    def test_an_answer_over_four_mebibytes_is_refused(self):
        code, _, err, _ = self.cli(
            "health", fake=FakeTransport(200, "x" * (4 * 2**20 + 1))
        )
        self.assertEqual((code, "larger than 4 MiB" in err), (1, True))


class StartUp(unittest.TestCase):
    def test_help_loads_nothing_heavy(self):
        code = (
            "import runpy, sys; sys.argv = sys.argv[1:]\n"
            "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\n"
            "except SystemExit:\n    pass\n"
            "print(sorted(m for m in ('asyncio', 'zoneinfo', 'websockets', 'urllib.request', 'http.client', 'ssl') if m in sys.modules))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(_SKILL / "scripts" / "flow.py"), "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ["[]"], result.stderr)


@unittest.skipUnless(shutil.which("uv"), "uv is not installed")
class Wrapper(unittest.TestCase):
    def test_flow_sh_runs_flow_py(self):
        result = subprocess.run(
            [str(_SKILL / "scripts" / "flow.sh"), "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Usage: flow.py COMMAND", result.stdout)

    def test_the_scripts_are_executable(self):
        for name in ("flow.py", "flow.sh"):
            self.assertTrue(os.access(_SKILL / "scripts" / name, os.X_OK), name)


if __name__ == "__main__":
    unittest.main()
