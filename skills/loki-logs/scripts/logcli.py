#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Run `logcli` against the NSLS-II Loki: the address and the token file come from the site file, so the command
line holds neither.

Usage: logcli.py [--target main|putlog|bluesky|tiled|agents] LOGCLI_ARGUMENTS...

Every LOKI_* setting that carries credentials or redirects requests is dropped from the environment, and
--addr and --bearer-token-file are always set, so an inherited LOKI_ADDR cannot receive the token.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_lib"))
import n2sn_skills as lib

URL_KEYS = {
    "main": "LOKI_URL",
    "putlog": "LOKI_PUTLOG_URL",
    "bluesky": "LOKI_BLUESKY_URL",
    "tiled": "LOKI_TILED_URL",
    "agents": "LOKI_AGENTS_URL",
}
DROPPED = (
    "LOKI_BEARER_TOKEN",
    "LOKI_AUTH_HEADER",
    "LOKI_USERNAME",
    "LOKI_PASSWORD",
    "LOKI_ORG_ID",
    "LOKI_HTTP_PROXY_URL",
    "LOKI_TLS_SKIP_VERIFY",
)


def main(argv: list[str]) -> int:
    target = "main"
    if argv[:1] == ["--target"]:
        target, argv = (argv[1] if len(argv) > 1 else ""), argv[2:]
    if target not in URL_KEYS:
        print(
            "--target must be main, putlog, bluesky, tiled or agents", file=sys.stderr
        )
        return 2
    try:
        where = lib.endpoint(lib.SiteFile(), URL_KEYS[target], scope_key="")
    except lib.Exit as exc:
        print(exc.message, file=sys.stderr)
        return exc.code
    env = {k: v for k, v in os.environ.items() if k not in DROPPED}
    os.execvpe(
        "logcli",
        [
            "logcli",
            f"--addr={where.base}",
            f"--bearer-token-file={where.token_file}",
            *argv,
        ],
        env,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
