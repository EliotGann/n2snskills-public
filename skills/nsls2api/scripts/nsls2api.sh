#!/usr/bin/env bash
# Kept so that older instructions keep working: the helper is now nsls2api.py (same commands and output).
set -euo pipefail
unset CDPATH
here=$(CDPATH='' cd -P "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)
exec uv run --script "$here/nsls2api.py" "$@"
