"""Tests for skills/alertmanager-read/scripts/alertmanager_read.py.

The script is called in the same process with a made-up site file, an unexpired made-up token, a fixed clock and a
fake transport that records every request. The answers are shaped like those of the Alertmanager v0.34.1 OpenAPI
file. No network, no real credentials, standard library only:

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
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("alertmanager_read.py needs Python 3.11 or newer")

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "alertmanager-read"
_spec = importlib.util.spec_from_file_location(
    "alertmanager_under_test", _SKILL / "scripts" / "alertmanager_read.py"
)
am = importlib.util.module_from_spec(_spec)
sys.modules["alertmanager_under_test"] = am
_spec.loader.exec_module(am)

HOST = "alerts.example.nsls2.bnl.gov"
SITE = f"""\
ALERTMANAGER_API_URL=https://{HOST}
ALERTMANAGER_API_ROLE=Alerts.Read
OBS_TOKEN_SUBPATH=observability/token
OBS_TOKEN_HELPER=token-helper.sh
OBS_SCOPE=access_as_user
"""
NOW = 1794668400 + 2 * 3600 + 5 * 60  # 2026-11-14 17:05:00 UTC, 12:05 EST
STARTED = "2026-11-14T15:00:00.000Z"  # 10:00 EST, 2 h 5 min before NOW
SILENCE_ID = "0b1f8a94-6a9c-4a35-9c0f-4c3a7a1d2e55"


def alert(name, severity, instance, state="active", **extra):
    return {
        "labels": {"alertname": name, "severity": severity, "instance": instance, "job": "node"},
        "annotations": {"summary": f"{name} on {instance}", "description": "longer text"},
        "startsAt": STARTED,
        "endsAt": "2026-11-14T17:10:00.000Z",
        "updatedAt": "2026-11-14T17:04:00.000Z",
        "fingerprint": "abc123",
        "receivers": [{"name": "default-receiver"}],
        "status": {"state": state, "silencedBy": [], "inhibitedBy": [], "mutedBy": [], **extra},
    }  # fmt: skip


ALERTS = [
    alert("DiskFull", "warning", "ls2.example.org"),
    alert("NodeDown", "critical", "ls3.example.org"),
    alert("Chatty", "info", "ls1.example.org"),
]
GROUPS = [
    {
        "labels": {"alertname": "NodeDown"},
        "routeLabels": {"alertname": "NodeDown"},
        "receiver": {"name": "oncall-receiver"},
        "alerts": [alert("NodeDown", "critical", "ls3.example.org")],
    }
]
SILENCE = {
    "id": SILENCE_ID,
    "status": {"state": "active"},
    "updatedAt": "2026-11-14T16:00:00.000Z",
    "startsAt": "2026-11-14T16:00:00.000Z",
    "endsAt": "2026-11-14T18:00:00.000Z",
    "createdBy": "jdoe",
    "comment": "replacing the disk, ticket 123",
    "matchers": [
        {"name": "instance", "value": "ls3.example.org", "isRegex": False, "isEqual": True},
        {"name": "alertname", "value": "Disk.*", "isRegex": True, "isEqual": False},
    ],
}  # fmt: skip
ANSWERS = {
    "/-/healthy": "OK",
    "/api/v2/alerts": ALERTS,
    "/api/v2/alerts/groups": GROUPS,
    "/api/v2/silences": [SILENCE],
    f"/api/v2/silence/{SILENCE_ID}": SILENCE,
    "/api/v2/receivers": [{"name": "default-receiver"}, {"name": "oncall-receiver"}],
}


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


class FakeClock:
    def now_ns(self) -> int:
        return NOW * 10**9

    def sleep(self, seconds: float) -> None:
        pass


class FakeTransport:
    """Answers by path. It is called with (url, headers, timeout) only: a request with a body would fail."""

    def __init__(self, answers=None, status: int = 200, body: str | None = None):
        self.answers, self.status, self.body = answers or ANSWERS, status, body
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers))
        if self.body is not None:
            return self.status, self.body.encode(), {}
        path = urllib.parse.urlsplit(url).path
        answer = self.answers.get(path)
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return self.status, text.encode(), {}

    def request(self, index: int = 0) -> tuple[str, str, list[tuple[str, str]]]:
        parts = urllib.parse.urlsplit(self.calls[index][0])
        return (
            parts.netloc,
            parts.path,
            urllib.parse.parse_qsl(parts.query, keep_blank_values=True),
        )


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="alertmanager-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.site_file = self.root / "nsls2.env"
        self.site_file.write_text(SITE)
        creds = self.root / "creds" / "observability"
        creds.mkdir(parents=True)
        self.token = f"{_b64({'alg': 'none'})}.{_b64({'exp': NOW + 3600})}.sig"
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
            code = am.run(
                list(argv), site_file=self.site_file, transport=fake, clock=FakeClock()
            )
        return code, out.getvalue(), err.getvalue(), fake


class Requests(Base):
    def test_alerts_asks_for_firing_alerts_only_by_default(self):
        code, _, err, fake = self.cli("alerts")
        self.assertEqual(code, 0, err)
        host, path, params = fake.request()
        self.assertEqual((host, path), (HOST, "/api/v2/alerts"))
        self.assertEqual(
            params, [("active", "true"), ("silenced", "false"), ("inhibited", "false")]
        )

    def test_alert_options_become_parameters(self):
        _, _, _, fake = self.cli(
            "alerts", "--silenced", "--inhibited", "--receiver", "pager.*",
            "--filter", 'alertname="NodeDown"', "--filter", 'instance=~"ls3.*"',
        )  # fmt: skip
        self.assertEqual(
            fake.request()[2],
            [("active", "true"), ("silenced", "true"), ("inhibited", "true"), ("receiver", "pager.*"),
             ("filter", 'alertname="NodeDown"'), ("filter", 'instance=~"ls3.*"')],
        )  # fmt: skip

    def test_groups_uses_the_same_parameters_on_the_groups_path(self):
        _, _, _, fake = self.cli("groups", "--filter", 'severity="critical"')
        _, path, params = fake.request()
        self.assertEqual(path, "/api/v2/alerts/groups")
        self.assertIn(("filter", 'severity="critical"'), params)

    def test_silences_state_becomes_the_three_flags(self):
        cases = {
            "current": ("true", "true", "false"),
            "active": ("true", "false", "false"),
            "pending": ("false", "true", "false"),
            "expired": ("false", "false", "true"),
            "all": ("true", "true", "true"),
        }
        for state, (active, pending, expired) in cases.items():
            _, _, _, fake = self.cli("silences", "--state", state)
            self.assertEqual(
                fake.request()[2],
                [("active", active), ("pending", pending), ("expired", expired)],
                state,
            )

    def test_one_silence_and_the_receivers_and_health(self):
        self.assertEqual(
            self.cli("silence", SILENCE_ID.upper())[3].request()[1],
            f"/api/v2/silence/{SILENCE_ID}",
        )
        self.assertEqual(self.cli("receivers")[3].request()[1], "/api/v2/receivers")
        code, out, _, fake = self.cli("health")
        self.assertEqual(
            (code, out.strip(), fake.request()[1]), (0, "OK", "/-/healthy")
        )

    def test_every_command_makes_exactly_one_get_and_sends_the_token_in_a_header_only(
        self,
    ):
        for argv in (
            ["alerts"],
            ["groups"],
            ["silences"],
            ["silence", SILENCE_ID],
            ["receivers"],
            ["health"],
        ):
            code, out, err, fake = self.cli(*argv)
            self.assertEqual((code, len(fake.calls)), (0, 1), argv)
            url, headers = fake.calls[0]
            self.assertEqual(headers["Authorization"], f"Bearer {self.token}")
            self.assertNotIn(self.token, url + out + err)


class Refusals(Base):
    def test_bad_arguments_stop_before_any_request(self):
        cases = [
            ["alerts", "--filter", "no operator"],
            ["alerts", "--filter", '{alertname="x"}'],
            ["alerts", "--filter", "alertname="],
            ["alerts", "--receiver", "bad;receiver"],
            ["alerts", "--receiver", "bad\nreceiver"],
            ["alerts"] + ["--filter", 'severity="critical"'] * 11,
            ["groups"] + ["--filter", 'severity="critical"'] * 11,
            ["silences"] + ["--filter", 'severity="critical"'] * 11,
            ["alerts", "--limit", "0"],
            ["alerts", "--limit", "100000"],
            ["silence", "not-a-uuid"],
            ["silence", SILENCE_ID + "/../status"],
            ["silences", "--state", "deleted"],
            ["status"],
            ["delete", SILENCE_ID],
            [],
        ]
        for argv in cases:
            code, _, _, fake = self.cli(*argv)
            self.assertEqual((code, fake.calls), (2, []), argv)

    def test_a_quoted_label_name_is_accepted_in_a_filter(self):
        # matchers_text() prints a label name that is not an identifier in quotes; it must be usable as a filter.
        for command in ("alerts", "groups", "silences"):
            flt = '"odd.name"="v"'
            code, _, err, fake = self.cli(command, "--filter", flt)
            self.assertEqual(code, 0, (command, err))
            self.assertIn(("filter", flt), fake.request()[2])
        for bad in ('"odd.name"', '""="v"', '"a"b"="v"', '"a\nb"="v"', '"a\\"="v"x'):
            self.assertEqual(self.cli("alerts", "--filter", bad)[0], 2, bad)

    def test_eleven_filters_are_refused_not_cut_to_ten(self):
        code, _, err, fake = self.cli(
            "alerts", *(["--filter", 'severity="critical"'] * 11)
        )
        self.assertEqual((code, fake.calls), (2, []))
        self.assertIn("At most 10 --filter options", err)

    def test_ten_filters_are_all_sent(self):
        filters = [f'l{i}="v"' for i in range(10)]
        argv = [a for f in filters for a in ("--filter", f)]
        code, _, err, fake = self.cli("alerts", *argv)
        self.assertEqual(code, 0, err)
        sent = [v for k, v in fake.request()[2] if k == "filter"]
        self.assertEqual(sent, filters)

    def test_receiver_patterns_with_classes_escapes_and_counts_are_accepted(self):
        for pattern in (
            "pagerduty-[12]",
            r"pagerduty-\w+",
            "pagerduty-[0-9]{1,3}",
            "a,b",
        ):
            code, _, err, fake = self.cli("alerts", "--receiver", pattern)
            self.assertEqual(code, 0, (pattern, err))
            self.assertIn(("receiver", pattern), fake.request()[2])

    def test_the_allow_list_is_exactly_the_published_paths(self):
        def allowed(path):
            return any(p.fullmatch(path) for p in am.ALLOWED)

        for path in ["/-/healthy", "/api/v2/alerts", "/api/v2/alerts/groups", "/api/v2/silences",
                     "/api/v2/receivers", f"/api/v2/silence/{SILENCE_ID}"]:  # fmt: skip
            self.assertTrue(allowed(path), path)
        for path in ["/api/v2/status", "/-/reload", "/-/ready", "/api/v2/alerts/", "/api/v2/silence",
                     "/api/v2/silence/x", f"/api/v2/silence/{SILENCE_ID}/", f"/api/v2/silence/{SILENCE_ID}/../status",
                     "/api/v1/alerts", "/metrics", "//api/v2/alerts", "/api/v2/ALERTS"]:  # fmt: skip
            self.assertFalse(allowed(path), path)

    def test_the_client_refuses_a_path_off_the_list_and_a_host_change(self):
        where = am.lib.endpoint(
            am.lib.SiteFile(self.site_file),
            "ALERTMANAGER_API_URL",
            "ALERTMANAGER_API_ROLE",
        )
        fake = FakeTransport()
        client = am.lib.Client(where, FakeClock(), fake, am.ALLOWED)
        for path in ("/api/v2/status", "@evil.example/api/v2/alerts"):
            with self.assertRaises(am.lib.Exit):
                client.get(path)
        self.assertEqual(fake.calls, [])

    def test_the_script_has_no_way_to_send_anything_but_get(self):
        source = (_SKILL / "scripts" / "alertmanager_read.py").read_text()
        for word in ("POST", "DELETE", "PUT", "PATCH", "body="):
            self.assertNotIn(word, source, word)


class Output(Base):
    def test_alerts_text_is_worst_first_with_eastern_times_and_a_summary(self):
        code, out, err, _ = self.cli("alerts")
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        self.assertLess(out.index("NodeDown"), out.index("DiskFull"))
        self.assertLess(out.index("DiskFull"), out.index("Chatty"))
        self.assertIn("since 2026-11-14 10:00:00 EST (2h05m)", lines[0])
        self.assertIn("critical", lines[0])
        self.assertIn("ls3.example.org", lines[0])
        self.assertIn("receivers default-receiver", lines[0])
        self.assertEqual(lines[1].strip(), "NodeDown on ls3.example.org")
        self.assertEqual(lines[-1], "3 alerts (1 critical, 1 warning, 1 info)")

    def test_labels_option_prints_every_label(self):
        _, out, _, _ = self.cli("alerts", "--labels")
        self.assertIn(
            "labels: alertname=NodeDown, instance=ls3.example.org, job=node, severity=critical",
            out,
        )

    def test_muted_alerts_name_the_time_interval(self):
        muted = alert(
            "NodeDown",
            "critical",
            "ls3.example.org",
            "suppressed",
            mutedBy=["weekends"],
        )
        fake = FakeTransport({**ANSWERS, "/api/v2/alerts": [muted]})
        _, out, _, _ = self.cli("alerts", "--silenced", fake=fake)
        self.assertIn("muted by time interval weekends", out)

    def test_the_silence_list_keeps_spaces_in_matcher_values(self):
        spaced = {
            **SILENCE,
            "matchers": [
                {
                    "name": "env",
                    "value": "prod  east",
                    "isRegex": False,
                    "isEqual": True,
                }
            ],
        }
        _, out, _, _ = self.cli(
            "silences", fake=FakeTransport({**ANSWERS, "/api/v2/silences": [spaced]})
        )
        self.assertIn('matchers: env="prod  east"', out)

    def test_groups_print_at_most_twenty_alerts_each(self):
        members = [
            alert("NodeDown", "critical", f"h{i:02d}.example.org", "active")
            for i in range(25)
        ]
        big = [{**GROUPS[0], "alerts": members}]
        fake = FakeTransport({**ANSWERS, "/api/v2/alerts/groups": big})
        code, out, err, _ = self.cli("groups", "--limit", "1", fake=fake)
        self.assertEqual(code, 0, err)
        self.assertIn("25 alerts (25 critical)", out)
        self.assertIn("h19.example.org", out)
        self.assertNotIn("h20.example.org", out)
        self.assertIn("… 5 more alerts in this group", out)
        self.assertIn("5 alerts not shown: at most 20 per group", err)
        code, out, err, _ = self.cli("--json", "groups", fake=fake)
        data = json.loads(out)
        self.assertEqual(
            (len(data[0]["alerts"]), data[0]["alertsTotal"], data[0]["alertsOmitted"]),
            (20, 25, 5),
        )
        self.assertIn("5 alerts not shown", err)

    def test_silenced_and_inhibited_are_explained(self):
        silenced = alert(
            "NodeDown",
            "critical",
            "ls3.example.org",
            "suppressed",
            silencedBy=[SILENCE_ID],
            inhibitedBy=["x"],
        )
        fake = FakeTransport({**ANSWERS, "/api/v2/alerts": [silenced]})
        _, out, _, _ = self.cli("alerts", "--silenced", fake=fake)
        self.assertIn(f"silenced by {SILENCE_ID}", out)
        self.assertIn("inhibited by 1 alert(s)", out)
        self.assertIn("suppressed", out)

    def test_limit_cuts_the_list_and_says_so(self):
        code, out, err, _ = self.cli("alerts", "--limit", "1")
        self.assertEqual(code, 0)
        self.assertIn("NodeDown", out)
        self.assertNotIn("DiskFull", out)
        self.assertIn("2 more not shown", err)
        self.assertTrue(out.splitlines()[-1].startswith("3 alerts"))

    def test_summary_counts_by_name_and_severity_worst_first_then_most(self):
        many = [
            alert("DiskFull", "warning", "ls2.example.org"),
            {**alert("DiskFull", "warning", "ls4.example.org"), "startsAt": "2026-11-14T17:00:00.000Z"},
            {**alert("DiskFull", "warning", "ls5.example.org"), "startsAt": "2026-11-13T17:05:00.000Z"},
            alert("Swap", "warning", "ls2.example.org"),
            alert("NodeDown", "critical", "ls3.example.org"),
            alert("Chatty", "info", "ls1.example.org"),
        ]  # fmt: skip
        fake = FakeTransport({**ANSWERS, "/api/v2/alerts": many})
        code, out, err, fake = self.cli("alerts", "--summary", fake=fake)
        self.assertEqual((code, len(fake.calls)), (0, 1), err)
        lines = out.splitlines()
        self.assertEqual([line.split()[:3] for line in lines[:4]],
                         [["1", "critical", "NodeDown"], ["3", "warning", "DiskFull"],
                          ["1", "warning", "Swap"], ["1", "info", "Chatty"]])  # fmt: skip
        self.assertIn(
            "newest 2026-11-14 12:00:00 EST (5m), oldest 2026-11-13 12:05:00 EST (1d00h)",
            lines[1],
        )
        self.assertNotIn("oldest", lines[0])
        self.assertNotIn("ls2.example.org", out)
        self.assertEqual(lines[-1], "6 alerts (1 critical, 4 warning, 1 info)")
        self.assertEqual(err, "")

    def test_summary_limit_counts_rows_and_json_gives_the_rows(self):
        code, out, err, _ = self.cli("alerts", "--summary", "--limit", "1")
        self.assertEqual(code, 0)
        self.assertIn("NodeDown", out)
        self.assertNotIn("DiskFull", out)
        self.assertIn("2 more alert names not shown", err)
        _, out, _, _ = self.cli("--json", "alerts", "--summary")
        self.assertEqual(json.loads(out)[0], {"alertname": "NodeDown", "severity": "critical", "count": 1,
                                              "suppressed": 0, "oldestStartsAt": STARTED,
                                              "newestStartsAt": STARTED})  # fmt: skip

    def test_summary_counts_suppressed_alerts_apart(self):
        both = [
            alert("NodeDown", "critical", "ls3.example.org"),
            alert("NodeDown", "critical", "ls4.example.org", "suppressed", silencedBy=[SILENCE_ID]),
        ]  # fmt: skip
        fake = FakeTransport({**ANSWERS, "/api/v2/alerts": both})
        _, out, _, _ = self.cli("alerts", "--summary", "--silenced", fake=fake)
        self.assertIn("    2  critical  NodeDown (1 suppressed)  newest", out)
        _, out, _, _ = self.cli("alerts", "--summary", fake=FakeTransport())
        self.assertNotIn("suppressed", out)

    def test_look_alike_alerts_show_the_labels_that_differ(self):
        def disk(mount, job="node"):
            a = alert("DiskFull", "warning", "ls2.example.org")
            a["labels"].update(mountpoint=mount, device="sda1", job=job)
            return a

        fake = FakeTransport({**ANSWERS, "/api/v2/alerts": [disk("/data"), disk("/"), alert("NodeDown", "critical", "ls3.example.org")]})  # fmt: skip
        _, out, _, _ = self.cli("alerts", fake=fake)
        self.assertIn("DiskFull  ls2.example.org (mountpoint=/)  since", out)
        self.assertIn("DiskFull  ls2.example.org (mountpoint=/data)  since", out)
        self.assertIn("NodeDown  ls3.example.org  since", out)
        self.assertNotIn("device=", out)
        _, out, _, _ = self.cli("alerts", "--labels", fake=fake)
        self.assertNotIn("(mountpoint=", out)
        groups = [{**GROUPS[0], "alerts": [disk("/data", "a"), disk("/data", "b")]}]
        fake = FakeTransport({**ANSWERS, "/api/v2/alerts/groups": groups})
        _, out, _, _ = self.cli("groups", fake=fake)
        self.assertIn("ls2.example.org (job=a)", out)
        self.assertIn("ls2.example.org (job=b)", out)

    def test_look_alike_alerts_keep_the_whitespace_that_tells_them_apart(self):
        def east(region):
            a = alert("DiskFull", "warning", "ls2.example.org")
            a["labels"]["region"] = region
            return a

        fake = FakeTransport({**ANSWERS, "/api/v2/alerts": [east("prod east"), east("prod  east")]})  # fmt: skip
        _, out, _, _ = self.cli("alerts", fake=fake)
        self.assertIn("ls2.example.org (region=prod east)  since", out)
        self.assertIn("ls2.example.org (region=prod  east)  since", out)

    def test_summary_and_labels_cannot_be_combined(self):
        code, _, _, fake = self.cli("alerts", "--summary", "--labels")
        self.assertEqual((code, fake.calls), (2, []))

    def test_json_prints_the_answer_not_text(self):
        code, out, _, _ = self.cli("alerts", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(
            [a["labels"]["alertname"] for a in json.loads(out)],
            ["NodeDown", "DiskFull", "Chatty"],
        )
        self.assertEqual(
            json.loads(self.cli("--json", "receivers")[1]), ANSWERS["/api/v2/receivers"]
        )

    def test_groups_text(self):
        _, out, _, _ = self.cli("groups")
        self.assertIn(
            "receiver oncall-receiver  {alertname=NodeDown}  1 alert (1 critical)",
            out,
        )
        self.assertIn("  active      critical  NodeDown  ls3.example.org", out)
        self.assertTrue(out.splitlines()[-1] == "1 group")

    def test_silences_text_shows_who_why_when_and_the_matchers(self):
        _, out, _, _ = self.cli("silences")
        self.assertIn(SILENCE_ID, out)
        self.assertIn("2026-11-14 11:00:00 EST to 2026-11-14 13:00:00 EST", out)
        self.assertIn('matchers: instance="ls3.example.org", alertname!~"Disk.*"', out)
        self.assertIn("by jdoe: replacing the disk, ticket 123", out)
        self.assertEqual(out.splitlines()[-1], "1 silence (current)")

    def test_silences_of_another_state_are_dropped_even_if_the_server_sends_them(self):
        expired = {
            **SILENCE,
            "id": "11111111-1111-4111-8111-111111111111",
            "status": {"state": "expired"},
        }
        fake = FakeTransport({**ANSWERS, "/api/v2/silences": [SILENCE, expired]})
        _, out, _, _ = self.cli("silences", fake=fake)
        self.assertNotIn("11111111", out)

    def test_receivers_text(self):
        self.assertEqual(
            self.cli("receivers")[1].split(), ["default-receiver", "oncall-receiver"]
        )

    def test_a_long_summary_is_cut(self):
        long = alert("NodeDown", "critical", "ls3.example.org")
        long["annotations"]["summary"] = "word " * 200
        fake = FakeTransport({**ANSWERS, "/api/v2/alerts": [long]})
        _, out, _, _ = self.cli("alerts", fake=fake)
        self.assertLessEqual(len(out.splitlines()[1].strip()), am.SUMMARY_WIDTH)
        self.assertIn("…", out)

    def test_an_answer_of_the_wrong_shape_is_reported(self):
        fake = FakeTransport({**ANSWERS, "/api/v2/alerts": {"status": "weird"}})
        code, _, err, _ = self.cli("alerts", fake=fake)
        self.assertEqual(code, 1)
        self.assertIn("not a list of alerts", err)


class Failures(Base):
    def test_a_rejected_token_and_a_missing_role_are_reported(self):
        code, _, err, fake = self.cli("alerts", fake=FakeTransport(status=401, body=""))
        self.assertEqual((code, len(fake.calls)), (1, 1))
        self.assertIn("Token rejected", err)
        code, _, err, _ = self.cli("alerts", fake=FakeTransport(status=403, body="{}"))
        self.assertEqual(code, 1)
        self.assertIn("lacks the Alerts.Read role", err)
        code, _, err, _ = self.cli(
            "alerts",
            fake=FakeTransport(status=403, body='{"error":"insufficient_scope"}'),
        )
        self.assertIn("lacks the access_as_user scope", err)

    def test_a_missing_token_names_the_helper_and_makes_no_request(self):
        self.token_file.unlink()
        code, _, err, fake = self.cli("health")
        self.assertEqual((code, fake.calls), (1, []))
        self.assertIn("token-helper.sh", err)

    def test_a_balancer_404_page_is_explained_without_printing_the_page(self):
        page = "<html><body>404 not found page text</body></html>"
        code, out, err, _ = self.cli(
            "alerts", fake=FakeTransport(status=404, body=page)
        )
        self.assertEqual(code, 22)
        self.assertIn(
            "not published by the API or the gateway's access rule for Alertmanager is not deployed",
            err,
        )
        self.assertNotIn("page text", out + err)
        code, _, err, _ = self.cli("health", fake=FakeTransport(status=404, body=page))
        self.assertEqual(code, 22)
        self.assertNotIn("page text", err)

    def test_alertmanagers_own_404_and_400_are_shown(self):
        code, _, err, _ = self.cli(
            "silence", SILENCE_ID, fake=FakeTransport(status=404, body='"not found"')
        )
        self.assertEqual(code, 22)
        self.assertIn("HTTP 404", err)
        code, out, err, _ = self.cli(
            "alerts", fake=FakeTransport(status=400, body='"bad matcher"')
        )
        self.assertEqual(code, 22)
        self.assertIn("HTTP 400", err)
        self.assertIn("bad matcher", out)

    def test_an_unknown_silence_id_is_named_not_blamed_on_the_balancer(self):
        # Alertmanager v0.34.1 answers an unknown silence ID with 404 and no body.
        code, out, err, _ = self.cli(
            "silence", SILENCE_ID, fake=FakeTransport(status=404, body="")
        )
        self.assertEqual(code, 22)
        self.assertIn(f"No silence with ID {SILENCE_ID}", err)
        self.assertNotIn("not deployed", err)
        self.assertEqual(out, "")

    def test_a_balancer_404_page_for_a_silence_is_still_explained(self):
        page = "<html><body>404 not found page text</body></html>"
        code, _, err, _ = self.cli(
            "silence", SILENCE_ID, fake=FakeTransport(status=404, body=page)
        )
        self.assertEqual(code, 22)
        self.assertIn("not deployed", err)
        self.assertNotIn("page text", err)

    def test_one_silence_keeps_spaces_in_values(self):
        silence = {
            "id": SILENCE_ID,
            "status": {"state": "active"},
            "startsAt": "2026-11-14T16:00:00Z",
            "endsAt": "2026-11-14T18:00:00Z",
            "createdBy": "jdoe",
            "comment": "two  spaces\nsecond line",
            "matchers": [
                {
                    "name": "env",
                    "value": "prod  east",
                    "isRegex": False,
                    "isEqual": True,
                }
            ],
        }
        _, out, _, _ = self.cli(
            "silence", SILENCE_ID, fake=FakeTransport(body=json.dumps(silence))
        )
        self.assertIn('matchers: env="prod  east"', out)
        self.assertIn("by jdoe: two  spaces\n      second line", out)

    def test_matcher_values_are_quoted_so_one_cannot_pass_for_two(self):
        tricky = {**SILENCE, "matchers": [
            {"name": "job", "value": 'a, instance=b', "isRegex": False, "isEqual": True},
            {"name": "path", "value": 'C:\\data "x"\nnext', "isRegex": True, "isEqual": False},
            {"name": "odd.name", "value": "v", "isRegex": False, "isEqual": True},
        ]}  # fmt: skip
        expected = 'matchers: job="a, instance=b", path!~"C:\\\\data \\"x\\"\\nnext", "odd.name"="v"'
        for argv, answers in (
            (["silences"], {**ANSWERS, "/api/v2/silences": [tricky]}),
            (["silence", SILENCE_ID], {**ANSWERS, f"/api/v2/silence/{SILENCE_ID}": tricky}),
        ):  # fmt: skip
            _, out, _, _ = self.cli(*argv, fake=FakeTransport(answers))
            self.assertIn(expected, out, argv)

    def test_an_empty_answer_says_what_was_left_out(self):
        empty = FakeTransport(
            {**ANSWERS, "/api/v2/alerts": [], "/api/v2/alerts/groups": []}
        )
        for argv in (["alerts"], ["alerts", "--summary"], ["groups"]):
            code, _, err, _ = self.cli(*argv, fake=empty)
            self.assertEqual(code, 0)
            self.assertIn("silenced and inhibited alerts are left out", err, argv)
            self.assertNotIn("--receiver", err, argv)
        _, _, err, _ = self.cli(
            "alerts", "--receiver", "im", "--silenced", "--inhibited", fake=empty
        )
        self.assertNotIn("silenced and inhibited", err)
        self.assertIn("--receiver must match a whole receiver name", err)
        _, _, err, _ = self.cli("alerts", "--silenced", "--inhibited", fake=empty)
        self.assertEqual(err, "")
        _, _, err, _ = self.cli("alerts")
        self.assertEqual(err, "")

    def test_an_empty_silence_search_explains_the_exact_match(self):
        empty = FakeTransport({**ANSWERS, "/api/v2/silences": []})
        _, out, err, _ = self.cli("silences", "--filter", 'instance="ls3"', fake=empty)
        self.assertEqual(out.splitlines()[-1], "0 silences (current)")
        self.assertIn("only silences with an identical matcher", err)
        self.assertIn("alerts --silenced --inhibited --filter", err)
        _, _, err, _ = self.cli("silences", fake=empty)
        self.assertEqual(err, "")

    def test_health_json_is_json(self):
        for argv in (["--json", "health"], ["health", "--json"]):
            code, out, err, _ = self.cli(*argv, fake=FakeTransport(body="OK"))
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out), {"healthy": True, "answer": "OK"})

    def test_health_time_out_is_reported_not_a_traceback(self):
        def timeout(url, headers, timeout):
            raise TimeoutError

        code, out, err, _ = self.cli("health", fake=timeout)
        self.assertEqual(code, 28)
        self.assertIn("timed out", err)
        self.assertNotIn("Traceback", out + err)

    def test_one_silence_shows_long_matchers_and_comment_whole(self):
        long_value = "x" * 300
        silence = {
            "id": SILENCE_ID,
            "status": {"state": "active"},
            "startsAt": "2026-11-14T16:00:00Z",
            "endsAt": "2026-11-14T18:00:00Z",
            "createdBy": "jdoe",
            "comment": "c" * 300,
            "matchers": [
                {
                    "name": "instance",
                    "value": long_value,
                    "isRegex": False,
                    "isEqual": True,
                }
            ],
        }
        _, out, _, _ = self.cli(
            "silence", SILENCE_ID, fake=FakeTransport(body=json.dumps(silence))
        )
        self.assertIn(f'matchers: instance="{long_value}"', out)
        self.assertIn("by jdoe: " + "c" * 300, out)
        self.assertNotIn("…", out)

    def test_a_server_error_is_reported_with_its_status(self):
        code, _, err, _ = self.cli("receivers", fake=FakeTransport(status=500, body=""))
        self.assertNotEqual(code, 0)
        self.assertIn("500", err)


class NoBypass(Base):
    def test_there_is_no_option_to_skip_the_token_api(self):
        self.assertNotIn(
            "alertmanager.example.nsls2.bnl.gov",
            (_SKILL / "scripts" / "alertmanager_read.py").read_text(),
        )
        for argv in (
            ["--direct", "alerts"],
            ["--url", "https://alertmanager.example.nsls2.bnl.gov", "alerts"],
        ):
            code, _, _, fake = self.cli(*argv)
            self.assertEqual((code, fake.calls), (2, []), argv)


class FromTheCommandLine(unittest.TestCase):
    def test_help_is_printed_and_exits_zero(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = am.run(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("alerts", out.getvalue())
        self.assertNotIn("--direct", out.getvalue())


if __name__ == "__main__":
    unittest.main()
