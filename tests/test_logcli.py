"""Tests for loki-logs' logcli.py against a fake `logcli` on PATH. No network, no real credentials.

python3 -m unittest discover -s tests
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"
SCRIPT = SKILLS / "loki-logs" / "scripts" / "logcli.py"
SITE = """# site
LOKI_URL=https://loki.example.nsls2.bnl.gov
LOKI_PUTLOG_URL=https://loki-putlog.example.nsls2.bnl.gov
OBS_TOKEN_SUBPATH=observability/token
OBS_TOKEN_HELPER=token-helper.sh
"""
FAKE_LOGCLI = """#!/bin/sh
echo "args=$*"
env | grep -c '^LOKI_' || true
"""


class Logcli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        scripts = self.root / "skills" / "loki-logs" / "scripts"
        scripts.mkdir(parents=True)
        self.script = scripts / "logcli.py"
        shutil.copy(SCRIPT, self.script)
        shutil.copytree(SKILLS / "_lib", self.root / "skills" / "_lib")
        self.site = self.root / "skills" / "_site"
        self.site.mkdir()
        (self.site / "nsls2.env").write_text(SITE)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "logcli"
        fake.write_text(FAKE_LOGCLI)
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "N2SN_CREDS_DIR": "/creds",
            "LOKI_ADDR": "https://loki.other-site.example",
            "LOKI_BEARER_TOKEN": "inherited",
        }

    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(self.script), *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_address_and_token_file_come_from_the_site_file(self):
        proc = self.run_script("labels", "--quiet")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(
            "args=--addr=https://loki.example.nsls2.bnl.gov "
            "--bearer-token-file=/creds/observability/token labels --quiet",
            proc.stdout,
        )

    def test_inherited_loki_settings_are_dropped_except_the_address_flag(self):
        proc = self.run_script("labels")
        self.assertNotIn("other-site", proc.stdout)
        self.assertEqual(
            proc.stdout.splitlines()[-1], "1"
        )  # only LOKI_ADDR is left, and the flag overrides it

    def test_target_selects_the_address(self):
        proc = self.run_script("--target", "putlog", "labels")
        self.assertIn("--addr=https://loki-putlog.example.nsls2.bnl.gov", proc.stdout)

    def test_unknown_target_is_refused(self):
        self.assertEqual(self.run_script("--target", "x", "labels").returncode, 2)

    def test_an_address_outside_the_site_domain_is_refused(self):
        (self.site / "nsls2.env").write_text(
            SITE.replace("loki.example.nsls2.bnl.gov", "evil.example.com")
        )
        proc = self.run_script("labels")
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("args=", proc.stdout)

    def test_a_malformed_site_line_is_refused(self):
        (self.site / "nsls2.env").write_text(SITE + "$(touch pwned)\n")
        proc = self.run_script("labels")
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn("args=", proc.stdout)

    def test_a_missing_site_file_is_refused(self):
        (self.site / "nsls2.env").unlink()
        self.assertEqual(self.run_script("labels").returncode, 1)


if __name__ == "__main__":
    unittest.main()
