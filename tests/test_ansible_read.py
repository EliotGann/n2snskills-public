"""Tests for skills/ansible-read/scripts/ansible_read.py.

The script is called in the same process with a made-up site file, an unexpired made-up token, a fixed clock and a
fake transport that records every request. The answers are shaped like those of the automation controller 4.7 REST
API (AAP 2.6). No network, no real credentials, standard library only:

    python3 -m unittest discover -s tests

Secret-looking test values are put together while the tests run, so that no file holds one as a literal.
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("ansible_read.py needs Python 3.11 or newer")

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "ansible-read"
_spec = importlib.util.spec_from_file_location(
    "ansible_read_under_test", _SKILL / "scripts" / "ansible_read.py"
)
ar = importlib.util.module_from_spec(_spec)
sys.modules["ansible_read_under_test"] = ar
_spec.loader.exec_module(ar)

HOST = "aap.example.nsls2.bnl.gov"
SITE = f"""\
AAP_API_URL=https://{HOST}
AAP_API_ROLE=Ansible.Read
OBS_TOKEN_SUBPATH=observability/token
OBS_TOKEN_HELPER=token-helper.sh
OBS_SCOPE=access_as_user
"""
NOW = 1794668400 + 2 * 3600 + 5 * 60  # 2026-11-14 17:05:00 UTC, 12:05 EST
P = "/api/controller/v2"

# Values that look like secrets, made up while the tests run.
# written in two parts: a scanner reads the text "curl -u <something>" as a credential
CURL_U = "-" + "u"
WORD = "pass" + "word"
VALUE = "Zq7xLm4vRt"
VALUE2 = "Hh2kPw9d"
PEM_BEGIN = "-----BEGIN " + "RSA PRIVATE KEY-----"
PEM_END = "-----END " + "RSA PRIVATE KEY-----"
PEM = PEM_BEGIN + "\nMIIabc\ndef\n" + PEM_END
JWT = ".".join(
    ["eyJ" + "hbGciOiJub25lIn0", "eyJ" + "zdWIiOiJ4In0", "c2ln" + "bmF0dXJl"]
)
VAULT = "$ANSIBLE" + "_VAULT;1.1;AES256\n" + "6162" * 10 + "\n" + "6364" * 10


REFUSED = [
        "/api/gateway/v1/users/", "/api/gateway/v1/tokens/", "/api/gateway/v1/authenticators/",
        f"{P}/credentials/", f"{P}/credentials/3/", f"{P}/users/", f"{P}/settings/", f"{P}/activity_stream/",
        f"{P}/job_templates/17/launch/", f"{P}/jobs/103/relaunch/", f"{P}/jobs/103/cancel/",
        f"{P}/workflow_job_templates/17/launch/", f"{P}/hosts/42/", f"{P}/hosts/42/ansible_facts/",
        f"{P}/hosts/42/variable_data/", f"{P}/inventories/2/", f"{P}/inventory_sources/4/", f"{P}/projects/5/",
        f"{P}/schedules/8/", f"{P}/ad_hoc_commands/", f"{P}/jobs/103/extra_vars/", f"{P}/jobs", f"{P}/jobs/abc/",
        f"{P}/jobs/103/../../settings/", f"{P}/me/", "/api/controller/v2/jobs/103/stdout", "//evil.example/x",
]  # fmt: skip


def job(id_=101, status="successful", **extra):
    base = {
        "id": id_, "type": "job", "name": "baseline-update", "status": status, "failed": status == "failed",
        "started": "2026-11-14T15:00:00.000000Z", "finished": "2026-11-14T15:03:12.000000Z", "elapsed": 192.5,
        "launch_type": "manual", "job_type": "run", "limit": "xf00id1-ws2", "playbook": "baseline.yml",
        "scm_branch": "main", "scm_revision": "0123456789abcdef0123", "execution_node": "exec1", "controller_node": "ctl1",
        "forks": 5, "verbosity": 0, "workflow_job_id": None, "job_explanation": "",
        "extra_vars": json.dumps({WORD: VALUE}), "job_env": {"ANSIBLE_TOKEN": VALUE2}, "job_args": f"[\"--{WORD}\", \"{VALUE}\"]",
        "artifacts": {"note": VALUE}, "result_traceback": "",
        "summary_fields": {
            "job_template": {"id": 17, "name": "Baseline"}, "inventory": {"id": 2, "name": "NSLS2 hosts"},
            "project": {"id": 5, "name": "ansible"}, "created_by": {"id": 9, "username": "jdoe", "first_name": "J"},
            "instance_group": {"id": 1, "name": "default"},
            "host_status_counts": {"ok": 40, "failures": 1},
        },
    }  # fmt: skip
    base.update(extra)
    return base


JOBS = [
    job(103, "failed", job_explanation="Job failed"),
    job(102, "running", finished=None),
    job(101),
]
EVENTS = [
    {"counter": 40, "event": "runner_on_failed", "host_name": "ls3.example.org", "play": "baseline", "role": "chrony",
     "task": "restart chronyd", "event_data": {"res": {"msg": "service failed", "rc": 1, "stderr": "boom"}}},
    {"counter": 41, "event": "runner_on_unreachable", "host_name": "ls4.example.org", "play": "baseline", "role": None,
     "task": "Gathering Facts", "event_data": {"res": {"msg": "Failed to connect to the host via ssh"}}},
    {"counter": 42, "event": "runner_on_failed", "host_name": "ls5.example.org", "play": "p", "role": "r", "task": "t",
     "event_data": {"ignore_errors": True, "res": {"censored": "the output has been hidden due to no_log"}}},
    {"counter": 43, "event": "error", "host_name": "", "play": "", "role": "", "task": "", "event_data": {},
     "stdout": f"ERROR! Syntax Error while loading YAML. {WORD}={VALUE}"},
    {"counter": 39, "event": "runner_on_start", "host_name": "ls3.example.org", "play": "baseline", "role": "chrony",
     "task": "restart chronyd", "event_data": {}},
    {"counter": 99, "event": "playbook_on_stats", "host_name": "", "play": "", "role": "", "task": "", "event_data": {}},
]  # fmt: skip
SUMMARIES = [
    {"host_name": "ls2.example.org", "failed": False, "dark": 0, "ok": 20, "changed": 2, "failures": 0, "skipped": 1},
    {"host_name": "ls3.example.org", "failed": True, "dark": 0, "ok": 10, "changed": 0, "failures": 1, "skipped": 0},
    {"host_name": "ls4.example.org", "failed": True, "dark": 1, "ok": 0, "changed": 0, "failures": 0, "skipped": 0},
]  # fmt: skip
HOSTS = [{"id": 42, "name": "xf00id1-ws2.nsls2.bnl.local", "enabled": True, "has_active_failures": False,
          "last_job": 103, "variables": f"{WORD}: {VALUE}", "summary_fields": {"inventory": {"id": 2, "name": "NSLS2 hosts"}}}]  # fmt: skip
HOST_SUMMARIES = [
    {"job": 103, "failed": True, "ok": 3, "changed": 0, "dark": 0, "failures": 1,
     "created": "2026-11-14T15:03:20.000000Z",
     "summary_fields": {"job": {"id": 103, "name": "baseline-update", "status": "failed"}}},
]  # fmt: skip
TEMPLATE = {
    "id": 17, "name": "Baseline", "description": "Weekly baseline", "job_type": "run", "playbook": "baseline.yml", "limit": "",
    "status": "successful", "last_job_run": "2026-11-14T15:00:00Z", "last_job_failed": False, "next_job_run": "2026-11-21T09:00:00Z",
    "forks": 5, "verbosity": 0, "become_enabled": True, "survey_enabled": False, "ask_limit_on_launch": True,
    "ask_variables_on_launch": True, "ask_inventory_on_launch": False, "timeout": 0,
    "extra_vars": json.dumps({WORD: VALUE}),
    "summary_fields": {"inventory": {"name": "NSLS2 hosts"}, "project": {"name": "ansible"},
                       "credentials": [{"id": 3, "name": "machine-root", "kind": "ssh"}],
                       "labels": {"results": [{"name": "production"}]}},
}  # fmt: skip
SCHEDULES = [{"id": 8, "name": "nightly", "enabled": True, "next_run": "2026-11-15T09:00:00Z",
              "rrule": "DTSTART;TZID=America/New_York:20261101T040000 RRULE:FREQ=DAILY;INTERVAL=1",
              "extra_data": {WORD: VALUE}, "summary_fields": {"unified_job_template": {"name": "Baseline", "unified_job_type": "job"}}}]  # fmt: skip
PROJECTS = [{"id": 5, "name": "ansible", "scm_type": "git", "scm_branch": "main", "status": "successful",
             "scm_url": f"https://user:{VALUE}@github.example/NSLS2/ansible.git", "scm_revision": "0123456789abcdef",
             "last_job_run": "2026-11-14T14:00:00Z", "last_job_failed": False}]  # fmt: skip
UPDATES = [{"id": 70, "name": "ansible", "status": "failed", "failed": True, "started": "2026-11-14T14:00:00Z",
            "finished": "2026-11-14T14:00:09Z", "elapsed": 9.0, "job_explanation": "git fetch failed",
            "summary_fields": {"project": {"id": 5, "name": "ansible"}}}]  # fmt: skip
SOURCES = [{"id": 4, "name": "Foreman", "source": "scm", "status": "successful", "last_updated": "2026-11-14T16:00:00Z",
            "last_job_failed": False, "summary_fields": {"inventory": {"id": 2, "name": "NSLS2 hosts"}}}]  # fmt: skip
INSTANCES = [{"id": 1, "hostname": "aap-node1.example.org", "node_type": "control", "enabled": True, "capacity": 136,
              "consumed_capacity": 4, "percent_capacity_remaining": 97.0, "jobs_running": 1, "version": "4.7.8", "errors": ""}]  # fmt: skip
PING = {
    "ha": True, "version": "4.7.8", "active_node": "aap-node1.example.org",
    "instances": [{"node": "aap-node1.example.org", "node_type": "control", "capacity": 136, "version": "4.7.8",
                   "heartbeat": "2026-11-14T17:04:30Z", "uuid": "x"}],
    "instance_groups": [{"name": "default", "capacity": 136, "instances": ["aap-node1.example.org"]}],
}  # fmt: skip
WORKFLOW = job(300, "failed", name="Weekly update", limit="")
NODES = [
    {"id": 1, "job": 301, "do_not_run": False, "summary_fields": {
        "unified_job_template": {"name": "Update", "unified_job_type": "job"}, "job": {"id": 301, "status": "successful", "elapsed": 75.0}}},
    {"id": 2, "job": None, "do_not_run": True, "summary_fields": {"unified_job_template": {"name": "Reboot", "unified_job_type": "job"}}},
]  # fmt: skip


def listing(results, count=None):
    return {
        "count": len(results) if count is None else count,
        "next": None,
        "previous": None,
        "results": results,
    }


def stdout_of(lines):
    """A job whose console output is `lines`: the first call asks for line 0 to 1 and learns the length."""

    def answer(params):
        wanted = dict(params)
        total = len(lines)
        start, end = (
            int(wanted.get("start_line", 0)),
            int(wanted.get("end_line", total)),
        )
        return {
            "range": {"start": start, "end": min(end, total), "absolute_end": total},
            "content": "\n".join(lines[start:end]),
        }

    return answer


OUTPUT = [f"line {i + 1}" for i in range(250)]
OUTPUT[248] = f"\x1b[0;31mfatal: {WORD}={VALUE} rejected\x1b[0m"
stdout_answer = stdout_of(OUTPUT)


def events_answer(params):
    """The controller applies event__in; so does this."""
    wanted = dict(params).get("event__in")
    return listing([e for e in EVENTS if not wanted or e["event"] in wanted.split(",")])


def summaries_answer(params):
    wanted = dict(params)
    rows = [r for r in SUMMARIES if wanted.get("failed") != "true" or r["failed"]]
    return listing(rows[: int(wanted.get("page_size", 25))], len(rows))


ANSWERS = {
    f"{P}/ping/": PING,
    f"{P}/jobs/": listing(JOBS),
    f"{P}/jobs/103/": job(
        103,
        "failed",
        job_explanation="Job failed",
        result_traceback=f"Traceback ... {WORD}={VALUE}",
    ),
    f"{P}/jobs/103/job_events/": events_answer,
    f"{P}/jobs/103/job_host_summaries/": summaries_answer,
    f"{P}/jobs/103/stdout/": stdout_answer,
    f"{P}/workflow_jobs/300/": WORKFLOW,
    f"{P}/workflow_jobs/300/workflow_nodes/": listing(NODES),
    f"{P}/hosts/": lambda params: listing(
        HOSTS if dict(params).get("name") == "xf00id1-ws2.nsls2.bnl.local" else []
    ),
    f"{P}/hosts/42/job_host_summaries/": listing(HOST_SUMMARIES, 12),
    f"{P}/job_templates/": listing([TEMPLATE]),
    f"{P}/job_templates/17/": TEMPLATE,
    f"{P}/workflow_job_templates/": listing([TEMPLATE]),
    f"{P}/workflow_job_templates/17/": TEMPLATE,
    f"{P}/schedules/": listing(SCHEDULES),
    f"{P}/projects/": listing(PROJECTS),
    f"{P}/project_updates/": listing(UPDATES),
    f"{P}/inventory_sources/": listing(SOURCES),
    f"{P}/instances/": listing(INSTANCES),
}


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


class FakeClock:
    def now_ns(self) -> int:
        return NOW * 10**9

    def sleep(self, seconds: float) -> None:
        pass


class FakeTransport:
    """Answers by path (a value may be a function of the query parameters). It is called with (url, headers,
    timeout) only: a request with a body would fail."""

    def __init__(self, answers=None, status: int = 200, body: str | None = None):
        self.answers, self.status, self.body = answers or ANSWERS, status, body
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers))
        if self.body is not None:
            return self.status, self.body.encode(), {}
        parts = urllib.parse.urlsplit(url)
        answer = self.answers.get(parts.path)
        if callable(answer):
            answer = answer(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
        if answer is None:
            return 404, b'{"detail": "Not found."}', {}
        return (
            self.status,
            (answer if isinstance(answer, str) else json.dumps(answer)).encode(),
            {},
        )

    def request(self, index: int = 0) -> tuple[str, str, list[tuple[str, str]]]:
        parts = urllib.parse.urlsplit(self.calls[index][0])
        return (
            parts.netloc,
            parts.path,
            urllib.parse.parse_qsl(parts.query, keep_blank_values=True),
        )


class Slow(FakeTransport):
    def __call__(self, url, headers, timeout):
        raise TimeoutError


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ansible-read-test-"))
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
            code = ar.run(
                list(argv), site_file=self.site_file, transport=fake, clock=FakeClock()
            )
        return code, out.getvalue(), err.getvalue(), fake


class Requests(Base):
    def test_jobs_default(self):
        code, out, err, fake = self.cli("jobs")
        self.assertEqual(code, 0, err)
        host, path, params = fake.request()
        self.assertEqual((host, path), (HOST, f"{P}/jobs/"))
        self.assertEqual(params, [("order_by", "-id"), ("page_size", "25")])
        self.assertIn("103  failed", out)
        self.assertIn("3 jobs match", out)

    def test_jobs_filters_become_parameters(self):
        code, _, err, fake = self.cli(
            "jobs", "--failed", "--running", "--status", "canceled", "--template", "17", "--name", "base",
            "--host", "ls3", "--user", "jdoe", "--since", "6h", "--max", "50",
        )  # fmt: skip
        self.assertEqual(code, 0, err)
        self.assertEqual(
            fake.request()[2],
            [("order_by", "-id"), ("status__in", "canceled,failed,error,pending,waiting,running"), ("job_template", "17"),
             ("name__icontains", "base"), ("limit__icontains", "ls3"), ("created_by__username", "jdoe"),
             ("created__gt", "2026-11-14T11:05:00Z"), ("page_size", "50")],
        )  # fmt: skip

    def test_job_text_has_the_facts_and_no_secrets(self):
        code, out, err, fake = self.cli("job", "103")
        self.assertEqual(code, 0, err)
        self.assertEqual(fake.request()[1], f"{P}/jobs/103/")
        for want in (
            "failed",
            "Baseline",
            "NSLS2 hosts",
            "baseline.yml",
            "0123456789ab",
            "by jdoe",
            "hosts: failures 1, ok 40",
            "Job failed",
        ):
            self.assertIn(want, out)
        self.assertNotIn(VALUE, out)
        self.assertNotIn(VALUE2, out)

    def test_job_json_is_a_whitelist(self):
        _, out, _, _ = self.cli("--json", "job", "103")
        data = json.loads(out)
        for dropped in ("extra_vars", "job_env", "job_args", "artifacts"):
            self.assertNotIn(dropped, data)
        self.assertNotIn(VALUE, out)
        self.assertEqual(data["template"], {"id": 17, "name": "Baseline"})
        self.assertEqual(data["launched_by"], "jdoe")

    def test_job_counts_and_workflow_link_in_either_place(self):
        top = job(
            103,
            "failed",
            summary_fields={"job_template": {"id": 17, "name": "Baseline"}},
            host_status_counts={"ok": 7},
        )
        answers = {**ANSWERS, f"{P}/jobs/103/": top}
        _, out, _, _ = self.cli("--json", "job", "103", fake=FakeTransport(answers))
        self.assertEqual(json.loads(out)["host_status_counts"], {"ok": 7})
        linked = job(
            103,
            "failed",
            summary_fields={
                "source_workflow_job": {"id": 300, "name": "Weekly update"}
            },
        )
        answers = {**ANSWERS, f"{P}/jobs/103/": linked}
        _, out, _, _ = self.cli("job", "103", fake=FakeTransport(answers))
        self.assertIn("part of workflow job 300", out)

    def test_text_and_json_mask_the_same_names(self):
        named = {**TEMPLATE, "name": f"deploy {WORD}={VALUE}"}
        answers = {
            **ANSWERS,
            f"{P}/job_templates/": listing([named]),
            f"{P}/jobs/": listing([job(103, name=f"run {WORD}={VALUE}")]),
        }
        for command in (("templates",), ("jobs",)):
            for flag in ((), ("--json",)):
                _, out, _, _ = self.cli(*flag, *command, fake=FakeTransport(answers))
                self.assertNotIn(VALUE, out, (command, flag))
                self.assertIn("[redacted]", out, (command, flag))

    def test_a_workflow_link_at_the_top_level(self):
        answers = {**ANSWERS, f"{P}/jobs/103/": job(103, "failed", workflow_job_id=301)}
        _, out, _, _ = self.cli("job", "103", fake=FakeTransport(answers))
        self.assertIn("part of workflow job 301", out)

    def test_a_workflow_job_shows_its_template_and_unreachable_counts(self):
        flow = job(300, "failed", name="Weekly update", summary_fields={"workflow_job_template": {"id": 55, "name": "Weekly"},
                                                                          "host_status_counts": {"dark": 2, "ok": 5}})  # fmt: skip
        answers = {**ANSWERS, f"{P}/workflow_jobs/300/": flow, f"{P}/jobs/103/": flow}
        _, out, _, _ = self.cli(
            "--json", "workflow-job", "300", fake=FakeTransport(answers)
        )
        self.assertEqual(
            json.loads(out)["workflow_job"]["template"], {"id": 55, "name": "Weekly"}
        )
        _, out, _, _ = self.cli("job", "103", fake=FakeTransport(answers))
        self.assertIn("hosts: ok 5, unreachable 2", out)

    def test_json_flag_may_follow_the_command(self):
        _, out, _, _ = self.cli("job", "103", "--json")
        self.assertEqual(json.loads(out)["id"], 103)

    def test_times_are_eastern(self):
        _, out, _, _ = self.cli("jobs")
        self.assertIn("2026-11-14 10:00:00 EST", out)

    def test_job_events_ask_for_failed_event_types_and_show_only_those(self):
        code, out, err, fake = self.cli("job-events", "103")
        self.assertEqual(code, 0, err)
        kinds = "runner_on_failed,runner_on_unreachable,runner_item_on_failed,runner_on_async_failed,error"
        self.assertEqual(
            fake.request()[1:],
            (f"{P}/jobs/103/job_events/", [("event__in", kinds), ("order_by", "counter"), ("page_size", "50")]),
        )  # fmt: skip
        self.assertIn(
            "#40 runner_on_failed host=ls3.example.org role=chrony task=restart chronyd",
            out,
        )
        self.assertIn("msg: service failed", out)
        self.assertIn("rc=1", out)
        self.assertIn("runner_on_unreachable", out)
        self.assertIn("(ignored)", out)
        self.assertIn("result hidden by no_log", out)
        self.assertIn("#43 error", out)
        self.assertIn(f"Syntax Error while loading YAML. {WORD}=[redacted]", out)
        self.assertNotIn("playbook_on_stats", out)
        self.assertNotIn("runner_on_start", out)
        self.assertNotIn(VALUE, out)
        self.assertIn("4 failed or unreachable task results shown", out)

    def test_job_events_keep_only_failed_types_even_if_the_controller_ignores_the_filter(
        self,
    ):
        answers = {**ANSWERS, f"{P}/jobs/103/job_events/": listing(EVENTS)}
        _, out, _, _ = self.cli("job-events", "103", fake=FakeTransport(answers))
        self.assertNotIn("runner_on_start", out)
        self.assertNotIn("playbook_on_stats", out)

    def test_job_hosts_default_lists_the_failed_and_unreachable_hosts(self):
        code, out, err, fake = self.cli("job-hosts", "103")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            fake.request(0)[2],
            [("failed", "true"), ("order_by", "host_name"), ("page_size", "100")],
        )
        self.assertEqual(fake.request(1)[2], [("page_size", "1")])
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("ls3.example.org") and "FAILED" in lines[0])
        self.assertTrue(
            lines[1].startswith("ls4.example.org") and "UNREACHABLE" in lines[1]
        )
        self.assertNotIn("ls2.example.org", out)
        self.assertIn("3 hosts: 2 failed or unreachable (--all lists every host)", out)

    def test_job_hosts_all_puts_problems_first(self):
        code, out, err, fake = self.cli("job-hosts", "103", "--all")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(
            fake.request()[2], [("order_by", "host_name"), ("page_size", "200")]
        )
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("ls3.example.org") and "FAILED" in lines[0])
        self.assertTrue(
            lines[1].startswith("ls4.example.org") and "UNREACHABLE" in lines[1]
        )
        self.assertTrue(lines[2].startswith("ls2.example.org") and " ok " in lines[2])
        self.assertIn("3 hosts: 2 failed or unreachable", out)

    def test_job_stdout_tail_reads_some_lines_above_the_window_and_masks(self):
        code, out, err, fake = self.cli("job-stdout", "103", "--lines", "5")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(
            fake.request(0)[2],
            [("format", "json"), ("start_line", "0"), ("end_line", "1")],
        )
        self.assertEqual(
            fake.request(1)[2],
            [("format", "json"), ("start_line", "145"), ("end_line", "250")],
        )
        self.assertEqual(out.splitlines()[0], "line 246")
        self.assertEqual(len(out.splitlines()), 5)
        self.assertIn(f"{WORD}=[redacted] rejected", out)
        self.assertNotIn(VALUE, out)
        self.assertNotIn("\x1b", out)
        self.assertIn("The last 5 lines of 250", err)

    def test_job_stdout_head(self):
        _, out, err, fake = self.cli("job-stdout", "103", "--head", "--lines", "3")
        self.assertEqual(
            fake.request(1)[2],
            [("format", "json"), ("start_line", "0"), ("end_line", "3")],
        )
        self.assertEqual(out.splitlines(), ["line 1", "line 2", "line 3"])
        self.assertIn("The first 3 lines of 250", err)

    def test_job_stdout_refuses_to_read_everything_when_the_length_is_unknown(self):
        answers = {**ANSWERS, f"{P}/jobs/103/stdout/": {"content": "x"}}
        code, _, err, fake = self.cli("job-stdout", "103", fake=FakeTransport(answers))
        self.assertEqual(code, 1)
        self.assertIn("refusing to read all of it", err)
        self.assertEqual(len(fake.calls), 1)

    def stdout_run(self, lines, *argv):
        answers = {**ANSWERS, f"{P}/jobs/103/stdout/": stdout_of(lines)}
        return self.cli("job-stdout", "103", *argv, fake=FakeTransport(answers))

    def test_job_stdout_a_private_key_that_starts_above_the_window_is_masked(self):
        lines = list(OUTPUT)
        lines[200] = PEM_BEGIN
        for i in range(201, 247):
            lines[i] = "".join(
                ["MIIE", f"{i:03d}", "abcdefghijklmnopqrstuvwxyz0123456789"]
            )
        lines[247] = PEM_END
        _, out, _, fake = self.stdout_run(lines, "--lines", "5")
        self.assertNotIn("MIIE", out)
        self.assertNotIn("PRIVATE KEY", out)
        self.assertIn("[redacted private key]", out)
        self.assertEqual(fake.request(1)[2][1], ("start_line", "145"))

    def test_job_stdout_a_private_key_that_starts_far_above_the_window_is_masked_too(
        self,
    ):
        lines = list(OUTPUT)
        lines[10] = PEM_BEGIN
        for i in range(11, 247):
            lines[i] = "".join(
                ["MIIE", f"{i:03d}", "abcdefghijklmnopqrstuvwxyz0123456789"]
            )
        lines[247] = PEM_END
        _, out, _, _ = self.stdout_run(lines, "--lines", "5")
        self.assertNotIn("MIIE", out)
        self.assertIn("[redacted private key]", out)

    def test_job_stdout_the_tail_keeps_physical_lines_when_a_key_ends_inside_it(self):
        lines = list(OUTPUT)
        lines[230] = PEM_BEGIN
        for i in range(231, 247):
            lines[i] = "MIIE" + f"{i:03d}" + "abcdefghijklmnopqrstuvwxyz0123456789"
        lines[247] = PEM_END  # lines 231 to 248 of 250 are the key
        _, out, _, _ = self.stdout_run(lines, "--lines", "5")
        shown = out.splitlines()
        self.assertEqual(len(shown), 5)
        self.assertEqual(shown[:3], ["[redacted private key]"] * 3)
        self.assertIn("[redacted]", shown[3])
        self.assertEqual(shown[4], "line 250")
        self.assertNotIn("line 229", out)
        self.assertNotIn("line 230", out)

    def test_job_stdout_the_tail_keeps_physical_lines_when_a_vault_block_starts_above_it(
        self,
    ):
        lines = list(OUTPUT)
        lines[0] = "x"
        lines[244] = (
            "$ANSIBLE" + "_VAULT;1.1;AES256"
        )  # lines 245 to 247 of 250 are the vault block
        for i in (245, 246):
            lines[i] = "6162636465666768696a6b6c6d6e6f70"
        _, out, _, _ = self.stdout_run(lines, "--lines", "5")
        shown = out.splitlines()
        self.assertEqual(len(shown), 5)
        self.assertEqual(
            shown[:2], ["[redacted vault]"] * 2
        )  # the last two of its three lines
        self.assertEqual(shown[2], "line 248")
        self.assertEqual(shown[4], "line 250")

    def test_scrub_with_lines_keeps_the_number_of_lines_and_without_it_does_not(self):
        body = "MIIE" + "x" * 30
        for text in (
            f"a\n{PEM_BEGIN}\n{body}\n{body}\n{PEM_END}\nz",
            f"a\n{VAULT}\nz",
            f"a\n{WORD}: |\n  one\n  two\n  three\nz",
            f'a\n{WORD}="first\nsecond\nthird" tail\nz',
        ):
            kept = ar.scrub(text, lines=True)
            self.assertEqual(kept.count("\n"), text.count("\n"), kept)
            self.assertTrue(kept.startswith("a\n") and kept.endswith("\nz"), kept)
            self.assertNotIn("MIIE", kept)
            self.assertLess(ar.scrub(text).count("\n"), text.count("\n"))
        self.assertEqual(
            ar.scrub(f"{body}\n{body}\n{PEM_END}\nafter", window=True, lines=True),
            "[redacted private key]\n[redacted private key]\n[redacted private key]\nafter",
        )

    def test_job_stdout_a_vault_block_cut_by_the_window_is_masked(self):
        lines = list(OUTPUT)
        lines[0] = "x"
        for i in range(120, 250):
            lines[i] = "6162636465666768696a6b6c6d6e6f70"
        lines[119] = "$ANSIBLE" + "_VAULT;1.1;AES256"
        code, out, err, _ = self.stdout_run(lines, "--lines", "5")
        self.assertEqual(code, 0, err)
        self.assertNotIn("6162636465666768696a", out)
        self.assertIn("[redacted", out)

    def test_job_stdout_a_running_jobs_key_with_no_end_yet_is_masked(self):
        lines = list(OUTPUT)
        lines[60] = PEM_BEGIN
        for i in range(61, 250):
            lines[i] = "".join(
                ["MIIE", f"{i:03d}", "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGH"]
            )
        code, out, err, _ = self.stdout_run(lines, "--lines", "5")
        self.assertEqual(code, 0, err)
        self.assertNotIn("MIIE", out)
        self.assertIn("[redacted key material]", out)

    def test_job_stdout_that_is_too_large_to_show_points_to_the_events(self):
        refused = {"range": {"start": 0, "end": 1, "absolute_end": 1},
                   "content": "Standard Output too large to display (9000000 bytes), only download supported for sizes over 1048576 bytes."}  # fmt: skip
        answers = {**ANSWERS, f"{P}/jobs/103/stdout/": refused}
        code, out, err, fake = self.cli(
            "job-stdout", "103", fake=FakeTransport(answers)
        )
        self.assertEqual(code, 1)
        self.assertIn("refuses to show the console output", err)
        self.assertIn("job-events 103", err)
        self.assertEqual((out, len(fake.calls)), ("", 1))

    def test_job_stdout_one_line_that_says_too_large_is_not_the_refusal(self):
        code, out, err, fake = self.stdout_run(["error: Argument list too large"])
        self.assertEqual(
            (code, out.strip(), len(fake.calls)),
            (0, "error: Argument list too large", 1),
        )
        self.assertNotIn("refuses", err)

    def test_job_stdout_empty_json_follows_the_flag(self):
        _, out, _, _ = self.stdout_run([], "--head", "--json")
        self.assertEqual(json.loads(out)["position"], "start")

    def test_job_stdout_of_a_job_with_no_output_or_one_line(self):
        code, out, err, _ = self.stdout_run([])
        self.assertEqual((code, out), (0, ""))
        self.assertIn("no console output", err)
        code, out, _, fake = self.stdout_run(["only line"])
        self.assertEqual((code, out.strip(), len(fake.calls)), (0, "only line", 1))

    def test_job_stdout_long_lines_are_cut_with_a_mark(self):
        code, out, err, _ = self.stdout_run(["x" * 900] * 3, "--lines", "2")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(out.splitlines()), 2)
        for line in out.splitlines():
            self.assertEqual(len(line), 500)
            self.assertTrue(line.endswith("…"))

    def test_job_stdout_json_has_the_window(self):
        _, out, _, _ = self.cli("--json", "job-stdout", "103", "--lines", "3")
        data = json.loads(out)
        self.assertEqual(
            (data["total_lines"], data["position"], len(data["lines"])), (250, "end", 3)
        )

    def test_workflow_job(self):
        _, out, _, fake = self.cli("workflow-job", "300")
        self.assertEqual(
            [c[0].split("?")[0].split(HOST)[1] for c in fake.calls],
            [f"{P}/workflow_jobs/300/", f"{P}/workflow_jobs/300/workflow_nodes/"],
        )
        self.assertIn("Weekly update", out)
        self.assertIn("Update", out)
        self.assertIn("1m15s", out)
        self.assertIn("not run", out)

    def test_host_exact_name_then_its_results(self):
        _, out, err, fake = self.cli("host", "xf00id1-ws2.nsls2.bnl.local")
        self.assertEqual(
            fake.request(0)[2],
            [
                ("name", "xf00id1-ws2.nsls2.bnl.local"),
                ("order_by", "id"),
                ("page_size", "5"),
            ],
        )
        self.assertEqual(fake.request(1)[1:], (f"{P}/hosts/42/job_host_summaries/", [("order_by", "-id"), ("page_size", "10")]))  # fmt: skip
        self.assertIn("inventory NSLS2 hosts", out)
        self.assertIn("FAILED", out)
        self.assertIn(
            "2026-11-14 10:03:20 EST", out
        )  # the time the result was recorded, as the summary has no finish time
        self.assertNotIn(VALUE, out)
        self.assertIn("11 more not shown", err)

    def test_host_json_has_no_variables(self):
        _, out, _, _ = self.cli("--json", "host", "xf00id1-ws2.nsls2.bnl.local")
        self.assertNotIn("variables", out)
        self.assertNotIn(VALUE, out)

    def test_a_host_name_in_several_inventories_is_said(self):
        two = [
            {**HOSTS[0], "id": 42},
            {
                **HOSTS[0],
                "id": 43,
                "summary_fields": {"inventory": {"id": 3, "name": "Other"}},
            },
        ]
        answers = {
            **ANSWERS,
            f"{P}/hosts/": lambda params: listing(
                two if dict(params).get("name") else []
            ),
        }
        _, out, err, fake = self.cli(
            "--json", "host", "xf00id1-ws2.nsls2.bnl.local", fake=FakeTransport(answers)
        )
        self.assertIn("2 hosts are named", err)
        self.assertIn("NSLS2 hosts, Other", err)
        self.assertEqual([m["id"] for m in json.loads(out)["matches"]], [42, 43])
        self.assertEqual(fake.request(1)[1], f"{P}/hosts/42/job_host_summaries/")

    def test_host_not_found_searches_for_similar_names(self):
        code, out, _, fake = self.cli("host", "nosuchhost")
        self.assertEqual(code, 0)
        self.assertEqual(
            fake.request(1)[2],
            [
                ("name__icontains", "nosuchhost"),
                ("order_by", "name"),
                ("page_size", "10"),
            ],
        )
        self.assertIn("No host named nosuchhost", out)

    def test_templates_and_template(self):
        _, out, _, fake = self.cli("templates", "--search", "base")
        self.assertEqual(
            fake.request()[1:],
            (
                f"{P}/job_templates/",
                [
                    ("order_by", "name"),
                    ("name__icontains", "base"),
                    ("page_size", "25"),
                ],
            ),
        )
        self.assertIn("Baseline", out)
        _, _, _, fake = self.cli("templates", "--workflows")
        self.assertEqual(fake.request()[1], f"{P}/workflow_job_templates/")
        _, out, _, fake = self.cli("template", "17")
        self.assertEqual(fake.request()[1], f"{P}/job_templates/17/")
        self.assertIn("credentials (names only): machine-root", out)
        self.assertNotIn(VALUE, out)
        _, _, _, fake = self.cli("template", "17", "--workflow")
        self.assertEqual(fake.request()[1], f"{P}/workflow_job_templates/17/")

    def test_template_json_has_no_extra_vars(self):
        _, out, _, _ = self.cli("--json", "template", "17")
        self.assertNotIn("extra_vars", out)
        self.assertNotIn(VALUE, out)

    def test_schedules(self):
        _, out, _, fake = self.cli("schedules")
        self.assertEqual(
            fake.request()[2],
            [("order_by", "next_run"), ("enabled", "true"), ("page_size", "25")],
        )
        self.assertIn("nightly", out)
        self.assertIn("RRULE:FREQ=DAILY", out)
        self.assertNotIn(VALUE, out)
        _, _, _, fake = self.cli("schedules", "--all")
        self.assertNotIn(("enabled", "true"), fake.request()[2])

    def test_projects_drop_credentials_from_the_url(self):
        _, out, _, fake = self.cli("projects")
        self.assertEqual(fake.request()[1], f"{P}/projects/")
        self.assertIn("ansible", out)
        self.assertNotIn(VALUE, out)
        _, out, _, _ = self.cli("--json", "projects")
        self.assertEqual(
            json.loads(out)[0]["scm_url"], "https://github.example/NSLS2/ansible.git"
        )

    def test_project_updates(self):
        _, out, _, fake = self.cli("project-updates", "--project", "5", "--failed")
        self.assertEqual(
            fake.request()[1:],
            (
                f"{P}/project_updates/",
                [
                    ("order_by", "-id"),
                    ("project", "5"),
                    ("status__in", "failed,error"),
                    ("page_size", "10"),
                ],
            ),
        )
        self.assertIn("git fetch failed", out)

    def test_instances_says_so_when_the_role_lists_none(self):
        answers = {**ANSWERS, f"{P}/instances/": listing([])}
        code, out, err, _ = self.cli("instances", fake=FakeTransport(answers))
        self.assertEqual(code, 0, err)
        self.assertIn("0 nodes", out)
        self.assertIn("`status` lists the nodes", err)

    def test_inventory_sources_and_instances_and_status(self):
        _, out, _, fake = self.cli("inventory-sources")
        self.assertEqual(fake.request()[1], f"{P}/inventory_sources/")
        self.assertIn("Foreman", out)
        _, out, _, fake = self.cli("instances")
        self.assertEqual(fake.request()[1], f"{P}/instances/")
        self.assertIn("97.0% free", out)
        _, out, _, fake = self.cli("status")
        self.assertEqual(fake.request()[1], f"{P}/ping/")
        self.assertIn("AAP controller 4.7.8", out)
        self.assertIn("heartbeat 30s ago", out)

    def test_more_not_shown_is_said(self):
        answers = {**ANSWERS, f"{P}/jobs/": listing(JOBS, 500)}
        _, _, err, _ = self.cli("jobs", fake=FakeTransport(answers))
        self.assertIn("497 more not shown", err)


class Safety(Base):
    COMMANDS = (
        ("status",), ("jobs",), ("job", "103"), ("job-events", "103"), ("job-hosts", "103"), ("job-hosts", "103", "--all"), ("job-stdout", "103"),
        ("workflow-job", "300"), ("host", "xf00id1-ws2.nsls2.bnl.local"), ("templates",), ("template", "17"),
        ("schedules",), ("projects",), ("project-updates",), ("inventory-sources",), ("instances",),
    )  # fmt: skip

    def test_every_request_is_a_get_to_the_one_host_with_the_token_and_on_the_list(
        self,
    ):
        for command in self.COMMANDS:
            code, _, err, fake = self.cli(*command)
            self.assertEqual(code, 0, f"{command}: {err}")
            self.assertTrue(fake.calls, command)
            for url, headers in fake.calls:
                parts = urllib.parse.urlsplit(url)
                self.assertEqual((parts.scheme, parts.netloc), ("https", HOST), command)
                self.assertTrue(
                    any(p.fullmatch(parts.path) for p in ar.ALLOWED),
                    (command, parts.path),
                )
                self.assertEqual(headers["Authorization"], f"Bearer {self.token}")
                self.assertEqual(headers["Accept"], "application/json")

    def test_the_allow_list_refuses_what_it_must(self):
        refused = REFUSED
        for path in refused:
            self.assertFalse(any(p.fullmatch(path) for p in ar.ALLOWED), path)

    def test_the_path_list_in_api_md_is_the_allow_list(self):
        text = (_SKILL / "references" / "api.md").read_text()
        block = re.search(r"```text\n(.*?)```", text, re.DOTALL).group(1)
        listed = [
            re.compile(line) for line in block.splitlines() if line.startswith("^")
        ]
        self.assertEqual(len(listed), 10)

        def expand(pattern):
            """Every path a documented pattern can match: each alternative of a group, an ID as 42."""
            group = re.search(r"\(([^()]*)\)", pattern)
            if not group:
                return [pattern]
            return [path for choice in group.group(1).split("|") for path in expand(pattern[: group.start()] + choice + pattern[group.end():])]  # fmt: skip

        documented = [
            path
            for line in block.splitlines()
            if line.startswith("^")
            for path in expand(line[1:-1].replace("[0-9]{1,10}", "42"))
        ]
        self.assertGreater(len(documented), 15)
        asked = set()
        for command in self.COMMANDS:
            _, _, _, fake = self.cli(*command)
            asked.update(urllib.parse.urlsplit(url).path for url, _ in fake.calls)
        for path in sorted(
            asked
            | set(REFUSED)
            | set(documented)
            | {f"{P}/inventories/", f"{P}/credentials/", f"{P}/teams/"}
        ):
            self.assertEqual(
                any(p.fullmatch(path) for p in ar.ALLOWED),
                any(p.search(path) for p in listed),
                path,
            )
        for (
            path
        ) in documented:  # nothing the documented list allows is outside the allow list
            self.assertTrue(any(p.fullmatch(path) for p in ar.ALLOWED), path)
        for p in (
            ar.ALLOWED
        ):  # every allowed pattern is reachable through the documented list
            sample = p.pattern.replace(ar.ID, "42")
            self.assertTrue(any(q.search(sample) for q in listed), p.pattern)

    def test_nothing_in_the_output_bypasses_masking(self):
        ping = {
            "ha": True, "version": f"4.7 {WORD}={VALUE}", "active_node": f"node {WORD}={VALUE}",
            "instances": [{"node": f"a {WORD}={VALUE}", "node_type": "control", "capacity": 1, "version": "x",
                           "heartbeat": "2026-11-14T17:04:30Z"}],
            "instance_groups": [{"name": "default", "capacity": 1, "instances": [f"i {WORD}={VALUE}"]}],
        }  # fmt: skip
        answers = {**ANSWERS, f"{P}/ping/": ping}
        for flag in ((), ("--json",)):
            _, out, _, _ = self.cli(*flag, "status", fake=FakeTransport(answers))
            self.assertNotIn(VALUE, out, flag)
            self.assertIn("[redacted]", out, flag)

    def test_a_path_off_the_list_stops_before_any_request(self):
        fake = FakeTransport()
        client = ar.make_client(self.site_file, fake, FakeClock())
        with self.assertRaises(ar.lib.Exit) as ctx:
            client.get(f"{P}/credentials/", [])
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(fake.calls, [])

    def test_the_script_has_no_code_for_a_write(self):
        text = (_SKILL / "scripts" / "ansible_read.py").read_text()
        for needle in (
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
            "urlopen",
            "import requests",
            "import subprocess",
            "http.client",
            "os.system",
            "method=",
        ):
            self.assertFalse(needle in text, needle)


class Masking(Base):
    def test_scrub_cases(self):
        cases = {
            f"{WORD}={VALUE}": f"{WORD}=[redacted]",
            f"{WORD}: {VALUE}": f"{WORD}: [redacted]",
            f'"{WORD}": "{VALUE}"': f'"{WORD}": "[redacted]"',
            f"db_{WORD}={VALUE}": f"db_{WORD}=[redacted]",
            f"api_key={VALUE}": "api_key=[redacted]",
            f"Authorization: Bearer {VALUE}{VALUE2}": "Authorization: [redacted]",
            f"curl -H 'Bearer {VALUE}{VALUE2}'": "curl -H 'Bearer [redacted]'",
            f"fetch https://user:{VALUE}@git.example/x.git": "fetch https://[redacted]@git.example/x.git",
            f"token {JWT} end": "token [redacted token] end",
            f"before\n{PEM}\nafter": "before\n[redacted private key]\nafter",
            f"x {VAULT}": "x [redacted vault]",
            "\x1b[1;31mred\x1b[0m": "red",
        }
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            self.assertNotIn(VALUE, got)

    def test_scrub_quoted_values_are_masked_to_the_closing_quote(self):
        cases = {
            f'{WORD}="alpha beta"': f'{WORD}="[redacted]"',
            f"{WORD}='two words; and, more' next": f"{WORD}='[redacted]' next",
            f"{WORD}={VALUE};{VALUE2}]x rest": f"{WORD}=[redacted] rest",
            "{\\\"" + WORD + "\\\": \\\"alpha beta\\\"}": "{\\\"" + WORD + "\\\": \\\"[redacted]\\\"}",
            f'{WORD}="never closed {VALUE}\nnext line': f'{WORD}="[redacted]\nnext line',
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            self.assertNotIn(VALUE, got)

    def test_scrub_names_that_end_in_a_secret_word_or_carry_a_suffix(self):
        for name in (
            "AWS_SECRET_ACCESS_KEY",
            "SECRET_KEY",
            "DB_PWD",
            f"{WORD}_confirm",
            "client_secret",
            "x-api-key",
        ):
            got = ar.scrub(f"{name}={VALUE}")
            self.assertEqual(got, f"{name}=[redacted]", name)

    def test_scrub_command_line_secrets_and_a_token_as_the_url_user(self):
        user = "tk" + "AbCd1234" * 3
        cases = {
            f"run --{WORD} {VALUE} --other": f"run --{WORD} [redacted] --other",
            f"sshpass -p {VALUE} ssh host": "sshpass -p [redacted] ssh host",
            f"curl -s {CURL_U} admin:{VALUE} https://x": f"curl -s {CURL_U} [redacted] https://x",
            f"git clone https://{user}@host/x.git": "git clone https://[redacted]@host/x.git",
        }
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            self.assertNotIn(VALUE, got)
            self.assertNotIn(user, got)
        self.assertEqual(
            ar.scrub("clone ssh://git@github.com/x"), "clone ssh://git@github.com/x"
        )
        self.assertEqual(
            ar.scrub("run --password-file /etc/x"), "run --password-file /etc/x"
        )

    def test_scrub_a_window_that_starts_inside_a_block(self):
        body = "MIIE" + "x" * 30
        self.assertEqual(
            ar.scrub(f"{body}\n{body}\n{PEM_END}\nafter", window=True),
            "[redacted private key]\nafter",
        )
        self.assertEqual(
            ar.scrub(f"{PEM_BEGIN}\n{body}\n{PEM_END}\nafter", window=True),
            "[redacted private key]\nafter",
        )
        hexes = "6162" * 10
        self.assertEqual(
            ar.scrub(f"{hexes}\n{hexes}\nnormal", window=True),
            "[redacted vault]\nnormal",
        )
        self.assertEqual(
            ar.scrub(f"{hexes}\nnormal"), f"{hexes}\nnormal"
        )  # only a window start is treated so

    def test_scrub_escaped_quotes_inside_a_quoted_value(self):
        cases = {
            WORD + '="alpha\\"beta gamma" next': WORD + '="[redacted]" next',
            WORD + "='it\\'s secret' next": WORD + "='[redacted]' next",
            "{\\\"" + WORD + "\\\": \\\"alpha\\\\\\\"beta gamma\\\"}": "{\\\"" + WORD + "\\\": \\\"[redacted]\\\"}",
            WORD + '="a\\\\" rest': WORD + '="[redacted]" rest',  # an escaped backslash, then the real closing quote
            WORD + '="never closed ' + VALUE + '\nnext line': WORD + '="[redacted]\nnext line',
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            self.assertNotIn("beta", got)
            self.assertNotIn(VALUE, got)

    def test_scrub_quoted_command_line_arguments(self):
        cases = {
            f'run --{WORD} "alpha beta" --x': f"run --{WORD} [redacted] --x",
            f"run --{WORD} 'alpha beta' --x": f"run --{WORD} [redacted] --x",
            "sshpass -p 'alpha beta' ssh host": "sshpass -p [redacted] ssh host",
            'sshpass -p "alpha \\"beta\\" gamma" ssh host': "sshpass -p [redacted] ssh host",
            f"curl {CURL_U} 'user:alpha beta' https://x": f"curl {CURL_U} [redacted] https://x",
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            self.assertNotIn("beta", got)

    def test_scrub_a_shell_escaped_argument_in_one_piece(self):
        escaped = "'alpha'\"'\"'beta gamma'"  # 'alpha'"'"'beta gamma' is alpha'beta gamma to a shell
        cases = {
            f"run --{WORD} {escaped} --x": f"run --{WORD} [redacted] --x",
            f"sshpass -p {escaped} ssh host": "sshpass -p [redacted] ssh host",
            f"curl {CURL_U} {escaped} https://x": f"curl {CURL_U} [redacted] https://x",
            f"mysql -u root -p{escaped} db": "mysql -u root -p[redacted] db",
            f"login -p {escaped} user": "login -p [redacted] user",
            f"run --{WORD} pre{escaped}post --x": f"run --{WORD} [redacted] --x",
            f"run --{WORD} 'never closed --x": f"run --{WORD} [redacted]",
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            for leak in ("alpha", "beta", "gamma", "post"):
                self.assertNotIn(leak, got, text)

    def test_scrub_a_shell_joined_value_after_an_assignment(self):
        escaped = "'alpha'\"'\"'beta gamma'"  # 'alpha'"'"'beta gamma' is alpha'beta gamma to a shell
        cases = {
            f"PG{WORD.upper()}={escaped} psql": f"PG{WORD.upper()}='[redacted]'[redacted] psql",
            f"{WORD}={escaped} next": f"{WORD}='[redacted]'[redacted] next",
            f"--{WORD}={escaped} --x": f"--{WORD}='[redacted]'[redacted] --x",
            f"{WORD}: {escaped} x": f"{WORD}: '[redacted]'[redacted] x",
            f"{WORD}=\"alpha\"'beta gamma' next": f"{WORD}=\"[redacted]\"[redacted] next",
            f"{WORD}=\"alpha beta\"'gamma delta' x": f"{WORD}=\"[redacted]\"[redacted] x",
            f'{WORD}=pre"alpha beta"post tail': f"{WORD}=[redacted] tail",
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            for leak in ("alpha", "beta", "gamma", "delta", "post"):
                self.assertNotIn(leak, got, text)

    def test_scrub_a_shell_joined_value_inside_a_list_element_is_masked_to_the_end(
        self,
    ):
        escaped = "'alpha'\"'\"'beta gamma'"
        for shape in (
            {"cmd": ["app", f"--{WORD}={escaped}", "x"]},
            {"cmd": f"app --{WORD}={escaped} x"},
        ):
            for text in (
                json.dumps(shape),
                repr(shape),
            ):  # the quotes inside are escaped, as a serializer writes them
                got = ar.scrub(text)
                for leak in ("alpha", "beta", "gamma"):
                    self.assertNotIn(leak, got, text)

    def test_scrub_a_value_stops_at_the_end_of_the_string_that_holds_it(self):
        cases = {
            f'{{"msg": "run {WORD}=abc", "token": "alpha beta"}}': f'{{"msg": "run {WORD}=[redacted]", "token": "[redacted]"}}',
            f"{{'msg': 'run {WORD}=abc', 'token': 'alpha beta'}}": f"{{'msg': 'run {WORD}=[redacted]', 'token': '[redacted]'}}",
            f'{{"msg": "run --{WORD} abc", "token": "alpha beta"}}': f'{{"msg": "run --{WORD} [redacted]", "token": "[redacted]"}}',
            '{"msg": "sshpass -p abc ssh", "token": "alpha beta"}': '{"msg": "sshpass -p [redacted] ssh", "token": "[redacted]"}',
            f'{{"msg": "PG{WORD.upper()}=\'a\'x", "token": "alpha beta"}}': f'{{"msg": "PG{WORD.upper()}=\'[redacted]\'[redacted]", "token": "[redacted]"}}',
            f'{{"msg": "run {WORD}=pre\\"alpha beta\\"post"}}': f'{{"msg": "run {WORD}=[redacted]"}}',
            f'"run {WORD}=abc" and more text': f'"run {WORD}=[redacted]" and more text',
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            self.assertEqual(
                ar.scrub(got), want, text
            )  # a second scrub changes nothing and shows nothing more
            for leak in ("alpha", "beta", "abc", "post"):
                self.assertNotIn(leak, got, text)

    def test_scrub_a_shell_word_that_goes_on_after_a_closing_quote_is_masked_whole(
        self,
    ):
        cases = {
            f'echo "--{WORD} alpha"beta': f'echo "--{WORD} [redacted]"[redacted]',
            f"env \"PG{WORD.upper()}=alpha\"'beta gamma' psql": f'env "PG{WORD.upper()}=[redacted]"[redacted] psql',
            "bash -c \"sshpass -p alpha\"'beta ssh host'": 'bash -c "sshpass -p [redacted]"[redacted]',
            f"echo \"x {WORD}='a b'\"c tail": f"echo \"x {WORD}='[redacted]'\"[redacted] tail",
            f'run "--{WORD} alpha"beta "other thing" tail': f'run "--{WORD} [redacted]"[redacted] "other thing" tail',
            f'env "PG{WORD.upper()}=alpha",beta psql': f'env "PG{WORD.upper()}=[redacted]"[redacted] psql',
            f'echo "--{WORD} alpha":beta': f'echo "--{WORD} [redacted]"[redacted]',
            f'echo "--{WORD} alpha"[redacted]beta': f'echo "--{WORD} [redacted]"[redacted]',
            f'env "PG{WORD.upper()}=alpha"[redacted]beta psql': f'env "PG{WORD.upper()}=[redacted]"[redacted] psql',
            'bash -c "sshpass -p alpha"[redacted]beta ssh': 'bash -c "sshpass -p [redacted]"[redacted] ssh',
            f'echo "--{WORD} [redacted]"[redacted]beta': f'echo "--{WORD} [redacted]"[redacted]',
            f'env "PG{WORD.upper()}=[redacted]"beta psql': f'env "PG{WORD.upper()}=[redacted]"[redacted] psql',
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            self.assertEqual(ar.scrub(got), want, text)
            for leak in ("alpha", "beta", "gamma"):
                self.assertNotIn(leak, got, text)

    def test_scrub_shell_text_ends_at_white_space_or_a_shell_operator_after_the_quote(
        self,
    ):
        for after in (" tail", "; tail", "| tail", ") tail", "> tail", ""):
            text = f'run "--{WORD} alpha"{after}'
            got = ar.scrub(text)
            self.assertEqual(got, f'run "--{WORD} [redacted]"{after}', text)

    def test_scrub_a_long_value_still_stops_at_the_end_of_its_string(self):
        for text in (
            json.dumps({"msg": f"run {WORD}=" + "x" * 1001, "token": "alpha beta"}),
            json.dumps({"msg": f"run --{WORD} " + "x" * 1001, "token": "alpha beta"}),
            json.dumps(
                {"msg": f"run --{WORD} " + "x" * 5000 + " more", "token": "alpha beta"}
            ),
            repr({"msg": f"run {WORD}=" + "x" * 2500, "token": "alpha beta"}),
        ):
            got = ar.scrub(text)
            self.assertEqual(ar.scrub(got), got)
            self.assertNotIn("x" * 20, got)
            self.assertNotIn("beta", got)
            self.assertIn(
                '"[redacted]"}' if text.startswith('{"') else "'[redacted]'}", got
            )

    def test_scrub_a_serialized_string_ends_at_its_closing_quote_after_a_delimiter(
        self,
    ):
        for delimiter in (",", ":", "}", "]", ")", ";", " "):
            text = f'{{"msg": "run {WORD}=abc"{delimiter}"token": "alpha beta"}}'
            got = ar.scrub(text)
            self.assertIn(f'run {WORD}=[redacted]"', got, text)
            for leak in ("abc", "alpha", "beta"):
                self.assertNotIn(leak, got, text)

    def test_scrub_a_quote_that_is_not_the_start_of_a_string_does_not_cut_a_value(
        self,
    ):
        for text in (
            f"don't {WORD}=a'b c' it's",
            f"it's {WORD}=a'b c' don't",
        ):
            got = ar.scrub(text)
            self.assertEqual(got, text.replace(f"{WORD}=a'b c'", f"{WORD}=[redacted]"))
            self.assertNotIn("b c", got)

    def test_scrub_a_value_keeps_the_text_after_it(self):
        self.assertEqual(ar.scrub(f"{WORD}=abc next"), f"{WORD}=[redacted] next")
        self.assertEqual(
            ar.scrub(f'{{"a": "{WORD}=abc", "b": "c d"}}'),
            f'{{"a": "{WORD}=[redacted]", "b": "c d"}}',
        )

    def test_scrub_an_argument_list_with_the_path_of_the_command(self):
        cases = {
            '{"cmd": ["/usr/bin/sshpass", "-p", "alpha beta", "ssh"]}': '{"cmd": ["/usr/bin/sshpass", "-p", "[redacted]", "ssh"]}',
            '{"cmd": ["/usr/bin/curl", "' + CURL_U + '", "user:alpha beta", "https://x"]}': '{"cmd": ["/usr/bin/curl", "' + CURL_U + '", "[redacted]", "https://x"]}',
            '{"cmd": ["/usr/bin/mysql", "-u", "root", "-pS3 cr3t", "db"]}': '{"cmd": ["/usr/bin/mysql", "-u", "root", "-p[redacted]", "db"]}',
            '{"cmd": ["/bin/login", "-p", "alpha beta", "user"]}': '{"cmd": ["/bin/login", "-p", "[redacted]", "user"]}',
            '{"cmd": ["./sshpass", "-p", "alpha beta", "ssh"]}': '{"cmd": ["./sshpass", "-p", "[redacted]", "ssh"]}',
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            for leak in ("beta", "cr3t"):
                self.assertNotIn(leak, got, text)

    def test_scrub_names_with_the_secret_word_inside_them(self):
        for name in (
            "PGPASSWORD",
            "SSHPASS",
            "userPassword",
            "MYSQL_PWD",
            "dbpassword",
            "AdminToken",
            "xapikey",
        ):
            got = ar.scrub(f"{name}={VALUE} psql")
            self.assertEqual(got, f"{name}=[redacted] psql", name)
        self.assertEqual(ar.scrub("the passenger: Alice"), "the passenger: Alice")

    def test_scrub_the_user_part_of_a_web_url_however_short_or_encoded(self):
        for user in ("short", "abcdefghijklmnopqrst%2Buvw", f"user:{VALUE}", VALUE):
            got = ar.scrub(f"git clone https://{user}@host/x")
            self.assertEqual(got, "git clone https://[redacted]@host/x", user)
        self.assertEqual(
            ar.scrub("clone ssh://git@github.com/x"), "clone ssh://git@github.com/x"
        )

    def test_scrub_a_window_that_starts_inside_a_key_with_no_end_in_sight(self):
        body = "".join(["MIIE", "x" * 60])
        text = "\n".join([body] * 12 + ["next line"])
        self.assertEqual(
            ar.scrub(text, window=True), "[redacted key material]\nnext line"
        )
        self.assertEqual(
            ar.scrub("\n".join(["MIIE" + "x" * 60] * 2 + ["next"]), window=True).count(
                "MIIE"
            ),
            2,
        )  # two lines: left alone

    def test_scrub_a_command_printed_as_a_list(self):
        cases = {
            '{"cmd": ["app", "--' + WORD + '", "S3cr3t"]}': "S3cr3t",
            '{"cmd": ["sshpass", "-p", "S3cr3t", "ssh"]}': "S3cr3t",
            '{"cmd": ["curl", "' + CURL_U + '", "admin:S3cr3t", "https://x"]}': "S3cr3t",
            "{'cmd': ['mysql', '-u', 'root', '-pS3cr3t']}": "S3cr3t",
        }  # fmt: skip
        for text, secret in cases.items():
            got = ar.scrub(text)
            self.assertNotIn(secret, got, text)
            self.assertIn("[redacted]", got, text)
        self.assertEqual(
            ar.scrub('{"cmd": ["ls", "-l", "/tmp"]}'), '{"cmd": ["ls", "-l", "/tmp"]}'
        )

    def test_scrub_a_secret_with_spaces_in_a_command_printed_as_a_list(self):
        cases = {
            '{"cmd": ["app", "--' + WORD + '", "alpha beta"]}': '{"cmd": ["app", "--' + WORD + '", "[redacted]"]}',
            "{'cmd': ['app', '--" + WORD + "', 'alpha beta']}": "{'cmd': ['app', '--" + WORD + "', \"[redacted]\"]}",
            '{"cmd": ["sshpass", "-p", "alpha beta", "ssh"]}': '{"cmd": ["sshpass", "-p", "[redacted]", "ssh"]}',
            '{"cmd": ["curl", "' + CURL_U + '", "user:alpha beta", "https://x"]}': '{"cmd": ["curl", "' + CURL_U + '", "[redacted]", "https://x"]}',
            '{"cmd": ["mysql", "-u", "root", "-pS3 cr3t", "db"]}': '{"cmd": ["mysql", "-u", "root", "-p[redacted]", "db"]}',
            '{"cmd": ["podman", "login", "-u", "u", "-p", "alpha beta", "quay.io"]}': '{"cmd": ["podman", "login", "-u", "u", "-p", "[redacted]", "quay.io"]}',
            '{"cmd": ["app", "--db-' + WORD + '", "a \\"b\\" c", "--x"]}': '{"cmd": ["app", "--db-' + WORD + '", "[redacted]", "--x"]}',
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            for leak in ("beta", "cr3t", " c"):
                self.assertNotIn(leak, got.replace("--x", ""), text)

    def test_scrub_an_assignment_with_spaces_in_a_quoted_list_element(self):
        cases = {
            '{"cmd": ["app", "--' + WORD + '=alpha beta", "--x"]}': '{"cmd": ["app", "--' + WORD + '=[redacted]", "--x"]}',
            '{"cmd": ["app", "' + WORD + '=alpha beta", "--x"]}': '{"cmd": ["app", "' + WORD + '=[redacted]", "--x"]}',
            "{'cmd': ['app', '--" + WORD + "=alpha beta', '--x']}": "{'cmd': ['app', '--" + WORD + "=[redacted]', '--x']}",
            '{"cmd": ["env", "PG' + WORD.upper() + '=alpha beta", "psql"]}': '{"cmd": ["env", "PG' + WORD.upper() + '=[redacted]", "psql"]}',
            '{"cmd": ["app", "--db-' + WORD + '=a b c", "x"]}': '{"cmd": ["app", "--db-' + WORD + '=[redacted]", "x"]}',
            '["app", "token: alpha beta", "x"]': '["app", "token: [redacted]", "x"]',
            '{"cmd": ["app", "' + WORD + '=single", "x"]}': '{"cmd": ["app", "' + WORD + '=[redacted]", "x"]}',
        }  # fmt: skip
        for text, want in cases.items():
            got = ar.scrub(text)
            self.assertEqual(got, want, text)
            self.assertNotIn("beta", got)

    def test_scrub_an_assignment_in_a_shell_line_ends_at_the_white_space(self):
        self.assertEqual(
            ar.scrub(f"app --{WORD}=alpha beta"), f"app --{WORD}=[redacted] beta"
        )
        self.assertEqual(
            ar.scrub(f'say "the {WORD}=alpha beta" now'),
            f'say "the {WORD}=[redacted] beta" now',
        )

    def test_scrub_leaves_an_ordinary_command_list_alone(self):
        for text in (
            '{"cmd": ["ls", "-l", "/tmp"]}',
            '{"cmd": ["ssh", "-p", "22", "host"]}',
            '{"cmd": ["mkdir", "-p", "/x y"]}',
        ):
            self.assertEqual(ar.scrub(text), text)

    def test_scrub_authorization_and_cookie_headers_in_every_form(self):
        cases = {
            "{\\\"Authorization\\\": \\\"Basic YWxpY2U6Ym9i\\\"}": "{\\\"Authorization\\\": \\\"[redacted]\\\"}",
            "Cookie: sessionid=S3cr3t; csrftoken=Abc; theme=dark": "Cookie: [redacted]",
            "Set-Cookie: sessionid=S3cr3t; Path=/; HttpOnly": "Set-Cookie: [redacted]",
            '"cookies": {"sessionid": "S3cr3t"}': '"cookies": {"sessionid": "[redacted]"}',
            "Ocp-Apim-Subscription-Key: S3cr3t": "Ocp-Apim-Subscription-Key: [redacted]",
        }  # fmt: skip
        for text, want in cases.items():
            self.assertEqual(ar.scrub(text), want, text)

    def test_scrub_values_over_several_lines(self):
        self.assertEqual(
            ar.scrub(f"{WORD}: |\n  alpha\n  bravo\nnext: ok"),
            f"{WORD}: [redacted]\n    [redacted]\nnext: ok",
        )
        self.assertEqual(
            ar.scrub(f'{WORD}="alpha\nbravo" after'), f'{WORD}="[redacted]" after'
        )
        self.assertEqual(
            ar.scrub(f"{WORD}: >-\n  alpha bravo\n"),
            f"{WORD}: [redacted]\n    [redacted]\n",
        )

    def test_scrub_quoting_that_a_shell_joins_into_one_word(self):
        got = ar.scrub(f"{WORD}='alpha'\"'\"'bravo' after")
        self.assertNotIn("bravo", got)
        self.assertNotIn("alpha", got)
        self.assertTrue(got.endswith(" after"))
        self.assertEqual(
            ar.scrub(f'{{"{WORD}": "x", "other": 1}}'),
            f'{{"{WORD}": "[redacted]", "other": 1}}',
        )

    def test_scrub_other_separators_and_yaml_tags(self):
        cases = {
            f"'{WORD}' => 'S3cr3t'": f"'{WORD}' => '[redacted]'",
            f"{WORD} := S3cr3t": f"{WORD} := [redacted]",
            f"{WORD} == 'S3cr3t'": f"{WORD} == '[redacted]'",
            f'{WORD}: !unsafe "S3cr3t"': f'{WORD}: !unsafe "[redacted]"',
        }  # fmt: skip
        for text, want in cases.items():
            self.assertEqual(ar.scrub(text), want, text)

    def test_scrub_more_option_names_and_forms_and_leaves_ordinary_options(self):
        cases = {
            f"--db-{WORD} S3cr3t": f"--db-{WORD} [redacted]",
            "--client-secret S3cr3t": "--client-secret [redacted]",
            "redis://:S3cr3t@host:6379": "redis://:[redacted]@host:6379",
            "mysql -u root -pS3cr3t": "mysql -u root -p[redacted]",
            "mysql -u root -p'S3 cr3t' db": "mysql -u root -p[redacted] db",
            "podman login -u u -p S3cr3t quay.io": "podman login -u u -p [redacted] quay.io",
            "ldap_default_authtok = S3cr3t": "ldap_default_authtok = [redacted]",
        }  # fmt: skip
        for text, want in cases.items():
            self.assertEqual(ar.scrub(text), want, text)
        for plain in (
            "ssh -p 22 host",
            "mkdir -p /x/y",
            "ls -p",
            "mysql -u root db",
            "login: root",
        ):
            self.assertEqual(ar.scrub(plain), plain)

    def test_scrub_is_fast_on_what_the_panel_tried(self):
        import time

        texts = [
            WORD + '="' + "\\" * 40_000 + "x", "eyJaaaaaaaa-" * 40_000, ('["--' + WORD + '", "x"],') * 20_000,
            (WORD + ": |\n  x\n") * 20_000, (WORD + '="a\n') * 20_000, (WORD + "='a'b") * 30_000,
            ("Cookie: a=b; " * 30_000), ('["sshpass", ' * 30_000), ('["curl", "x", ' * 30_000), ('["--' + WORD + '", "x y"],') * 30_000, ("authorization" + "\\" * 10) * 5_000,
        ]  # fmt: skip
        for text in texts:
            started = time.monotonic()
            ar.scrub(text)
            ar.scrub(text, window=True)
            self.assertLess(time.monotonic() - started, 5, text[:30])

    def test_scrub_control_characters_are_removed(self):
        self.assertEqual(
            ar.scrub("a\x1b]0;title\x07b\x1b[2Jc\rd\x0ce\tf\ng"), "abcde\tf\ng"
        )

    def test_scrub_is_fast_on_long_lines(self):
        import time

        texts = [
            "a_" * 200_000, WORD * 50_000, ("x" * 30 + "_") * 50_000, "=" * 300_000, '"' * 200_000,
            (WORD + '="x" ') * 50_000, ("sshpass " * 100_000), ("curl " * 100_000), "-----BEGIN " + "x" * 200_000,
            ("token=" + "y" * 50 + " ") * 20_000, (WORD + "=[redacted];") * 100_000,
            (WORD + '="a\\"b ') * 30_000, ("https://" * 50_000), ("--" + WORD + " ") * 50_000,
            ("AA" * 30 + "\n") * 20_000,
        ]  # fmt: skip
        for text in texts:
            started = time.monotonic()
            ar.scrub(text)
            ar.scrub(text, window=True)
            self.assertLess(time.monotonic() - started, 5, text[:30])

    def test_ordinary_text_is_left_alone(self):
        for text in (
            "TASK [chrony : restart chronyd] ****",
            "ok: [xf00id1-ws2]",
            "Basic setup finished",
            "revision 0123456789abcdef",
        ):
            self.assertEqual(ar.scrub(text), text)

    def test_masking_comes_before_the_cut(self):
        text = ("x" * 285) + f" {WORD}={VALUE}"
        self.assertNotIn(VALUE[:3], ar.short(text, 300))

    def test_event_messages_are_masked(self):
        events = [{"counter": 1, "event": "runner_on_failed", "host_name": "h", "task": "t",
                   "event_data": {"res": {"msg": f"login failed {WORD}={VALUE}", "stderr": f"Bearer {VALUE}{VALUE2}"}}}]  # fmt: skip
        answers = {**ANSWERS, f"{P}/jobs/103/job_events/": listing(events)}
        _, out, _, _ = self.cli(
            "--json", "job-events", "103", fake=FakeTransport(answers)
        )
        self.assertNotIn(VALUE, out)
        self.assertIn("[redacted]", out)

    def test_explanation_and_traceback_are_masked_and_cut(self):
        _, out, _, _ = self.cli("--json", "job", "103")
        data = json.loads(out)
        self.assertIn(f"{WORD}=[redacted]", data["result_traceback"])
        long_trace = job(103, "failed", result_traceback="y " * 3000)
        answers = {**ANSWERS, f"{P}/jobs/103/": long_trace}
        _, out, _, _ = self.cli("--json", "job", "103", fake=FakeTransport(answers))
        self.assertLessEqual(
            len(json.loads(out)["result_traceback"]), ar.TRACEBACK_WIDTH
        )


class Errors(Base):
    def answer(self, status, body, *argv):
        return self.cli(
            *(argv or ("jobs",)), fake=FakeTransport(status=status, body=body)
        )

    def test_haproxy_401_token_rejected(self):
        code, _, err, _ = self.answer(401, '{"error": "invalid_token"}')
        self.assertEqual(code, 1)
        self.assertIn("Token rejected", err)
        self.assertIn("token-helper.sh", err)

    def test_aap_401_is_the_service_credential_not_yours(self):
        code, _, err, _ = self.answer(
            401, '{"detail": "Authentication credentials were not provided."}'
        )
        self.assertEqual(code, 1)
        self.assertIn("read-only user", err)
        self.assertIn("Refreshing your own token will not help", err)

    def test_haproxy_403_role_and_scope(self):
        code, _, err, _ = self.answer(403, '{"error": "forbidden"}')
        self.assertEqual(code, 1)
        self.assertIn("lacks the Ansible.Read role", err)
        code, _, err, _ = self.answer(403, '{"error": "insufficient_scope"}')
        self.assertIn("lacks the access_as_user scope", err)

    def test_a_403_that_is_neither_the_balancers_nor_aaps_is_not_guessed_about(self):
        for body in ("<html>Forbidden</html>", "{}", ""):
            code, out, err, _ = self.answer(403, body)
            self.assertEqual((code, out), (1, ""), body)
            self.assertIn("it did not say why", err)
            self.assertNotIn("lacks the", err)

    def test_aap_403_is_about_the_read_only_user(self):
        code, _, err, _ = self.answer(
            403, '{"detail": "You do not have permission to perform this action."}'
        )
        self.assertEqual(code, 1)
        self.assertIn("read-only user's roles do not cover it", err)
        self.assertNotIn("lacks the role", err)

    def test_404_html_means_not_deployed_and_json_means_unknown_id(self):
        code, _, err, _ = self.answer(404, "<html>Not here</html>")
        self.assertEqual(code, 22)
        self.assertIn("not deployed", err)
        code, _, err, _ = self.answer(404, '{"detail": "Not found."}', "job", "999")
        self.assertEqual(code, 22)
        self.assertIn("Not found", err)

    def test_429_503_and_redirect(self):
        self.assertIn("rate limit", self.answer(429, "{}")[2])
        code, _, err, _ = self.answer(503, "<html>down</html>")
        self.assertEqual(code, 22)
        self.assertIn("HTTP 503", err)
        self.assertIn("redirected", self.answer(302, "")[2])

    def test_not_json_is_refused(self):
        code, _, err, _ = self.answer(200, "<html>login</html>")
        self.assertEqual(code, 1)
        self.assertIn("not JSON", err)

    def test_a_time_out_is_a_message_not_a_traceback(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ar.run(
                ["jobs"], site_file=self.site_file, transport=Slow(), clock=FakeClock()
            )
        self.assertEqual(code, 28)
        self.assertIn("timed out", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_an_error_body_is_masked_and_goes_to_standard_error_only(self):
        for argv in (("jobs",), ("--json", "jobs")):
            code, out, err, _ = self.answer(
                500, json.dumps({"detail": f"boom {WORD}={VALUE}"}), *argv
            )
            self.assertEqual(code, 22)
            self.assertEqual(out, "")
            self.assertIn("HTTP 500", err)
            self.assertIn("[redacted]", err)
            self.assertNotIn(VALUE, err)
        code, out, err, _ = self.answer(500, f"<html>{WORD}={VALUE}</html>")
        self.assertEqual((code, out), (22, ""))
        self.assertNotIn(VALUE, err)

    def test_missing_and_expired_token(self):
        self.token_file.unlink()
        code, _, err, fake = self.cli("jobs")
        self.assertEqual(code, 1)
        self.assertIn("token missing", err)
        self.assertEqual(fake.calls, [])
        self.token_file.write_text(
            f"{_b64({'alg': 'none'})}.{_b64({'exp': NOW - 5})}.sig"
        )
        code, _, err, _ = self.cli("jobs")
        self.assertIn("expired", err)

    def test_the_token_is_never_printed(self):
        for command in (("jobs",), ("job", "103")):
            _, out, err, _ = self.cli(*command)
            self.assertNotIn(self.token, out + err)
        _, out, err, _ = self.answer(403, '{"error": "forbidden"}')
        self.assertNotIn(self.token, out + err)

    def test_missing_site_file(self):
        self.site_file.unlink()
        code, _, err, _ = self.cli("jobs")
        self.assertEqual(code, 1)
        self.assertIn("Site file", err)

    def test_a_site_file_url_outside_the_domain_is_refused(self):
        self.site_file.write_text(SITE.replace(HOST, "evil.example.com"))
        code, _, _err, fake = self.cli("jobs")
        self.assertEqual(code, 1)
        self.assertEqual(fake.calls, [])


class Arguments(Base):
    def test_bad_arguments_stop_with_2_and_no_request(self):
        bad = [
            (), ("jobs", "--max", "0"), ("jobs", "--max", "201"), ("jobs", "--max", "x"), ("job", "abc"), ("job", "-1"),
            ("job", "103; rm"), ("jobs", "--since", "yesterday"), ("jobs", "--status", "exploded"), ("jobs", "--host", "a b;c"),
            ("jobs", "--name", "x&y=z"), ("jobs", "--user", "a/b"), ("host", "bad host"), ("host", "../x"),
            ("job-stdout", "103", "--lines", "1001"), ("launch", "17"), ("jobs", "--template", "0x10"), ("jobs", "--template", "0"), ("job", "0"),
            ("project-updates", "--project", "0"),
        ]  # fmt: skip
        for argv in bad:
            code, _, _, fake = self.cli(*argv)
            self.assertEqual(code, 2, argv)
            self.assertEqual(fake.calls, [], argv)


if __name__ == "__main__":
    unittest.main()
