#!/usr/bin/env bash
# Kept so that older instructions keep working: the helper is now n2sn_docs.py (same commands and output).
set -euo pipefail
unset CDPATH
here=$(CDPATH='' cd -P "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)
exec uv run --script "$here/n2sn_docs.py" "$@"
