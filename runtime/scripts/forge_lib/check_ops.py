"""Hard invariant checks, verify-diff, post-release archive merge check, verify-history."""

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
    from . import auto_exec, branch_ops, config_policy, coordination, gates_ops, hosting, research_evidence, state_store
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
    branch_ops = _load_sibling('branch_ops')
    branch_ops = _load_sibling('branch_ops')
    config_policy = _load_sibling('config_policy')
    coordination = _load_sibling('coordination')
    gates_ops = _load_sibling('gates_ops')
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


def _release_task_errors(
    repo_root: Path,
    parsed: dict[str, Any],
    *,
    require: bool = False,
    require_verify_proof: bool = True,
) -> list[str]:
    parsed_gid = str(parsed.get("goal_id", "")).strip() or None
    gate = next((task for task in parsed.get("tasks", []) if task.get("id") == "T999"), None)
    if gate is None:
        if require or (_PROTO._resolve_goal_dir(repo_root, goal_id=parsed_gid) / "ACCEPTANCE.json").exists():
            return ["release: current Goal requires a T999 task"]
        return []
    status = gate.get("status")
    if status == "DEFERRED" or (require and status != "DONE"):
        return ["release: T999 must be DONE with valid target-environment evidence"]
    if status == "DONE":
        rel_errs = list(
            _PROTO.check_release(
                repo_root,
                str(parsed.get("goal_id", "")),
                parsed_tasks=parsed,
                require_verify_proof=require_verify_proof,
            )
        )
        # V6B1R1-C3: Reject any RELEASE.json evidence artifact invalidated by user goal revision
        rel_gid = str(parsed.get("goal_id", "")).strip()
        rel_path = _PROTO._resolve_goal_dir(repo_root, goal_id=rel_gid or None) / "RELEASE.json"
        if rel_gid and rel_path.is_file():
            try:
                from . import intent_control as _ic_rel

                rel_doc = json.loads(rel_path.read_text(encoding="utf-8"))
                for ob_id, ob_val in (rel_doc.get("results") or {}).items():
                    if not isinstance(ob_val, dict):
                        continue
                    ok_ev, ev_err = _ic_rel.check_invalidated_evidence(
                        repo_root,
                        rel_gid,
                        artifact_rel=str(ob_val.get("artifact") or ""),
                        artifact_sha256=str(ob_val.get("sha256") or ""),
                    )
                    if not ok_ev:
                        rel_errs.append(f"release: {ob_id}: {ev_err}")
            except (OSError, ValueError, TypeError) as exc:
                rel_errs.append(f"release: invalidated-evidence check failed: {exc}")
        return rel_errs
    return []

def _task_ancestors(task_map: dict[str, dict[str, Any]], start_id: str) -> set[str]:
    seen: set[str] = set()
    stack = list(task_map[start_id].get("depends_on") or [])
    while stack:
        dep = stack.pop()
        if dep in task_map and dep not in seen:
            seen.add(dep)
            stack.extend(task_map[dep].get("depends_on") or [])
    return seen

def _task_scopes_acceptance(task_obj: dict[str, Any], goal_rel: str) -> bool:
    """Return True iff task_obj write_scope matches ACCEPTANCE.json for this Goal."""
    g_prefix = goal_rel.rstrip("/")
    targets = {".agents/current/ACCEPTANCE.json"}
    if g_prefix:
        targets.add(f"{g_prefix}/ACCEPTANCE.json")
    return any(
        _PROTO._matches_glob(target, str(entry))
        for entry in (task_obj.get("write_scope") or [])
        for target in targets
    )

def check_invariants(
    repo_root: Path,
    *,
    strict_lock: bool = False,
    strict_soft_caps: bool = False,
    require_release: bool = False,
    allow_pending_release_task: bool = False,
    require_verify_proof: bool = True,
) -> list[str]:
    """Blocking invariant checks across lock.json, TASKS.yaml, and PROGRESS.jsonl.

    Empirical soft caps (DECISIONS.md line count, review_rounds threshold) emit
    non-blocking warnings by default so they never override effective delivery.
    """
    cfg = _PROTO.load_config(repo_root)["protocol"]
    errors: list[str] = []

    is_unified = coordination.is_unified_state(repo_root)
    goal_dir = _PROTO._resolve_goal_dir(repo_root)
    goal_rel = _PROTO._resolve_goal_rel(repo_root)
    lock_path = repo_root / ".agents/lock.json"
    tasks_path = goal_dir / "TASKS.yaml"

    lock: dict[str, Any] = {}
    if is_unified:
        # Unified v0.5 state invariant: zero dual-state + valid coordination.json
        if lock_path.exists() or (repo_root / ".agents/current").exists():
            errors.append(
                "DUAL_STATE_DETECTED: .agents/coordination.json coexists with legacy .agents/lock.json or .agents/current/"
            )
        coord_path = repo_root / coordination.COORDINATION_REL
        try:
            coord_raw = json.loads(coord_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f".agents/coordination.json: invalid JSON ({exc})")
            coord_raw = {}
        if isinstance(coord_raw, dict) and coord_raw:
            if coord_raw.get("schema_version") != 1:
                errors.append(".agents/coordination.json: schema_version must be 1")
            ft = coord_raw.get("fencing_token")
            if not isinstance(ft, int) or isinstance(ft, bool) or ft < 0:
                errors.append(".agents/coordination.json: fencing_token must be non-negative int")
            mc = coord_raw.get("max_concurrency", 1)
            if not isinstance(mc, int) or isinstance(mc, bool) or mc < 1:
                errors.append(".agents/coordination.json: max_concurrency must be >= 1")
            lock, _ = _PROTO._load_lock_state(repo_root)
    else:
        # 1. Legacy lock.json (hard invariant whenever .agents/current/TASKS.yaml exists)
        if tasks_path.is_file() and not lock_path.is_file():
            errors.append(".agents/lock.json: missing while .agents/current/TASKS.yaml exists")

        if lock_path.is_file():
            try:
                lock = json.loads(lock_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                errors.append(f".agents/lock.json: invalid JSON ({exc})")
                lock = {}
            if lock:
                if lock.get("schema_version") != 2:
                    errors.append(".agents/lock.json: schema_version must be 2")
                status = str(lock.get("status", ""))
                if status not in _PROTO.VALID_LOCK_STATUSES:
                    errors.append(f".agents/lock.json: invalid status {status!r}")
                if not isinstance(lock.get("fencing_token"), int) or lock["fencing_token"] < 0:
                    errors.append(".agents/lock.json: fencing_token must be non-negative int")
                if status == "locked":
                    tid = str(lock.get("task_id", "")).strip()
                    if not tid:
                        errors.append(".agents/lock.json: active locked lease missing task_id")
                    elif tid == "acquiring":
                        if strict_lock:
                            errors.append(
                                ".agents/lock.json: active locked lease must not use legacy 'acquiring' placeholder"
                            )
                        else:
                            print(
                                "[proto] WARN: legacy task_id='acquiring' detected; "
                                "active slots should pass concrete task_id."
                            )
                    if not str(lock.get("owner", "")).strip():
                        errors.append(".agents/lock.json: active locked lease missing owner")
                    if _PROTO._parse_iso_utc(str(lock.get("expire_at", ""))) is None:
                        errors.append(".agents/lock.json: active locked lease has invalid expire_at")
                elif status == "releasing":
                    if _PROTO._parse_iso_utc(str(lock.get("expire_at", ""))) is None:
                        errors.append(".agents/lock.json: releasing lease has invalid/missing expire_at")

    # 2. TASKS.yaml
    if tasks_path.is_file():
        parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
        tasks: list[dict[str, Any]] = parsed.get("tasks", [])
        has_release_task = any(task.get("id") == "T999" for task in tasks)
        releasing = has_release_task and lock.get("status") in {"releasing", "completed"}
        dormant_halted = lock.get("status") == "halted" and not tasks and not require_release
        if dormant_halted:
            if (goal_dir / "ACCEPTANCE.json").exists():
                errors.append(
                    f"{goal_rel}/ACCEPTANCE.json: archive previous Goal's ACCEPTANCE.json "
                    "before resetting TASKS.yaml to empty in halted state"
                )
        else:
            rel_inv_errs = _release_task_errors(
                repo_root,
                parsed,
                require=require_release or releasing,
                require_verify_proof=require_verify_proof,
            )
            if allow_pending_release_task and require_release and not releasing:
                rel_inv_errs = [
                    e for e in rel_inv_errs
                    if "T999 must be DONE" not in e and "unfinished tasks" not in e
                ]
            errors.extend(rel_inv_errs)
        if (require_release or releasing) and any(
            task.get("status") not in {"DONE", "DEFERRED"}
            and not (allow_pending_release_task and require_release and not releasing and task.get("id") == "T999")
            for task in tasks
        ):
            errors.append("release: current Goal still has unfinished tasks")
        if not tasks and not dormant_halted:
            errors.append(f"{goal_rel}/TASKS.yaml: contains no tasks")
        seen_ids: set[str] = set()
        task_map: dict[str, dict[str, Any]] = {}
        max_fail = int(cfg["max_fail_count"])
        max_rev = int(cfg["max_review_rounds"])
        for t in tasks:
            tid = str(t.get("id", "")).strip()
            if not tid:
                errors.append(f"{goal_rel}/TASKS.yaml: task missing id")
                continue
            if tid in seen_ids:
                errors.append(f"{goal_rel}/TASKS.yaml: duplicate task id {tid!r}")
            seen_ids.add(tid)
            task_map[tid] = t
            st = str(t.get("status", ""))
            if st not in _PROTO.VALID_TASK_STATUSES:
                errors.append(f"{goal_rel}/TASKS.yaml: task {tid} has invalid status {st!r}")
            fc = t.get("fail_count", 0)
            rr = t.get("review_rounds", 0)
            if not isinstance(fc, int) or fc < 0:
                errors.append(f"{goal_rel}/TASKS.yaml: task {tid} invalid fail_count {fc!r}")
            elif fc >= max_fail and st in {"TODO", "IN_PROGRESS"}:
                errors.append(
                    f"{goal_rel}/TASKS.yaml: task {tid} fail_count={fc} >= {max_fail} must be BLOCKED (not {st})"
                )
            if not isinstance(rr, int) or rr < 0:
                errors.append(
                    f"{goal_rel}/TASKS.yaml: task {tid} invalid review_rounds {rr!r}"
                )
            elif rr > max_rev:
                msg = (
                    f"{goal_rel}/TASKS.yaml: task {tid} review_rounds={rr} exceeds soft threshold {max_rev} "
                    "(never auto-pass real blockers; prioritize autonomous fix/re-scope, or set BLOCKED if unresolvable)"
                )
                if strict_soft_caps:
                    errors.append(msg)
                else:
                    print(f"[proto] WARN: {msg}")

        # Dependency existence + DAG cycle check (3-color DFS)
        for tid, t in task_map.items():
            for dep in t.get("depends_on") or []:
                if dep not in task_map:
                    errors.append(
                        f"{goal_rel}/TASKS.yaml: task {tid} depends on unknown task {dep!r}"
                    )

        color: dict[str, int] = {}

        def _dfs(node: str) -> bool:
            color[node] = 1
            for dep in task_map[node].get("depends_on") or []:
                if dep not in task_map:
                    continue
                c = color.get(dep, 0)
                if c == 1:
                    return True
                if c == 0 and _dfs(dep):
                    return True
            color[node] = 2
            return False

        for tid in task_map:
            if color.get(tid, 0) == 0 and _dfs(tid):
                errors.append(
                    f"{goal_rel}/TASKS.yaml: dependency cycle detected involving {tid}"
                )
                break
        else:
            combined_dag = coordination.detect_dag_cycles(tasks)
            if not combined_dag["ok"]:
                errors.append(
                    f"{goal_rel}/TASKS.yaml: DAG_CYCLE_DETECTED across depends_on/artifact_deps: {combined_dag['cycle']}"
                )

        # Kickoff review non-bypass: when T001 scopes ACCEPTANCE.json, every functional task
        # must transitively depend on T001 (rolling-wave tasks can depend on T001 or any downstream task).
        t001 = task_map.get("T001")
        if t001 and _task_scopes_acceptance(t001, goal_rel):
            if str(t001.get("status") or "") == "DONE" and not (goal_dir / "ACCEPTANCE.json").is_file():
                errors.append(
                    "MISSING_ACCEPTANCE_BASELINE: T001 is DONE without ACCEPTANCE.json"
                )

            def _depends_on_t001(start_id: str) -> bool:
                seen: set[str] = set()
                stack = list(task_map[start_id].get("depends_on") or [])
                while stack:
                    dep = stack.pop()
                    if dep == "T001":
                        return True
                    if dep in task_map and dep not in seen:
                        seen.add(dep)
                        stack.extend(task_map[dep].get("depends_on") or [])
                return False

            for tid in task_map:
                if tid in {"T000", "T001", "T998", "T999"}:
                    continue
                if not _depends_on_t001(tid):
                    errors.append(
                        f"{goal_rel}/TASKS.yaml: functional task {tid} must transitively depend on T001 kickoff review"
                    )

        # Hard invariant (U6M8-C2): no DONE task may have an unfinished dependency.
        for tid, t in task_map.items():
            if str(t.get("status") or "") != "DONE":
                continue
            for dep in t.get("depends_on") or []:
                if dep in task_map:
                    dep_status = str(task_map[dep].get("status") or "")
                    if dep_status not in {"DONE", "DEFERRED"}:
                        errors.append(
                            f"PREMATURE_DONE_WITH_UNMET_DEPENDENCY: task {tid} is DONE while dependency {dep} is {dep_status}"
                        )

        # T998 -> T999 convergence-before-release ordering invariant
        if "T998" in task_map and "T999" in task_map:
            t998_ancestors = _task_ancestors(task_map, "T998")
            t999_ancestors = _task_ancestors(task_map, "T999")
            if "T999" in t998_ancestors:
                errors.append(
                    f"{goal_rel}/TASKS.yaml: T998 must not depend on T999 "
                    "(convergence audit must precede release validation)"
                )
            if "T998" not in t999_ancestors:
                errors.append(
                    f"{goal_rel}/TASKS.yaml: T999 must depend on T998 directly or transitively "
                    "(convergence audit must precede release validation)"
                )

    elif require_release or lock.get("status") in {"releasing", "completed"}:
        errors.append("release: missing TASKS.yaml")

    # 3. DECISIONS.md soft line cap (advisory by default so doc length never blocks valid delivery)
    decisions_path = goal_dir / "DECISIONS.md"
    if decisions_path.is_file():
        line_count = len(decisions_path.read_text(encoding="utf-8").splitlines())
        max_lines = int(cfg["max_decisions_lines"])
        if line_count > max_lines:
            msg = (
                f"{goal_rel}/DECISIONS.md: {line_count} lines exceeds soft cap of {max_lines} lines "
                "(consider pruning obsolete notes)"
            )
            if strict_soft_caps:
                errors.append(msg)
            else:
                print(f"[proto] WARN: {msg}")

    # 4. PROGRESS.jsonl format + contradictory review verdict invariant (hard invariant)
    progress_path = goal_dir / "PROGRESS.jsonl"
    if progress_path.is_file():
        prog_parsed: list[dict[str, Any]] = []
        for lineno, raw in enumerate(
            progress_path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if not raw.strip():
                continue
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError as exc:
                errors.append(f"{goal_rel}/PROGRESS.jsonl:{lineno}: invalid JSON ({exc})")
                continue
            missing = _PROTO.REQUIRED_PROGRESS_KEYS - set(entry.keys())
            if missing:
                errors.append(
                    f"{goal_rel}/PROGRESS.jsonl:{lineno}: missing keys {sorted(missing)}"
                )
            act = entry.get("action")
            if act not in _PROTO.VALID_PROGRESS_ACTIONS:
                errors.append(
                    f"{goal_rel}/PROGRESS.jsonl:{lineno}: invalid action {act!r}"
                )
            prog_parsed.append(entry)

        if tasks_path.is_file():
            latest_review_by_task: dict[str, dict[str, Any]] = {}
            for ev in prog_parsed:
                ev_tid = str(ev.get("task_id") or "").strip()
                if ev_tid and ev.get("action") in {"review_pass", "review_reject"}:
                    latest_review_by_task[ev_tid] = ev
            parsed_for_rev = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
            for t in parsed_for_rev.get("tasks", []):
                tid = str(t.get("id") or "").strip()
                if str(t.get("status") or "") != "DONE" or tid not in latest_review_by_task:
                    continue
                last_rev = latest_review_by_task[tid]
                rg = last_rev.get("review_grading") if isinstance(last_rev.get("review_grading"), dict) else {}
                if last_rev.get("action") == "review_reject" or bool(rg.get("blocking")):
                    errors.append(
                        f"CONTRADICTORY_REVIEW_VERDICT: {goal_rel}/TASKS.yaml task {tid} is DONE "
                        f"but its latest review entry in PROGRESS.jsonl is blocking "
                        f"(action={last_rev.get('action')!r}, epoch={last_rev.get('epoch')})"
                    )

    # 5. Mandatory release-gate anti-piggyback enforcement when require_release=True (wf0ew6 M1.3)
    if require_release and coordination.is_unified_state(repo_root):
        _coord_rel = coordination.load_coordination(repo_root)
        _cur_gids_rel = coordination.state_store.list_current_goal_ids(_coord_rel)
        if len(_cur_gids_rel) > 1:
            errors.append(
                f"release-gate: MULTIPLE_CURRENT_GOALS {_cur_gids_rel} on single branch; cannot pass require_release"
            )
        elif not _cur_gids_rel:
            errors.append(
                "release-gate: NO_CURRENT_GOAL in coordination.json; empty/PAUSED-only state cannot satisfy require_release"
            )
        else:
            _rgid_cur = _cur_gids_rel[0]
            _pb = coordination.check_release_piggyback(
                repo_root,
                target_goals=[_rgid_cur],
            )
            if isinstance(_pb, dict) and not _pb.get("ok"):
                _pb_code = str(_pb.get("code") or "RELEASE_GATE_FAILED")
                _pb_err = str(_pb.get("error") or _pb.get("reason") or _pb_code)
                if _pb_code in {"UNACCEPTED_GOAL_PIGGYBACK", "CANDIDATE_NOT_REVERIFIED"}:
                    errors.append(f"release-gate ({_pb_code}): {_pb_err}")

    return errors

def _resolve_base_ref(repo_root: Path, base_ref: str) -> str:
    if base_ref != "auto":
        return base_ref
    if _PROTO._has_lock_state(repo_root):
        try:
            lock, _ = _PROTO._load_lock_state(repo_root)
            base_sha = str(lock.get("base_sha", "")).strip()
            if base_sha:
                chk = subprocess.run(
                    ["git", "rev-parse", "--verify", base_sha],
                    cwd=repo_root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                if chk.returncode == 0:
                    return base_sha
        except (OSError, json.JSONDecodeError):
            pass
    return "HEAD"

def _goal_clauses(goal: str) -> dict[str, str]:
    """Read numbered clauses as Markdown list entries, including continuation lines."""
    clauses: dict[str, str] = {}
    # Match each numbered list entry without consuming unrelated list items.
    entries = re.split(r"(?m)^(?=[ \t]*[-*#]+[ \t]+)", goal)
    for entry in entries:
        first = entry.split("\n", 1)[0]
        if not re.match(r"^[ \t]*[-*][ \t]+", first):
            continue
        clause = re.search(r"\b[A-Z][A-Z0-9]*\d+-C\d+\b", first)
        if clause:
            clauses[clause[0]] = " ".join(entry.split())
    return clauses

def _progress_entries(text: str) -> list[dict[str, Any]]:
    entries = []
    for raw in text.splitlines():
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries

def _baseline_transition(
    old_baseline: str,
    new_baseline: str,
    old_goal: str,
    new_goal: str,
    old_tasks: dict[str, Any],
    new_tasks: dict[str, Any],
    *,
    goal_rel: str = ".agents/current",
) -> tuple[list[str], str | None]:
    g_prefix = goal_rel.rstrip("/")
    path = f"{g_prefix}/ACCEPTANCE.json"
    if old_baseline == new_baseline and _goal_clauses(old_goal) == _goal_clauses(new_goal):
        return [], None
    if old_baseline and not new_baseline:
        return ["baseline: cannot remove the active acceptance baseline"], None
    if not new_baseline:
        if "T999" in old_tasks and _goal_clauses(old_goal) != _goal_clauses(new_goal):
            return ["baseline: revise the numbered Goal and its acceptance baseline in the same reviewed change"], None
        return [], None
    try:
        old = json.loads(old_baseline)["obligations"] if old_baseline else {}
        new = json.loads(new_baseline)["obligations"]
        if not isinstance(old, dict) or not isinstance(new, dict):
            raise ValueError("obligations must be objects")
    except (TypeError, KeyError, ValueError) as exc:
        return [f"baseline: {exc}"], None

    errors = []
    old_clauses, new_clauses = _goal_clauses(old_goal), _goal_clauses(new_goal)
    authority = {
        match.strip()
        for match in re.findall(r"(?m)^- Acceptance authorization: (.+)$", new_goal)
    }
    semantic = ("criterion", "environment", "applicability", "independent", "refines")
    affected = set(old) | set(new) | set(old_clauses) | set(new_clauses)
    for key in sorted(affected):
        previous, proposed = old.get(key, {}), new.get(key, {})
        if not isinstance(previous, dict) or not isinstance(proposed, dict):
            errors.append(f"baseline: {key} must be an obligation object")
            continue
        if not old_baseline and not old_clauses:
            continue
        new_source = proposed.get("refines", key)
        old_source = previous.get("refines", key) if key in old else new_source
        if not isinstance(old_source, str) or not isinstance(new_source, str):
            errors.append(f"baseline: {key} has an invalid refines reference")
            continue
        source_changed = old_clauses.get(old_source) != new_clauses.get(new_source)
        if not old_baseline and key in old_clauses and key in new:
            if proposed.get("environment") == "CONTROLLED" and "[CONTROLLED]" not in new_clauses.get(key, ""):
                errors.append(f"baseline: initial CONTROLLED environment for {key} must be explicit in the Goal")
            if proposed.get("applicability") == "NOT_APPLICABLE" and "[NOT_APPLICABLE]" not in new_clauses.get(key, ""):
                errors.append(f"baseline: initial non-applicability for {key} must be explicit in the Goal")
        if not old_baseline and key in old_clauses and key not in new:
            errors.append(f"baseline: initial baseline must cover {key}")
            continue
        if old_baseline and not source_changed and key in old_clauses and key not in new:
            errors.append(f"baseline: cannot remove {key} while its Goal clause remains")
            continue

        if key in new and key not in new_clauses and new_source not in new_clauses:
            errors.append(f"baseline: {key} must reference a numbered Goal clause")
        added_refinement = key not in old and key not in new_clauses and new_source in new_clauses
        if added_refinement and proposed.get("applicability") != "REQUIRED":
            errors.append(f"baseline: refinement {key} must add a required check")
        changed = key in old and (
            key not in new or any(previous.get(field) != proposed.get(field) for field in semantic)
            or (previous.get("reason"), previous.get("authority_ref"))
            != (proposed.get("reason"), proposed.get("authority_ref"))
        )
        needs_authority = source_changed or changed or (
            not added_refinement and key in new and proposed.get("applicability") == "NOT_APPLICABLE"
            and key not in old
        )
        if needs_authority:
            # A removed obligation has no record left to carry the reference.
            ref = proposed.get("authority_ref") if key in new else next(iter(authority), None)
            if not _PROTO._release_text(ref) or ref not in authority or ((key in old or key in old_clauses) and not source_changed):
                errors.append(f"baseline: changing product obligation {key} requires a revised Goal clause and matching authorization")

    reviewers = []
    for tid, task in old_tasks.items():
        scope = task.get("write_scope") or []
        needed = [path]
        if old_goal != new_goal:
            needed.append(f"{g_prefix}/GOAL.md")
        if (
            task.get("status") in {"TODO", "IN_PROGRESS"}
            and new_tasks.get(tid, {}).get("status") == "IN_REVIEW"
            and all(any(_PROTO._matches_glob(item, entry) for entry in scope) for item in needed)
        ):
            reviewers.append(tid)
    if not old_baseline and not old_tasks and not old_clauses:
        return errors, None
    if len(reviewers) != 1:
        errors.append("baseline: use one pre-scoped task and submit the change as IN_REVIEW")
        return errors, None
    return errors, reviewers[0]

def _is_owner_independent_for_meta_task(
    tid: str,
    owner: str,
    prior_entries: list[dict[str, Any]],
    *,
    worker_session_id: str = "",
) -> bool:
    """Return True iff owner & session are independent of prior authors for meta-task single-pass sign-off."""
    if tid not in {"T001", "T998", "T999"}:
        return False
    cur_owner = str(owner or "").strip()
    cur_sid = str(worker_session_id or "").strip()
    if not cur_owner:
        return False

    def _conflicts(ev: dict[str, Any]) -> bool:
        prev_node = str(ev.get("node") or "").strip()
        if auto_exec.is_same_logical_owner(prev_node, cur_owner):
            return True
        prev_sid = str(ev.get("worker_session_id") or "").strip()
        if cur_sid and prev_sid and cur_sid == prev_sid:
            return True
        return False

    for ev in prior_entries:
        if ev.get("task_id") == tid and ev.get("action") in {"implement", "review_fix"}:
            if _conflicts(ev):
                return False
    if tid == "T001":
        for ev in reversed(prior_entries):
            if ev.get("task_id") == "T000" and ev.get("action") in {"implement", "review_fix"}:
                if _conflicts(ev):
                    return False
                break
    elif tid in {"T998", "T999"}:
        for ev in prior_entries:
            prev_tid = str(ev.get("task_id") or "").strip()
            if prev_tid not in {"T000", "T001", "T998", "T999"} and ev.get("action") in {"implement", "review_fix"}:
                if _conflicts(ev):
                    return False
    return True

def verify_diff(
    repo_root: Path,
    *,
    base_ref: str,
    task_id: str | None = None,
    strict_scope: bool = False,
    target_ref: str | None = None,
    baseline_proposals: dict[str, str] | None = None,
    require_verify_proof: bool = True,
) -> list[str]:
    """Blocking transition audit comparing current working tree/HEAD against `base_ref`."""
    full_cfg = _PROTO.load_config(repo_root)
    cfg = full_cfg["protocol"]
    errors: list[str] = []
    resolved_ref = _resolve_base_ref(repo_root, base_ref)

    ref_check = subprocess.run(
        ["git", "rev-parse", "--verify", resolved_ref],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if ref_check.returncode != 0:
        return [f"Invalid base_ref {resolved_ref!r}: {ref_check.stderr.strip()}"]

    # Recognize and strictly verify trusted delivery projection commits (`Forge-Delivery-Projection: v1`)
    # and idempotent archive-only follow-up commits (`Forge-Archive-Only: v1`) on `main`.
    _audit_ref = target_ref or "HEAD"
    if branch_ops.is_delivery_projection_commit(repo_root, _audit_ref):
        _pv = branch_ops.verify_delivery_projection(repo_root, _audit_ref, expected_base_ref=resolved_ref)
        return [] if _pv.get("ok") else list(_pv.get("errors") or ["PROJECTION_VERIFICATION_FAILED"])
    _head_msg_p = _PROTO._release_git(repo_root, "show", "-s", "--format=%B", _audit_ref)
    if _head_msg_p.returncode == 0:
        _tr = branch_ops.parse_projection_trailers(_head_msg_p.stdout.decode("utf-8", errors="replace"))
        if _tr.get("Forge-Archive-Only") == "v1":
            _ao = branch_ops.verify_archive_only_commit(repo_root, resolved_ref, _audit_ref)
            return [] if _ao.get("ok") else list(_ao.get("errors") or ["ARCHIVE_ONLY_VERIFICATION_FAILED"])

    diff_proc = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", resolved_ref, *([target_ref] if target_ref else []), "--"],
        cwd=repo_root,
        capture_output=True,
        check=True,
    )
    changed_files = {os.fsdecode(item) for item in diff_proc.stdout.split(b"\0") if item}
    if target_ref is None:
        raw_tmp_dir = (
            (full_cfg.get("paths") or {}).get("local_tmp_dir")
            if isinstance(full_cfg.get("paths"), dict)
            else None
        ) or full_cfg.get("local_tmp_dir") or ".tmp"
        tmp_norm = str(raw_tmp_dir).strip().replace("\\", "/")
        while tmp_norm.startswith("./"):
            tmp_norm = tmp_norm[2:]
        tmp_norm = tmp_norm.strip("/")
        tmp_prefix = f"{tmp_norm}/" if tmp_norm else ""

        untracked = _PROTO._release_git(repo_root, "ls-files", "--others", "--exclude-standard", "-z")
        if untracked.returncode:
            return ["Unable to list untracked files for transition audit"]
        for item in untracked.stdout.split(b"\0"):
            if not item:
                continue
            rel = os.fsdecode(item).replace("\\", "/")
            while rel.startswith("./"):
                rel = rel[2:]
            if tmp_norm and (rel == tmp_norm or rel.startswith(tmp_prefix)):
                continue
            if (
                rel.startswith("__pycache__/")
                or "/__pycache__/" in rel
                or rel.endswith((".pyc", ".pyo"))
            ):
                continue
            changed_files.add(rel)
    changed_files = sorted(changed_files)

    def read_file(path: str, ref: str | None) -> str:
        if ref is None:
            file = repo_root / path
            return file.read_text(encoding="utf-8") if file.is_file() else ""
        result = _PROTO._release_git(repo_root, "show", f"{ref}:{path}")
        return result.stdout.decode("utf-8") if result.returncode == 0 else ""

    def _ls_tree_paths(ref: str, prefix: str) -> list[str]:
        res = _PROTO._release_git(repo_root, "ls-tree", "-r", "--name-only", "-z", ref, "--", prefix)
        if res.returncode != 0:
            return []
        return [os.fsdecode(item) for item in res.stdout.split(b"\0") if item]

    def _read_bytes(path: str, ref: str | None) -> bytes | None:
        from . import coordination_digest

        if ref is None:
            fp = repo_root / path
            return coordination_digest.normalize_lf_bytes(fp.read_bytes(), path=fp) if fp.is_file() else None
        res = _PROTO._release_git(repo_root, "show", f"{ref}:{path}")
        return coordination_digest.normalize_lf_bytes(res.stdout, path=path) if res.returncode == 0 else None

    def _resolve_goal_prefix_at_ref(ref: str | None) -> str:
        # 1. Unified layout: check .agents/coordination.json active_goals first
        c_raw = read_file(coordination.COORDINATION_REL, ref)
        if c_raw:
            try:
                c_obj = json.loads(c_raw)
            except json.JSONDecodeError:
                c_obj = {}
            if isinstance(c_obj, dict):
                active_goals = c_obj.get("active_goals")
                if isinstance(active_goals, dict) and active_goals:
                    ordered = [
                        gid for gid in sorted(active_goals)
                        if isinstance(active_goals.get(gid), dict)
                        and str(active_goals[gid].get("status", "")).upper() == "ACTIVE"
                    ] + [
                        gid for gid in sorted(active_goals)
                        if not (
                            isinstance(active_goals.get(gid), dict)
                            and str(active_goals[gid].get("status", "")).upper() == "ACTIVE"
                        )
                    ]
                    for gid in ordered:
                        entry = active_goals.get(gid) if isinstance(active_goals.get(gid), dict) else {}
                        gdir = str(entry.get("goal_dir") or f"{coordination.GOALS_DIR_REL}/{gid}").rstrip("/") + "/"
                        if read_file(gdir + "TASKS.yaml", ref):
                            return gdir
        # 2. Check .agents/goals/<gid>/TASKS.yaml directly at ref
        if ref is None:
            goals_root = repo_root / coordination.GOALS_DIR_REL
            if goals_root.is_dir():
                for sub in sorted(p for p in goals_root.iterdir() if p.is_dir()):
                    if (sub / "TASKS.yaml").is_file():
                        return f"{coordination.GOALS_DIR_REL}/{sub.name}/"
        else:
            for gpath in sorted(_ls_tree_paths(ref, coordination.GOALS_DIR_REL)):
                if gpath.endswith("/TASKS.yaml"):
                    parts = gpath.split("/")
                    if len(parts) == 4 and parts[0] == ".agents" and parts[1] == "goals":
                        return f".agents/goals/{parts[2]}/"
        # 3. Fallback to legacy .agents/current/ if TASKS.yaml exists there at ref
        if read_file(".agents/current/TASKS.yaml", ref):
            return ".agents/current/"
        return ""

    def _read_coord_goals_at(ref_name: str | None) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        c_raw = read_file(coordination.COORDINATION_REL, ref_name)
        if not c_raw:
            return {}, {}
        try:
            c_obj = json.loads(c_raw)
        except json.JSONDecodeError:
            return {}, {}
        if not isinstance(c_obj, dict):
            return {}, {}
        ag = c_obj.get("active_goals")
        goals = {
            str(k): v for k, v in ag.items() if isinstance(v, dict)
        } if isinstance(ag, dict) else {}
        return goals, c_obj

    old_coord_goals, old_coord_obj = _read_coord_goals_at(resolved_ref)
    new_coord_goals, new_coord_obj = _read_coord_goals_at(target_ref)
    removed_coord_gids = sorted(set(old_coord_goals) - set(new_coord_goals))
    added_coord_gids = sorted(set(new_coord_goals) - set(old_coord_goals))
    retained_coord_gids = sorted(set(old_coord_goals) & set(new_coord_goals))

    is_multigoal_archive = bool(
        len(removed_coord_gids) == 1
        and not added_coord_gids
        and retained_coord_gids
        and any(f.startswith(".agents/archive/") for f in changed_files)
    )
    multigoal_archived_gid = removed_coord_gids[0] if is_multigoal_archive else ""

    if is_multigoal_archive:
        _arch_entry = old_coord_goals[multigoal_archived_gid]
        old_current = str(_arch_entry.get("goal_dir") or f"{coordination.GOALS_DIR_REL}/{multigoal_archived_gid}").rstrip("/") + "/"
        new_current = ""
        old_task_text = read_file(old_current + "TASKS.yaml", resolved_ref)
        new_task_text = 'goal_id: ""\ntasks: []\n'
    else:
        old_current = _resolve_goal_prefix_at_ref(resolved_ref)
        new_current = _resolve_goal_prefix_at_ref(target_ref)
        old_task_text = read_file(old_current + "TASKS.yaml", resolved_ref) if old_current else ""
        new_task_text = read_file(new_current + "TASKS.yaml", target_ref) if new_current else ""
    if not old_task_text:
        return errors
    if not new_task_text:
        is_unified_archive_candidate = bool(read_file(coordination.COORDINATION_REL, target_ref)) and any(
            f.startswith(".agents/archive/") for f in changed_files
        )
        if is_unified_archive_candidate:
            new_task_text = 'goal_id: ""\ntasks: []\n'
        else:
            if read_file(old_current + "ACCEPTANCE.json", resolved_ref):
                return ["baseline: cannot remove the active Goal and its task ledger"]
            return errors

    old_parsed = _PROTO.parse_tasks_yaml(old_task_text)
    new_parsed = _PROTO.parse_tasks_yaml(new_task_text)
    old_goal_id = str(old_parsed.get("goal_id", "")).strip()
    new_goal_id = str(new_parsed.get("goal_id", "")).strip()
    old_tasks = {t["id"]: t for t in old_parsed.get("tasks", [])}
    new_tasks = {t["id"]: t for t in new_parsed.get("tasks", [])}

    protected_docs = list(dict.fromkeys([
        *cfg["protected_docs"],
        *([old_current + "ACCEPTANCE.json"] if old_current else []),
        *([new_current + "ACCEPTANCE.json"] if new_current else []),
        ".agents/current/ACCEPTANCE.json",
        ".agents/config.json",
        ".agents/project-state.json",
    ]))
    doc_only_globs = list(cfg.get("doc_only_globs", _PROTO.DEFAULT_CONFIG["protocol"]["doc_only_globs"]))
    state_prefix = str(cfg["state_files_prefix"])

    existing_archive_paths = set(_ls_tree_paths(resolved_ref, ".agents/archive"))
    for f in changed_files:
        if f in existing_archive_paths:
            errors.append(f"archive: existing archived file {f!r} is read-only and cannot be modified or deleted")

    # Unified Goal archival transition guard (active Goal -> dormant empty tasks):
    # Enforces ALL archival invariants in one authoritative place:
    # 1. old Goal 100% DONE/DEFERRED (with T999 DONE) and no pending baseline_proposals
    # 2. formal delivery verified (lock.status == 'completed' + RELEASE.json when release-gated)
    # 3. new state is dormant halted + monotonic fencing_token + ACCEPTANCE.json absent from .agents/current/
    # 4. EVERY file in old .agents/current/ tree preserved byte-for-byte under ONE brand-new .agents/archive/<name>/
    # 5. zero pre-existing archive files touched, zero non-doc product code or protected docs bundled
    is_goal_archive = bool(old_tasks and not new_tasks and not new_goal_id)
    if is_goal_archive:
        unfinished_old = sorted(
            tid for tid, t in old_tasks.items()
            if t.get("status") not in {"DONE", "DEFERRED"} or (tid == "T999" and t.get("status") != "DONE")
        )
        new_archive_dirs_pre = {
            f.split("/", 3)[2]
            for f in changed_files
            if f.startswith(".agents/archive/") and len(f.split("/", 3)) >= 4
        }
        abort_meta: dict[str, Any] | None = None
        if len(new_archive_dirs_pre) == 1:
            meta_path = f".agents/archive/{next(iter(new_archive_dirs_pre))}/ARCHIVE_META.json"
            meta_raw = read_file(meta_path, target_ref)
            if meta_raw:
                try:
                    parsed_meta = json.loads(meta_raw)
                    if isinstance(parsed_meta, dict):
                        abort_meta = parsed_meta
                except json.JSONDecodeError:
                    errors.append(f"archive: invalid JSON in {meta_path}")

        def _read_lock_view_at(ref_name: str | None) -> dict[str, Any]:
            c_raw = read_file(coordination.COORDINATION_REL, ref_name)
            if c_raw:
                try:
                    c_obj = json.loads(c_raw)
                except json.JSONDecodeError:
                    return {}
                if isinstance(c_obj, dict):
                    leases = c_obj.get("leases") or {}
                    act = next(
                        (
                            (uk, lv)
                            for uk, lv in leases.items()
                            if isinstance(lv, dict) and str(lv.get("state", "ACTIVE")).upper() == "ACTIVE"
                        ),
                        None,
                    )
                    if act:
                        uk, lv = act
                        return {
                            "status": "locked",
                            "owner": str(lv.get("owner", "")),
                            "task_id": str(lv.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)),
                            "fencing_token": int(c_obj.get("fencing_token", 0) or 0),
                        }
                    active_goals = c_obj.get("active_goals") or {}
                    statuses = {str(v.get("status", "")).upper() for v in active_goals.values() if isinstance(v, dict)}
                    st = "halted" if not active_goals else ("completed" if statuses <= {"COMPLETED", "ACCEPTED"} else "unlocked")
                    return {"status": st, "fencing_token": int(c_obj.get("fencing_token", 0) or 0)}
            l_raw = read_file(".agents/lock.json", ref_name)
            try:
                parsed_l = json.loads(l_raw) if l_raw else {}
                return parsed_l if isinstance(parsed_l, dict) else {}
            except json.JSONDecodeError:
                return {}

        old_lock_obj = _read_lock_view_at(resolved_ref)
        new_lock_obj = _read_lock_view_at(target_ref)

        old_baseline_text = read_file(old_current + "ACCEPTANCE.json", resolved_ref)
        old_release_text = read_file(old_current + "RELEASE.json", resolved_ref)
        has_release_gate = ("T999" in old_tasks) or bool(old_baseline_text)
        archived_goal_status = (
            str(old_coord_goals.get(multigoal_archived_gid, {}).get("status", "")).upper()
            if is_multigoal_archive
            else ""
        )
        goal_delivery_completed = (
            archived_goal_status in {"COMPLETED", "ACCEPTED"}
            if is_multigoal_archive
            else (old_lock_obj.get("status") == "completed")
        )
        release_unfulfilled = has_release_gate and not (
            goal_delivery_completed and bool(old_release_text)
        )

        is_valid_aborted_archive = (
            abort_meta is not None
            and abort_meta.get("disposition") == "aborted_incomplete"
            and bool(str(abort_meta.get("reason", "")).strip())
            and sorted(str(x) for x in (abort_meta.get("unfulfilled_tasks") or [])) == unfinished_old
            and bool(abort_meta.get("unfulfilled_release", False)) == release_unfulfilled
        )

        if unfinished_old and not is_valid_aborted_archive:
            errors.append(
                f"Goal transition violation: cannot change goal_id {old_goal_id!r} -> {new_goal_id!r} "
                f"while previous Goal still has unfinished tasks: {unfinished_old} "
                "(authorized incomplete archival requires ARCHIVE_META.json with disposition='aborted_incomplete', reason, and unfulfilled_tasks)"
            )
        if baseline_proposals and not is_valid_aborted_archive:
            errors.append("baseline: cannot roll over a Goal with pending baseline review")

        if release_unfulfilled and not is_valid_aborted_archive:
            errors.append(
                "archive: release-gated Goal must reach lock status 'completed' with RELEASE.json before archival"
            )
        if is_multigoal_archive:
            for _leases_src, _when in ((old_coord_obj, "before"), (new_coord_obj, "after")):
                _leases = _leases_src.get("leases") if isinstance(_leases_src, dict) else {}
                if isinstance(_leases, dict):
                    for _uk, _lv in _leases.items():
                        if isinstance(_lv, dict) and str(_lv.get("state", "ACTIVE")).upper() == "ACTIVE":
                            _lgid = str(_lv.get("goal_id") or (_uk.split("/", 1)[0] if "/" in _uk else "")).strip()
                            if _lgid == multigoal_archived_gid:
                                errors.append(f"archive: cannot archive {multigoal_archived_gid!r} while active lease {_uk!r} exists ({_when})")
            _old_all_leases = (old_coord_obj.get("leases") if isinstance(old_coord_obj, dict) else {}) or {}
            _new_all_leases = (new_coord_obj.get("leases") if isinstance(new_coord_obj, dict) else {}) or {}
            for _rgid in retained_coord_gids:
                if old_coord_goals.get(_rgid) != new_coord_goals.get(_rgid):
                    errors.append(f"archive: cannot modify retained coexisting Goal {_rgid!r} metadata during archival of {multigoal_archived_gid!r}")
                _rdir = str(old_coord_goals[_rgid].get("goal_dir") or f"{coordination.GOALS_DIR_REL}/{_rgid}").rstrip("/") + "/"
                _rtouched = [f for f in changed_files if f.startswith(_rdir)]
                if _rtouched:
                    errors.append(f"archive: cannot modify retained coexisting Goal {_rgid!r} files during archival: {_rtouched}")
                for _luk, _llv in _old_all_leases.items():
                    if not isinstance(_llv, dict):
                        continue
                    _llgid = str(_llv.get("goal_id") or (_luk.split("/", 1)[0] if "/" in _luk else "")).strip()
                    if _llgid == _rgid and _new_all_leases.get(_luk) != _llv:
                        errors.append(
                            f"archive: cannot modify or delete retained coexisting Goal {_rgid!r} lease {_luk!r} during archival of {multigoal_archived_gid!r}"
                        )
            if read_file(old_current + "ACCEPTANCE.json", target_ref) or read_file(old_current + "TASKS.yaml", target_ref):
                errors.append(f"archive: archived goal directory {old_current!r} must be removed after archival")
        else:
            if new_lock_obj.get("status") != "halted":
                errors.append(
                    f"archive: lock.json status must be 'halted' after archival (got {new_lock_obj.get('status')!r})"
                )
            if new_current and read_file(new_current + "ACCEPTANCE.json", target_ref):
                errors.append("archive: dormant goal directory must not retain ACCEPTANCE.json")
        old_token = int(old_lock_obj.get("fencing_token", 0))
        new_token = int(new_lock_obj.get("fencing_token", -1))
        if new_token < old_token:
            errors.append(
                f"archive: fencing_token must remain monotonic ({old_token} -> {new_token})"
            )

        arch_skip_prefixes = tuple(
            pref for pref in (old_current, new_current, ".agents/current/", ".agents/archive/") if pref
        )
        bundled_non_doc = [
            f for f in changed_files
            if f not in {".agents/lock.json", coordination.COORDINATION_REL, ".agents/project-state.json"}
            and not f.startswith(arch_skip_prefixes)
            and (_PROTO._is_protected_doc(f, protected_docs) or not _PROTO._is_doc_only_path(f, protected_docs, doc_only_globs))
        ]
        if bundled_non_doc:
            errors.append(
                f"archive: cannot bundle non-doc product or protected changes into a Goal archival commit: {bundled_non_doc}"
            )

        new_archive_dirs = {
            f.split("/", 3)[2]
            for f in changed_files
            if f.startswith(".agents/archive/") and len(f.split("/", 3)) >= 4
        }
        full_tree_preserved = False
        if len(new_archive_dirs) == 1:
            arch_name = next(iter(new_archive_dirs))
            arch_prefix = f".agents/archive/{arch_name}/"
            if not _ls_tree_paths(resolved_ref, arch_prefix.rstrip("/")):
                old_current_files = _ls_tree_paths(resolved_ref, old_current.rstrip("/"))
                full_tree_preserved = bool(old_current_files) and all(
                    _read_bytes(old_f, resolved_ref) == _read_bytes(arch_prefix + old_f[len(old_current):], target_ref)
                    for old_f in old_current_files
                )
        if not full_tree_preserved:
            errors.append(
                "archive: full .agents/current/ tree must be preserved intact under a single new .agents/archive/<name>/ directory"
            )
        return errors

    if "T999" in old_tasks and "T999" not in new_tasks and old_goal_id == new_goal_id:
        errors.append("release: cannot remove T999 from the current Goal")
    if target_ref is None:
        errors.extend(_release_task_errors(repo_root, new_parsed))

    # Cross-Goal rollover guard: direct Goal A -> Goal B replacement is strictly forbidden.
    # Previous Goal must be archived via `proto.py archive` (dormant halted state) before initializing a new Goal.
    is_cross_goal = bool(old_goal_id and new_goal_id and old_goal_id != new_goal_id)
    skip_same_goal_rules = False
    if is_cross_goal:
        errors.append(
            f"Goal transition violation: direct Goal replacement ({old_goal_id!r} -> {new_goal_id!r}) is forbidden; "
            f"archive {old_goal_id!r} via `proto.py archive` before initializing {new_goal_id!r}"
        )

    if not is_cross_goal:
        old_baseline = read_file(old_current + "ACCEPTANCE.json", resolved_ref)
        new_baseline = read_file(new_current + "ACCEPTANCE.json", target_ref)
        goal_rel_diff = (new_current or old_current).rstrip("/")
        t001_obj_diff = new_tasks.get("T001") or old_tasks.get("T001")
        if (
            t001_obj_diff
            and _task_scopes_acceptance(t001_obj_diff, goal_rel_diff)
            and new_tasks.get("T001", {}).get("status") == "DONE"
            and not new_baseline
        ):
            errors.append(
                "MISSING_ACCEPTANCE_BASELINE: T001 cannot transition to DONE without ACCEPTANCE.json"
            )
        baseline_errors, proposal = _baseline_transition(
            old_baseline, new_baseline,
            read_file(old_current + "GOAL.md", resolved_ref), read_file(new_current + "GOAL.md", target_ref),
            old_tasks, new_tasks,
            goal_rel=goal_rel_diff,
        )
        errors.extend(baseline_errors)
        if target_ref and baseline_proposals is not None:
            old_progress = read_file(old_current + "PROGRESS.jsonl", resolved_ref)
            new_progress = read_file(new_current + "PROGRESS.jsonl", target_ref)
            if baseline_proposals and not new_progress.startswith(old_progress):
                errors.append("baseline: preserve the progress history of pending reviews")
            entries = _progress_entries(new_progress[len(old_progress):]) if new_progress.startswith(old_progress) else []
            for tid, author in list(baseline_proposals.items()):
                status = new_tasks.get(tid, {}).get("status")
                if status in {None, "DEFERRED"}:
                    errors.append(f"baseline: pending review task {tid} cannot be removed or deferred")
                if status == "DONE":
                    reviewed = any(
                        entry.get("task_id") == tid and entry.get("action") == "review_pass"
                        and _PROTO._release_text(entry.get("node")) and entry["node"].strip() != author
                        for entry in entries
                    )
                    if old_tasks[tid].get("status") != "IN_REVIEW" or not reviewed:
                        errors.append(f"baseline: {tid} requires an independent review_pass")
                    else:
                        del baseline_proposals[tid]
            if proposal:
                authors = {
                    entry["node"].strip() for entry in entries
                    if entry.get("task_id") == proposal and entry.get("action") in {"implement", "review_fix"}
                    and _PROTO._release_text(entry.get("node"))
                }
                if len(authors) != 1:
                    errors.append(f"baseline: {proposal} requires the implementing node in PROGRESS.jsonl")
                else:
                    baseline_proposals[proposal] = authors.pop()
    elif baseline_proposals:
        errors.append("baseline: cannot roll over a Goal with pending baseline review")

    # Protected docs MUST be checked BEFORE excluding state_prefix!
    protected_touched = [f for f in changed_files if _PROTO._is_protected_doc(f, protected_docs)]
    state_goal_prefixes = tuple(pref for pref in (state_prefix, old_current, new_current) if pref)
    non_state_changes = [
        f
        for f in changed_files
        if f not in {".agents/lock.json", coordination.COORDINATION_REL}
        and (
            _PROTO._is_protected_doc(f, protected_docs)
            or not f.startswith(state_goal_prefixes)
        )
    ]
    has_code_or_protected_change = bool(protected_touched) or any(
        not _PROTO._is_doc_only_path(f, protected_docs, doc_only_globs) for f in non_state_changes
    )

    if not skip_same_goal_rules:
        old_progress_text = read_file(old_current + "PROGRESS.jsonl", resolved_ref)
        new_progress_text = read_file(new_current + "PROGRESS.jsonl", target_ref)
        old_prog_entries = _progress_entries(old_progress_text)
        history_preserved = new_progress_text.startswith(old_progress_text)
        if history_preserved:
            added_prog_entries = _progress_entries(new_progress_text[len(old_progress_text):])
            causal_entries = old_prog_entries + added_prog_entries
            causal_report_from = len(old_prog_entries)
        else:
            added_prog_entries = []
            causal_entries = _progress_entries(new_progress_text)
            causal_report_from = 0
            errors.append(
                "PROGRESS_HISTORY_REWRITE: PROGRESS.jsonl must preserve existing history by appending entries"
            )
        if new_progress_text != old_progress_text:
            errors.extend(
                gates_ops.validate_progress_causality(
                    repo_root,
                    causal_entries,
                    ref=target_ref or "HEAD",
                    report_from_index=causal_report_from,
                    goal_id=new_goal_id or old_goal_id,
                )
            )
        def _read_lock_diff_at(ref_name: str | None) -> dict[str, Any]:
            c_raw = read_file(coordination.COORDINATION_REL, ref_name)
            if c_raw:
                try:
                    c_obj = json.loads(c_raw)
                except json.JSONDecodeError:
                    return {}
                if isinstance(c_obj, dict):
                    leases = c_obj.get("leases") or {}
                    has_active = any(
                        isinstance(lv, dict) and str(lv.get("state", "ACTIVE")).upper() == "ACTIVE"
                        for lv in leases.values()
                    )
                    return {
                        "status": "locked" if has_active else "unlocked",
                        "fencing_token": int(c_obj.get("fencing_token", 0) or 0),
                    }
            l_raw = read_file(".agents/lock.json", ref_name)
            try:
                parsed_l = json.loads(l_raw) if l_raw else {}
                return parsed_l if isinstance(parsed_l, dict) else {}
            except json.JSONDecodeError:
                return {}

        old_lock_diff = _read_lock_diff_at(resolved_ref)
        new_lock_diff = _read_lock_diff_at(target_ref)
        old_done_ids = {k for k, v in old_tasks.items() if v.get("status") in {"DONE", "DEFERRED"}}

        # Rule 1: No code/protected change straight from TODO/IN_PROGRESS to DONE,
        # no G50-style T998 jump TODO/IN_PROGRESS -> DONE without independent review,
        # and no self-approval on IN_REVIEW -> DONE.
        for tid, new_t in new_tasks.items():
            old_t = old_tasks.get(tid)
            if not old_t:
                continue
            old_st = old_t.get("status")
            new_st = new_t.get("status")
            has_single_pass_meta = False
            if tid in {"T001", "T998", "T999"}:
                for ev_idx, ev in enumerate(added_prog_entries):
                    if (
                        ev.get("task_id") == tid
                        and ev.get("action") == "implement"
                        and ev.get("verify_exit") == 0
                        and ev.get("single_pass_independent") is True
                    ):
                        prior_for_ev = old_prog_entries + added_prog_entries[:ev_idx]
                        if _is_owner_independent_for_meta_task(tid, str(ev.get("node") or ""), prior_for_ev):
                            has_single_pass_meta = True
                        else:
                            errors.append(
                                f"Self-approval violation on {tid}: single_pass_independent claimed by "
                                f"non-independent author {ev.get('node')!r}"
                            )
            if old_st in {"TODO", "IN_PROGRESS"} and new_st == "DONE" and has_code_or_protected_change and not has_single_pass_meta:
                errors.append(
                    f"Transition violation on {tid}: non-doc or protected files changed, "
                    f"cannot jump {old_st} -> DONE directly (must set IN_REVIEW)"
                )
            if tid == "T998" and old_st in {"TODO", "IN_PROGRESS"} and new_st == "DONE":
                active_lease = (
                    old_lock_diff.get("status") == "locked" or new_lock_diff.get("status") == "locked"
                )
                if not has_single_pass_meta and (active_lease or (task_id is not None) or bool(added_prog_entries)):
                    errors.append(
                        f"Transition violation on T998: convergence task cannot jump {old_st} -> DONE directly "
                        "(must pass through IN_REVIEW and independent review_pass)"
                    )
            if new_st == "DONE":
                all_prog_entries_rev = old_prog_entries + added_prog_entries
                latest_rev_ev: dict[str, Any] | None = None
                for ev in all_prog_entries_rev:
                    if str(ev.get("task_id") or "").strip() == tid and ev.get("action") in {"review_pass", "review_reject"}:
                        latest_rev_ev = ev
                if latest_rev_ev is not None:
                    rg = latest_rev_ev.get("review_grading") if isinstance(latest_rev_ev.get("review_grading"), dict) else {}
                    if latest_rev_ev.get("action") == "review_reject" or bool(rg.get("blocking")):
                        errors.append(
                            f"CONTRADICTORY_REVIEW_VERDICT: task {tid} is DONE "
                            f"but its latest review entry in PROGRESS.jsonl is blocking "
                            f"(action={latest_rev_ev.get('action')!r}, epoch={latest_rev_ev.get('epoch')})"
                        )
            if old_st == "IN_REVIEW" and new_st == "DONE":
                last_impl_node = ""
                for ev in reversed(old_prog_entries):
                    if ev.get("task_id") == tid and ev.get("action") in {"implement", "review_fix"}:
                        last_impl_node = str(ev.get("node") or "").strip()
                        break
                if last_impl_node:
                    new_passes = [
                        str(ev.get("node") or "").strip()
                        for ev in added_prog_entries
                        if ev.get("task_id") == tid and ev.get("action") == "review_pass"
                    ]
                    if new_passes and all(n == last_impl_node for n in new_passes):
                        errors.append(
                            f"Review independence violation on {tid}: implementer {last_impl_node!r} "
                            "cannot self-approve review_pass"
                        )
                    for lk in (old_lock_diff, new_lock_diff):
                        if (
                            lk.get("status") == "locked"
                            and str(lk.get("task_id") or "").strip() == tid
                            and str(lk.get("owner") or "").strip() == last_impl_node
                        ):
                            errors.append(
                                f"Review independence violation on {tid}: locked reviewer {last_impl_node!r} "
                                "matches last implementing node"
                            )
                            break
            v_cmd = str(new_t.get("verify_cmd") or "").strip()
            if (
                require_verify_proof
                and v_cmd
                and not auto_exec.is_meta_release_verify_cmd(tid, v_cmd)
                and (
                    (old_st in {"TODO", "IN_PROGRESS", "BLOCKED"} and new_st in {"IN_REVIEW", "DONE"})
                    or (old_st == "IN_REVIEW" and new_st == "DONE")
                )
            ):
                v_errs = _PROTO.validate_verify_receipt(
                    repo_root,
                    tid,
                    new_t,
                    goal_id=new_goal_id,
                    goal_rel=new_current.rstrip("/") if new_current else None,
                    check_digest=True,
                    ref=target_ref,
                )
                errors.extend(f"Transition verify-proof violation on {tid}: {e}" for e in v_errs)

        # Hard invariant (U6M8-C2): no DONE task may have an unfinished dependency.
        for tid_dep, new_t_dep in new_tasks.items():
            if str(new_t_dep.get("status") or "") != "DONE":
                continue
            for dep_id in new_t_dep.get("depends_on") or []:
                if dep_id in new_tasks:
                    dep_st = str(new_tasks[dep_id].get("status") or "")
                    if dep_st not in {"DONE", "DEFERRED"}:
                        errors.append(
                            f"PREMATURE_DONE_WITH_UNMET_DEPENDENCY: task {tid_dep} is DONE while dependency {dep_id} is {dep_st}"
                        )

        # Rule 2: Anti-evasion split check (unfinished tasks only; DONE/DEFERRED tasks are never evaded)
        evaded_parents: list[dict[str, Any]] = []
        for old_id, old_t in old_tasks.items():
            if old_t.get("status") in {"DONE", "DEFERRED"}:
                continue
            p_fail = int(old_t.get("fail_count", 0))
            p_rev = int(old_t.get("review_rounds", 0))
            if p_fail == 0 and p_rev == 0:
                continue
            if old_id not in new_tasks or new_tasks[old_id].get("status") == "DEFERRED":
                evaded_parents.append(old_t)

        added_ids = set(new_tasks) - set(old_tasks)
        if evaded_parents and added_ids:
            req_fail = max(int(t.get("fail_count", 0)) for t in evaded_parents)
            req_rev = max(int(t.get("review_rounds", 0)) for t in evaded_parents)
            for aid in sorted(added_ids):
                child = new_tasks[aid]
                if int(child.get("fail_count", 0)) < req_fail or int(
                    child.get("review_rounds", 0)
                ) < req_rev:
                    errors.append(
                        f"Anti-evasion split violation: newly added {aid} must inherit "
                        f"fail_count>={req_fail} and review_rounds>={req_rev} from replaced/deferred task"
                    )

    # Rule 3: Strict write_scope check (always anchored to committed `old_tasks`!)
    if strict_scope and task_id and task_id in old_tasks:
        scope = old_tasks[task_id].get("write_scope") or []
        if scope:
            for f in changed_files:
                if (
                    f.startswith(".agents/scripts/")
                    and any(_PROTO._matches_glob(f, entry) for entry in scope)
                ):
                    continue
                if not _PROTO._path_in_scope(f, scope, state_prefix, protected_docs):
                    errors.append(
                        f"write_scope violation on {task_id}: modified {f!r} outside {scope}"
                    )
        else:
            # Even when write_scope is omitted, strict_scope still protects GOAL.md and protocol scripts.
            for f in changed_files:
                if _PROTO._is_protected_doc(f, protected_docs) or f.startswith(".agents/scripts/"):
                    errors.append(
                        f"write_scope violation on {task_id}: modified protected path {f!r} without explicit write_scope"
                    )

    # All-Goal coordination & non-default Goal audit (pr9zyb §1 / wf0ew6 M1.2):
    # Audit EVERY registered Goal in coordination.json (not just the default Goal).
    if old_coord_goals or new_coord_goals:
        # (a) Unarchived removal of any registered Goal is strictly forbidden
        # (exempting explicit unified -> legacy layout rollback where the same Goal moves intact to .agents/current/).
        _is_legacy_rollback = (
            not new_coord_goals
            and bool(read_file(".agents/lock.json", target_ref))
            and bool(new_goal_id)
        )
        for _rm_gid in sorted(removed_coord_gids):
            if _is_legacy_rollback and _rm_gid == new_goal_id:
                continue
            errors.append(
                f"UNARCHIVED_GOAL_REMOVAL: Goal {_rm_gid!r} was removed from {coordination.COORDINATION_REL} without valid archival"
            )
        # (b) Single-branch slot invariant: cannot introduce >1 concurrent current Goal (ACTIVE/ACCEPTED/COMPLETED).
        _old_cur_gids = sorted(
            g for g, e in old_coord_goals.items()
            if isinstance(e, dict) and str(e.get("status", "")).strip().upper() in {"ACTIVE", "ACCEPTED", "COMPLETED"}
        )
        _new_cur_gids = sorted(
            g for g, e in new_coord_goals.items()
            if isinstance(e, dict) and str(e.get("status", "")).strip().upper() in {"ACTIVE", "ACCEPTED", "COMPLETED"}
        )
        if len(_new_cur_gids) > 1 and _new_cur_gids != _old_cur_gids:
            errors.append(
                f"MULTIPLE_CURRENT_GOALS_VIOLATION: branch cannot hold multiple concurrent current Goals {_new_cur_gids}"
            )
        # (c) Audit EVERY non-default Goal's files, task transitions, PAUSED immutability, and leases.
        _old_c_leases = (old_coord_obj.get("leases") if isinstance(old_coord_obj, dict) else {}) or {}
        _new_c_leases = (new_coord_obj.get("leases") if isinstance(new_coord_obj, dict) else {}) or {}
        for _agid in sorted(set(old_coord_goals) | set(new_coord_goals)):
            _old_ge = old_coord_goals.get(_agid) if isinstance(old_coord_goals.get(_agid), dict) else {}
            _new_ge = new_coord_goals.get(_agid) if isinstance(new_coord_goals.get(_agid), dict) else {}
            _old_gst = str(_old_ge.get("status", "")).strip().upper()
            _new_gst = str(_new_ge.get("status", "")).strip().upper()
            _gdir_rel = str(_new_ge.get("goal_dir") or _old_ge.get("goal_dir") or f"{coordination.GOALS_DIR_REL}/{_agid}").rstrip("/") + "/"

            # PAUSED immutability: while PAUSED before & after, authoritative Goal files and leases cannot be mutated.
            if _old_gst == "PAUSED" and _new_gst == "PAUSED":
                _paused_mutated = [
                    f for f in changed_files
                    if f.startswith(_gdir_rel)
                    and Path(f).name in {"TASKS.yaml", "PROGRESS.jsonl", "ACCEPTANCE.json", "RELEASE.json", "GOAL.md"}
                ]
                if _paused_mutated:
                    errors.append(
                        f"PAUSED_GOAL_MUTATION_FORBIDDEN: PAUSED Goal {_agid!r} cannot be mutated: {_paused_mutated}"
                    )
                for _luk, _llv in _new_c_leases.items():
                    if not isinstance(_llv, dict):
                        continue
                    _llgid = str(_llv.get("goal_id") or (_luk.split("/", 1)[0] if "/" in _luk else "")).strip()
                    if _llgid == _agid and str(_llv.get("state", "ACTIVE")).strip().upper() == "ACTIVE" and _old_c_leases.get(_luk) != _llv:
                        errors.append(
                            f"PAUSED_GOAL_LEASE_FORBIDDEN: cannot acquire or modify ACTIVE lease {_luk!r} on PAUSED Goal {_agid!r}"
                        )
                for _luk, _llv in _old_c_leases.items():
                    if not isinstance(_llv, dict):
                        continue
                    _llgid = str(_llv.get("goal_id") or (_luk.split("/", 1)[0] if "/" in _luk else "")).strip()
                    if _llgid == _agid and str(_llv.get("state", "ACTIVE")).strip().upper() == "ACTIVE" and _luk not in _new_c_leases:
                        errors.append(
                            f"PAUSED_GOAL_LEASE_DELETE_FORBIDDEN: cannot delete ACTIVE lease {_luk!r} on PAUSED Goal {_agid!r}"
                        )

            # Non-default Goal task-transition & progress audit (prevents silently flipping TODO->DONE on non-default Goal).
            if _agid != new_goal_id and _agid != old_goal_id:
                _ot_txt = read_file(_gdir_rel + "TASKS.yaml", resolved_ref)
                _nt_txt = read_file(_gdir_rel + "TASKS.yaml", target_ref)
                if _ot_txt != _nt_txt and _ot_txt and _nt_txt:
                    _ot_map = {t["id"]: t for t in _PROTO.parse_tasks_yaml(_ot_txt).get("tasks", []) if "id" in t}
                    _nt_map = {t["id"]: t for t in _PROTO.parse_tasks_yaml(_nt_txt).get("tasks", []) if "id" in t}
                    for _ntid, _nt_obj in _nt_map.items():
                        _ot_obj = _ot_map.get(_ntid)
                        if not _ot_obj:
                            continue
                        _ost = str(_ot_obj.get("status", "")).strip()
                        _nst = str(_nt_obj.get("status", "")).strip()
                        if _ost != _nst:
                            if _new_gst != "ACTIVE":
                                errors.append(
                                    f"NON_ACTIVE_GOAL_TRANSITION: Goal {_agid!r} (status={_new_gst!r}) cannot transition {_ntid} {_ost} -> {_nst}"
                                )
                            elif _ost in {"TODO", "IN_PROGRESS"} and _nst == "DONE":
                                errors.append(
                                    f"NON_DEFAULT_GOAL_TRANSITION_VIOLATION: Goal {_agid!r} task {_ntid} jumped {_ost} -> DONE without review"
                                )

    return errors

def _is_post_release_archive_sync_merge(
    repo_root: Path,
    commit: str,
    parents: list[str],
    changed_parents: list[str],
) -> bool:
    """Allow a merge with divergent Goal state ONLY when it is a clean post-release archive sync merge."""

    def _show_bytes(ref: str, path: str) -> bytes | None:
        res = _PROTO._release_git(repo_root, "show", f"{ref}:{path}")
        return res.stdout if res.returncode == 0 else None

    def _read_coord(ref: str) -> dict[str, Any] | None:
        raw = _show_bytes(ref, coordination.COORDINATION_REL)
        if raw is None:
            return None
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return obj if isinstance(obj, dict) else None

    def _read_lock(ref: str) -> dict[str, Any] | None:
        coord = _read_coord(ref)
        if coord is not None:
            active_goals = coord.get("active_goals") or {}
            leases = coord.get("leases") or {}
            has_active_lease = isinstance(leases, dict) and any(
                isinstance(lv, dict) and str(lv.get("state", "ACTIVE")).upper() == "ACTIVE"
                for lv in leases.values()
            )
            if has_active_lease:
                status = "locked"
            elif isinstance(active_goals, dict) and active_goals:
                status = "unlocked"
            else:
                status = "halted"
            return {
                "status": status,
                "fencing_token": coord.get("fencing_token", 0),
                "_unified": True,
                "_active_goals": active_goals if isinstance(active_goals, dict) else {},
            }
        raw = _show_bytes(ref, ".agents/lock.json")
        if raw is None:
            return None
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return obj if isinstance(obj, dict) else None

    def _goal_prefix_at(ref: str) -> str:
        coord = _read_coord(ref)
        if coord is not None:
            active_goals = coord.get("active_goals") or {}
            if isinstance(active_goals, dict) and active_goals:
                gid = sorted(active_goals)[0]
                entry = active_goals.get(gid) if isinstance(active_goals.get(gid), dict) else {}
                return str(entry.get("goal_dir") or f"{coordination.GOALS_DIR_REL}/{gid}").rstrip("/")
            return ""
        return ".agents/current"

    def _read_tasks(ref: str) -> dict[str, Any] | None:
        prefix = _goal_prefix_at(ref)
        if not prefix:
            return {"goal_id": "", "tasks": []}
        raw = _show_bytes(ref, f"{prefix}/TASKS.yaml")
        if raw is None:
            return None
        try:
            return _PROTO.parse_tasks_yaml(raw.decode("utf-8"))
        except UnicodeDecodeError:
            return None

    def _has_tree_files(ref: str, pathspec: str, suffixes: tuple[str, ...]) -> bool:
        res = _PROTO._release_git(repo_root, "ls-tree", "-r", "--name-only", ref, "--", pathspec)
        if res.returncode != 0:
            return False
        return any(
            line.strip().endswith(suffixes)
            for line in res.stdout.decode("utf-8", errors="replace").splitlines()
            if line.strip()
        )

    def _is_dormant_halted(ref: str) -> bool:
        lock_obj = _read_lock(ref)
        if not lock_obj or lock_obj.get("status") != "halted":
            return False
        tok = lock_obj.get("fencing_token")
        if not isinstance(tok, int) or isinstance(tok, bool) or tok < 0:
            return False
        tasks_obj = _read_tasks(ref)
        if not tasks_obj or tasks_obj.get("tasks"):
            return False
        if lock_obj.get("_unified"):
            if lock_obj.get("_active_goals"):
                return False
            if _has_tree_files(ref, coordination.GOALS_DIR_REL, ("/ACCEPTANCE.json", "/RELEASE.json")):
                return False
            return True
        if _show_bytes(ref, ".agents/current/ACCEPTANCE.json") is not None:
            return False
        if _show_bytes(ref, ".agents/current/RELEASE.json") is not None:
            return False
        return True

    # (a) Exactly one parent is in dormant halted state, and merge commit's ENTIRE
    # authoritative Goal/coordination state matches archived_parent byte-for-byte.
    halted_parents = [p for p in parents if _is_dormant_halted(p)]
    if len(halted_parents) != 1:
        return False
    archived_parent = halted_parents[0]

    auth_paths = (
        ".agents/current",
        ".agents/lock.json",
        coordination.COORDINATION_REL,
        coordination.GOALS_DIR_REL,
    )
    matches_archived = (
        _PROTO._release_git(repo_root, "diff", "--quiet", archived_parent, commit, "--", *auth_paths).returncode
        == 0
    )
    if not matches_archived:
        # Allow a clean 2-parent sync-goal-branch merge from dormant halted main into an
        # active Goal branch when the merge preserves the active parent's authoritative
        # Goal/coordination state byte-for-byte with a monotonic fencing_token.
        if len(parents) != 2:
            return False
        dev_parent = [p for p in parents if p != archived_parent][0]
        if (
            _PROTO._release_git(repo_root, "diff", "--quiet", dev_parent, commit, "--", *auth_paths).returncode
            != 0
        ):
            return False
        dev_tasks = _read_tasks(dev_parent)
        if not dev_tasks or not dev_tasks.get("tasks") or not str(dev_tasks.get("goal_id", "")).strip():
            return False
        commit_lock = _read_lock(commit)
        if not commit_lock:
            return False
        commit_token = commit_lock.get("fencing_token")
        if not isinstance(commit_token, int) or isinstance(commit_token, bool) or commit_token < 0:
            return False
        parent_tokens = [
            p_tok
            for p_lock in (_read_lock(p) for p in parents)
            if p_lock is not None
            for p_tok in (p_lock.get("fencing_token"),)
            if isinstance(p_tok, int) and not isinstance(p_tok, bool)
        ]
        return not (parent_tokens and commit_token < max(parent_tokens))

    # (b) Every other changed parent had an active goal_id whose TASKS.yaml was legitimately
    # archived under .agents/archive/<goal_id>/TASKS.yaml in archived_parent and in the merge commit,
    # and the merge commit's fencing_token >= max(parent fencing_tokens).
    other_changed = [p for p in changed_parents if p != archived_parent]
    if not other_changed:
        return False

    for dev_parent in other_changed:
        dev_tasks = _read_tasks(dev_parent)
        if not dev_tasks or not dev_tasks.get("tasks"):
            return False
        goal_id = str(dev_tasks.get("goal_id", "")).strip()
        if not goal_id:
            return False
        arch_tasks_path = f".agents/archive/{goal_id}/TASKS.yaml"
        arch_in_parent = _show_bytes(archived_parent, arch_tasks_path)
        arch_in_commit = _show_bytes(commit, arch_tasks_path)
        if arch_in_parent is None or arch_in_commit is None or arch_in_parent != arch_in_commit:
            return False
        try:
            arch_parsed = _PROTO.parse_tasks_yaml(arch_in_commit.decode("utf-8"))
        except UnicodeDecodeError:
            return False
        if str(arch_parsed.get("goal_id", "")).strip() != goal_id or not arch_parsed.get("tasks"):
            return False

    commit_lock = _read_lock(commit)
    if not commit_lock:
        return False
    commit_token = commit_lock.get("fencing_token")
    if not isinstance(commit_token, int) or isinstance(commit_token, bool) or commit_token < 0:
        return False
    parent_tokens: list[int] = []
    for p in parents:
        p_lock = _read_lock(p)
        if p_lock is not None:
            p_tok = p_lock.get("fencing_token")
            if isinstance(p_tok, int) and not isinstance(p_tok, bool):
                parent_tokens.append(p_tok)
    if parent_tokens and commit_token < max(parent_tokens):
        return False

    return True

def verify_history(
    repo_root: Path, base_ref: str, head_ref: str, *, require_reviewed_baseline: bool = True
) -> list[str]:
    """Validate each landed turn in the proposed history instead of its aggregate diff."""
    base = _PROTO._release_git(repo_root, "rev-parse", "--verify", "--end-of-options", f"{base_ref}^{{commit}}")
    head = _PROTO._release_git(repo_root, "rev-parse", "--verify", "--end-of-options", f"{head_ref}^{{commit}}")
    if base.returncode or head.returncode:
        return ["history: base and head must identify commits"]
    base_sha, head_sha = base.stdout.decode().strip(), head.stdout.decode().strip()
    history = _PROTO._release_git(repo_root, "rev-list", "--topo-order", "--reverse", "--parents", f"{base_sha}..{head_sha}")
    if history.returncode:
        return ["history: unable to enumerate proposed commits"]
    errors: list[str] = []
    baseline_proposals: dict[str, str] = {}
    for line in history.stdout.decode().splitlines():
        commit, *parents = line.split()
        if len(parents) > 1:
            # Parents have already been audited. A merge may carry one parent's
            # Goal and progress intact. Any fresh state edit belongs in its own turn.
            protected = [
                ".agents/current/TASKS.yaml", ".agents/current/GOAL.md",
                ".agents/current/ACCEPTANCE.json", ".agents/current/PROGRESS.jsonl",
                coordination.GOALS_DIR_REL,
            ]
            carried = any(
                _PROTO._release_git(repo_root, "diff", "--quiet", parent, commit, "--", *protected).returncode == 0
                for parent in parents
            )
            common = _PROTO._release_git(repo_root, "merge-base", "--octopus", *parents)
            changed_parents = [
                parent for parent in parents
                if common.returncode == 0 and _PROTO._release_git(
                    repo_root, "diff", "--quiet", common.stdout.decode().strip(), parent, "--", *protected,
                ).returncode != 0
            ]
            divergent = (
                len(changed_parents) > 1 and any(
                    _PROTO._release_git(repo_root, "diff", "--quiet", parent, commit, "--", *protected).returncode != 0
                    for parent in changed_parents
                )
            )
            if (
                not carried
                or common.returncode
                or (
                    divergent
                    and not _is_post_release_archive_sync_merge(
                        repo_root, commit, parents, changed_parents
                    )
                )
            ):
                errors.append(f"{commit[:12]}: history: resolve divergent Goal state in a separate audited turn")
            continue
        if parents:
            problems = verify_diff(
                repo_root, base_ref=parents[0], target_ref=commit, baseline_proposals=baseline_proposals,
            )
            errors.extend(f"{commit[:12]}: {problem}" for problem in problems)
    if baseline_proposals and require_reviewed_baseline:
        errors.append(f"baseline: missing independent review for {', '.join(sorted(baseline_proposals))}")
    return errors

def _is_local_loop_running(repo_root: Path) -> bool:
    """Check repo-local PID file written by forge-loop (cross-platform, avoids pgrep collisions)."""
    # contract: V518-C2
    pid_file = repo_root / ".tmp" / "forge-loop.pid"
    if not pid_file.is_file():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        if pid <= 0:
            return False
        from . import verify_signals

        return verify_signals.is_pid_running(pid)
    except (ValueError, OSError):
        return False
