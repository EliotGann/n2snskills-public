#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Post drafted replies to Copilot review comments.

FOR THE USER TO RUN in an authenticated shell. An agent must only use --dry-run:
an agent's tokens are read-only and posting needs write access.

Usage: copilot_reply.py OWNER/REPO PR_NUMBER REPLIES_FILE [OPTIONS]

--resolve       also resolve the review thread of every reply
--dry-run       check everything and show what would be posted; send nothing
                (read-only requests only, no terminal needed)
--again         post even where you already replied in that thread (by default
                such comments are skipped, so a second run does not add
                duplicate replies)
--token SUFFIX  use $GH_TOKEN_<SUFFIX> as GH_TOKEN for every gh call
--list-tokens   list available GH_TOKEN_* suffixes (names only) and exit

REPLIES_FILE format (text before the first heading is ignored):

    ## 3123456789
    Agreed. I changed X.

    ## 3123456790 resolve
    Not changed, because Y.

The heading is the id printed by copilot_review.py. Adding "resolve" to a heading
resolves just that thread; --resolve resolves them all.

Without --dry-run the script needs a terminal and asks before every post.

Writing is possible in exactly two places, both behind the same gate (not a dry
run, and an interactive terminal): one POST of a reply and one GraphQL mutation
that resolves a thread. Every other request goes through a path that refuses
anything but a GET or a plain GraphQL query.

Requires: the gh CLI, and either `gh auth login` or --token. Do not run under
`bash -x`/`set -x` tracing with --token set.

Tokens: --token SUFFIX uses $GH_TOKEN_<SUFFIX>. For a --dry-run only, --token app
(or, inside a sandbox, nothing) uses the read-only GitHub App token file. Posting
never takes that file: it needs your own `gh` login.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

# The REST API reports Copilot under two logins: review summaries come from the
# bot login, inline review comments from "Copilot". Match exactly, never by
# substring: a person's login can contain "copilot".
COPILOT_LOGINS = ("copilot-pull-request-reviewer[bot]", "Copilot")
GH_TIMEOUT = 120
REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
HEADING_RE = re.compile(r"^##[ \t]+([0-9]+)([ \t]+resolve)?[ \t]*$")
PLAIN_QUERY_RE = re.compile(r"^\s*query\b")
# gh accepts these attached to their value (--method=POST, -XPOST, --input=-) as
# well as in separate arguments, so match by prefix.
WRITE_OPTIONS = ("-X", "--method", "--input")
WRITE_WORD_RE = re.compile(r"\b(?:mutation|subscription)\b", re.IGNORECASE)

THREADS_QUERY = """
query($owner:String!,$repo:String!,$pr:Int!,$endCursor:String){
  repository(owner:$owner,name:$repo){
    pullRequest(number:$pr){
      reviewThreads(first:100,after:$endCursor){
        pageInfo{hasNextPage endCursor}
        nodes{id isResolved comments(first:1){nodes{fullDatabaseId}}}
      }
    }
  }
}
"""
RESOLVE_MUTATION = (
    "mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{isResolved}}}"
)


class Fail(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


class Parser(argparse.ArgumentParser):
    def error(self, message: str):
        print(f"ERROR: {message}", file=sys.stderr)
        raise SystemExit(1)


def is_copilot(login: str | None) -> bool:
    return (login or "") in COPILOT_LOGINS


def login_of(item: dict) -> str | None:
    return (item.get("user") or {}).get("login")


def token_names(environ=os.environ) -> list[str]:
    """Names usable with --token for a dry run: the GH_TOKEN_* suffixes, and `app` when its token file exists."""
    names = lib.github_token_suffixes(environ)
    return (
        [lib.APP_TOKEN, *names] if lib.github_token_file(environ).is_file() else names
    )


def build_env(
    suffix: str | None, environ=os.environ, dry_run: bool = False
) -> tuple[dict[str, str], str]:
    """Environment for gh and where its token came from. The value is never printed or put in argv.

    The read-only GitHub App token file is for a dry run only: posting a reply or resolving a thread needs the
    user's own login, and a read-only token would just fail (or hide that the wrong token was used).
    """
    try:
        env, source = lib.github_env(suffix, allow_file=dry_run, environ=dict(environ))
    except lib.GitHubTokenError as exc:
        raise Fail(str(exc)) from None
    if source != "gh's own login":
        print(f"# Using {source}", file=sys.stderr)
    return env, source


def check_read_only(argv: list[str]) -> None:
    """Refuse any gh command that could write. Used for every read."""
    head = argv[:2]
    if head == ["api", "graphql"]:
        queries = [a[len("query=") :] for a in argv if a.startswith("query=")]
        if len(queries) != 1:
            raise Fail("refusing a GraphQL call without exactly one query")
        if not PLAIN_QUERY_RE.match(queries[0]) or WRITE_WORD_RE.search(queries[0]):
            raise Fail(
                "refusing a GraphQL document that is not a plain read-only query"
            )
        if any(a.startswith(WRITE_OPTIONS) for a in argv[2:]):
            raise Fail("refusing a method override or a request body")
        return
    if argv[:1] == ["api"]:
        if argv[1:3] != ["--method", "GET"]:
            raise Fail("refusing gh api without --method GET")
        if any(a.startswith(WRITE_OPTIONS) for a in argv[3:]):
            raise Fail("refusing a second method or a request body")
        return
    if head == ["auth", "status"]:
        return
    raise Fail(f"refusing gh command: {' '.join(head)}")


class Gh:
    """gh wrapper. `read` refuses writes; the two write methods need allow_write."""

    def __init__(self, env: dict[str, str], allow_write: bool = False):
        self.env = env
        self.allow_write = allow_write

    def _run(
        self, argv: list[str], stdin: str | None = None
    ) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                ["gh", *argv],
                input=stdin,
                capture_output=True,
                text=True,
                env=self.env,
                timeout=GH_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise Fail(
                f"gh {' '.join(argv[:3])} timed out after {GH_TIMEOUT}s"
            ) from exc

    def _json(self, proc: subprocess.CompletedProcess, argv: list[str]):
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise Fail(f"gh {' '.join(argv[:3])} failed: {detail}")
        try:
            return json.loads(proc.stdout) if proc.stdout.strip() else None
        except json.JSONDecodeError as exc:
            raise Fail(f"gh {' '.join(argv[:3])} returned invalid JSON: {exc}") from exc

    def get(self, path: str, *, paginate: bool = False):
        argv = ["api", "--method", "GET"]
        if paginate:
            argv += ["--paginate", "--slurp", "-F", "per_page=100"]
        argv.append(path)
        check_read_only(argv)
        data = self._json(self._run(argv), argv)
        if not paginate:
            return data
        items: list = []
        for page in data or []:
            items.extend(page if isinstance(page, list) else [page])
        return items

    def graphql_read(self, argv_tail: list[str]):
        argv = ["api", "graphql", *argv_tail]
        check_read_only(argv)
        return self._json(self._run(argv), argv)

    def threads(self, repo_full: str, pr: str) -> dict[str, tuple[str, bool]]:
        """Thread id and resolved state, keyed by the id of the first comment."""
        owner, _, name = repo_full.partition("/")
        pages = self.graphql_read(
            [
                "--paginate",
                "--slurp",
                "-f",
                f"owner={owner}",
                "-f",
                f"repo={name}",
                "-F",
                f"pr={pr}",
                "-f",
                f"query={THREADS_QUERY}",
            ]
        )
        found: dict[str, tuple[str, bool]] = {}
        for page in pages or []:
            if page.get("errors"):
                raise Fail(f"GraphQL error: {str(page['errors'])[:200]}")
            nodes = page["data"]["repository"]["pullRequest"]["reviewThreads"]["nodes"]
            for node in nodes:
                first = node["comments"]["nodes"]
                if first:
                    found[str(first[0]["fullDatabaseId"])] = (
                        node["id"],
                        bool(node["isResolved"]),
                    )
        return found

    def _require_write(self) -> None:
        if not self.allow_write:
            raise Fail("internal error: a write was attempted in a dry run")

    def post_reply(self, repo_full: str, pr: str, cid: str, body: str) -> str:
        self._require_write()
        argv = [
            "api",
            "--method",
            "POST",
            f"repos/{repo_full}/pulls/{pr}/comments/{cid}/replies",
            "--input",
            "-",
        ]
        data = self._json(self._run(argv, stdin=json.dumps({"body": body})), argv)
        return str((data or {}).get("html_url", ""))

    def resolve_thread(self, thread_id: str) -> bool:
        self._require_write()
        argv = [
            "api",
            "graphql",
            "-f",
            f"id={thread_id}",
            "-f",
            f"query={RESOLVE_MUTATION}",
        ]
        data = self._json(self._run(argv), argv)
        if data.get("errors"):
            raise Fail(f"GraphQL error: {str(data['errors'])[:200]}")
        return bool(data["data"]["resolveReviewThread"]["thread"]["isResolved"])


def parse_replies(text: str, source: str) -> list[tuple[str, str, bool]]:
    """Return (comment id, body, resolve) for each '## <id>' section."""
    entries: list[list] = []
    for line in text.splitlines():
        m = HEADING_RE.match(line)
        if m:
            cid = m.group(1)
            if any(e[0] == cid for e in entries):
                raise Fail(f"duplicate comment id in {source}: {cid}")
            entries.append([cid, [], bool(m.group(2))])
        elif entries:
            entries[-1][1].append(line)
    if not entries:
        raise Fail(f"no '## <comment id>' headings found in {source}")
    result = []
    for cid, lines, resolve in entries:
        body = "\n".join(lines).strip()
        if not body:
            raise Fail(f"empty reply for comment {cid} in {source}")
        result.append((cid, body, resolve))
    return result


def preflight_env(env: dict[str, str], source: str) -> None:
    host = env.get("GH_HOST", "")
    if host and host != "github.com":
        raise Fail(
            f"GH_HOST is set to '{host}'; this script supports github.com only.\n"
            "  Unset GH_HOST (env -u GH_HOST ...) to reply on a github.com repository."
        )
    if not shutil.which("gh"):
        raise Fail("the gh CLI is not installed or not on PATH.")
    if source == "gh's own login":
        proc = subprocess.run(
            ["gh", "auth", "status", "--active", "--hostname", "github.com"],
            capture_output=True,
            text=True,
            env=env,
            timeout=GH_TIMEOUT,
            check=False,
        )
        if proc.returncode != 0:
            raise Fail(
                "gh CLI is not authenticated and no GH_TOKEN is set.\n"
                "  Run gh auth login in your own shell, or use --token <SUFFIX> (or --token app for a dry run)."
            )


def verify_comments(gh: Gh, repo: str, pr: str, ids: list[str]) -> dict[str, dict]:
    """Every id must be a top-level Copilot comment on this PR."""
    infos: dict[str, dict] = {}
    for cid in ids:
        try:
            info = gh.get(f"repos/{repo}/pulls/comments/{cid}")
        except Fail as exc:
            raise Fail(
                f"comment {cid} not found in {repo} (wrong id, or token cannot see it): {exc}"
            ) from exc
        if not str(info.get("pull_request_url", "")).endswith(f"/pulls/{pr}"):
            raise Fail(f"comment {cid} does not belong to PR #{pr}.")
        if info.get("in_reply_to_id") is not None:
            raise Fail(
                f"comment {cid} is itself a reply; use the id of the first comment in the thread."
            )
        if not is_copilot(login_of(info)):
            raise Fail(f"comment {cid} is not from Copilot ({login_of(info)}).")
        infos[cid] = info
    return infos


def earlier_replies(comments: list[dict], cid: str, me: str) -> tuple[int, str]:
    """How many replies the token's owner already posted in this thread, and the latest."""
    mine = [
        c
        for c in comments
        if str(c.get("in_reply_to_id")) == cid and me != "" and login_of(c) == me
    ]
    latest = max((c.get("created_at") or "" for c in mine), default="")
    return len(mine), latest


def summary_line(info: dict) -> str:
    line = info.get("line")
    if line is None:
        line = info.get("original_line")
    first = (info.get("body") or "").split("\n")[0][:120]
    return f"   {info.get('path')}:{'?' if line is None else line}  |  {first}"


def run(
    args: argparse.Namespace, environ=os.environ, interactive: bool | None = None
) -> int:
    if args.list_tokens:
        print("Available GH_TOKEN_* suffixes:")
        for name in token_names(environ):
            print(f"  {name}")
        if not token_names(environ):
            print("  (none found)")
        return 0
    if not (args.repo and args.pr and args.file):
        raise Fail(
            "usage: copilot_reply.py OWNER/REPO PR_NUMBER REPLIES_FILE "
            "[--resolve] [--dry-run] [--again] [--token SUFFIX] [--list-tokens]"
        )
    if not REPO_RE.match(args.repo):
        raise Fail(f"first argument must be OWNER/REPO, got: {args.repo}")
    if not re.fullmatch(r"[0-9]+", args.pr):
        raise Fail(f"PR_NUMBER must be a positive integer, got: {args.pr}")
    try:
        with open(args.file, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        raise Fail(f"cannot read replies file: {args.file} ({exc.strerror})") from exc

    if interactive is None:
        interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if not args.dry_run and not interactive:
        raise Fail(
            "posting replies needs an interactive terminal (it asks before each post).\n"
            "  Run it yourself in a shell, or add --dry-run to check the file."
        )

    env, source = build_env(args.token, environ, dry_run=args.dry_run)
    preflight_env(env, source)
    gh = Gh(env, allow_write=not args.dry_run)
    repo, pr = args.repo, args.pr
    entries = parse_replies(text, args.file)

    # A pending review makes replies fail with HTTP 422.
    reviews = gh.get(f"repos/{repo}/pulls/{pr}/reviews", paginate=True)
    pending = [str(r.get("id")) for r in reviews if r.get("state") == "PENDING"]
    if pending:
        raise Fail(
            f"you have a pending review on this PR (id: {' '.join(pending)}).\n"
            "  Replies would fail with HTTP 422. Submit or delete it on GitHub, then retry."
        )

    print(f"Checking {len(entries)} comment(s) on {repo}#{pr} ...")
    infos = verify_comments(gh, repo, pr, [e[0] for e in entries])

    # A second run adds duplicate replies, and a read-only token cannot remove them.
    # `me` is the login of the token's owner. If it cannot be determined, stop: a
    # collaborator's reply must not be taken for yours (--again skips the check).
    try:
        me = str((gh.get("user") or {}).get("login") or "")
    except Fail:
        me = ""
    if not me and not args.again:
        raise Fail(
            "cannot tell whose token this is (GET /user failed), so replies you already\n"
            "  posted cannot be found. Use a token that can read /user, or --again to skip the check."
        )
    all_comments = gh.get(f"repos/{repo}/pulls/{pr}/comments", paginate=True)

    need_threads = args.resolve or any(e[2] for e in entries)
    threads = gh.threads(repo, pr) if need_threads else {}

    posted = skipped = answered = 0
    answer_all = False
    for idx, (cid, body, resolve_flag) in enumerate(entries):
        do_resolve = args.resolve or resolve_flag
        marker = " [will resolve thread]" if do_resolve else ""
        print()
        print(f"── comment {cid} ({idx + 1}/{len(entries)}){marker}")
        print(summary_line(infos[cid]))
        print("── reply:")
        for line in body.split("\n"):
            print(f"   {line}")

        # A comment you already replied to gets no second reply (--again overrides),
        # but a requested resolution still runs if the thread is open.
        skip_post = False
        n_earlier, latest = earlier_replies(all_comments, cid, me)
        if n_earlier > 0 and not args.again:
            print(
                f"   ALREADY REPLIED: {n_earlier} earlier reply(ies) by {me or 'someone else'} "
                f"in this thread, latest {latest}. Not posting again (--again overrides)."
            )
            answered += 1
            skip_post = True

        entry = None
        thread_resolved: bool | None = None
        if do_resolve:
            entry = threads.get(cid)
            if entry is None:
                print(f"   WARNING: no review thread found for {cid}", file=sys.stderr)
            else:
                thread_resolved = entry[1]

        # Nothing left to do: replied already, and no open thread to resolve.
        if skip_post and thread_resolved is not False:
            if thread_resolved is True:
                print("   thread already resolved")
            skipped += 1
            continue

        if args.dry_run:
            if skip_post:
                print(
                    "   (dry run: no reply to post; the open thread would be resolved)"
                )
            else:
                print("   (dry run: nothing sent)")
            continue

        if not answer_all:
            if skip_post:
                prompt = (
                    "Resolve this thread (reply already posted)? "
                    "[y]es / [n]o / [a]ll remaining / [q]uit: "
                )
            else:
                prompt = "Post this reply? [y]es / [n]o / [a]ll remaining / [q]uit: "
            try:
                answer = input(prompt).strip().lower()
            except EOFError:
                answer = "q"
            if answer == "a":
                answer_all = True
            elif answer == "q":
                print("Stopped.")
                break
            elif answer != "y":
                print("   skipped")
                skipped += 1
                continue

        if not skip_post:
            print(f"   posted: {gh.post_reply(repo, pr, cid, body)}")
            posted += 1

        if do_resolve:
            if entry is None:
                print(
                    f"   WARNING: no review thread found for {cid}; not resolved",
                    file=sys.stderr,
                )
            elif thread_resolved:
                print("   thread already resolved")
            else:
                print(f"   resolved: {str(gh.resolve_thread(entry[0])).lower()}")

    print()
    if args.dry_run:
        print(
            f"Dry run complete: {len(entries)} reply(ies) checked, {answered} already replied, none sent."
        )
    else:
        print(f"Done: {posted} posted, {skipped} skipped ({answered} already replied).")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = Parser(prog="copilot_reply.py", allow_abbrev=False)
    p.add_argument("repo", nargs="?", metavar="OWNER/REPO")
    p.add_argument("pr", nargs="?", metavar="PR_NUMBER")
    p.add_argument("file", nargs="?", metavar="REPLIES_FILE")
    p.add_argument("--resolve", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--again", action="store_true")
    p.add_argument("--token", metavar="SUFFIX")
    p.add_argument("--list-tokens", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except Fail as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
