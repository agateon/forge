"""Deterministic AUTO execution classification, runner, and progress verification.

Implements Forge v0.4.0 §4 & §5.3 deterministic-first execution (F4-C2):
- Classifies unified project decisions into `execution_mode`: AUTO | AGENT | STOP.
- Executes deterministic program-only actions (`run_auto`) without invoking an LLM
  (pre-claim dirty lock recovery, idempotent writeback retry, completed-goal archive,
  and deterministic invariant preflight checks).
- Snapshots and compares authoritative repository/protocol state (`snapshot_state`,
  `compare_snapshots`) so worker `exit 0` with zero observable progress is flagged
  as `NO_PROGRESS_EXIT_ZERO` rather than success.
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

STOP_PROJECT_ACTIONS = {
    "WRONG_BRANCH",
    "STOP_REVOKED",
    "STOP_GOAL_COMPLETED",
    "WAIT_FOR_WORK",
    "WAIT_ACTIVE_LEASE",
    "BLOCKED_GOAL",
    "ERROR",
}

AUTO_PROJECT_ACTIONS = {
    "RETRY_WRITEBACK",
    "ROLLOVER_ARCHIVE_AND_TRIAGE",
}

AGENT_PROJECT_ACTIONS = {
    "EXECUTE_SLICE",
    "RELEASE_OR_RECOVER",
    "TRIAGE_AND_INIT_GOAL",
}

HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def classify_execution_mode(
    project_decision: dict[str, Any],
    *,
    pre_claim_anomaly: dict[str, Any] | None = None,
    lock_status: str = "",
) -> tuple[str, list[str]]:
    """Classify a project decision into (execution_mode, auto_actions).

    Returns:
      - `("AUTO", [...])` when a deterministic program action can advance/recover
        state directly without waking an LLM.
      - `("AGENT", ["check"])` when semantic/implementation/review reasoning is
        required (with deterministic preflight available).
      - `("STOP", [])` when no work should execute (idle, active lease, revoked,
        blocked, completed single-goal, or branch error).
    """
    project_action = str(project_decision.get("project_action") or "ERROR")
    if project_action in {"WRONG_BRANCH", "STOP_REVOKED"}:
        return "STOP", []

    if (
        isinstance(pre_claim_anomaly, dict)
        and pre_claim_anomaly.get("safe_auto_recoverable")
        and (lock_status == "locked" or project_action == "WAIT_ACTIVE_LEASE")
    ):
        return "AUTO", ["recover_preclaim"]

    if project_action in STOP_PROJECT_ACTIONS:
        return "STOP", []

    if project_action == "RETRY_WRITEBACK":
        return "AUTO", ["execute_writeback"]

    if project_action == "ROLLOVER_ARCHIVE_AND_TRIAGE":
        return "AUTO", ["archive"]

    if project_action in AGENT_PROJECT_ACTIONS:
        return "AGENT", ["check"]

    return "STOP", []


def _git_head_sha(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def snapshot_state(
    repo_root: Path,
    *,
    parse_tasks_fn: Callable[[str], dict[str, Any]],
    progress_entries_fn: Callable[[str], list[dict[str, Any]]],
    load_project_state_fn: Callable[[Path], dict[str, Any]],
) -> dict[str, Any]:
    """Capture a compact deterministic snapshot of authoritative Git + protocol state."""
    head_sha = _git_head_sha(repo_root)

    lock_path = repo_root / ".agents/lock.json"
    lock_data: dict[str, Any] = {}
    if lock_path.is_file():
        try:
            raw_lock = json.loads(lock_path.read_text(encoding="utf-8"))
            if isinstance(raw_lock, dict):
                lock_data = raw_lock
        except (OSError, ValueError):
            lock_data = {}

    fencing_token = int(lock_data.get("fencing_token", 0) or 0)
    lock_status = str(lock_data.get("status", "unlocked"))
    lock_owner = str(lock_data.get("owner", ""))

    tasks_path = repo_root / ".agents/current/TASKS.yaml"
    task_statuses: dict[str, str] = {}
    if tasks_path.is_file():
        try:
            doc = parse_tasks_fn(tasks_path.read_text(encoding="utf-8"))
            for t in doc.get("tasks", []):
                if isinstance(t, dict) and t.get("id"):
                    task_statuses[str(t["id"])] = str(t.get("status", ""))
        except Exception:
            task_statuses = {}
    task_statuses = dict(sorted(task_statuses.items()))

    progress_path = repo_root / ".agents/current/PROGRESS.jsonl"
    progress_count = 0
    if progress_path.is_file():
        try:
            progress_count = len(progress_entries_fn(progress_path.read_text(encoding="utf-8")))
        except Exception:
            progress_count = 0

    pstate = load_project_state_fn(repo_root)
    raw_wbs = pstate.get("pending_writebacks", [])
    writeback_statuses: dict[str, str] = {}
    if isinstance(raw_wbs, list):
        for wb in raw_wbs:
            if isinstance(wb, dict) and wb.get("id"):
                writeback_statuses[str(wb["id"])] = str(wb.get("status", ""))
    writeback_statuses = dict(sorted(writeback_statuses.items()))
    writeback_count = len(writeback_statuses)

    archive_dir = repo_root / ".agents/archive"
    archived_goals_count = (
        sum(1 for p in archive_dir.iterdir() if p.is_dir()) if archive_dir.is_dir() else 0
    )

    return {
        "head_sha": head_sha,
        "fencing_token": fencing_token,
        "lock_status": lock_status,
        "lock_owner": lock_owner,
        "task_statuses": task_statuses,
        "progress_count": progress_count,
        "writeback_count": writeback_count,
        "writeback_statuses": writeback_statuses,
        "archived_goals_count": archived_goals_count,
    }


def parse_before_snapshot(raw: str) -> dict[str, Any]:
    """Parse `--before-json` input (inline JSON, path to JSON file, or bare Git SHA)."""
    text = raw.strip()
    if not text:
        raise ValueError("Empty --before-json argument.")
    if text.startswith("{"):
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            raise ValueError("--before-json must decode to a JSON object.")
        return parsed
    candidate_path = Path(text)
    if candidate_path.is_file():
        parsed = json.loads(candidate_path.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError(f"Snapshot file {candidate_path} must contain a JSON object.")
        return parsed
    if HEX_SHA_RE.match(text):
        return {"head_sha": text, "_sha_only": True}
    raise ValueError(
        f"Invalid --before-json value {raw!r}: expected JSON object, path to snapshot JSON file, or Git SHA."
    )


def compare_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """Compare before/after state snapshots and flag zero-progress transitions."""
    if before.get("_sha_only"):
        b_sha = str(before.get("head_sha", ""))
        a_sha = str(after.get("head_sha", ""))
        changed = ["head_sha"] if (b_sha != a_sha) else []
    else:
        tracked_fields = (
            "head_sha",
            "fencing_token",
            "lock_status",
            "task_statuses",
            "progress_count",
            "writeback_count",
            "writeback_statuses",
            "archived_goals_count",
        )
        changed = [f for f in tracked_fields if before.get(f) != after.get(f)]

    advanced = bool(changed)
    return {
        "state_advanced": advanced,
        "changes": changed,
        "reason": "STATE_ADVANCED" if advanced else "NO_PROGRESS_EXIT_ZERO",
        "before": {k: v for k, v in before.items() if not k.startswith("_")},
        "after": after,
    }


def _call_quiet(fn: Callable[..., int], *args: Any, **kwargs: Any) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = fn(*args, **kwargs)
    return rc, buf.getvalue().strip()


def run_auto_action(
    repo_root: Path,
    *,
    owner: str = "forge-auto",
    inputs_file: str | Path | None = None,
    fetch_github: bool = False,
    allow_any_branch: bool = False,
    apply: bool = False,
    compute_project_decision_fn: Callable[..., dict[str, Any]],
    detect_pre_claim_anomaly_fn: Callable[[Path], dict[str, Any]],
    check_invariants_fn: Callable[[Path], list[str]],
    cmd_recover_preclaim_fn: Callable[..., int],
    cmd_execute_writeback_fn: Callable[..., int],
    cmd_archive_fn: Callable[..., int],
    parse_tasks_fn: Callable[[str], dict[str, Any]],
    progress_entries_fn: Callable[[str], list[dict[str, Any]]],
    load_project_state_fn: Callable[[Path], dict[str, Any]],
) -> tuple[int, dict[str, Any]]:
    """Execute deterministic program-only actions without invoking any LLM."""
    before = snapshot_state(
        repo_root,
        parse_tasks_fn=parse_tasks_fn,
        progress_entries_fn=progress_entries_fn,
        load_project_state_fn=load_project_state_fn,
    )

    decision = compute_project_decision_fn(
        repo_root,
        inputs_file=inputs_file,
        fetch_github=fetch_github,
        allow_any_branch=allow_any_branch,
    )
    anomaly = detect_pre_claim_anomaly_fn(repo_root)
    execution_mode, auto_actions = classify_execution_mode(
        decision,
        pre_claim_anomaly=anomaly,
        lock_status=before["lock_status"],
    )
    project_action = str(decision.get("project_action") or "ERROR")

    rc = 0
    executed = False
    action_name = auto_actions[0] if auto_actions else project_action
    details: dict[str, Any] = {
        "owner": owner,
        "auto_actions": auto_actions,
    }
    reason = str(decision.get("reason") or "")

    if project_action == "WRONG_BRANCH":
        rc = 1
        executed = False
        action_name = "WRONG_BRANCH"
    elif execution_mode == "STOP":
        check_errs = check_invariants_fn(repo_root)
        details["check_errors"] = check_errs
        executed = False
        action_name = project_action
        if check_errs:
            rc = 1
            reason = f"{reason} (preflight check failed with {len(check_errs)} error(s))".strip()
    elif execution_mode == "AUTO":
        if action_name == "recover_preclaim":
            if apply:
                rc, out = _call_quiet(cmd_recover_preclaim_fn, repo_root, as_json=False)
                executed = True
                details["output"] = out
                reason = "Recovered uncommitted .agents/lock.json pre-claim anomaly." if rc == 0 else out
            else:
                reason = "DRY_RUN: would execute recover_preclaim for uncommitted .agents/lock.json."
        elif action_name == "execute_writeback":
            pstate = load_project_state_fn(repo_root)
            pending_wbs = [
                wb
                for wb in pstate.get("pending_writebacks", [])
                if isinstance(wb, dict) and wb.get("status") in {"pending", "failed"}
            ]
            wb_results: list[dict[str, Any]] = []
            if apply:
                executed = True
                for wb in pending_wbs:
                    wb_id = str(wb.get("id", ""))
                    goal_id = str(wb.get("goal_id", ""))
                    candidate = str(wb.get("candidate", ""))
                    delivery_state = str(wb.get("delivery_state", "released"))
                    body = f"Forge deterministic writeback: Goal {goal_id} ({delivery_state}) candidate {candidate}."
                    w_rc, w_out = _call_quiet(
                        cmd_execute_writeback_fn,
                        repo_root,
                        wb_id=wb_id,
                        body=body,
                        dry_run=False,
                        as_json=False,
                    )
                    wb_results.append({"wb_id": wb_id, "exit_code": w_rc, "output": w_out})
                    if w_rc != 0:
                        rc = 1
                details["writebacks"] = wb_results
                reason = (
                    f"Executed {len(wb_results)} deterministic writeback(s)."
                    if rc == 0
                    else f"One or more deterministic writebacks failed ({len(wb_results)} attempted)."
                )
            else:
                details["pending_writebacks"] = [str(wb.get("id", "")) for wb in pending_wbs]
                reason = f"DRY_RUN: would execute {len(pending_wbs)} pending/failed writeback(s)."
        elif action_name == "archive":
            if apply:
                rc, out = _call_quiet(cmd_archive_fn, repo_root, dry_run=False)
                executed = True
                details["output"] = out
                reason = "Archived completed Goal deterministically." if rc == 0 else out
            else:
                rc, out = _call_quiet(cmd_archive_fn, repo_root, dry_run=True)
                details["output"] = out
                reason = "DRY_RUN: archive preconditions validated." if rc == 0 else out
    else:
        # AGENT mode: only run deterministic preflight check; never invoke LLM
        action_name = "preflight_check"
        check_errs = check_invariants_fn(repo_root)
        details["check_errors"] = check_errs
        details["requires_agent"] = True
        executed = True
        if check_errs:
            rc = 1
            reason = f"Preflight check failed with {len(check_errs)} error(s) before AGENT dispatch."
        else:
            reason = f"Preflight check passed; {project_action} requires AGENT execution."

    after = snapshot_state(
        repo_root,
        parse_tasks_fn=parse_tasks_fn,
        progress_entries_fn=progress_entries_fn,
        load_project_state_fn=load_project_state_fn,
    )
    progress = compare_snapshots(before, after)

    payload = {
        "execution_mode": execution_mode,
        "project_action": project_action,
        "action": action_name,
        "applied": bool(apply),
        "executed": executed,
        "state_advanced": progress["state_advanced"],
        "changes": progress["changes"],
        "before_snapshot": before,
        "after_snapshot": after,
        "details": details,
        "reason": reason,
    }
    return rc, payload
