#!/bin/sh
# Thin POSIX wrapper delegating Forge loop orchestration to forge-loop.py.
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
REPO_ROOT="$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
  PYTHON_BIN="$REPO_ROOT/.venv/bin/python"
fi

if [ ! -f "$SCRIPT_DIR/forge-loop.py" ]; then
  echo "[forge:loop] ERROR: Missing $SCRIPT_DIR/forge-loop.py" >&2
  exit 2
fi

exec "$PYTHON_BIN" "$SCRIPT_DIR/forge-loop.py" "$@"
