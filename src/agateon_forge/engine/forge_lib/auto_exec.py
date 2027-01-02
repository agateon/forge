"""Deterministic AUTO execution classification, runner, and progress verification.

Implements Forge v0.4.0 §4 & §5.3 deterministic-first execution (F4-C2):
- Classifies unified project decisions into `execution_mode`: AUTO | AGENT | STOP.
- Executes deterministic program-only actions (`run_auto`) without invoking an LLM
  (pre-claim dirty lock recovery, idempotent writeback retry, completed-goal archive,
  and deterministic invariant preflight checks).
- Snapshots and compares authoritative repository/protocol state (`snapshot_state`,
  `compare_snapshots`) so worker `exit 0` with zero observable progress is flagged
  as `NO_PROGRESS_EXIT_ZERO` rather than success.

Metrics, cost, failure classification, recovery, and worker delivery validation
live in forge_lib.auto_metrics and are re-exported here for backward compatibility.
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
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

try:
    from . import coordination
except ImportError:  # pragma: no cover
    _coord_spec = importlib.util.spec_from_file_location(
        "forge_lib_coordination",
        Path(__file__).resolve().with_name("coordination.py"),
    )
    if _coord_spec is None or _coord_spec.loader is None:
        raise
    coordination = importlib.util.module_from_spec(_coord_spec)
    _coord_spec.loader.exec_module(coordination)

try:
    from . import verify_signals
except ImportError:  # pragma: no cover
    _vs_spec = importlib.util.spec_from_file_location(
        "forge_lib_verify_signals",
        Path(__file__).resolve().with_name("verify_signals.py"),
    )
    if _vs_spec is None or _vs_spec.loader is None:
        raise
    verify_signals = importlib.util.module_from_spec(_vs_spec)
    _vs_spec.loader.exec_module(verify_signals)

try:
    from . import auto_metrics
except ImportError:  # pragma: no cover
    _am_spec = importlib.util.spec_from_file_location(
        "forge_lib_auto_metrics",
        Path(__file__).resolve().with_name("auto_metrics.py"),
    )
    if _am_spec is None or _am_spec.loader is None:
        raise
    auto_metrics = importlib.util.module_from_spec(_am_spec)
    _am_spec.loader.exec_module(auto_metrics)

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

DETERMINISTIC_RELEASE_MODES = {
    "integrate-bare": "integrate_bare",
    "integrate_bare": "integrate_bare",
    "integrate-gitea": "integrate_gitea",
    "integrate_gitea": "integrate_gitea",
    "complete-release": "complete_release",
    "complete_release": "complete_release",
}

def classify_execution_mode(
    project_decision: dict[str, Any],
    *,
    pre_claim_anomaly: dict[str, Any] | None = None,
    lock_status: str = "",
    release_config: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Classify a project decision into (execution_mode, auto_actions)."""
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

    if project_action == "RELEASE_OR_RECOVER":
        rel_cfg = release_config if isinstance(release_config, dict) else project_decision.get("release_config")
        raw_mode = str((rel_cfg or {}).get("mode") or project_decision.get("deterministic_release") or "").strip().lower()
        mapped = DETERMINISTIC_RELEASE_MODES.get(raw_mode)
        if mapped:
            actions = [mapped] if mapped == "complete_release" else [mapped, "complete_release"]
            return "AUTO", actions
        return "AGENT", ["check"]

    if project_action in AGENT_PROJECT_ACTIONS:
        return "AGENT", ["check"]

    return "STOP", []

def _git_cmd(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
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

def resolve_rollover_pre_archive_steps(
    repo_root: Path,
    goal_id: str,
    *,
    parse_tasks_fn: Callable[[str], dict[str, Any]],
    load_project_state_fn: Callable[[Path], dict[str, Any]],
    lock_status: str = "",
) -> dict[str, Any]:
    """Validate deterministic ROLLOVER pre-archive preconditions before archiving."""
    errors: list[str] = []
    goal_rel = coordination.resolve_active_goal_rel(repo_root) if coordination.is_unified_state(repo_root) else ".agents/current"
    tasks_path = repo_root / goal_rel / "TASKS.yaml"
    if not tasks_path.is_file():
        errors.append(f"Missing {goal_rel}/TASKS.yaml before rollover archive.")
    else:
        parsed = parse_tasks_fn(tasks_path.read_text(encoding="utf-8"))
        open_tasks = [
            str(t.get("id") or "")
            for t in (parsed.get("tasks") or [])
            if isinstance(t, dict) and str(t.get("status") or "").strip() not in {"DONE", "DEFERRED"}
        ]
        if open_tasks:
            errors.append(f"Non-terminal tasks block rollover archive: {', '.join(open_tasks)}")
    if lock_status == "locked":
        errors.append("Active lease blocks rollover archive.")
    pstate = load_project_state_fn(repo_root)
    pending_wbs = [
        str(wb.get("id") or "")
        for wb in (pstate.get("pending_writebacks") or [])
        if isinstance(wb, dict) and wb.get("status") in {"pending", "failed"}
    ]
    return {"ok": not errors, "goal_id": goal_id, "goal_rel": goal_rel, "pending_writebacks": pending_wbs, "errors": errors}

def _load_release_auto_config(repo_root: Path) -> dict[str, Any] | None:
    cfg_path = repo_root / ".agents/config.json"
    if not cfg_path.is_file():
        return None
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rel_cfg = raw.get("release_auto") if isinstance(raw, dict) else None
    return rel_cfg if isinstance(rel_cfg, dict) and rel_cfg else None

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
    cmd_integrate_bare_fn: Callable[..., int] | None = None,
    cmd_integrate_gitea_fn: Callable[..., int] | None = None,
    cmd_complete_release_fn: Callable[..., int] | None = None,
    release_config: dict[str, Any] | None = None,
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
    eff_release_cfg = release_config if isinstance(release_config, dict) else _load_release_auto_config(repo_root)
    execution_mode, auto_actions = classify_execution_mode(
        decision,
        pre_claim_anomaly=anomaly,
        lock_status=before["lock_status"],
        release_config=eff_release_cfg,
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
            pre_arch = resolve_rollover_pre_archive_steps(
                repo_root,
                before["goal_id"],
                parse_tasks_fn=parse_tasks_fn,
                load_project_state_fn=load_project_state_fn,
                lock_status=before["lock_status"],
            )
            details["pre_archive"] = pre_arch
            if apply and not pre_arch["ok"]:
                rc = 1
                reason = f"ROLLOVER pre-archive failed: {'; '.join(pre_arch['errors'])}"
            elif apply:
                rc, out = _call_quiet(cmd_archive_fn, repo_root, dry_run=False)
                executed = True
                details["output"] = out
                reason = "Archived completed Goal deterministically." if rc == 0 else out
            else:
                rc, out = _call_quiet(cmd_archive_fn, repo_root, dry_run=True)
                details["output"] = out
                reason = "DRY_RUN: archive preconditions validated." if rc == 0 else out
        elif action_name in {"integrate_bare", "integrate_gitea", "complete_release"}:
            try:
                from . import release_ops as _rel_ops
            except ImportError:  # pragma: no cover
                _r_spec = importlib.util.spec_from_file_location("forge_lib_release_ops", Path(__file__).resolve().with_name("release_ops.py"))
                _rel_ops = importlib.util.module_from_spec(_r_spec)  # type: ignore[arg-type]
                _r_spec.loader.exec_module(_rel_ops)  # type: ignore[union-attr]
            rel_cfg = eff_release_cfg if isinstance(eff_release_cfg, dict) else (decision.get("release_config") or {})
            rel_mode = str(rel_cfg.get("mode") or action_name).strip().lower()
            rc, rel_res = _rel_ops.run_deterministic_release_closure(
                repo_root, mode=rel_mode, release_config=rel_cfg, goal_id=before["goal_id"] or None,
                apply=bool(apply), integrate_bare_fn=cmd_integrate_bare_fn,
                integrate_gitea_fn=cmd_integrate_gitea_fn, complete_release_fn=cmd_complete_release_fn,
            )
            executed = bool(apply)
            details["release_closure"] = rel_res
            reason = f"Deterministic release closure ({rel_mode}) completed." if (apply and rc == 0) else (f"DRY_RUN: release closure ({rel_mode}) planned." if (not apply and rc == 0) else str(rel_res.get("error") or "release closure failed"))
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
        if action_name in {"integrate_bare", "integrate_gitea", "complete_release"}:
            state_advanced = bool(apply) and rc == 0 and bool((details.get("release_closure") or {}).get("ok"))
            if state_advanced and "release_closure" not in changes:
                changes.append("release_closure")
        else:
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
    repo_root: Path | None = None,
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

    _proto_cmd = verify_signals.config_policy.resolve_runtime_command(Path(repo_root) if repo_root is not None else Path.cwd(), "proto")
    _add_gate(verify_cmd)
    _add_gate(f"{_proto_cmd} check")
    if task_id and str(task_id).strip():
        _add_gate(
            f"{_proto_cmd} verify-diff --base-ref auto --task-id {task_id} --strict-scope"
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

def _excluded_product_prefixes(repo_root: Path) -> tuple[str, ...]:
    """Return normalized top-level/relative directory prefixes excluded from product tree digests."""
    prefixes: list[str] = [".agents", ".tmp"]
    cfg_path = repo_root / ".agents" / "config.json"
    if cfg_path.is_file():
        try:
            raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw_cfg, dict):
                paths_cfg = raw_cfg.get("paths")
                custom = (
                    (paths_cfg.get("local_tmp_dir") if isinstance(paths_cfg, dict) else None)
                    or raw_cfg.get("local_tmp_dir")
                )
                if isinstance(custom, str):
                    raw_custom = custom.strip().replace("\\", "/")
                    if raw_custom and not raw_custom.startswith("/") and not re.match(r"^[A-Za-z]:", raw_custom):
                        norm = re.sub(r"^(?:\./)+", "", raw_custom).rstrip("/")
                        parts = [seg for seg in norm.split("/") if seg]
                        if (
                            norm
                            and norm not in {".", ".git"}
                            and ".." not in parts
                            and parts[0] != ".git"
                            and norm not in prefixes
                        ):
                            prefixes.append(norm)
        except (OSError, ValueError):
            pass
    return tuple(prefixes)


def _is_excluded_product_path(rel: str, prefixes: tuple[str, ...]) -> bool:
    norm = re.sub(r"^(?:\./)+", "", rel.replace("\\", "/"))
    for prefix in prefixes:
        if norm == prefix or norm.startswith(prefix + "/"):
            return True
    return False


def compute_product_tree_digest(repo_root: Path, ref: str | None = None) -> str:
    """Compute a deterministic SHA-256 digest over all non-.agents/ product files.

    When `ref` is None or 'WORKTREE', hashes tracked + untracked non-.agents/ files on disk.
    When `ref` is a Git commit/ref, hashes non-.agents/ blobs from `git ls-tree -r -z <ref>`
    and `git cat-file --batch` using the exact same canonical format so a clean commit's ref
    digest is 100% identical to the working-tree digest.
    """
    _bin_ext = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".tar", ".whl", ".pyc", ".so", ".dll", ".exe"}
    _norm_lf = lambda data, p: data if (Path(p).suffix.lower() in _bin_ext or b"\x00" in data) else data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    excluded_prefixes = _excluded_product_prefixes(repo_root)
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
            if _is_excluded_product_path(rel, (".agents",)):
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
                    norm = _norm_lf(content, rel)
                    hasher.update(b"F\0" + rel.encode("utf-8") + b"\0" + str(len(norm)).encode("ascii") + b"\0" + norm + b"\0")
        return hasher.hexdigest()

    rel_paths: set[str] = set()
    if (repo_root / ".git").exists():
        for git_args, active_excludes in (
            (("ls-files", "-z"), (".agents",)),
            (("ls-files", "--others", "--exclude-standard", "-z"), excluded_prefixes),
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
                    if _is_excluded_product_path(rel, active_excludes):
                        continue
                    rel_paths.add(rel)
    else:
        for dirpath, dirnames, filenames in os.walk(repo_root):
            dirnames[:] = sorted(d for d in dirnames if d not in {".git", ".agents", ".tmp"} and not _is_excluded_product_path((Path(dirpath) / d).relative_to(repo_root).as_posix(), excluded_prefixes))
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                rel = full.relative_to(repo_root).as_posix()
                if _is_excluded_product_path(rel, excluded_prefixes):
                    continue
                rel_paths.add(rel)

    for rel in sorted(rel_paths):
        fp = repo_root / rel
        if fp.is_symlink():
            hasher.update(b"L\0" + rel.encode("utf-8") + b"\0" + os.readlink(fp).encode("utf-8") + b"\0")
        elif fp.is_file():
            norm = _norm_lf(fp.read_bytes(), fp)
            hasher.update(b"F\0" + rel.encode("utf-8") + b"\0" + str(len(norm)).encode("ascii") + b"\0" + norm + b"\0")
        else:
            hasher.update(b"D\0" + rel.encode("utf-8") + b"\0")
    return hasher.hexdigest()


_VERIFY_ENV_VOLATILE_KEYS = verify_signals._VERIFY_ENV_VOLATILE_KEYS
compute_verify_env_fingerprint = verify_signals.compute_verify_env_fingerprint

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
    """Return True only for T999's exact single-command `proto.py check --require-release`, `forge proto check --require-release`, or `python3 -m agateon_forge proto check --require-release`."""
    raw = str(verify_cmd or "").strip()
    if str(task_id or "").strip() != "T999" or not raw or raw.endswith((";", "&", "|")) or any(m in raw for m in ("$(", "`", "<(", ">(")):
        return False
    segs = _split_all_shell_segments(raw)
    try:
        toks = shlex.split(segs[0], comments=True) if len(segs) == 1 else []
    except ValueError:
        return False
    if not toks: return False
    tok0, j = toks[0], 1
    if tok0 in {"python", "python3", "python.exe", "python3.exe"}:
        if j + 2 < len(toks) and toks[j:j + 3] == ["-m", "agateon_forge", "proto"]: j += 2
        elif j >= len(toks) or toks[j].replace("\\", "/") not in {".agents/scripts/proto.py", "runtime/scripts/proto.py"}: return False
    elif tok0 in {"forge", "forge.exe"}:
        while j < len(toks) and toks[j].startswith("-"):
            if toks[j] == "--repo-root" and j + 1 < len(toks) and not toks[j + 1].startswith("-"): j += 2
            elif toks[j].startswith("--repo-root=") and not toks[j].split("=", 1)[1].startswith("-"): j += 1
            else: return False
        if j >= len(toks) or toks[j] != "proto": return False
    else: return False
    j += 1
    while j < len(toks) and toks[j].startswith("-"):
        if toks[j] in _PROTO_VALUE_FLAGS and j + 1 < len(toks) and not toks[j + 1].startswith("-"): j += 2
        elif any(toks[j].startswith(f"{pf}=") and not toks[j].split("=", 1)[1].startswith("-") for pf in _PROTO_VALUE_FLAGS): j += 1
        else: return False
    if j >= len(toks) or toks[j] != "check": return False
    rest = toks[j + 1 :]
    return "--require-release" in rest and all(t in {"--require-release", "--allow-pending-release-task", "--strict-lock", "--strict-soft-caps", "--json"} for t in rest)

_SHELL_NOOP_COMMANDS = frozenset({"true", ":", "cd", "echo", "cat"})

_SHELL_WRAPPER_BINS = frozenset({"sh", "bash", "dash", "zsh"})

_PYTHON_VALUE_FLAGS = frozenset({"-W", "-X", "-Q"})

_PROTO_VALUE_FLAGS = frozenset({"--repo-root", "--goal-id"})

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
    """Return True only when non-hygiene `covering_cmd` and `target_cmd` are verbatim identical after edge trimming."""
    cov = str(covering_cmd or "").strip()
    tgt = str(target_cmd or "").strip()
    if not cov or not tgt or is_hygiene_or_meta_verify_cmd(cov):
        return False
    return cov == tgt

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

    goal_rel = f".agents/goals/{str(goal_id).strip()}" if (str(goal_id or "").strip() and coordination.is_unified_state(repo_root)) else coordination.resolve_active_goal_rel(repo_root)
    rel_receipt = f"{goal_rel}/evidence/verify-{tid}.json"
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
                f"(run `{verify_signals.config_policy.resolve_runtime_command(repo_root, 'proto')} run-verify --task-id {tid}`)"
            ]
        raw_text = show_proc.stdout.decode("utf-8", errors="replace")
    else:
        receipt_path = repo_root / rel_receipt
        if receipt_path.is_symlink() or not receipt_path.is_file():
            return [
                f"verify-proof: missing execution receipt {rel_receipt} "
                f"(run `{verify_signals.config_policy.resolve_runtime_command(repo_root, 'proto')} run-verify --task-id {tid}`)"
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
                    f"re-run `{verify_signals.config_policy.resolve_runtime_command(repo_root, 'proto')} run-verify --task-id {tid}`)"
                )
    errors.extend(verify_signals.validate_receipt_signals(repo_root, receipt, tid, ref=ref, base_ref=require_head_descendant_of, goal_rel=goal_rel))
    errors.extend(verify_signals.validate_receipt_binding_legacy(repo_root, receipt, task_id=tid, task_obj=task_obj, goal_id=str(goal_id or ""), verify_cmd=expected_cmd, ref=ref, check_digest=check_digest, allow_descendant_candidate=bool(require_head_descendant_of)))
    return errors

# Re-exports from forge_lib.auto_metrics (backward compatibility)
_static_authority_bytes = auto_metrics._static_authority_bytes
compute_observable_proxies = auto_metrics.compute_observable_proxies
compute_engineering_cost = auto_metrics.compute_engineering_cost
compute_metrics = auto_metrics.compute_metrics
VALID_FAILURE_CLASSES = auto_metrics.VALID_FAILURE_CLASSES
classify_failure = auto_metrics.classify_failure
_parse_iso_utc = auto_metrics._parse_iso_utc
persist_writeback_intent_to_git = auto_metrics.persist_writeback_intent_to_git
_resolve_authoritative_remote_ref = auto_metrics._resolve_authoritative_remote_ref
_read_json_from_git_ref = auto_metrics._read_json_from_git_ref
fetch_remote_authoritative_state = auto_metrics.fetch_remote_authoritative_state
build_recovery_context = auto_metrics.build_recovery_context
AUTHORITATIVE_STATE_FILES = auto_metrics.AUTHORITATIVE_STATE_FILES
VALID_DELIVERY_TYPES = auto_metrics.VALID_DELIVERY_TYPES
VALID_ISOLATION_MODES = auto_metrics.VALID_ISOLATION_MODES
INDEPENDENT_ISOLATION_MODES = auto_metrics.INDEPENDENT_ISOLATION_MODES
SYNTHETIC_OWNER_SUFFIX_RE = auto_metrics.SYNTHETIC_OWNER_SUFFIX_RE
canonical_base_owner = auto_metrics.canonical_base_owner
is_same_logical_owner = auto_metrics.is_same_logical_owner
build_worker_result_template = auto_metrics.build_worker_result_template
validate_worker_delivery = auto_metrics.validate_worker_delivery
class _AutoExecProxy:
    def __init__(self, ns: dict[str, Any]) -> None:
        self._ns = ns
    def __getattr__(self, name: str) -> Any:
        return self._ns[name]
auto_metrics.bind_auto_exec(sys.modules.get(__name__) or _AutoExecProxy(globals()))
