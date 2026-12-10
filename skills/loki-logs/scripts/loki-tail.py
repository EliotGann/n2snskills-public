#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Kept so that older instructions keep working: this is `loki.py [--target T] tail SELECTOR`."""

import os
import shutil
import sys
from pathlib import Path

LOKI = Path(__file__).resolve().with_name("loki.py")


def main() -> None:
    args = sys.argv[1:]
    target: list[str] = []
    if args[:1] == ["--target"] and len(args) >= 2:
        target, args = args[:2], args[2:]
    uv = shutil.which("uv")
    if uv is None:
        sys.exit("uv is needed to run loki.py")
    if args[:1] in (["-h"], ["--help"]):
        os.execv(uv, [uv, "run", "--script", str(LOKI), *target, "tail", "--help"])
    os.execv(uv, [uv, "run", "--script", str(LOKI), *target, "tail", *args])


if __name__ == "__main__":
    main()
