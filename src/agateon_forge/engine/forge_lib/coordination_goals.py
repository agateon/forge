"""Multi-goal registry, umbrella acceptance, scheduling decision, and clean release candidate preparation."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

if __package__:
    from . import state_store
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

    state_store = _load_sibling('state_store')

_COORD: Any = None


def bind_facade(facade: Any) -> None:
    global _COORD
    _COORD = facade


def _f(name: str) -> Any:
    if _COORD is None:
        raise RuntimeError(f"{__name__} facade not bound before accessing {name}")
    return getattr(_COORD, name)


VALID_GOAL_STATUSES = frozenset({
    "ACTIVE",
    "ACCEPTED",
    "COMPLETED",
    "HALTED",
    "PAUSED",
    "ARCHIVED",
})

ACCEPTED_RELEASE_VERDICTS = frozenset({
    "PASS",
    "PASSED",
    "ACCEPTED",
    "RELEASED",
    "OBSERVED",
})

FAILED_RELEASE_VERDICTS = frozenset({
    "FAIL",
    "FAILED",
    "REJECTED",
    "UNKNOWN",
    "PENDING",
    "UNOBSERVED",
    "BLOCKED",
})

def _dedupe_str_list(items: list[str] | tuple[str, ...] | set[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items or []:
        val = str(raw or "").strip()
        if val and val not in seen:
            seen.add(val)
            out.append(val)
    return out

def register_goal(
    repo_root: Path,
    *,
    goal_id: str,
    umbrella_ref: str | None = None,
    status: str = "ACTIVE",
    obligations_required: list[str] | tuple[str, ...] | None = None,
    obligations_accepted: list[str] | tuple[str, ...] | None = None,
    goal_dir: str | None = None,
    goal_commits: list[str] | tuple[str, ...] | None = None,
    init_dir: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Register or update a Goal in `.agents/coordination.json` with zero state migration (U5-C3).

    Supports multiple concurrent independent Goals and Goals grouped under a shared
    `umbrella_ref` on the unified v0.5 layout (`.agents/coordination.json` + `.agents/goals/<id>/`).
    """
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required to register goals.",
        }

    gid = str(goal_id or "").strip()
    if not gid or "/" in gid or "\\" in gid or gid in {".", ".."}:
        return {
            "ok": False,
            "code": "INVALID_GOAL_ID",
            "error_code": "INVALID_GOAL_ID",
            "error": f"Invalid goal_id: {goal_id!r}.",
        }

    norm_status = str(status or "ACTIVE").strip().upper()
    if norm_status not in VALID_GOAL_STATUSES:
        return {
            "ok": False,
            "code": "INVALID_GOAL_STATUS",
            "error_code": "INVALID_GOAL_STATUS",
            "error": f"Invalid goal status {status!r}; expected one of {sorted(VALID_GOAL_STATUSES)}.",
        }

    now_iso = _COORD._format_iso_utc(now or datetime.now(UTC))
    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    existing = coord["active_goals"].get(gid)
    existing_dict = existing if isinstance(existing, dict) else {}

    # Single-branch hard invariant (wf0ew6 M1.1): at most one ACTIVE/ACCEPTED/COMPLETED goal per branch.
    # On a dedicated dev/goal/<id> branch, the branch is permanently bound to <id> even while PAUSED.
    _cur_br = _COORD._git_output(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if _cur_br.startswith("dev/goal/"):
        _bound_gid = _cur_br[len("dev/goal/"):].strip()
        if _bound_gid and "/" not in _bound_gid and gid != _bound_gid:
            return {
                "ok": False,
                "code": "BRANCH_GOAL_MISMATCH",
                "error_code": "BRANCH_GOAL_MISMATCH",
                "branch": _cur_br,
                "expected_goal_id": _bound_gid,
                "error": f"Dedicated branch {_cur_br!r} is bound exclusively to Goal {_bound_gid!r}; cannot register {gid!r}.",
            }
    if norm_status in {"ACTIVE", "ACCEPTED", "COMPLETED"}:
        other_current = [
            ogid for ogid, oentry in sorted(coord["active_goals"].items())
            if ogid != gid
            and isinstance(oentry, dict)
            and str(oentry.get("status", "")).strip().upper() in {"ACTIVE", "ACCEPTED", "COMPLETED"}
        ]
        if other_current:
            return {
                "ok": False,
                "code": "CURRENT_GOAL_SLOT_OCCUPIED",
                "error_code": "CURRENT_GOAL_SLOT_OCCUPIED",
                "occupying_goals": other_current,
                "error": (
                    f"Single-branch invariant violation: cannot set Goal {gid!r} to {norm_status!r} "
                    f"while {other_current} already occupies the branch slot. Complete and archive it first."
                ),
            }

    if umbrella_ref is None:
        norm_umbrella = existing_dict.get("umbrella_ref")
        if norm_umbrella is not None:
            norm_umbrella = str(norm_umbrella).strip() or None
    else:
        norm_umbrella = str(umbrella_ref).strip() or None

    rel_goal_dir = (
        _COORD._normalize_rel_path(goal_dir)
        if goal_dir
        else str(existing_dict.get("goal_dir") or f"{_COORD.GOALS_DIR_REL}/{gid}")
    )

    if obligations_required is not None:
        norm_req = _dedupe_str_list(obligations_required)
    else:
        norm_req = _dedupe_str_list(existing_dict.get("obligations_required"))

    if obligations_accepted is not None:
        norm_acc = _dedupe_str_list(obligations_accepted)
    else:
        norm_acc = _dedupe_str_list(existing_dict.get("obligations_accepted"))

    entry: dict[str, Any] = {
        **existing_dict,
        "status": norm_status,
        "umbrella_ref": norm_umbrella,
        "goal_dir": rel_goal_dir,
        "obligations_required": norm_req,
        "obligations_accepted": norm_acc,
        "registered_at": str(existing_dict.get("registered_at") or now_iso),
        "updated_at": now_iso,
    }
    coord["active_goals"][gid] = entry

    if norm_umbrella:
        umb_rec = coord["umbrellas"].get(norm_umbrella)
        if not isinstance(umb_rec, dict):
            umb_rec = {
                "umbrella_ref": norm_umbrella,
                "member_goals": [],
                "integrated_candidate_accepted": False,
                "candidate_sha": "",
                "created_at": now_iso,
            }
        members = set(_dedupe_str_list(umb_rec.get("member_goals")))
        members.add(gid)
        umb_rec["member_goals"] = sorted(members)
        umb_rec["updated_at"] = now_iso
        coord["umbrellas"][norm_umbrella] = umb_rec

    if goal_commits is not None:
        coord["goal_commits"][gid] = _dedupe_str_list(goal_commits)

    if init_dir:
        gdir_path = root / rel_goal_dir
        gdir_path.mkdir(parents=True, exist_ok=True)
        if not (gdir_path / "PROGRESS.jsonl").exists():
            (gdir_path / "PROGRESS.jsonl").write_text("", encoding="utf-8")
        if not (gdir_path / "HANDOFF.md").exists():
            (gdir_path / "HANDOFF.md").write_text(f"# Handoff — Goal {gid}\n", encoding="utf-8")

    _COORD.save_coordination(root, coord)
    return {
        "ok": True,
        "code": "GOAL_REGISTERED",
        "goal_id": gid,
        "umbrella_ref": norm_umbrella,
        "status": norm_status,
        "goal_dir": rel_goal_dir,
        "obligations_required": norm_req,
        "obligations_accepted": norm_acc,
        "goal_commits": list(coord["goal_commits"].get(gid) or []),
        "active_goals_count": len(coord["active_goals"]),
        "goal": entry,
    }

def pause_goal(
    repo_root: Path,
    *,
    goal_id: str,
    reason: str = "",
    target_status: str = "PAUSED",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Explicitly pause or halt an ACTIVE/PAUSED Goal, revoking its active leases and bumping fencing_token."""
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {"ok": False, "code": "UNIFIED_STATE_REQUIRED", "error": "Unified state required."}
    gid = str(goal_id or "").strip()
    tgt = str(target_status or "PAUSED").strip().upper()
    if tgt not in {"PAUSED", "HALTED"}:
        return {"ok": False, "code": "INVALID_TARGET_STATUS", "error": f"Unsupported target status: {tgt!r}"}
    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    entry = coord["active_goals"].get(gid)
    if not isinstance(entry, dict):
        return {"ok": False, "code": "GOAL_NOT_FOUND", "error": f"Goal {gid!r} not registered."}
    cur_st = str(entry.get("status", "")).strip().upper()
    allowed_from = {"ACTIVE", "PAUSED"} if tgt == "HALTED" else {"ACTIVE"}
    if cur_st not in allowed_from:
        return {
            "ok": False,
            "code": "INVALID_PAUSE_TRANSITION",
            "error": f"Only an ACTIVE Goal can be paused (Goal {gid!r} is {cur_st!r}).",
        }
    now_iso = _COORD._format_iso_utc(now or datetime.now(UTC))
    revoked: list[str] = []
    for uk, lv in list((coord.get("leases") or {}).items()):
        if not isinstance(lv, dict):
            continue
        lgid = str(lv.get("goal_id") or (uk.split("/", 1)[0] if "/" in uk else "")).strip()
        if lgid == gid and str(lv.get("state", "ACTIVE")).strip().upper() in {"ACTIVE", "LOCKED", "RELEASING"}:
            lv["state"] = "REVOKED"
            lv["revoked_at"] = now_iso
            lv["revoke_reason"] = reason or ("goal_stopped" if tgt == "HALTED" else "goal_paused")
            revoked.append(uk)
    coord["fencing_token"] = int(coord.get("fencing_token", 0) or 0) + 1
    entry["status"] = tgt
    entry["paused_at"] = now_iso
    if reason:
        entry["pause_reason"] = str(reason).strip()
    entry["updated_at"] = now_iso
    _COORD.save_coordination(root, coord)
    return {
        "ok": True,
        "code": tgt,
        "goal_id": gid,
        "status": tgt,
        "fencing_token": coord["fencing_token"],
        "revoked_leases": revoked,
    }


def resume_goal(
    repo_root: Path,
    *,
    goal_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Explicitly resume a PAUSED Goal after verifying the single-branch slot is vacant."""
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {"ok": False, "code": "UNIFIED_STATE_REQUIRED", "error": "Unified state required."}
    gid = str(goal_id or "").strip()
    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    entry = coord["active_goals"].get(gid)
    if not isinstance(entry, dict):
        return {"ok": False, "code": "GOAL_NOT_FOUND", "error": f"Goal {gid!r} not registered."}
    cur_st = str(entry.get("status", "")).strip().upper()
    if cur_st not in {"PAUSED", "HALTED"}:
        return {
            "ok": False,
            "code": "INVALID_RESUME_TRANSITION",
            "error": f"Only a PAUSED or HALTED Goal can be resumed (Goal {gid!r} is {cur_st!r}).",
        }
    other_current = [
        ogid for ogid, oentry in sorted(coord["active_goals"].items())
        if ogid != gid
        and isinstance(oentry, dict)
        and str(oentry.get("status", "")).strip().upper() in {"ACTIVE", "ACCEPTED", "COMPLETED"}
    ]
    if other_current:
        return {
            "ok": False,
            "code": "CURRENT_GOAL_SLOT_OCCUPIED",
            "occupying_goals": other_current,
            "error": f"Cannot resume Goal {gid!r} while {other_current} occupies the branch slot.",
        }
    _cur_br = _COORD._git_output(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if _cur_br.startswith("dev/goal/"):
        _bound_gid = _cur_br[len("dev/goal/"):].strip()
        if _bound_gid and "/" not in _bound_gid and gid != _bound_gid:
            return {
                "ok": False,
                "code": "BRANCH_GOAL_MISMATCH",
                "error": f"Dedicated branch {_cur_br!r} is bound to {_bound_gid!r}, cannot resume {gid!r}.",
            }
    now_iso = _COORD._format_iso_utc(now or datetime.now(UTC))
    coord["fencing_token"] = int(coord.get("fencing_token", 0) or 0) + 1
    entry["status"] = "ACTIVE"
    entry["resumed_at"] = now_iso
    entry["updated_at"] = now_iso
    _COORD.save_coordination(root, coord)
    return {
        "ok": True,
        "code": "RESUMED",
        "goal_id": gid,
        "status": "ACTIVE",
        "fencing_token": coord["fencing_token"],
    }


def record_umbrella_acceptance(
    repo_root: Path,
    *,
    umbrella_ref: str,
    candidate_sha: str,
    integrated_candidate_accepted: bool = True,
    verified_by: str = "",
    notes: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record top-level integrated candidate acceptance for a shared `umbrella_ref` (U5-C3)."""
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required.",
        }

    umb = str(umbrella_ref or "").strip()
    sha = str(candidate_sha or "").strip()
    if not umb:
        return {
            "ok": False,
            "code": "INVALID_UMBRELLA_REF",
            "error_code": "INVALID_UMBRELLA_REF",
            "error": "umbrella_ref must be non-empty.",
        }
    if integrated_candidate_accepted and (not sha or not _COORD._HEX_COMMIT_RE.fullmatch(sha)):
        return {
            "ok": False,
            "code": "INVALID_CANDIDATE_SHA",
            "error_code": "INVALID_CANDIDATE_SHA",
            "error": f"candidate_sha must be a valid hex commit SHA; got {candidate_sha!r}.",
        }

    now_iso = _COORD._format_iso_utc(now or datetime.now(UTC))
    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    member_goals = sorted(
        gid
        for gid, entry in coord["active_goals"].items()
        if isinstance(entry, dict) and str(entry.get("umbrella_ref") or "").strip() == umb
    )
    existing = coord["umbrellas"].get(umb)
    rec = dict(existing) if isinstance(existing, dict) else {"umbrella_ref": umb, "created_at": now_iso}
    rec["umbrella_ref"] = umb
    rec["member_goals"] = member_goals
    rec["integrated_candidate_accepted"] = bool(integrated_candidate_accepted)
    rec["candidate_sha"] = sha
    if verified_by:
        rec["verified_by"] = str(verified_by).strip()
    if notes:
        rec["notes"] = str(notes).strip()
    rec["accepted_at"] = now_iso if integrated_candidate_accepted else ""
    rec["updated_at"] = now_iso
    coord["umbrellas"][umb] = rec
    _COORD.save_coordination(root, coord)

    return {
        "ok": True,
        "code": "UMBRELLA_CANDIDATE_RECORDED",
        "umbrella_ref": umb,
        "candidate_sha": sha,
        "integrated_candidate_accepted": bool(integrated_candidate_accepted),
        "member_goals": member_goals,
        "umbrella": rec,
    }

def decide_next_multigoal(
    repo_root: Path,
    *,
    umbrella_ref: str | None = None,
    capabilities: set[str] | list[str] | tuple[str, ...] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate all ACTIVE goals in `.agents/coordination.json` for multi-goal auto-continuation (U5-C3).

    - Evaluates both independent Goals and Goals grouped under a shared `umbrella_ref`.
    - Auto-continues across ready tasks in remaining active Goals when one Goal completes or waits.
    - Respects `max_concurrency`, active non-expired `leases`, `depends_on`, `artifact_deps`,
      `frozen_units`, and optional `node_requirement` capabilities with zero state migration.
    """
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "decision": "ERROR",
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "reason": "Unified state (.agents/coordination.json) is required for multi-goal scheduling.",
        }

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    max_conc = int(coord.get("max_concurrency", 1) or 1)
    fencing_token = int(coord.get("fencing_token", 0) or 0)
    filter_umb = str(umbrella_ref or "").strip() or None
    cap_set = {str(c).strip() for c in (capabilities or []) if str(c).strip()}

    active_leases: dict[str, dict[str, Any]] = {
        uk: lobj
        for uk, lobj in coord["leases"].items()
        if isinstance(lobj, dict) and _COORD._is_lease_active(lobj, now_utc)
    }
    active_lease_count = len(active_leases)
    active_leased_units = set(active_leases.keys())
    frozen_units = coord.get("frozen_units") or {}

    evaluated_goals: list[str] = []
    for gid in sorted(coord["active_goals"]):
        entry = coord["active_goals"].get(gid)
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "").strip().upper() != "ACTIVE":
            continue
        entry_umb = str(entry.get("umbrella_ref") or "").strip() or None
        if filter_umb is not None and entry_umb != filter_umb:
            continue
        evaluated_goals.append(gid)

    if active_lease_count >= max_conc:
        return {
            "ok": True,
            "decision": "SKIP",
            "code": "MAX_CONCURRENCY_REACHED",
            "reason": f"max_concurrency={max_conc} reached ({active_lease_count} active leases).",
            "available_slots": 0,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": evaluated_goals,
            "ready_candidates": [],
            "ready_to_release_goals": [],
            "waiting_goals": [],
            "goal_summaries": {},
        }

    ready_candidates: list[dict[str, Any]] = []
    ready_to_release_goals: list[str] = []
    waiting_goals: list[str] = []
    capability_blocked: list[dict[str, Any]] = []
    goal_summaries: dict[str, dict[str, Any]] = {}

    for gid in evaluated_goals:
        entry = coord["active_goals"][gid]
        entry_umb = str(entry.get("umbrella_ref") or "").strip() or None
        tasks = _COORD._load_goal_tasks_lightweight(root, goal_id=gid)
        if not tasks:
            goal_summaries[gid] = {
                "status": "NO_TASKS",
                "umbrella_ref": entry_umb,
                "ready_count": 0,
                "remaining_count": 0,
            }
            continue

        done_ids = {
            str(t.get("id") or "").strip()
            for t in tasks
            if str(t.get("status") or "").strip().upper() in {"DONE", "DEFERRED"}
        }
        remaining = [
            t
            for t in tasks
            if str(t.get("status") or "").strip().upper() not in {"DONE", "DEFERRED"}
        ]
        if not remaining:
            ready_to_release_goals.append(gid)
            goal_summaries[gid] = {
                "status": "READY_TO_RELEASE",
                "umbrella_ref": entry_umb,
                "ready_count": 0,
                "remaining_count": 0,
            }
            continue

        goal_ready = 0
        goal_waiting = 0
        goal_cap_blocked = 0
        for idx, t in enumerate(remaining):
            tid = str(t.get("id") or "").strip()
            t_status = str(t.get("status") or "").strip().upper()
            if not tid or t_status not in {"TODO", "IN_PROGRESS", "IN_REVIEW"}:
                continue
            unit_key = f"{gid}/{tid}"
            if unit_key in active_leased_units:
                goal_waiting += 1
                continue
            if unit_key in frozen_units:
                goal_waiting += 1
                continue
            deps = [str(d).strip() for d in (t.get("depends_on") or []) if str(d).strip()]
            if not all(d in done_ids for d in deps):
                goal_waiting += 1
                continue
            art_ok, _, _ = _COORD.check_artifact_deps_ready(coord, gid, t)
            if not art_ok:
                goal_waiting += 1
                continue
            node_req = str(t.get("node_requirement") or "").strip()
            if node_req and node_req not in cap_set:
                goal_cap_blocked += 1
                capability_blocked.append({
                    "goal_id": gid,
                    "task_id": tid,
                    "unit_key": unit_key,
                    "missing_capability": node_req,
                })
                continue

            try:
                rev_rounds = int(t.get("review_rounds", 0) or 0)
            except (TypeError, ValueError):
                rev_rounds = 0
            if t_status == "IN_REVIEW":
                prio, mode = 0, "REVIEW"
            elif t_status == "IN_PROGRESS" or rev_rounds > 0:
                prio, mode = 1, "REWORK"
            else:
                prio, mode = 2, "IMPLEMENT"

            goal_ready += 1
            ready_candidates.append({
                "_prio": prio,
                "_idx": idx,
                "goal_id": gid,
                "umbrella_ref": entry_umb,
                "task_id": tid,
                "unit_key": unit_key,
                "mode": mode,
                "status": t_status,
                "title": str(t.get("title") or ""),
                "write_scope": [str(x).strip() for x in (t.get("write_scope") or []) if str(x).strip()],
                "artifact_deps": list(t.get("artifact_deps") or []),
                "verify_cmd": str(t.get("verify_cmd") or ""),
            })

        if goal_ready > 0:
            g_state = "HAS_READY_TASKS"
        elif goal_waiting > 0:
            g_state = "WAITING"
            waiting_goals.append(gid)
        elif goal_cap_blocked > 0:
            g_state = "CAPABILITY_BLOCKED"
        else:
            g_state = "BLOCKED"
        goal_summaries[gid] = {
            "status": g_state,
            "umbrella_ref": entry_umb,
            "ready_count": goal_ready,
            "remaining_count": len(remaining),
            "waiting_count": goal_waiting,
        }

    available_slots = max(0, max_conc - active_lease_count)
    if ready_candidates:
        ready_candidates.sort(key=lambda c: (c["_prio"], c["goal_id"], c["_idx"]))
        clean_candidates = [
            {k: v for k, v in c.items() if not k.startswith("_")}
            for c in ready_candidates
        ]
        chosen = clean_candidates[0]
        return {
            "ok": True,
            "decision": "CLAIM",
            "code": "CLAIM",
            "goal_id": chosen["goal_id"],
            "umbrella_ref": chosen["umbrella_ref"],
            "task_id": chosen["task_id"],
            "unit_key": chosen["unit_key"],
            "mode": chosen["mode"],
            "status": chosen["status"],
            "title": chosen["title"],
            "ready_candidates": clean_candidates,
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "next_epoch": fencing_token + 1,
            "evaluated_goals": evaluated_goals,
            "ready_to_release_goals": ready_to_release_goals,
            "waiting_goals": waiting_goals,
            "goal_summaries": goal_summaries,
        }

    if not evaluated_goals:
        return {
            "ok": True,
            "decision": "IDLE",
            "code": "NO_ACTIVE_GOALS",
            "reason": "No ACTIVE goals matching filter in .agents/coordination.json.",
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": [],
            "ready_candidates": [],
            "ready_to_release_goals": [],
            "waiting_goals": [],
            "goal_summaries": {},
        }

    if ready_to_release_goals and len(ready_to_release_goals) == len(evaluated_goals):
        return {
            "ok": True,
            "decision": "READY_TO_RELEASE",
            "code": "READY_TO_RELEASE",
            "reason": f"All evaluated active goals are ready to release: {ready_to_release_goals}.",
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": evaluated_goals,
            "ready_candidates": [],
            "ready_to_release_goals": ready_to_release_goals,
            "waiting_goals": [],
            "goal_summaries": goal_summaries,
        }

    if capability_blocked:
        return {
            "ok": True,
            "decision": "SKIP_CAPABILITY",
            "code": "SKIP_CAPABILITY",
            "reason": "Remaining ready tasks across active goals require local capabilities.",
            "blocked_units": capability_blocked,
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": evaluated_goals,
            "ready_candidates": [],
            "ready_to_release_goals": ready_to_release_goals,
            "waiting_goals": waiting_goals,
            "goal_summaries": goal_summaries,
        }

    if waiting_goals or active_lease_count > 0:
        return {
            "ok": True,
            "decision": "WAIT",
            "code": "WAITING_ON_DEPENDENCIES_OR_LEASES",
            "reason": "Active goals are waiting on leases, frozen units, or dependencies.",
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": evaluated_goals,
            "ready_candidates": [],
            "ready_to_release_goals": ready_to_release_goals,
            "waiting_goals": waiting_goals,
            "goal_summaries": goal_summaries,
        }

    return {
        "ok": True,
        "decision": "BLOCKED_ALL",
        "code": "BLOCKED_ALL",
        "reason": "No executable tasks remaining across evaluated active goals.",
        "available_slots": available_slots,
        "active_lease_count": active_lease_count,
        "max_concurrency": max_conc,
        "fencing_token": fencing_token,
        "umbrella_ref": filter_umb,
        "evaluated_goals": evaluated_goals,
        "ready_candidates": [],
        "ready_to_release_goals": ready_to_release_goals,
        "waiting_goals": waiting_goals,
        "goal_summaries": goal_summaries,
    }

select_next_multigoal_work = decide_next_multigoal

def _read_json_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError):
        return None

def _inspect_goal_acceptance(
    repo_root: Path,
    coord: dict[str, Any],
    goal_id: str,
) -> dict[str, Any]:
    """Inspect a Goal's acceptance status and REQUIRED obligations across coordination.json,
    ACCEPTANCE.json, and RELEASE.json.
    """
    gid = str(goal_id or "").strip()
    active_goals = coord.get("active_goals") or {}
    entry = active_goals.get(gid)
    entry_dict = entry if isinstance(entry, dict) else {}
    goal_status = str(entry_dict.get("status") or "").strip().upper()
    goal_dir_rel = str(entry_dict.get("goal_dir") or f"{_COORD.GOALS_DIR_REL}/{gid}")
    goal_dir = Path(repo_root) / _COORD._normalize_rel_path(goal_dir_rel)

    required_obs: set[str] = set(_dedupe_str_list(entry_dict.get("obligations_required")))
    acc_doc = _read_json_dict(goal_dir / "ACCEPTANCE.json")
    if acc_doc:
        raw_obs = acc_doc.get("obligations")
        if isinstance(raw_obs, dict):
            for oid, meta in raw_obs.items():
                app = "REQUIRED"
                if isinstance(meta, dict):
                    app = str(meta.get("applicability") or "REQUIRED").strip().upper()
                if app == "REQUIRED" and str(oid).strip():
                    required_obs.add(str(oid).strip())
        raw_clauses = acc_doc.get("clauses")
        if isinstance(raw_clauses, list):
            for clause in raw_clauses:
                if not isinstance(clause, dict):
                    continue
                cid = str(clause.get("id") or "").strip()
                app = str(clause.get("applicability") or "REQUIRED").strip().upper()
                if cid and app == "REQUIRED":
                    required_obs.add(cid)

    accepted_obs: set[str] = set(_dedupe_str_list(entry_dict.get("obligations_accepted")))
    rel_doc = _read_json_dict(goal_dir / "RELEASE.json")
    has_release_json = rel_doc is not None
    release_accepted = False
    has_failed_obligation = False
    release_candidate_sha = ""

    if rel_doc is not None:
        release_candidate_sha = str(
            rel_doc.get("candidate_sha") or rel_doc.get("candidate") or ""
        ).strip()
        top_verdict = str(rel_doc.get("verdict") or rel_doc.get("status") or "").strip().upper()
        if rel_doc.get("accepted") is True or top_verdict in ACCEPTED_RELEASE_VERDICTS:
            release_accepted = True
        if top_verdict in FAILED_RELEASE_VERDICTS or rel_doc.get("accepted") is False:
            release_accepted = False

        for oid in _dedupe_str_list(rel_doc.get("accepted_obligations")):
            accepted_obs.add(oid)

        rel_obs = rel_doc.get("obligations")
        if isinstance(rel_obs, dict):
            for oid, meta in rel_obs.items():
                oid_s = str(oid).strip()
                if not oid_s:
                    continue
                if isinstance(meta, dict):
                    v = str(meta.get("verdict") or meta.get("status") or "").strip().upper()
                    if meta.get("accepted") is True or v in ACCEPTED_RELEASE_VERDICTS:
                        accepted_obs.add(oid_s)
                    elif meta.get("accepted") is False or v in FAILED_RELEASE_VERDICTS:
                        has_failed_obligation = True
                        accepted_obs.discard(oid_s)
                elif isinstance(meta, str):
                    v = meta.strip().upper()
                    if v in ACCEPTED_RELEASE_VERDICTS:
                        accepted_obs.add(oid_s)
                    elif v in FAILED_RELEASE_VERDICTS:
                        has_failed_obligation = True
                        accepted_obs.discard(oid_s)
                elif meta is True:
                    accepted_obs.add(oid_s)
                elif meta is False:
                    has_failed_obligation = True
                    accepted_obs.discard(oid_s)

        rel_clauses = rel_doc.get("clauses")
        if isinstance(rel_clauses, list):
            for clause in rel_clauses:
                if not isinstance(clause, dict):
                    continue
                cid = str(clause.get("id") or "").strip()
                if not cid:
                    continue
                v = str(clause.get("verdict") or clause.get("status") or "").strip().upper()
                if clause.get("accepted") is True or v in ACCEPTED_RELEASE_VERDICTS:
                    accepted_obs.add(cid)
                elif clause.get("accepted") is False or v in FAILED_RELEASE_VERDICTS:
                    has_failed_obligation = True
                    accepted_obs.discard(cid)

    missing_obs = sorted(required_obs - accepted_obs)
    is_accepted = (
        goal_status == "ACCEPTED"
        and has_release_json
        and release_accepted
        and not has_failed_obligation
        and len(missing_obs) == 0
    )

    return {
        "goal_id": gid,
        "registered": gid in active_goals,
        "status": goal_status,
        "has_release_json": has_release_json,
        "release_accepted": release_accepted,
        "has_failed_obligation": has_failed_obligation,
        "required_obligations": sorted(required_obs),
        "accepted_obligations": sorted(accepted_obs),
        "missing_obligations": missing_obs,
        "is_accepted": is_accepted,
        "release_candidate_sha": release_candidate_sha,
    }

def _sha_matches(expected: str, actual: str) -> bool:
    exp = str(expected or "").strip().lower()
    act = str(actual or "").strip().lower()
    if not exp:
        return True
    if not act:
        return False
    return act.startswith(exp) or exp.startswith(act)

def evaluate_umbrella_acceptance(
    repo_root: Path,
    *,
    umbrella_ref: str,
    candidate_sha: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate top-level acceptance for a shared `umbrella_ref` (U5-C3).

    Enforces two mandatory invariants:
    1. EVERY `REQUIRED` obligation across ALL member goals under `umbrella_ref` is `ACCEPTED`
       (rejecting with `UMBRELLA_OBLIGATION_INCOMPLETE` if any member goal or required clause
       is unaccepted/incomplete).
    2. An integrated candidate acceptance record (`integrated_candidate_accepted: true` with
       verified `candidate_sha`) exists for the umbrella (rejecting with
       `UMBRELLA_INTEGRATED_CANDIDATE_MISSING` if absent or mismatched).
    """
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "umbrella_accepted": False,
            "error": "Unified state (.agents/coordination.json) is required for check-umbrella.",
        }

    umb = str(umbrella_ref or "").strip()
    if not umb:
        return {
            "ok": False,
            "code": "INVALID_UMBRELLA_REF",
            "error_code": "INVALID_UMBRELLA_REF",
            "umbrella_accepted": False,
            "error": "umbrella_ref must be non-empty.",
        }

    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    member_goals = sorted(
        gid
        for gid, entry in coord["active_goals"].items()
        if isinstance(entry, dict) and str(entry.get("umbrella_ref") or "").strip() == umb
    )
    if not member_goals:
        return {
            "ok": False,
            "code": "UMBRELLA_NO_MEMBER_GOALS",
            "error_code": "UMBRELLA_NO_MEMBER_GOALS",
            "umbrella_ref": umb,
            "member_goals": [],
            "incomplete_goals": [],
            "missing_obligations": [],
            "integrated_candidate_accepted": False,
            "umbrella_accepted": False,
            "error": f"No member goals registered under umbrella_ref={umb!r}.",
        }

    incomplete_goals: list[str] = []
    missing_obligations: list[dict[str, str]] = []
    accepted_obligations: list[dict[str, str]] = []
    goal_reports: dict[str, dict[str, Any]] = {}

    for gid in member_goals:
        info = _inspect_goal_acceptance(root, coord, gid)
        goal_reports[gid] = info
        for oid in info["accepted_obligations"]:
            accepted_obligations.append({"goal_id": gid, "obligation_id": oid})
        for oid in info["missing_obligations"]:
            missing_obligations.append({"goal_id": gid, "obligation_id": oid})
        if not info["is_accepted"]:
            incomplete_goals.append(gid)

    umb_rec = coord["umbrellas"].get(umb)
    umb_dict = dict(umb_rec) if isinstance(umb_rec, dict) else {}
    file_umb_rel = _read_json_dict(root / ".agents" / "umbrellas" / umb / "RELEASE.json")
    if file_umb_rel:
        if file_umb_rel.get("integrated_candidate_accepted") is True:
            umb_dict["integrated_candidate_accepted"] = True
        if file_umb_rel.get("candidate_sha") and not umb_dict.get("candidate_sha"):
            umb_dict["candidate_sha"] = str(file_umb_rel["candidate_sha"]).strip()

    recorded_integrated = bool(umb_dict.get("integrated_candidate_accepted"))
    recorded_sha = str(umb_dict.get("candidate_sha") or "").strip()
    expected_sha = str(candidate_sha or "").strip()
    sha_valid = bool(recorded_sha and _COORD._HEX_COMMIT_RE.fullmatch(recorded_sha))
    sha_ok = sha_valid and _sha_matches(expected_sha, recorded_sha)
    integrated_ok = recorded_integrated and sha_ok

    if incomplete_goals or missing_obligations:
        return {
            "ok": False,
            "code": "UMBRELLA_OBLIGATION_INCOMPLETE",
            "error_code": "UMBRELLA_OBLIGATION_INCOMPLETE",
            "umbrella_ref": umb,
            "member_goals": member_goals,
            "incomplete_goals": incomplete_goals,
            "missing_obligations": missing_obligations,
            "accepted_obligations": accepted_obligations,
            "integrated_candidate_accepted": integrated_ok,
            "candidate_sha": recorded_sha,
            "umbrella_accepted": False,
            "goal_reports": goal_reports,
            "error": (
                f"UMBRELLA_OBLIGATION_INCOMPLETE: umbrella {umb!r} has unaccepted member "
                f"goals {incomplete_goals} or missing required obligations {missing_obligations}."
            ),
        }

    if not integrated_ok:
        return {
            "ok": False,
            "code": "UMBRELLA_INTEGRATED_CANDIDATE_MISSING",
            "error_code": "UMBRELLA_INTEGRATED_CANDIDATE_MISSING",
            "umbrella_ref": umb,
            "member_goals": member_goals,
            "incomplete_goals": [],
            "missing_obligations": [],
            "accepted_obligations": accepted_obligations,
            "integrated_candidate_accepted": False,
            "candidate_sha": recorded_sha,
            "expected_candidate_sha": expected_sha,
            "umbrella_accepted": False,
            "goal_reports": goal_reports,
            "error": (
                f"UMBRELLA_INTEGRATED_CANDIDATE_MISSING: umbrella {umb!r} requires a verified "
                f"integrated candidate acceptance record (integrated_candidate_accepted=true, "
                f"valid candidate_sha)."
            ),
        }

    return {
        "ok": True,
        "code": "UMBRELLA_ACCEPTED",
        "error_code": "",
        "umbrella_ref": umb,
        "member_goals": member_goals,
        "incomplete_goals": [],
        "missing_obligations": [],
        "accepted_obligations": accepted_obligations,
        "integrated_candidate_accepted": True,
        "candidate_sha": recorded_sha,
        "umbrella_accepted": True,
        "goal_reports": goal_reports,
    }

def _git_is_ancestor(repo_root: Path, ancestor_sha: str, descendant_ref: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "merge-base", "--is-ancestor", ancestor_sha, descendant_ref],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.returncode == 0

def check_release_piggyback(
    repo_root: Path,
    *,
    target_goals: list[str] | tuple[str, ...],
    branch_goals: list[str] | tuple[str, ...] | None = None,
    candidate_sha: str = "",
    candidate_reverified: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Anti-piggyback release gate (`UNACCEPTED_GOAL_PIGGYBACK`, §5.3, U5-C4).

    Inspects all goals whose commits/changes are present on the release candidate branch
    (`branch_goals`, or inferred from `coordination.json` `active_goals` / `goal_commits`
    reachable from `candidate_sha`).
    - If ANY non-target goal present on the branch is NOT `ACCEPTED` (status != ACCEPTED or
      missing valid `RELEASE.json` acceptance) while releasing `target_goals`, hard-rejects
      with `error_code: "UNACCEPTED_GOAL_PIGGYBACK"`, `piggyback_detected: True`, and
      `unaccepted_goals`.
    - If an independent clean candidate excludes unaccepted goals, requires
      `candidate_reverified: True` before allowing release (`ok: True`, `release_allowed: True`).
    """
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "piggyback_detected": False,
            "release_allowed": False,
            "error": "Unified state (.agents/coordination.json) is required for check-release-gate.",
        }

    norm_targets = _dedupe_str_list(target_goals)
    if not norm_targets:
        return {
            "ok": False,
            "code": "INVALID_TARGET_GOALS",
            "error_code": "INVALID_TARGET_GOALS",
            "piggyback_detected": False,
            "release_allowed": False,
            "error": "target_goals must contain at least one goal_id.",
        }

    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    norm_sha = str(candidate_sha or "").strip()

    explicit_branch = _dedupe_str_list(branch_goals)
    if explicit_branch:
        effective_branch_goals = _dedupe_str_list([*explicit_branch, *norm_targets])
    else:
        inferred: list[str] = []
        goal_commits = coord.get("goal_commits") or {}
        inspect_ref = norm_sha or _COORD._git_output(root, "rev-parse", "HEAD").strip()

        # Discover goals from both coordination.json active_goals AND actual .agents/goals/*/ files
        discovered_gids: list[str] = []
        for gid in sorted(coord["active_goals"]):
            entry = coord["active_goals"][gid]
            if isinstance(entry, dict) and str(entry.get("status") or "").strip().upper() != "ARCHIVED":
                discovered_gids.append(gid)

        goals_root = root / _COORD.GOALS_DIR_REL
        if not norm_sha and goals_root.is_dir():
            for gpath in sorted(goals_root.iterdir()):
                if gpath.is_dir() and ((gpath / "TASKS.yaml").is_file() or (gpath / "RELEASE.json").is_file() or (gpath / "GOAL.md").is_file()):
                    if gpath.name not in discovered_gids:
                        entry = coord["active_goals"].get(gpath.name)
                        if not (isinstance(entry, dict) and str(entry.get("status") or "").strip().upper() == "ARCHIVED"):
                            discovered_gids.append(gpath.name)
        elif inspect_ref:
            tree_goals = _COORD._git_output(root, "ls-tree", "-r", "--name-only", inspect_ref, "--", _COORD.GOALS_DIR_REL)
            for rel_p in tree_goals.splitlines():
                parts = rel_p.strip().split("/")
                if len(parts) >= 4 and parts[0] == ".agents" and parts[1] == "goals":
                    gid = parts[2]
                    if gid and gid not in discovered_gids:
                        entry = coord["active_goals"].get(gid)
                        if not (isinstance(entry, dict) and str(entry.get("status") or "").strip().upper() == "ARCHIVED"):
                            discovered_gids.append(gid)

        if norm_sha and isinstance(goal_commits, dict) and goal_commits:
            for gid in discovered_gids:
                commits = _dedupe_str_list(goal_commits.get(gid))
                if commits:
                    if any(_git_is_ancestor(root, c, norm_sha) for c in commits):
                        inferred.append(gid)
                else:
                    # Check if goal directory exists in candidate_sha tree
                    if _COORD._git_output(root, "ls-tree", "-r", "--name-only", norm_sha, "--", f"{_COORD.GOALS_DIR_REL}/{gid}").strip():
                        inferred.append(gid)
        else:
            inferred.extend(discovered_gids)
        effective_branch_goals = _dedupe_str_list([*inferred, *norm_targets])

    target_set = set(norm_targets)
    branch_set = set(effective_branch_goals)
    goal_reports: dict[str, dict[str, Any]] = {}
    unaccepted_goals: list[str] = []
    piggyback_goals: list[str] = []

    for gid in effective_branch_goals:
        info = _inspect_goal_acceptance(root, coord, gid)
        goal_reports[gid] = info
        if not info["is_accepted"]:
            unaccepted_goals.append(gid)
            if gid not in target_set:
                piggyback_goals.append(gid)

    if piggyback_goals:
        return {
            "ok": False,
            "code": "UNACCEPTED_GOAL_PIGGYBACK",
            "error_code": "UNACCEPTED_GOAL_PIGGYBACK",
            "piggyback_detected": True,
            "release_allowed": False,
            "target_goals": norm_targets,
            "branch_goals": effective_branch_goals,
            "unaccepted_goals": unaccepted_goals,
            "piggyback_goals": piggyback_goals,
            "candidate_sha": norm_sha,
            "candidate_reverified": bool(candidate_reverified),
            "goal_reports": goal_reports,
            "error": (
                f"UNACCEPTED_GOAL_PIGGYBACK: release candidate carries unaccepted goal(s) "
                f"{piggyback_goals} alongside target goal(s) {norm_targets}."
            ),
        }

    if unaccepted_goals:
        return {
            "ok": False,
            "code": "TARGET_GOAL_NOT_ACCEPTED",
            "error_code": "TARGET_GOAL_NOT_ACCEPTED",
            "piggyback_detected": False,
            "release_allowed": False,
            "target_goals": norm_targets,
            "branch_goals": effective_branch_goals,
            "unaccepted_goals": unaccepted_goals,
            "piggyback_goals": [],
            "candidate_sha": norm_sha,
            "candidate_reverified": bool(candidate_reverified),
            "goal_reports": goal_reports,
            "error": (
                f"TARGET_GOAL_NOT_ACCEPTED: target goal(s) {unaccepted_goals} are not yet "
                "accepted with valid RELEASE.json."
            ),
        }

    excluded_unaccepted_goals: list[str] = []
    for gid in sorted(coord["active_goals"]):
        if gid in branch_set:
            continue
        entry = coord["active_goals"][gid]
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "").strip().upper() == "ARCHIVED":
            continue
        if not _inspect_goal_acceptance(root, coord, gid)["is_accepted"]:
            excluded_unaccepted_goals.append(gid)

    if excluded_unaccepted_goals and not candidate_reverified:
        return {
            "ok": False,
            "code": "CANDIDATE_REVERIFICATION_REQUIRED",
            "error_code": "CANDIDATE_REVERIFICATION_REQUIRED",
            "piggyback_detected": False,
            "release_allowed": False,
            "target_goals": norm_targets,
            "branch_goals": effective_branch_goals,
            "unaccepted_goals": [],
            "piggyback_goals": [],
            "excluded_unaccepted_goals": excluded_unaccepted_goals,
            "candidate_sha": norm_sha,
            "candidate_reverified": False,
            "goal_reports": goal_reports,
            "error": (
                f"Independent release candidate excludes unaccepted goal(s) "
                f"{excluded_unaccepted_goals}; full re-verification (--candidate-reverified) "
                "is required before release."
            ),
        }

    return {
        "ok": True,
        "code": "RELEASE_GATE_PASSED",
        "error_code": "",
        "piggyback_detected": False,
        "release_allowed": True,
        "target_goals": norm_targets,
        "branch_goals": effective_branch_goals,
        "unaccepted_goals": [],
        "piggyback_goals": [],
        "excluded_unaccepted_goals": excluded_unaccepted_goals,
        "candidate_sha": norm_sha,
        "candidate_reverified": bool(candidate_reverified),
        "goal_reports": goal_reports,
    }

def prepare_clean_release_candidate(
    repo_root: Path,
    *,
    target_goals: list[str] | tuple[str, ...],
    base_ref: str = "main",
    candidate_branch: str = "",
    goal_commits: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Create an independent clean release candidate branch excluding unaccepted goals (U5-C4).

    Uses an isolated temporary `git worktree` rooted at `base_ref` and cherry-picks ONLY
    the commits belonging to accepted `target_goals`, leaving the caller's working tree
    untouched. The resulting `candidate_sha` MUST undergo full re-verification before
    passing `check_release_piggyback(..., candidate_reverified=True)`.
    """
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required.",
        }

    norm_targets = _dedupe_str_list(target_goals)
    if not norm_targets:
        return {
            "ok": False,
            "code": "INVALID_TARGET_GOALS",
            "error_code": "INVALID_TARGET_GOALS",
            "error": "target_goals must contain at least one goal_id.",
        }

    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    unaccepted_targets = [
        gid for gid in norm_targets if not _inspect_goal_acceptance(root, coord, gid)["is_accepted"]
    ]
    if unaccepted_targets:
        return {
            "ok": False,
            "code": "TARGET_GOAL_NOT_ACCEPTED",
            "error_code": "TARGET_GOAL_NOT_ACCEPTED",
            "unaccepted_goals": unaccepted_targets,
            "error": f"Cannot prepare clean candidate for unaccepted target goal(s): {unaccepted_targets}.",
        }

    commits_map = goal_commits if goal_commits is not None else (coord.get("goal_commits") or {})
    picked_commits: list[str] = []
    for gid in norm_targets:
        for sha in _dedupe_str_list(commits_map.get(gid)):
            if sha not in picked_commits:
                picked_commits.append(sha)

    if not picked_commits:
        # Auto-discover target goal commits from git log base_ref..HEAD
        non_target_gids = {
            g for g in coord["active_goals"] if g not in set(norm_targets)
        }
        revs = [
            r.strip()
            for r in _COORD._git_output(root, "rev-list", "--reverse", "--first-parent", f"{base_ref}..HEAD").splitlines()
            if r.strip()
        ]
        for rev in revs:
            c_files = [
                f.strip()
                for f in _COORD._git_output(root, "diff-tree", "--no-commit-id", "--name-only", "-r", rev).splitlines()
                if f.strip()
            ]
            subj = _COORD._git_output(root, "show", "-s", "--format=%s", rev).strip()
            touches_non_target = any(
                any(f.startswith(f"{_COORD.GOALS_DIR_REL}/{ng}/") for ng in non_target_gids)
                for f in c_files
            ) or any(re.search(rf"\b{re.escape(ng)}\b", subj) for ng in non_target_gids)
            touches_target = any(
                any(f.startswith(f"{_COORD.GOALS_DIR_REL}/{tg}/") for tg in norm_targets)
                for f in c_files
            ) or any(re.search(rf"\b{re.escape(tg)}\b", subj) for tg in norm_targets)
            if touches_target and not touches_non_target and rev not in picked_commits:
                picked_commits.append(rev)

    if not picked_commits:
        return {
            "ok": False,
            "code": "NO_GOAL_COMMITS",
            "error_code": "NO_GOAL_COMMITS",
            "target_goals": norm_targets,
            "error": f"No commits registered for target goal(s) {norm_targets}.",
        }

    target_set = set(norm_targets)
    excluded_goals = sorted(
        gid
        for gid in coord["active_goals"]
        if gid not in target_set
        and str(coord["active_goals"][gid].get("status") or "").strip().upper() != "ARCHIVED"
    )
    branch_name = str(candidate_branch or "").strip() or f"release/clean-{'-'.join(norm_targets)}"

    tmp_dir = Path(tempfile.mkdtemp(prefix="forge-clean-cand-"))
    wt_dir = tmp_dir / "wt"
    try:
        add_proc = subprocess.run(
            ["git", "-C", str(root), "worktree", "add", "--detach", str(wt_dir), base_ref],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if add_proc.returncode != 0:
            return {
                "ok": False,
                "code": "WORKTREE_CREATE_FAILED",
                "error_code": "WORKTREE_CREATE_FAILED",
                "error": (add_proc.stderr or add_proc.stdout).strip(),
            }

        for sha in picked_commits:
            cp_proc = subprocess.run(
                ["git", "-C", str(wt_dir), "cherry-pick", sha],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if cp_proc.returncode != 0:
                subprocess.run(
                    ["git", "-C", str(wt_dir), "cherry-pick", "--abort"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                return {
                    "ok": False,
                    "code": "CLEAN_CANDIDATE_CONFLICT",
                    "error_code": "CLEAN_CANDIDATE_CONFLICT",
                    "failed_commit": sha,
                    "error": f"Cherry-pick conflict for {sha}: {(cp_proc.stderr or cp_proc.stdout).strip()}",
                }

        rev_proc = subprocess.run(
            ["git", "-C", str(wt_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        new_sha = rev_proc.stdout.strip()
        branch_proc = subprocess.run(
            ["git", "-C", str(root), "branch", "-f", branch_name, new_sha],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if branch_proc.returncode != 0:
            return {
                "ok": False,
                "code": "BRANCH_UPDATE_FAILED",
                "error_code": "BRANCH_UPDATE_FAILED",
                "error": (branch_proc.stderr or branch_proc.stdout).strip(),
            }
        return {
            "ok": True,
            "code": "CLEAN_CANDIDATE_PREPARED",
            "candidate_branch": branch_name,
            "candidate_sha": new_sha,
            "base_ref": base_ref,
            "included_goals": norm_targets,
            "excluded_goals": excluded_goals,
            "picked_commits": picked_commits,
            "requires_reverification": True,
        }
    finally:
        subprocess.run(
            ["git", "-C", str(root), "worktree", "remove", "--force", str(wt_dir)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        shutil.rmtree(tmp_dir, ignore_errors=True)
