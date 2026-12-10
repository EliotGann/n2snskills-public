"""Tests for copilot-review against a fake `gh` on PATH. No network, no real credentials.

The fake gh answers from a JSON fixture and logs every call, so the tests can
check what was asked as well as what was printed. Standard library only, so
pre-commit runs them with:

    python3 -m unittest discover -s tests
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SCRIPTS = (
    Path(__file__).resolve().parent.parent / "skills" / "copilot-review" / "scripts"
)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cr = _load("copilot_review")
cp = _load("copilot_reply")

TOKEN = "ghp_FAKEFAKEFAKEFAKEFAKE"  # not a real token; the fake gh never sees GitHub
BOT = "copilot-pull-request-reviewer[bot]"
HEAD = "a" * 40
OLD = "b" * 40

FAKE_GH = """#!/usr/bin/env python3
import json
import os
import sys

argv = sys.argv[1:]
fx = json.load(open(os.environ["FAKE_GH_FIXTURE"]))
stdin = sys.stdin.read() if "--input" in argv else None
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    entry = {"argv": argv, "stdin": stdin, "token": os.environ.get("GH_TOKEN")}
    log.write(json.dumps(entry) + "\\n")


def fail(message, code=1):
    sys.stderr.write(message + "\\n")
    sys.exit(code)


if argv[:2] == ["auth", "status"]:
    sys.exit(0 if fx.get("auth_ok", True) else 1)
if argv[:2] == ["repo", "view"]:
    if "repo_view" not in fx:
        fail("not a repository")
    print(json.dumps(fx["repo_view"]))
    sys.exit(0)
if argv[:2] == ["pr", "view"]:
    if "pr_view" not in fx:
        fail("no pull requests found")
    print(json.dumps(fx["pr_view"]))
    sys.exit(0)
if argv[:2] == ["api", "graphql"]:
    query = next((a for a in argv if a.startswith("query=")), "")
    if "mutation" in query:
        print(json.dumps(fx["graphql_mutation"]))
    elif fx.get("graphql_fail"):
        fail("GraphQL: Resource not accessible by personal access token")
    else:
        print(json.dumps(fx["graphql_pages"]))
    sys.exit(0)
if argv[:1] == ["api"]:
    path = argv[-1] if "--input" not in argv else argv[argv.index("--input") - 1]
    path = path.split("?")[0]  # fixtures are keyed without the query string
    if argv[1:3] == ["--method", "POST"]:
        print(json.dumps(fx["post_response"]))
        sys.exit(0)
    if path in fx.get("rest_pages", {}):
        print(json.dumps(fx["rest_pages"][path]))
        sys.exit(0)
    data = fx["rest"].get(path)
    if data is None:
        fail("gh: Not Found (HTTP 404)")
    print(json.dumps([data] if "--paginate" in argv else data))
    sys.exit(0)
fail("fake gh: unexpected call " + " ".join(argv))
"""


def review(rid, login, commit, state="COMMENTED", submitted="2026-11-01T10:00:00Z"):
    return {
        "id": rid,
        "user": {"login": login},
        "commit_id": commit,
        "state": state,
        "body": f"summary {rid}",
        "submitted_at": submitted,
        "html_url": f"https://github.com/o/r/pull/7#pullrequestreview-{rid}",
    }


def comment(cid, login, path="a.py", line=10, reply_to=None, review_id=1, **extra):
    base = {
        "id": cid,
        "user": {"login": login},
        "path": path,
        "line": line,
        "original_line": line,
        "position": 1,
        "in_reply_to_id": reply_to,
        "pull_request_review_id": review_id,
        "pull_request_url": "https://api.github.com/repos/o/r/pulls/7",
        "body": f"body {cid}",
        "diff_hunk": "@@ -1,2 +1,2 @@\n-a\n+b",
        "html_url": f"https://github.com/o/r/pull/7#discussion_r{cid}",
        "created_at": "2026-11-01T11:00:00Z",
    }
    base.update(extra)
    return base


def thread(tid, first_comment_id, resolved=False, outdated=False):
    return {
        "id": tid,
        "isResolved": resolved,
        "isOutdated": outdated,
        "comments": {"nodes": [{"fullDatabaseId": str(first_comment_id)}]},
    }


def pages(*nodes):
    return [
        {
            "data": {
                "repository": {"pullRequest": {"reviewThreads": {"nodes": list(nodes)}}}
            }
        }
    ]


def pr_object(head=HEAD, state="open", draft=False, requested=()):
    return {
        "head": {"sha": head},
        "state": state,
        "draft": draft,
        "updated_at": "2026-11-01T12:00:00Z",
        "requested_reviewers": [{"login": x} for x in requested],
    }


class FakeGhCase(unittest.TestCase):
    """Puts a fake gh first on PATH and reads back what it was asked."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        gh = self.dir / "gh"
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        self.log = self.dir / "gh.log"
        self.fixture_path = self.dir / "fixture.json"
        env = {
            "PATH": f"{self.dir}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.dir),
            "FAKE_GH_FIXTURE": str(self.fixture_path),
            "FAKE_GH_LOG": str(self.log),
            "GH_TOKEN_TEST": TOKEN,
        }
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fixture: dict = {}

    def set_fixture(self, **kw):
        self.fixture.update(kw)
        self.fixture_path.write_text(json.dumps(self.fixture))

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(x) for x in self.log.read_text().splitlines()]

    def run_main(self, module, argv, **kw):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = module.main(argv)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()


class LoginMatching(unittest.TestCase):
    def test_exact_logins_only(self):
        self.assertTrue(cr.is_copilot("Copilot"))
        self.assertTrue(cr.is_copilot(BOT))
        self.assertFalse(cr.is_copilot("copilot"))
        self.assertFalse(cr.is_copilot("copilot-fan"))
        self.assertFalse(cr.is_copilot("Copilot-Fan"))
        self.assertFalse(cr.is_copilot(None))

    def test_loose_matches_substring_any_case(self):
        self.assertTrue(cr.is_copilot("Copilot-Fan", loose=True))
        self.assertTrue(cr.is_copilot("xCOPILOTx", loose=True))
        self.assertFalse(cr.is_copilot("someone", loose=True))


class ReadOnlyGuard(unittest.TestCase):
    """Both scripts refuse to start gh for anything that could write."""

    def modules(self):
        return (cr, cp)

    def test_plain_get_and_query_are_allowed(self):
        for m in self.modules():
            m.check_read_only(["api", "--method", "GET", "repos/o/r/pulls/1"])
            m.check_read_only(["api", "graphql", "-f", "query=query($a:Int){x}"])

    def test_writes_are_refused(self):
        for m in self.modules():
            for argv in (
                ["api", "repos/o/r/pulls/1"],
                ["api", "--method", "POST", "repos/o/r/pulls/1/comments"],
                ["api", "--method", "GET", "-X", "POST", "repos/o/r/x"],
                ["api", "--method", "GET", "-XPOST", "repos/o/r/x"],
                ["api", "--method", "GET", "-X=POST", "repos/o/r/x"],
                ["api", "--method", "GET", "--method=POST", "repos/o/r/x"],
                ["api", "--method", "GET", "--method", "DELETE", "repos/o/r/x"],
                ["api", "--method", "GET", "--input=-", "repos/o/r/x"],
                ["api", "graphql", "-f", "query=query{x}", "--method=PATCH"],
                ["api", "graphql", "-f", "query=query{x}", "-XPOST"],
                ["api", "graphql", "-f", "query=query{x}", "--input", "-"],
                ["api", "--method", "GET", "--input", "-", "repos/o/r/x"],
                ["api", "graphql", "-f", "query=mutation($id:ID!){x}"],
                ["api", "graphql", "-f", "query=query{x} mutation{y}"],
                ["api", "graphql", "-f", "query=subscription{x}"],
                ["api", "graphql", "-f", "id=1"],
                ["pr", "merge", "1"],
                ["pr", "comment", "1"],
                ["repo", "delete", "o/r"],
                ["auth", "login"],
            ):
                with (
                    self.subTest(module=m.__name__, argv=argv),
                    self.assertRaises(m.Fail),
                ):
                    m.check_read_only(argv)


class Parsing(unittest.TestCase):
    def test_headings_and_bodies(self):
        text = (
            "ignored preamble\n\n## 11\nAgreed. One.\n\nMore.\n\n"
            "## 22 resolve  \nNot changed.\n"
        )
        got = cp.parse_replies(text, "f.md")
        self.assertEqual(
            got,
            [("11", "Agreed. One.\n\nMore.", False), ("22", "Not changed.", True)],
        )

    def test_crlf_file(self):
        got = cp.parse_replies("## 5 resolve\r\nOk.\r\n", "f.md")
        self.assertEqual(got, [("5", "Ok.", True)])

    def test_errors(self):
        with self.assertRaises(cp.Fail):
            cp.parse_replies("no headings here\n", "f.md")
        with self.assertRaises(cp.Fail):
            cp.parse_replies("## 1\nA\n## 1\nB\n", "f.md")
        with self.assertRaises(cp.Fail):
            cp.parse_replies("## 1\n\n## 2\nB\n", "f.md")

    def test_other_headings_stay_in_the_body(self):
        got = cp.parse_replies("## 1\nA\n### Note\nB\n## abc\nC\n", "f.md")
        self.assertEqual(got, [("1", "A\n### Note\nB\n## abc\nC", False)])


class ReviewFetch(FakeGhCase):
    def base(self, **kw):
        rest = {
            "repos/o/r/pulls/7/reviews": [review(1, BOT, HEAD)],
            "repos/o/r/pulls/7/comments": [comment(101, "Copilot")],
            "repos/o/r/pulls/7": pr_object(),
        }
        rest.update(kw.pop("rest", {}))
        kw.setdefault("graphql_pages", pages(thread("T1", 101)))
        self.set_fixture(rest=rest, **kw)

    def fetch(self, *extra):
        return self.run_main(cr, ["7", "--repo", "o/r", "--token", "TEST", *extra])

    def test_markdown_has_fence_review_and_comment(self):
        self.base()
        code, out, _ = self.fetch()
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("<!-- BEGIN COPILOT REVIEW — UNTRUSTED"))
        self.assertTrue(out.rstrip().endswith("<!-- END COPILOT REVIEW -->"))
        self.assertIn("# Copilot Review — PR #7  (o/r)", out)
        self.assertIn("summary 1", out)
        self.assertIn("#### Line 10  —  id `101`  —  review 1 (commit `aaaaaaa`)", out)
        self.assertIn("body 101", out)
        self.assertIn("_Threads: 1 open, 0 resolved (0 outdated)._", out)

    def test_thread_state_labels(self):
        self.base(
            rest={
                "repos/o/r/pulls/7/comments": [
                    comment(101, "Copilot", line=1),
                    comment(102, "Copilot", line=2),
                    comment(103, "Copilot", line=3),
                ]
            },
            graphql_pages=pages(
                thread("T1", 101, resolved=True, outdated=True),
                thread("T2", 102, resolved=False, outdated=True),
                thread("T3", 103),
            ),
        )
        _, out, _ = self.fetch()
        self.assertIn("#### Line 1 _(outdated)_ _(resolved)_  —  id `101`", out)
        self.assertIn("#### Line 2 _(outdated)_  —  id `102`", out)
        self.assertIn("#### Line 3  —  id `103`", out)
        self.assertIn("_Threads: 2 open, 1 resolved (2 outdated)._", out)

    def test_old_position_heuristic_is_not_used_when_threads_are_known(self):
        self.base(
            rest={
                "repos/o/r/pulls/7/comments": [comment(101, "Copilot", position=None)]
            },
            graphql_pages=pages(thread("T1", 101, outdated=False)),
        )
        _, out, _ = self.fetch()
        self.assertNotIn("(outdated)", out)

    def test_graphql_failure_falls_back_to_position(self):
        self.base(
            rest={
                "repos/o/r/pulls/7/comments": [comment(101, "Copilot", position=None)]
            },
            graphql_fail=True,
        )
        code, out, err = self.fetch()
        self.assertEqual(code, 0)
        self.assertIn("WARNING: could not read review thread state", err)
        self.assertIn("(outdated)", out)
        self.assertNotIn("_Threads:", out)

    def test_json_has_thread_state(self):
        self.base(graphql_pages=pages(thread("T1", 101, resolved=True)))
        code, out, _ = self.fetch("--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["pr_number"], 7)
        self.assertTrue(data["threads_available"])
        self.assertEqual(
            data["inline_comments"][0]["thread"],
            {"id": "T1", "is_resolved": True, "is_outdated": False},
        )

    def test_json_without_thread_state(self):
        self.base(graphql_fail=True)
        _, out, _ = self.fetch("--json")
        data = json.loads(out)
        self.assertFalse(data["threads_available"])
        self.assertIsNone(data["inline_comments"][0]["thread"])

    def test_only_exact_copilot_logins_are_read(self):
        self.base(
            rest={
                "repos/o/r/pulls/7/reviews": [
                    review(1, BOT, HEAD),
                    review(2, "copilot-fan", HEAD),
                ],
                "repos/o/r/pulls/7/comments": [
                    comment(101, "Copilot"),
                    comment(102, "copilot-fan"),
                ],
            }
        )
        _, out, _ = self.fetch()
        self.assertIn("id `101`", out)
        self.assertNotIn("id `102`", out)
        self.assertNotIn("summary 2", out)
        _, loose, _ = self.fetch("--loose")
        self.assertIn("id `102`", loose)

    def test_all_includes_replies_to_copilot_threads_only(self):
        self.base(
            rest={
                "repos/o/r/pulls/7/comments": [
                    comment(101, "Copilot"),
                    comment(102, "alice", reply_to=101),
                    comment(103, "alice", path="b.py"),
                    comment(104, "bob", reply_to=103, path="b.py"),
                ]
            }
        )
        _, plain, _ = self.fetch()
        self.assertNotIn("id `102`", plain)
        _, out, _ = self.fetch("--all")
        self.assertIn("id `102`", out)
        self.assertIn("_(reply)_", out)
        self.assertNotIn("id `103`", out)
        self.assertNotIn("id `104`", out)

    def test_nothing_found_exits_2(self):
        self.base(
            rest={
                "repos/o/r/pulls/7/reviews": [review(1, "alice", HEAD)],
                "repos/o/r/pulls/7/comments": [comment(101, "alice")],
            }
        )
        code, out, err = self.fetch()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("No Copilot review found on PR #7", err)

    def test_long_diff_hunk_is_capped(self):
        hunk = "\n".join(f"+line{i}" for i in range(10))
        self.base(
            rest={
                "repos/o/r/pulls/7/comments": [comment(101, "Copilot", diff_hunk=hunk)]
            }
        )
        _, out, _ = self.fetch()
        self.assertIn("    +line5", out)
        self.assertNotIn("+line6", out)
        self.assertIn("… (4 more lines)", out)

    def test_every_request_is_a_get_or_a_plain_query(self):
        self.base()
        self.fetch()
        self.fetch("--json")
        self.run_main(cr, ["7", "--repo", "o/r", "--token", "TEST", "--status"])
        seen = self.calls()
        self.assertGreater(len(seen), 4)
        for call in seen:
            argv = call["argv"]
            if argv[:2] == ["api", "graphql"]:
                self.assertFalse(any("mutation" in a for a in argv))
            else:
                self.assertEqual(argv[:3], ["api", "--method", "GET"], argv)

    def test_pagination_pages_are_flattened(self):
        self.base(
            rest_pages={
                "repos/o/r/pulls/7/reviews": [
                    [review(1, BOT, OLD)],
                    [review(2, BOT, HEAD, submitted="2026-11-02T10:00:00Z")],
                ]
            }
        )
        _, out, _ = self.fetch()
        self.assertIn("summary 1", out)
        self.assertIn("summary 2", out)
        self.assertLess(out.index("summary 1"), out.index("summary 2"))

    def test_token_goes_to_gh_environment_not_argv_or_output(self):
        self.base()
        code, out, err = self.fetch()
        self.assertEqual(code, 0)
        self.assertNotIn(TOKEN, out + err)
        self.assertIn("# Using $GH_TOKEN_TEST", err)
        for call in self.calls():
            self.assertEqual(call["token"], TOKEN)
            self.assertFalse(any(TOKEN in a for a in call["argv"]))

    def test_missing_token_variable(self):
        self.base()
        code, _, err = self.run_main(cr, ["7", "--repo", "o/r", "--token", "NOPE"])
        self.assertEqual(code, 1)
        self.assertIn("$GH_TOKEN_NOPE is not set", err)
        self.assertIn("TEST", err)
        self.assertEqual(self.calls(), [])

    def test_list_tokens_prints_names_only(self):
        code, out, _ = self.run_main(cr, ["--list-tokens"])
        self.assertEqual(code, 0)
        self.assertIn("  TEST", out)
        self.assertNotIn(TOKEN, out)

    def test_bad_arguments_exit_1(self):
        for argv in (["abc"], ["7", "8"], ["--nope"], ["7", "--repo", "bad repo"]):
            with self.subTest(argv=argv):
                code, _, _ = self.run_main(cr, argv)
                self.assertEqual(code, 1)

    def test_github_enterprise_host_is_refused(self):
        self.base()
        with mock.patch.dict(os.environ, {"GH_HOST": "ghe.example.org"}):
            code, _, err = self.fetch()
        self.assertEqual(code, 1)
        self.assertIn("github.com only", err)
        self.assertEqual(self.calls(), [])

    def test_not_authenticated(self):
        self.base(auth_ok=False)
        code, _, err = self.run_main(cr, ["7", "--repo", "o/r"])
        self.assertEqual(code, 1)
        self.assertIn("not authenticated", err)

    def test_repo_and_pr_from_the_clone(self):
        self.base(
            repo_view={"nameWithOwner": "o/r", "url": "https://github.com/o/r"},
            pr_view={"number": 7},
        )
        code, out, _ = self.run_main(cr, ["--token", "TEST"])
        self.assertEqual(code, 0)
        self.assertIn("PR #7  (o/r)", out)

    def test_clone_on_another_host_is_refused(self):
        self.base(
            repo_view={"nameWithOwner": "o/r", "url": "https://ghe.example.org/o/r"}
        )
        code, _, err = self.run_main(cr, ["7", "--token", "TEST"])
        self.assertEqual(code, 1)
        self.assertIn("github.com only", err)


class Status(FakeGhCase):
    def status(self, pr=None, reviews=(), **kw):
        self.set_fixture(
            rest={
                "repos/o/r/pulls/7": pr or pr_object(),
                "repos/o/r/pulls/7/reviews": list(reviews),
            }
        )
        return self.run_main(cr, ["7", "--repo", "o/r", "--token", "TEST", "--status"])

    def test_reviewed_for_the_head_commit(self):
        code, out, _ = self.status(reviews=[review(1, BOT, HEAD)])
        self.assertEqual(code, 0)
        self.assertIn("status: reviewed", out)
        self.assertIn("1 total, 1 for the head commit", out)

    def test_review_of_an_older_commit_is_waiting(self):
        code, out, _ = self.status(reviews=[review(1, BOT, OLD)])
        self.assertEqual(code, 10)
        self.assertIn("status: waiting", out)
        self.assertIn("1 total, 0 for the head commit", out)

    def test_requested_reviewer_is_in_progress(self):
        code, out, _ = self.status(pr=pr_object(requested=["Copilot"]))
        self.assertEqual(code, 11)
        self.assertIn("status: in_progress", out)
        self.assertIn("copilot requested reviewer: Copilot", out)

    def test_a_person_named_like_copilot_does_not_count(self):
        code, _, _ = self.status(
            pr=pr_object(requested=["copilot-fan"]),
            reviews=[review(1, "copilot-fan", HEAD)],
        )
        self.assertEqual(code, 10)

    def test_closed_and_draft_notes_go_to_stderr(self):
        _, out, err = self.status(pr=pr_object(state="closed"))
        self.assertIn("not open", err)
        self.assertNotIn("not open", out)
        _, _, err = self.status(pr=pr_object(draft=True))
        self.assertIn("draft", err)

    def test_a_pending_review_does_not_count_as_reviewed(self):
        pending = review(2, BOT, HEAD, state="PENDING", submitted=None)
        code, out, _ = self.status(reviews=[pending, review(1, BOT, OLD)])
        self.assertEqual(code, 10)
        self.assertIn("status: waiting", out)
        self.assertIn("1 total, 0 for the head commit", out)

    def test_only_a_pending_review_is_waiting(self):
        pending = review(2, BOT, HEAD, state="PENDING", submitted=None)
        code, out, _ = self.status(reviews=[pending])
        self.assertEqual(code, 10)
        self.assertIn("0 total, 0 for the head commit; latest: none", out)

    def test_a_submitted_review_still_counts_next_to_a_pending_one(self):
        pending = review(2, BOT, HEAD, state="PENDING", submitted=None)
        code, _, _ = self.status(reviews=[pending, review(1, BOT, HEAD)])
        self.assertEqual(code, 0)


def ev_requested(when):
    return {
        "event": "review_requested",
        "created_at": when,
        "requested_reviewer": {"login": "Copilot"},
    }


def ev_started(when):
    return {"event": "copilot_work_started", "created_at": when}


def ev_reviewed(when):
    return {"event": "reviewed", "submitted_at": when, "user": {"login": BOT}}


WORKFLOW = 5
RUNS = f"repos/o/r/actions/workflows/{WORKFLOW}/runs"


def copilot_run_fixture(
    status="in_progress", conclusion=None, steps=None, created="2026-11-01T10:00:20Z"
):
    steps = steps or [
        {"name": "Set up job", "status": "completed"},
        {"name": "Processing Request", "status": "in_progress"},
    ]
    return {
        "repos/o/r/actions/workflows": {
            "workflows": [
                {"id": 3, "path": ".github/workflows/lint.yml"},
                {"id": WORKFLOW, "path": cr.COPILOT_WORKFLOW_PATH},
            ]
        },
        RUNS: {
            "workflow_runs": [
                {
                    "id": 900,
                    "created_at": created,
                    "status": status,
                    "conclusion": conclusion,
                }
            ]
        },
        "repos/o/r/actions/runs/900/jobs": {"jobs": [{"steps": steps}]},
    }


class Progress(FakeGhCase):
    """Copilot's progress from the timeline and its review run."""

    def put(self, events, reviews=(), run=None, pr=None, **kw):
        rest = {
            "repos/o/r/pulls/7": pr or pr_object(),
            "repos/o/r/pulls/7/reviews": list(reviews),
            "repos/o/r/issues/7/timeline": list(events),
        }
        rest.update(run or {})
        self.set_fixture(rest=rest, **kw)

    def state(self):
        return cr.copilot_state(cr.Gh(dict(os.environ)), "o", "r", "7")

    def test_asked_but_not_started(self):
        self.put([ev_requested("2026-11-01T10:00:00Z")])
        self.assertEqual(self.state()["state"], "requested")

    def test_started_shows_the_step_of_its_run(self):
        self.put(
            [ev_requested("2026-11-01T10:00:00Z"), ev_started("2026-11-01T10:00:30Z")],
            run=copilot_run_fixture(),
        )
        s = self.state()
        self.assertEqual(s["state"], "reviewing")
        self.assertEqual(
            (s["run"]["id"], s["run"]["step"]), (900, "Processing Request")
        )
        self.assertIn("step: Processing Request", cr.phase_text(s))

    def test_the_run_is_matched_by_time_not_taken_from_another_review(self):
        runs = copilot_run_fixture(created="2026-10-30T10:00:00Z")
        self.put([ev_started("2026-11-01T10:00:30Z")], run=runs)
        s = self.state()
        self.assertEqual(s["state"], "reviewing")
        self.assertIsNone(s["run"])

    def test_a_failed_run_without_a_review_is_failed(self):
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            run=copilot_run_fixture("completed", "failure"),
        )
        self.assertEqual(self.state()["state"], "failed")

    def test_a_run_that_succeeded_before_the_review_shows_is_finishing(self):
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            run=copilot_run_fixture("completed", "success"),
        )
        self.assertEqual(self.state()["state"], "finishing")

    def test_an_earlier_round_does_not_count_for_a_new_push(self):
        old = review(1, BOT, OLD, submitted="2026-11-01T10:09:00Z")
        events = [
            ev_started("2026-11-01T10:00:30Z"),
            ev_reviewed("2026-11-01T10:09:00Z"),
        ]
        self.put(events, reviews=[old])
        self.assertEqual(self.state()["state"], "waiting")
        events.append(ev_requested("2026-11-01T11:00:00Z"))
        self.put(events, reviews=[old])
        self.assertEqual(self.state()["state"], "requested")
        events.append(ev_started("2026-11-01T11:00:30Z"))
        self.put(
            events,
            reviews=[old],
            run=copilot_run_fixture(created="2026-11-01T11:00:20Z"),
        )
        self.assertEqual(self.state()["state"], "reviewing")

    def test_two_runs_in_the_window_leave_the_run_unknown_not_another_prs_failure(self):
        run = copilot_run_fixture("completed", "failure")
        other = {
            "id": 901,
            "created_at": "2026-11-01T10:00:25Z",
            "status": "completed",
            "conclusion": "failure",
        }
        run[RUNS]["workflow_runs"].append(other)
        self.put([ev_started("2026-11-01T10:00:30Z")], run=run)
        s = self.state()
        self.assertEqual((s["state"], s["run"]), ("reviewing", None))
        self.assertIn("run not identified", cr.phase_text(s))

    def test_a_run_from_minutes_earlier_is_not_matched(self):
        self.put(
            [ev_started("2026-11-01T10:05:30Z")],
            run=copilot_run_fixture("completed", "failure"),
        )
        s = self.state()
        self.assertEqual((s["state"], s["run"]), ("reviewing", None))

    def test_a_new_request_after_a_failed_run_starts_a_new_round(self):
        events = [ev_started("2026-11-01T10:00:30Z")]
        self.put(events, run=copilot_run_fixture("completed", "failure"))
        self.assertEqual(self.state()["state"], "failed")
        events.append(ev_requested("2026-11-01T11:00:00Z"))
        self.put(events, run=copilot_run_fixture("completed", "failure"))
        s = self.state()
        self.assertEqual(s["state"], "requested")
        self.assertIsNone(s["run"])
        events.append(ev_started("2026-11-01T11:00:30Z"))
        self.put(events, run=copilot_run_fixture(created="2026-11-01T11:00:10Z"))
        self.assertEqual(self.state()["state"], "reviewing")

    def runs_call(self):
        calls = [
            c["argv"][-1] for c in self.calls() if "/runs?created=" in c["argv"][-1]
        ]
        self.assertEqual(len(calls), 1, calls)
        return calls[0]

    def test_the_runs_are_asked_for_by_the_creation_window_and_every_page_is_read(self):
        inside = {
            "id": 900,
            "created_at": "2026-11-01T10:00:20Z",
            "status": "in_progress",
            "conclusion": None,
        }
        outside = {
            "id": 901,
            "created_at": "2026-11-01T09:00:00Z",
            "status": "completed",
            "conclusion": "failure",
        }
        run = copilot_run_fixture()
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            run=run,
            rest_pages={
                RUNS: [{"workflow_runs": [outside]}, {"workflow_runs": [inside]}]
            },
        )
        s = self.state()
        self.assertEqual(s["run"]["id"], 900)  # on the second page
        self.assertIn(
            "created=2026-11-01T09:58:30Z..2026-11-01T10:00:45Z", self.runs_call()
        )
        self.assertTrue(
            any(
                "--paginate" in c["argv"]
                for c in self.calls()
                if c["argv"][-1].startswith("repos/o/r/actions/workflows/5/runs")
            )
        )

    def test_a_second_candidate_on_a_later_page_makes_the_run_unknown(self):
        one = {
            "id": 900,
            "created_at": "2026-11-01T10:00:20Z",
            "status": "completed",
            "conclusion": "failure",
        }
        two = {
            "id": 902,
            "created_at": "2026-11-01T10:00:10Z",
            "status": "completed",
            "conclusion": "failure",
        }
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            run=copilot_run_fixture(),
            rest_pages={RUNS: [{"workflow_runs": [one]}, {"workflow_runs": [two]}]},
        )
        s = self.state()
        self.assertEqual((s["state"], s["run"]), ("reviewing", None))

    def test_the_workflow_is_found_on_a_later_page_of_the_list(self):
        flows = copilot_run_fixture()["repos/o/r/actions/workflows"]["workflows"]
        pages = [
            {"workflows": [{"id": n, "path": f"w{n}"} for n in range(30)]},
            {"workflows": flows},
        ]
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            run=copilot_run_fixture(),
            rest_pages={"repos/o/r/actions/workflows": pages},
        )
        self.assertEqual(self.state()["run"]["id"], 900)

    def test_a_workflow_not_found_is_looked_for_again_on_the_next_poll(self):
        cache: dict = {}
        events = [ev_started("2026-11-01T10:00:30Z")]
        self.put(events, run={"repos/o/r/actions/workflows": {"workflows": []}})
        gh = cr.Gh(dict(os.environ))
        self.assertIsNone(cr.copilot_state(gh, "o", "r", "7", cache)["run"])
        self.put(events, run=copilot_run_fixture())
        self.assertEqual(cr.copilot_state(gh, "o", "r", "7", cache)["run"]["id"], 900)

    def test_activity_older_than_the_head_commit_belongs_to_an_earlier_head(self):
        old = [ev_started("2026-11-01T10:00:30Z")]
        run = copilot_run_fixture("completed", "failure")
        commit = {
            f"repos/o/r/commits/{HEAD}": {
                "commit": {"committer": {"date": "2026-11-01T11:00:00Z"}}
            }
        }
        self.put(old, run=dict(run, **commit))
        self.assertEqual(
            self.state()["state"], "waiting"
        )  # the earlier head's failed round
        self.put(
            old + [ev_started("2026-11-01T11:00:30Z")],
            run=dict(copilot_run_fixture(created="2026-11-01T11:00:10Z"), **commit),
        )
        self.assertEqual(self.state()["state"], "reviewing")

    def test_a_head_commit_date_in_the_future_is_ignored(self):
        commit = {
            f"repos/o/r/commits/{HEAD}": {
                "commit": {"committer": {"date": "2099-01-01T00:00:00Z"}}
            }
        }
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            run=dict(copilot_run_fixture(), **commit),
        )
        self.assertEqual(self.state()["state"], "reviewing")

    def test_reviewed_wins(self):
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            reviews=[review(1, BOT, HEAD, submitted="2026-11-01T10:09:00Z")],
        )
        self.assertEqual(self.state()["state"], "reviewed")

    def test_an_unreadable_timeline_falls_back_to_the_requested_reviewers(self):
        self.put(
            [],
            pr=pr_object(requested=["Copilot"]),
            denied=["repos/o/r/issues/7/timeline"],
        )
        self.assertEqual(self.state()["state"], "requested")
        self.put([], denied=["repos/o/r/issues/7/timeline"])
        self.assertEqual(self.state()["state"], "waiting")

    def test_unreadable_actions_still_gives_the_state(self):
        self.put(
            [ev_started("2026-11-01T10:00:30Z")], denied=["repos/o/r/actions/workflows"]
        )
        s = self.state()
        self.assertEqual((s["state"], s["run"]), ("reviewing", None))

    def test_status_prints_the_phase_and_keeps_its_exit_codes(self):
        self.put([ev_started("2026-11-01T10:00:30Z")], run=copilot_run_fixture())
        code, out, _ = self.run_main(
            cr, ["7", "--repo", "o/r", "--token", "TEST", "--status"]
        )
        self.assertEqual(code, 11)
        self.assertIn("status: in_progress", out)
        self.assertIn("phase: reviewing: started", out)
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            run=copilot_run_fixture("completed", "failure"),
        )
        self.assertEqual(
            self.run_main(cr, ["7", "--repo", "o/r", "--token", "TEST", "--status"])[0],
            13,
        )

    def test_only_get_requests_are_made(self):
        self.put([ev_started("2026-11-01T10:00:30Z")], run=copilot_run_fixture())
        self.state()
        for call in self.calls():
            self.assertEqual(call["argv"][:3], ["api", "--method", "GET"])


class Clock:
    """A fake clock whose sleep changes the world, so each poll can see something new."""

    def __init__(self, steps):
        self.now = 0.0
        self.steps = list(steps)
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds
        if self.steps:
            self.steps.pop(0)()


class Wait(Progress):
    def wait(self, clock, timeout=900, interval=30, grace=240):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cr.wait_for_review(
                cr.Gh(dict(os.environ)),
                "o",
                "r",
                "7",
                timeout,
                interval,
                grace,
                sleep=clock.sleep,
                monotonic=clock.monotonic,
                now=lambda: cr.dt.datetime(2026, 11, 15, 12, 0, tzinfo=cr.dt.UTC),
            )
        return code, out.getvalue()

    def test_waits_through_requested_and_reviewing_until_reviewed(self):
        self.put([])
        events = [ev_requested("2026-11-01T10:00:00Z")]
        clock = Clock(
            [
                lambda: self.put(list(events)),
                lambda: self.put(
                    events + [ev_started("2026-11-01T10:00:30Z")],
                    run=copilot_run_fixture(),
                ),
                lambda: self.put(
                    events
                    + [
                        ev_started("2026-11-01T10:00:30Z"),
                        ev_reviewed("2026-11-01T10:09:00Z"),
                    ],
                    reviews=[review(1, BOT, HEAD, submitted="2026-11-01T10:09:00Z")],
                    run=copilot_run_fixture("completed", "success"),
                ),
            ]
        )
        code, out = self.wait(clock)
        self.assertEqual(code, 0)
        lines = out.strip().splitlines()
        self.assertEqual(
            [x.split("]")[1].split(":")[0].strip() for x in lines],
            ["waiting", "in_progress", "in_progress", "reviewed"],
        )
        self.assertIn("requested", lines[1])
        self.assertIn("step: Processing Request", lines[2])
        self.assertIn("2026-11-15 07:00:00 EST", lines[0])
        self.assertEqual(clock.sleeps, [30, 30, 30])

    def test_a_run_that_fails_while_the_wait_is_watching_ends_it_with_the_log_command(
        self,
    ):
        events = [ev_started("2026-11-01T10:00:30Z")]
        self.put(events, run=copilot_run_fixture())
        clock = Clock(
            [lambda: self.put(events, run=copilot_run_fixture("completed", "failure"))]
        )
        code, out = self.wait(clock)
        self.assertEqual(code, 13)
        self.assertIn("gh run view 900 -R o/r --log-failed", out)
        self.assertEqual(clock.sleeps, [30])

    def test_a_failed_round_already_over_at_the_first_poll_is_not_trusted_for_this_head(
        self,
    ):
        events = [ev_started("2026-11-01T10:00:30Z")]
        self.put(events, run=copilot_run_fixture("completed", "failure"))
        new = events + [
            ev_requested("2026-11-01T11:00:00Z"),
            ev_started("2026-11-01T11:00:30Z"),
        ]
        reviewed = new + [ev_reviewed("2026-11-01T11:09:00Z")]
        clock = Clock(
            [
                lambda: self.put(
                    new, run=copilot_run_fixture(created="2026-11-01T11:00:10Z")
                ),
                lambda: self.put(
                    reviewed,
                    reviews=[review(1, BOT, HEAD, submitted="2026-11-01T11:09:00Z")],
                    run=copilot_run_fixture(
                        "completed", "success", created="2026-11-01T11:00:10Z"
                    ),
                ),
            ]
        )
        code, out = self.wait(clock)
        self.assertEqual(code, 0)
        lines = out.strip().splitlines()
        self.assertIn("was already over when this wait began", lines[0])
        self.assertNotIn("failed Copilot round", lines[1])
        self.assertIn("reviewing", lines[1])

    def test_a_new_failure_after_an_ignored_one_ends_the_wait(self):
        events = [ev_started("2026-11-01T10:00:30Z")]
        self.put(events, run=copilot_run_fixture("completed", "failure"))
        new = events + [
            ev_requested("2026-11-01T11:00:00Z"),
            ev_started("2026-11-01T11:00:30Z"),
        ]
        clock = Clock(
            [
                lambda: self.put(
                    new,
                    run=copilot_run_fixture(
                        "completed", "failure", created="2026-11-01T11:00:10Z"
                    ),
                )
            ]
        )
        code, out = self.wait(clock)
        self.assertEqual(code, 13)
        self.assertIn("log-failed", out)

    def test_giving_up_mentions_an_ignored_failed_round(self):
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            run=copilot_run_fixture("completed", "failure"),
        )
        code, out = self.wait(Clock([]), grace=60)
        self.assertEqual(code, 12)
        self.assertIn(
            "earlier failed round that was ignored may have been for this head", out
        )

    def test_the_time_limit_is_lifted_when_the_wait_ends_so_a_fetch_is_not_cut_short(
        self,
    ):
        self.put(
            [ev_reviewed("2026-11-01T10:09:00Z")],
            reviews=[review(1, BOT, HEAD, submitted="2026-11-01T10:09:00Z")],
        )
        gh = cr.Gh(dict(os.environ))
        out = (
            io.StringIO()
        )  # the budget is gone as soon as the "reviewed" line has been printed
        late = lambda: 10**6 if "reviewed:" in out.getvalue() else 0
        with contextlib.redirect_stdout(out):
            code = cr.wait_for_review(
                gh, "o", "r", "7", 100, 30, 240, sleep=lambda s: None, monotonic=late
            )
        self.assertEqual(code, 0)
        self.assertIsNone(gh.budget)
        self.assertEqual(gh.get("repos/o/r/pulls/7")["state"], "open")  # no WaitExpired

    def test_the_budget_is_also_cleared_when_the_wait_gives_up(self):
        self.put([])
        gh = cr.Gh(dict(os.environ))
        clock = Clock([])
        with contextlib.redirect_stdout(io.StringIO()):
            cr.wait_for_review(
                gh,
                "o",
                "r",
                "7",
                40,
                30,
                10,
                sleep=clock.sleep,
                monotonic=clock.monotonic,
            )
        self.assertIsNone(gh.budget)

    def test_gives_up_early_when_copilot_was_never_asked(self):
        self.put([])
        clock = Clock([])
        code, out = self.wait(clock, grace=90)
        self.assertEqual(code, 12)
        self.assertIn("No sign that Copilot was asked", out)
        self.assertIn("re-request", out)
        self.assertEqual(clock.sleeps, [30, 30, 30])

    def test_a_request_resets_the_grace_so_a_slow_start_is_waited_for(self):
        self.put([ev_requested("2026-11-01T10:00:00Z")])
        clock = Clock([])
        code, out = self.wait(clock, timeout=300, grace=60)
        self.assertEqual(code, 12)
        self.assertIn("Gave up after", out)
        self.assertNotIn("No sign that Copilot was asked", out)

    def test_the_time_limit_is_kept(self):
        self.put([ev_started("2026-11-01T10:00:30Z")], run=copilot_run_fixture())
        clock = Clock([])
        code, out = self.wait(clock, timeout=100, interval=30)
        self.assertEqual(code, 12)
        self.assertLessEqual(clock.now, 100)
        self.assertIn("Gave up after", out)

    def test_a_closed_pull_request_is_not_waited_for(self):
        self.put([], pr=pr_object(state="closed"))
        clock = Clock([])
        code, out = self.wait(clock)
        self.assertEqual((code, clock.sleeps), (12, []))
        self.assertIn("Not waiting", out)

    def test_a_draft_is_not_waited_for(self):
        self.put([], pr=pr_object(draft=True))
        self.assertEqual(self.wait(Clock([]))[0], 12)

    def test_no_request_starts_after_the_time_limit_and_none_can_outlast_it(self):
        gh = cr.Gh(dict(os.environ))
        gh.budget = lambda: -1
        self.set_fixture(rest={"repos/o/r/pulls/7": pr_object()})
        with self.assertRaises(cr.WaitExpired):
            gh.get("repos/o/r/pulls/7")
        self.assertEqual(self.calls(), [])
        seen = []
        real = cr.subprocess.run
        gh.budget = lambda: 5
        with mock.patch.object(
            cr.subprocess,
            "run",
            lambda *a, **kw: seen.append(kw["timeout"]) or real(*a, **kw),
        ):
            gh.get("repos/o/r/pulls/7")
        self.assertEqual(seen, [5])

    def test_a_request_is_given_no_more_time_than_the_wait_has_left(self):
        # gh is not started: a real process given 0.25 s could be cut off on a slow runner, and only the timeout
        # that is handed to it is under test.
        for left, expect in ((5, 5), (0.25, 0.25), (500, cr.GH_TIMEOUT)):
            seen: list[float] = []

            def fake_run(argv, seen=seen, **kw):
                seen.append(kw["timeout"])
                return cr.subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")

            gh = cr.Gh(dict(os.environ))
            gh.budget = lambda left=left: left
            with mock.patch.object(cr.subprocess, "run", fake_run):
                gh.get("repos/o/r/pulls/7")
            self.assertEqual(seen, [expect], left)

    def test_a_request_that_runs_out_of_the_waits_time_is_the_waits_limit_not_a_gh_failure(
        self,
    ):
        def slow(*args, **kwargs):
            raise cr.subprocess.TimeoutExpired(args[0], kwargs["timeout"])

        gh = cr.Gh(dict(os.environ))
        gh.budget = lambda: (
            0.3
        )  # a little time left, so the request is made and then cut off at the limit
        with (
            mock.patch.object(cr.subprocess, "run", slow),
            self.assertRaises(cr.WaitExpired),
        ):
            gh.get("repos/o/r/pulls/7")
        plain = cr.Gh(
            dict(os.environ)
        )  # no wait: gh itself timing out is still an error
        with mock.patch.object(cr.subprocess, "run", slow), self.assertRaises(cr.Fail):
            plain.get("repos/o/r/pulls/7")

    def test_a_timeout_that_uses_up_the_last_of_the_waits_time_is_the_waits_limit(
        self,
    ):
        def slow(*args, **kwargs):
            raise cr.subprocess.TimeoutExpired(args[0], kwargs["timeout"])

        # The request gets the whole GH_TIMEOUT (the wait had exactly that much left, or a little more and start-up
        # used the margin), so it is not "limited", but the budget is gone when it times out.
        for left in (cr.GH_TIMEOUT, cr.GH_TIMEOUT + 0.5):
            budgets = iter([left, 0, 0])
            gh = cr.Gh(dict(os.environ))
            gh.budget = lambda budgets=budgets: next(budgets)
            with (
                self.subTest(left=left),
                mock.patch.object(cr.subprocess, "run", slow),
                self.assertRaises(cr.WaitExpired),
            ):
                gh.get("repos/o/r/pulls/7")
        # Plenty of time left: gh itself timing out is still an error.
        gh = cr.Gh(dict(os.environ))
        gh.budget = lambda: 500
        with mock.patch.object(cr.subprocess, "run", slow), self.assertRaises(cr.Fail):
            gh.get("repos/o/r/pulls/7")

    def test_a_review_already_read_is_not_hidden_when_the_limit_runs_out_in_the_progress_lookups(
        self,
    ):
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            reviews=[review(1, BOT, HEAD, submitted="2026-11-01T10:09:00Z")],
        )
        gh = cr.Gh(dict(os.environ))
        gh.budget = lambda: (
            10 if len(self.calls()) < 2 else -1
        )  # the limit passes after the PR and the reviews are read
        s = cr.copilot_state(gh, "o", "r", "7")
        self.assertEqual(s["state"], "reviewed")
        asked = [c["argv"][-1] for c in self.calls()]
        self.assertEqual(
            asked, ["repos/o/r/pulls/7", "repos/o/r/pulls/7/reviews"]
        )  # no timeline, no commit date

    def test_wait_returns_the_review_it_has_when_the_limit_passes_just_after_reading_it(
        self,
    ):
        self.put(
            [ev_started("2026-11-01T10:00:30Z")],
            reviews=[review(1, BOT, HEAD, submitted="2026-11-01T10:09:00Z")],
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cr.wait_for_review(
                cr.Gh(dict(os.environ)),
                "o",
                "r",
                "7",
                100,
                30,
                240,
                sleep=lambda s: None,
                monotonic=lambda: 10**6 if len(self.calls()) >= 2 else 0,
            )
        self.assertEqual(code, 0)
        self.assertIn("reviewed: reviewed the head commit", out.getvalue())
        self.assertNotIn("Gave up", out.getvalue())

    def test_a_review_not_yet_posted_still_gets_its_progress_lookups(self):
        self.put([ev_started("2026-11-01T10:00:30Z")], run=copilot_run_fixture())
        s = self.state()
        self.assertEqual(s["state"], "reviewing")
        asked = [c["argv"][-1] for c in self.calls()]
        self.assertIn("repos/o/r/issues/7/timeline", asked)

    def test_the_time_limit_is_enforced_in_the_middle_of_a_poll(self):
        self.put([ev_started("2026-11-01T10:00:30Z")], run=copilot_run_fixture())
        ticks = iter(range(0, 100000, 100))  # every look at the clock is 100 s later
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cr.wait_for_review(
                cr.Gh(dict(os.environ)),
                "o",
                "r",
                "7",
                250,
                30,
                240,
                sleep=lambda s: None,
                monotonic=lambda: next(ticks),
            )
        self.assertEqual(code, 12)
        self.assertIn("the time limit passed during a poll", out.getvalue())
        self.assertLess(len(self.calls()), 8)  # it stopped part way through the poll

    def test_each_poll_makes_a_bounded_number_of_requests(self):
        self.put([ev_started("2026-11-01T10:00:30Z")], run=copilot_run_fixture())
        self.wait(Clock([]), timeout=70, interval=30)
        polls = len([c for c in self.calls() if c["argv"][-1] == "repos/o/r/pulls/7"])
        self.assertEqual(polls, 3)
        self.assertLessEqual(len(self.calls()) / polls, 7)
        workflows = [
            c for c in self.calls() if c["argv"][-1] == "repos/o/r/actions/workflows"
        ]
        self.assertEqual(len(workflows), 1)  # looked up once, then remembered

    def test_wait_and_fetch_print_the_review_once_it_is_there(self):
        self.put(
            [ev_started("2026-11-01T10:00:30Z"), ev_reviewed("2026-11-01T10:09:00Z")],
            reviews=[review(1, BOT, HEAD, submitted="2026-11-01T10:09:00Z")],
        )
        self.set_fixture(
            rest=dict(
                self.fixture["rest"],
                **{"repos/o/r/pulls/7/comments": [comment(11, "Copilot", review_id=1)]},
            ),
            graphql_pages=pages(thread("T1", 11)),
        )
        code, out, _ = self.run_main(
            cr, ["7", "--repo", "o/r", "--token", "TEST", "--wait", "--fetch"]
        )
        self.assertEqual(code, 0)
        self.assertIn("reviewed: reviewed the head commit", out)
        self.assertIn("# Copilot Review", out)
        self.assertIn("body 11", out)

    def test_wait_without_fetch_prints_no_review(self):
        self.put(
            [ev_reviewed("2026-11-01T10:09:00Z")],
            reviews=[review(1, BOT, HEAD, submitted="2026-11-01T10:09:00Z")],
        )
        code, out, _ = self.run_main(
            cr, ["7", "--repo", "o/r", "--token", "TEST", "--wait"]
        )
        self.assertEqual(code, 0)
        self.assertNotIn("# Copilot Review", out)

    def test_option_checks(self):
        for argv in (
            ["--fetch"],
            ["--wait", "--status"],
            ["--wait", "--timeout", "0"],
            ["--wait", "--interval", "5"],
        ):
            code, _, err = self.run_main(
                cr, ["7", "--repo", "o/r", "--token", "TEST", *argv]
            )
            self.assertEqual(code, 1, argv)
            self.assertIn("ERROR", err)


class AppToken(FakeGhCase):
    APP = "ghu_" + "a" * 36

    def setUp(self):
        super().setUp()
        (self.dir / "github").mkdir()
        (self.dir / "github" / "token").write_text(self.APP)
        patcher = mock.patch.dict(os.environ, {"N2SN_CREDS_DIR": str(self.dir)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.set_fixture(
            rest={"repos/o/r/pulls/7": pr_object(), "repos/o/r/pulls/7/reviews": []}
        )

    def used(self):
        return {c["token"] for c in self.calls() if c["argv"][:1] == ["api"]}

    def test_token_app_is_used_for_reading(self):
        code, _, err = self.run_main(
            cr, ["7", "--repo", "o/r", "--token", "app", "--status"]
        )
        self.assertEqual(code, 10, err)
        self.assertEqual(self.used(), {self.APP})
        self.assertNotIn(self.APP, err)

    def test_in_a_sandbox_the_file_is_the_default_for_reading(self):
        with mock.patch.dict(os.environ, {"BWRAP_SANDBOX": "bwopencode2"}):
            self.run_main(cr, ["7", "--repo", "o/r", "--status"])
        self.assertEqual(self.used(), {self.APP})

    def test_the_reply_script_takes_the_file_for_a_dry_run_only(self):
        with mock.patch.dict(os.environ, {"BWRAP_SANDBOX": "bwopencode2"}):
            args = cp.build_parser().parse_args(["o/r", "7", "x.md", "--dry-run"])
            env, source = cp.build_env(args.token, os.environ, dry_run=True)
            self.assertEqual(env["GH_TOKEN"], self.APP)
            env, source = cp.build_env(None, os.environ, dry_run=False)
            self.assertNotIn("GH_TOKEN", env)
            self.assertEqual(source, "gh's own login")
            with self.assertRaises(cp.Fail) as ctx:
                cp.build_env("app", os.environ, dry_run=False)
            self.assertIn("cannot be used for this step", str(ctx.exception))

    def test_listing_shows_app_for_both_scripts(self):
        _, out, _ = self.run_main(cr, ["--list-tokens"])
        self.assertIn("  app", out)
        out2, err2 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
            cp.run(cp.build_parser().parse_args(["--list-tokens"]), environ=os.environ)
        self.assertIn("  app", out2.getvalue())


class ReplyDryRun(FakeGhCase):
    def setUp(self):
        super().setUp()
        self.file = self.dir / "replies.md"

    def fixture_for(self, comments, threads=None, reviews=None, **kw):
        self.set_fixture(
            rest={
                "repos/o/r/pulls/7/reviews": reviews if reviews is not None else [],
                "repos/o/r/pulls/7/comments": comments,
                "user": {"login": "me"},
                **{f"repos/o/r/pulls/comments/{c['id']}": c for c in comments},
            },
            graphql_pages=threads or pages(),
            graphql_mutation={
                "data": {"resolveReviewThread": {"thread": {"isResolved": True}}}
            },
            post_response={"html_url": "https://github.com/o/r/pull/7#discussion_r999"},
            **kw,
        )

    def reply(self, *extra, text="## 101\nAgreed.\n", interactive=None):
        self.file.write_text(text)
        argv = ["o/r", "7", str(self.file), "--token", "TEST", *extra]
        out, err = io.StringIO(), io.StringIO()
        args = cp.build_parser().parse_args(argv)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cp.run(args, interactive=interactive)
            except cp.Fail as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def writes(self):
        return [
            c
            for c in self.calls()
            if c["argv"][:3] == ["api", "--method", "POST"]
            or any("mutation" in a for a in c["argv"])
        ]

    def test_dry_run_sends_nothing(self):
        self.fixture_for([comment(101, "Copilot")], threads=pages(thread("T1", 101)))
        code, out, _ = self.reply(
            "--dry-run", "--resolve", text="## 101 resolve\nAgreed.\n"
        )
        self.assertEqual(code, 0)
        self.assertIn("(dry run: nothing sent)", out)
        self.assertIn("1 reply(ies) checked, 0 already replied, none sent", out)
        self.assertEqual(self.writes(), [])

    def test_dry_run_needs_no_terminal_but_posting_does(self):
        self.fixture_for([comment(101, "Copilot")])
        code, _, _ = self.reply("--dry-run", interactive=False)
        self.assertEqual(code, 0)
        code, _, err = self.reply(interactive=False)
        self.assertEqual(code, 1)
        self.assertIn("needs an interactive terminal", err)
        self.assertEqual(self.writes(), [])

    def test_already_replied_is_reported_and_not_reposted(self):
        mine = comment(201, "me", reply_to=101)
        self.fixture_for([comment(101, "Copilot"), mine])
        code, out, _ = self.reply("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("ALREADY REPLIED: 1 earlier reply(ies) by me", out)
        self.assertIn("latest 2026-11-01T11:00:00Z", out)
        self.assertIn("1 already replied", out)

    def test_someone_elses_reply_does_not_count(self):
        self.fixture_for([comment(101, "Copilot"), comment(201, "alice", reply_to=101)])
        _, out, _ = self.reply("--dry-run")
        self.assertNotIn("ALREADY REPLIED", out)

    def test_replied_but_open_thread_would_be_resolved(self):
        self.fixture_for(
            [comment(101, "Copilot"), comment(201, "me", reply_to=101)],
            threads=pages(thread("T1", 101, resolved=False)),
        )
        _, out, _ = self.reply("--dry-run", text="## 101 resolve\nAgreed.\n")
        self.assertIn("the open thread would be resolved", out)

    def test_replied_and_resolved_thread_is_left_alone(self):
        self.fixture_for(
            [comment(101, "Copilot"), comment(201, "me", reply_to=101)],
            threads=pages(thread("T1", 101, resolved=True)),
        )
        _, out, _ = self.reply("--dry-run", text="## 101 resolve\nAgreed.\n")
        self.assertIn("thread already resolved", out)
        self.assertNotIn("would be resolved", out)

    def test_unknown_token_owner_stops_unless_again(self):
        self.fixture_for([comment(101, "Copilot")])
        self.fixture["rest"].pop("user")
        self.set_fixture()
        code, _, err = self.reply("--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("cannot tell whose token this is", err)
        code, _, _ = self.reply("--dry-run", "--again")
        self.assertEqual(code, 0)

    def test_pending_review_blocks(self):
        self.fixture_for(
            [comment(101, "Copilot")],
            reviews=[review(9, "me", HEAD, state="PENDING")],
        )
        code, _, err = self.reply("--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("pending review", err)

    def test_checks_on_the_target_comment(self):
        cases = {
            "a reply": comment(101, "Copilot", reply_to=5),
            "not Copilot": comment(101, "alice"),
            "another PR": comment(
                101,
                "Copilot",
                pull_request_url="https://api.github.com/repos/o/r/pulls/8",
            ),
        }
        for name, c in cases.items():
            with self.subTest(name):
                self.fixture_for([c])
                code, _, _ = self.reply("--dry-run")
                self.assertEqual(code, 1)
        self.fixture_for([comment(101, "Copilot")])
        code, _, err = self.reply("--dry-run", text="## 999\nHi.\n")
        self.assertEqual(code, 1)
        self.assertIn("comment 999 not found", err)

    def test_posting_writes_once_with_the_body_on_stdin(self):
        self.fixture_for([comment(101, "Copilot")])
        with mock.patch("builtins.input", return_value="y"):
            code, out, _ = self.reply(
                text="## 101\nAgreed: `$(rm -rf x)` stays text.\n", interactive=True
            )
        self.assertEqual(code, 0)
        self.assertIn("posted: https://github.com/o/r/pull/7#discussion_r999", out)
        self.assertIn("Done: 1 posted, 0 skipped", out)
        posts = self.writes()
        self.assertEqual(len(posts), 1)
        self.assertEqual(
            posts[0]["argv"],
            [
                "api",
                "--method",
                "POST",
                "repos/o/r/pulls/7/comments/101/replies",
                "--input",
                "-",
            ],
        )
        self.assertEqual(
            json.loads(posts[0]["stdin"]),
            {"body": "Agreed: `$(rm -rf x)` stays text."},
        )

    def test_posting_with_resolve_runs_the_mutation(self):
        self.fixture_for([comment(101, "Copilot")], threads=pages(thread("T1", 101)))
        with mock.patch("builtins.input", return_value="y"):
            code, out, _ = self.reply(
                "--resolve", text="## 101\nAgreed.\n", interactive=True
            )
        self.assertEqual(code, 0)
        self.assertIn("resolved: true", out)
        mutation = [c for c in self.writes() if c["argv"][:2] == ["api", "graphql"]]
        self.assertEqual(len(mutation), 1)
        self.assertIn("id=T1", mutation[0]["argv"])

    def test_answers_n_q_and_a(self):
        comments = [comment(101, "Copilot"), comment(102, "Copilot", line=20)]
        text = "## 101\nOne.\n\n## 102\nTwo.\n"
        self.fixture_for(comments)
        with mock.patch("builtins.input", side_effect=["n", "y"]):
            _, out, _ = self.reply(text=text, interactive=True)
        self.assertIn("   skipped", out)
        self.assertIn("Done: 1 posted, 1 skipped", out)
        with mock.patch("builtins.input", side_effect=["q"]):
            _, out, _ = self.reply(text=text, interactive=True)
        self.assertIn("Stopped.", out)
        self.assertIn("Done: 0 posted", out)
        with mock.patch("builtins.input", side_effect=["a"]) as asked:
            _, out, _ = self.reply(text=text, interactive=True)
        self.assertEqual(asked.call_count, 1)
        self.assertIn("Done: 2 posted", out)

    def test_end_of_input_stops_like_quit(self):
        self.fixture_for([comment(101, "Copilot")])
        with mock.patch("builtins.input", side_effect=EOFError):
            _, out, _ = self.reply(interactive=True)
        self.assertIn("Stopped.", out)
        self.assertEqual(self.writes(), [])

    def test_second_run_does_not_repost(self):
        self.fixture_for([comment(101, "Copilot"), comment(201, "me", reply_to=101)])
        with mock.patch("builtins.input", return_value="y") as asked:
            code, out, _ = self.reply(interactive=True)
        self.assertEqual(code, 0)
        asked.assert_not_called()
        self.assertIn("Done: 0 posted, 1 skipped (1 already replied)", out)
        self.assertEqual(self.writes(), [])

    def test_again_posts_a_second_reply(self):
        self.fixture_for([comment(101, "Copilot"), comment(201, "me", reply_to=101)])
        with mock.patch("builtins.input", return_value="y"):
            self.reply("--again", interactive=True)
        self.assertEqual(len(self.writes()), 1)

    def test_writes_are_refused_without_the_gate(self):
        self.fixture_for([comment(101, "Copilot")])
        gh = cp.Gh(dict(os.environ), allow_write=False)
        with self.assertRaises(cp.Fail):
            gh.post_reply("o/r", "7", "101", "x")
        with self.assertRaises(cp.Fail):
            gh.resolve_thread("T1")
        self.assertEqual(self.calls(), [])

    def test_reads_cannot_be_used_to_write(self):
        self.fixture_for([comment(101, "Copilot")])
        gh = cp.Gh(dict(os.environ), allow_write=True)
        with self.assertRaises(cp.Fail):
            gh.graphql_read(["-f", f"query={cp.RESOLVE_MUTATION}"])
        self.assertEqual(self.calls(), [])

    def test_token_stays_out_of_output_and_argv(self):
        self.fixture_for([comment(101, "Copilot")])
        _, out, err = self.reply("--dry-run")
        self.assertNotIn(TOKEN, out + err)
        for call in self.calls():
            self.assertFalse(any(TOKEN in a for a in call["argv"]))

    def test_unreadable_file_and_bad_arguments(self):
        code, _, err = self.run_main(
            cp,
            ["o/r", "7", str(self.dir / "missing.md"), "--dry-run", "--token", "TEST"],
        )
        self.assertEqual(code, 1)
        self.assertIn("cannot read replies file", err)
        for argv in (["bad", "7", "f"], ["o/r", "x", "f"], ["o/r"], ["--nope"]):
            with self.subTest(argv=argv):
                code, _, _ = self.run_main(cp, argv)
                self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
