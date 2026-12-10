"""Tests for github-pat's gh.py against a fake `gh` on PATH. No network, no real credentials.

Standard library only, so pre-commit runs them with:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "skills"
    / "github-pat"
    / "scripts"
    / "gh.py"
)
PAT = "ghp_FAKEFAKEFAKEFAKEFAKE"  # not a real token; the fake gh never sees GitHub
FAKE_GH = """#!/bin/sh
echo "args=$*"
echo "token=${GH_TOKEN-unset}"
exit 7
"""


class GhWrapper(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name)
        fake = self.bin / "gh"
        fake.write_text(FAKE_GH)
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "GH_TOKEN_NSLS2": PAT,
            "N2SN_CREDS_DIR": str(self.bin / "creds"),
        }

    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_token_suffix_goes_to_the_environment_and_the_rest_to_gh(self):
        proc = self.run_script("--token", "NSLS2", "pr", "checks", "67", "-R", "o/r")
        self.assertEqual(proc.returncode, 7)
        self.assertIn("args=pr checks 67 -R o/r", proc.stdout)
        self.assertIn(f"token={PAT}", proc.stdout)

    def test_without_token_an_existing_gh_token_is_kept(self):
        self.env["GH_TOKEN"] = PAT
        proc = self.run_script("run", "list")
        self.assertIn("args=run list", proc.stdout)
        self.assertIn(f"token={PAT}", proc.stdout)

    def test_without_token_or_sandbox_gh_uses_its_own_login(self):
        proc = self.run_script("auth", "status")
        self.assertIn("token=unset", proc.stdout)

    def test_an_unknown_suffix_stops_before_gh_runs(self):
        proc = self.run_script("--token", "NOPE", "pr", "list")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("GH_TOKEN_NOPE", proc.stderr)
        self.assertNotIn("args=", proc.stdout)

    def test_token_without_a_value_is_refused(self):
        proc = self.run_script("--token")
        self.assertEqual(proc.returncode, 2)

    def test_the_token_is_never_printed_by_the_script(self):
        proc = self.run_script("--token", "NOPE")
        self.assertNotIn(PAT, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
