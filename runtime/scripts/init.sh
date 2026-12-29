#!/bin/sh
# Forge (AutoDev Protocol) bootstrap & baseline health check (POSIX sh).
set -eu

REPO_ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
cd "$REPO_ROOT"

if [ -z "${TMPDIR:-}" ]; then
  mkdir -p "$REPO_ROOT/.tmp"
  export TMPDIR="$REPO_ROOT/.tmp"
else
  mkdir -p "$TMPDIR"
fi

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
  PYTHON_BIN="$REPO_ROOT/.venv/bin/python"
fi

echo "[forge:init] Python: $($PYTHON_BIN --version)"

echo "[forge:init] Running protocol state-machine check..."
$PYTHON_BIN .agents/scripts/proto.py check

echo "[forge:init] Running repo hygiene check..."
$PYTHON_BIN .agents/scripts/hygiene_check.py

echo "[forge:init] Baseline healthy."
