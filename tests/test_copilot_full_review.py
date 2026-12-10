"""Tests for copilot-review's copilot_full_review.py. No network and no real gh.

Each test builds a real git repository and a local bare repository that stands in for GitHub (git's `insteadOf`
sends pushes for the github.com URL to it), with a stub `gh` on PATH that logs what it was asked. Standard library
only, so pre-commit runs them with:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "skills"
    / "copilot-review"
    / "scripts"
    / "copilot_full_review.py"
)
_spec = importlib.util.spec_from_file_location("copilot_full_review", _SCRIPT)
cf = importlib.util.module_from_spec(_spec)
sys.modules["copilot_full_review"] = cf
_spec.loader.exec_module(cf)

STUB_GH = """#!/bin/sh
for a in "$@"; do printf '%s\\n' "$a"; done >> "$STUB_LOG"
echo --- >> "$STUB_LOG"
case "$1 $2" in
  "pr create")
    [ -n "$STUB_CREATE_FAIL" ] && { echo "gh: not authenticated" >&2; exit 4; }
    n=$(($(cat "$STUB_COUNT" 2>/dev/null || echo 40) + 1)); echo $n > "$STUB_COUNT"
    echo "https://github.com/O/R/pull/$n" ;;
  "pr edit")
    [ -n "$STUB_EDIT_FAIL" ] && { echo "unknown reviewer" >&2; exit 1; }
    exit 0 ;;
  "pr list") cat "$STUB_LIST" ;;
  "pr view")
    python3 -c 'import json,os,sys; print(json.dumps(next(p for p in json.load(open(os.environ["STUB_LIST"])) if p["number"] == int(sys.argv[1]))))' "$3" ;;
esac
"""

FILES = {
    "README.md": "# r\nline\n",
    "pixi.lock": "lock\n" * 50,
    "logo.png": "not really a png\n",
    "src/a.py": "a\n" * 30,
    "src/b.py": "b\n" * 30,
    "tests/t.py": "t\n" * 20,
    ".github/workflows/ci.yml": "ci\n" * 10,
}


@unittest.skipUnless(shutil.which("git") and shutil.which("sh"), "needs git and sh")
class FullReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.bare = self.dir / "github.git"
        self.repo = self.dir / "repo"
        self.log = self.dir / "gh.log"
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        stub = bin_dir / "gh"
        stub.write_text(STUB_GH)
        stub.chmod(0o755)
        self.env = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "STUB_LOG": str(self.log),
            "STUB_COUNT": str(self.dir / "count"),
            "STUB_LIST": str(self.dir / "list.json"),
            "GIT_AUTHOR_NAME": "T",
            "GIT_AUTHOR_EMAIL": "t@example.org",
            "GIT_COMMITTER_NAME": "T",
            "GIT_COMMITTER_EMAIL": "t@example.org",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("BWRAP_SANDBOX", None)
        os.environ.pop("GH_HOST", None)
        self.git(self.dir, "init", "--bare", "-q", str(self.bare))
        self.git(self.dir, "init", "-q", "-b", "main", str(self.repo))
        for name, text in FILES.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "init")
        for key, value in (
            ("remote.origin.url", "https://github.com/O/R.git"),
            ("remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"),
            (f"url.{self.bare}.insteadOf", "https://github.com/O/R.git"),
        ):
            self.git(self.repo, "config", key, value)
        self.git(self.repo, "push", "-q", "origin", "main")
        self.git(self.repo, "fetch", "-q", "origin")

    def git(self, where, *args):
        return subprocess.run(
            ["git", "-C", str(where), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def run_main(self, *args, answer="y", tty=True):
        out, err = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            mock.patch("sys.stdin.isatty", return_value=tty),
            mock.patch("builtins.input", return_value=answer),
        ):
            code = cf.main(["-C", str(self.repo), *args])
        return code, out.getvalue(), err.getvalue()

    def calls(self, *words):
        entries = self.log.read_text().split("---\n") if self.log.exists() else []
        return [e.splitlines() for e in entries if e.splitlines()[:2] == list(words)]

    def branches(self):
        return self.git(
            self.bare,
            "for-each-ref",
            "--format=%(refname:short)",
            "refs/heads/copilot-full-review",
        ).split()

    def test_dry_run_skips_lock_files_and_images_and_changes_nothing(self):
        code, out, _ = self.run_main("start", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("5 files", out)
        self.assertIn("1 pull request(s) in O/R", out)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.branches(), [])

    def test_dry_run_splits_by_top_level_directory(self):
        _, out, _ = self.run_main("start", "--dry-run", "--max-lines", "40")
        self.assertIn("3 pull request(s)", out)
        self.assertIn("src: 2 files, 60 lines  (over the guide", out)

    def test_paths_limit_what_is_reviewed(self):
        _, out, _ = self.run_main("start", "--dry-run", "--paths", "tests")
        self.assertIn("1 files, 20 lines", out)

    def test_start_pushes_two_branches_whose_diff_is_the_reviewed_files(self):
        (self.repo / "README.md").write_text("my unsaved edit\n")
        self.git(self.repo, "add", "README.md")
        head_before = self.git(self.repo, "rev-parse", "HEAD")
        code, out, err = self.run_main("start", "--paths", "src", "tests")
        self.assertEqual(code, 0, err)
        names = sorted(self.branches())
        base = next(n for n in names if n.endswith("-base"))
        head = next(n for n in names if not n.endswith("-base"))
        diff = self.git(self.bare, "diff", "--name-status", base, head).split("\n")
        self.assertEqual(
            sorted(line for line in diff if line),
            ["A\tsrc/a.py", "A\tsrc/b.py", "A\ttests/t.py"],
        )
        self.assertEqual(
            self.git(self.bare, "rev-parse", f"{head}^{{tree}}"),
            self.git(self.repo, "rev-parse", "origin/main^{tree}"),
        )
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), head_before)
        self.assertEqual(
            self.git(self.repo, "diff", "--cached", "--name-only"), "README.md\n"
        )
        (create,) = self.calls("pr", "create")
        self.assertIn("--repo", create)
        self.assertEqual(create[create.index("--repo") + 1], "O/R")
        self.assertEqual(create[create.index("--base") + 1], base)
        self.assertEqual(create[create.index("--head") + 1], head)
        self.assertTrue(create[create.index("--title") + 1].startswith(cf.TITLE))
        (edit,) = self.calls("pr", "edit")
        self.assertEqual(edit[3:], ["--add-reviewer", "@copilot"])
        self.assertIn("Copilot has been asked", out)

    def test_answering_no_pushes_nothing(self):
        code, _, err = self.run_main("start", answer="n")
        self.assertEqual(code, 2)
        self.assertIn("nothing was pushed or opened", err)
        self.assertEqual(self.branches(), [])
        self.assertFalse(self.log.exists())

    def test_it_needs_a_terminal(self):
        code, _, err = self.run_main("start", tty=False)
        self.assertEqual(code, 2)
        self.assertIn("needs a terminal", err)
        self.assertEqual(self.branches(), [])

    def test_it_refuses_to_run_in_the_sandbox_except_for_a_dry_run(self):
        with mock.patch.dict(os.environ, {"BWRAP_SANDBOX": "bwopencode2"}):
            code, _, err = self.run_main("start")
            self.assertEqual(code, 2)
            self.assertIn("not the agent sandbox", err)
            self.assertEqual(self.run_main("cleanup")[0], 2)
            self.assertEqual(self.run_main("start", "--dry-run")[0], 0)
        self.assertEqual(self.branches(), [])

    def test_a_failed_copilot_request_tells_the_user_to_click(self):
        with mock.patch.dict(os.environ, {"STUB_EDIT_FAIL": "1"}):
            code, out, _ = self.run_main("start")
        self.assertEqual(code, 0)
        self.assertIn("click Reviewers, choose Copilot", out)

    def test_signing_is_used_when_commit_gpgsign_is_on(self):
        signer = self.dir / "fake-gpg"
        signer.write_text(
            "#!/bin/sh\necho '[GNUPG:] SIG_CREATED ' >&2\n"
            "printf -- '-----BEGIN PGP SIGNATURE-----\\n\\nZmFrZQ==\\n-----END PGP SIGNATURE-----\\n'\n"
        )
        signer.chmod(0o755)
        self.git(self.repo, "config", "gpg.program", str(signer))
        self.git(self.repo, "config", "commit.gpgsign", "true")
        code, _, err = self.run_main("start")
        self.assertEqual(code, 0, err)
        head = next(n for n in self.branches() if not n.endswith("-base"))
        self.assertIn("gpgsig", self.git(self.bare, "cat-file", "-p", head))

    def listed(self, *prs):
        (self.dir / "list.json").write_text(json.dumps(prs))

    def pr(self, number, title=cf.TITLE, head=None, base=None, state="OPEN"):
        return {
            "number": number,
            "state": state,
            "title": title,
            "headRefName": head or f"{cf.PREFIX}abc{number}",
            "baseRefName": base or f"{cf.PREFIX}abc{number}-base",
        }

    def test_cleanup_closes_only_this_scripts_pull_requests_and_deletes_their_branches(
        self,
    ):
        self.run_main("start")
        names = self.branches()
        head = next(n for n in names if not n.endswith("-base"))
        base = next(n for n in names if n.endswith("-base"))
        self.listed(
            self.pr(41, head=head, base=base),
            self.pr(7, title="feat: something real", head="feature", base="main"),
        )
        code, _out, _ = self.run_main("cleanup")
        self.assertEqual(code, 0)
        self.assertEqual([c[2] for c in self.calls("pr", "close")], ["41"])
        self.assertEqual(self.branches(), [])
        self.assertEqual(
            self.git(self.bare, "for-each-ref", "refs/heads/main").count("main"), 1
        )

    def test_cleanup_refuses_a_pull_request_it_did_not_open(self):
        self.listed(
            self.pr(7, title="feat: something real", head="feature", base="main")
        )
        code, _, err = self.run_main("cleanup", "7")
        self.assertEqual(code, 2)
        self.assertIn("not a pull request opened by this script", err)
        self.assertEqual(self.calls("pr", "close"), [])

    def test_only_github_dot_com_remotes_are_accepted(self):
        for url, slug in (
            ("https://github.com/O/R.git", "O/R"),
            ("git@github.com:O/R.git", "O/R"),
            ("ssh://git@github.com/O/R", "O/R"),
            ("https://user@github.com/O/R/", "O/R"),
        ):
            self.git(self.repo, "config", "remote.origin.url", url)
            self.assertEqual(cf.repo_slug(str(self.repo), "origin"), slug)
        for url in (
            "https://notgithub.com/O/R.git",
            "git@evilgithub.com:O/R.git",
            "https://example.org/github.com/O/R.git",
        ):
            self.git(self.repo, "config", "remote.origin.url", url)
            with self.assertRaises(cf.Refused):
                cf.repo_slug(str(self.repo), "origin")

    def test_upstream_is_preferred_even_without_an_upstream_head(self):
        self.git(
            self.repo,
            "symbolic-ref",
            "refs/remotes/origin/HEAD",
            "refs/remotes/origin/main",
        )
        self.git(self.repo, "update-ref", "refs/remotes/upstream/main", "HEAD")
        self.assertEqual(cf.default_ref(str(self.repo)), "upstream/main")

    def test_a_ref_with_a_slash_that_is_not_a_remote_is_not_fetched(self):
        self.git(self.repo, "branch", "feature/topic")
        code, _, err = self.run_main("start", "--ref", "feature/topic")
        self.assertEqual(code, 0, err)

    def test_the_cleanup_command_names_the_remote(self):
        _, out, _ = self.run_main("start")
        self.assertIn("cleanup --remote origin", out)
        (create,) = self.calls("pr", "create")
        self.assertTrue(any("cleanup --remote origin" in line for line in create))

    def test_cleanup_takes_a_number_without_listing_and_finishes_after_a_failed_deletion(
        self,
    ):
        self.run_main("start")
        names = self.branches()
        head = next(n for n in names if not n.endswith("-base"))
        base = next(n for n in names if n.endswith("-base"))
        self.listed(self.pr(41, head=head, base=base, state="CLOSED"))
        code, out, _ = self.run_main("cleanup")
        self.assertEqual(code, 0)
        self.assertIn("(closed)", out)
        self.assertEqual(self.calls("pr", "close"), [])
        self.assertEqual(self.branches(), [])
        code, out, _ = self.run_main("cleanup")
        self.assertIn("Nothing to clean up", out)

    def test_cleanup_by_number_reads_that_pull_request_directly(self):
        self.run_main("start")
        names = self.branches()
        head = next(n for n in names if not n.endswith("-base"))
        base = next(n for n in names if n.endswith("-base"))
        self.listed(self.pr(41, head=head, base=base))
        code, _, _ = self.run_main("cleanup", "41")
        self.assertEqual(code, 0)
        self.assertEqual(self.calls("pr", "list"), [])
        self.assertEqual([c[2] for c in self.calls("pr", "close")], ["41"])

    def test_cleanup_leaves_a_merged_pull_request_alone(self):
        self.listed(self.pr(9, state="MERGED"))
        code, _, err = self.run_main("cleanup", "9")
        self.assertEqual(code, 2)
        self.assertIn("or it was merged", err)

    def test_it_checks_for_a_terminal_before_fetching(self):
        with mock.patch.object(cf, "git", wraps=cf.git) as spy:
            code, _, _ = self.run_main("start", tty=False)
        self.assertEqual(code, 2)
        self.assertNotIn("fetch", [c.args[1] for c in spy.call_args_list])

    def test_the_cleanup_command_is_shell_quoted(self):
        spaced = self.dir / "My Projects"
        spaced.mkdir()
        shutil.move(str(self.repo), spaced / "repo")
        self.repo = spaced / "repo"
        _, out, _ = self.run_main("start")
        line = next(ln for ln in out.splitlines() if "cleanup" in ln)
        self.assertIn(f"'{self.repo}'", line)

    def test_a_failed_pull_request_removes_the_branches_it_pushed(self):
        with mock.patch.dict(os.environ, {"STUB_CREATE_FAIL": "1"}):
            code, _, err = self.run_main("start")
        self.assertEqual(code, 2)
        self.assertIn("deleted again", err)
        self.assertEqual(self.branches(), [])

    def test_a_reviewer_request_that_times_out_still_prints_the_fallback(self):
        real = cf.gh

        def gh(*args, check=True):
            if args[:2] == ("pr", "edit"):
                raise cf.Refused("gh pr edit timed out after 120s")
            return real(*args, check=check)

        with mock.patch.object(cf, "gh", gh):
            code, out, _ = self.run_main("start")
        self.assertEqual(code, 0)
        self.assertIn("timed out", out)
        self.assertIn("click Reviewers, choose Copilot", out)

    def test_cleanup_finds_branches_at_the_push_url_not_the_fetch_url(self):
        self.run_main("start")
        names = self.branches()
        head = next(n for n in names if not n.endswith("-base"))
        base = next(n for n in names if n.endswith("-base"))
        self.git(
            self.repo, "config", "remote.origin.pushurl", "https://github.com/O/R.git"
        )
        self.git(
            self.repo, "config", "remote.origin.url", str(self.dir / "nowhere.git")
        )
        self.listed(self.pr(41, head=head, base=base, state="CLOSED"))
        code, _, err = self.run_main("cleanup")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.branches(), [])

    def test_a_remote_with_two_push_urls_is_refused_before_anything_is_pushed(self):
        self.git(
            self.repo,
            "config",
            "--add",
            "remote.origin.pushurl",
            "https://github.com/O/R.git",
        )
        self.git(
            self.repo,
            "config",
            "--add",
            "remote.origin.pushurl",
            "https://github.com/O/OTHER.git",
        )
        code, _, err = self.run_main("start")
        self.assertEqual(code, 2)
        self.assertIn("2 push URLs", err)
        self.assertEqual(self.branches(), [])
        self.assertEqual(self.run_main("cleanup")[0], 2)


if __name__ == "__main__":
    unittest.main()
