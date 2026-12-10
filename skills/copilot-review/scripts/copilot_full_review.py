#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Ask GitHub Copilot to review a whole repository, which it does not do on its own.

Copilot reviews a pull request's diff. To make it read every file, this script
opens a pull request in which every file is new: one commit with the files taken
out, one with them put back, pushed as two throwaway branches.

FOR THE USER TO RUN in an authenticated shell. An agent may only use --dry-run:
it pushes branches and opens pull requests, which the agent's read-only tokens
cannot do.

Usage:
    copilot_full_review.py [-C REPO_DIR] start [--dry-run] [--paths PATH ...]
                           [--exclude GLOB ...] [--ref REF] [--remote REMOTE]
                           [--max-lines N]
    copilot_full_review.py [-C REPO_DIR] cleanup [NUMBER ...] [--remote REMOTE]

start       Reviews the default branch of the repository (upstream if the clone
            has one, otherwise origin), or --ref. The files are the whole tree,
            or only --paths (files or directories), minus lock files, images
            and --exclude patterns. If they are more than --max-lines lines
            (a rough guide: Copilot's own limit is not published) they are
            split by top-level directory into several pull requests. It shows
            what it will do and asks once. For each part it builds the two
            commits without touching your working tree or index (signed if
            commit.gpgsign is on), pushes them to --remote (default origin),
            opens a pull request there and asks Copilot to review it.
            --dry-run only lists the parts and needs nothing but git.
cleanup     Closes the pull requests this script opened (all of them, or the
            numbers given) and deletes their branches.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PREFIX = "copilot-full-review/"
TITLE = "DO NOT MERGE: full Copilot review"
MAX_LINES = 6000
SKIP = (
    "*.lock",
    "package-lock.json",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.svg",
    "*.ico",
    "*.webp",
    "*.pdf",
    "*.min.js",
    "*.min.css",
)
GH_TIMEOUT = 120
URL_RE = re.compile(
    r"^(?:(?:https?|ssh|git)://(?:[^@/]+@)?|[^@/:\s]+@)github\.com[:/]([^/]+)/(.+?)(?:\.git)?/?$"
)
FIELDS = "number,title,headRefName,baseRefName,state"


class Refused(Exception):
    """Stop with a message for the user."""


def git(
    repo: str, *args: str, input: str | None = None, env: dict | None = None
) -> str:
    proc = subprocess.run(
        ["git", "-C", repo, *args],
        input=input,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise Refused(f"git {args[0]} failed: {proc.stderr.strip()}")
    return proc.stdout


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise Refused(f"gh {args[0]} {args[1]} timed out after {GH_TIMEOUT}s") from exc
    if check and proc.returncode != 0:
        raise Refused(f"gh {args[0]} {args[1]} failed: {proc.stderr.strip()}")
    return proc


def default_ref(repo: str) -> str:
    for remote in ("upstream", "origin"):
        for name in ("HEAD", "main", "master"):
            try:
                return git(
                    repo, "rev-parse", "--abbrev-ref", f"{remote}/{name}"
                ).strip()
            except Refused:
                continue
    raise Refused(
        "cannot tell the default branch: pass --ref, for example --ref origin/main"
    )


def config(repo: str, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", repo, "config", "--get", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip()


def repo_slug(repo: str, remote: str) -> str:
    pushes = git(repo, "remote", "get-url", "--push", "--all", remote).split()
    if len(pushes) != 1:
        raise Refused(
            f"remote {remote} has {len(pushes)} push URLs, and a push goes to all of them: use a remote with one"
        )
    url = config(repo, f"remote.{remote}.pushurl") or config(
        repo, f"remote.{remote}.url"
    )
    match = URL_RE.search(url)
    if not match:
        raise Refused(
            f"remote {remote} is not a github.com repository: {url or 'no such remote'}"
        )
    return f"{match[1]}/{match[2]}"


def selected(files: list[str], paths: list[str], skip: list[str]) -> list[str]:
    def wanted(path: str) -> bool:
        if paths and not any(
            path == p or path.startswith(p.rstrip("/") + "/") for p in paths
        ):
            return False
        name = path.rsplit("/", 1)[-1]
        return not any(
            fnmatch.fnmatch(path, s) or fnmatch.fnmatch(name, s) for s in skip
        )

    return [f for f in files if wanted(f)]


def split(counts: dict[str, int], max_lines: int) -> list[list[str]]:
    """Group files by top-level directory, then fill parts in name order up to max_lines."""
    groups: dict[str, list[str]] = {}
    for path in sorted(counts):
        groups.setdefault(path.split("/", 1)[0] if "/" in path else ".", []).append(
            path
        )
    parts: list[list[str]] = []
    used = 0
    for files in groups.values():
        size = sum(counts[f] for f in files)
        if parts and used + size <= max_lines:
            parts[-1].extend(files)
            used += size
        else:
            parts.append(list(files))
            used = size
    return parts


def label(part: list[str]) -> str:
    names = sorted({p.split("/", 1)[0] for p in part if "/" in p})
    return ", ".join(
        names + ["files in the top directory"] * any("/" not in p for p in part)
    )


def build(repo: str, sha: str, files: list[str], sign: bool) -> tuple[str, str]:
    """Two commits that differ by exactly `files`, made with a scratch index: nothing in the work tree changes."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": f"{tmp}/index"}
        git(repo, "read-tree", sha, env=env)
        git(
            repo,
            "update-index",
            "--force-remove",
            "-z",
            "--stdin",
            input="\0".join(files) + "\0",
            env=env,
        )
        empty = git(repo, "write-tree", env=env).strip()
    full = git(repo, "rev-parse", f"{sha}^{{tree}}").strip()
    flags = ["-S"] if sign else []
    base = git(
        repo,
        "commit-tree",
        empty,
        "-p",
        sha,
        "-m",
        "chore: files taken out for a full-repository Copilot review (do not merge)",
        *flags,
    ).strip()
    head = git(
        repo,
        "commit-tree",
        full,
        "-p",
        base,
        "-m",
        "chore: files put back for a full-repository Copilot review (do not merge)",
        *flags,
    ).strip()
    return base, head


def refuse_in_sandbox() -> None:
    if os.environ.get("BWRAP_SANDBOX"):
        raise Refused(
            "this pushes branches and opens pull requests: it is for your own shell on the host, "
            "not the agent sandbox (use --dry-run here)"
        )
    if (host := os.environ.get("GH_HOST", "")) and host != "github.com":
        raise Refused(
            f"GH_HOST is set to '{host}'; this supports github.com only (run it with env -u GH_HOST)"
        )
    if not shutil.which("gh"):
        raise Refused("gh is not installed or not on PATH")


def need_terminal() -> None:
    if not sys.stdin.isatty():
        raise Refused("this asks for confirmation and needs a terminal")


def confirm(question: str, stopped: str) -> None:
    need_terminal()
    if input(f"{question} Type y to go ahead: ").strip().lower() not in ("y", "yes"):
        raise Refused(stopped)


def start(args: argparse.Namespace) -> int:
    if not args.dry_run:
        refuse_in_sandbox()
        need_terminal()
    repo = args.C
    ref = args.ref or default_ref(repo)
    full = git(repo, "rev-parse", "--symbolic-full-name", ref).strip()
    if not args.dry_run and full.startswith("refs/remotes/"):
        git(repo, "fetch", "--quiet", full.split("/")[2])
    sha = git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    tree = git(repo, "ls-tree", "-r", "-z", "--name-only", sha).split("\0")[:-1]
    files = selected(tree, args.paths, [*SKIP, *args.exclude])
    counts = dict.fromkeys(files, 0)
    for line in git(repo, "grep", "-I", "-c", "", sha).splitlines():
        path, _, count = line.removeprefix(sha + ":").rpartition(":")
        if path in counts:
            counts[path] = int(count)
    if not files:
        raise Refused("no files to review: check --paths and --exclude")
    parts = split(counts, args.max_lines)
    slug = repo_slug(repo, args.remote)
    print(
        f"Reviewing {ref} at {sha[:7]}: {len(files)} files, {sum(counts.values())} lines, in {len(parts)} pull request(s) in {slug}"
    )
    for n, part in enumerate(parts, 1):
        size = sum(counts[f] for f in part)
        over = (
            f"  (over the guide of {args.max_lines} lines: Copilot may skip files)"
            if size > args.max_lines
            else ""
        )
        print(f"  {n}. {label(part)}: {len(part)} files, {size} lines{over}")
    if args.dry_run:
        return 0
    confirm(
        f"Open {len(parts)} pull request(s) in {slug}?",
        "stopped, nothing was pushed or opened",
    )
    sign = config(repo, "--type=bool", "commit.gpgsign") == "true"
    again = shlex.join(
        [
            str(Path(__file__).resolve()),
            "-C",
            str(Path(repo).resolve()),
            "cleanup",
            "--remote",
            args.remote,
        ]
    )
    numbers = []
    for n, part in enumerate(parts, 1):
        base, head = build(repo, sha, part, sign)
        names = (f"{PREFIX}{base[:7]}-base", f"{PREFIX}{base[:7]}")
        git(
            repo,
            "push",
            "--quiet",
            args.remote,
            f"{base}:refs/heads/{names[0]}",
            f"{head}:refs/heads/{names[1]}",
        )
        title = (
            TITLE if len(parts) == 1 else f"{TITLE} ({n}/{len(parts)}: {label(part)})"
        )
        body = (
            f"Full-repository review of {ref} at {sha[:7]}. Every file below is shown as new so that Copilot reads all of it, not just a diff.\n\n"
            f"Files: {label(part)}\n\nDo not merge. Close it and delete its branches with:\n\n"
            f"    {again}"
        )
        try:
            url = gh(
                "pr",
                "create",
                "--repo",
                slug,
                "--base",
                names[0],
                "--head",
                names[1],
                "--title",
                title,
                "--body",
                body,
            ).stdout.strip()
        except Refused as exc:
            gone = subprocess.run(
                ["git", "-C", repo, "push", "--quiet", args.remote, "--delete", *names],
                capture_output=True,
                check=False,
            )
            raise Refused(
                f"{exc}\n  The branches {', '.join(names)} "
                + (
                    "were deleted again."
                    if gone.returncode == 0
                    else f"are still on {args.remote}: delete them with git push {args.remote} --delete {' '.join(names)}"
                )
            ) from exc
        problem = ""
        try:
            gh("pr", "edit", url, "--add-reviewer", "@copilot")
        except Refused as exc:
            problem = str(exc)
        numbers.append(url.rsplit("/", 1)[-1])
        print(
            f"{url}\n  "
            + (
                "Copilot has been asked to review it."
                if not problem
                else f"Could not ask Copilot ({problem}). Open the link, click Reviewers, choose Copilot."
            )
        )
    print(
        f"\nCopilot usually takes 3 to 10 minutes. Pull requests: {', '.join(numbers)}. When you are done: {again}"
    )
    return 0


def cleanup(args: argparse.Namespace) -> int:
    refuse_in_sandbox()
    repo = args.C
    slug = repo_slug(repo, args.remote)
    if args.numbers:
        found = [
            json.loads(gh("pr", "view", n, "--repo", slug, "--json", FIELDS).stdout)
            for n in args.numbers
        ]
    else:
        found = json.loads(
            gh(
                "pr",
                "list",
                "--repo",
                slug,
                "--state",
                "all",
                "--limit",
                "200",
                "--search",
                f'"{TITLE}" in:title',
                "--json",
                FIELDS,
            ).stdout
        )
    ours = [
        p
        for p in found
        if p["headRefName"].startswith(PREFIX)
        and p["baseRefName"].startswith(PREFIX)
        and p["title"].startswith(TITLE)
        and p["state"] != "MERGED"
    ]
    for number in args.numbers:
        if not any(str(p["number"]) == number for p in ours):
            raise Refused(
                f"#{number} is not a pull request opened by this script in {slug}, or it was merged"
            )
    remote_branches = {
        line.split("refs/heads/", 1)[1]
        for line in git(
            repo,
            "ls-remote",
            "--heads",
            git(repo, "remote", "get-url", "--push", args.remote).strip(),
            f"refs/heads/{PREFIX}*",
        ).splitlines()
    }
    ours = [
        p
        for p in ours
        if p["state"] == "OPEN"
        or {p["headRefName"], p["baseRefName"]} & remote_branches
    ]
    if not ours:
        print(f"Nothing to clean up in {slug}.")
        return 0
    for p in ours:
        print(f"  #{p['number']} {p['title']} ({p['state'].lower()})")
    confirm(
        f"Close these {len(ours)} pull request(s) in {slug} and delete their branches?",
        "stopped, nothing was changed",
    )
    for p in ours:
        if p["state"] == "OPEN":
            gh("pr", "close", str(p["number"]), "--repo", slug)
    stale = sorted(
        {b for p in ours for b in (p["headRefName"], p["baseRefName"])}
        & remote_branches
    )
    if stale:
        git(repo, "push", "--quiet", args.remote, "--delete", *stale)
    print("Closed, and branches deleted.")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="copilot_full_review.py",
        description="Ask Copilot to review a whole repository.",
    )
    parser.add_argument(
        "-C",
        default=".",
        metavar="REPO_DIR",
        help="the repository (default: the current directory)",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("start")
    go.add_argument(
        "--dry-run",
        action="store_true",
        help="list what would be reviewed; change nothing",
    )
    go.add_argument(
        "--paths",
        nargs="+",
        default=[],
        metavar="PATH",
        help="review only these files or directories",
    )
    go.add_argument(
        "--exclude",
        nargs="+",
        default=[],
        metavar="GLOB",
        help=f"also skip these (always skipped: {' '.join(SKIP)})",
    )
    go.add_argument(
        "--ref",
        help="what to review (default: the default branch of upstream or origin)",
    )
    go.add_argument(
        "--max-lines",
        type=int,
        default=MAX_LINES,
        help="split into several pull requests above this many lines",
    )
    go.set_defaults(run=start)
    clean = sub.add_parser("cleanup")
    clean.add_argument(
        "numbers",
        nargs="*",
        metavar="NUMBER",
        help="pull requests to close (default: all of this script's)",
    )
    clean.set_defaults(run=cleanup)
    for p in (go, clean):
        p.add_argument(
            "--remote",
            default="origin",
            help="where the branches and pull requests go (default: origin)",
        )
    try:
        args = parser.parse_args(argv)
        return args.run(args)
    except Refused as exc:
        print(f"copilot_full_review: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
