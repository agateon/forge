#!/bin/sh
# Continuous fresh-session autonomous loop driver (POSIX sh).
# Executes deterministic AUTO actions directly without waking a Harness LLM,
# honors config.json project_policy (including github_enabled/github_repo) automatically,
# supports --driver-managed control inversion and --harness-timeout UNKNOWN recovery,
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
HARNESS_TIMEOUT="${FORGE_HARNESS_TIMEOUT:-0}"
EXPECTED_EPOCH=""
EXPECTED_TASK_ID=""
DRY_RUN=0
DRIVER_MANAGED="${FORGE_DRIVER_MANAGED:-0}"
MAX_WORKERS="${FORGE_MAX_WORKERS:-auto}"
FORCE_PARALLEL=0
FORCE_SERIAL=0

while [ $# -gt 0 ]; do
  case "$1" in
    --harness) HARNESS="$2"; shift 2 ;;
    --adapter) ADAPTER="$2"; shift 2 ;;
    --owner) OWNER="$2"; shift 2 ;;
    --capabilities) CAPABILITIES="$2"; shift 2 ;;
    --inputs-file) INPUTS_FILE="$2"; shift 2 ;;
    --fetch-github) FETCH_GITHUB=1; shift ;;
    --max-rounds|--max-iterations) MAX_ROUNDS="$2"; shift 2 ;;
    --once) MAX_ROUNDS=1; shift ;;
    --sleep) SLEEP_SECS="$2"; shift 2 ;;
    --timeout|--harness-timeout) HARNESS_TIMEOUT="$2"; shift 2 ;;
    --expected-epoch) EXPECTED_EPOCH="$2"; shift 2 ;;
    --expected-task-id) EXPECTED_TASK_ID="$2"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --driver-managed) DRIVER_MANAGED=1; shift ;;
    --max-workers) MAX_WORKERS="$2"; shift 2 ;;
    --parallel) FORCE_PARALLEL=1; FORCE_SERIAL=0; shift ;;
    --serial) FORCE_SERIAL=1; FORCE_PARALLEL=0; MAX_WORKERS=1; shift ;;
    -h|--help)
      echo "Usage: sh .agents/scripts/forge-loop.sh [--harness codex|claude|opencode|dsh|custom] [--adapter ID] [--owner ID] [--capabilities CAPS] [--inputs-file PATH] [--fetch-github] [--max-rounds N | --max-iterations N | --once] [--sleep SEC] [--harness-timeout SEC] [--driver-managed] [--max-workers N|auto] [--parallel] [--serial] [--expected-epoch N] [--expected-task-id ID] [--dry-run]"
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

if [ -z "$ADAPTER" ]; then
  case "$HARNESS" in
    codex|claude|opencode) ADAPTER="local-cli" ;;
    dsh) ADAPTER="dsh" ;;
  esac
  if [ -n "$ADAPTER" ] && [ ! -f ".agents/adapters/$ADAPTER.md" ]; then
    ADAPTER=""
  fi
fi

run_dispatch() {
  set -- "$PYTHON_BIN" .agents/scripts/proto.py dispatch --json --owner "$OWNER" --fixed-owner --harness "$HARNESS"
  if [ -n "$ADAPTER" ]; then
    set -- "$@" --adapter "$ADAPTER"
  fi
  if [ -n "$CAPABILITIES" ]; then
    set -- "$@" --capabilities "$CAPABILITIES"
  fi
  if [ -n "$INPUTS_FILE" ]; then
    set -- "$@" --inputs-file "$INPUTS_FILE"
  fi
  if [ "$FETCH_GITHUB" = "1" ] || [ "$FETCH_GITHUB" = "true" ]; then
    set -- "$@" --fetch-github
  fi
  if [ "$DRIVER_MANAGED" = "1" ] || [ "$DRIVER_MANAGED" = "true" ]; then
    set -- "$@" --driver-managed
  fi
  "$@"
}

has_origin() {
  git remote get-url origin >/dev/null 2>&1
}

run_harness_cmd() {
  if [ "$HARNESS_TIMEOUT" -gt 0 ] 2>/dev/null && command -v timeout >/dev/null 2>&1; then
    FORGE_PROMPT="$PROMPT" \
    FORGE_PROJECT_ACTION="$PROJECT_ACTION" \
    FORGE_DECISION="$DECISION" \
    FORGE_GOAL_ID="${ACTIVE_GOAL_ID:-}" \
    FORGE_TASK_ID="$TASK_ID" \
    FORGE_MODE="$MODE" \
    FORGE_OWNER="$WORKER_OWNER" \
    FORGE_ADAPTER="$ADAPTER" \
    FORGE_CAPABILITIES="$CAPABILITIES" \
    FORGE_INPUTS_FILE="$INPUTS_FILE" \
    FORGE_FETCH_GITHUB="$EFFECTIVE_FETCH_GITHUB" \
    FORGE_EXPECTED_EPOCH="$DISPATCH_EPOCH" \
    FORGE_EXPECTED_BASE="$DISPATCH_BASE" \
    FORGE_EXPECTED_TASK_ID="$TASK_ID" \
    FORGE_EXECUTION_CONTRACT="$EXECUTION_CONTRACT_JSON" \
    FORGE_EXECUTION_CONTRACT_FILE="${EXECUTION_CONTRACT_FILE:-}" \
    FORGE_LOCK_MODE="$LOCK_MODE" \
    FORGE_DRIVER_MANAGED="$DRIVER_MANAGED" \
    FORGE_RESULT_FILE="$RESULT_FILE" \
    FORGE_CLAIMED_EPOCH="$CLAIMED_EPOCH" \
    timeout --signal=TERM --kill-after=5 "$HARNESS_TIMEOUT" "$@"
  else
    FORGE_PROMPT="$PROMPT" \
    FORGE_PROJECT_ACTION="$PROJECT_ACTION" \
    FORGE_DECISION="$DECISION" \
    FORGE_GOAL_ID="${ACTIVE_GOAL_ID:-}" \
    FORGE_TASK_ID="$TASK_ID" \
    FORGE_MODE="$MODE" \
    FORGE_OWNER="$WORKER_OWNER" \
    FORGE_ADAPTER="$ADAPTER" \
    FORGE_CAPABILITIES="$CAPABILITIES" \
    FORGE_INPUTS_FILE="$INPUTS_FILE" \
    FORGE_FETCH_GITHUB="$EFFECTIVE_FETCH_GITHUB" \
    FORGE_EXPECTED_EPOCH="$DISPATCH_EPOCH" \
    FORGE_EXPECTED_BASE="$DISPATCH_BASE" \
    FORGE_EXPECTED_TASK_ID="$TASK_ID" \
    FORGE_EXECUTION_CONTRACT="$EXECUTION_CONTRACT_JSON" \
    FORGE_EXECUTION_CONTRACT_FILE="${EXECUTION_CONTRACT_FILE:-}" \
    FORGE_LOCK_MODE="$LOCK_MODE" \
    FORGE_DRIVER_MANAGED="$DRIVER_MANAGED" \
    FORGE_RESULT_FILE="$RESULT_FILE" \
    FORGE_CLAIMED_EPOCH="$CLAIMED_EPOCH" \
    "$@"
  fi
}

state_lock_file() {
  if [ -f ".agents/coordination.json" ]; then
    printf '%s
' ".agents/coordination.json"
  else
    printf '%s
' ".agents/lock.json"
  fi
}

active_goal_dir() {
  if [ -f ".agents/coordination.json" ]; then
    "$PYTHON_BIN" -c 'import json
from pathlib import Path
p = Path(".agents/coordination.json")
try:
    d = json.loads(p.read_text(encoding="utf-8"))
except Exception:
    d = {}
ag = d.get("active_goals") if isinstance(d, dict) else None
if isinstance(ag, dict) and ag:
    chosen = ""
    for gid in sorted(ag):
        entry = ag.get(gid)
        if isinstance(entry, dict) and str(entry.get("status", "")).upper() == "ACTIVE":
            chosen = str(entry.get("goal_dir") or f".agents/goals/{gid}").rstrip("/")
            break
    if not chosen:
        fgid = sorted(ag)[0]
        fent = ag.get(fgid) if isinstance(ag.get(fgid), dict) else {}
        chosen = str(fent.get("goal_dir") or f".agents/goals/{fgid}").rstrip("/")
    print(chosen)
else:
    print(".agents/goals")'
  else
    printf '%s
' ".agents/current"
  fi
}

read_fencing_token() {
  "$PYTHON_BIN" -c 'import json
from pathlib import Path
for rel in (".agents/coordination.json", ".agents/lock.json"):
    p = Path(rel)
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            print(int((d.get("fencing_token", 0) if isinstance(d, dict) else 0) or 0))
            break
        except Exception:
            print(0)
            break
else:
    print(0)'
}

driver_release_lock() {
  _GOAL_DIR="$(active_goal_dir)"
  if [ -n "$_GOAL_DIR" ]; then
    for _auth_f in "$_GOAL_DIR/TASKS.yaml" "$_GOAL_DIR/PROGRESS.jsonl" "$_GOAL_DIR/HANDOFF.md" "$_GOAL_DIR/RELEASE.json"; do
      git checkout -- "$_auth_f" >/dev/null 2>&1 || true
    done
  fi
  UNLOCK_MSG_FILE="$REPO_ROOT/.tmp/driver-failure-unlock-msg.txt"
  "$PYTHON_BIN" .agents/scripts/proto.py unlock --write-commit-msg "$UNLOCK_MSG_FILE" >/dev/null 2>&1 || true
  _STATE_FILE="$(state_lock_file)"
  git add "$_STATE_FILE" >/dev/null 2>&1 || true
  git commit --only -F "$UNLOCK_MSG_FILE" -- "$_STATE_FILE" >/dev/null 2>&1 || true
  if has_origin; then
    INTEGRATION_BRANCH="$("$PYTHON_BIN" -c 'import json; from pathlib import Path; p=Path(".agents/config.json"); print((json.loads(p.read_text()) if p.is_file() else {}).get("integration_branch", "dev/auto-dev"))')"
    git push origin "HEAD:refs/heads/$INTEGRATION_BRANCH" >/dev/null 2>&1 || true
  fi
}

sync_integration() {
  INTEGRATION_BRANCH="$("$PYTHON_BIN" -c 'import json; from pathlib import Path
p=Path(".agents/config.json")
print((json.loads(p.read_text()) if p.is_file() else {}).get("integration_branch", "dev/auto-dev"))')"
  ACTIVE_BRANCH="$(git symbolic-ref --quiet --short HEAD || true)"
  if [ "$ACTIVE_BRANCH" != "$INTEGRATION_BRANCH" ]; then
    return 0
  fi
  git fetch --no-tags origin "refs/heads/$INTEGRATION_BRANCH" &&
    git merge --ff-only FETCH_HEAD &&
    [ "$(git rev-parse HEAD)" = "$(git rev-parse FETCH_HEAD)" ]
}

run_auto_exec() {
  set -- "$PYTHON_BIN" .agents/scripts/proto.py run-auto --apply --owner "$OWNER" --json
  if has_origin; then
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
PARALLEL_WT_LIST="$REPO_ROOT/.tmp/forge-parallel-wt-$$.list"
PARALLEL_CAND_FILE="$REPO_ROOT/.tmp/forge-parallel-cands-$$.tsv"
PARALLEL_CLAIMS_FILE="$REPO_ROOT/.tmp/forge-parallel-claims-$$.tsv"
PARALLEL_PIDS=""
mkdir -p "$REPO_ROOT/.tmp"
echo "$$" > "$PID_FILE"
DRIVER_CLAIMED=0
EXECUTION_CONTRACT_FILE=""
release_recorded_parallel_leases() {
  _rel_rsn="${1:-interrupted}"
  if [ -f "$PARALLEL_CLAIMS_FILE" ]; then
    while IFS="$(printf '	')" read -r _cgid _ctid _cown _cepoch _cbranch || [ -n "$_cgid" ]; do
      [ -n "$_cgid" ] || continue
      "$PYTHON_BIN" "$REPO_ROOT/.agents/scripts/proto.py" release-unit         --goal-id "$_cgid" --task-id "$_ctid" --owner "$_cown"         --lease-epoch "$_cepoch" --remote origin --branch "$_cbranch"         --reason "$_rel_rsn" --json >/dev/null 2>&1 || true
    done < "$PARALLEL_CLAIMS_FILE"
    rm -f "$PARALLEL_CLAIMS_FILE"
  fi
}
cleanup_parallel_worktrees() {
  if [ -n "${PARALLEL_PIDS:-}" ]; then
    for _wp in $PARALLEL_PIDS; do
      if command -v pkill >/dev/null 2>&1; then
        pkill -TERM -P "$_wp" >/dev/null 2>&1 || true
      fi
      kill -TERM "$_wp" >/dev/null 2>&1 || true
    done
    for _wp in $PARALLEL_PIDS; do
      wait "$_wp" >/dev/null 2>&1 || true
    done
    PARALLEL_PIDS=""
  fi
  if [ -f "$PARALLEL_WT_LIST" ]; then
    while IFS= read -r _wt_path || [ -n "$_wt_path" ]; do
      if [ -n "$_wt_path" ]; then
        git -C "$REPO_ROOT" worktree remove --force "$_wt_path" >/dev/null 2>&1 || true
        rm -rf "$_wt_path" >/dev/null 2>&1 || true
      fi
    done < "$PARALLEL_WT_LIST"
    rm -f "$PARALLEL_WT_LIST"
  fi
  rm -f "$PARALLEL_CAND_FILE"
}
handle_interrupt() {
  cleanup_parallel_worktrees
  release_recorded_parallel_leases "interrupted"
  if [ "${DRIVER_CLAIMED:-0}" = "1" ]; then
    driver_release_lock
    DRIVER_CLAIMED=0
  fi
  rm -f "$PID_FILE" "${EXECUTION_CONTRACT_FILE:-}"
  exit 130
}
trap 'cleanup_parallel_worktrees; rm -f "$PARALLEL_CLAIMS_FILE" "$PID_FILE" "${EXECUTION_CONTRACT_FILE:-}"' EXIT
trap 'handle_interrupt' INT TERM

ROUND=0
CONSECUTIVE_FAILURES=0
LAST_HARNESS_RC=0
while [ "$ROUND" -lt "$MAX_ROUNDS" ]; do
  ROUND=$((ROUND + 1))

  if has_origin && ! sync_integration >/dev/null 2>&1; then
    echo "[forge:loop] ERROR: Could not match the live origin integration branch." >&2
    exit 1
  fi

  PROJECT_RC=0
  PROJECT_JSON="$(run_dispatch)" || PROJECT_RC=$?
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
        printf '[forge:driver] ERROR %s\n' "$ERR_ACTION"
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
pa = str(d.get("project_action") or "")
dec = str(d.get("decision") or pa)
tid = str(d.get("task_id") or "")
mode = str(d.get("mode") or "")
emode = str(d.get("execution_mode") or "")
gh_eff = "1" if d.get("github_discovery_effective") else "0"
print(pa)
print(dec)
print(tid)
print(mode)
print(emode)
print(gh_eff)
print(d.get("base_sha", ""))
print(d.get("expected_epoch", ""))
print(d.get("worker_owner", ""))
print(str(d.get("active_goal_id") or d.get("goal_id") or ""))
rec = d.get("execution_recommendation") if isinstance(d.get("execution_recommendation"), dict) else {}
print(str(rec.get("mode") or "serial"))
print(int(rec.get("max_workers", 1) or 1))
pc = d.get("parallel_candidates") if isinstance(d.get("parallel_candidates"), list) else []
print(len(pc))
' "$PROJECT_JSON" 2>/dev/null)"; then
    echo "[forge:loop] ERROR: proto.py dispatch returned invalid JSON." >&2
    exit 1
  fi

  PROJECT_ACTION="$(printf '%s\n' "$PARSED_LINES" | sed -n '1p')"
  DECISION="$(printf '%s\n' "$PARSED_LINES" | sed -n '2p')"
  TASK_ID="$(printf '%s\n' "$PARSED_LINES" | sed -n '3p')"
  MODE="$(printf '%s\n' "$PARSED_LINES" | sed -n '4p')"
  EXECUTION_MODE="$(printf '%s\n' "$PARSED_LINES" | sed -n '5p')"
  GH_DISCOVERY_EFF="$(printf '%s\n' "$PARSED_LINES" | sed -n '6p')"

  DISPATCH_BASE="$(printf '%s\n' "$PARSED_LINES" | sed -n '7p')"
  DISPATCH_EPOCH="$(printf '%s\n' "$PARSED_LINES" | sed -n '8p')"
  WORKER_OWNER="$(printf '%s\n' "$PARSED_LINES" | sed -n '9p')"
  ACTIVE_GOAL_ID="$(printf '%s\n' "$PARSED_LINES" | sed -n '10p')"
  REC_MODE="$(printf '%s\n' "$PARSED_LINES" | sed -n '11p')"
  REC_WORKERS="$(printf '%s\n' "$PARSED_LINES" | sed -n '12p')"
  PAR_COUNT="$(printf '%s\n' "$PARSED_LINES" | sed -n '13p')"
  REC_MODE="${REC_MODE:-serial}"
  REC_WORKERS="${REC_WORKERS:-1}"
  PAR_COUNT="${PAR_COUNT:-0}"

  EFFECTIVE_FETCH_GITHUB="$FETCH_GITHUB"
  if [ "$GH_DISCOVERY_EFF" = "1" ]; then
    EFFECTIVE_FETCH_GITHUB=1
  fi

  if [ -n "$EXPECTED_EPOCH" ]; then
    CUR_EPOCH="$(read_fencing_token)"
    if [ "$CUR_EPOCH" != "$EXPECTED_EPOCH" ]; then
      echo "[forge:loop] STALE_DISPATCH: expected epoch $EXPECTED_EPOCH, actual $CUR_EPOCH. Discard and re-dispatch." >&2
      exit 3
    fi
  fi
  if [ -n "$EXPECTED_TASK_ID" ] && [ "$TASK_ID" != "$EXPECTED_TASK_ID" ]; then
    echo "[forge:loop] STALE_DISPATCH: expected task $EXPECTED_TASK_ID, actual '${TASK_ID}' (decision=$DECISION). Discard and re-dispatch." >&2
    exit 3
  fi

  ACTUAL_EXECUTION_MODE="serial"
  EFFECTIVE_MAX_WORKERS=1
  SPAWNED_WORKERS=0
  FALLBACK_REASON="none"
  IS_UNIFIED=0
  if [ -f ".agents/coordination.json" ]; then
    IS_UNIFIED=1
  fi
  HAS_ORIGIN_FLAG=0
  if has_origin; then
    HAS_ORIGIN_FLAG=1
  fi

  if [ "$EXECUTION_MODE" = "AUTO" ]; then
    ACTUAL_EXECUTION_MODE="serial"
    SPAWNED_WORKERS=0
    FALLBACK_REASON="auto_action"
  elif [ "$PROJECT_ACTION" != "EXECUTE_SLICE" ]; then
    ACTUAL_EXECUTION_MODE="serial"
    case "$PROJECT_ACTION" in
      ROLLOVER_ARCHIVE_AND_TRIAGE|TRIAGE_AND_INIT_GOAL|RETRY_WRITEBACK|RELEASE_OR_RECOVER) SPAWNED_WORKERS=1 ;;
      *) SPAWNED_WORKERS=0 ;;
    esac
    FALLBACK_REASON="non_slice_action"
  elif [ "$DRY_RUN" -eq 1 ]; then
    ACTUAL_EXECUTION_MODE="serial"
    SPAWNED_WORKERS=0
    FALLBACK_REASON="dry_run"
  elif [ "$FORCE_SERIAL" -eq 1 ] || [ "$MAX_WORKERS" = "1" ]; then
    ACTUAL_EXECUTION_MODE="serial"
    SPAWNED_WORKERS=1
    FALLBACK_REASON="forced_serial"
  elif [ "$IS_UNIFIED" -ne 1 ]; then
    ACTUAL_EXECUTION_MODE="serial"
    SPAWNED_WORKERS=1
    FALLBACK_REASON="legacy_state"
  elif [ "$HAS_ORIGIN_FLAG" -ne 1 ]; then
    ACTUAL_EXECUTION_MODE="serial"
    SPAWNED_WORKERS=1
    FALLBACK_REASON="no_origin_remote"
  elif [ "$PAR_COUNT" -lt 2 ]; then
    ACTUAL_EXECUTION_MODE="serial"
    SPAWNED_WORKERS=1
    FALLBACK_REASON="insufficient_disjoint_candidates"
  elif [ "$FORCE_PARALLEL" -ne 1 ] && [ "$REC_MODE" != "parallel" ]; then
    ACTUAL_EXECUTION_MODE="serial"
    SPAWNED_WORKERS=1
    FALLBACK_REASON="recommended_serial"
  else
    if [ -z "$MAX_WORKERS" ] || [ "$MAX_WORKERS" = "auto" ]; then
      if [ "$REC_WORKERS" -ge 2 ] 2>/dev/null; then
        EFFECTIVE_MAX_WORKERS="$REC_WORKERS"
      else
        EFFECTIVE_MAX_WORKERS="$PAR_COUNT"
      fi
    else
      EFFECTIVE_MAX_WORKERS="$MAX_WORKERS"
    fi
    if [ "$EFFECTIVE_MAX_WORKERS" -gt "$PAR_COUNT" ] 2>/dev/null; then
      EFFECTIVE_MAX_WORKERS="$PAR_COUNT"
    fi
    if [ "$EFFECTIVE_MAX_WORKERS" -ge 2 ] 2>/dev/null; then
      ACTUAL_EXECUTION_MODE="parallel_worktree"
      SPAWNED_WORKERS="$EFFECTIVE_MAX_WORKERS"
      FALLBACK_REASON="none"
    else
      ACTUAL_EXECUTION_MODE="serial"
      SPAWNED_WORKERS=1
      FALLBACK_REASON="max_workers_le_1"
    fi
  fi

  echo "[forge:loop] round=$ROUND decision=$DECISION mode=$MODE task=$TASK_ID goal=$ACTIVE_GOAL_ID project_action=$PROJECT_ACTION execution_mode=${EXECUTION_MODE:-AGENT} recommended_mode=$REC_MODE recommended_workers=$REC_WORKERS actual_execution_mode=$ACTUAL_EXECUTION_MODE spawned_workers=$SPAWNED_WORKERS fallback_reason=$FALLBACK_REASON"

  if [ "$ACTUAL_EXECUTION_MODE" = "parallel_worktree" ]; then
    if ! "$PYTHON_BIN" .agents/scripts/proto.py check-harness-context; then
      echo "[forge:loop] ERROR: AGENT dispatch blocked in this GitHub credential context." >&2
      exit 1
    fi
    INTEGRATION_BRANCH="$("$PYTHON_BIN" -c 'import json; from pathlib import Path; p=Path(".agents/config.json"); print((json.loads(p.read_text()) if p.is_file() else {}).get("integration_branch", "dev/auto-dev"))')"
    "$PYTHON_BIN" -c 'import json, sys
d = json.loads(sys.argv[1])
limit = int(sys.argv[2])
for c in (d.get("parallel_candidates") or [])[:limit]:
    gid = str(c.get("goal_id") or "")
    tid = str(c.get("task_id") or "")
    uk = str(c.get("unit_key") or f"{gid}/{tid}")
    mode = str(c.get("mode") or "IMPLEMENT")
    scope = ",".join(str(x).strip() for x in (c.get("write_scope") or []) if str(x).strip())
    print(f"{gid}\t{tid}\t{uk}\t{mode}\t{scope}")
' "$PROJECT_JSON" "$EFFECTIVE_MAX_WORKERS" > "$PARALLEL_CAND_FILE"

    : > "$PARALLEL_WT_LIST"
    : > "$PARALLEL_CLAIMS_FILE"
    PARALLEL_PIDS=""
    _W_IDX=0
    printf '[forge:driver] PARALLEL_BATCH_START workers=%s\n' "$EFFECTIVE_MAX_WORKERS"
    PARALLEL_SPEC_FILE="$REPO_ROOT/.tmp/forge-parallel-specs-$$.tsv"
    : > "$PARALLEL_SPEC_FILE"
    BATCH_OK=0
    BATCH_FAIL=0
    BATCH_TIMEOUT_FAIL=0
    BATCH_NO_PROGRESS_FAIL=0
    BATCH_FIRST_FAIL_RC=0

    # Phase 1 (Driver Pre-Claim): sequentially create isolated worktrees and claim per-unit leases
    # to avoid concurrent .git/worktrees lock contention and ensure Driver owns the full lease table.
    while IFS="$(printf '\t')" read -r W_GID W_TID W_UK W_MODE W_SCOPE || [ -n "$W_GID" ]; do
      [ -n "$W_GID" ] || continue
      _W_IDX=$((_W_IDX + 1))
      W_OWNER="${OWNER}-w${_W_IDX}-e${DISPATCH_EPOCH}-${W_GID}-${W_TID}"
      W_WT="$REPO_ROOT/.tmp/wt-worker-${W_GID}-${W_TID}-$$"
      printf '%s\n' "$W_WT" >> "$PARALLEL_WT_LIST"
      rm -rf "$W_WT"
      if ! git -C "$REPO_ROOT" worktree add --detach "$W_WT" "$DISPATCH_BASE" >/dev/null 2>&1; then
        BATCH_FAIL=$((BATCH_FAIL + 1))
        if [ "$BATCH_FIRST_FAIL_RC" -eq 0 ]; then BATCH_FIRST_FAIL_RC=1; fi
        continue
      fi
      CLAIM_RC=0
      CLAIM_JSON="$("$PYTHON_BIN" "$W_WT/.agents/scripts/proto.py" claim-unit --goal-id "$W_GID" --task-id "$W_TID" --owner "$W_OWNER" --remote origin --branch "$INTEGRATION_BRANCH" --json)" || CLAIM_RC=$?
      if [ "$CLAIM_RC" -ne 0 ]; then
        BATCH_FAIL=$((BATCH_FAIL + 1))
        if [ "$BATCH_FIRST_FAIL_RC" -eq 0 ]; then BATCH_FIRST_FAIL_RC="$CLAIM_RC"; fi
        continue
      fi
      CLAIM_PARSED="$("$PYTHON_BIN" -c 'import json,sys
d = json.loads(sys.argv[1])
if not d.get("ok"):
    sys.exit(1)
print(int(d.get("lease_epoch", 0) or 0))
print(str(d.get("commit_sha") or ""))
' "$CLAIM_JSON" 2>/dev/null || true)"
      W_LEASE_EPOCH="$(printf '%s\n' "$CLAIM_PARSED" | sed -n '1p')"
      W_CLAIM_SHA="$(printf '%s\n' "$CLAIM_PARSED" | sed -n '2p')"
      if [ -z "$W_LEASE_EPOCH" ]; then
        BATCH_FAIL=$((BATCH_FAIL + 1))
        if [ "$BATCH_FIRST_FAIL_RC" -eq 0 ]; then BATCH_FIRST_FAIL_RC=1; fi
        continue
      fi
      printf '%s\t%s\t%s\t%s\t%s\n' "$W_GID" "$W_TID" "$W_OWNER" "$W_LEASE_EPOCH" "$INTEGRATION_BRANCH" >> "$PARALLEL_CLAIMS_FILE"
      if [ -n "$W_CLAIM_SHA" ]; then
        git -C "$W_WT" checkout --detach "$W_CLAIM_SHA" >/dev/null 2>&1 || true
      fi
      W_BEFORE_SHA="$(git -C "$W_WT" rev-parse HEAD)"
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
        "$W_GID" "$W_TID" "$W_UK" "$W_MODE" "$W_SCOPE" "$W_OWNER" "$W_WT" "$W_LEASE_EPOCH" "$W_BEFORE_SHA" >> "$PARALLEL_SPEC_FILE"
    done < "$PARALLEL_CAND_FILE"

    # Phase 2 (Parallel Worker Execution & Verification): run all harnesses + deliver-result concurrently
    # inside their isolated worktrees (no shared .git/worktrees mutations or remote pushes).
    PARALLEL_PID_MAP="$REPO_ROOT/.tmp/forge-parallel-pidmap-$$.tsv"
    : > "$PARALLEL_PID_MAP"
    while IFS="$(printf '\t')" read -r W_GID W_TID W_UK W_MODE W_SCOPE W_OWNER W_WT W_LEASE_EPOCH W_BEFORE_SHA || [ -n "$W_GID" ]; do
      [ -n "$W_GID" ] || continue
      (
        set -eu
        W_CHILD_PID=""
        W_CONTRACT_FILE=""
        cleanup_worker_child() {
          rm -f "${W_CONTRACT_FILE:-}"
          if [ -n "${W_CHILD_PID:-}" ]; then
            if command -v pkill >/dev/null 2>&1; then
              pkill -TERM -P "$W_CHILD_PID" >/dev/null 2>&1 || true
            fi
            kill -TERM "$W_CHILD_PID" >/dev/null 2>&1 || true
            wait "$W_CHILD_PID" >/dev/null 2>&1 || true
            W_CHILD_PID=""
          fi
        }
        trap 'cleanup_worker_child' EXIT
        trap 'cleanup_worker_child; exit 130' INT TERM

        mkdir -p "$W_WT/.tmp"
        W_RESULT_FILE="$W_WT/.tmp/worker-result.json"
        W_COMMIT_MSG_FILE="$W_WT/.tmp/driver-unit-commit-msg.txt"
        W_CONTRACT_FILE="$W_WT/.tmp/execution-contract-${W_GID}-${W_TID}.json"
        rm -f "$W_RESULT_FILE" "$W_COMMIT_MSG_FILE" "$W_CONTRACT_FILE"
        W_PROMPT="$("$PYTHON_BIN" - "$W_WT" "$W_GID" "$W_TID" "$W_UK" "$W_MODE" "$W_SCOPE" "$W_OWNER" "$W_LEASE_EPOCH" "$INTEGRATION_BRANCH" "$W_RESULT_FILE" "$W_CONTRACT_FILE" << 'PY_PAR_CONTRACT'
import json
import sys
from pathlib import Path

wt = Path(sys.argv[1])
gid, tid, uk, mode, scope_csv, owner, epoch_s, branch, result_file, contract_file = sys.argv[2:12]
epoch = int(epoch_s or 0)
sys.path.insert(0, str(wt / ".agents/scripts"))
import proto
from forge_lib import auto_exec

gdir = proto._resolve_goal_dir(wt, goal_id=gid or None)
tpath = gdir / "TASKS.yaml"
tdoc = proto.parse_tasks_yaml(tpath.read_text(encoding="utf-8")) if tpath.is_file() else {"tasks": []}
tobj = next((t for t in tdoc.get("tasks", []) if str(t.get("id", "")) == tid), {}) or {}
write_scope = [str(x).strip() for x in (tobj.get("write_scope") or []) if str(x).strip()]
if not write_scope and scope_csv:
    write_scope = [x.strip() for x in scope_csv.split(",") if x.strip()]
verify_cmd = str(tobj.get("verify_cmd") or "").strip()
bdd = [str(x).strip() for x in (tobj.get("bdd_criteria") or []) if str(x).strip()]
task_title = str(tobj.get("title") or "").strip()
fail_count = int(tobj.get("fail_count", 0) or 0)
review_rounds = int(tobj.get("review_rounds", 0) or 0)
auth_refs = proto._extract_goal_authority_refs(wt)
goal_title, anti_goals = proto._extract_goal_context(wt, goal_id=gid or None)

ec = auto_exec.build_execution_contract(
    action="DISPATCH",
    project_action="EXECUTE_SLICE",
    execution_mode="AGENT",
    mode=mode,
    task_id=tid,
    goal_id=gid,
    fencing_token=epoch,
    next_epoch=epoch,
    branch=branch,
    worker_owner=owner,
    write_scope=write_scope,
    verify_cmd=verify_cmd,
    authority_refs=auth_refs,
    bdd_criteria=bdd,
    fail_count=fail_count,
    review_rounds=review_rounds,
    goal_title=goal_title,
    anti_goals=anti_goals,
)
Path(contract_file).write_text(json.dumps(ec, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")

lines = [
    f"Execute Forge parallel unit {uk} ({mode}) on {branch} as {owner} inside worktree {wt} (write_scope: {scope_csv}).",
]
if goal_title:
    lines.append(f"- Goal: {goal_title}")
if anti_goals:
    lines.append(f"- Anti-goals: {'; '.join(anti_goals)}")
if task_title:
    lines.append(f"- Task: {tid} — {task_title}")
if bdd:
    lines.append(f"- BDD: {'; '.join(bdd)}")
if verify_cmd:
    lines.append(f"- Verify cmd: {verify_cmd}")
if ec["quality_obligations"]:
    lines.append(f"- Quality ({ec['role']}): " + " | ".join(ec["quality_obligations"]))
if ec["stage_obligations"]:
    lines.append(f"- Stage ({ec['stage_role']}): " + " | ".join(ec["stage_obligations"]))
lines.append(f"- Anti-exemption: {ec['anti_exemption_rule']}")
sp = ec.get("session_policy") or {}
if sp.get("continuation_rule"):
    lines.append(f"- Session policy: {sp['continuation_rule']}")
lines.append(
    f"Driver-managed contract: do NOT modify authoritative protocol files "
    f"(.agents/coordination.json, .agents/lock.json, TASKS.yaml, PROGRESS.jsonl, HANDOFF.md, RELEASE.json) "
    f"or run git commit/push; edit only product/test files within write_scope and write your structured JSON delivery result to {result_file}."
)
print("\n".join(lines))
PY_PAR_CONTRACT
)"
        W_CONTRACT_JSON="$(cat "$W_CONTRACT_FILE" 2>/dev/null || echo '{}')"

        run_parallel_harness_cmd() {
          if [ "$HARNESS_TIMEOUT" -gt 0 ] 2>/dev/null && command -v timeout >/dev/null 2>&1; then
            FORGE_DRIVER_MANAGED=1 \
            FORGE_RESULT_FILE="$W_RESULT_FILE" \
            FORGE_GOAL_ID="$W_GID" \
            FORGE_TASK_ID="$W_TID" \
            FORGE_WORKTREE_DIR="$W_WT" \
            FORGE_PARALLEL_BATCH=1 \
            FORGE_OWNER="$W_OWNER" \
            FORGE_MODE="$W_MODE" \
            FORGE_CLAIMED_EPOCH="$W_LEASE_EPOCH" \
            FORGE_EXPECTED_EPOCH="$W_LEASE_EPOCH" \
            FORGE_EXPECTED_BASE="$W_BEFORE_SHA" \
            FORGE_WRITE_SCOPE="$W_SCOPE" \
            FORGE_EXECUTION_CONTRACT="$W_CONTRACT_JSON" \
            FORGE_EXECUTION_CONTRACT_FILE="$W_CONTRACT_FILE" \
            FORGE_PROMPT="$W_PROMPT" \
            timeout --signal=TERM --kill-after=5 "$HARNESS_TIMEOUT" "$@"
          else
            FORGE_DRIVER_MANAGED=1 \
            FORGE_RESULT_FILE="$W_RESULT_FILE" \
            FORGE_GOAL_ID="$W_GID" \
            FORGE_TASK_ID="$W_TID" \
            FORGE_WORKTREE_DIR="$W_WT" \
            FORGE_PARALLEL_BATCH=1 \
            FORGE_OWNER="$W_OWNER" \
            FORGE_MODE="$W_MODE" \
            FORGE_CLAIMED_EPOCH="$W_LEASE_EPOCH" \
            FORGE_EXPECTED_EPOCH="$W_LEASE_EPOCH" \
            FORGE_EXPECTED_BASE="$W_BEFORE_SHA" \
            FORGE_WRITE_SCOPE="$W_SCOPE" \
            FORGE_EXECUTION_CONTRACT="$W_CONTRACT_JSON" \
            FORGE_EXECUTION_CONTRACT_FILE="$W_CONTRACT_FILE" \
            FORGE_PROMPT="$W_PROMPT" \
            "$@"
          fi
        }

        cd "$W_WT"
        W_RC=0
        if [ -n "${FORGE_HARNESS_CMD:-}" ]; then
          run_parallel_harness_cmd sh -c "$FORGE_HARNESS_CMD" &
          W_CHILD_PID=$!
          wait "$W_CHILD_PID" || W_RC=$?
          W_CHILD_PID=""
        else
          case "$HARNESS" in
            codex)
              run_parallel_harness_cmd codex exec "$W_PROMPT" &
              W_CHILD_PID=$!
              wait "$W_CHILD_PID" || W_RC=$?
              W_CHILD_PID=""
              ;;
            claude)
              run_parallel_harness_cmd claude -p "$W_PROMPT" &
              W_CHILD_PID=$!
              wait "$W_CHILD_PID" || W_RC=$?
              W_CHILD_PID=""
              ;;
            opencode)
              run_parallel_harness_cmd opencode run "$W_PROMPT" &
              W_CHILD_PID=$!
              wait "$W_CHILD_PID" || W_RC=$?
              W_CHILD_PID=""
              ;;
            *)
              echo "[forge:loop] Unknown harness '$HARNESS' for parallel worker." >&2
              W_RC=2
              ;;
          esac
        fi

        if [ "$W_RC" -ne 0 ]; then
          exit "$W_RC"
        fi

        W_HAD_RESULT=0
        if [ -f "$W_RESULT_FILE" ]; then
          W_HAD_RESULT=1
        fi
        DELIV_RC=0
        "$PYTHON_BIN" "$W_WT/.agents/scripts/proto.py" deliver-result \
          --unit-mode --goal-id "$W_GID" --task-id "$W_TID" \
          --result-file "$W_RESULT_FILE" --owner "$W_OWNER" \
          --expected-epoch "$W_LEASE_EPOCH" --base-sha "$W_BEFORE_SHA" \
          --no-unlock --write-commit-msg "$W_COMMIT_MSG_FILE" --json >/dev/null || DELIV_RC=$?
        if [ "$DELIV_RC" -ne 0 ]; then
          rm -f "$W_RESULT_FILE" "$W_COMMIT_MSG_FILE" "${W_CONTRACT_FILE:-}"
          if [ "$W_HAD_RESULT" -eq 0 ]; then
            W_DIRTY_CNT="$(git -C "$W_WT" status --porcelain 2>/dev/null | wc -l | tr -d ' ')"
            W_CUR_HEAD="$(git -C "$W_WT" rev-parse HEAD 2>/dev/null || echo "")"
            if [ "$W_DIRTY_CNT" = "0" ] && [ "$W_CUR_HEAD" = "$W_BEFORE_SHA" ]; then
              exit 4
            fi
            exit 1
          fi
          exit 1
        fi

        rm -f "$W_RESULT_FILE" "$W_CONTRACT_FILE"
        git -C "$W_WT" add -A
        if [ -f "$W_COMMIT_MSG_FILE" ]; then
          git -C "$W_WT" commit -F "$W_COMMIT_MSG_FILE" >/dev/null 2>&1 || true
          rm -f "$W_COMMIT_MSG_FILE"
        else
          git -C "$W_WT" commit -m "forge(unit): ${W_UK} [epoch=${W_LEASE_EPOCH}]" >/dev/null 2>&1 || true
        fi
        W_AFTER_SHA="$(git -C "$W_WT" rev-parse HEAD)"
        if [ "$W_AFTER_SHA" = "$W_BEFORE_SHA" ]; then
          exit 4
        fi
      ) &
      _wpid=$!
      PARALLEL_PIDS="$PARALLEL_PIDS $_wpid"
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
        "$_wpid" "$W_GID" "$W_TID" "$W_UK" "$W_SCOPE" "$W_OWNER" "$W_WT" "$W_LEASE_EPOCH" >> "$PARALLEL_PID_MAP"
    done < "$PARALLEL_SPEC_FILE"

    # Phase 3 (Driver Trusted Integration & Lease Recovery): wait for each worker, then sequentially
    # integrate verified worktrees via integrate-unit (with full cross-module drift guard) or release
    # failed/timed-out/no-progress leases cleanly via release-unit.
    while IFS="$(printf '\t')" read -r _wp W_GID W_TID W_UK W_SCOPE W_OWNER W_WT W_LEASE_EPOCH || [ -n "$_wp" ]; do
      [ -n "$_wp" ] || continue
      _wrc=0
      wait "$_wp" || _wrc=$?
      if [ "$_wrc" -eq 0 ]; then
        W_TX_ID="tx-${W_GID}-${W_TID}-${W_LEASE_EPOCH}-$$"
        INT_RC=0
        "$PYTHON_BIN" "$W_WT/.agents/scripts/proto.py" integrate-unit \
          --goal-id "$W_GID" --task-id "$W_TID" --owner "$W_OWNER" \
          --lease-epoch "$W_LEASE_EPOCH" --tx-id "$W_TX_ID" \
          --worktree "$W_WT" --remote origin --branch "$INTEGRATION_BRANCH" \
          --scope-paths "$W_SCOPE" --max-cas-retries 5 --json >/dev/null || INT_RC=$?
        if [ "$INT_RC" -eq 0 ]; then
          BATCH_OK=$((BATCH_OK + 1))
        else
          "$PYTHON_BIN" "$REPO_ROOT/.agents/scripts/proto.py" release-unit \
            --goal-id "$W_GID" --task-id "$W_TID" --owner "$W_OWNER" \
            --lease-epoch "$W_LEASE_EPOCH" --remote origin --branch "$INTEGRATION_BRANCH" \
            --reason "integrate_unit_failed" --json >/dev/null 2>&1 || true
          BATCH_FAIL=$((BATCH_FAIL + 1))
          if [ "$BATCH_FIRST_FAIL_RC" -eq 0 ]; then
            BATCH_FIRST_FAIL_RC="$INT_RC"
          fi
        fi
      else
        _rel_reason="harness_failed"
        if [ "$_wrc" -eq 124 ]; then
          _rel_reason="timeout"
          BATCH_TIMEOUT_FAIL=$((BATCH_TIMEOUT_FAIL + 1))
        elif [ "$_wrc" -eq 4 ]; then
          _rel_reason="no_progress_exit_zero"
          BATCH_NO_PROGRESS_FAIL=$((BATCH_NO_PROGRESS_FAIL + 1))
        fi
        "$PYTHON_BIN" "$REPO_ROOT/.agents/scripts/proto.py" release-unit \
          --goal-id "$W_GID" --task-id "$W_TID" --owner "$W_OWNER" \
          --lease-epoch "$W_LEASE_EPOCH" --remote origin --branch "$INTEGRATION_BRANCH" \
          --reason "$_rel_reason" --json >/dev/null 2>&1 || true
        BATCH_FAIL=$((BATCH_FAIL + 1))
        if [ "$BATCH_FIRST_FAIL_RC" -eq 0 ]; then
          BATCH_FIRST_FAIL_RC="$_wrc"
        fi
      fi
    done < "$PARALLEL_PID_MAP"
    rm -f "$PARALLEL_SPEC_FILE" "$PARALLEL_PID_MAP"
    PARALLEL_PIDS=""
    cleanup_parallel_worktrees
    rm -f "$PARALLEL_CLAIMS_FILE"

    if has_origin; then
      sync_integration >/dev/null 2>&1 || true
    fi
    printf '[forge:driver] PARALLEL_BATCH_DONE ok=%s fail=%s\n' "$BATCH_OK" "$BATCH_FAIL"
    echo "[forge:loop] Parallel worktree batch completed (ok=$BATCH_OK fail=$BATCH_FAIL spawned_workers=$SPAWNED_WORKERS)."

    if [ "$BATCH_OK" -eq 0 ]; then
      if [ "$BATCH_TIMEOUT_FAIL" -gt 0 ]; then
        BATCH_CLASS_RC=124
        printf '[forge:driver] UNKNOWN_TIMEOUT PARALLEL_BATCH\n'
      elif [ "$BATCH_NO_PROGRESS_FAIL" -gt 0 ]; then
        BATCH_CLASS_RC=4
        printf '[forge:driver] NO_PROGRESS PARALLEL_BATCH\n'
      else
        BATCH_CLASS_RC="${BATCH_FIRST_FAIL_RC:-1}"
        printf '[forge:driver] HARNESS_FAILED PARALLEL_BATCH\n'
      fi
      LAST_HARNESS_RC="$BATCH_CLASS_RC"
      CONSECUTIVE_FAILURES=$((CONSECUTIVE_FAILURES + 1))
      if [ "$MAX_ROUNDS" -eq 1 ]; then
        exit "$BATCH_CLASS_RC"
      fi
      if [ "$CONSECUTIVE_FAILURES" -ge "$MAX_FAILURES" ]; then
        echo "[forge:loop] ERROR: Reached max consecutive parallel batch failures ($MAX_FAILURES). Stopping." >&2
        exit "$BATCH_CLASS_RC"
      fi
    else
      LAST_HARNESS_RC=0
      CONSECUTIVE_FAILURES=0
    fi
    if [ "$SLEEP_SECS" -gt 0 ] && [ "$ROUND" -lt "$MAX_ROUNDS" ]; then
      sleep "$SLEEP_SECS"
    fi
    continue
  fi

  if [ "$EXECUTION_MODE" = "AUTO" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
      echo "[forge:loop] DRY_RUN auto ($PROJECT_ACTION): $PYTHON_BIN .agents/scripts/proto.py run-auto --apply --owner '$OWNER' --json"
      exit 0
    fi
    AUTO_RC=0
    AUTO_JSON="$(run_auto_exec)" || AUTO_RC=$?
    printf '[forge:driver] AUTO %s\n' "$PROJECT_ACTION"
    AUTO_ADV="$($PYTHON_BIN -c 'import json,sys
try:
    d = json.loads(sys.argv[1])
    print("true" if d.get("state_advanced") else "false")
except Exception:
    print("false")
' "$AUTO_JSON" 2>/dev/null || echo "false")"
    if [ "$AUTO_RC" -ne 0 ] || [ "$AUTO_ADV" != "true" ]; then
      printf '[forge:driver] AUTO_FAILED %s\n' "$PROJECT_ACTION"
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
      printf '[forge:driver] AUTO_SUCCEEDED %s\n' "$PROJECT_ACTION"
      echo "[forge:loop] AUTO action ($PROJECT_ACTION) completed and advanced state without invoking LLM."
    fi
    if [ "$CONSECUTIVE_FAILURES" -gt 0 ] && [ "$ROUND" -lt "$MAX_ROUNDS" ]; then
      printf '[forge:driver] RETRY %s\n' "$PROJECT_ACTION"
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
      printf '[forge:driver] STOP %s\n' "$PROJECT_ACTION"
      echo "[forge:loop] Stopping cleanly ($PROJECT_ACTION / $DECISION)."
      exit 0
      ;;
    ROLLOVER_ARCHIVE_AND_TRIAGE|TRIAGE_AND_INIT_GOAL|RETRY_WRITEBACK|RELEASE_OR_RECOVER|EXECUTE_SLICE)
      PROMPT="$(printf '%s\n' "$PROJECT_JSON" | "$PYTHON_BIN" -c 'import json,sys; print(json.load(sys.stdin)["worker_prompt"])')"
      EXECUTION_CONTRACT_JSON="$(printf '%s\n' "$PROJECT_JSON" | "$PYTHON_BIN" -c 'import json,sys; print(json.dumps(json.load(sys.stdin).get("execution_contract") or {}, separators=(",", ":")))')"
      EXECUTION_CONTRACT_FILE="$REPO_ROOT/.tmp/execution-contract-${TASK_ID:-project}-$$.json"
      printf '%s\n' "$EXECUTION_CONTRACT_JSON" > "$EXECUTION_CONTRACT_FILE"
      LOCK_MODE="$(printf '%s\n' "$PROJECT_JSON" | "$PYTHON_BIN" -c 'import json,sys; print(((json.load(sys.stdin).get("execution_contract") or {}).get("git_protocol") or {}).get("lock_mode", "per_slice_remote_cas"))')"
      if [ "$DRY_RUN" -eq 1 ]; then
        echo "[forge:loop] DRY_RUN prompt: $PROMPT"
        rm -f "${EXECUTION_CONTRACT_FILE:-}"
        exit 0
      fi
      if [ -z "$PROMPT" ] || [ -z "$DISPATCH_BASE" ] || [ "$(git rev-parse --verify HEAD)" != "$DISPATCH_BASE" ]; then
        echo "[forge:loop] STALE_DISPATCH: work package no longer matches local HEAD." >&2
        exit 3
      fi

      if ! "$PYTHON_BIN" .agents/scripts/proto.py check-harness-context; then
        echo "[forge:loop] ERROR: AGENT dispatch blocked in this GitHub credential context." >&2
        exit 1
      fi

      BEFORE_SNAP="$($PYTHON_BIN .agents/scripts/proto.py snapshot-state --json)"
      RESULT_FILE="$REPO_ROOT/.tmp/worker-result.json"
      CLAIMED_EPOCH="$DISPATCH_EPOCH"
      DRIVER_CLAIMED=0
      if [ "$DRIVER_MANAGED" = "1" ] && [ "$PROJECT_ACTION" = "EXECUTE_SLICE" ] && [ -n "$TASK_ID" ]; then
        rm -f "$RESULT_FILE"
        LOCK_MSG_FILE="$REPO_ROOT/.tmp/driver-lock-msg.txt"
        if ! "$PYTHON_BIN" .agents/scripts/proto.py lock --owner "$WORKER_OWNER" --task-id "$TASK_ID" --expected-epoch "$DISPATCH_EPOCH" --write-commit-msg "$LOCK_MSG_FILE"; then
          echo "[forge:loop] ERROR: Driver pre-claim lock failed for $TASK_ID (expected epoch $DISPATCH_EPOCH)." >&2
          exit 3
        fi
        _STATE_FILE="$(state_lock_file)"
        git add "$_STATE_FILE"
        git commit -F "$LOCK_MSG_FILE"
        if has_origin; then
          INTEGRATION_BRANCH="$("$PYTHON_BIN" -c 'import json; from pathlib import Path; p=Path(".agents/config.json"); print((json.loads(p.read_text()) if p.is_file() else {}).get("integration_branch", "dev/auto-dev"))')"
          if ! git push origin "HEAD:refs/heads/$INTEGRATION_BRANCH"; then
            echo "[forge:loop] ERROR: Driver pre-claim CAS push failed." >&2
            exit 3
          fi
        fi
        CLAIMED_EPOCH="$(read_fencing_token)"
        DRIVER_CLAIMED=1
      fi

      HARNESS_RC=0
      if [ -n "${FORGE_HARNESS_CMD:-}" ]; then
        printf '[forge:driver] AGENT %s\n' "$PROJECT_ACTION"
        run_harness_cmd sh -c "$FORGE_HARNESS_CMD" || HARNESS_RC=$?
      else
        case "$HARNESS" in
          codex)
            printf '[forge:driver] AGENT %s\n' "$PROJECT_ACTION"
            run_harness_cmd codex exec "$PROMPT" || HARNESS_RC=$?
            ;;
          claude)
            printf '[forge:driver] AGENT %s\n' "$PROJECT_ACTION"
            run_harness_cmd claude -p "$PROMPT" || HARNESS_RC=$?
            ;;
          opencode)
            printf '[forge:driver] AGENT %s\n' "$PROJECT_ACTION"
            run_harness_cmd opencode run "$PROMPT" || HARNESS_RC=$?
            ;;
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
        rm -f "${EXECUTION_CONTRACT_FILE:-}"
        FAIL_CLASS_JSON="$($PYTHON_BIN .agents/scripts/proto.py classify-failure --exit-code "$HARNESS_RC" --context "$PROJECT_ACTION" --json 2>/dev/null || echo '{"failure_class":"logic","execution_outcome":"FAIL","increment_logic_fail_count":true}')"
        FAIL_CLASS="$($PYTHON_BIN -c 'import json,sys; d=json.loads(sys.argv[1]); print(d.get("failure_class","logic"))' "$FAIL_CLASS_JSON" 2>/dev/null || echo "logic")"
        if [ "$FAIL_CLASS" = "unknown_timeout" ]; then
          printf '[forge:driver] UNKNOWN_TIMEOUT %s\n' "$PROJECT_ACTION"
          # Bounded recovery: release driver-held lease cleanly without incrementing logic fail_count
          if [ "$DRIVER_CLAIMED" = "1" ]; then
            driver_release_lock
            DRIVER_CLAIMED=0
          fi
        else
          printf '[forge:driver] HARNESS_FAILED %s\n' "$PROJECT_ACTION"
          if [ "$DRIVER_CLAIMED" = "1" ]; then
            driver_release_lock
            DRIVER_CLAIMED=0
          fi
        fi
        LAST_HARNESS_RC="$HARNESS_RC"
        CONSECUTIVE_FAILURES=$((CONSECUTIVE_FAILURES + 1))
        echo "[forge:loop] WARN: Harness exited with code $HARNESS_RC (class=$FAIL_CLASS, $CONSECUTIVE_FAILURES/$MAX_FAILURES consecutive failures)." >&2
        if [ "$MAX_ROUNDS" -eq 1 ]; then
          echo "[forge:loop] ERROR: Single-slice delegated harness failed with code $HARNESS_RC (class=$FAIL_CLASS)." >&2
          exit "$HARNESS_RC"
        fi
        if [ "$CONSECUTIVE_FAILURES" -ge "$MAX_FAILURES" ]; then
          echo "[forge:loop] ERROR: Reached max consecutive harness failures ($MAX_FAILURES). Stopping." >&2
          exit 1
        fi
      else
        if [ "$DRIVER_MANAGED" = "1" ] && [ "$PROJECT_ACTION" = "EXECUTE_SLICE" ] && [ -n "$TASK_ID" ]; then
          UNLOCK_MSG_FILE="$REPO_ROOT/.tmp/driver-unlock-msg.txt"
          if ! "$PYTHON_BIN" .agents/scripts/proto.py deliver-result --result-file "$RESULT_FILE" --owner "$WORKER_OWNER" --expected-epoch "$CLAIMED_EPOCH" --write-commit-msg "$UNLOCK_MSG_FILE" --json; then
            echo "[forge:loop] ERROR: Driver post-settlement deliver-result failed for $TASK_ID." >&2
            rm -f "$RESULT_FILE" "${EXECUTION_CONTRACT_FILE:-}"
            if [ "$DRIVER_CLAIMED" = "1" ]; then
              driver_release_lock
              DRIVER_CLAIMED=0
            fi
            LAST_HARNESS_RC=4
            CONSECUTIVE_FAILURES=$((CONSECUTIVE_FAILURES + 1))
            if [ "$MAX_ROUNDS" -eq 1 ]; then
              exit 4
            fi
            continue
          fi
          rm -f "$RESULT_FILE" "${EXECUTION_CONTRACT_FILE:-}"
          git add -A
          git commit -F "$UNLOCK_MSG_FILE"
          DRIVER_CLAIMED=0
          if has_origin; then
            INTEGRATION_BRANCH="$("$PYTHON_BIN" -c 'import json; from pathlib import Path; p=Path(".agents/config.json"); print((json.loads(p.read_text()) if p.is_file() else {}).get("integration_branch", "dev/auto-dev"))')"
            if ! git push origin "HEAD:refs/heads/$INTEGRATION_BRANCH"; then
              echo "[forge:loop] ERROR: Driver post-settlement CAS push failed." >&2
              exit 3
            fi
          fi
        fi
        rm -f "${EXECUTION_CONTRACT_FILE:-}"
        PROG_RC=0
        if has_origin; then
          $PYTHON_BIN .agents/scripts/proto.py verify-progress --before-json "$BEFORE_SNAP" --task-id "$TASK_ID" --owner "$WORKER_OWNER" --require-remote --json >/dev/null 2>&1 || PROG_RC=$?
        else
          $PYTHON_BIN .agents/scripts/proto.py verify-progress --before-json "$BEFORE_SNAP" --task-id "$TASK_ID" --owner "$WORKER_OWNER" --json >/dev/null 2>&1 || PROG_RC=$?
        fi
        if [ "$PROG_RC" -ne 0 ]; then
          LAST_HARNESS_RC=4
          printf '[forge:driver] NO_PROGRESS %s\n' "$PROJECT_ACTION"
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

  if [ "$CONSECUTIVE_FAILURES" -gt 0 ] && [ "$ROUND" -lt "$MAX_ROUNDS" ]; then
    printf '[forge:driver] RETRY %s\n' "$PROJECT_ACTION"
  fi
  if [ "$SLEEP_SECS" -gt 0 ] && [ "$ROUND" -lt "$MAX_ROUNDS" ]; then
    sleep "$SLEEP_SECS"
  fi
done

if [ "$LAST_HARNESS_RC" -ne 0 ]; then
  echo "[forge:loop] ERROR: Exiting with last harness failure code $LAST_HARNESS_RC after $MAX_ROUNDS rounds." >&2
  exit "$LAST_HARNESS_RC"
fi
echo "[forge:loop] Reached max rounds ($MAX_ROUNDS)."
