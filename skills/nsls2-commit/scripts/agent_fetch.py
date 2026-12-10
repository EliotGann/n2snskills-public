#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Fetch a GitHub remote into its remote-tracking refs with the read-only token.

Usage: agent_fetch.py REPO_PATH REMOTE

Brings refs/remotes/REMOTE/* up to date from the GitHub repository that REMOTE
fetches from, over HTTPS with the read-only GitHub App token file (the sandbox
has no SSH), and removes the ones whose branch was deleted on GitHub. Nothing
else changes: no local branch, tag, index, working tree, FETCH_HEAD or cookie
file. If the remote pushes somewhere else, it says so.

The token can only go to a verified https://github.com:

- REMOTE must be a github.com URL (SSH or HTTPS) naming OWNER/REPO, and the
  fetch uses https://github.com/OWNER/REPO.git, never the remote's own URL.
- No inherited configuration can change where or how git connects: the system
  and global git config files are not read, the environment is rebuilt from a
  short list (no GIT_*, SSL or CA variable, no tracing, a HOME that does not
  exist, so no .netrc), and a clone whose config (local, worktree or included) has any
  http.*, url.*, credential.*, protocol.*, include or core proxy, askpass or
  ssh setting is refused.
- TLS verification is on and only https is allowed, so no rewrite or redirect
  can reach SSH, a file or another transport.
- The only credential helper is this script, scoped to https://github.com, and
  it answers only a `get` for protocol https and host github.com, so a proxy, a
  redirect to another host or any other request gets nothing.
- Hooks, automatic maintenance and submodule recursion are off, no cookie file
  is read or written (cookies live only for the one connection), and git may
  not prompt.

The token is read from the file when git asks and goes to git on a pipe: never
on a command line, in the URL, in git config or in the output. Neither a
refused remote URL nor a refused setting's name is printed, and URLs with
credentials in git's messages are redacted.

Exit 0 fetched, 1 the fetch failed, 2 refused before the network fetch (only
local git commands ran). When the repository and remote exist, the last line is
a plain fetch for the user to run on the host.

agent_fetch.py --git-credential-helper OPERATION is the credential helper
itself; git runs it.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
from n2sn_skills import github_token_file, read_github_token

HOST = "github.com"
HELPER_FLAG = "--git-credential-helper"
# git@github.com:OWNER/REPO(.git), ssh://git@github.com/OWNER/REPO(.git), https://github.com/OWNER/REPO(.git)
REMOTE_URL = re.compile(
    r"^(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/)"
    r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/(?P<repo>[A-Za-z0-9._-]+?)(?:\.git)?/?$"
)
REMOTE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
# The only variables the git child gets from this process's environment. An ordinary CONNECT proxy may come through:
# TLS still runs end to end with github.com and is verified against the system's certificates.
KEEP_ENV = (
    "PATH",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "XDG_RUNTIME_DIR",
    "N2SN_CREDS_DIR",
    "HTTPS_PROXY",
    "https_proxy",
    "NO_PROXY",
    "no_proxy",
)
PROXY_VARS = ("HTTPS_PROXY", "https_proxy")
# Settings in the clone's own config that could change where or how the fetch connects or authenticates.
UNSAFE_LOCAL = re.compile(
    r"^(?:http|https|url|credential|protocol|include|includeif|trace2)\.|"
    r"^core\.(?:askpass|gitproxy|sshcommand)$",
    re.IGNORECASE,
)


def credential(operation: str, stdin=sys.stdin, stdout=sys.stdout) -> int:
    """The credential helper: the token for a `get` of https://github.com, nothing for anything else."""
    if operation != "get":
        return 0  # store and erase: nothing is kept, so nothing to do
    fields: dict[str, str] = {}
    for line in stdin:
        line = line.rstrip("\n")
        if not line:
            break
        key, _, value = line.partition("=")
        fields[key] = value
    if fields.get("protocol") != "https" or fields.get("host") != HOST:
        return 0
    token = read_github_token(github_token_file())
    if not token:
        return 0
    stdout.write(f"username=x-access-token\npassword={token}\n")
    return 0


def github_repo(url: str) -> str | None:
    """OWNER/REPO for a github.com remote URL, or None."""
    m = REMOTE_URL.match(url.strip())
    return f"{m['owner']}/{m['repo']}" if m else None


# A HOME that does not exist (only root could create it), so libcurl finds no ~/.netrc and git no home file.
NO_HOME = "/nonexistent-agent-fetch-home"
# scheme://anything@ in git's messages: a proxy or remote URL with credentials in it.
USERINFO = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/\s]+@", re.IGNORECASE)


def redact(text: str) -> str:
    """Remove credentials from git's messages: the user part of every proxy variable passed to git, whatever its
    form (curl repeats a malformed proxy string as it was given), then any scheme://userinfo@ up to the last @
    before the host, so a password that holds an @ goes as a whole."""
    for name in PROXY_VARS:
        value = os.environ.get(name, "")
        if "@" in value:
            userinfo = value.rsplit("@", 1)[0].split("://", 1)[-1]
            if userinfo:
                text = text.replace(userinfo, "REDACTED")
    return USERINFO.sub(r"\1REDACTED@", text)


def child_env() -> dict[str, str]:
    """A fresh environment: the KEEP_ENV variables, no HOME, no system or global git config, https only, no
    prompts."""
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
    env.update(
        HOME=NO_HOME,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_ALLOW_PROTOCOL="https",
        GIT_TERMINAL_PROMPT="0",
        GCM_INTERACTIVE="never",
    )
    return env


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
        env=child_env(),
    )


def config_args() -> list[str]:
    """The -c options of the fetch: one helper (this script) for https://github.com, verified https only."""
    helper = f"!{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))} {HELPER_FLAG}"
    pairs = [
        "credential.helper=",
        f"credential.https://{HOST}.helper=",
        f"credential.https://{HOST}.helper={helper}",
        "credential.interactive=false",
        "http.extraHeader=",
        "http.sslVerify=true",
        "http.cookieFile=",
        "http.saveCookies=false",
        "protocol.allow=never",
        "protocol.https.allow=always",
        "core.hooksPath=/dev/null",
        "core.fsmonitor=false",
        "maintenance.auto=false",
        "gc.auto=0",
    ]
    return [arg for pair in pairs for arg in ("-c", pair)]


def push_repos(repo: Path, remote: str) -> set[str]:
    """OWNER/REPO of every push URL of the remote (a URL that is not on GitHub counts as "another host")."""
    out = git(repo, "remote", "get-url", "--push", "--all", remote)
    return {
        github_repo(u) or "another host" for u in out.stdout.splitlines() if u.strip()
    }


def host_command(repo: Path, remote: str) -> str:
    return shlex.join(["git", "-C", str(repo), "fetch", remote])


def refs(repo: Path, remote: str) -> set[str]:
    out = git(
        repo,
        "for-each-ref",
        "--format=%(objectname) %(refname)",
        f"refs/remotes/{remote}/",
    )
    return set(out.stdout.splitlines())


def fetch(repo_path: str, remote: str) -> int:
    repo = Path(repo_path).expanduser()
    if not REMOTE_NAME.match(remote):
        print(f"error: {remote!r} is not a remote name; refused.", file=sys.stderr)
        return 2
    url = git(repo, "remote", "get-url", remote)
    if url.returncode != 0:
        print(
            f"error: {repo} has no remote {remote!r} (or is not a git repository); refused.",
            file=sys.stderr,
        )
        return 2
    slug = github_repo(url.stdout)
    if not slug:
        # The URL is not printed: a refused URL may hold a password or token of its own.
        print(
            f"error: remote {remote!r} is not a github.com repository named OWNER/REPO; the token is only ever "
            f"sent to github.com. Ask the user to run on the host:\n  {host_command(repo, remote)}",
            file=sys.stderr,
        )
        return 2
    # Every scope git will read here (local, worktree and included files; system and global are off). Only the
    # setting's section is reported: a key name such as url.https://user:pw@host/.insteadOf can hold credentials.
    local = git(repo, "config", "--name-only", "--list")
    unsafe = sorted(
        {
            k.split(".", 1)[0].lower()
            for k in local.stdout.split()
            if UNSAFE_LOCAL.match(k)
        }
    )
    if local.returncode != 0 or unsafe:
        print(
            "error: this clone's own git config has settings that could change where or how the fetch connects "
            f"({', '.join(s + ' settings' for s in unsafe) or 'config not readable'}); refused. Ask the user to run "
            "on the host:\n"
            f"  {host_command(repo, remote)}",
            file=sys.stderr,
        )
        return 2
    before = refs(repo, remote)
    cmd = [
        "git",
        "-C",
        str(repo),
        *config_args(),
        "fetch",
        "--no-tags",
        "--no-recurse-submodules",
        "--no-write-fetch-head",
        "--no-auto-maintenance",
        "--prune",
        "--no-prune-tags",
        f"https://{HOST}/{slug}.git",
        f"+refs/heads/*:refs/remotes/{remote}/*",
    ]
    res = subprocess.run(
        cmd, capture_output=True, text=True, check=False, env=child_env()
    )
    sys.stderr.write(redact(res.stderr))
    if res.returncode != 0:
        print(
            f"error: the fetch of {slug} failed (exit {res.returncode}). The token may be missing or expired, or "
            f"the GitHub App is not installed for {slug.split('/')[0]}. Ask the user to run on the host:\n"
            f"  {host_command(repo, remote)}",
            file=sys.stderr,
        )
        return 1
    after = refs(repo, remote)
    changed = sorted(after - before)
    gone = sorted(
        {line.split(" ", 1)[1] for line in before}
        - {line.split(" ", 1)[1] for line in after}
    )
    print(
        f"fetched {slug} into refs/remotes/{remote}/: {len(changed)} ref(s) new or moved, "
        f"{len(gone)} removed (deleted on GitHub)"
    )
    for line in changed:
        print(f"  {line}")
    for name in gone:
        print(f"  removed {name}")
    push = push_repos(repo, remote)
    if push and push != {slug}:
        print(
            f"note: {remote} pushes to {', '.join(sorted(push))}, not {slug}: these refs describe {slug} and say "
            "nothing about what was pushed"
        )
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == HELPER_FLAG:
        return credential(argv[1])
    if len(argv) != 2 or argv[0].startswith("-"):
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    return fetch(argv[0], argv[1])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
