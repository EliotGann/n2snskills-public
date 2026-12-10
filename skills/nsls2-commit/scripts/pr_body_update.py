#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Update the body of an open pull request, but only if nobody edited it since the agent read it.

Usage: pr_body_update.py OWNER/REPO NUMBER CURRENT NEW [--title TITLE]

CURRENT is the live body as the agent saved it, with
`gh pr view NUMBER -R OWNER/REPO --json body --jq .body`. NEW is the body to
put in its place. The script reads the live body again, the same way, and:

- if GH_HOST names a host other than github.com, it refuses (gh would act on a
  pull request there);
- if CURRENT is empty, the read that saved it failed: nothing is changed;
- if it is not byte for byte CURRENT, someone edited it since: nothing is
  changed, the difference is printed, and it exits 3;
- if NEW is the live body (ignoring newlines at the end) and there is no
  --title, there is nothing to do;
- otherwise it runs `gh pr edit NUMBER -R OWNER/REPO --body-file NEW`, with
  `--title=TITLE` when one is given.

This is the user's command: it writes to GitHub with the user's own `gh` login,
so it takes no token and refuses to run inside the agent sandbox.

The check is best effort, not a lock. The read and the edit are two requests, and
`gh pr edit` cannot make the write depend on the old body, so a body saved on
GitHub in the moment between them is overwritten and the script still reports
success. The window is short, but on a pull request that other people edit, tell
them before you run it.

Exit 0 done (or nothing to do), 2 refused before any request (bad arguments,
missing file, an empty NEW, GH_HOST set to another host, or running in the sandbox), 3 the body changed on
GitHub since it was read, any other number is the failing `gh` command's.
"""

from __future__ import annotations

import argparse
import difflib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
GH_TIMEOUT = 60


class Refused(Exception):
    """Stop before any request, with a message for the user."""


def read_file(path: str, what: str) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise Refused(f"cannot read the {what} file {path}: {exc.strerror}") from exc


def run_gh(gh: str, args: list[str]) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            [gh, *args], capture_output=True, timeout=GH_TIMEOUT, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise Refused(f"gh {args[0]} {args[1]} timed out after {GH_TIMEOUT}s") from exc


def show(data: bytes) -> list[str]:
    return data.decode("utf-8", errors="replace").splitlines(keepends=True)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="pr_body_update.py",
        description="Update a pull request body only if it is unchanged since it was read.",
    )
    parser.add_argument("repo", metavar="OWNER/REPO")
    parser.add_argument("number")
    parser.add_argument("current", help="the live body as it was read and saved")
    parser.add_argument("new", help="the body to put in its place")
    parser.add_argument("--title", help="also set the title")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        return update(args)
    except Refused as exc:
        print(f"pr_body_update: {exc}", file=sys.stderr)
        return 2


def update(args: argparse.Namespace) -> int:
    if os.environ.get("BWRAP_SANDBOX"):
        raise Refused(
            "this writes to GitHub and is for the user's own shell on the host, not the agent sandbox"
        )
    host = os.environ.get("GH_HOST", "")
    if host and host != "github.com":
        raise Refused(
            f"GH_HOST is set to '{host}', and gh would then read and edit a pull request on that host; "
            "this script supports github.com only (run it with env -u GH_HOST)"
        )
    if not REPO_RE.match(args.repo):
        raise Refused("the repository must look like OWNER/REPO")
    if not re.fullmatch(r"[0-9]+", args.number):
        raise Refused("the pull request number must be digits")
    if args.title is not None and not args.title.strip():
        raise Refused("the title is empty")
    current = read_file(args.current, "current")
    if not current:
        raise Refused(
            "the saved copy is empty, so the read that saved it probably failed "
            "(even an empty pull request body is saved as a newline)"
        )
    new = read_file(args.new, "new")
    if not new.strip():
        raise Refused("the new body is empty, so it would clear the pull request body")
    gh = shutil.which("gh")
    if gh is None:
        raise Refused("gh is not installed or not on PATH")

    view = run_gh(
        gh,
        ["pr", "view", args.number, "-R", args.repo, "--json", "body", "--jq", ".body"],
    )
    if view.returncode != 0:
        sys.stderr.buffer.write(view.stderr)
        print(
            "pr_body_update: could not read the pull request body; nothing was changed",
            file=sys.stderr,
        )
        return view.returncode or 1
    live = view.stdout

    if live != current:
        print(
            "The body changed on GitHub since it was read, so nothing was changed.\n"
            "Ask the agent to read it again. What changed (saved copy to live):",
            file=sys.stderr,
        )
        sys.stderr.writelines(
            difflib.unified_diff(show(current), show(live), "read", "live")
        )
        return 3

    edit = ["pr", "edit", args.number, "-R", args.repo]
    if new.rstrip(b"\r\n") != live.rstrip(b"\r\n"):
        edit += ["--body-file", args.new]
    elif args.title is None:
        print(
            f"Nothing to change: the body of {args.repo}#{args.number} already is the new body."
        )
        return 0
    if args.title is not None:
        edit.append(f"--title={args.title}")
    done = run_gh(gh, edit)
    sys.stdout.buffer.write(done.stdout)
    sys.stderr.buffer.write(done.stderr)
    if done.returncode != 0:
        return done.returncode
    print(f"Updated {args.repo}#{args.number}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
