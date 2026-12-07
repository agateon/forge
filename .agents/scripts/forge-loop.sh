#!/bin/sh
# Continuous fresh-session autonomous loop driver (POSIX sh).
# Drives one task slice per fresh harness invocation until Goal completes or blocks.
set -eu

REPO_ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
cd "$REPO_ROOT"

HARNESS="${FORGE_HARNESS:-codex}"
OWNER="${FORGE_OWNER:-forge-loop}"
CAPABILITIES="${FORGE_CAPABILITIES:-}"
MAX_ROUNDS="${FORGE_MAX_ROUNDS:-50}"
SLEEP_SECS="${FORGE_SLEEP_SECS:-2}"
DRY_RUN=0

while [ $# -gt 0 ]; do
  case "$1" in
    --harness) HARNESS="$2"; shift 2 ;;
    --owner) OWNER="$2"; shift 2 ;;
    --capabilities) CAPABILITIES="$2"; shift 2 ;;
    --max-rounds) MAX_ROUNDS="$2"; shift 2 ;;
    --sleep) SLEEP_SECS="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help)
      echo "Usage: sh .agents/scripts/forge-loop.sh [--harness codex|claude|opencode|dsh|custom] [--owner ID] [--capabilities CAPS] [--max-rounds N] [--sleep SEC] [--dry-run]"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
  PYTHON_BIN="$REPO_ROOT/.venv/bin/python"
fi

ROUND=0
while [ "$ROUND" -lt "$MAX_ROUNDS" ]; do
  ROUND=$((ROUND + 1))

  if git rev-parse --abbrev-ref --symbolic-full-name '@{u}' >/dev/null 2>&1; then
    git pull --ff-only >/dev/null 2>&1 || true
  fi

  NEXT_JSON="$($PYTHON_BIN .agents/scripts/proto.py next --json ${CAPABILITIES:+--capabilities "$CAPABILITIES"})"
  DECISION="$($PYTHON_BIN -c 'import json,sys; print(json.loads(sys.argv[1]).get("decision",""))' "$NEXT_JSON")"
  TASK_ID="$($PYTHON_BIN -c 'import json,sys; print(json.loads(sys.argv[1]).get("task_id") or "")' "$NEXT_JSON")"
  MODE="$($PYTHON_BIN -c 'import json,sys; print(json.loads(sys.argv[1]).get("mode") or "")' "$NEXT_JSON")"

  echo "[forge:loop] round=$ROUND decision=$DECISION mode=$MODE task=$TASK_ID"

  case "$DECISION" in
    WRONG_BRANCH)
      echo "[forge:loop] ERROR: Wrong branch. Switch to config.json integration_branch and pull first." >&2
      exit 1
      ;;
    SKIP|SKIP_CAPABILITY|BLOCKED_ALL)
      echo "[forge:loop] Stopping cleanly ($DECISION)."
      exit 0
      ;;
    RECOVER_RELEASE|CLAIM|READY_TO_RELEASE)
      PROMPT="Follow .agents/skills/autodev-protocol/SKILL.md and .agents/PROTOCOL.md for ONE slice ($DECISION $MODE $TASK_ID) using owner '$OWNER'. Run proto.py lock, execute, pass verify_cmd + proto.py check + proto.py verify-diff, and run proto.py unlock + git push."
      if [ "$DRY_RUN" -eq 1 ]; then
        echo "[forge:loop] DRY_RUN prompt: $PROMPT"
        exit 0
      fi

      if [ -n "${FORGE_HARNESS_CMD:-}" ]; then
        FORGE_PROMPT="$PROMPT" FORGE_DECISION="$DECISION" FORGE_TASK_ID="$TASK_ID" FORGE_MODE="$MODE" FORGE_OWNER="$OWNER" sh -c "$FORGE_HARNESS_CMD"
      else
        case "$HARNESS" in
          codex) codex exec "$PROMPT" ;;
          claude) claude -p "$PROMPT" ;;
          opencode) opencode run "$PROMPT" ;;
          dsh)
            echo "[forge:loop] DSH CLI flags vary by version; use DSH native automation or set FORGE_HARNESS_CMD." >&2
            exit 2
            ;;
          *)
            echo "[forge:loop] Unknown harness '$HARNESS'. Set FORGE_HARNESS_CMD for custom runners." >&2
            exit 2
            ;;
        esac
      fi
      ;;
    *)
      echo "[forge:loop] Unexpected decision: $DECISION" >&2
      exit 1
      ;;
  esac

  if [ "$SLEEP_SECS" -gt 0 ]; then
    sleep "$SLEEP_SECS"
  fi
done

echo "[forge:loop] Reached max rounds ($MAX_ROUNDS)."
