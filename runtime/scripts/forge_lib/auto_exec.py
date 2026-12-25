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
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

try:
    from . import coordination
except ImportError:  # pragma: no cover
    _coord_spec = importlib.util.spec_from_file_location(
        "forge_lib.coordination",
        Path(__file__).resolve().with_name("coordination.py"),
    )
    if _coord_spec is None or _coord_spec.loader is None:
        raise
    coordination = importlib.util.module_from_spec(_coord_spec)
    _coord_spec.loader.exec_module(coordination)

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

SUPPORTED_ORCHESTRATION_MODES: tuple[str, ...] = (
    "external_loop",
    "harness_session",
    "timer_event",
    "agent_wakeup",
    "restricted_handoff",
)


def build_orchestration_context(
    *,
    state_layout: str,
    runnable_units_count: int,
    active_goals_count: int,
    selected_goal_id: str = "",
    evaluated_goals: list[str] | None = None,
) -> dict[str, Any]:
    """Build mode-neutral orchestration metadata for dispatch responses (U6-C2)."""
    ctx: dict[str, Any] = {
        "state_layout": "unified" if state_layout == "unified" else "legacy",
        "runnable_units_count": max(0, int(runnable_units_count)),
        "active_goals_count": max(0, int(active_goals_count)),
        "supported_modes": list(SUPPORTED_ORCHESTRATION_MODES),
    }
    if selected_goal_id:
        ctx["selected_goal_id"] = str(selected_goal_id)
    if evaluated_goals:
        ctx["evaluated_goals"] = [str(g) for g in evaluated_goals]
    return ctx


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


def _git_cmd(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )


def _git_head_sha(repo_root: Path) -> str:
    proc = _git_cmd(repo_root, "rev-parse", "HEAD")
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _git_current_branch(repo_root: Path) -> str:
    proc = _git_cmd(repo_root, "symbolic-ref", "--short", "HEAD")
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _git_remote_head_sha(repo_root: Path) -> str:
    proc = _git_cmd(repo_root, "rev-parse", "@{u}")
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    branch = _git_current_branch(repo_root)
    if branch:
        proc2 = _git_cmd(repo_root, "rev-parse", f"origin/{branch}")
        if proc2.returncode == 0 and proc2.stdout.strip():
            return proc2.stdout.strip()
    return ""


def _git_has_origin(repo_root: Path) -> bool:
    proc = _git_cmd(repo_root, "remote", "get-url", "origin")
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _git_working_tree_dirty(repo_root: Path) -> bool:
    proc = _git_cmd(repo_root, "status", "--porcelain")
    return proc.returncode == 0 and bool(proc.stdout.strip())


def snapshot_state(
    repo_root: Path,
    *,
    parse_tasks_fn: Callable[[str], dict[str, Any]],
    progress_entries_fn: Callable[[str], list[dict[str, Any]]],
    load_project_state_fn: Callable[[Path], dict[str, Any]],
    ref: str = "",
) -> dict[str, Any]:
    """Capture a compact deterministic snapshot of authoritative Git + protocol state."""
    head_sha = _git_head_sha(repo_root)
    remote_head_sha = _git_remote_head_sha(repo_root)
    working_tree_dirty = _git_working_tree_dirty(repo_root)

    def read(path: str) -> str:
        if ref:
            proc = _git_cmd(repo_root, "show", f"{ref}:{path}")
            return proc.stdout if proc.returncode == 0 else ""
        file = repo_root / path
        return file.read_text(encoding="utf-8") if file.is_file() else ""

    coord_raw = read(coordination.COORDINATION_REL)
    goal_rel = ".agents/current"
    if coord_raw.strip():
        try:
            coord_data = json.loads(coord_raw)
        except (OSError, ValueError):
            coord_data = {}
        if isinstance(coord_data, dict) and coord_data:
            active_goals = coord_data.get("active_goals") or {}
            first_gid = sorted(active_goals)[0] if isinstance(active_goals, dict) and active_goals else ""
            if first_gid:
                entry = active_goals.get(first_gid) if isinstance(active_goals.get(first_gid), dict) else {}
                goal_rel = str(entry.get("goal_dir") or f"{coordination.GOALS_DIR_REL}/{first_gid}").rstrip("/")
            if not ref and coordination.is_unified_state(repo_root):
                lock_data, _ = coordination.read_lock_view(repo_root)
            else:
                leases = coord_data.get("leases") or {}
                active_lease = next(
                    (
                        (uk, lv)
                        for uk, lv in leases.items()
                        if isinstance(lv, dict) and str(lv.get("state", "ACTIVE")).upper() == "ACTIVE"
                    ),
                    None,
                )
                if active_lease:
                    uk, lv = active_lease
                    lock_data = {
                        "status": "locked",
                        "owner": str(lv.get("owner", "")),
                        "task_id": str(lv.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)),
                        "fencing_token": int(coord_data.get("fencing_token", 0) or 0),
                        "expire_at": str(lv.get("expires_at") or lv.get("expire_at") or ""),
                    }
                else:
                    lock_data = {
                        "status": "unlocked" if active_goals else "halted",
                        "owner": "",
                        "task_id": "",
                        "fencing_token": int(coord_data.get("fencing_token", 0) or 0),
                        "expire_at": "",
                    }
        else:
            lock_data = {}
    else:
        try:
            lock_data = json.loads(read(".agents/lock.json") or "{}")
        except (OSError, ValueError):
            lock_data = {}
        if not isinstance(lock_data, dict):
            lock_data = {}

    try:
        tasks = parse_tasks_fn(read(f"{goal_rel}/TASKS.yaml"))
    except (OSError, ValueError):
        tasks = {}
    task_statuses = {
        str(task["id"]): str(task.get("status", ""))
        for task in tasks.get("tasks", []) if isinstance(task, dict) and task.get("id")
    }
    tasks_done_or_review = sum(st in {"DONE", "IN_REVIEW"} for st in task_statuses.values())

    try:
        progress_entries = progress_entries_fn(read(f"{goal_rel}/PROGRESS.jsonl"))
    except (OSError, ValueError):
        progress_entries = []

    pstate = json.loads(read(".agents/project-state.json") or "{}") if ref else load_project_state_fn(repo_root)
    raw_wbs = pstate.get("pending_writebacks", [])
    writeback_statuses: dict[str, str] = {}
    if isinstance(raw_wbs, list):
        for wb in raw_wbs:
            if isinstance(wb, dict) and wb.get("id"):
                writeback_statuses[str(wb["id"])] = str(wb.get("status", ""))
    writeback_statuses = dict(sorted(writeback_statuses.items()))
    writeback_count = len(writeback_statuses)
    completed_writebacks_count = sum(1 for st in writeback_statuses.values() if st == "completed")

    source_dispositions = {
        ident: [item["revision"], item["disposition"]]
        for ident, item in pstate.get("sources", {}).items()
        if isinstance(item, dict) and item.get("revision") and item.get("disposition")
    }

    if ref:
        tree = _git_cmd(repo_root, "ls-tree", "-d", "--name-only", f"{ref}:.agents/archive")
        archived_goals = sorted(tree.stdout.splitlines()) if tree.returncode == 0 else []
    else:
        archive_dir = repo_root / ".agents/archive"
        archived_goals = sorted(p.name for p in archive_dir.iterdir() if p.is_dir()) if archive_dir.is_dir() else []

    return {
        "head_sha": ref or head_sha,
        "remote_head_sha": remote_head_sha,
        "working_tree_dirty": working_tree_dirty,
        "goal_id": str(tasks.get("goal_id", "")),
        "fencing_token": int(lock_data.get("fencing_token", 0) or 0),
        "lock_status": str(lock_data.get("status", "unlocked")),
        "lock_owner": str(lock_data.get("owner", "")),
        "_lock": lock_data,
        "task_statuses": task_statuses,
        "tasks_done_or_review": tasks_done_or_review,
        "progress_count": len(progress_entries),
        "_progress_entries": progress_entries if ref else [],
        "writeback_count": writeback_count,
        "completed_writebacks_count": completed_writebacks_count,
        "writeback_statuses": writeback_statuses,
        "source_dispositions": source_dispositions,
        "archived_goals_count": len(archived_goals),
        "archived_goals": archived_goals,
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


def _task_turn_completed(
    repo_root: Path, before: dict[str, Any], after: dict[str, Any], task_id: str, owner: str,
) -> bool:
    old = before["task_statuses"].get(task_id)
    new = after["task_statuses"].get(task_id)
    actions = {
        ("TODO", "IN_REVIEW"): {"implement", "review_fix"},
        ("IN_PROGRESS", "IN_REVIEW"): {"implement", "review_fix"},
        ("TODO", "DONE"): {"implement"},
        ("IN_PROGRESS", "DONE"): {"implement"},
        ("IN_REVIEW", "DONE"): {"review_pass"},
        ("IN_REVIEW", "TODO"): {"review_reject"},
    }.get((old, new), {"blocked"} if old in {"TODO", "IN_PROGRESS", "IN_REVIEW"} and new == "BLOCKED" else set())
    if not actions or after["lock_status"] != "unlocked" or old == new:
        return False

    before_entries = before["_progress_entries"]
    after_entries = after["_progress_entries"]
    if after_entries[:len(before_entries)] != before_entries:
        return False
    epoch = after["fencing_token"]
    prior_lock = before["_lock"]
    claimed_owner = ""
    if before["lock_status"] == "locked" and epoch == before["fencing_token"] and prior_lock.get("task_id") == task_id:
        claimed_owner = before["lock_owner"]
    elif epoch == before["fencing_token"] + 1:
        base = before["head_sha"]
        head = after["head_sha"]
        commits = _git_cmd(
            repo_root,
            "rev-list",
            "--first-parent",
            f"{base}..{head}",
            "--",
            coordination.COORDINATION_REL,
            ".agents/lock.json",
        )
        for revision in commits.stdout.splitlines():
            coord = _read_json_from_git_ref(repo_root, revision, coordination.COORDINATION_REL)
            if coord:
                coord_epoch = int(coord.get("fencing_token", 0) or 0)
                leases = coord.get("leases") or {}
                if coord_epoch == epoch and isinstance(leases, dict):
                    for uk, lv in leases.items():
                        if not isinstance(lv, dict):
                            continue
                        if str(lv.get("state", "ACTIVE")).upper() != "ACTIVE":
                            continue
                        lease_tid = str(lv.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk))
                        lease_epoch = int(lv.get("lease_epoch", coord_epoch) or coord_epoch)
                        if lease_tid == task_id and lease_epoch == epoch and lv.get("base_sha") == base:
                            claimed_owner = str(lv.get("owner") or "")
                            break
                    if claimed_owner:
                        break
            lock = _read_json_from_git_ref(repo_root, revision, ".agents/lock.json")
            if (
                lock.get("status") == "locked" and lock.get("task_id") == task_id
                and lock.get("fencing_token") == epoch and lock.get("base_sha") == base
            ):
                claimed_owner = str(lock.get("owner") or "")
                break

    if not claimed_owner or (owner and claimed_owner != owner):
        return False
    return any(
        entry.get("task_id") == task_id and entry.get("node") == claimed_owner and entry.get("epoch") == epoch
        and entry.get("action") in actions
        and (new == "BLOCKED" or entry.get("verify_exit") == 0
             or (entry.get("action") == "review_reject" and entry.get("verify_exit") == 1))
        for entry in after_entries[len(before_entries):]
    )


def public_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in snapshot.items() if not key.startswith("_")}


def compare_snapshots(
    repo_root: Path,
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    require_remote: bool = False,
    task_id: str = "",
    owner: str = "",
) -> dict[str, Any]:
    """Count committed protocol outcomes, with optional task and live remote binding."""
    changes = []
    base = str(before.get("head_sha", ""))
    head = str(after.get("head_sha", ""))
    remote = ""
    if require_remote:
        branch = _git_current_branch(repo_root)
        if branch:
            proc = _git_cmd(repo_root, "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}")
            if proc.returncode == 0 and proc.stdout.strip():
                remote = proc.stdout.split()[0]
    if (
        base and head and base != head
        and (not require_remote or remote == head)
        and _git_cmd(repo_root, "merge-base", "--is-ancestor", base, head).returncode == 0
    ):
        before_tasks = before["task_statuses"]
        after_tasks = after["task_statuses"]
        candidates = [task_id] if task_id else before_tasks
        if before["goal_id"] == after["goal_id"] and any(
            _task_turn_completed(repo_root, before, after, ident, owner) for ident in candidates
        ):
            changes.append("task_statuses")
        if not task_id:
            old_goal, new_goal = before["goal_id"], after["goal_id"]
            if not old_goal and new_goal and after_tasks and after["lock_status"] == "unlocked":
                changes.append("goal_id")
            if old_goal and not new_goal and after["lock_status"] == "halted" and (
                old_goal in after["archived_goals"] and old_goal not in before["archived_goals"]
            ):
                changes.append("archived_goals_count")
            if old_goal and old_goal == new_goal and before["lock_status"] in {"unlocked", "releasing"} and (
                after["lock_status"] == "completed"
            ):
                changes.append("lock_status")
            if any(before["source_dispositions"].get(ident) != outcome
                   for ident, outcome in after["source_dispositions"].items()):
                changes.append("source_dispositions")
            if any(
                status == "completed" and before["writeback_statuses"].get(ident) in {"pending", "failed"}
                for ident, status in after["writeback_statuses"].items()
            ):
                changes.append("writeback_statuses")
        if changes:
            changes.append("head_sha")
            if require_remote:
                changes.append("remote_head_sha")
    return {
        "state_advanced": bool(changes),
        "changes": changes,
        "reason": "STATE_ADVANCED" if changes else "NO_PROGRESS_EXIT_ZERO",
        "before": public_snapshot(before),
        "after": public_snapshot(after),
    }


def _call_quiet(fn: Callable[..., int], *args: Any, **kwargs: Any) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = fn(*args, **kwargs)
    return rc, buf.getvalue().strip()


def _seal_auto_commit_and_push(
    repo_root: Path,
    *,
    action_name: str,
    owner: str,
    push: bool,
    paths: list[str],
) -> dict[str, Any]:
    """Commit authoritative AUTO state changes and optionally push non-force with CAS check."""
    committed = False
    commit_sha = ""
    pushed = False
    cas_conflict = False
    error = ""

    staged = _git_cmd(repo_root, "add", "-A", "--", *paths)
    diff = _git_cmd(repo_root, "diff", "--cached", "--quiet", "--", *paths)
    if staged.returncode or diff.returncode not in {0, 1}:
        failed = staged if staged.returncode else diff
        error = (failed.stderr or failed.stdout).strip() or "Could not stage AUTO changes."
    elif diff.returncode == 1:
        commit = _git_cmd(
            repo_root, "commit", "--only", "-m", f"chore(auto): {action_name} by {owner}", "--", *paths
        )
        if commit.returncode == 0:
            committed = True
            commit_sha = _git_head_sha(repo_root)
        else:
            error = (commit.stderr or commit.stdout).strip() or "Could not commit AUTO changes."

    if committed and not error and push and _git_has_origin(repo_root):
        branch = _git_current_branch(repo_root)
        if not branch:
            return {
                "committed": committed,
                "commit_sha": commit_sha,
                "pushed": False,
                "cas_conflict": False,
                "error": "Detached HEAD; cannot push AUTO seal.",
            }
        p_res = _git_cmd(repo_root, "push", "origin", branch)
        if p_res.returncode != 0:
            cas_conflict = True
            error = (p_res.stderr or p_res.stdout or "git push rejected").strip()
        else:
            local_sha = _git_head_sha(repo_root)
            ls_res = _git_cmd(repo_root, "ls-remote", "origin", f"refs/heads/{branch}")
            remote_sha = ls_res.stdout.split()[0].strip() if ls_res.returncode == 0 and ls_res.stdout.strip() else ""
            if remote_sha and local_sha and remote_sha == local_sha:
                pushed = True
            else:
                cas_conflict = True
                error = f"Remote HEAD {remote_sha[:12]} != local HEAD {local_sha[:12]} after push."

    return {
        "committed": committed,
        "commit_sha": commit_sha,
        "pushed": pushed,
        "cas_conflict": cas_conflict,
        "error": error,
    }


def run_auto_action(
    repo_root: Path,
    *,
    owner: str = "forge-auto",
    inputs_file: str | Path | None = None,
    fetch_github: bool = False,
    allow_any_branch: bool = False,
    apply: bool = False,
    push: bool = False,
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
    def snapshot(ref: str = "") -> dict[str, Any]:
        return snapshot_state(
            repo_root,
            parse_tasks_fn=parse_tasks_fn,
            progress_entries_fn=progress_entries_fn,
            load_project_state_fn=load_project_state_fn,
            ref=ref,
        )

    before = snapshot()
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
        paths = [".agents/project-state.json"]
        if action_name == "archive":
            goal = before["goal_id"] or "archived-goal"
            if not re.fullmatch(r"[A-Za-z0-9._-]+", goal) or ".." in goal:
                return 1, {"execution_mode": "AUTO", "action": action_name, "reason": "Invalid archive goal"}
            if coordination.is_unified_state(repo_root):
                goal_rel_cur = coordination.resolve_active_goal_rel(repo_root)
                paths.extend([goal_rel_cur, coordination.COORDINATION_REL, f".agents/archive/{goal}"])
            else:
                paths.extend([".agents/current", ".agents/lock.json", f".agents/archive/{goal}"])
        pre_cas_ok = True
        if apply and action_name in {"execute_writeback", "archive"}:
            scoped = _git_cmd(repo_root, "status", "--porcelain", "--untracked-files=all", "--", *paths)
            if scoped.returncode != 0 or scoped.stdout.strip():
                pre_cas_ok = False
                rc = 1
                reason = "Uncommitted changes in AUTO-owned paths; reconcile before execution."

        if pre_cas_ok and apply and push and action_name in {"execute_writeback", "archive"} and _git_has_origin(repo_root):
            branch = _git_current_branch(repo_root)
            remote = _git_cmd(repo_root, "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}")
            if remote.returncode or remote.stdout.split()[:1] != [before["head_sha"]]:
                pre_cas_ok = False
                rc = 1
                details["pre_cas_conflict"] = True
                reason = f"Remote origin/{branch} is unavailable or differs from local HEAD before AUTO execution."
        if not pre_cas_ok:
            pass
        elif action_name == "recover_preclaim":
            lock_label = coordination.COORDINATION_REL if coordination.is_unified_state(repo_root) else ".agents/lock.json"
            if apply:
                rc, out = _call_quiet(cmd_recover_preclaim_fn, repo_root, as_json=False)
                executed = True
                details["output"] = out
                reason = f"Recovered uncommitted {lock_label} pre-claim anomaly." if rc == 0 else out
            else:
                reason = f"DRY_RUN: would execute recover_preclaim for uncommitted {lock_label}."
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
                        body=str(wb.get("writeback_body", body)),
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

    cas_conflict = bool(details.get("pre_cas_conflict", False))
    if execution_mode == "AUTO" and apply and rc == 0 and action_name in {"execute_writeback", "archive"}:
        if push and _git_has_origin(repo_root):
            branch = _git_current_branch(repo_root)
            if branch:
                _git_cmd(repo_root, "fetch", "origin", branch)
                rem = _git_cmd(repo_root, "rev-parse", f"origin/{branch}")
                if rem.returncode == 0 and rem.stdout.strip():
                    anc = _git_cmd(repo_root, "merge-base", "--is-ancestor", rem.stdout.strip(), "HEAD")
                    if anc.returncode != 0:
                        rc = 1
                        cas_conflict = True
                        details["cas_conflict"] = True
                        reason = f"Remote origin/{branch} diverged before AUTO seal; pull/reconcile first."
        if rc == 0:
            seal = _seal_auto_commit_and_push(
                repo_root,
                action_name=action_name,
                owner=owner,
                push=push,
                paths=[path for path in paths if (repo_root / path).exists() or _git_cmd(repo_root, "ls-files", "--", path).stdout],
            )
            details["seal"] = seal
            if seal["cas_conflict"] or seal["error"]:
                rc = 1
                cas_conflict = bool(seal["cas_conflict"])
                if cas_conflict:
                    details["cas_conflict"] = True
                reason = seal["error"] or "AUTO commit/push failed."

    after = snapshot()
    progress = compare_snapshots(
        repo_root,
        snapshot(before["head_sha"]),
        snapshot(after["head_sha"]),
        require_remote=bool(push and _git_has_origin(repo_root)),
    )
    state_advanced = progress["state_advanced"]
    changes = list(progress["changes"])
    if (
        execution_mode == "AUTO"
        and apply
        and rc == 0
        and action_name == "recover_preclaim"
        and before.get("working_tree_dirty")
        and not after.get("working_tree_dirty")
    ):
        state_advanced = True
        changes.append("recovered_preclaim_lock")
    if execution_mode == "AUTO":
        expected_change = {
            "archive": "archived_goals_count",
            "execute_writeback": "writeback_statuses",
            "recover_preclaim": "recovered_preclaim_lock",
        }.get(action_name)
        state_advanced = rc == 0 and expected_change in changes
    if cas_conflict:
        state_advanced = False

    payload = {
        "execution_mode": execution_mode,
        "project_action": project_action,
        "action": action_name,
        "applied": bool(apply),
        "pushed": bool(push),
        "executed": executed,
        "cas_conflict": cas_conflict,
        "state_advanced": state_advanced,
        "changes": changes,
        "before_snapshot": public_snapshot(before),
        "after_snapshot": public_snapshot(after),
        "details": details,
        "reason": reason,
    }
    return rc, payload


VALID_REVIEW_SEVERITIES = ("P0", "P1", "P2", "P3")
VALID_QUALITY_DIMENSIONS = (
    "design_boundaries",
    "complexity_control",
    "four_axis_impact",
    "evidence_sufficiency",
)
VALID_QUALITY_DIMENSION_VALUES = ("PASS", "CONCERN", "N/A")


def normalize_quality_dimensions(
    quality_dimensions: dict[str, str] | None,
) -> dict[str, str] | None:
    """Validate optional structured engineering quality dimensions (non-blocking metadata)."""
    if quality_dimensions is None:
        return None
    if not isinstance(quality_dimensions, dict):
        raise ValueError(
            "quality_dimensions must be a JSON object mapping dimension names to PASS|CONCERN|N/A."
        )
    normalized: dict[str, str] = {}
    for raw_k, raw_v in quality_dimensions.items():
        key = str(raw_k).strip()
        val = str(raw_v).strip().upper()
        if key not in VALID_QUALITY_DIMENSIONS:
            raise ValueError(
                f"Invalid quality dimension {raw_k!r}; expected one of {VALID_QUALITY_DIMENSIONS}."
            )
        if val not in VALID_QUALITY_DIMENSION_VALUES:
            raise ValueError(
                f"Invalid quality dimension value {raw_v!r} for {key!r}; expected one of {VALID_QUALITY_DIMENSION_VALUES}."
            )
        normalized[key] = val
    return normalized or None


def evaluate_review_findings(
    findings: list[dict[str, Any]] | None = None,
    *,
    required_obligations_passed: bool = True,
    quality_dimensions: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Evaluate structured P0-P3 review findings with §6.1 semantic blocking enforcement.

    - P0: safety / data-integrity / authoritative control blocker (always blocks)
    - P1: product obligation / functional / contract blocker (always blocks)
    - P2: non-blocking quality / maintainability improvement
    - P3: minor / stylistic preference
    - §6.1 rule: If `required_obligations_passed` is False, the verdict MUST block
      (`verdict="REJECT"`, `blocking=True`) regardless of whether findings are P2/P3 or empty.
    - Optional `quality_dimensions` (`design_boundaries`, `complexity_control`, `four_axis_impact`,
      `evidence_sufficiency` -> `PASS` | `CONCERN` | `N/A`) are recorded as structured engineering
      quality observations and NEVER turn `CONCERN` into a hard block by themselves.
    """
    severity_counts: dict[str, int] = {sev: 0 for sev in VALID_REVIEW_SEVERITIES}
    normalized: list[dict[str, Any]] = []

    for idx, raw in enumerate(findings or []):
        if not isinstance(raw, dict):
            raise ValueError(f"Finding at index {idx} must be a JSON object.")
        sev = str(raw.get("severity") or "").strip().upper()
        if sev not in severity_counts:
            raise ValueError(
                f"Invalid review severity {raw.get('severity')!r}; expected one of {VALID_REVIEW_SEVERITIES}."
            )
        msg = str(raw.get("message") or raw.get("summary") or "").strip()
        if not msg:
            raise ValueError(f"Finding at index {idx} ({sev}) must include a non-empty 'message'.")
        item: dict[str, Any] = {"severity": sev, "message": msg}
        if raw.get("clause"):
            item["clause"] = str(raw["clause"]).strip()
        if raw.get("evidence"):
            item["evidence"] = str(raw["evidence"]).strip()
        severity_counts[sev] += 1
        normalized.append(item)

    norm_dims = normalize_quality_dimensions(quality_dimensions)

    has_p0_or_p1 = (severity_counts["P0"] > 0) or (severity_counts["P1"] > 0)
    req_ok = required_obligations_passed is True
    blocking = has_p0_or_p1 or (not req_ok)
    override_reason = ""
    if not req_ok and not has_p0_or_p1:
        override_reason = "REQUIRED_OBLIGATION_FAILED"

    result: dict[str, Any] = {
        "verdict": "REJECT" if blocking else "PASS",
        "blocking": blocking,
        "required_obligations_passed": req_ok,
        "override_reason": override_reason,
        "severity_counts": severity_counts,
        "findings": normalized,
    }
    if norm_dims:
        result["quality_dimensions"] = norm_dims
    return result


def record_review_entry(
    repo_root: Path,
    *,
    task_id: str,
    node: str,
    commit: str,
    summary: str,
    epoch: int,
    findings: list[dict[str, Any]] | None = None,
    required_obligations_passed: bool = True,
    quality_dimensions: dict[str, str] | None = None,
    worker_session_id: str = "",
    isolation_mode: str = "",
    ts: str = "",
) -> dict[str, Any]:
    """Evaluate P0-P3 findings and append a structured review entry to PROGRESS.jsonl."""
    from datetime import UTC, datetime

    grading = evaluate_review_findings(
        findings,
        required_obligations_passed=required_obligations_passed,
        quality_dimensions=quality_dimensions,
    )
    action = "review_reject" if grading["blocking"] else "review_pass"
    timestamp = ts.strip() or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = {
        "ts": timestamp,
        "node": node,
        "epoch": int(epoch),
        "task_id": task_id,
        "action": action,
        "commit": commit,
        "verify_exit": 1 if grading["blocking"] else 0,
        "summary": summary,
        "review_grading": grading,
    }
    if str(worker_session_id or "").strip():
        entry["worker_session_id"] = str(worker_session_id).strip()
    if str(isolation_mode or "").strip():
        entry["isolation_mode"] = str(isolation_mode).strip().lower()
    progress_path = coordination.resolve_active_goal_dir(repo_root) / "PROGRESS.jsonl"
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    existing = progress_path.read_text(encoding="utf-8") if progress_path.is_file() else ""
    prefix = "" if (not existing or existing.endswith("\n")) else "\n"
    with progress_path.open("a", encoding="utf-8") as fh:
        fh.write(prefix + json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


record_review_result = record_review_entry


def measure_driver_log(path: Path | None) -> dict[str, Any]:
    """Count native driver observations without inferring provider calls from ledger entries."""
    if path is None:
        return {"status": "UNAVAILABLE", "reason": "No native driver log supplied."}
    pattern = re.compile(r"\[forge:driver\] (AUTO|AUTO_SUCCEEDED|AUTO_FAILED|AGENT|STOP|ERROR|HARNESS_FAILED|RETRY|NO_PROGRESS) ([A-Z_]+)")
    events = [match.groups() for line in path.read_text(encoding="utf-8").splitlines() if (match := pattern.fullmatch(line))]
    if not events:
        return {"status": "UNAVAILABLE", "reason": "No native driver observations found."}
    idle = sum(mode == "STOP" and action in {"WAIT_FOR_WORK", "STOP_GOAL_COMPLETED"} for mode, action in events)
    return {
        "status": "OBSERVED",
        "harness_dispatches": sum(mode == "AGENT" for mode, _ in events),
        "auto_invocations": sum(mode == "AUTO" for mode, _ in events),
        "auto_successes": sum(mode == "AUTO_SUCCEEDED" for mode, _ in events),
        "auto_failures": sum(mode == "AUTO_FAILED" for mode, _ in events),
        "harness_failures": sum(mode == "HARNESS_FAILED" for mode, _ in events),
        "blocked_checks": sum(mode == "STOP" and action == "BLOCKED_GOAL" for mode, action in events),
        "source_or_decision_errors": sum(mode == "ERROR" for mode, _ in events),
        "scheduled_retries": sum(mode == "RETRY" for mode, _ in events),
        "idle_program_checks": idle,
        "idle_harness_dispatches": 0 if idle else None,
        "no_progress_exits": sum(mode == "NO_PROGRESS" for mode, _ in events),
        "provider_model_requests": None,
        "provider_cost": None,
    }


EXECUTION_CONTRACT_VERSION = 1
MINIMAL_AUTHORITY_FILES: tuple[str, ...] = (
    ".agents/skills/autodev-protocol/SKILL.md",
    ".agents/PLAYBOOK.md",
    ".agents/config.json",
)
EXPANDED_AUTHORITY_FILES: tuple[str, ...] = (
    ".agents/skills/autodev-protocol/SKILL.md",
    ".agents/PROTOCOL.md",
    ".agents/PLAYBOOK.md",
    ".agents/config.json",
)
AUTHORITY_FILES: tuple[str, ...] = EXPANDED_AUTHORITY_FILES

ANTI_EXEMPTION_RULE = (
    "Failing tests or verify_cmd default to code regression or wiring defects; "
    "never mark IN_REVIEW/DONE/PASS via verbal 'sandbox/environment limit' exemption "
    "without full failure stack proof of complete irrelevance."
)

ROLE_QUALITY_OBLIGATIONS: dict[str, tuple[str, ...]] = {
    "implementer": (
        "Design boundaries: keep single authority, clear module boundaries, and minimal necessary complexity with real production behavior (no simulated or hardcoded shortcuts).",
        "Engineering tradeoffs: compare practical alternatives (reuse, localized fix, necessary refactor) and keep code, contracts, tests, and docs aligned.",
        "4-axis impact check: verify local, vertical (upstream/downstream), horizontal (sibling consumers), and global Goal impact.",
        "Real candidate observation: run full verify_cmd, inspect actual candidate behavior, and distinguish real execution from obligation proof before sealing.",
    ),
    "reviewer": (
        "Design & complexity review: verify clear module boundaries, single authority, minimal necessary complexity, and real production behavior (reject simulated/hardcoded shortcuts) on the actual diff.",
        "4-axis impact & counterexamples: apply independent risk-based methodology (counterexamples and exploratory checks) across local, vertical, horizontal, and Goal-level impact.",
        "Real candidate evidence: independently observe verification outputs on the candidate SHA and distinguish real execution from obligation proof rather than relying on self-reports.",
        "Calibrated blocking: block strictly on P0/P1 defects or failed REQUIRED obligations; keep P2/P3 and style preferences non-blocking.",
    ),
    "coordinator": (
        "Authority & scope hygiene: keep Goal clauses, authority_refs, and task scopes cohesive with single authority and minimal necessary complexity.",
        "4-axis impact check: verify cross-Goal dependencies, pending writebacks, and clean archive/rollover state before dispatching.",
        "Real state observation: ground every triage, archive, or writeback decision in live repository and remote state, distinguishing execution from obligation proof.",
    ),
    "none": (),
}

STAGE_OBLIGATIONS: dict[str, tuple[str, ...]] = {
    "kickoff_review": (
        "Semantic completeness: audit user intent, specs, design, TASKS.yaml, and ACCEPTANCE.json for uncovered Goal clauses or hidden scope drift.",
        "Falsifiability check: ensure every acceptance criterion and task verify_cmd is concrete, falsifiable, and bound to real product behavior rather than hygiene-only proxies.",
    ),
    "implement": (
        "Real production implementation: deliver genuine behavior within write_scope without simulated/hardcoded shortcuts, skipped assertions, or silent scope expansion.",
        "4-axis & contract verification: run full verify_cmd via proto.py run-verify and verify local, vertical, horizontal, and Goal-level impact before submitting IN_REVIEW.",
    ),
    "rework": (
        "Root-cause remediation: address every blocking review finding and counterexample at its root cause rather than patching symptoms or weakening assertions.",
        "Regression & 4-axis re-verification: add deterministic regression tests for fixed defects and re-run full verify_cmd on the updated candidate.",
    ),
    "review": (
        "Independent risk-adapted evaluation: inspect actual candidate diffs and probe edge cases, failure modes, and counterexamples beyond author-provided happy paths.",
        "Crystallize valid findings: turn confirmed defects or subtle regressions into host-native deterministic tests and record calibrated P0-P3 review grading.",
    ),
    "convergence_audit": (
        "Cross-slice holistic integration: audit the integrated candidate across all Goal clauses, Authority Refs, and 4 axes; append remediation tasks if any gap remains.",
        "Real product verification coverage: execute real product verification alongside hygiene_check.py --strict-contracts; hygiene-only checks never suffice for product convergence.",
    ),
    "release_acceptance": (
        "Target-environment acceptance: verify every applicable ACCEPTANCE.json obligation on the exact candidate SHA, distinguishing real execution, evidence completeness, candidate consistency, verification validity, and conclusion sufficiency.",
        "No proxy substitution: never substitute hygiene/meta-only verify receipts for REQUIRED TARGET product obligations; treat solvable OBSERVED/FAIL defects as autonomous fix tasks.",
    ),
    "project_coordinator": (
        "Authoritative project coordination: base archive, triage, rollover, and writeback actions strictly on live repository/remote state and authorized policy.",
    ),
    "none": (),
}


def resolve_stage_role(action: str, project_action: str, mode: str, task_id: str) -> str:
    """Resolve the fine-grained engineering stage role for contract delivery and session policy."""
    act = str(action or "").strip().upper()
    if act != "DISPATCH":
        return "none"
    tid = str(task_id or "").strip()
    pact = str(project_action or "").strip().upper()
    mode_up = str(mode or "").strip().upper()
    if tid == "T001":
        return "kickoff_review"
    if tid == "T998":
        return "convergence_audit"
    if tid == "T999" or pact == "RELEASE_OR_RECOVER":
        return "release_acceptance"
    if pact in {"ROLLOVER_ARCHIVE_AND_TRIAGE", "TRIAGE_AND_INIT_GOAL", "RETRY_WRITEBACK"}:
        return "project_coordinator"
    if mode_up == "REVIEW":
        return "review"
    if mode_up == "REWORK":
        return "rework"
    if mode_up == "IMPLEMENT":
        return "implement"
    return "project_coordinator"


def build_session_policy(action: str, project_action: str, mode: str, task_id: str) -> dict[str, Any]:
    """Build session lifecycle policy decoupling slice/lease granularity from session reuse and evaluation independence."""
    act = str(action or "").strip().upper()
    pact = str(project_action or "").strip().upper()
    mode_up = str(mode or "").strip().upper()
    tid = str(task_id or "").strip()

    is_eval_boundary = (tid in {"T001", "T998", "T999"}) or (mode_up == "REVIEW")
    is_routine_impl = (
        act == "DISPATCH"
        and pact == "EXECUTE_SLICE"
        and mode_up in {"IMPLEMENT", "REWORK"}
        and tid not in {"T001", "T998", "T999"}
    )
    session_reuse_allowed = bool(is_routine_impl)
    requires_fresh_independent_session = bool(act == "DISPATCH" and is_eval_boundary)

    if session_reuse_allowed:
        continuation_rule = (
            "Bounded same-role continuation allowed: after clean per-slice lease/verify/settlement, "
            "this session may continue to the next eligible IMPLEMENT/REWORK slice when budget permits; "
            "hand off gracefully before platform turn/quota limits and stop before any REVIEW/T001/T998/T999 evaluation boundary."
        )
    elif requires_fresh_independent_session:
        continuation_rule = (
            "Strict evaluation independence: execute this evaluation boundary in a fresh independent session "
            "with a distinct worker_owner and exit cleanly after per-slice settlement."
        )
    else:
        continuation_rule = (
            "Single-turn boundary: complete this project/release or stop action cleanly without claiming "
            "additional implementation slices in the same session."
        )

    return {
        "session_reuse_allowed": session_reuse_allowed,
        "requires_fresh_independent_session": requires_fresh_independent_session,
        "lease_granularity": "per_slice",
        "continuation_rule": continuation_rule,
    }


def compute_context_expansion_triggers(
    *,
    task_id: str,
    project_action: str,
    write_scope: list[str] | None = None,
    fail_count: int = 0,
    review_rounds: int = 0,
) -> list[str]:
    """Return explicit triggers requiring expanded protocol authority context beyond the minimal baseline."""
    triggers: list[str] = []
    tid = str(task_id or "").strip()
    pact = str(project_action or "").strip()

    if tid == "T000":
        triggers.append("baseline_verification")
    if tid == "T001":
        triggers.append("kickoff_review")
    if tid == "T998":
        triggers.append("goal_convergence")
    if tid == "T999":
        triggers.append("target_acceptance")
    if pact == "RELEASE_OR_RECOVER":
        triggers.append("release_or_recovery")
    if pact in {"ROLLOVER_ARCHIVE_AND_TRIAGE", "TRIAGE_AND_INIT_GOAL", "RETRY_WRITEBACK"}:
        triggers.append("project_rollover_or_triage")
    if int(fail_count or 0) > 0:
        triggers.append("repeated_failure")
    if int(review_rounds or 0) > 0:
        triggers.append("review_rework")
    if len(write_scope or []) >= 6:
        triggers.append("broad_write_scope")
    return triggers


def build_execution_contract(
    *,
    action: str,
    project_action: str,
    execution_mode: str,
    mode: str,
    task_id: str,
    goal_id: str,
    fencing_token: int,
    next_epoch: int,
    branch: str,
    worker_owner: str,
    write_scope: list[str],
    verify_cmd: str,
    adapter: str = "",
    adapter_path: str = "",
    authority_refs: list[str] | None = None,
    bdd_criteria: list[str] | None = None,
    fail_count: int = 0,
    review_rounds: int = 0,
    goal_title: str = "",
    anti_goals: list[str] | None = None,
) -> dict[str, Any]:
    """Build the single canonical structured execution_contract shared across dispatch, forge-loop, SKILL, TEMPLATES, and Adapters."""
    mode_up = str(mode or "").strip().upper()
    if mode_up == "REVIEW":
        role = "reviewer"
    elif mode_up in {"IMPLEMENT", "REWORK"}:
        role = "implementer"
    elif action == "DISPATCH":
        role = "coordinator"
    else:
        role = "none"

    triggers = compute_context_expansion_triggers(
        task_id=task_id,
        project_action=project_action,
        write_scope=write_scope,
        fail_count=fail_count,
        review_rounds=review_rounds,
    )
    context_scope = "expanded" if triggers else "minimal"
    auth_files = list(EXPANDED_AUTHORITY_FILES if context_scope == "expanded" else MINIMAL_AUTHORITY_FILES)
    if (str(task_id or "").strip() == "T999" or str(project_action or "").strip() == "RELEASE_OR_RECOVER") and (
        ".agents/RELEASE-ACCEPTANCE.md" not in auth_files
    ):
        auth_files.append(".agents/RELEASE-ACCEPTANCE.md")

    gates: list[str] = []

    def _add_gate(cmd: str) -> None:
        cleaned = str(cmd or "").strip()
        if cleaned and cleaned not in gates:
            gates.append(cleaned)

    _add_gate(verify_cmd)
    _add_gate("python3 .agents/scripts/proto.py check")
    if task_id and str(task_id).strip():
        _add_gate(
            f"python3 .agents/scripts/proto.py verify-diff --base-ref auto --task-id {task_id} --strict-scope"
        )

    stage_role = resolve_stage_role(action, project_action, mode, task_id)
    stage_obligations = list(STAGE_OBLIGATIONS.get(stage_role, ()))
    session_policy = build_session_policy(action, project_action, mode, task_id)
    goal_context = {
        "title": str(goal_title or "").strip(),
        "anti_goals": [str(x).strip() for x in (anti_goals or []) if str(x).strip()],
    }

    return {
        "contract_version": EXECUTION_CONTRACT_VERSION,
        "action": action,
        "project_action": project_action,
        "execution_mode": execution_mode,
        "role": role,
        "stage_role": stage_role,
        "task_id": str(task_id or ""),
        "goal_id": str(goal_id or ""),
        "goal_context": goal_context,
        "fencing_token": int(fencing_token or 0),
        "next_epoch": int(next_epoch or 0),
        "branch": str(branch or ""),
        "worker_owner": str(worker_owner or ""),
        "adapter": str(adapter or ""),
        "adapter_path": str(adapter_path or ""),
        "context_scope": context_scope,
        "context_expansion_triggers": triggers,
        "authority_files": auth_files,
        "authority_refs": [str(x) for x in (authority_refs or []) if str(x).strip()],
        "bdd_criteria": [str(x) for x in (bdd_criteria or []) if str(x).strip()],
        "quality_obligations": list(ROLE_QUALITY_OBLIGATIONS.get(role, ())),
        "stage_obligations": stage_obligations,
        "anti_exemption_rule": ANTI_EXEMPTION_RULE,
        "session_policy": session_policy,
        "write_scope": [str(x) for x in (write_scope or [])],
        "verify_cmd": str(verify_cmd or ""),
        "git_protocol": {
            "lock_mode": "per_slice_remote_cas",
            "require_clean_worktree": True,
            "commit_and_push_on_lock_unlock": True,
            "allow_force_push": False,
        },
        "required_gates": gates,
    }



TRUSTED_VERIFY_EXECUTION_SOURCES = frozenset({"proto.run-verify", "ci.trusted"})
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def compute_product_tree_digest(repo_root: Path, ref: str | None = None) -> str:
    """Compute a deterministic SHA-256 digest over all non-.agents/ product files.

    When `ref` is None or 'WORKTREE', hashes tracked + untracked non-.agents/ files on disk.
    When `ref` is a Git commit/ref, hashes non-.agents/ blobs from `git ls-tree -r -z <ref>`
    and `git cat-file --batch` using the exact same canonical format so a clean commit's ref
    digest is 100% identical to the working-tree digest.
    """
    hasher = hashlib.sha256()
    if ref is not None and str(ref).strip().upper() != "WORKTREE":
        ref_str = str(ref).strip()
        ls_proc = subprocess.run(
            ["git", "ls-tree", "-r", "-z", ref_str],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if ls_proc.returncode != 0:
            raise ValueError(f"Unable to list product tree for ref {ref_str!r}")
        entries: list[tuple[str, str, str]] = []
        for raw in ls_proc.stdout.split(b"\0"):
            if not raw:
                continue
            tab_idx = raw.find(b"\t")
            if tab_idx <= 0:
                continue
            meta = raw[:tab_idx].decode("ascii", errors="replace").split(" ")
            if len(meta) != 3:
                continue
            mode, obj_type, obj_sha = meta
            rel = os.fsdecode(raw[tab_idx + 1 :])
            if rel == ".agents" or rel.startswith(".agents/"):
                continue
            if obj_type != "blob":
                continue
            entries.append((rel, mode, obj_sha))
        entries.sort(key=lambda item: item[0])
        if entries:
            batch_in = ("\n".join(sha for _, _, sha in entries) + "\n").encode("ascii")
            cat_proc = subprocess.run(
                ["git", "cat-file", "--batch"],
                cwd=repo_root,
                input=batch_in,
                capture_output=True,
                check=False,
            )
            if cat_proc.returncode != 0:
                raise ValueError(f"git cat-file --batch failed for ref {ref_str!r}")
            buf = cat_proc.stdout
            pos = 0
            for rel, mode, obj_sha in entries:
                nl = buf.find(b"\n", pos)
                if nl == -1:
                    raise ValueError(f"truncated git cat-file output for {rel!r}")
                header = buf[pos:nl].decode("ascii", errors="replace").split(" ")
                pos = nl + 1
                if len(header) != 3 or header[1] == "missing":
                    raise ValueError(f"missing git blob {obj_sha} for {rel!r}")
                size = int(header[2])
                content = buf[pos : pos + size]
                pos += size + 1
                if mode == "120000":
                    hasher.update(b"L\0" + rel.encode("utf-8") + b"\0" + content + b"\0")
                else:
                    hasher.update(
                        b"F\0"
                        + rel.encode("utf-8")
                        + b"\0"
                        + str(size).encode("ascii")
                        + b"\0"
                        + content
                        + b"\0"
                    )
        return hasher.hexdigest()

    rel_paths: set[str] = set()
    if (repo_root / ".git").exists():
        for git_args in (
            ("ls-files", "-z"),
            ("ls-files", "--others", "--exclude-standard", "-z"),
        ):
            proc = subprocess.run(
                ["git", *git_args],
                cwd=repo_root,
                capture_output=True,
                check=False,
            )
            if proc.returncode == 0:
                for raw in proc.stdout.split(b"\0"):
                    if not raw:
                        continue
                    rel = os.fsdecode(raw)
                    if rel == ".agents" or rel.startswith(".agents/"):
                        continue
                    rel_paths.add(rel)
    else:
        for dirpath, dirnames, filenames in os.walk(repo_root):
            dirnames[:] = sorted(d for d in dirnames if d not in {".git", ".agents"})
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                rel = full.relative_to(repo_root).as_posix()
                if rel == ".agents" or rel.startswith(".agents/"):
                    continue
                rel_paths.add(rel)

    for rel in sorted(rel_paths):
        fp = repo_root / rel
        if fp.is_symlink():
            hasher.update(b"L\0" + rel.encode("utf-8") + b"\0" + os.readlink(fp).encode("utf-8") + b"\0")
        elif fp.is_file():
            hasher.update(b"F\0" + rel.encode("utf-8") + b"\0" + str(fp.stat().st_size).encode("ascii") + b"\0")
            with fp.open("rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    hasher.update(chunk)
            hasher.update(b"\0")
        else:
            hasher.update(b"D\0" + rel.encode("utf-8") + b"\0")
    return hasher.hexdigest()


def compute_verify_receipt_digest(receipt: dict[str, Any]) -> str:
    """Compute canonical SHA-256 over all receipt fields except `receipt_sha256`."""
    canonical = json.dumps(
        {k: v for k, v in receipt.items() if k != "receipt_sha256"},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def is_meta_release_verify_cmd(task_id: str, verify_cmd: str) -> bool:
    """Return True for T999's self-referential `proto.py check --require-release` verify_cmd."""
    cmd = str(verify_cmd or "")
    return str(task_id or "").strip() == "T999" and "proto.py" in cmd and "--require-release" in cmd


_SHELL_NOOP_COMMANDS = frozenset({"true", ":", "cd", "echo", "cat"})
_SHELL_WRAPPER_BINS = frozenset({"sh", "bash", "dash", "zsh"})
_PYTHON_VALUE_FLAGS = frozenset({"-W", "-X", "-Q"})
_PROTO_VALUE_FLAGS = frozenset({"--repo-root", "--goal-id"})


def _split_and_only_segments(cmd: str) -> list[str] | None:
    """Split on unquoted `&&` ONLY; return None if unquoted `;`, `||`, `|`, `&`, or newline appears."""
    raw = str(cmd or "")
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escape = False
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if escape:
            buf.append(ch)
            escape = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            buf.append(ch)
            escape = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double:
            if ch == "&" and i + 1 < n and raw[i + 1] == "&":
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                i += 2
                continue
            if ch in {";", "|", "&", "\n", "\r"}:
                return None
        buf.append(ch)
        i += 1
    if in_single or in_double:
        return None
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def _split_all_shell_segments(cmd: str) -> list[str]:
    """Split a shell command at top-level (outside quotes and subshell parens) on `&&`, `||`, `;`, `|`, `&`, `\n`."""
    raw = str(cmd or "")
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escape = False
    paren_depth = 0
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if escape:
            buf.append(ch)
            escape = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            buf.append(ch)
            escape = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double:
            if ch == "(":
                paren_depth += 1
                buf.append(ch)
                i += 1
                continue
            if ch == ")" and paren_depth > 0:
                paren_depth -= 1
                buf.append(ch)
                i += 1
                continue
            if paren_depth == 0:
                if (ch == "&" and i + 1 < n and raw[i + 1] == "&") or (
                    ch == "|" and i + 1 < n and raw[i + 1] == "|"
                ):
                    seg = "".join(buf).strip()
                    if seg:
                        segments.append(seg)
                    buf = []
                    i += 2
                    continue
                if ch in {";", "|", "&", "\n", "\r"}:
                    seg = "".join(buf).strip()
                    if seg:
                        segments.append(seg)
                    buf = []
                    i += 1
                    continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def _strip_outer_subshell(seg: str) -> str | None:
    """If `seg` is a single matching `(...)` subshell, return its inner command string."""
    s = seg.strip()
    if len(s) < 2 or not (s.startswith("(") and s.endswith(")")):
        return None
    in_single = False
    in_double = False
    escape = False
    depth = 0
    for i, ch in enumerate(s):
        if escape:
            escape = False
            continue
        if ch == "\\" and not in_single:
            escape = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            continue
        if not in_single and not in_double:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i < len(s) - 1:
                    return None
    return s[1:-1].strip() if depth == 0 else None


def _classify_single_segment(segment: str, *, _depth: int = 0) -> str:
    """Classify one shell segment as `'hygiene'`, `'noop'`, or `'product'`."""
    if _depth > 8:
        return "product"
    seg = str(segment or "").strip()
    if not seg:
        return "noop"
    inner_subshell = _strip_outer_subshell(seg)
    if inner_subshell is not None:
        return _classify_verify_cmd(inner_subshell, _depth=_depth + 1)

    try:
        tokens = shlex.split(seg)
    except ValueError:
        tokens = seg.split()
    if not tokens:
        return "noop"

    idx = 0
    # Skip leading env assignments (KEY=VAL), `env` wrapper, and `!` negation
    while idx < len(tokens):
        tok = tokens[idx]
        if tok in {"env", "!"}:
            idx += 1
            continue
        if "=" in tok and not tok.startswith("-") and tok.split("=", 1)[0].isidentifier():
            idx += 1
            continue
        break
    if idx >= len(tokens):
        return "noop"

    exe_base = Path(tokens[idx]).name.lower()

    # Pure shell no-op / plumbing commands
    if exe_base in _SHELL_NOOP_COMMANDS:
        return "noop"

    # Unwrap `sh`/`bash`/`dash`/`zsh` `-c '...'` wrappers recursively
    if exe_base in _SHELL_WRAPPER_BINS:
        j = idx + 1
        while j < len(tokens):
            t = tokens[j]
            if t == "--":
                break
            if t == "-c" or (t.startswith("-") and not t.startswith("--") and "c" in t[1:]):
                if j + 1 < len(tokens):
                    return _classify_verify_cmd(tokens[j + 1], _depth=_depth + 1)
                return "product"
            if t.startswith("-"):
                j += 1
                continue
            break
        return "product"

    # Skip optional python interpreter prefix and option-value pairs (-W <arg>, -X <arg>, -Q <arg>)
    if exe_base in {"python", "python3"} or exe_base.startswith("python3."):
        idx += 1
        while idx < len(tokens) and tokens[idx].startswith("-"):
            flag = tokens[idx]
            if flag == "--":
                idx += 1
                break
            # `python3 -c ...` or `python3 -m ...` is NOT a hygiene script invocation
            if flag in {"-c", "-m"} or flag.startswith("-c") or flag.startswith("-m"):
                return "product"
            if flag in _PYTHON_VALUE_FLAGS:
                idx += 2
                continue
            idx += 1
    if idx >= len(tokens):
        return "product"

    script_base = Path(tokens[idx]).name
    if script_base == "hygiene_check.py":
        return "hygiene"
    if script_base == "proto.py":
        j = idx + 1
        while j < len(tokens):
            sub = tokens[j]
            if sub in _PROTO_VALUE_FLAGS:
                j += 2
                continue
            if any(sub.startswith(f"{pf}=") for pf in _PROTO_VALUE_FLAGS):
                j += 1
                continue
            if sub.startswith("-"):
                j += 1
                continue
            return "hygiene" if sub == "check" else "product"
        return "product"
    return "product"


def _classify_verify_cmd(cmd: str, *, _depth: int = 0) -> str:
    """Classify a full shell command as `'hygiene'`, `'noop'`, or `'product'`."""
    segments = _split_all_shell_segments(cmd)
    if not segments:
        return "noop"
    seen_hygiene = False
    for seg in segments:
        kind = _classify_single_segment(seg, _depth=_depth)
        if kind == "product":
            return "product"
        if kind == "hygiene":
            seen_hygiene = True
    return "hygiene" if seen_hygiene else "noop"


def is_hygiene_or_meta_verify_cmd(cmd: str) -> bool:
    """Return True ONLY when every non-empty segment is protocol/hygiene meta-check or shell no-op (with >=1 hygiene/meta check)."""
    if not str(cmd or "").strip():
        return False
    return _classify_verify_cmd(cmd) == "hygiene"


def verify_cmd_subsumes(covering_cmd: str, target_cmd: str) -> bool:
    """Return True when non-hygiene `covering_cmd` has no unsafe operators (`;`, `||`, `|`, `&`, newline) and equals or contains `target_cmd` as an exact `&&`-delimited segment."""
    cov = str(covering_cmd or "").strip()
    tgt = str(target_cmd or "").strip()
    if not cov or not tgt:
        return False
    if is_hygiene_or_meta_verify_cmd(cov):
        return False
    cov_segs_raw = _split_and_only_segments(cov)
    if cov_segs_raw is None:
        return False
    cov_norm = " ".join(cov.split())
    tgt_norm = " ".join(tgt.split())
    if cov_norm == tgt_norm:
        return True
    cov_segs = [" ".join(s.split()) for s in cov_segs_raw]
    if tgt_norm in cov_segs:
        return True
    tgt_segs_raw = _split_and_only_segments(tgt)
    if tgt_segs_raw and len(tgt_segs_raw) > 1 and len(tgt_segs_raw) <= len(cov_segs):
        tgt_segs = [" ".join(s.split()) for s in tgt_segs_raw]
        for i in range(len(cov_segs) - len(tgt_segs) + 1):
            if cov_segs[i : i + len(tgt_segs)] == tgt_segs:
                return True
    return False


def validate_verify_receipt(
    repo_root: Path,
    task_id: str,
    task_obj: dict[str, Any],
    *,
    goal_id: str = "",
    check_digest: bool = True,
    ref: str | None = None,
    receipt_ref: str | None = None,
    expected_fencing_token: int | None = None,
    expected_owner: str | None = None,
    require_head_ancestor_of: str | None = None,
    require_head_descendant_of: str | None = None,
) -> list[str]:
    """Validate `.agents/current/evidence/verify-<task_id>.json` against TASKS.yaml and candidate/worktree."""
    tid = str(task_id or "").strip()
    expected_cmd = str(task_obj.get("verify_cmd") or "").strip()
    if not expected_cmd:
        return []

    rel_receipt = f"{coordination.resolve_active_goal_rel(repo_root)}/evidence/verify-{tid}.json"
    effective_receipt_ref = ref if receipt_ref is None else receipt_ref
    if effective_receipt_ref is not None and str(effective_receipt_ref).strip().upper() != "WORKTREE":
        rref = str(effective_receipt_ref).strip()
        show_proc = subprocess.run(
            ["git", "show", f"{rref}:{rel_receipt}"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if show_proc.returncode != 0:
            return [
                f"verify-proof: missing execution receipt {rel_receipt} at ref {rref[:12]} "
                f"(run `python3 .agents/scripts/proto.py run-verify --task-id {tid}`)"
            ]
        raw_text = show_proc.stdout.decode("utf-8", errors="replace")
    else:
        receipt_path = repo_root / rel_receipt
        if receipt_path.is_symlink() or not receipt_path.is_file():
            return [
                f"verify-proof: missing execution receipt {rel_receipt} "
                f"(run `python3 .agents/scripts/proto.py run-verify --task-id {tid}`)"
            ]
        try:
            raw_text = receipt_path.read_text(encoding="utf-8")
        except OSError as exc:
            return [f"verify-proof: unable to read verify-{tid}.json ({exc})"]

    try:
        receipt = json.loads(raw_text)
    except ValueError as exc:
        return [f"verify-proof: invalid JSON in verify-{tid}.json ({exc})"]
    if not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int or receipt.get("schema_version") != 1:
        return [f"verify-proof: verify-{tid}.json must be a schema_version 1 JSON object"]

    errors: list[str] = []
    exec_source = receipt.get("execution_source")
    if not isinstance(exec_source, str) or exec_source not in TRUSTED_VERIFY_EXECUTION_SOURCES:
        errors.append(
            f"verify-proof: untrusted or missing execution_source {exec_source!r} in verify-{tid}.json "
            f"(must be one of {sorted(TRUSTED_VERIFY_EXECUTION_SOURCES)})"
        )

    rec_goal_id = str(receipt.get("goal_id") or "").strip()
    if not rec_goal_id:
        errors.append(f"verify-proof: missing or empty goal_id in verify-{tid}.json")
    elif goal_id and rec_goal_id != goal_id:
        errors.append(f"verify-proof: receipt goal_id {rec_goal_id!r} != {goal_id!r}")

    if str(receipt.get("task_id") or "").strip() != tid:
        errors.append(f"verify-proof: receipt task_id {receipt.get('task_id')!r} != {tid!r}")

    recorded_cmd = str(receipt.get("verify_cmd") or "").strip()
    if recorded_cmd != expected_cmd:
        errors.append(
            f"verify-proof: verify_cmd mismatch for {tid} (subset or altered command rejected: "
            f"got {recorded_cmd!r}, expected {expected_cmd!r})"
        )

    exit_code = receipt.get("exit_code")
    if type(exit_code) is not int or exit_code != 0:
        errors.append(f"verify-proof: verify_cmd for {tid} did not pass (exit_code={exit_code!r})")

    exec_at = receipt.get("executed_at")
    if not isinstance(exec_at, str) or not exec_at.strip():
        errors.append(f"verify-proof: missing executed_at in verify-{tid}.json")
    else:
        try:
            parsed_dt = datetime.fromisoformat(exec_at.strip().replace("Z", "+00:00"))
            if parsed_dt.tzinfo is None:
                errors.append(f"verify-proof: executed_at must include timezone in verify-{tid}.json")
        except ValueError:
            errors.append(f"verify-proof: invalid ISO-8601 executed_at {exec_at!r} in verify-{tid}.json")

    head_sha = receipt.get("head_sha")
    head_sha_valid = isinstance(head_sha, str) and bool(_HEX40_RE.fullmatch(head_sha))
    if not head_sha_valid:
        errors.append(f"verify-proof: invalid 40-hex head_sha {head_sha!r} in verify-{tid}.json")

    output_sha = receipt.get("output_sha256")
    output_sha_valid = isinstance(output_sha, str) and bool(_HEX64_RE.fullmatch(output_sha))
    if not output_sha_valid:
        errors.append(f"verify-proof: invalid 64-hex output_sha256 {output_sha!r} in verify-{tid}.json")

    output_truncated = receipt.get("output_truncated")
    if type(output_truncated) is not bool:
        errors.append(f"verify-proof: missing or non-boolean output_truncated in verify-{tid}.json")
    elif output_truncated is False and output_sha_valid:
        stdout_tail = receipt.get("stdout_tail")
        stderr_tail = receipt.get("stderr_tail")
        if stdout_tail is not None and not isinstance(stdout_tail, str):
            errors.append(f"verify-proof: non-string stdout_tail in verify-{tid}.json")
        elif stderr_tail is not None and not isinstance(stderr_tail, str):
            errors.append(f"verify-proof: non-string stderr_tail in verify-{tid}.json")
        else:
            combined_out = (stdout_tail or "") + "\n---STDERR---\n" + (stderr_tail or "")
            expected_out_sha = hashlib.sha256(combined_out.encode("utf-8")).hexdigest()
            if expected_out_sha != output_sha:
                errors.append(
                    f"verify-proof: output_sha256 mismatch in verify-{tid}.json "
                    f"(recorded {output_sha[:12]} != computed {expected_out_sha[:12]})"
                )

    rec_sha = receipt.get("receipt_sha256")
    if not isinstance(rec_sha, str) or not _HEX64_RE.fullmatch(rec_sha):
        errors.append(f"verify-proof: missing or invalid 64-hex receipt_sha256 in verify-{tid}.json")
    else:
        expected_rec_sha = compute_verify_receipt_digest(receipt)
        if rec_sha != expected_rec_sha:
            errors.append(
                f"verify-proof: tampered receipt_sha256 in verify-{tid}.json "
                f"(recorded {rec_sha[:12]} != computed {expected_rec_sha[:12]})"
            )

    is_reused_receipt = bool(str(receipt.get("reused_from_task") or "").strip())
    if expected_fencing_token is not None and expected_fencing_token > 0:
        if is_reused_receipt and "reused_fencing_token" in receipt:
            rec_token = receipt.get("reused_fencing_token")
        else:
            rec_token = receipt.get("fencing_token")
        if type(rec_token) is not int or rec_token != expected_fencing_token:
            errors.append(
                f"verify-proof: receipt fencing_token {rec_token!r} != expected {expected_fencing_token!r}"
            )

    if expected_owner:
        if is_reused_receipt and "reused_by" in receipt:
            rec_owner = str(receipt.get("reused_by") or "").strip()
        else:
            rec_owner = str(receipt.get("owner") or "").strip()
        if rec_owner != str(expected_owner).strip():
            errors.append(
                f"verify-proof: receipt owner {rec_owner!r} != expected {expected_owner!r}"
            )

    if require_head_ancestor_of and head_sha_valid:
        anc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", head_sha, str(require_head_ancestor_of).strip()],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if anc.returncode != 0:
            errors.append(
                f"verify-proof: receipt head_sha {head_sha[:12]} is not an ancestor of {str(require_head_ancestor_of)[:12]}"
            )

    if require_head_descendant_of and head_sha_valid:
        desc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", str(require_head_descendant_of).strip(), head_sha],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if desc.returncode != 0:
            errors.append(
                f"verify-proof: candidate {str(require_head_descendant_of)[:12]} is not an ancestor of receipt head_sha {head_sha[:12]}"
            )

    if check_digest:
        recorded_digest = str(receipt.get("product_tree_digest") or "").strip()
        try:
            current_digest = compute_product_tree_digest(repo_root, ref=ref)
        except ValueError as exc:
            errors.append(f"verify-proof: unable to compute product_tree_digest ({exc})")
        else:
            if not recorded_digest or recorded_digest != current_digest:
                errors.append(
                    f"verify-proof: stale verification receipt for {tid} "
                    f"(product_tree_digest {recorded_digest[:12] or 'missing'} != current {current_digest[:12]}; "
                    f"re-run `python3 .agents/scripts/proto.py run-verify --task-id {tid}`)"
                )
    return errors


def _static_authority_bytes(repo_root: Path, rel_paths: tuple[str, ...]) -> tuple[int, dict[str, int]]:
    total = 0
    per_file: dict[str, int] = {}
    for rel in rel_paths:
        fp = repo_root / rel
        if fp.is_file():
            try:
                sz = fp.stat().st_size
            except OSError:
                sz = 0
            per_file[rel] = sz
            total += sz
    return total, per_file


def compute_observable_proxies(
    repo_root: Path,
    *,
    entries: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
    driver: dict[str, Any],
    review_pass_count: int,
    review_reject_count: int,
    no_progress_exit_zero_count: int,
    tasks_done: int,
    tasks_total: int,
) -> dict[str, Any]:
    """Compute §6.1 observable proxy metrics reusing existing ledger, tasks, driver log, and authority files."""
    min_bytes, min_map = _static_authority_bytes(repo_root, MINIMAL_AUTHORITY_FILES)
    exp_bytes, exp_map = _static_authority_bytes(repo_root, EXPANDED_AUTHORITY_FILES)
    instruction_bytes = {
        "minimal_authority_static_bytes": min_bytes,
        "expanded_authority_static_bytes": exp_bytes,
        "minimal_files_bytes": min_map,
        "expanded_files_bytes": exp_map,
        "proxy_kind": "static_file_proxy",
        "token_usage": "UNKNOWN",
        "token_usage_reason": (
            "Harness/provider token usage is not exposed to local Forge scripts; "
            "file byte counts are static proxies only."
        ),
    }

    driver_observed = isinstance(driver, dict) and driver.get("status") == "OBSERVED"
    driver_no_prog = int(driver.get("no_progress_exits", 0) or 0) if driver_observed else "UNKNOWN"
    driver_idle_dispatches = driver.get("idle_harness_dispatches") if driver_observed else "UNKNOWN"
    ineffective_wakes = {
        "ledger_no_progress_count": no_progress_exit_zero_count,
        "driver_no_progress_exits": driver_no_prog,
        "driver_idle_harness_dispatches": driver_idle_dispatches if driver_idle_dispatches is not None else "UNKNOWN",
        "total_observed": (
            no_progress_exit_zero_count + int(driver.get("no_progress_exits", 0) or 0)
            if driver_observed
            else "UNKNOWN"
        ),
        "excludes_valid_review_reject": True,
        "note": (
            "Observed from PROGRESS.jsonl and native driver log (excludes valid review_reject)."
            if driver_observed
            else "Driver log unavailable; idle/no-progress harness wakes are UNKNOWN."
        ),
    }

    seen_reject_keys: set[tuple[str, Any]] = set()
    seen_fix_keys: set[tuple[str, Any]] = set()
    impl_counts_by_task: dict[str, int] = {}
    normal_plan_updates = 0
    dedup_review_reject = 0
    dedup_review_fix = 0

    auth_approvals = 0
    manual_recoveries = 0
    manual_guidance_edits = 0

    effective_slices = 0

    for idx, entry in enumerate(entries):
        action = str(entry.get("action") or "").strip()
        tid = str(entry.get("task_id") or "").strip()
        epoch = entry.get("epoch")
        dedup_key = (tid, epoch if epoch is not None else idx)
        v_exit = int(entry.get("verify_exit", 0) or 0)

        if action == "review_reject":
            if dedup_key not in seen_reject_keys:
                seen_reject_keys.add(dedup_key)
                dedup_review_reject += 1
        elif action == "review_fix":
            if dedup_key not in seen_fix_keys:
                seen_fix_keys.add(dedup_key)
                dedup_review_fix += 1
        elif action == "implement" and tid:
            impl_counts_by_task[tid] = impl_counts_by_task.get(tid, 0) + 1
        elif action == "plan_update":
            normal_plan_updates += 1

        if action in {"implement", "review_pass", "review_fix"} and v_exit == 0:
            effective_slices += 1

        category = str(entry.get("intervention_category") or "").strip().lower()
        if category in {"authorization", "approval"} or action in {"authorization", "approval"}:
            auth_approvals += 1
        elif category in {"manual_recovery", "recovery"} or action == "manual_recovery":
            manual_recoveries += 1
        elif (
            category in {"guidance", "manual_guidance", "manual_edit"}
            or action in {"manual_intervention", "human_intervention"}
            or (entry.get("manual_touch") is True and action != "plan_update")
        ):
            manual_guidance_edits += 1

    task_fail_retries = sum(int(t.get("fail_count", 0) or 0) for t in tasks)
    repeated_impls = sum(max(0, cnt - 1) for cnt in impl_counts_by_task.values())
    reopened_or_retry_count = task_fail_retries + repeated_impls

    rework = {
        "review_reject_count": dedup_review_reject,
        "review_fix_count": dedup_review_fix,
        "reopened_or_retry_count": reopened_or_retry_count,
        "total_rework_events": dedup_review_reject + dedup_review_fix + reopened_or_retry_count,
        "normal_plan_updates": normal_plan_updates,
    }

    manual_interventions = {
        "authorization_or_approval": auth_approvals,
        "manual_recovery": manual_recoveries,
        "manual_guidance_or_edit": manual_guidance_edits,
        "plan_updates": normal_plan_updates,
        "observed_total": auth_approvals + manual_recoveries + manual_guidance_edits,
        "unlogged_interventions": "UNKNOWN",
    }

    effective_progress = {
        "tasks_done": tasks_done,
        "tasks_total": tasks_total,
        "effective_slices": effective_slices,
        "review_pass_count": review_pass_count,
    }

    return {
        "instruction_bytes": instruction_bytes,
        "driver_counts": driver,
        "ineffective_wakes": ineffective_wakes,
        "rework": rework,
        "manual_interventions": manual_interventions,
        "effective_progress": effective_progress,
    }


def compute_engineering_cost(
    repo_root: Path,
    *,
    entries: list[dict[str, Any]],
    review_rounds_total: int,
) -> dict[str, Any]:
    """Compute observable, verifiable engineering cost indicators (zero fabricated savings percentages)."""
    runtime_asset_count = 0
    init_template_count = 0
    manifest_config_dup = 0
    manifest_path = repo_root / "runtime/manifest.json"
    install_path = repo_root / ".agents/forge-install.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            runtime_asset_count = len(manifest.get("runtime_assets") or [])
            init_tpls = manifest.get("init_templates") or []
            init_template_count = len(init_tpls)
            if any(
                isinstance(item, dict) and item.get("dst") == ".agents/config.json"
                for item in init_tpls
            ):
                manifest_config_dup = 1
        except (OSError, ValueError):
            pass
    elif install_path.is_file():
        try:
            install_meta = json.loads(install_path.read_text(encoding="utf-8"))
            assets = install_meta.get("assets")
            if isinstance(assets, dict):
                runtime_asset_count = len(assets)
        except (OSError, ValueError):
            pass

    agents_claude_diverged = 0
    agents_tpl = repo_root / "templates/AGENTS.md"
    claude_tpl = repo_root / "templates/CLAUDE.md"
    if agents_tpl.is_file() and claude_tpl.is_file():
        if agents_tpl.read_text(encoding="utf-8").strip() != claude_tpl.read_text(encoding="utf-8").strip():
            agents_claude_diverged = 1

    duplicate_authority_points = {
        "total": manifest_config_dup + agents_claude_diverged,
        "manifest_config_template_duplicate": manifest_config_dup,
        "agents_claude_pointer_diverged": agents_claude_diverged,
    }

    ev_dir = coordination.resolve_active_goal_dir(repo_root) / "evidence"
    total_records = 0
    fresh_count = 0
    stale_count = 0
    degraded_offline_count = 0
    if ev_dir.is_dir():
        for rec_file in sorted(ev_dir.glob("research-*.json")):
            try:
                rec = json.loads(rec_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(rec, dict):
                continue
            total_records += 1
            if rec.get("offline_degraded") is True or str(rec.get("status", "")).upper() == "DEGRADED_OFFLINE":
                degraded_offline_count += 1
            elif str(rec.get("status", "")).upper() == "STALE":
                stale_count += 1
            else:
                fresh_count += 1

    reuse_events = sum(
        1
        for e in entries
        if str(e.get("action") or "").strip() == "research_reuse" or e.get("research_reused") is True
    )

    total_slices = sum(
        1
        for e in entries
        if str(e.get("action") or "").strip() in {"implement", "review_pass", "review_reject", "review_fix"}
    )
    manual_touches = sum(
        1
        for e in entries
        if e.get("manual_touch") is True
        or str(e.get("action") or "").strip() in {"manual_intervention", "human_intervention", "plan_update"}
    )
    rework_count = sum(
        1
        for e in entries
        if str(e.get("action") or "").strip() in {"review_reject", "review_fix"}
    )
    epochs = [
        int(e["epoch"])
        for e in entries
        if isinstance(e.get("epoch"), int) and int(e["epoch"]) > 0
    ]
    lock_epochs_consumed = (max(epochs) - min(epochs) + 1) if epochs else 0

    return {
        "runtime_asset_count": runtime_asset_count,
        "init_template_count": init_template_count,
        "duplicate_authority_points": duplicate_authority_points,
        "research_evidence": {
            "total_records": total_records,
            "fresh_count": fresh_count,
            "stale_count": stale_count,
            "degraded_offline_count": degraded_offline_count,
            "reuse_events": reuse_events,
        },
        "execution_overhead": {
            "total_slices": total_slices,
            "manual_touches": manual_touches,
            "human_interventions": manual_touches,
            "lock_epochs_consumed": lock_epochs_consumed,
            "review_rounds_total": review_rounds_total,
            "rework_count": rework_count,
        },
    }


def compute_metrics(
    repo_root: Path,
    *,
    progress_file: Path | None = None,
    tasks_file: Path | None = None,
    driver_log: Path | None = None,
    parse_tasks_fn: Callable[[str], dict[str, Any]],
    progress_entries_fn: Callable[[str], list[dict[str, Any]]],
    load_project_state_fn: Callable[[Path], dict[str, Any]],
) -> dict[str, Any]:
    """Compute frozen §6.2 objective effectiveness metrics from PROGRESS.jsonl, TASKS.yaml, and project-state.json."""
    prog_path = progress_file if progress_file is not None else (coordination.resolve_active_goal_dir(repo_root) / "PROGRESS.jsonl")
    entries: list[dict[str, Any]] = []
    if prog_path.is_file():
        entries = progress_entries_fn(prog_path.read_text(encoding="utf-8"))

    total_turns = len(entries)
    auto_turns = 0
    idle_wakes_avoided = 0
    review_pass_count = 0
    review_reject_count = 0
    p0_count = 0
    p1_count = 0
    p2_count = 0
    p3_count = 0
    failure_count = 0
    recovery_count = 0
    no_progress_exit_zero_count = 0

    for entry in entries:
        action = str(entry.get("action") or "").strip()
        exec_mode = str(entry.get("execution_mode") or "").strip().upper()
        reason = str(entry.get("reason") or "").strip()

        is_auto = (
            exec_mode == "AUTO"
            or action in {"auto_exec", "recover_preclaim", "execute_writeback", "archive"}
        )
        if is_auto:
            auto_turns += 1
        if is_auto or exec_mode == "STOP" or action == "idle_check":
            idle_wakes_avoided += 1

        if action == "review_pass":
            review_pass_count += 1
        elif action == "review_reject":
            review_reject_count += 1

        grading = entry.get("review_grading")
        if isinstance(grading, dict):
            sc = grading.get("severity_counts")
            if isinstance(sc, dict):
                p0_count += int(sc.get("P0", 0) or 0)
                p1_count += int(sc.get("P1", 0) or 0)
                p2_count += int(sc.get("P2", 0) or 0)
                p3_count += int(sc.get("P3", 0) or 0)

        v_exit = int(entry.get("verify_exit", 0) or 0)
        if v_exit != 0 or action in {"blocked", "failure", "review_reject"}:
            failure_count += 1

        if action in {"recover_preclaim", "recovery", "review_fix"} or entry.get("recovered") is True:
            recovery_count += 1

        if reason == "NO_PROGRESS_EXIT_ZERO" or action == "no_progress_exit_zero":
            no_progress_exit_zero_count += 1

    agent_turns = total_turns - auto_turns
    auto_ratio = round(auto_turns / total_turns, 4) if total_turns > 0 else 0.0

    if tasks_file is not None:
        tasks_path = tasks_file
    elif progress_file is not None and (prog_path.parent / "TASKS.yaml").is_file():
        tasks_path = prog_path.parent / "TASKS.yaml"
    else:
        tasks_path = coordination.resolve_active_goal_dir(repo_root) / "TASKS.yaml"
    tasks: list[dict[str, Any]] = []
    tasks_total = 0
    tasks_done = 0
    task_review_rounds = 0
    if tasks_path.is_file():
        doc = parse_tasks_fn(tasks_path.read_text(encoding="utf-8"))
        tasks = [t for t in doc.get("tasks", []) if isinstance(t, dict)]
        tasks_total = len(tasks)
        tasks_done = sum(1 for t in tasks if str(t.get("status", "")) == "DONE")
        task_review_rounds = sum(int(t.get("review_rounds", 0) or 0) for t in tasks)

    review_rounds_total = max(task_review_rounds, review_pass_count + review_reject_count)

    pstate = load_project_state_fn(repo_root)
    wbs = [wb for wb in pstate.get("pending_writebacks", []) if isinstance(wb, dict)]
    pending_wbs = sum(1 for wb in wbs if wb.get("status") in {"pending", "failed"})
    completed_wbs = sum(1 for wb in wbs if wb.get("status") == "completed")

    driver_report = measure_driver_log(driver_log)
    return {
        "total_turns": total_turns,
        "auto_turns": auto_turns,
        "agent_turns": agent_turns,
        "auto_ratio": auto_ratio,
        "idle_wakes_avoided": idle_wakes_avoided,
        "ledger_counts_note": "Legacy turn and idle estimates are progress-record counts, not observed model wakes.",
        "driver": driver_report,
        "review_rounds_total": review_rounds_total,
        "review_pass_count": review_pass_count,
        "review_reject_count": review_reject_count,
        "p0_count": p0_count,
        "p1_count": p1_count,
        "p2_count": p2_count,
        "p3_count": p3_count,
        "failure_count": failure_count,
        "recovery_count": recovery_count,
        "no_progress_exit_zero_count": no_progress_exit_zero_count,
        "tasks_done": tasks_done,
        "tasks_total": tasks_total,
        "pending_writebacks_count": pending_wbs,
        "completed_writebacks_count": completed_wbs,
        "engineering_cost": compute_engineering_cost(
            repo_root,
            entries=entries,
            review_rounds_total=review_rounds_total,
        ),
        "observable_proxies": compute_observable_proxies(
            repo_root,
            entries=entries,
            tasks=tasks,
            driver=driver_report,
            review_pass_count=review_pass_count,
            review_reject_count=review_reject_count,
            no_progress_exit_zero_count=no_progress_exit_zero_count,
            tasks_done=tasks_done,
            tasks_total=tasks_total,
        ),
    }


VALID_FAILURE_CLASSES = ("transient", "environment", "conflict", "logic", "permission")


def classify_failure(
    message: str = "",
    *,
    exit_code: int = 1,
    context: str = "",
) -> dict[str, Any]:
    """Classify a failure into Forge §5.3 taxonomy: transient | environment | conflict | logic | permission.

    Returns structured classification with `failure_class`, `retryable`, `max_retries`,
    `recommended_action`, and `matched_signals`.
    """
    combined = f"{context} {message}".lower()

    permission_signals = [
        sig
        for sig in (
            "stop_revoked",
            "explicit_stop",
            "authorization_revoked",
            "permission denied",
            "eacces",
            "unauthorized",
            "forbidden",
            "401",
            "403",
            "protected branch",
            "not authenticated",
            "authentication failed",
        )
        if sig in combined
    ]
    if permission_signals:
        return {
            "failure_class": "permission",
            "retryable": False,
            "max_retries": 0,
            "recommended_action": "STOP_AND_ESCALATE",
            "exit_code": int(exit_code),
            "matched_signals": permission_signals,
        }

    conflict_signals = [
        sig
        for sig in (
            "stale_dispatch",
            "fencing_token",
            "non-fast-forward",
            "failed to push some refs",
            "cannot lock ref",
            "lock conflict",
            "cas mismatch",
            "writeback_authority_conflict",
            "writeback_intent_cas_failed",
            "409 conflict",
        )
        if sig in combined
    ]
    if int(exit_code) == 3 or conflict_signals:
        if int(exit_code) == 3 and "exit_code==3" not in conflict_signals:
            conflict_signals.append("exit_code==3")
        return {
            "failure_class": "conflict",
            "retryable": False,
            "max_retries": 0,
            "recommended_action": "DISCARD_AND_REDISPATCH",
            "exit_code": int(exit_code),
            "matched_signals": conflict_signals,
        }

    timeout_signals = [
        sig
        for sig in (
            "timed out",
            "timeout",
            "lease expired",
            "approval wait",
            "hung",
            "unresponsive",
            "sigterm",
            "sigkill",
        )
        if sig in combined
    ]
    if int(exit_code) in (124, 137, 143) or timeout_signals:
        if int(exit_code) in (124, 137, 143) and f"exit_code=={int(exit_code)}" not in timeout_signals:
            timeout_signals.append(f"exit_code=={int(exit_code)}")
        return {
            "failure_class": "unknown_timeout",
            "execution_outcome": "UNKNOWN",
            "increment_logic_fail_count": False,
            "retryable": True,
            "max_retries": 2,
            "recommended_action": "RECONCILE_AND_BOUNDED_BACKOFF",
            "exit_code": int(exit_code),
            "matched_signals": timeout_signals,
        }

    env_signals = [
        sig
        for sig in (
            "not found in path",
            "command not found",
            "gh cli not available",
            "no space left",
            "read-only file system",
            "noexec",
            "missing_capabilities",
            "modulenotfounderror",
            "importerror",
            "enoent",
            "no writeback sink configured",
        )
        if sig in combined
    ]
    if env_signals:
        return {
            "failure_class": "environment",
            "retryable": False,
            "max_retries": 0,
            "recommended_action": "BLOCK_OR_DOWNGRADE",
            "exit_code": int(exit_code),
            "matched_signals": env_signals,
        }

    transient_signals = [
        sig
        for sig in (
            "writeback_precheck_unknown",
            "timed out",
            "timeout",
            "rate limit",
            "temporarily unavailable",
            "connection reset",
            "connection refused",
            "econnreset",
            "etimedout",
            "http error 5",
            "500",
            "502",
            "503",
            "504",
            "429",
            "network",
        )
        if sig in combined
    ]
    if transient_signals:
        return {
            "failure_class": "transient",
            "retryable": True,
            "max_retries": 3,
            "recommended_action": "BOUNDED_RETRY",
            "exit_code": int(exit_code),
            "matched_signals": transient_signals,
        }

    logic_signals = [
        sig
        for sig in (
            "no_progress_exit_zero",
            "assertionerror",
            "review_reject",
            "verify_cmd",
            "write_scope violation",
            "invariant",
            "syntaxerror",
        )
        if sig in combined
    ]
    if int(exit_code) == 4 and "exit_code==4" not in logic_signals:
        logic_signals.append("exit_code==4")
    return {
        "failure_class": "logic",
        "retryable": True,
        "max_retries": 2,
        "recommended_action": "BOUNDED_REWORK",
        "exit_code": int(exit_code),
        "matched_signals": logic_signals,
    }


def _parse_iso_utc(raw: str) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def persist_writeback_intent_to_git(
    repo_root: Path,
    *,
    wb_id: str,
    project_state_rel: str = ".agents/project-state.json",
    expected_head: str = "",
) -> dict[str, Any]:
    """Commit (and non-force CAS push when origin exists) pending writeback intent before external side effects."""
    if not (repo_root / ".git").exists():
        return {
            "ok": True,
            "git_repo": False,
            "intent_persisted_in_git": False,
            "intent_commit_sha": "",
            "intent_pushed_remote": False,
            "error": "",
            "failure_classification": None,
        }

    if expected_head:
        branch = _git_current_branch(repo_root)
        remote = _git_cmd(repo_root, "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}")
        if (
            not branch or _git_head_sha(repo_root) != expected_head
            or remote.returncode or remote.stdout.split()[:1] != [expected_head]
        ):
            err = "WRITEBACK_INTENT_CAS_FAILED: live authority changed before persisting writeback."
            return {
                "ok": False, "error": err,
                "failure_classification": classify_failure(err, exit_code=1, context="writeback_intent_push"),
            }

    add_proc = _git_cmd(repo_root, "add", project_state_rel)
    if add_proc.returncode != 0:
        err = (add_proc.stderr or add_proc.stdout or f"git add {project_state_rel} failed").strip()
        return {
            "ok": False,
            "git_repo": True,
            "intent_persisted_in_git": False,
            "intent_commit_sha": _git_head_sha(repo_root),
            "intent_pushed_remote": False,
            "error": f"WRITEBACK_INTENT_GIT_ADD_FAILED: {err}",
            "failure_classification": classify_failure(err, exit_code=add_proc.returncode, context="writeback_intent_add"),
        }

    diff_proc = _git_cmd(repo_root, "diff", "--cached", "--quiet", "--", project_state_rel)
    if diff_proc.returncode == 1:
        commit_proc = _git_cmd(
            repo_root,
            "commit",
            "-m",
            f"chore(writeback): record pending intent {wb_id}",
            "--",
            project_state_rel,
        )
        if commit_proc.returncode != 0:
            err = (commit_proc.stderr or commit_proc.stdout or "git commit writeback intent failed").strip()
            return {
                "ok": False,
                "git_repo": True,
                "intent_persisted_in_git": False,
                "intent_commit_sha": _git_head_sha(repo_root),
                "intent_pushed_remote": False,
                "error": f"WRITEBACK_INTENT_GIT_COMMIT_FAILED: {err}",
                "failure_classification": classify_failure(
                    err, exit_code=commit_proc.returncode, context="writeback_intent_commit"
                ),
            }
    elif diff_proc.returncode != 0:
        err = (diff_proc.stderr or diff_proc.stdout or "git diff --cached check failed").strip()
        return {
            "ok": False,
            "git_repo": True,
            "intent_persisted_in_git": False,
            "intent_commit_sha": _git_head_sha(repo_root),
            "intent_pushed_remote": False,
            "error": f"WRITEBACK_INTENT_GIT_DIFF_FAILED: {err}",
            "failure_classification": classify_failure(err, exit_code=diff_proc.returncode, context="writeback_intent_diff"),
        }

    commit_sha = _git_head_sha(repo_root)
    if _git_has_origin(repo_root):
        branch = _git_current_branch(repo_root)
        if not branch:
            err = "Detached HEAD: cannot perform non-force remote CAS push for writeback intent."
            return {
                "ok": False,
                "git_repo": True,
                "intent_persisted_in_git": False,
                "intent_commit_sha": commit_sha,
                "intent_pushed_remote": False,
                "error": f"WRITEBACK_INTENT_CAS_FAILED: {err}",
                "failure_classification": classify_failure(err, exit_code=1, context="writeback_intent_push"),
            }
        push_proc = _git_cmd(repo_root, "push", "origin", branch)
        if push_proc.returncode != 0:
            err = (push_proc.stderr or push_proc.stdout or f"git push origin {branch} failed").strip()
            return {
                "ok": False,
                "git_repo": True,
                "intent_persisted_in_git": False,
                "intent_commit_sha": commit_sha,
                "intent_pushed_remote": False,
                "error": f"WRITEBACK_INTENT_CAS_FAILED: {err}",
                "failure_classification": classify_failure(
                    err, exit_code=push_proc.returncode, context="writeback_intent_push"
                ),
            }
        return {
            "ok": True,
            "git_repo": True,
            "intent_persisted_in_git": True,
            "intent_commit_sha": commit_sha,
            "intent_pushed_remote": True,
            "error": "",
            "failure_classification": None,
        }

    return {
        "ok": True,
        "git_repo": True,
        "intent_persisted_in_git": True,
        "intent_commit_sha": commit_sha,
        "intent_pushed_remote": False,
        "error": "",
        "failure_classification": None,
    }


def _resolve_authoritative_remote_ref(repo_root: Path) -> str:
    up = _git_cmd(repo_root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if up.returncode == 0 and up.stdout.strip():
        cand = up.stdout.strip()
        if _git_cmd(repo_root, "rev-parse", "--verify", cand).returncode == 0:
            return cand
    branch = _git_current_branch(repo_root)
    if branch:
        cand = f"origin/{branch}"
        if _git_cmd(repo_root, "rev-parse", "--verify", cand).returncode == 0:
            return cand
    if _git_cmd(repo_root, "rev-parse", "--verify", "FETCH_HEAD").returncode == 0:
        return "FETCH_HEAD"
    return ""


def _read_json_from_git_ref(repo_root: Path, ref: str, rel_path: str) -> dict[str, Any]:
    proc = _git_cmd(repo_root, "show", f"{ref}:{rel_path}")
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        parsed = json.loads(proc.stdout)
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


def fetch_remote_authoritative_state(
    repo_root: Path,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fetch remote authoritative lock.json and project-state.json for cross-node recovery."""
    has_origin = _git_has_origin(repo_root)
    remote_fetched = False
    remote_ref = ""
    remote_lock: dict[str, Any] = {}
    remote_pstate: dict[str, Any] = {}

    if has_origin:
        fetch_proc = _git_cmd(repo_root, "fetch", "origin")
        if fetch_proc.returncode != 0:
            err = (fetch_proc.stderr or fetch_proc.stdout or "git fetch origin failed").strip()
            return {
                "ok": False,
                "status": "remote_fetch_failed",
                "remote_fetched": False,
                "remote_ref": "",
                "error": f"Cross-node remote fetch failed: {err}",
                "failure_classification": classify_failure(
                    err, exit_code=fetch_proc.returncode, context="recover_preclaim_fetch"
                ),
            }
        remote_fetched = True
        remote_ref = _resolve_authoritative_remote_ref(repo_root)
        if not remote_ref:
            err = "git fetch origin succeeded, but no authoritative remote tracking ref could be resolved."
            return {
                "ok": False,
                "status": "remote_fetch_failed",
                "remote_fetched": True,
                "remote_ref": "",
                "error": err,
                "failure_classification": classify_failure(err, exit_code=1, context="recover_preclaim_ref"),
            }
        remote_coord = _read_json_from_git_ref(repo_root, remote_ref, coordination.COORDINATION_REL)
        if remote_coord:
            leases = remote_coord.get("leases") or {}
            active_lease = next(
                (
                    (uk, lv)
                    for uk, lv in leases.items()
                    if isinstance(lv, dict) and str(lv.get("state", "ACTIVE")).upper() == "ACTIVE"
                ),
                None,
            )
            if active_lease:
                uk, lv = active_lease
                remote_lock = {
                    "status": "locked",
                    "owner": str(lv.get("owner", "")),
                    "task_id": str(lv.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)),
                    "fencing_token": int(remote_coord.get("fencing_token", 0) or 0),
                    "expire_at": str(lv.get("expires_at") or lv.get("expire_at") or ""),
                }
            else:
                remote_lock = {
                    "status": "unlocked" if (remote_coord.get("active_goals") or {}) else "halted",
                    "owner": "",
                    "task_id": "",
                    "fencing_token": int(remote_coord.get("fencing_token", 0) or 0),
                    "expire_at": "",
                }
        else:
            remote_lock = _read_json_from_git_ref(repo_root, remote_ref, ".agents/lock.json")
        remote_pstate = _read_json_from_git_ref(repo_root, remote_ref, ".agents/project-state.json")
    else:
        if coordination.is_unified_state(repo_root):
            remote_lock, _ = coordination.read_lock_view(repo_root)
        else:
            lock_path = repo_root / ".agents/lock.json"
            if lock_path.is_file():
                try:
                    loaded = json.loads(lock_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        remote_lock = loaded
                except (OSError, ValueError):
                    remote_lock = {}
        pstate_path = repo_root / ".agents/project-state.json"
        if pstate_path.is_file():
            try:
                loaded = json.loads(pstate_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    remote_pstate = loaded
            except (OSError, ValueError):
                remote_pstate = {}

    remote_lock_status = str(remote_lock.get("status") or "unknown")
    remote_fencing_token: int | None = None
    if remote_lock:
        try:
            remote_fencing_token = int(remote_lock.get("fencing_token", 0) or 0)
        except (TypeError, ValueError):
            remote_fencing_token = None
    remote_owner = str(remote_lock.get("owner") or "")
    remote_task = str(remote_lock.get("task_id") or "")
    remote_lease_expires_at = str(remote_lock.get("expire_at") or "")

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    expire_dt = _parse_iso_utc(remote_lease_expires_at)
    if remote_lock_status in {"locked", "releasing"}:
        lease_expired = bool(expire_dt is not None and now_utc >= expire_dt)
        can_attempt_cas_takeover = lease_expired
    else:
        lease_expired = False
        can_attempt_cas_takeover = remote_lock_status == "unlocked"

    unconfirmed_writebacks: list[dict[str, Any]] = []
    raw_wbs = remote_pstate.get("pending_writebacks", [])
    if isinstance(raw_wbs, list):
        for wb in raw_wbs:
            if not isinstance(wb, dict):
                continue
            wb_status = str(wb.get("status") or "")
            wb_precheck = str(wb.get("precheck_state") or "")
            if wb_status in {"pending", "failed"} or wb_precheck == "UNKNOWN":
                unconfirmed_writebacks.append(
                    {
                        "id": str(wb.get("id") or wb.get("writeback_id") or ""),
                        "source_id": str(wb.get("source_id") or ""),
                        "source_ref": str(wb.get("source_ref") or ""),
                        "status": wb_status,
                        "precheck_state": wb_precheck,
                        "intent_recorded_at": str(wb.get("intent_recorded_at") or ""),
                        "updated_at": str(wb.get("updated_at") or ""),
                    }
                )

    side_effect_guard_blocked = len(unconfirmed_writebacks) > 0
    return {
        "ok": True,
        "status": "cross_node_cas_required",
        "remote_fetched": remote_fetched,
        "remote_ref": remote_ref,
        "remote_lock_status": remote_lock_status,
        "remote_fencing_token": remote_fencing_token,
        "remote_owner": remote_owner,
        "remote_task": remote_task,
        "remote_lease_expires_at": remote_lease_expires_at,
        "lease_expired": lease_expired,
        "can_attempt_cas_takeover": can_attempt_cas_takeover,
        "unconfirmed_writebacks": unconfirmed_writebacks,
        "side_effect_guard_blocked": side_effect_guard_blocked,
        "block_blind_repost": side_effect_guard_blocked,
    }


def build_recovery_context(
    *,
    workspace_mode: str = "same_workspace",
    anomaly: dict[str, Any] | None = None,
    remote_fencing_token: int | None = None,
    remote_ref: str = "",
    remote_fetched: bool = False,
    remote_lock_status: str = "",
    remote_owner: str = "",
    remote_task: str = "",
    remote_lease_expires_at: str = "",
    lease_expired: bool = False,
    can_attempt_cas_takeover: bool = False,
    unconfirmed_writebacks: list[dict[str, Any]] | None = None,
    side_effect_guard_blocked: bool = False,
    block_blind_repost: bool = False,
) -> dict[str, Any]:
    """Describe §5.4 recovery model cleanly separating same-workspace vs cross-node CAS/fencing."""
    mode = workspace_mode if workspace_mode in {"same_workspace", "cross_node"} else "same_workspace"
    if mode == "cross_node":
        unconfirmed = list(unconfirmed_writebacks or [])
        guard_blocked = bool(side_effect_guard_blocked or len(unconfirmed) > 0)
        return {
            "recovery_scope": "cross_node",
            "requires_isolated_workspace": True,
            "requires_pid_liveness_proof": False,
            "cas_mechanism": "remote_git_fetch_and_non_force_push",
            "remote_fetched": bool(remote_fetched),
            "remote_ref": remote_ref,
            "remote_lock_status": remote_lock_status,
            "remote_fencing_token": remote_fencing_token,
            "remote_owner": remote_owner,
            "remote_task": remote_task,
            "remote_lease_expires_at": remote_lease_expires_at,
            "lease_expired": bool(lease_expired),
            "can_attempt_cas_takeover": bool(can_attempt_cas_takeover),
            "unconfirmed_writebacks": unconfirmed,
            "side_effect_guard_blocked": guard_blocked,
            "block_blind_repost": bool(block_blind_repost or guard_blocked),
            "git_fencing_protects_external_api": False,
            "external_side_effect_guard": "intent_first_and_remote_reconciliation",
            "external_reconciliation_requirement": (
                "Blind external re-POST is strictly forbidden. Any unconfirmed (pending/failed/UNKNOWN) "
                "writeback recorded in remote .agents/project-state.json must be reconciled against the "
                "external API via full paginated marker scan before any retry."
            ),
        }
    return {
        "recovery_scope": "same_workspace",
        "requires_isolated_workspace": False,
        "requires_pid_liveness_proof": True,
        "safe_auto_recoverable": bool((anomaly or {}).get("safe_auto_recoverable", False)),
        "cas_mechanism": "git_checkout_head_lock_only_when_product_clean",
        "git_fencing_protects_external_api": False,
        "external_side_effect_guard": "intent_first_and_remote_reconciliation",
    }


AUTHORITATIVE_STATE_FILES = frozenset({
    ".agents/lock.json",
    ".agents/current/TASKS.yaml",
    ".agents/current/PROGRESS.jsonl",
    ".agents/current/HANDOFF.md",
    ".agents/current/RELEASE.json",
})
VALID_DELIVERY_TYPES = frozenset({"implement", "review", "blocked", "accept"})


VALID_ISOLATION_MODES = ("fresh_subagent", "fresh_subprocess", "independent_session", "same_session")
INDEPENDENT_ISOLATION_MODES = frozenset({"fresh_subagent", "fresh_subprocess", "independent_session"})
SYNTHETIC_OWNER_SUFFIX_RE = re.compile(
    r"-e\d+-(?:implement|rework|review|accept|release|rollover_archive_and_triage|triage_and_init_goal|retry_writeback)-[a-z0-9_-]+$",
    re.IGNORECASE,
)


def canonical_base_owner(owner: str) -> str:
    """Strip Forge auto-synthesized per-epoch dispatch suffix to recover logical base owner."""
    raw = str(owner or "").strip()
    if not raw:
        return ""
    stripped = SYNTHETIC_OWNER_SUFFIX_RE.sub("", raw).strip()
    return stripped or raw


def is_same_logical_owner(owner_a: str, owner_b: str) -> bool:
    """Return True iff two owners refer to the same identity directly or via synthetic dispatch suffix."""
    a = str(owner_a or "").strip()
    b = str(owner_b or "").strip()
    if not a or not b:
        return False
    if a == b:
        return True
    return canonical_base_owner(a) == canonical_base_owner(b)


def build_worker_result_template(
    *,
    mode: str = "",
    decision: str = "",
    task_id: str = "",
    owner: str = "",
    epoch: int = 0,
    base_sha: str = "",
    host_driver: bool = False,
    requires_fresh_independent_session: bool = False,
) -> dict[str, Any]:
    """Return a concrete pre-filled worker-result JSON template for the active slice."""
    mode_u = str(mode or decision or "").strip().upper()
    if mode_u == "REVIEW":
        tpl: dict[str, Any] = {
            "schema_version": 1,
            "delivery_type": "review",
            "task_id": str(task_id or "").strip(),
            "owner": str(owner or "").strip(),
            "epoch": int(epoch or 0),
            "base_sha": str(base_sha or "").strip(),
            "verdict": "",
            "required_obligations_passed": None,
            "findings": [],
            "summary": "",
            "evidence_refs": [],
        }
        if host_driver or requires_fresh_independent_session:
            tpl["isolation_mode"] = "fresh_subagent"
            tpl["worker_session_id"] = ""
        return tpl
    elif mode_u in {"ACCEPT", "RELEASE", "READY_TO_RELEASE"}:
        delivery_type = "accept"
        verdict = ""
    else:
        delivery_type = "implement"
        verdict = "DONE"
    tpl_out: dict[str, Any] = {
        "schema_version": 1,
        "delivery_type": delivery_type,
        "task_id": str(task_id or "").strip(),
        "owner": str(owner or "").strip(),
        "epoch": int(epoch or 0),
        "base_sha": str(base_sha or "").strip(),
        "verdict": verdict,
        "summary": "",
        "evidence_refs": [],
    }
    if host_driver:
        tpl_out["isolation_mode"] = "fresh_subagent" if requires_fresh_independent_session else "fresh_subagent"
        tpl_out["worker_session_id"] = ""
    return tpl_out


def validate_worker_delivery(
    payload: Any,
    *,
    expected_task_id: str,
    expected_owner: str,
    expected_epoch: int,
    expected_base_sha: str = "",
    dirty_paths: set[str] | list[str] | None = None,
    allowed_authoritative_paths: set[str] | list[str] | None = None,
    require_independent_session: bool = False,
    strict_isolation_attestation: bool = False,
    driver_session_id: str = "",
) -> tuple[bool, list[str], dict[str, Any]]:
    """Validate structured Driver-Worker delivery contract (Forge v0.4.5 §4 / I-C4 & v0.5.9 U6M7-C1).

    Driver is the sole authoritative writer of protocol state files. Any direct
    Worker edit to AUTHORITATIVE_STATE_FILES or missing/stale/mismatched verdict
    is rejected deterministically.
    """
    errors: list[str] = []
    dirty = set(dirty_paths or ())
    allowed_auth = {str(p).strip().replace("\\", "/").lstrip("./") for p in (allowed_authoritative_paths or ()) if str(p).strip()}
    tampered = sorted(
        p
        for p in dirty
        if (p in AUTHORITATIVE_STATE_FILES or coordination.is_authoritative_state_path(p))
        and p.replace("\\", "/").lstrip("./") not in allowed_auth
    )
    if tampered:
        errors.append(
            f"WORKER_STATE_TAMPERED: Worker directly modified authoritative protocol files: {', '.join(tampered)}"
        )

    if not isinstance(payload, dict):
        errors.append("INVALID_DELIVERY_PAYLOAD: Worker delivery result must be a JSON object.")
        return False, errors, {}

    delivery_type = str(payload.get("delivery_type") or "").strip().lower()
    if delivery_type not in VALID_DELIVERY_TYPES:
        if payload.get("role") is not None and str(payload.get("role") or "").strip():
            errors.append(
                f"INVALID_DELIVERY_TYPE: expected one of {sorted(VALID_DELIVERY_TYPES)}, got {delivery_type!r} "
                f"(detected 'role' field — use 'delivery_type' instead of 'role')"
            )
        else:
            errors.append(
                f"INVALID_DELIVERY_TYPE: expected one of {sorted(VALID_DELIVERY_TYPES)}, got {delivery_type!r} "
                f"(set 'delivery_type' to one of {sorted(VALID_DELIVERY_TYPES)})"
            )

    task_id = str(payload.get("task_id") or "").strip()
    if task_id != str(expected_task_id).strip():
        errors.append(
            f"TASK_ID_MISMATCH: expected {expected_task_id!r}, got {task_id!r}"
        )

    owner = str(payload.get("owner") or "").strip()
    if owner != str(expected_owner).strip():
        errors.append(
            f"OWNER_MISMATCH: expected {expected_owner!r}, got {owner!r}"
        )

    try:
        epoch = int(payload.get("epoch"))
    except (TypeError, ValueError):
        epoch = -1
    if epoch != int(expected_epoch):
        errors.append(
            f"STALE_EPOCH: expected {expected_epoch}, got {payload.get('epoch')!r}"
        )

    base_sha = str(payload.get("base_sha") or "").strip()
    if expected_base_sha and base_sha and base_sha != expected_base_sha:
        errors.append(
            f"STALE_BASE_SHA: expected {expected_base_sha}, got {base_sha}"
        )

    summary = str(payload.get("summary") or "").strip()
    if not summary:
        errors.append("MISSING_SUMMARY: Worker delivery result requires a non-empty summary.")

    verdict = str(payload.get("verdict") or "").strip().upper()
    evidence_refs = payload.get("evidence_refs") or []
    if not isinstance(evidence_refs, list):
        errors.append("INVALID_EVIDENCE_REFS: evidence_refs must be a list of strings.")
        evidence_refs = []
    evidence_refs = [str(x).strip() for x in evidence_refs if str(x).strip()]

    has_req_field = "required_obligations_passed" in payload
    raw_req_passed = payload.get("required_obligations_passed")
    req_passed_bool: bool | None = None
    if has_req_field and raw_req_passed is not None:
        if type(raw_req_passed) is not bool:
            errors.append(
                f"INVALID_REQUIRED_OBLIGATIONS_TYPE: expected JSON boolean true/false, got {type(raw_req_passed).__name__} ({raw_req_passed!r})"
            )
        else:
            req_passed_bool = raw_req_passed

    if delivery_type == "implement":
        if verdict not in {"PASS", "READY_FOR_REVIEW", "DONE"}:
            errors.append(f"INVALID_IMPLEMENT_VERDICT: got {verdict!r}")
    elif delivery_type == "review":
        if verdict not in {"APPROVE", "REJECT"}:
            errors.append(f"INVALID_REVIEW_VERDICT: expected APPROVE or REJECT, got {verdict!r}")
        if not has_req_field or raw_req_passed is None:
            errors.append(
                "MISSING_REQUIRED_OBLIGATIONS_PASSED: review delivery requires explicit boolean 'required_obligations_passed' (true or false)"
            )
        findings = payload.get("findings")
        if findings is not None and not isinstance(findings, list):
            errors.append("INVALID_FINDINGS: findings must be a list.")
    elif delivery_type == "blocked":
        if verdict not in {"BLOCKED"}:
            errors.append(f"INVALID_BLOCKED_VERDICT: expected BLOCKED, got {verdict!r}")
        block_kind = str(payload.get("block_kind") or "engineering").strip().lower()
        if block_kind not in {"engineering", "environment"}:
            errors.append(f"INVALID_BLOCK_KIND: expected engineering or environment, got {block_kind!r}")
    elif delivery_type == "accept":
        if verdict not in {"PASS", "APPROVE", "REJECT", "BLOCKED"}:
            errors.append(f"INVALID_ACCEPT_VERDICT: got {verdict!r}")
        if verdict in {"PASS", "APPROVE"} and not evidence_refs:
            errors.append("MISSING_ACCEPT_EVIDENCE: accept PASS/APPROVE requires non-empty evidence_refs (self-reported PASS forbidden).")

    isolation_mode = str(payload.get("isolation_mode") or "").strip().lower()
    worker_session_id = str(payload.get("worker_session_id") or "").strip()
    if isolation_mode and isolation_mode not in VALID_ISOLATION_MODES:
        errors.append(
            f"INVALID_ISOLATION_MODE: expected one of {list(VALID_ISOLATION_MODES)}, got {isolation_mode!r}"
        )
    if require_independent_session:
        if isolation_mode == "same_session":
            errors.append(
                "SAME_SESSION_EVALUATION_FORBIDDEN: Evaluation boundary (REVIEW/T001/T998/T999) "
                "cannot be settled with isolation_mode='same_session'."
            )
        if driver_session_id and worker_session_id and worker_session_id == driver_session_id:
            errors.append(
                "DRIVER_SESSION_COLLISION: worker_session_id matches driver_session_id; "
                "evaluation boundary requires a fresh independent session."
            )
        if strict_isolation_attestation:
            if isolation_mode not in INDEPENDENT_ISOLATION_MODES:
                errors.append(
                    "FRESH_INDEPENDENT_SESSION_REQUIRED: host_driver evaluation boundary requires "
                    f"isolation_mode in {sorted(INDEPENDENT_ISOLATION_MODES)} (got {isolation_mode!r})."
                )
            if not worker_session_id:
                errors.append(
                    "MISSING_WORKER_SESSION_ID: host_driver evaluation boundary requires a non-empty "
                    "'worker_session_id' from the independent SubAgent/session."
                )

    raw_plan_updates = payload.get("plan_updates")
    norm_plan_updates: dict[str, Any] | None = None
    if raw_plan_updates is not None:
        if not isinstance(raw_plan_updates, dict):
            errors.append("INVALID_PLAN_UPDATES: plan_updates must be a JSON object.")
        else:
            append_tasks = raw_plan_updates.get("append_tasks") or []
            update_tasks = raw_plan_updates.get("update_tasks") or []
            if not isinstance(append_tasks, list):
                errors.append("INVALID_PLAN_UPDATES: plan_updates.append_tasks must be a list.")
                append_tasks = []
            if not isinstance(update_tasks, list):
                errors.append("INVALID_PLAN_UPDATES: plan_updates.update_tasks must be a list.")
                update_tasks = []
            for idx, item in enumerate(append_tasks):
                if not isinstance(item, dict):
                    errors.append(f"INVALID_PLAN_UPDATES: append_tasks[{idx}] must be an object.")
                    continue
                for req_key in ("id", "title", "write_scope", "verify_cmd", "depends_on"):
                    if req_key not in item:
                        errors.append(f"INVALID_PLAN_UPDATES: append_tasks[{idx}] missing required field {req_key!r}.")
            for idx, item in enumerate(update_tasks):
                if not isinstance(item, dict) or not str(item.get("id") or "").strip():
                    errors.append(f"INVALID_PLAN_UPDATES: update_tasks[{idx}] must be an object with non-empty 'id'.")
            norm_plan_updates = {
                "append_tasks": append_tasks,
                "update_tasks": update_tasks,
                "reason": str(raw_plan_updates.get("reason") or "").strip(),
            }

    norm_findings = list(payload.get("findings") or []) if isinstance(payload.get("findings"), list) else []
    review_grading: dict[str, Any] | None = None
    effective_verdict = verdict
    blocking = False
    if delivery_type == "review" and not errors:
        try:
            review_grading = evaluate_review_findings(
                norm_findings,
                required_obligations_passed=(req_passed_bool is True) and (verdict == "APPROVE"),
            )
            blocking = bool(review_grading["blocking"])
            effective_verdict = "REJECT" if blocking else "APPROVE"
        except ValueError as exc:
            errors.append(f"INVALID_FINDINGS: {exc}")

    normalized = {
        "delivery_type": delivery_type,
        "task_id": task_id,
        "owner": owner,
        "epoch": epoch,
        "base_sha": base_sha or expected_base_sha,
        "verdict": verdict,
        "effective_verdict": effective_verdict,
        "blocking": blocking,
        "review_grading": review_grading,
        "summary": summary,
        "evidence_refs": evidence_refs,
        "handoff_notes": str(payload.get("handoff_notes") or "").strip(),
        "findings": norm_findings,
        "required_obligations_passed": (req_passed_bool is True) if req_passed_bool is not None else False,
        "block_kind": str(payload.get("block_kind") or "engineering").strip().lower(),
        "recovery_condition": str(payload.get("recovery_condition") or "").strip(),
        "release_obligations": payload.get("release_obligations") if isinstance(payload.get("release_obligations"), dict) else None,
        "isolation_mode": isolation_mode,
        "worker_session_id": worker_session_id,
        "plan_updates": norm_plan_updates,
        "published_artifacts": [
            {
                "artifact_id": str(a.get("artifact_id") or "").strip(),
                "artifact_path": str(a.get("artifact_path") or "").strip(),
                "summary": str(a.get("summary") or "").strip(),
            }
            for a in (payload.get("published_artifacts") or [])
            if isinstance(a, dict) and str(a.get("artifact_id") or "").strip() and str(a.get("artifact_path") or "").strip()
        ] if isinstance(payload.get("published_artifacts"), list) else [],
    }
    return (len(errors) == 0), errors, normalized
