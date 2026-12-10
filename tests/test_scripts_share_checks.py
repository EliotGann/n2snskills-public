"""The same site-file and token checks, run against every script that uses the shared library.

Each script has its own tests; this one makes sure that they all behave the same where they must: the site file is
read as data, a URL outside the site domain is refused before any request, a missing or expired token stops the
command before any request and names the helper, a rejected token says so, and the token is never printed. No
network, no real credentials, standard library only:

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
from pathlib import Path
from typing import NamedTuple
from unittest import mock

if not hasattr(dt, "UTC"):  # added in Python 3.11
    raise unittest.SkipTest("the scripts need Python 3.11 or newer")

SKILLS = Path(__file__).resolve().parents[1] / "skills"


class Script(NamedTuple):
    name: str
    path: str
    argv: list[str]
    url_key: str  # the site file key of the URL the command uses
    url: str
    token_subpath_key: str  # the key that names the token file
    helper_key: str
    extra: str  # other site lines the command needs
    rejected: str  # what the script says for an HTTP 401


COMMON = "OBS_TOKEN_SUBPATH=observability/token\nOBS_TOKEN_HELPER=token-helper.sh\nOBS_SCOPE=access_as_user\n"
SCRIPTS = [
    Script("loki", "loki-logs/scripts/loki.py", ["labels"], "LOKI_URL", "https://loki.example.nsls2.bnl.gov",
           "OBS_TOKEN_SUBPATH", "OBS_TOKEN_HELPER", "LOKI_ROLE=Logs.Read\n" + COMMON, "Token rejected"),
    Script("mimir", "mimir-metrics/scripts/mimir.py", ["labels"], "MIMIR_URL", "https://mimir.example.nsls2.bnl.gov",
           "OBS_TOKEN_SUBPATH", "OBS_TOKEN_HELPER", "MIMIR_ROLE=Metrics.Read\n" + COMMON, "Token rejected"),
    Script("alertmanager", "alertmanager-read/scripts/alertmanager_read.py", ["health"], "ALERTMANAGER_API_URL",
           "https://alertmanager.example.nsls2.bnl.gov", "OBS_TOKEN_SUBPATH", "OBS_TOKEN_HELPER",
           "ALERTMANAGER_API_ROLE=Alerts.Read\n" + COMMON, "Token rejected"),
    Script("ansible", "ansible-read/scripts/ansible_read.py", ["status"], "AAP_API_URL",
           "https://aap.example.nsls2.bnl.gov", "OBS_TOKEN_SUBPATH", "OBS_TOKEN_HELPER",
           "AAP_API_ROLE=Ansible.Read\n" + COMMON, "Token rejected"),
    Script("tempo", "tempo-traces/scripts/tempo.py", ["echo"], "TEMPO_URL", "https://tempo.example.nsls2.bnl.gov",
           "OBS_TOKEN_SUBPATH", "OBS_TOKEN_HELPER", "TEMPO_ROLE=Traces.Read\n" + COMMON, "Token rejected"),
    Script("flow", "neteng-flow/scripts/flow.py", ["health"], "KIBANA_NETENG_URL", "https://kibana.example.nsls2.bnl.gov",
           "OBS_TOKEN_SUBPATH", "OBS_TOKEN_HELPER", "KIBANA_NETENG_ROLE=Logs.Read\n" + COMMON, "Token rejected"),
    Script("docs", "n2sn-docs/scripts/n2sn_docs.py", ["toc"], "DOCS_API_URL", "https://docs.example.bnl.gov",
           "DOCS_TOKEN_SUBPATH", "DOCS_TOKEN_HELPER", "DOCS_TOKEN_SUBPATH=docs/token\nDOCS_TOKEN_HELPER=token-helper.sh\n",
           "Not authenticated"),
]  # fmt: skip
NOW = 1_794_000_000


def load(path: str):
    spec = importlib.util.spec_from_file_location(
        f"shared_{path.split('/')[0]}", SKILLS / path
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


class FakeClock:
    def now_ns(self) -> int:
        return NOW * 10**9

    def sleep(self, seconds: float) -> None:
        pass


class Recorder:
    def __init__(self, status: int = 200, body: str = "{}"):
        self.status, self.body, self.calls = status, body, []

    def __call__(self, url, headers, timeout, data=None):
        self.calls.append((url, headers))
        return self.status, self.body.encode(), {"content-type": "application/json"}


class SharedChecks(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="shared-test-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        patcher = mock.patch.dict(
            os.environ, {"N2SN_CREDS_DIR": str(self.root / "creds")}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def setup_for(
        self, script: Script, site: str | None = None, token: str | None = ""
    ) -> Path:
        site_file = self.root / "nsls2.env"
        site_file.write_text(
            site
            if site is not None
            else f"{script.url_key}={script.url}\n{script.extra}"
        )
        creds = self.root / "creds"
        for sub in ("observability", "docs"):
            (creds / sub).mkdir(parents=True, exist_ok=True)
            (creds / sub / "token").unlink(missing_ok=True)
        if token == "":
            token = f"{_b64({'alg': 'none'})}.{_b64({'exp': NOW + 3600})}.sig"
        if token is not None:
            for sub in ("observability", "docs"):
                (creds / sub / "token").write_text(token)
        self.token = token
        return site_file

    def run_script(self, script: Script, site_file: Path, recorder: Recorder):
        module = load(script.path)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.run(
                list(script.argv),
                site_file=site_file,
                transport=recorder,
                clock=FakeClock(),
            )
        return code, out.getvalue(), err.getvalue()

    def each(self, check):
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                check(script)

    def test_a_good_setup_makes_the_request_and_sends_the_token_in_a_header_only(self):
        def check(script):
            recorder = Recorder()
            code, out, err = self.run_script(script, self.setup_for(script), recorder)
            self.assertEqual(code, 0, err)
            self.assertEqual(len(recorder.calls), 1)
            url, headers = recorder.calls[0]
            self.assertTrue(url.startswith(script.url), url)
            self.assertEqual(headers["Authorization"], f"Bearer {self.token}")
            self.assertNotIn(self.token, url + out + err)

        self.each(check)

    def test_a_malformed_site_line_or_a_missing_file_stops_the_command_before_any_request(
        self,
    ):
        def check(script):
            for bad in ("$(touch /tmp/x)", "A=b;c", "KEY = value", "KEY=`id`"):
                recorder = Recorder()
                site = f"{script.url_key}={script.url}\n{script.extra}{bad}\n"
                code, _, err = self.run_script(
                    script, self.setup_for(script, site), recorder
                )
                self.assertEqual((code, recorder.calls), (1, []), bad)
                self.assertIn("Malformed line", err)
            site_file = self.setup_for(script)
            site_file.unlink()
            recorder = Recorder()
            code, _, err = self.run_script(script, site_file, recorder)
            self.assertEqual((code, recorder.calls), (1, []))
            self.assertIn("is missing", err)
            self.assertIn("do not guess hosts", err)

        self.each(check)

    def test_a_url_outside_the_site_domain_is_refused_before_any_request(self):
        def check(script):
            for url in ("https://evil.example.com", "http://" + script.url[len("https://") :], script.url + ":8443",
                        script.url + ".evil.com", "https://user@" + script.url[len("https://") :]):  # fmt: skip
                recorder = Recorder()
                site = f"{script.url_key}={url}\n{script.extra}"
                code, _, err = self.run_script(
                    script, self.setup_for(script, site), recorder
                )
                self.assertEqual((code, recorder.calls), (1, []), url)
                self.assertIn(script.url_key, err)

        self.each(check)

    def test_a_missing_url_key_is_named(self):
        def check(script):
            recorder = Recorder()
            site = script.extra
            code, _, err = self.run_script(
                script, self.setup_for(script, site), recorder
            )
            self.assertEqual((code, recorder.calls), (1, []))
            self.assertIn(f"{script.url_key} is not set", err)

        self.each(check)

    def test_a_missing_or_unusable_token_stops_the_command_and_names_the_helper(self):
        def check(script):
            cases = [(None, "missing"), ("not-a-token", "unreadable"), (f"{_b64({'a': 1})}.{_b64({'exp': NOW - 5})}.sig", "expire"),
                     (f"{_b64({'a': 1})}.{_b64({'exp': NOW + 60})}.sig", "expire"),
                     (f"{_b64({'a': 1})}.{_b64({'exp': 'soon'})}.sig", "unreadable")]  # fmt: skip
            for token, word in cases:
                recorder = Recorder()
                code, _, err = self.run_script(
                    script, self.setup_for(script, token=token), recorder
                )
                self.assertEqual((code, recorder.calls), (1, []), token)
                alternatives = {"missing": ("missing", "no token is mounted")}.get(
                    word, (word,)
                )
                self.assertTrue(any(w in err for w in alternatives), err)
                self.assertIn("token-helper.sh", err)
                self.assertNotIn("not-a-token", err)

        self.each(check)

    def test_a_rejected_token_is_reported_and_the_command_does_not_retry(self):
        def check(script):
            recorder = Recorder(401, "")
            code, _, err = self.run_script(script, self.setup_for(script), recorder)
            self.assertEqual((code, len(recorder.calls)), (1, 1))
            self.assertIn(script.rejected, err)

        self.each(check)

    def test_a_token_path_that_climbs_out_of_the_credentials_directory_is_refused(self):
        def check(script):
            site = f"{script.url_key}={script.url}\n{script.extra}".replace(
                "observability/token", "../token"
            ).replace("docs/token", "../token")
            recorder = Recorder()
            code, _, err = self.run_script(
                script, self.setup_for(script, site), recorder
            )
            self.assertEqual((code, recorder.calls), (1, []))
            self.assertIn("unexpected value", err)

        self.each(check)


if __name__ == "__main__":
    unittest.main()
