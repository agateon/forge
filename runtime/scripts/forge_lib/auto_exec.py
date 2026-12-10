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
) -> dict[str, Any]:
    """Capture a compact deterministic snapshot of authoritative Git + protocol state."""
    head_sha = _git_head_sha(repo_root)
    remote_head_sha = _git_remote_head_sha(repo_root)
    working_tree_dirty = _git_working_tree_dirty(repo_root)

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
    tasks_done_or_review = sum(1 for st in task_statuses.values() if st in {"DONE", "IN_REVIEW"})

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
    completed_writebacks_count = sum(1 for st in writeback_statuses.values() if st == "completed")

    archive_dir = repo_root / ".agents/archive"
    archived_goals_count = (
        sum(1 for p in archive_dir.iterdir() if p.is_dir()) if archive_dir.is_dir() else 0
    )

    return {
        "head_sha": head_sha,
        "remote_head_sha": remote_head_sha,
        "working_tree_dirty": working_tree_dirty,
        "fencing_token": fencing_token,
        "lock_status": lock_status,
        "lock_owner": lock_owner,
        "task_statuses": task_statuses,
        "tasks_done_or_review": tasks_done_or_review,
        "progress_count": progress_count,
        "writeback_count": writeback_count,
        "completed_writebacks_count": completed_writebacks_count,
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


def compare_snapshots(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    require_remote: bool = False,
) -> dict[str, Any]:
    """Compare before/after state snapshots and flag zero-progress transitions.

    Rejects local-only uncommitted edits, local PROGRESS.jsonl appends, or bare
    lock claims without authoritative committed/pushed state advancement.
    """
    if before.get("_sha_only"):
        b_sha = str(before.get("head_sha", ""))
        a_sha = str(after.get("head_sha", ""))
        changed = ["head_sha"] if (b_sha != a_sha) else []
    else:
        changed = []
        head_changed = str(before.get("head_sha", "")) != str(after.get("head_sha", ""))
        remote_before = str(before.get("remote_head_sha", ""))
        remote_after = str(after.get("remote_head_sha", ""))
        remote_changed = bool(remote_after) and (remote_before != remote_after)

        if require_remote:
            if head_changed and remote_changed:
                changed.extend(["head_sha", "remote_head_sha"])
        else:
            if head_changed:
                changed.append("head_sha")
            if remote_changed:
                changed.append("remote_head_sha")

            # Allow authoritative completed transitions when committed (head_changed) or working tree is clean
            if head_changed or not after.get("working_tree_dirty", False):
                for fld in ("archived_goals_count", "completed_writebacks_count", "tasks_done_or_review"):
                    if int(after.get(fld, 0) or 0) > int(before.get(fld, 0) or 0):
                        changed.append(fld)
                if (
                    after.get("writeback_statuses") != before.get("writeback_statuses")
                    and int(after.get("completed_writebacks_count", 0) or 0)
                    > int(before.get("completed_writebacks_count", 0) or 0)
                ):
                    changed.append("writeback_statuses")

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


def _seal_auto_commit_and_push(
    repo_root: Path,
    *,
    action_name: str,
    owner: str,
    push: bool,
) -> dict[str, Any]:
    """Commit authoritative AUTO state changes and optionally push non-force with CAS check."""
    import tempfile

    stage_candidates = [
        ".agents/current",
        ".agents/archive",
        ".agents/project-state.json",
        ".agents/lock.json",
    ]
    existing_paths = [p for p in stage_candidates if (repo_root / p).exists()]
    committed = False
    commit_sha = ""
    pushed = False
    cas_conflict = False
    error = ""

    if existing_paths:
        _git_cmd(repo_root, "add", "--", *existing_paths)
        diff_chk = _git_cmd(repo_root, "diff", "--cached", "--quiet")
        if diff_chk.returncode == 1:
            msg = f"chore(auto): {action_name} by {owner}\n"
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as tf:
                tf.write(msg)
                msg_path = Path(tf.name)
            try:
                c_res = _git_cmd(repo_root, "commit", "-F", str(msg_path))
                if c_res.returncode != 0:
                    return {
                        "committed": False,
                        "commit_sha": "",
                        "pushed": False,
                        "cas_conflict": False,
                        "error": (c_res.stderr or c_res.stdout).strip(),
                    }
                committed = True
                commit_sha = _git_head_sha(repo_root)
            finally:
                msg_path.unlink(missing_ok=True)

    if push and _git_has_origin(repo_root):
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
        pre_cas_ok = True
        if apply and push and action_name in {"execute_writeback", "archive"} and _git_has_origin(repo_root):
            branch = _git_current_branch(repo_root)
            if branch:
                _git_cmd(repo_root, "fetch", "origin", branch)
                rem = _git_cmd(repo_root, "rev-parse", f"origin/{branch}")
                if rem.returncode == 0 and rem.stdout.strip():
                    anc = _git_cmd(repo_root, "merge-base", "--is-ancestor", rem.stdout.strip(), "HEAD")
                    if anc.returncode != 0:
                        pre_cas_ok = False
                        rc = 1
                        details["cas_conflict"] = True
                        details["pre_cas_conflict"] = True
                        reason = f"Remote origin/{branch} diverged before AUTO execution; pull/reconcile first."
        if not pre_cas_ok:
            pass
        elif action_name == "recover_preclaim":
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
            )
            details["seal"] = seal
            if seal["cas_conflict"] or seal["error"]:
                rc = 1
                cas_conflict = bool(seal["cas_conflict"])
                if cas_conflict:
                    details["cas_conflict"] = True
                reason = seal["error"] or "AUTO commit/push failed."

    after = snapshot_state(
        repo_root,
        parse_tasks_fn=parse_tasks_fn,
        progress_entries_fn=progress_entries_fn,
        load_project_state_fn=load_project_state_fn,
    )
    progress = compare_snapshots(before, after, require_remote=bool(push and _git_has_origin(repo_root)))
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
        "before_snapshot": before,
        "after_snapshot": after,
        "details": details,
        "reason": reason,
    }
    return rc, payload


VALID_REVIEW_SEVERITIES = ("P0", "P1", "P2", "P3")


def evaluate_review_findings(
    findings: list[dict[str, Any]] | None = None,
    *,
    required_obligations_passed: bool = True,
) -> dict[str, Any]:
    """Evaluate structured P0-P3 review findings with §6.1 semantic blocking enforcement.

    - P0: safety / data-integrity / authoritative control blocker (always blocks)
    - P1: product obligation / functional / contract blocker (always blocks)
    - P2: non-blocking quality / maintainability improvement
    - P3: minor / stylistic preference
    - §6.1 rule: If `required_obligations_passed` is False, the verdict MUST block
      (`verdict="REJECT"`, `blocking=True`) regardless of whether findings are P2/P3 or empty.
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

    has_p0_or_p1 = (severity_counts["P0"] > 0) or (severity_counts["P1"] > 0)
    req_ok = bool(required_obligations_passed)
    blocking = has_p0_or_p1 or (not req_ok)
    override_reason = ""
    if not req_ok and not has_p0_or_p1:
        override_reason = "REQUIRED_OBLIGATION_FAILED"

    return {
        "verdict": "REJECT" if blocking else "PASS",
        "blocking": blocking,
        "required_obligations_passed": req_ok,
        "override_reason": override_reason,
        "severity_counts": severity_counts,
        "findings": normalized,
    }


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
    ts: str = "",
) -> dict[str, Any]:
    """Evaluate P0-P3 findings and append a structured review entry to PROGRESS.jsonl."""
    from datetime import UTC, datetime

    grading = evaluate_review_findings(
        findings,
        required_obligations_passed=required_obligations_passed,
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
    progress_path = repo_root / ".agents/current/PROGRESS.jsonl"
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    existing = progress_path.read_text(encoding="utf-8") if progress_path.is_file() else ""
    prefix = "" if (not existing or existing.endswith("\n")) else "\n"
    with progress_path.open("a", encoding="utf-8") as fh:
        fh.write(prefix + json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def compute_metrics(
    repo_root: Path,
    *,
    progress_file: Path | None = None,
    parse_tasks_fn: Callable[[str], dict[str, Any]],
    progress_entries_fn: Callable[[str], list[dict[str, Any]]],
    load_project_state_fn: Callable[[Path], dict[str, Any]],
) -> dict[str, Any]:
    """Compute frozen §6.2 objective effectiveness metrics from PROGRESS.jsonl, TASKS.yaml, and project-state.json."""
    prog_path = progress_file if progress_file is not None else (repo_root / ".agents/current/PROGRESS.jsonl")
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

    tasks_path = repo_root / ".agents/current/TASKS.yaml"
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

    return {
        "total_turns": total_turns,
        "auto_turns": auto_turns,
        "agent_turns": agent_turns,
        "auto_ratio": auto_ratio,
        "idle_wakes_avoided": idle_wakes_avoided,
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


def build_recovery_context(
    *,
    workspace_mode: str = "same_workspace",
    anomaly: dict[str, Any] | None = None,
    remote_fencing_token: int | None = None,
) -> dict[str, Any]:
    """Describe §5.4 recovery model cleanly separating same-workspace vs cross-node CAS/fencing."""
    mode = workspace_mode if workspace_mode in {"same_workspace", "cross_node"} else "same_workspace"
    if mode == "cross_node":
        return {
            "recovery_scope": "cross_node",
            "requires_isolated_workspace": True,
            "requires_pid_liveness_proof": False,
            "cas_mechanism": "remote_git_fetch_and_non_force_push",
            "remote_fencing_token": remote_fencing_token,
            "git_fencing_protects_external_api": False,
            "external_side_effect_guard": "intent_first_and_remote_reconciliation",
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
