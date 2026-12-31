"""Task YAML updates, git tamper checks, plan-update, activate-goal, and deliver-result."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

if __package__:
    from . import auto_exec, config_policy, coordination, hosting, research_evidence, state_store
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

    auto_exec = _load_sibling('auto_exec')
    config_policy = _load_sibling('config_policy')
    coordination = _load_sibling('coordination')
    hosting = _load_sibling('hosting')
    research_evidence = _load_sibling('research_evidence')
    state_store = _load_sibling('state_store')

_PROTO: Any = None


def bind_facade(facade: Any) -> None:
    global _PROTO
    _PROTO = facade


def _f(name: str) -> Any:
    if _PROTO is None:
        raise RuntimeError(f"{__name__} facade not bound before accessing {name}")
    return getattr(_PROTO, name)


def _set_task_fields_in_yaml(
    tasks_path: Path,
    task_id: str,
    *,
    status: str | None = None,
    fail_count_delta: int = 0,
    review_rounds_delta: int = 0,
) -> dict[str, Any]:
    """Update a single task's status / fail_count / review_rounds in TASKS.yaml safely."""
    raw = tasks_path.read_text(encoding="utf-8")
    lines = raw.splitlines(keepends=True)
    in_target = False
    found = False
    updated_info: dict[str, Any] = {"task_id": task_id}
    out: list[str] = []
    for line in lines:
        m_id = re.match(r"^(\s*-\s+id:\s*)([^\s#]+)", line)
        if m_id:
            in_target = (m_id.group(2).strip().strip("'\"") == task_id)
            if in_target:
                found = True
            out.append(line)
            continue
        if in_target:
            if status is not None and re.match(r"^\s+status:\s*", line):
                indent = re.match(r"^(\s+)", line).group(1)
                out.append(f"{indent}status: {status}\n")
                updated_info["status"] = status
                continue
            if fail_count_delta and re.match(r"^\s+fail_count:\s*(\d+)", line):
                m_fc = re.match(r"^(\s+fail_count:\s*)(\d+)", line)
                new_fc = max(0, int(m_fc.group(2)) + fail_count_delta)
                out.append(f"{m_fc.group(1)}{new_fc}\n")
                updated_info["fail_count"] = new_fc
                continue
            if review_rounds_delta and re.match(r"^\s+review_rounds:\s*(\d+)", line):
                m_rr = re.match(r"^(\s+review_rounds:\s*)(\d+)", line)
                new_rr = max(0, int(m_rr.group(2)) + review_rounds_delta)
                out.append(f"{m_rr.group(1)}{new_rr}\n")
                updated_info["review_rounds"] = new_rr
                continue
        out.append(line)
    if not found:
        raise ValueError(f"Task {task_id!r} not found in {tasks_path}")
    tasks_path.write_text("".join(out), encoding="utf-8")
    return updated_info

def _append_handoff_note(repo_root: Path, task_id: str, owner: str, epoch: int, delivery_type: str, summary: str, handoff_notes: str, *, goal_id: str | None = None) -> None:
    hp = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id) / "HANDOFF.md"
    hp.parent.mkdir(parents=True, exist_ok=True)
    header = hp.read_text(encoding="utf-8") if hp.is_file() else "# Handoff\n\n"
    note_line = f"- [{task_id} | epoch {epoch} | {delivery_type} | {owner}] {summary}"
    if handoff_notes:
        note_line += f" — {handoff_notes}"
    hp.write_text(header.rstrip() + "\n" + note_line + "\n", encoding="utf-8")

def _git_dirty_paths(repo_root: Path) -> set[str]:
    dirty: set[str] = set()
    p1 = subprocess.run(["git", "diff", "--name-only", "HEAD", "--"], cwd=repo_root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p1.returncode == 0:
        dirty.update(x.strip() for x in p1.stdout.splitlines() if x.strip())
    p2 = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=repo_root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p2.returncode == 0:
        dirty.update(x.strip() for x in p2.stdout.splitlines() if x.strip())
    return dirty

def _git_committed_tampered_paths(
    repo_root: Path,
    *,
    base_sha: str,
    active_owner: str,
    active_task_id: str,
    active_epoch: int,
    goal_id: str | None = None,
) -> set[str]:
    """Detect authoritative protocol files modified in commits made after the Driver lock commit."""
    tampered: set[str] = set()
    if not base_sha:
        return tampered
    p_head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p_head.returncode != 0:
        return tampered
    head_sha = p_head.stdout.strip()
    if not head_sha or head_sha == base_sha:
        return tampered

    # Verify base_sha is an ancestor of HEAD; if history was rewritten, flag lock.json as tampered.
    p_anc = subprocess.run(
        ["git", "merge-base", "--is-ancestor", base_sha, head_sha],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if p_anc.returncode != 0:
        return {state_store.resolve_lock_rel(repo_root)}

    # Check if base_sha itself is already the Driver lock commit (e.g. caller passed lock commit SHA).
    def _is_matching_lock_commit(rev: str) -> bool:
        if coordination.is_unified_state(repo_root):
            ps = subprocess.run(
                ["git", "show", f"{rev}:{coordination.COORDINATION_REL}"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if ps.returncode != 0:
                return False
            try:
                cdata = json.loads(ps.stdout)
            except ValueError:
                return False
            if not isinstance(cdata, dict):
                return False
            coord_ft = int(cdata.get("fencing_token", 0) or 0)
            for uk, lobj in (cdata.get("leases") or {}).items():
                if not isinstance(lobj, dict):
                    continue
                lgid = str(lobj.get("goal_id") or (uk.split("/", 1)[0] if "/" in uk else "")).strip()
                ltid = str(lobj.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)).strip()
                lepoch = int(lobj.get("lease_epoch", 0) or 0)
                if goal_id and lgid and lgid != str(goal_id).strip():
                    continue
                if (
                    ltid == active_task_id
                    and str(lobj.get("owner") or "").strip() == active_owner
                    and (lepoch == int(active_epoch) or coord_ft == int(active_epoch))
                ):
                    return True
            return False
        ps = subprocess.run(
            ["git", "show", f"{rev}:.agents/lock.json"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if ps.returncode != 0:
            return False
        try:
            ldata = json.loads(ps.stdout)
        except ValueError:
            return False
        return (
            isinstance(ldata, dict)
            and ldata.get("status") == "locked"
            and str(ldata.get("owner") or "").strip() == active_owner
            and str(ldata.get("task_id") or "").strip() == active_task_id
            and int(ldata.get("fencing_token", 0) or 0) == int(active_epoch)
        )

    lock_commit = base_sha if _is_matching_lock_commit(base_sha) else ""
    if not lock_commit:
        p_revs = subprocess.run(
            ["git", "rev-list", "--first-parent", "--reverse", f"{base_sha}..{head_sha}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        revs = [r.strip() for r in p_revs.stdout.splitlines() if r.strip()] if p_revs.returncode == 0 else []
        if revs:
            first_rev = revs[0]
            if _is_matching_lock_commit(first_rev):
                lock_commit = first_rev
                # Guard against amending the lock commit with non-lock authoritative files.
                p_first_files = subprocess.run(
                    ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", first_rev],
                    cwd=repo_root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                if p_first_files.returncode == 0:
                    g_rel = _PROTO._resolve_goal_rel(repo_root, goal_id=goal_id)
                    forbidden_in_lock = {
                        ".agents/current/PROGRESS.jsonl",
                        ".agents/current/HANDOFF.md",
                        ".agents/current/RELEASE.json",
                        f"{g_rel}/PROGRESS.jsonl",
                        f"{g_rel}/HANDOFF.md",
                        f"{g_rel}/RELEASE.json",
                    }
                    for rel in p_first_files.stdout.splitlines():
                        rel = rel.strip()
                        if rel in forbidden_in_lock:
                            tampered.add(rel)

    diff_base = lock_commit or base_sha
    if diff_base and diff_base != head_sha:
        p_diff = subprocess.run(
            ["git", "diff", "--name-only", f"{diff_base}..{head_sha}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if p_diff.returncode == 0:
            for rel in p_diff.stdout.splitlines():
                rel = rel.strip()
                if rel in auto_exec.AUTHORITATIVE_STATE_FILES or coordination.is_authoritative_state_path(rel):
                    tampered.add(rel)
    return tampered


def _verify_active_lease_for_plan_update(
    repo_root: Path,
    *,
    goal_id: str | None,
    lease_owner: str,
    expected_epoch: int | None,
) -> tuple[bool, str, set[str]]:
    """Verify caller holds an active lease (owner + epoch) and return leased IN_PROGRESS task IDs."""
    owner_clean = str(lease_owner or "").strip()
    if not owner_clean:
        return False, "IN_LEASE_AUTH_FAILED: --owner is required with --in-lease", set()
    if expected_epoch is None or int(expected_epoch) <= 0:
        return False, "IN_LEASE_AUTH_FAILED: --expected-epoch (>0) is required with --in-lease", set()
    now_utc = datetime.now(UTC)
    leased_tasks: set[str] = set()
    if coordination.is_unified_state(repo_root):
        coord = coordination._ensure_coord_defaults(coordination.load_coordination(repo_root))
        leases = coord.get("leases") or {}
        for uk, lobj in leases.items():
            if not isinstance(lobj, dict) or not coordination._is_lease_active(lobj, now_utc):
                continue
            l_owner = str(lobj.get("owner") or "").strip()
            l_epoch = int(lobj.get("lease_epoch") or lobj.get("fencing_token") or lobj.get("epoch") or 0)
            l_gid = str(lobj.get("goal_id") or "").strip()
            if goal_id and l_gid and l_gid != goal_id:
                continue
            if l_owner == owner_clean and l_epoch == int(expected_epoch):
                tid = str(lobj.get("task_id") or "").strip()
                if not tid:
                    for sep in ("/", ":"):
                        if sep in str(uk):
                            tid = str(uk).split(sep, 1)[1].strip()
                            break
                if tid:
                    leased_tasks.add(tid)
        if leased_tasks:
            return True, "", leased_tasks
        return (
            False,
            f"IN_LEASE_AUTH_FAILED: no active lease matching owner={owner_clean!r} epoch={expected_epoch}",
            set(),
        )
    lock_path = repo_root / ".agents/lock.json"
    if lock_path.is_file():
        try:
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lock = {}
        l_status = str(lock.get("status") or "").strip()
        l_owner = str(lock.get("owner") or "").strip()
        l_epoch = int(lock.get("fencing_token") or 0)
        l_tid = str(lock.get("task_id") or "").strip()
        exp_dt = _PROTO._parse_iso_utc(str(lock.get("expire_at") or ""))
        if (
            l_status == "locked"
            and exp_dt is not None
            and now_utc < exp_dt
            and l_owner == owner_clean
            and l_epoch == int(expected_epoch)
            and l_tid
        ):
            leased_tasks.add(l_tid)
            return True, "", leased_tasks
    return (
        False,
        f"IN_LEASE_AUTH_FAILED: no active lease matching owner={owner_clean!r} epoch={expected_epoch}",
        set(),
    )


def evaluate_zero_gap_seal_eligibility(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    t998_verdict: str = "DONE",
    appended_tasks: list[str] | None = None,
) -> dict[str, Any]:
    """Determine whether zero-gap T998 completion can fast-handoff to T999 without re-running T998 checks.

    Independent T999 review & RELEASE.json obligation sealing are NEVER bypassed; this only signals
    that T998 converged with zero gaps/remediation tasks so T999 can avoid redundant build/hygiene reruns.
    """
    appended = list(appended_tasks or [])
    if str(t998_verdict or "").upper() != "DONE":
        return {"eligible": False, "reason": "T998_NOT_DONE", "requires_independent_t999": True}
    if appended:
        return {"eligible": False, "reason": "REMEDIATION_APPENDED", "requires_independent_t999": True}
    goal_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    if not tasks_path.is_file():
        return {"eligible": False, "reason": "MISSING_TASKS_YAML", "requires_independent_t999": True}
    parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    tasks = [t for t in (parsed.get("tasks") or []) if isinstance(t, dict)]
    incomplete = [
        str(t.get("id") or "")
        for t in tasks
        if str(t.get("id") or "") not in {"T998", "T999"}
        and str(t.get("status") or "").upper() != "DONE"
    ]
    if incomplete:
        return {
            "eligible": False,
            "reason": f"INCOMPLETE_UPSTREAM_TASKS:{','.join(incomplete)}",
            "requires_independent_t999": True,
        }
    return {
        "eligible": True,
        "reason": "ZERO_GAP_CONVERGED",
        "requires_independent_t999": True,
    }


def _apply_plan_updates(
    repo_root: Path,
    *,
    goal_id: str | None,
    plan_updates: dict[str, Any],
    owner: str = "driver",
    reason: str = "",
    allow_in_progress_tasks: set[str] | None = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Driver-validated dynamic plan_updates for T001/T998 (U6M7-C3)."""
    goal_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    if not tasks_path.is_file():
        return False, [f"MISSING_TASKS_YAML: {tasks_path}"], {}
    parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    eff_gid = str(parsed.get("goal_id") or goal_id or "").strip()
    tasks: list[dict[str, Any]] = [dict(t) for t in (parsed.get("tasks") or []) if isinstance(t, dict)]
    task_map: dict[str, dict[str, Any]] = {str(t.get("id") or "").strip(): t for t in tasks if t.get("id")}
    errors: list[str] = []
    appended_ids: list[str] = []
    updated_ids: list[str] = []

    append_items = plan_updates.get("append_tasks") or []
    update_items = plan_updates.get("update_tasks") or []
    if not isinstance(append_items, list) or not isinstance(update_items, list):
        return False, ["INVALID_PLAN_UPDATES: append_tasks and update_tasks must be lists"], {}

    for item in append_items:
        if not isinstance(item, dict):
            errors.append("INVALID_PLAN_UPDATES: append_tasks entry must be an object")
            continue
        tid = str(item.get("id") or "").strip()
        if not tid:
            errors.append("INVALID_PLAN_UPDATES: append_tasks entry missing id")
            continue
        if tid in task_map:
            errors.append(f"DUPLICATE_TASK_ID: task {tid!r} already exists in TASKS.yaml")
            continue
        ws = item.get("write_scope")
        deps = item.get("depends_on")
        if not isinstance(ws, list) or not all(isinstance(x, str) and x.strip() for x in ws):
            errors.append(f"INVALID_WRITE_SCOPE: task {tid!r} write_scope must be a list of non-empty globs")
            continue
        if not isinstance(deps, list):
            errors.append(f"INVALID_DEPENDS_ON: task {tid!r} depends_on must be a list")
            continue
        new_task: dict[str, Any] = {
            "id": tid,
            "milestone": str(item.get("milestone") or eff_gid).strip(),
            "title": str(item.get("title") or "").strip(),
            "context_files": [str(x).strip() for x in (item.get("context_files") or []) if str(x).strip()],
            "write_scope": [str(x).strip() for x in ws if str(x).strip()],
            "bdd_criteria": [str(x).strip() for x in (item.get("bdd_criteria") or []) if str(x).strip()],
            "status": "TODO",
            "depends_on": [str(x).strip() for x in deps if str(x).strip()],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": str(item.get("verify_cmd") or "").strip(),
        }
        if isinstance(item.get("clauses"), list):
            new_task["clauses"] = [str(x).strip() for x in item["clauses"] if str(x).strip()]
        if not new_task["title"]:
            errors.append(f"INVALID_PLAN_UPDATES: task {tid!r} missing title")
            continue
        tasks.append(new_task)
        task_map[tid] = new_task
        appended_ids.append(tid)

    allowed_update_keys = {"title", "context_files", "write_scope", "bdd_criteria", "depends_on", "verify_cmd", "clauses", "milestone"}
    for item in update_items:
        if not isinstance(item, dict):
            errors.append("INVALID_PLAN_UPDATES: update_tasks entry must be an object")
            continue
        tid = str(item.get("id") or "").strip()
        if tid not in task_map:
            errors.append(f"UNKNOWN_TASK_ID: cannot update unknown task {tid!r}")
            continue
        target = task_map[tid]
        cur_st = str(target.get("status") or "")
        in_lease_allowed = cur_st == "IN_PROGRESS" and tid in (allow_in_progress_tasks or set())
        if cur_st != "TODO" and not in_lease_allowed:
            errors.append(f"INVALID_TASK_UPDATE_STATE: task {tid!r} must be TODO to update (got {target.get('status')!r})")
            continue
        for k, v in item.items():
            if k == "id":
                continue
            if k not in allowed_update_keys:
                continue
            target[k] = v
        updated_ids.append(tid)

    if errors:
        return False, errors, {}

    # Auto-wire T998 / T999 depends_on if remediation tasks were appended before release (U6M8-C2)
    non_release_appended = [tid for tid in appended_ids if tid not in {"T998", "T999"}]
    if non_release_appended:
        if "T998" in task_map:
            t998_deps = list(task_map["T998"].get("depends_on") or [])
            for tid in non_release_appended:
                if tid not in t998_deps:
                    t998_deps.append(tid)
            task_map["T998"]["depends_on"] = t998_deps
            if str(task_map["T998"].get("status") or "") in {"DONE", "IN_REVIEW"}:
                task_map["T998"]["status"] = "TODO"
            if "T999" in task_map:
                t999_deps = list(task_map["T999"].get("depends_on") or [])
                if "T998" not in t999_deps:
                    t999_deps.append("T998")
                task_map["T999"]["depends_on"] = t999_deps
        elif "T999" in task_map and str(task_map["T999"].get("status") or "") == "TODO":
            t999_deps = list(task_map["T999"].get("depends_on") or [])
            for tid in non_release_appended:
                if tid not in t999_deps:
                    t999_deps.append(tid)
            task_map["T999"]["depends_on"] = t999_deps

    # Validate dependency existence & acyclicity
    for tid, t in task_map.items():
        for dep in t.get("depends_on") or []:
            if dep not in task_map:
                errors.append(f"UNKNOWN_DEPENDENCY: task {tid!r} depends on unknown task {dep!r}")
    if not errors:
        dag_res = coordination.detect_dag_cycles(tasks)
        if not dag_res.get("ok"):
            errors.append(f"DAG_CYCLE_DETECTED: cycle involving {dag_res.get('cycle')}")
    if errors:
        return False, errors, {}

    # Keep T998/T999 ordered at the end of TASKS.yaml
    tail_ids = {"T998", "T999"}
    body_tasks = [t for t in tasks if str(t.get("id") or "") not in tail_ids]
    tail_tasks = [t for t in tasks if str(t.get("id") or "") in tail_ids]
    ordered_tasks = body_tasks + sorted(tail_tasks, key=lambda x: str(x.get("id") or ""))

    tasks_path.write_text(_PROTO._render_tasks_yaml(eff_gid, ordered_tasks), encoding="utf-8")

    rev_result: dict[str, Any] = {}
    if coordination.is_unified_state(repo_root) and eff_gid and (appended_ids or updated_ids):
        rev_reason = reason or str(plan_updates.get("reason") or "").strip() or (
            f"plan_updates by {owner}: appended={appended_ids} updated={updated_ids}"
        )
        rev_result = coordination.bump_plan_revision(repo_root, goal_id=eff_gid, reason=rev_reason)

    return True, [], {
        "goal_id": eff_gid,
        "appended_tasks": appended_ids,
        "updated_tasks": updated_ids,
        "plan_revision": rev_result.get("plan_revision"),
    }

def _detect_stale_receipts(repo_root: Path, *, goal_id: str | None = None) -> list[dict[str, Any]]:
    """Surface tasks whose verify receipt digest no longer matches the current product tree (U6M7-C4)."""
    goal_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    if not tasks_path.is_file():
        return []
    parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    eff_gid = str(parsed.get("goal_id") or goal_id or "").strip()
    stale: list[dict[str, Any]] = []
    for t in parsed.get("tasks") or []:
        tid = str(t.get("id") or "").strip()
        if not tid or str(t.get("status") or "") not in {"DONE", "IN_REVIEW"}:
            continue
        v_cmd = str(t.get("verify_cmd") or "").strip()
        if not v_cmd or auto_exec.is_meta_release_verify_cmd(tid, v_cmd):
            continue
        v_errs = _PROTO.validate_verify_receipt(
            repo_root,
            tid,
            t,
            goal_id=eff_gid,
            check_digest=True,
        )
        if v_errs:
            stale.append({"task_id": tid, "status": str(t.get("status") or ""), "reasons": v_errs})
    return stale

def cmd_plan_update(
    repo_root: Path,
    *,
    from_json: Path,
    goal_id: str | None = None,
    reason: str = "",
    in_lease: bool = False,
    lease_owner: str = "",
    expected_epoch: int | None = None,
    as_json: bool = False,
) -> int:
    if not from_json.is_file():
        msg = f"plan-update JSON file not found: {from_json}"
        print(json.dumps({"ok": False, "errors": [msg]}, indent=2) if as_json else f"[proto] FAIL: {msg}")
        return 1
    try:
        payload = json.loads(from_json.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        msg = f"Invalid JSON in {from_json}: {exc}"
        print(json.dumps({"ok": False, "errors": [msg]}, indent=2) if as_json else f"[proto] FAIL: {msg}")
        return 1
    allowed_in_prog: set[str] = set()
    eff_owner = "driver"
    if in_lease:
        auth_ok, auth_err, allowed_in_prog = _verify_active_lease_for_plan_update(
            repo_root,
            goal_id=goal_id,
            lease_owner=lease_owner,
            expected_epoch=expected_epoch,
        )
        if not auth_ok:
            print(json.dumps({"ok": False, "errors": [auth_err]}, indent=2) if as_json else f"[proto] FAIL: {auth_err}")
            return 1
        eff_owner = str(lease_owner).strip()
    ok, errs, res = _apply_plan_updates(
        repo_root,
        goal_id=goal_id,
        plan_updates=payload if isinstance(payload, dict) else {},
        owner=eff_owner,
        reason=reason,
        allow_in_progress_tasks=allowed_in_prog,
    )
    out = {"ok": ok, "errors": errs, **res}
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif ok:
        print(f"[proto] plan-update OK: appended={res.get('appended_tasks')} updated={res.get('updated_tasks')} plan_revision={res.get('plan_revision')}")
    else:
        print(f"[proto] plan-update FAIL: {'; '.join(errs)}")
    return 0 if ok else 1

def cmd_activate_goal(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    authorization_ref: str = "",
    as_json: bool = False,
) -> int:
    """Audited unlock / activation of an initialized Goal (U6M7-C1)."""
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    is_unified = coordination.is_unified_state(repo_root)
    goal_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    prog_path = goal_dir / "PROGRESS.jsonl"
    if not tasks_path.is_file():
        msg = f"No TASKS.yaml found under {goal_dir}"
        print(json.dumps({"ok": False, "error": msg}, indent=2) if as_json else f"[proto] FAIL: {msg}")
        return 1
    parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    eff_gid = str(parsed.get("goal_id") or goal_id or "").strip()
    head_sha = _PROTO._current_head_sha(repo_root) or "HEAD"

    if is_unified:
        coord = coordination._ensure_coord_defaults(coordination.load_coordination(repo_root))
        now_utc = datetime.now(UTC)
        for uk, lv in (coord.get("leases") or {}).items():
            if isinstance(lv, dict) and coordination._is_lease_active(lv, now_utc):
                msg = f"ACTIVE_LEASE_EXISTS: cannot activate-goal while lease {uk!r} is active"
                print(json.dumps({"ok": False, "error": msg}, indent=2) if as_json else f"[proto] FAIL: {msg}")
                return 1
        if eff_gid and eff_gid in coord["active_goals"] and isinstance(coord["active_goals"][eff_gid], dict):
            coord["active_goals"][eff_gid]["status"] = "ACTIVE"
        token = int(coord.get("fencing_token", 0) or 0)
        coordination.save_coordination(repo_root, coord)
        status_after = "ACTIVE"
    else:
        lock_path = repo_root / ".agents/lock.json"
        if not lock_path.is_file():
            msg = "Missing .agents/lock.json"
            print(json.dumps({"ok": False, "error": msg}, indent=2) if as_json else f"[proto] FAIL: {msg}")
            return 1
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        cur_status = str(lock.get("status") or "")
        if cur_status in {"locked", "releasing"}:
            msg = f"ACTIVE_LEASE_EXISTS: cannot activate-goal while lock status is {cur_status!r}"
            print(json.dumps({"ok": False, "error": msg}, indent=2) if as_json else f"[proto] FAIL: {msg}")
            return 1
        token = int(lock.get("fencing_token", 0) or 0)
        lock["status"] = "unlocked"
        lock["owner"] = ""
        lock["task_id"] = ""
        lock["acquired_at"] = ""
        lock["heartbeat_at"] = ""
        lock["expire_at"] = ""
        lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
        status_after = "unlocked"

    ev = {
        "ts": now_iso,
        "node": "activate-goal",
        "epoch": token,
        "task_id": "T000",
        "action": "bootstrap",
        "commit": head_sha[:12],
        "verify_exit": 0,
        "summary": f"activate Goal {eff_gid}" + (f" (auth={authorization_ref})" if authorization_ref else ""),
    }
    prog_path.parent.mkdir(parents=True, exist_ok=True)
    with prog_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    out = {
        "ok": True,
        "goal_id": eff_gid,
        "status": status_after,
        "epoch": token,
        "authorization_ref": authorization_ref,
    }
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"[proto] activate-goal OK: goal={eff_gid} status={status_after} epoch={token}")
    return 0

def cmd_deliver_result(
    repo_root: Path,
    *,
    result_file: Path,
    owner: str,
    expected_epoch: int,
    base_sha: str = "",
    unit_mode: bool = False,
    goal_id: str | None = None,
    task_id: str | None = None,
    run_verify: bool = True,
    unlock: bool = True,
    write_commit_msg: Path | None = None,
    as_json: bool = False,
) -> int:
    """Driver-owned post-worker settlement (Forge v0.4.5 §4 / I-C4, v0.5.4 U6M2-C1 & v0.5.9 U6M7)."""
    def _emit(ok: bool, data: dict[str, Any], code: int) -> int:
        data["ok"] = ok
        if as_json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            status_word = "OK" if ok else "FAIL"
            msg = data.get("summary") or "; ".join(data.get("errors") or [])
            print(f"[proto] deliver-result {status_word}: {msg}")
        return code

    eff_goal_id = str(goal_id or "").strip() or None
    if unit_mode:
        req_gid = str(goal_id or "").strip()
        req_tid = str(task_id or "").strip()
        if not req_gid or not req_tid:
            return _emit(
                False,
                {"errors": ["UNIT_MODE_PARAMS_REQUIRED: --unit-mode requires --goal-id and --task-id"]},
                1,
            )
        if not coordination.is_unified_state(repo_root):
            return _emit(
                False,
                {"errors": [f"UNIFIED_STATE_REQUIRED: Missing {coordination.COORDINATION_REL} for --unit-mode"]},
                1,
            )
        coord_doc_u = coordination._ensure_coord_defaults(coordination.load_coordination(repo_root))
        unit_key = f"{req_gid}/{req_tid}"
        lease_obj = (coord_doc_u.get("leases") or {}).get(unit_key)
        if not isinstance(lease_obj, dict) or coordination._lease_state(lease_obj) not in {"ACTIVE", "LOCKED", "RELEASING"}:
            return _emit(
                False,
                {"errors": [f"UNIT_LEASE_NOT_ACTIVE: Active unit lease required for {unit_key}"]},
                1,
            )
        active_task_id = req_tid
        active_owner = str(lease_obj.get("owner") or "").strip()
        active_epoch = int(lease_obj.get("lease_epoch", 0) or 0)
        active_base = base_sha or str(lease_obj.get("base_sha") or "").strip()
        eff_goal_id = req_gid
    else:
        if not _PROTO._has_lock_state(repo_root):
            missing_lock = state_store.resolve_lock_rel(repo_root)
            return _emit(False, {"errors": [f"Missing {missing_lock}"]}, 1)
        lock, _ = _PROTO._load_lock_state(repo_root)
        if lock.get("status") != "locked":
            return _emit(False, {"errors": [f"Active lock required for deliver-result (status={lock.get('status')!r})"]}, 1)

        active_task_id = str(lock.get("task_id") or "").strip()
        active_owner = str(lock.get("owner") or "").strip()
        active_epoch = int(lock.get("fencing_token", 0) or 0)
        active_base = base_sha or str(lock.get("base_sha") or "").strip()

    goal_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=eff_goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    prog_path = goal_dir / "PROGRESS.jsonl"

    if active_owner != owner or active_epoch != int(expected_epoch):
        return _emit(
            False,
            {"errors": [f"LOCK_MISMATCH: active=({active_owner}, epoch={active_epoch}) vs requested=({owner}, epoch={expected_epoch})"]},
            3,
        )

    dirty_paths = _git_dirty_paths(repo_root) | _git_committed_tampered_paths(
        repo_root,
        base_sha=active_base,
        active_owner=active_owner,
        active_task_id=active_task_id,
        active_epoch=active_epoch,
        goal_id=eff_goal_id,
    )
    if not result_file.is_file():
        return _emit(False, {"errors": [f"MISSING_DELIVERY_RESULT: result file not found: {result_file}"]}, 1)
    try:
        payload = json.loads(result_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _emit(False, {"errors": [f"INVALID_DELIVERY_JSON: {exc}"]}, 1)

    # V6B1R1-C3: Fail-closed goal_revision enforcement on direct deliver-result path
    _rev_gid = eff_goal_id or ""
    _lease_has_rev = False
    _lease_rev_val: int | None = None
    _lease_rev_bad = False
    if coordination.is_unified_state(repo_root):
        _cd_rev = coordination.load_coordination(repo_root)
        if not _rev_gid:
            _rev_gid = str(coordination._resolve_default_goal_id(_cd_rev) or "").strip()
        _uk_rev = f"{_rev_gid}/{active_task_id}" if _rev_gid else active_task_id
        _lo_rev = (_cd_rev.get("leases") or {}).get(_uk_rev)
        if isinstance(_lo_rev, dict) and "claimed_goal_revision" in _lo_rev:
            _lease_has_rev = True
            _raw_lr = _lo_rev.get("claimed_goal_revision")
            if _raw_lr is None or isinstance(_raw_lr, bool):
                _lease_rev_bad = True
            else:
                try:
                    _lease_rev_val = int(_raw_lr)
                except (ValueError, TypeError):
                    _lease_rev_bad = True
    if _rev_gid:
        from . import intent_control as _ic_del

        if _lease_has_rev:
            if _lease_rev_bad:
                return _emit(
                    False,
                    {"error_code": "INVALID_LEASE_GOAL_REVISION", "errors": ["INVALID_LEASE_GOAL_REVISION: Lease claimed_goal_revision is invalid."]},
                    2,
                )
            _ok_lr, _err_lr, _meta_lr = _ic_del.check_revision_currency(
                repo_root, _rev_gid, claimed_revision=_lease_rev_val, require_explicit=True
            )
            if not _ok_lr:
                return _emit(False, {"error_code": str(_meta_lr.get("error_code") or "STALE_GOAL_REVISION"), "errors": [_err_lr], **_meta_lr}, 2)
        _has_ic = _ic_del.intent_path(repo_root, _rev_gid).is_file() or _ic_del.get_current_goal_revision(repo_root, _rev_gid) > 1
        _p_has_rev = isinstance(payload, dict) and "goal_revision" in payload
        if _has_ic or _p_has_rev:
            _raw_pr = payload.get("goal_revision") if isinstance(payload, dict) else None
            _p_rev_val: int | None = None
            if _raw_pr is not None:
                if isinstance(_raw_pr, bool):
                    return _emit(False, {"error_code": "INVALID_GOAL_REVISION", "errors": ["INVALID_GOAL_REVISION: Result goal_revision must be an integer."]}, 2)
                try:
                    _p_rev_val = int(_raw_pr)
                except (ValueError, TypeError):
                    return _emit(False, {"error_code": "INVALID_GOAL_REVISION", "errors": ["INVALID_GOAL_REVISION: Result goal_revision must be an integer."]}, 2)
            _ok_pr, _err_pr, _meta_pr = _ic_del.check_revision_currency(
                repo_root, _rev_gid, claimed_revision=_p_rev_val, require_explicit=True
            )
            if not _ok_pr:
                return _emit(False, {"error_code": str(_meta_pr.get("error_code") or "STALE_GOAL_REVISION"), "errors": [_err_pr], **_meta_pr}, 2)

    allowed_auth_paths: set[str] = set()
    if active_task_id == "T999" and tasks_path.is_file():
        goal_rel_deliv = _PROTO._resolve_goal_rel(repo_root, goal_id=eff_goal_id)
        release_candidates = {f"{goal_rel_deliv}/RELEASE.json", ".agents/current/RELEASE.json"}
        try:
            deliv_tasks = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8")).get("tasks", [])
        except Exception:
            deliv_tasks = []
        t999_obj = next((t for t in deliv_tasks if str(t.get("id") or "").strip() == "T999"), None)
        if isinstance(t999_obj, dict):
            t999_scope = [str(s).strip() for s in (t999_obj.get("write_scope") or []) if str(s).strip()]
            if not t999_scope:
                allowed_auth_paths.add(f"{goal_rel_deliv}/RELEASE.json")
                if not coordination.is_unified_state(repo_root):
                    allowed_auth_paths.add(".agents/current/RELEASE.json")
            else:
                for rel_cand in release_candidates:
                    if any(_PROTO._matches_glob(rel_cand, pat) for pat in t999_scope):
                        allowed_auth_paths.add(rel_cand)

    slice_ctx: dict[str, Any] = {}
    slice_ctx_path = repo_root / ".tmp" / "driver-slice-context.json"
    if slice_ctx_path.is_file():
        try:
            raw_ctx = json.loads(slice_ctx_path.read_text(encoding="utf-8"))
            if (
                isinstance(raw_ctx, dict)
                and str(raw_ctx.get("task_id") or "").strip() == active_task_id
                and int(raw_ctx.get("epoch", -1) or -1) == active_epoch
            ):
                slice_ctx = raw_ctx
        except (OSError, ValueError):
            slice_ctx = {}

    raw_dtype_preview = str(payload.get("delivery_type") or "").strip().lower() if isinstance(payload, dict) else ""
    is_eval_boundary = (
        active_task_id in {"T001", "T998", "T999"}
        or raw_dtype_preview == "review"
        or bool(slice_ctx.get("requires_fresh_independent_session", False))
    )
    strict_iso_attestation = bool(slice_ctx.get("host_driver", False)) and is_eval_boundary
    driver_sid_ctx = str(slice_ctx.get("driver_session_id") or os.environ.get("FORGE_DRIVER_SESSION_ID") or "").strip()

    ok_val, val_errors, norm = auto_exec.validate_worker_delivery(
        payload,
        expected_task_id=active_task_id,
        expected_owner=owner,
        expected_epoch=active_epoch,
        expected_base_sha=active_base,
        dirty_paths=dirty_paths,
        allowed_authoritative_paths=allowed_auth_paths,
        require_independent_session=is_eval_boundary,
        strict_isolation_attestation=strict_iso_attestation,
        driver_session_id=driver_sid_ctx,
    )
    if not ok_val:
        return _emit(False, {"errors": val_errors, "task_id": active_task_id, "epoch": active_epoch}, 1)

    if is_eval_boundary and norm.get("worker_session_id") and prog_path.is_file():
        cur_wsid = str(norm["worker_session_id"]).strip()
        prior_evs = _PROTO._progress_entries(prog_path.read_text(encoding="utf-8"))
        collided_tid = ""
        if raw_dtype_preview == "review":
            for pev in reversed(prior_evs):
                if pev.get("task_id") == active_task_id and pev.get("action") in {"implement", "review_fix"}:
                    if str(pev.get("worker_session_id") or "").strip() == cur_wsid:
                        collided_tid = active_task_id
                    break
        elif active_task_id == "T001":
            for pev in reversed(prior_evs):
                if pev.get("task_id") == "T000" and pev.get("action") in {"implement", "review_fix"}:
                    if str(pev.get("worker_session_id") or "").strip() == cur_wsid:
                        collided_tid = "T000"
                    break
        elif active_task_id in {"T998", "T999"}:
            for pev in prior_evs:
                ptid = str(pev.get("task_id") or "").strip()
                if ptid not in {"T000", "T001", "T998", "T999"} and pev.get("action") in {"implement", "review_fix"}:
                    if str(pev.get("worker_session_id") or "").strip() == cur_wsid:
                        collided_tid = ptid
                        break
        if collided_tid:
            return _emit(
                False,
                {
                    "errors": [
                        f"SESSION_ISOLATION_VIOLATION: evaluation slice {active_task_id} worker_session_id "
                        f"{cur_wsid!r} collides with prior implementer session from {collided_tid}."
                    ],
                    "task_id": active_task_id,
                    "epoch": active_epoch,
                },
                1,
            )

    _hp = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    head_sha = (_hp.stdout.strip() if _hp.returncode == 0 else "") or active_base or "pending"
    dtype = norm["delivery_type"]
    effective_verdict = str(norm.get("effective_verdict") or norm["verdict"])
    is_blocking_review = bool(norm.get("blocking", False))
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    deliv_parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8")) if tasks_path.is_file() else {}
    deliv_goal_id = str(deliv_parsed.get("goal_id") or "").strip()
    mark_goal_accepted = False
    applied_plan_update: dict[str, Any] | None = None

    # Validate plan_updates permissions early (only T001 and T998 may propose plan_updates)
    if norm.get("plan_updates") is not None and active_task_id not in {"T001", "T998"}:
        return _emit(
            False,
            {"errors": [f"PLAN_UPDATES_FORBIDDEN: only T001/T998 may deliver plan_updates (got {active_task_id})"]},
            1,
        )

    def _is_independent_meta_session() -> bool:
        entries = _PROTO._progress_entries(prog_path.read_text(encoding="utf-8")) if prog_path.is_file() else []
        return _PROTO._is_owner_independent_for_meta_task(
            active_task_id,
            owner,
            entries,
            worker_session_id=str(norm.get("worker_session_id") or ""),
        )

    goal_rel_deliv = _PROTO._resolve_goal_rel(repo_root, goal_id=eff_goal_id)
    active_task_obj = next(
        (t for t in (deliv_parsed.get("tasks") or []) if str(t.get("id") or "").strip() == active_task_id),
        {},
    )
    t998_reconvergence_required = False
    t998_appended_non_release: list[str] = []

    if dtype == "implement":
        # U6M8-C1: T001 scoping ACCEPTANCE.json must have a valid baseline BEFORE any state mutation.
        if active_task_id == "T001" and _PROTO._task_scopes_acceptance(active_task_obj, goal_rel_deliv):
            acc_path = goal_dir / "ACCEPTANCE.json"
            if not acc_path.is_file():
                return _emit(
                    False,
                    {
                        "errors": [
                            "MISSING_ACCEPTANCE_BASELINE: T001 scopes ACCEPTANCE.json and cannot settle without a valid acceptance baseline"
                        ],
                        "task_id": active_task_id,
                        "epoch": active_epoch,
                        "delivery_type": dtype,
                    },
                    1,
                )
            try:
                acc_obj = json.loads(acc_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                return _emit(
                    False,
                    {
                        "errors": [f"MISSING_ACCEPTANCE_BASELINE: invalid ACCEPTANCE.json ({exc})"],
                        "task_id": active_task_id,
                        "epoch": active_epoch,
                        "delivery_type": dtype,
                    },
                    1,
                )
            obs = acc_obj.get("obligations") if isinstance(acc_obj, dict) else None
            if not isinstance(obs, dict) or not obs:
                return _emit(
                    False,
                    {
                        "errors": ["MISSING_ACCEPTANCE_BASELINE: ACCEPTANCE.json must contain a non-empty obligations object"],
                        "task_id": active_task_id,
                        "epoch": active_epoch,
                        "delivery_type": dtype,
                    },
                    1,
                )
            goal_md_path = goal_dir / "GOAL.md"
            if goal_md_path.is_file():
                g_clauses = _PROTO._goal_clauses(goal_md_path.read_text(encoding="utf-8"))
                missing_clauses = sorted(c for c in g_clauses if c not in obs)
                if missing_clauses:
                    return _emit(
                        False,
                        {
                            "errors": [f"MISSING_ACCEPTANCE_BASELINE: ACCEPTANCE.json missing Goal clauses: {missing_clauses}"],
                            "task_id": active_task_id,
                            "epoch": active_epoch,
                            "delivery_type": dtype,
                        },
                        1,
                    )

        if active_task_id == "T999" and isinstance(norm.get("release_obligations"), dict) and bool(norm.get("release_obligations")):
            rel_path = goal_dir / "RELEASE.json"
            rel_doc = {
                "schema_version": 1,
                "goal_id": _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8")).get("goal_id", ""),
                "candidate": head_sha,
                "verifier_node": owner,
                "verified_at": now_iso,
                "verdict": "PASS" if str(norm.get("verdict") or "").strip().upper() in {"PASS", "APPROVE", "DONE"} else str(norm.get("verdict") or "").strip().upper(),
                "results": norm["release_obligations"],
            }
            rel_path.write_text(json.dumps(rel_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        if run_verify:
            if active_task_id == "T999":
                stale_t999 = goal_dir / "evidence" / "verify-T999.json"
                if stale_t999.is_file() and not stale_t999.is_symlink():
                    try:
                        _prev_r = json.loads(stale_t999.read_text(encoding="utf-8"))
                        if isinstance(_prev_r, dict) and _prev_r.get("exit_code") != 0:
                            stale_t999.unlink()
                    except (OSError, ValueError):
                        pass
                rel_errs = _PROTO.check_release(
                    repo_root,
                    deliv_goal_id,
                    parsed_tasks=deliv_parsed,
                    require_verify_proof=True,
                )
                blocking_rel_errs = [
                    e for e in rel_errs
                    if "T999 must be DONE" not in e and "unfinished tasks" not in e
                ]
                if blocking_rel_errs:
                    return _emit(
                        False,
                        {
                            "errors": [
                                f"VERIFY_CMD_FAILED: pre-transition release check failed for T999: {'; '.join(blocking_rel_errs)}"
                            ],
                            "task_id": active_task_id,
                            "epoch": active_epoch,
                            "delivery_type": dtype,
                        },
                        1,
                    )
            else:
                vrc = _PROTO.cmd_run_verify(repo_root, task_id=active_task_id, goal_id=eff_goal_id, owner=active_owner, fencing_token=active_epoch)
                if vrc != 0:
                    return _emit(
                        False,
                        {
                            "errors": [f"VERIFY_CMD_FAILED: verify_cmd failed for {active_task_id} (exit={vrc})"],
                            "task_id": active_task_id,
                            "epoch": active_epoch,
                            "delivery_type": dtype,
                        },
                        1,
                    )
        if norm.get("plan_updates") is not None and active_task_id in {"T001", "T998"}:
            pu_ok, pu_errs, pu_res = _apply_plan_updates(
                repo_root,
                goal_id=eff_goal_id or deliv_goal_id,
                plan_updates=norm["plan_updates"],
                owner=owner,
            )
            if not pu_ok:
                return _emit(
                    False,
                    {"errors": pu_errs, "task_id": active_task_id, "epoch": active_epoch},
                    1,
                )
            applied_plan_update = pu_res

        # U6M8-C1: Check if T001 created or modified ACCEPTANCE.json or GOAL.md relative to base_sha/HEAD
        baseline_or_goal_changed = False
        if active_task_id == "T001":
            diff_ref = active_base or "HEAD"
            bg_targets = [f"{goal_rel_deliv}/ACCEPTANCE.json", f"{goal_rel_deliv}/GOAL.md"]
            bg_diff = subprocess.run(
                ["git", "diff", "--name-only", diff_ref, "--", *bg_targets],
                cwd=repo_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            bg_st = subprocess.run(
                ["git", "status", "--porcelain", "-uall", "--", *bg_targets],
                cwd=repo_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            baseline_or_goal_changed = bool(
                (bg_diff.returncode == 0 and bg_diff.stdout.strip())
                or (bg_st.returncode == 0 and bg_st.stdout.strip())
            )

        # U6M8-C2: If T998 appended non-release tasks or has any unmet dependency, keep T998 TODO for re-convergence.
        if active_task_id == "T998":
            t998_appended_non_release = [
                tid for tid in ((applied_plan_update or {}).get("appended_tasks") or [])
                if tid not in {"T998", "T999"}
            ]
            if t998_appended_non_release:
                t998_reconvergence_required = True
            elif tasks_path.is_file():
                _cur_doc = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
                _cur_map = {str(t.get("id") or "").strip(): t for t in (_cur_doc.get("tasks") or [])}
                _t998_cur = _cur_map.get("T998") or {}
                for _dep in (_t998_cur.get("depends_on") or []):
                    if _dep in _cur_map and str(_cur_map[_dep].get("status") or "") not in {"DONE", "DEFERRED"}:
                        t998_reconvergence_required = True
                        break

        raw_verdict_upper = str(norm.get("verdict") or "").strip().upper()
        t999_wants_review = active_task_id == "T999" and raw_verdict_upper == "READY_FOR_REVIEW"
        single_pass_meta = (
            active_task_id in {"T001", "T998", "T999"}
            and not t999_wants_review
            and not baseline_or_goal_changed
            and not t998_reconvergence_required
            and _is_independent_meta_session()
            and not is_blocking_review
        )
        if t998_reconvergence_required:
            next_status = "TODO"
        elif active_task_id == "T000" or single_pass_meta:
            next_status = "DONE"
        else:
            next_status = "IN_REVIEW"
        _set_task_fields_in_yaml(tasks_path, active_task_id, status=next_status)
        if active_task_id == "T999" and next_status == "DONE":
            mark_goal_accepted = True
        if t998_reconvergence_required:
            ev = {
                "ts": now_iso,
                "node": owner,
                "epoch": active_epoch,
                "task_id": "T998",
                "action": "plan_update",
                "commit": head_sha[:12],
                "appended_task_ids": t998_appended_non_release,
                "verify_exit": 0,
                "summary": norm["summary"],
            }
        else:
            ev = {
                "ts": now_iso,
                "node": owner,
                "epoch": active_epoch,
                "task_id": active_task_id,
                "action": "implement",
                "commit": head_sha[:12],
                "verify_exit": 0,
                "summary": norm["summary"],
            }
            if single_pass_meta:
                ev["single_pass_independent"] = True
        if norm.get("worker_session_id"):
            ev["worker_session_id"] = norm["worker_session_id"]
        if norm.get("isolation_mode"):
            ev["isolation_mode"] = norm["isolation_mode"]
        with open(prog_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        _append_handoff_note(repo_root, active_task_id, owner, active_epoch, dtype, norm["summary"], norm["handoff_notes"], goal_id=eff_goal_id)
        if norm.get("published_artifacts") and coordination.is_unified_state(repo_root) and (deliv_goal_id or eff_goal_id):
            pub_gid = deliv_goal_id or str(eff_goal_id or "")
            for art in norm["published_artifacts"]:
                pub_res = coordination.publish_artifact(
                    repo_root,
                    goal_id=pub_gid,
                    producer_task=active_task_id,
                    artifact_id=art["artifact_id"],
                    artifact_path=art["artifact_path"],
                    verified_by=owner,
                )
                if not pub_res.get("ok"):
                    return _emit(
                        False,
                        {"errors": [f"ARTIFACT_PUBLISH_FAILED: {pub_res.get('error') or pub_res.get('code')}"]},
                        1,
                    )

    elif dtype == "review":
        rc_rev = _PROTO.cmd_record_review(
            repo_root,
            task_id=active_task_id,
            node=owner,
            commit=head_sha[:12],
            summary=norm["summary"],
            findings_json=json.dumps(norm["findings"], ensure_ascii=False),
            required_obligations_passed=(norm["required_obligations_passed"] is True) and (norm["verdict"] == "APPROVE"),
            goal_id=eff_goal_id,
            epoch=active_epoch,
            worker_session_id=str(norm.get("worker_session_id") or ""),
            isolation_mode=str(norm.get("isolation_mode") or ""),
            as_json=False,
        )
        if rc_rev != 0:
            return _emit(False, {"errors": [f"REVIEW_RECORD_FAILED: record-review rejected delivery for {active_task_id}"]}, 1)
        if not is_blocking_review and effective_verdict == "APPROVE":
            if active_task_id == "T999":
                prev_t999_status = next(
                    (str(t.get("status", "IN_REVIEW")) for t in deliv_parsed.get("tasks", []) if str(t.get("id", "")) == "T999"),
                    "IN_REVIEW",
                )
                _set_task_fields_in_yaml(tasks_path, active_task_id, status="DONE")
                if run_verify:
                    vrc = _PROTO.cmd_run_verify(repo_root, task_id="T999", goal_id=eff_goal_id, owner=active_owner, fencing_token=active_epoch)
                    if vrc != 0:
                        _set_task_fields_in_yaml(tasks_path, active_task_id, status=prev_t999_status)
                        return _emit(False, {"errors": [f"REVIEW_VERIFY_FAILED: verify_cmd failed during review approval for {active_task_id} (exit={vrc})"]}, 1)
                mark_goal_accepted = True
            else:
                if run_verify:
                    vrc = _PROTO.cmd_run_verify(repo_root, task_id=active_task_id, goal_id=eff_goal_id, owner=active_owner, fencing_token=active_epoch)
                    if vrc != 0:
                        return _emit(False, {"errors": [f"REVIEW_VERIFY_FAILED: verify_cmd failed during review approval for {active_task_id} (exit={vrc})"]}, 1)
                _set_task_fields_in_yaml(tasks_path, active_task_id, status="DONE")
        else:
            _set_task_fields_in_yaml(tasks_path, active_task_id, status="TODO", review_rounds_delta=1)
        _append_handoff_note(repo_root, active_task_id, owner, active_epoch, dtype, norm["summary"], norm["handoff_notes"], goal_id=eff_goal_id)

    elif dtype == "blocked":
        fc_delta = 0 if norm["block_kind"] == "environment" else 1
        _set_task_fields_in_yaml(tasks_path, active_task_id, status="BLOCKED", fail_count_delta=fc_delta)
        ev = {
            "ts": now_iso,
            "node": owner,
            "epoch": active_epoch,
            "task_id": active_task_id,
            "action": "blocked",
            "commit": head_sha[:12],
            "verify_exit": 0,
            "block_kind": norm["block_kind"],
            "recovery_condition": norm["recovery_condition"],
            "summary": norm["summary"],
        }
        with open(prog_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        _append_handoff_note(repo_root, active_task_id, owner, active_epoch, dtype, norm["summary"], norm["recovery_condition"], goal_id=eff_goal_id)

    elif dtype == "accept":
        if isinstance(norm.get("release_obligations"), dict) and bool(norm.get("release_obligations")):
            rel_path = goal_dir / "RELEASE.json"
            rel_doc = {
                "schema_version": 1,
                "goal_id": _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8")).get("goal_id", ""),
                "candidate": head_sha,
                "verifier_node": owner,
                "verified_at": now_iso,
                "verdict": "PASS" if norm["verdict"] in {"PASS", "APPROVE"} else norm["verdict"],
                "results": norm["release_obligations"],
            }
            rel_path.write_text(json.dumps(rel_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        old_tasks_raw = tasks_path.read_text(encoding="utf-8")
        old_tasks_doc = _PROTO.parse_tasks_yaml(old_tasks_raw)
        old_task_obj = next(
            (t for t in old_tasks_doc.get("tasks", []) if str(t.get("id", "")) == active_task_id),
            {},
        )
        old_task_status = str(old_task_obj.get("status", ""))
        task_verify_cmd = str(old_task_obj.get("verify_cmd", ""))
        next_status = "DONE" if norm["verdict"] in {"PASS", "APPROVE"} else "BLOCKED"
        provisional_done = (
            active_task_id == "T999"
            and next_status == "DONE"
            and "--require-release" in task_verify_cmd
        )
        if provisional_done:
            _set_task_fields_in_yaml(tasks_path, active_task_id, status=next_status)
        if run_verify:
            vrc = _PROTO.cmd_run_verify(repo_root, task_id=active_task_id, goal_id=eff_goal_id, owner=active_owner, fencing_token=active_epoch)
            if vrc != 0:
                if provisional_done:
                    tasks_path.write_text(old_tasks_raw, encoding="utf-8")
                return _emit(False, {"errors": [f"ACCEPT_VERIFY_FAILED: verify_cmd failed for {active_task_id} (exit={vrc})"]}, 1)
        if not provisional_done:
            _set_task_fields_in_yaml(tasks_path, active_task_id, status=next_status)
        if active_task_id == "T999" and next_status == "DONE":
            mark_goal_accepted = True
        if next_status == "DONE":
            accept_action = "review_pass" if old_task_status == "IN_REVIEW" else "implement"
            accept_verify_exit = 0
        else:
            accept_action = "blocked"
            accept_verify_exit = 1
        ev = {
            "ts": now_iso,
            "node": owner,
            "epoch": active_epoch,
            "task_id": active_task_id,
            "action": accept_action,
            "commit": head_sha[:12],
            "verify_exit": accept_verify_exit,
            "evidence_refs": norm["evidence_refs"],
            "summary": norm["summary"],
        }
        if active_task_id in {"T001", "T998", "T999"} and accept_action == "implement" and _is_independent_meta_session():
            ev["single_pass_independent"] = True
        if norm.get("worker_session_id"):
            ev["worker_session_id"] = norm["worker_session_id"]
        if norm.get("isolation_mode"):
            ev["isolation_mode"] = norm["isolation_mode"]
        with open(prog_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        _append_handoff_note(repo_root, active_task_id, owner, active_epoch, dtype, norm["summary"], norm["handoff_notes"], goal_id=eff_goal_id)

    if unlock:
        urc = _PROTO.cmd_unlock(repo_root, write_commit_msg=None)
        if urc != 0:
            return _emit(False, {"errors": [f"UNLOCK_FAILED: proto.py unlock failed (exit={urc})"]}, 1)
    if write_commit_msg is not None:
        write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
        unit_lbl = f"{eff_goal_id}/{active_task_id}" if eff_goal_id else active_task_id
        msg_summary = norm.get("summary") or f"deliver {dtype}"
        write_commit_msg.write_text(
            f"forge({dtype}): {unit_lbl} [epoch={active_epoch}] ({effective_verdict})\n\n{msg_summary}\n",
            encoding="utf-8",
        )

    if mark_goal_accepted and coordination.is_unified_state(repo_root) and deliv_goal_id:
        coord_doc = coordination._ensure_coord_defaults(coordination.load_coordination(repo_root))
        if deliv_goal_id in coord_doc["active_goals"] and isinstance(coord_doc["active_goals"][deliv_goal_id], dict):
            coord_doc["active_goals"][deliv_goal_id]["status"] = "ACCEPTED"
            coordination.save_coordination(repo_root, coord_doc)

    emit_payload: dict[str, Any] = {
        "task_id": active_task_id,
        "owner": owner,
        "epoch": active_epoch,
        "delivery_type": dtype,
        "verdict": norm["verdict"],
        "effective_verdict": effective_verdict,
        "blocking": is_blocking_review,
        "unlocked": bool(unlock),
        "summary": norm["summary"],
    }
    if applied_plan_update is not None:
        emit_payload["plan_updates_applied"] = applied_plan_update
    if t998_reconvergence_required:
        emit_payload["reconvergence_required"] = True
        emit_payload["next_status"] = "TODO"
    return _emit(True, emit_payload, 0)

def _verify_delivery_fact(
    repo_root: Path,
    *,
    resolved_gid: str,
    goal_rel: str,
    clean_merge_sha: str,
    fetch: bool = True,
    is_unified: bool = False,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Verify actual delivery of candidate/HEAD on authoritative default_branch (U6M6-C1)."""
    authority = hosting.detect_git_authority(repo_root, config=_PROTO.load_config(repo_root))
    remote = str(authority.get("remote") or "origin").strip() or "origin"
    default_branch = str(authority.get("default_branch") or "main").strip() or "main"
    has_remote = bool(authority.get("has_remote"))
    delivery_provider = str(authority.get("provider") or "none").strip() or "none"

    if has_remote:
        delivery_ref = f"refs/remotes/{remote}/{default_branch}"
        if fetch:
            refspec = f"+refs/heads/{default_branch}:{delivery_ref}"
            fetch_proc = subprocess.run(
                ["git", "fetch", "--no-tags", remote, refspec],
                cwd=repo_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if fetch_proc.returncode != 0:
                err_detail = (fetch_proc.stderr or fetch_proc.stdout or "").strip()
                return None, [
                    f"DELIVERY_FETCH_FAILED: Failed to fetch {default_branch!r} from remote {remote!r}: {err_detail}"
                ]
    else:
        delivery_ref = f"refs/heads/{default_branch}"

    ref_proc = subprocess.run(
        ["git", "rev-parse", "--verify", f"{delivery_ref}^{{commit}}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if ref_proc.returncode != 0 or not ref_proc.stdout.strip():
        return None, [
            f"DELIVERY_REF_UNAVAILABLE: Authoritative delivery ref {delivery_ref!r} does not resolve to a commit."
        ]
    default_head_sha = ref_proc.stdout.strip()

    resolved_merge_sha = ""
    if clean_merge_sha:
        m_proc = subprocess.run(
            ["git", "rev-parse", "--verify", f"{clean_merge_sha}^{{commit}}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if m_proc.returncode != 0 or not m_proc.stdout.strip():
            return None, [
                f"MERGE_SHA_NOT_ON_DEFAULT_BRANCH: --merge-sha {clean_merge_sha!r} is not a valid commit."
            ]
        resolved_merge_sha = m_proc.stdout.strip()
        anc_proc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", resolved_merge_sha, default_head_sha],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if anc_proc.returncode != 0:
            return None, [
                f"MERGE_SHA_NOT_ON_DEFAULT_BRANCH: --merge-sha {resolved_merge_sha[:12]} is not an ancestor of "
                f"{delivery_ref} ({default_head_sha[:12]})."
            ]

    target_sha = resolved_merge_sha or default_head_sha

    def _is_ancestor(anc_sha: str, desc_sha: str) -> bool:
        if not anc_sha or not desc_sha:
            return False
        p = subprocess.run(
            ["git", "merge-base", "--is-ancestor", anc_sha, desc_sha],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        return p.returncode == 0

    def _release_record_at_ref(ref_sha: str, rel_paths: list[str], expected_gid: str) -> dict[str, Any] | None:
        for rp in rel_paths:
            sp = subprocess.run(
                ["git", "show", f"{ref_sha}:{rp}"],
                cwd=repo_root,
                capture_output=True,
                check=False,
            )
            if sp.returncode != 0:
                continue
            try:
                doc = json.loads(sp.stdout.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if isinstance(doc, dict) and str(doc.get("goal_id") or "").strip() == expected_gid:
                return doc
        return None

    release_path = repo_root / goal_rel / "RELEASE.json"
    if release_path.is_file() and not release_path.is_symlink():
        try:
            release_rec = _PROTO._release_record(repo_root, "RELEASE.json", goal_id=resolved_gid if is_unified else None)
        except (OSError, ValueError) as exc:
            return None, [f"DELIVERY_NOT_CONFIRMED: Unable to read RELEASE.json: {exc}"]
        candidate_sha = str(release_rec.get("candidate") or "").strip()
        cand_digest = ""
        if candidate_sha:
            try:
                cand_digest = _PROTO._product_tree_digest_at_ref(repo_root, candidate_sha)
            except (ValueError, RuntimeError):
                cand_digest = ""
        if not cand_digest:
            cand_digest = str(release_rec.get("product_tree_digest") or "").strip()

        delivery_verification = ""
        if candidate_sha and _is_ancestor(candidate_sha, target_sha):
            delivery_verification = "ancestry"
        elif cand_digest:
            try:
                target_digest = _PROTO._product_tree_digest_at_ref(repo_root, target_sha)
            except (ValueError, RuntimeError):
                target_digest = ""
            if target_digest and target_digest == cand_digest:
                rel_candidates = [f"{goal_rel}/RELEASE.json"]
                if resolved_gid:
                    rel_candidates.append(f".agents/archive/{resolved_gid}/RELEASE.json")
                target_rel = _release_record_at_ref(target_sha, rel_candidates, resolved_gid)
                if (
                    isinstance(target_rel, dict)
                    and str(target_rel.get("goal_id") or "").strip() == resolved_gid
                    and target_rel.get("verdict") == "PASS"
                    and target_rel.get("accepted") is True
                    and str(target_rel.get("product_tree_digest") or "").strip() == cand_digest
                ):
                    delivery_verification = "tree_digest_and_release_record"

        if not delivery_verification:
            return None, [
                f"DELIVERY_NOT_CONFIRMED: Candidate {candidate_sha[:12] or '(missing)'} for goal {resolved_gid!r} "
                f"is not confirmed landed on {delivery_ref} ({target_sha[:12]}) via ancestry or matching "
                f"product_tree_digest + accepted RELEASE.json."
            ]
    else:
        # acceptance_mode == "none" (no RELEASE.json): require HEAD ancestry on target_sha, or
        # squash-merge proof where head_digest == target_digest AND head_digest != merge_base_digest
        # (blocking false confirmation for undelivered .agents/-only or unchanged goals).
        head_sha = _PROTO._current_head_sha(repo_root)
        delivery_verification = ""
        if _is_ancestor(head_sha, target_sha):
            delivery_verification = "ancestry"
        else:
            mb_proc = subprocess.run(
                ["git", "merge-base", head_sha, target_sha],
                cwd=repo_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            mb_sha = mb_proc.stdout.strip() if mb_proc.returncode == 0 else ""
            if mb_sha:
                try:
                    head_digest = _PROTO._product_tree_digest_at_ref(repo_root, head_sha)
                    target_digest = _PROTO._product_tree_digest_at_ref(repo_root, target_sha)
                    mb_digest = _PROTO._product_tree_digest_at_ref(repo_root, mb_sha)
                except (ValueError, RuntimeError):
                    head_digest, target_digest, mb_digest = "", "", ""
                if (
                    head_digest
                    and target_digest
                    and mb_digest
                    and head_digest == target_digest
                    and head_digest != mb_digest
                ):
                    delivery_verification = "tree_digest"
        if not delivery_verification:
            return None, [
                f"DELIVERY_NOT_CONFIRMED: HEAD {head_sha[:12]} for goal {resolved_gid!r} "
                f"is not confirmed landed on {delivery_ref} ({target_sha[:12]})."
            ]

    return {
        "delivery_ref": delivery_ref,
        "delivery_sha": target_sha,
        "delivery_provider": delivery_provider,
        "delivery_verification": delivery_verification,
    }, []
