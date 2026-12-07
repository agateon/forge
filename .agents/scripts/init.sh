#!/bin/sh
# Forge (AutoDev Protocol v7.0) bootstrap & baseline health check (POSIX sh).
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

if [ -n "${FORGE_TEST_CMD:-}" ]; then
  echo "[forge:init] Running FORGE_TEST_CMD..."
  sh -c "$FORGE_TEST_CMD"
elif command -v pytest >/dev/null 2>&1; then
  HAS_PY_TESTS=0
  if [ -d "$REPO_ROOT/tests" ] && find "$REPO_ROOT/tests" -maxdepth 4 -type f \( -name 'test_*.py' -o -name '*_test.py' \) 2>/dev/null | grep -q .; then
    HAS_PY_TESTS=1
  fi
  if [ "$HAS_PY_TESTS" -eq 1 ]; then
    echo "[forge:init] Running pytest..."
    pytest -q
  fi
fi

echo "[forge:init] Baseline healthy."
