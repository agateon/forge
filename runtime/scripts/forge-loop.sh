#!/bin/sh
# Continuous fresh-session autonomous loop driver (POSIX sh).
# Executes deterministic AUTO actions directly without waking a Harness LLM,
# honors config.json project_policy (including github_enabled/github_repo) automatically,
# and verifies post-worker Git/protocol state advancement after AGENT runs.
set -eu

REPO_ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
cd "$REPO_ROOT"

HARNESS="${FORGE_HARNESS:-codex}"
ADAPTER="${FORGE_ADAPTER:-}"
OWNER="${FORGE_OWNER:-forge-loop}"
CAPABILITIES="${FORGE_CAPABILITIES:-}"
INPUTS_FILE="${FORGE_INPUTS_FILE:-}"
FETCH_GITHUB="${FORGE_FETCH_GITHUB:-0}"
MAX_ROUNDS="${FORGE_MAX_ROUNDS:-50}"
SLEEP_SECS="${FORGE_SLEEP_SECS:-2}"
MAX_FAILURES="${FORGE_MAX_CONSECUTIVE_FAILURES:-3}"
EXPECTED_EPOCH=""
EXPECTED_TASK_ID=""
DRY_RUN=0

while [ $# -gt 0 ]; do
  case "$1" in
    --harness) HARNESS="$2"; shift 2 ;;
    --adapter) ADAPTER="$2"; shift 2 ;;
    --owner) OWNER="$2"; shift 2 ;;
    --capabilities) CAPABILITIES="$2"; shift 2 ;;
    --inputs-file) INPUTS_FILE="$2"; shift 2 ;;
    --fetch-github) FETCH_GITHUB=1; shift ;;
    --max-rounds) MAX_ROUNDS="$2"; shift 2 ;;
    --once) MAX_ROUNDS=1; shift ;;
    --sleep) SLEEP_SECS="$2"; shift 2 ;;
    --expected-epoch) EXPECTED_EPOCH="$2"; shift 2 ;;
    --expected-task-id) EXPECTED_TASK_ID="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help)
      echo "Usage: sh .agents/scripts/forge-loop.sh [--harness codex|claude|opencode|dsh|custom] [--adapter ID] [--owner ID] [--capabilities CAPS] [--inputs-file PATH] [--fetch-github] [--max-rounds N | --once] [--sleep SEC] [--expected-epoch N] [--expected-task-id ID] [--dry-run]"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [ "$ADAPTER" = "connector-3d" ]; then
  echo "[forge:loop] ERROR: Adapter 'connector-3d' uses Connector transport (.agents/adapters/connector-3d.md), not Native Git forge-loop.sh." >&2
  exit 2
fi

if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
  PYTHON_BIN="$REPO_ROOT/.venv/bin/python"
fi

run_project_decide() {
  set -- "$PYTHON_BIN" .agents/scripts/proto.py project-decide --json
  if [ -n "$CAPABILITIES" ]; then
    set -- "$@" --capabilities "$CAPABILITIES"
  fi
  if [ -n "$INPUTS_FILE" ]; then
    set -- "$@" --inputs-file "$INPUTS_FILE"
  fi
  if [ "$FETCH_GITHUB" = "1" ] || [ "$FETCH_GITHUB" = "true" ]; then
    set -- "$@" --fetch-github
  fi
  "$@"
}

has_upstream() {
  git rev-parse --abbrev-ref --symbolic-full-name '@{u}' >/dev/null 2>&1
}

run_auto_exec() {
  set -- "$PYTHON_BIN" .agents/scripts/proto.py run-auto --apply --owner "$OWNER" --json
  if has_upstream; then
    set -- "$@" --push
  fi
  if [ -n "$INPUTS_FILE" ]; then
    set -- "$@" --inputs-file "$INPUTS_FILE"
  fi
  if [ "$FETCH_GITHUB" = "1" ] || [ "$FETCH_GITHUB" = "true" ]; then
    set -- "$@" --fetch-github
  fi
  "$@"
}

PID_FILE="$REPO_ROOT/.tmp/forge-loop.pid"
mkdir -p "$REPO_ROOT/.tmp"
echo "$$" > "$PID_FILE"
trap 'rm -f "$PID_FILE"' EXIT INT TERM

ROUND=0
CONSECUTIVE_FAILURES=0
LAST_HARNESS_RC=0
while [ "$ROUND" -lt "$MAX_ROUNDS" ]; do
  ROUND=$((ROUND + 1))

  if git rev-parse --abbrev-ref --symbolic-full-name '@{u}' >/dev/null 2>&1; then
    if ! git pull --ff-only >/dev/null 2>&1; then
      echo "[forge:loop] ERROR: git pull --ff-only failed (dirty working tree or diverged branch). Aborting." >&2
      exit 1
    fi
  fi

  PROJECT_RC=0
  PROJECT_JSON="$(run_project_decide)" || PROJECT_RC=$?
  if [ "$PROJECT_RC" -ne 0 ]; then
    if [ "$PROJECT_RC" -eq 1 ] && [ -n "$PROJECT_JSON" ]; then
      ERR_INFO="$($PYTHON_BIN -c 'import json,sys
try:
    d = json.loads(sys.argv[1])
    print(d.get("project_action", ""))
    print(d.get("reason", ""))
except Exception:
    sys.exit(1)
' "$PROJECT_JSON" 2>/dev/null || true)"
      ERR_ACTION="$(printf '%s\n' "$ERR_INFO" | sed -n '1p')"
      ERR_REASON="$(printf '%s\n' "$ERR_INFO" | sed -n '2p')"
      if [ "$ERR_ACTION" = "WRONG_BRANCH" ]; then
        echo "[forge:loop] ERROR: Wrong branch. Switch to config.json integration_branch and pull first." >&2
        exit 1
      fi
      if [ "$ERR_ACTION" = "ERROR" ] && [ -n "$ERR_REASON" ]; then
        echo "[forge:loop] ERROR: $ERR_REASON" >&2
        exit 1
      fi
    fi
    echo "[forge:loop] ERROR: proto.py project-decide failed (exit=$PROJECT_RC)." >&2
    exit 1
  fi

  if ! PARSED_LINES="$($PYTHON_BIN -c 'import json,sys
d = json.loads(sys.argv[1])
if not isinstance(d, dict) or not d.get("project_action"):
    sys.exit(1)
nxt = d.get("next") if isinstance(d.get("next"), dict) else {}
pa = str(d.get("project_action") or "")
dec = str(nxt.get("decision") or pa)
tid = str(nxt.get("task_id") or "")
mode = str(nxt.get("mode") or "")
emode = str(d.get("execution_mode") or "")
gh_eff = "1" if d.get("github_discovery_effective") else "0"
print(pa)
print(dec)
print(tid)
print(mode)
print(emode)
print(gh_eff)
' "$PROJECT_JSON" 2>/dev/null)"; then
    echo "[forge:loop] ERROR: proto.py project-decide returned invalid JSON." >&2
    exit 1
  fi

  PROJECT_ACTION="$(printf '%s\n' "$PARSED_LINES" | sed -n '1p')"
  DECISION="$(printf '%s\n' "$PARSED_LINES" | sed -n '2p')"
  TASK_ID="$(printf '%s\n' "$PARSED_LINES" | sed -n '3p')"
  MODE="$(printf '%s\n' "$PARSED_LINES" | sed -n '4p')"
  EXECUTION_MODE="$(printf '%s\n' "$PARSED_LINES" | sed -n '5p')"
  GH_DISCOVERY_EFF="$(printf '%s\n' "$PARSED_LINES" | sed -n '6p')"

  EFFECTIVE_FETCH_GITHUB="$FETCH_GITHUB"
  if [ "$GH_DISCOVERY_EFF" = "1" ]; then
    EFFECTIVE_FETCH_GITHUB=1
  fi

  if [ -n "$EXPECTED_EPOCH" ]; then
    CUR_EPOCH="$($PYTHON_BIN -c 'import json; from pathlib import Path; p=Path(".agents/lock.json"); print(int(json.loads(p.read_text()).get("fencing_token", 0) or 0) if p.is_file() else 0)')"
    if [ "$CUR_EPOCH" != "$EXPECTED_EPOCH" ]; then
      echo "[forge:loop] STALE_DISPATCH: expected epoch $EXPECTED_EPOCH, actual $CUR_EPOCH. Discard and re-dispatch." >&2
      exit 3
    fi
  fi
  if [ -n "$EXPECTED_TASK_ID" ] && [ "$TASK_ID" != "$EXPECTED_TASK_ID" ]; then
    echo "[forge:loop] STALE_DISPATCH: expected task $EXPECTED_TASK_ID, actual '${TASK_ID}' (decision=$DECISION). Discard and re-dispatch." >&2
    exit 3
  fi

  echo "[forge:loop] round=$ROUND decision=$DECISION mode=$MODE task=$TASK_ID project_action=$PROJECT_ACTION execution_mode=${EXECUTION_MODE:-AGENT}"

  if [ "$EXECUTION_MODE" = "AUTO" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "[forge:loop] DRY_RUN auto ($PROJECT_ACTION): $PYTHON_BIN .agents/scripts/proto.py run-auto --apply --owner '$OWNER' --json"
      exit 0
    fi
    AUTO_RC=0
    AUTO_JSON="$(run_auto_exec)" || AUTO_RC=$?
    AUTO_ADV="$($PYTHON_BIN -c 'import json,sys
try:
    d = json.loads(sys.argv[1])
    print("true" if d.get("state_advanced") else "false")
except Exception:
    print("false")
' "$AUTO_JSON" 2>/dev/null || echo "false")"
    if [ "$AUTO_RC" -ne 0 ] || [ "$AUTO_ADV" != "true" ]; then
      LAST_HARNESS_RC="${AUTO_RC:-1}"
      if [ "$LAST_HARNESS_RC" -eq 0 ]; then
        LAST_HARNESS_RC=4
      fi
      CONSECUTIVE_FAILURES=$((CONSECUTIVE_FAILURES + 1))
      echo "[forge:loop] WARN: Deterministic AUTO ($PROJECT_ACTION) did not advance state (exit=$AUTO_RC advanced=$AUTO_ADV, $CONSECUTIVE_FAILURES/$MAX_FAILURES consecutive failures)." >&2
      if [ "$MAX_ROUNDS" -eq 1 ]; then
        exit "$LAST_HARNESS_RC"
      fi
      if [ "$CONSECUTIVE_FAILURES" -ge "$MAX_FAILURES" ]; then
        echo "[forge:loop] ERROR: Reached max consecutive AUTO failures ($MAX_FAILURES). Stopping." >&2
        exit 1
      fi
    else
      LAST_HARNESS_RC=0
      CONSECUTIVE_FAILURES=0
      echo "[forge:loop] AUTO action ($PROJECT_ACTION) completed and advanced state without invoking LLM."
    fi
    if [ "$SLEEP_SECS" -gt 0 ] && [ "$ROUND" -lt "$MAX_ROUNDS" ]; then
      sleep "$SLEEP_SECS"
    fi
    continue
  fi

  case "$PROJECT_ACTION" in
    WRONG_BRANCH)
      echo "[forge:loop] ERROR: Wrong branch. Switch to config.json integration_branch and pull first." >&2
      exit 1
      ;;
    STOP_REVOKED|STOP_GOAL_COMPLETED|WAIT_FOR_WORK|WAIT_ACTIVE_LEASE|BLOCKED_GOAL)
      echo "[forge:loop] Stopping cleanly ($PROJECT_ACTION / $DECISION)."
      exit 0
      ;;
    ROLLOVER_ARCHIVE_AND_TRIAGE|TRIAGE_AND_INIT_GOAL|RETRY_WRITEBACK|RELEASE_OR_RECOVER|EXECUTE_SLICE)
      LOCK_ARGS="--owner '$OWNER'"
      if [ -n "$TASK_ID" ]; then
        LOCK_ARGS="$LOCK_ARGS --task-id '$TASK_ID'"
      fi
      if [ -n "$EXPECTED_EPOCH" ]; then
        LOCK_ARGS="$LOCK_ARGS --expected-epoch $EXPECTED_EPOCH"
      fi
      if [ -n "$CAPABILITIES" ]; then
        LOCK_ARGS="$LOCK_ARGS --capabilities '$CAPABILITIES'"
      fi
      RESOLVED_ADAPTER="$ADAPTER"
      if [ -z "$RESOLVED_ADAPTER" ]; then
        case "$HARNESS" in
          codex|claude|opencode) RESOLVED_ADAPTER="local-cli" ;;
          dsh) RESOLVED_ADAPTER="dsh" ;;
        esac
      fi
      ADAPTER_CLAUSE=""
      if [ -n "$RESOLVED_ADAPTER" ] && [ -f "$REPO_ROOT/.agents/adapters/$RESOLVED_ADAPTER.md" ]; then
        ADAPTER_CLAUSE=" and .agents/adapters/$RESOLVED_ADAPTER.md"
      fi
      if [ "$PROJECT_ACTION" = "ROLLOVER_ARCHIVE_AND_TRIAGE" ] || [ "$PROJECT_ACTION" = "TRIAGE_AND_INIT_GOAL" ] || [ "$PROJECT_ACTION" = "RETRY_WRITEBACK" ]; then
        PROMPT="Follow .agents/PROTOCOL.md${ADAPTER_CLAUSE} for ONE project-level turn ($PROJECT_ACTION) using owner '$OWNER'. Respect config.json project_policy and .agents/project-state.json; archive delivered Goal via proto.py archive, run proto.py discover-inputs + triage-input + init-goal without 1-to-1 spam, or retry pending writeback idempotently via proto.py execute-writeback, then stage -> file-based commit (git commit -F <commit_msg_file>) -> expected-head non-force git push (CAS)."
      elif [ "$DECISION" = "READY_TO_RELEASE" ] || [ "$DECISION" = "RECOVER_RELEASE" ]; then
        PROMPT="Follow .agents/PROTOCOL.md, .agents/RELEASE-ACCEPTANCE.md${ADAPTER_CLAUSE} for ONE release/recovery turn ($DECISION) using owner '$OWNER'. Do NOT run CLAIM-only proto.py lock; run proto.py check --require-release, verify/complete the release PR to default_branch, and transition .agents/lock.json via releasing -> completed using stage -> file-based commit (git commit -F <commit_msg_file>) -> non-force git push (CAS)."
      else
        PROMPT="Follow .agents/skills/autodev-protocol/SKILL.md${ADAPTER_CLAUSE} for ONE slice ($DECISION $MODE $TASK_ID) using owner '$OWNER'. proto.py lock $LOCK_ARGS --write-commit-msg <commit_msg_file> only mutates local state: stage (.agents/lock.json and any updated TASKS.yaml) -> file-based commit (git commit -F <commit_msg_file>) -> non-force git push (remote CAS/Fencing confirmation). Execute this single slice, pass verify_cmd + proto.py check + proto.py verify-diff, then run proto.py unlock --write-commit-msg <commit_msg_file> (local-only mutation) -> stage (slice changes + .agents/current/ + .agents/lock.json) -> file-based commit (git commit -F <commit_msg_file>) -> non-force git push (remote CAS confirmation)."
      fi
      if [ "$DRY_RUN" -eq 1 ]; then
        echo "[forge:loop] DRY_RUN prompt: $PROMPT"
        exit 0
      fi

      if ! "$PYTHON_BIN" .agents/scripts/proto.py check-harness-context; then
        echo "[forge:loop] ERROR: AGENT dispatch blocked in this GitHub credential context." >&2
        exit 1
      fi

      BEFORE_SNAP="$($PYTHON_BIN .agents/scripts/proto.py snapshot-state --json)"

      HARNESS_RC=0
      if [ -n "${FORGE_HARNESS_CMD:-}" ]; then
        FORGE_PROMPT="$PROMPT" \
        FORGE_PROJECT_ACTION="$PROJECT_ACTION" \
        FORGE_DECISION="$DECISION" \
        FORGE_TASK_ID="$TASK_ID" \
        FORGE_MODE="$MODE" \
        FORGE_OWNER="$OWNER" \
        FORGE_ADAPTER="$RESOLVED_ADAPTER" \
        FORGE_CAPABILITIES="$CAPABILITIES" \
        FORGE_INPUTS_FILE="$INPUTS_FILE" \
        FORGE_FETCH_GITHUB="$EFFECTIVE_FETCH_GITHUB" \
        FORGE_EXPECTED_EPOCH="$EXPECTED_EPOCH" \
        FORGE_EXPECTED_TASK_ID="$EXPECTED_TASK_ID" \
        sh -c "$FORGE_HARNESS_CMD" || HARNESS_RC=$?
      else
        case "$HARNESS" in
          codex) codex exec "$PROMPT" || HARNESS_RC=$? ;;
          claude) claude -p "$PROMPT" || HARNESS_RC=$? ;;
          opencode) opencode run "$PROMPT" || HARNESS_RC=$? ;;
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

      if [ "$HARNESS_RC" -ne 0 ]; then
        LAST_HARNESS_RC="$HARNESS_RC"
        CONSECUTIVE_FAILURES=$((CONSECUTIVE_FAILURES + 1))
        FAIL_CLASS_LINE="$($PYTHON_BIN .agents/scripts/proto.py classify-failure --exit-code "$HARNESS_RC" --context "$PROJECT_ACTION" 2>/dev/null || echo "[proto] failure_class=logic")"
        echo "[forge:loop] WARN: Harness exited with code $HARNESS_RC ($CONSECUTIVE_FAILURES/$MAX_FAILURES consecutive failures). $FAIL_CLASS_LINE" >&2
        if [ "$MAX_ROUNDS" -eq 1 ]; then
          echo "[forge:loop] ERROR: Single-slice delegated harness failed with code $HARNESS_RC." >&2
          exit "$HARNESS_RC"
        fi
        if [ "$CONSECUTIVE_FAILURES" -ge "$MAX_FAILURES" ]; then
          echo "[forge:loop] ERROR: Reached max consecutive harness failures ($MAX_FAILURES). Stopping." >&2
          exit 1
        fi
      else
        PROG_RC=0
        if has_upstream; then
          $PYTHON_BIN .agents/scripts/proto.py verify-progress --before-json "$BEFORE_SNAP" --task-id "$TASK_ID" --owner "$OWNER" --require-remote --json >/dev/null 2>&1 || PROG_RC=$?
        else
          $PYTHON_BIN .agents/scripts/proto.py verify-progress --before-json "$BEFORE_SNAP" --task-id "$TASK_ID" --owner "$OWNER" --json >/dev/null 2>&1 || PROG_RC=$?
        fi
        if [ "$PROG_RC" -ne 0 ]; then
          LAST_HARNESS_RC=4
          CONSECUTIVE_FAILURES=$((CONSECUTIVE_FAILURES + 1))
          echo "[forge:loop] WARN: NO_PROGRESS_EXIT_ZERO — Harness exited 0 without advancing Git or protocol state ($CONSECUTIVE_FAILURES/$MAX_FAILURES consecutive failures)." >&2
          if [ "$MAX_ROUNDS" -eq 1 ]; then
            echo "[forge:loop] ERROR: Single-slice delegated harness exited 0 with zero state advancement (NO_PROGRESS_EXIT_ZERO)." >&2
            exit 4
          fi
          if [ "$CONSECUTIVE_FAILURES" -ge "$MAX_FAILURES" ]; then
            echo "[forge:loop] ERROR: Reached max consecutive no-progress/harness failures ($MAX_FAILURES). Stopping." >&2
            exit 1
          fi
        else
          LAST_HARNESS_RC=0
          CONSECUTIVE_FAILURES=0
        fi
      fi
      ;;
    *)
      echo "[forge:loop] Unexpected project_action: $PROJECT_ACTION (decision=$DECISION)" >&2
      exit 1
      ;;
  esac

  if [ "$SLEEP_SECS" -gt 0 ] && [ "$ROUND" -lt "$MAX_ROUNDS" ]; then
    sleep "$SLEEP_SECS"
  fi
done

if [ "$LAST_HARNESS_RC" -ne 0 ]; then
  echo "[forge:loop] ERROR: Exiting with last harness failure code $LAST_HARNESS_RC after $MAX_ROUNDS rounds." >&2
  exit "$LAST_HARNESS_RC"
fi
echo "[forge:loop] Reached max rounds ($MAX_ROUNDS)."
