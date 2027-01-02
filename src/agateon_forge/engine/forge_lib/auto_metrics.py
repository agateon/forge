"""Observable proxies, engineering cost, metrics, failure classification,
writeback intent persistence, remote authoritative state recovery, and worker delivery validation.

Split from forge_lib.auto_exec (Goal V513-C1) for modularity.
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

if __package__:
    from . import coordination
else:
    import importlib.util as _importlib_util
    from pathlib import Path as _Path

    def _load_sibling(_name: str):
        _p = _Path(__file__).resolve().with_name(f'{_name}.py')
        _spec = _importlib_util.spec_from_file_location(f'forge_lib_{_name}', _p)
        if _spec is None or _spec.loader is None:
            raise ImportError(f'Unable to load {_name} from {_p}')
        _mod = _importlib_util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod

    coordination = _load_sibling('coordination')

_AUTO_EXEC: Any = None


def bind_auto_exec(mod: Any) -> None:
    global _AUTO_EXEC
    _AUTO_EXEC = mod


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
    min_bytes, min_map = _static_authority_bytes(repo_root, _AUTO_EXEC.MINIMAL_AUTHORITY_FILES)
    exp_bytes, exp_map = _static_authority_bytes(repo_root, _AUTO_EXEC.EXPANDED_AUTHORITY_FILES)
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
        if (
            (e.get("manual_touch") is True and str(e.get("action") or "").strip() != "plan_update")
            or str(e.get("action") or "").strip()
            in {"manual_intervention", "human_intervention", "manual_recovery", "authorization", "approval"}
            or str(e.get("intervention_category") or "").strip().lower()
            in {
                "authorization",
                "approval",
                "manual_recovery",
                "recovery",
                "guidance",
                "manual_guidance",
                "manual_edit",
            }
        )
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

    driver_report = _AUTO_EXEC.measure_driver_log(driver_log)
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
        branch = _AUTO_EXEC._git_current_branch(repo_root)
        remote = _AUTO_EXEC._git_cmd(repo_root, "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}")
        if (
            not branch or _AUTO_EXEC._git_head_sha(repo_root) != expected_head
            or remote.returncode or remote.stdout.split()[:1] != [expected_head]
        ):
            err = "WRITEBACK_INTENT_CAS_FAILED: live authority changed before persisting writeback."
            return {
                "ok": False, "error": err,
                "failure_classification": classify_failure(err, exit_code=1, context="writeback_intent_push"),
            }

    add_proc = _AUTO_EXEC._git_cmd(repo_root, "add", project_state_rel)
    if add_proc.returncode != 0:
        err = (add_proc.stderr or add_proc.stdout or f"git add {project_state_rel} failed").strip()
        return {
            "ok": False,
            "git_repo": True,
            "intent_persisted_in_git": False,
            "intent_commit_sha": _AUTO_EXEC._git_head_sha(repo_root),
            "intent_pushed_remote": False,
            "error": f"WRITEBACK_INTENT_GIT_ADD_FAILED: {err}",
            "failure_classification": classify_failure(err, exit_code=add_proc.returncode, context="writeback_intent_add"),
        }

    diff_proc = _AUTO_EXEC._git_cmd(repo_root, "diff", "--cached", "--quiet", "--", project_state_rel)
    if diff_proc.returncode == 1:
        commit_proc = _AUTO_EXEC._git_cmd(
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
                "intent_commit_sha": _AUTO_EXEC._git_head_sha(repo_root),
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
            "intent_commit_sha": _AUTO_EXEC._git_head_sha(repo_root),
            "intent_pushed_remote": False,
            "error": f"WRITEBACK_INTENT_GIT_DIFF_FAILED: {err}",
            "failure_classification": classify_failure(err, exit_code=diff_proc.returncode, context="writeback_intent_diff"),
        }

    commit_sha = _AUTO_EXEC._git_head_sha(repo_root)
    if _AUTO_EXEC._git_has_origin(repo_root):
        branch = _AUTO_EXEC._git_current_branch(repo_root)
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
        push_proc = _AUTO_EXEC._git_cmd(repo_root, "push", "origin", branch)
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
    up = _AUTO_EXEC._git_cmd(repo_root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if up.returncode == 0 and up.stdout.strip():
        cand = up.stdout.strip()
        if _AUTO_EXEC._git_cmd(repo_root, "rev-parse", "--verify", cand).returncode == 0:
            return cand
    branch = _AUTO_EXEC._git_current_branch(repo_root)
    if branch:
        cand = f"origin/{branch}"
        if _AUTO_EXEC._git_cmd(repo_root, "rev-parse", "--verify", cand).returncode == 0:
            return cand
    if _AUTO_EXEC._git_cmd(repo_root, "rev-parse", "--verify", "FETCH_HEAD").returncode == 0:
        return "FETCH_HEAD"
    return ""

def _read_json_from_git_ref(repo_root: Path, ref: str, rel_path: str) -> dict[str, Any]:
    proc = _AUTO_EXEC._git_cmd(repo_root, "show", f"{ref}:{rel_path}")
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
    has_origin = _AUTO_EXEC._git_has_origin(repo_root)
    remote_fetched = False
    remote_ref = ""
    remote_lock: dict[str, Any] = {}
    remote_pstate: dict[str, Any] = {}

    if has_origin:
        fetch_proc = _AUTO_EXEC._git_cmd(repo_root, "fetch", "origin")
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
    if delivery_type == "accept" or str(task_id or "").strip().upper() == "T999":
        tpl_out["release_obligations"] = {}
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
            review_grading = _AUTO_EXEC.evaluate_review_findings(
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
