"""Tests for nsls2-commit's pr_body_update.py. No network and no real gh: a stub `gh` on PATH.

The stub answers `gh pr view` with the file named in STUB_LIVE (or fails) and records every `gh pr edit` in STUB_LOG,
so the tests can say whether the edit ran and with which arguments. Standard library only, so pre-commit runs them
with:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "skills"
    / "nsls2-commit"
    / "scripts"
    / "pr_body_update.py"
)

STUB = """#!/bin/sh
case "$1 $2" in
  "pr view")
    [ -n "$STUB_VIEW_FAIL" ] && { echo "gh: HTTP 404" >&2; exit 1; }
    cat "$STUB_LIVE" ;;
  "pr edit")
    for a in "$@"; do printf '%s\\n' "$a"; done > "$STUB_LOG"
    [ -n "$STUB_EDIT_FAIL" ] && { echo "gh: edit refused" >&2; exit 7; }
    echo "https://github.com/O/R/pull/7" ;;
esac
"""


@unittest.skipUnless(shutil.which("sh"), "needs a POSIX shell for the stub gh")
class PrBodyUpdate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        gh = self.bin / "gh"
        gh.write_text(STUB)
        gh.chmod(0o755)
        self.live = self.dir / "live"
        self.log = self.dir / "edit.log"
        self.current = self.dir / "current.md"
        self.new = self.dir / "new.md"

    def run_script(
        self, *args, live=b"hello\nworld\n", current=None, new=b"hello\nnew\n", env=None
    ):
        self.live.write_bytes(live)
        self.current.write_bytes(live if current is None else current)
        self.new.write_bytes(new)
        full_env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "STUB_LIVE": str(self.live),
            "STUB_LOG": str(self.log),
        }
        full_env.update(env or {})
        argv = list(args) if args else ["O/R", "7", str(self.current), str(self.new)]
        return subprocess.run(
            [sys.executable, str(SCRIPT), *argv],
            capture_output=True,
            text=True,
            env=full_env,
            check=False,
        )

    def edit_args(self):
        return self.log.read_text().split("\n")[:-1] if self.log.exists() else None

    def test_unchanged_body_runs_the_edit(self):
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            self.edit_args(),
            ["pr", "edit", "7", "-R", "O/R", "--body-file", str(self.new)],
        )
        self.assertIn("Updated O/R#7", r.stdout)

    def test_title_is_passed_as_one_argument(self):
        r = self.run_script(
            "O/R", "7", str(self.current), str(self.new), "--title", "-fix: a title"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.edit_args()[-1], "--title=-fix: a title")

    def test_changed_body_stops_and_shows_the_difference(self):
        r = self.run_script(
            live=b"hello\nedited by a person\n", current=b"hello\nworld\n"
        )
        self.assertEqual(r.returncode, 3)
        self.assertIsNone(self.edit_args())
        self.assertIn("changed on GitHub since it was read", r.stderr)
        self.assertIn("-world", r.stderr)
        self.assertIn("+edited by a person", r.stderr)

    def test_comparison_is_exact_bytes(self):
        r = self.run_script(live=b"hello\r\nworld\r\n", current=b"hello\nworld\n")
        self.assertEqual(r.returncode, 3)
        self.assertIsNone(self.edit_args())
        r = self.run_script(
            live=b"hello\r\nworld\r\n",
            current=b"hello\r\nworld\r\n",
            new=b"hello\r\nnew\r\n",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNotNone(self.edit_args())

    def test_nothing_to_change(self):
        r = self.run_script(live=b"same\n\n", new=b"same\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.edit_args())
        self.assertIn("Nothing to change", r.stdout)

    def test_title_only_when_body_is_the_same(self):
        r = self.run_script(
            "O/R",
            "7",
            str(self.current),
            str(self.new),
            "--title",
            "new title",
            live=b"same\n",
            new=b"same\n",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            self.edit_args(), ["pr", "edit", "7", "-R", "O/R", "--title=new title"]
        )

    def test_bad_arguments_are_refused_before_any_request(self):
        good = ["O/R", "7", str(self.current), str(self.new)]
        for bad in (
            ["O", "7", str(self.current), str(self.new)],
            ["O/R/x", "7", str(self.current), str(self.new)],
            ["O/R;rm", "7", str(self.current), str(self.new)],
            ["O/R", "7x", str(self.current), str(self.new)],
            ["O/R", "7", str(self.dir / "missing.md"), str(self.new)],
            ["O/R", "7", str(self.current), str(self.dir / "missing.md")],
            good + ["--unknown"],
            good + ["--title", " "],
            good[:3],
        ):
            with self.subTest(bad=bad):
                r = self.run_script(*bad)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIsNone(self.edit_args())

    def test_empty_new_body_is_refused(self):
        r = self.run_script(new=b" \n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("would clear", r.stderr)
        self.assertIsNone(self.edit_args())

    def test_empty_saved_copy_is_refused_even_if_the_live_body_read_fails(self):
        r = self.run_script(live=b"", current=b"", env={"STUB_VIEW_FAIL": "1"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("saved copy is empty", r.stderr)
        self.assertIsNone(self.edit_args())

    def test_refuses_another_github_host(self):
        for host in ("ghe.example.com", "github.example.org"):
            with self.subTest(host=host):
                r = self.run_script(env={"GH_HOST": host})
                self.assertEqual(r.returncode, 2)
                self.assertIn("github.com only", r.stderr)
                self.assertIsNone(self.edit_args())
        r = self.run_script(env={"GH_HOST": "github.com"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_refuses_in_the_agent_sandbox(self):
        r = self.run_script(env={"BWRAP_SANDBOX": "bwopencode2"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("sandbox", r.stderr)
        self.assertIsNone(self.edit_args())

    def test_gh_view_failure_changes_nothing(self):
        r = self.run_script(env={"STUB_VIEW_FAIL": "1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("nothing was changed", r.stderr)
        self.assertIsNone(self.edit_args())

    def test_gh_edit_failure_exit_code_is_passed_on(self):
        r = self.run_script(env={"STUB_EDIT_FAIL": "1"})
        self.assertEqual(r.returncode, 7)
        self.assertIn("edit refused", r.stderr)
        self.assertNotIn("Updated", r.stdout)

    def test_missing_gh_is_refused(self):
        self.current.write_bytes(b"x")
        self.new.write_bytes(b"y")
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "O/R", "7", str(self.current), str(self.new)],
            capture_output=True,
            text=True,
            env={"PATH": str(self.dir / "nothing")},
            check=False,
        )
        self.assertEqual(r.returncode, 2)
        self.assertIn("gh is not installed", r.stderr)


if __name__ == "__main__":
    unittest.main()
