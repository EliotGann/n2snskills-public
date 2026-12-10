#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Run `gh` with a GitHub token from the session, so the command line holds no token.

Usage: gh.py [--token SUFFIX|app] GH_ARGUMENTS...

--token SUFFIX  use $GH_TOKEN_<SUFFIX> as GH_TOKEN, or `app` for the read-only
                GitHub App token file (the value goes only into the environment
                of the gh process)

Without --token it uses an existing GH_TOKEN, then (inside a sandbox) the App
token file if one is mounted, then gh's own login. Everything else is passed to
gh unchanged and gh's exit code is returned. The token decides what may be
written; this script adds no checks.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib


def main(argv: list[str]) -> int:
    suffix = None
    if argv[:1] == ["--token"]:
        if len(argv) < 2:
            print("--token needs a value: SUFFIX or app", file=sys.stderr)
            return 2
        suffix, argv = argv[1], argv[2:]
    try:
        env, _ = lib.github_env(suffix)
    except lib.GitHubTokenError as exc:
        print(exc, file=sys.stderr)
        return 1
    os.execvpe("gh", ["gh", *argv], env)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
