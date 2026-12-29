"""Integration conflict classification, fair CAS queue, tx confirmation, and work-unit integration."""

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


_COORDINATION_CHURN_RE = re.compile(
    r"^(?:\.agents/coordination\.json|\.agents/lock\.json|"
    r"\.agents/current/(?:PROGRESS\.jsonl|HANDOFF\.md)|"
    r"\.agents/goals/[^/]+/(?:PROGRESS\.jsonl|HANDOFF\.md))$"
)

DEFAULT_PRIORITY_AFTER_RETRIES = 2

DEFAULT_DEGRADATION_THRESHOLD = 2

def _is_coordination_churn_path(path: str) -> bool:
    norm = _COORD._normalize_rel_path(path)
    return bool(norm and _COORDINATION_CHURN_RE.match(norm))

def _normalize_str_list(items: list[str] | tuple[str, ...] | set[str] | None, *, as_paths: bool = False) -> list[str]:
    if not items:
        return []
    out: set[str] = set()
    for raw in items:
        val = _COORD._normalize_rel_path(str(raw)) if as_paths else str(raw or "").strip()
        if val:
            out.add(val)
    return sorted(out)

def classify_integration_conflict(
    *,
    unit_changed_files: list[str] | tuple[str, ...] | None = None,
    sibling_changed_files: list[str] | tuple[str, ...] | None = None,
    unit_shared_contracts: list[str] | tuple[str, ...] | None = None,
    sibling_shared_contracts: list[str] | tuple[str, ...] | None = None,
    contract_changed_files: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Classify an integration candidate's overlap against sibling changes (§5.3, U5-C4).

    Categories:
    - `FILE_OVERLAP_CONFLICT`: direct overlap on non-coordination modified files.
    - `SHARED_CONTRACT_SEMANTIC_CONFLICT`: disjoint files that touch overlapping
      `shared_contracts` identifiers.
    - `COORDINATION_CHURN_NON_CONFLICT`: only `.agents/coordination.json` / unrelated
      sibling coordination state changed -> benign, eligible for verification reuse.
    - `DISJOINT_PRODUCT_CHANGE`: disjoint non-coordination files with no shared-contract
      overlap (no direct conflict, though digest drift still requires re-verification).
    """
    unit_files = _normalize_str_list(
        list(unit_changed_files or []) + list(contract_changed_files or []),
        as_paths=True,
    )
    sib_files = _normalize_str_list(sibling_changed_files, as_paths=True)
    unit_contracts = _normalize_str_list(unit_shared_contracts, as_paths=False)
    sib_contracts = _normalize_str_list(sibling_shared_contracts, as_paths=False)

    unit_prod = sorted(p for p in unit_files if not _is_coordination_churn_path(p))
    sib_prod = sorted(p for p in sib_files if not _is_coordination_churn_path(p))

    overlapping_files = sorted(set(unit_prod) & set(sib_prod))
    overlapping_contracts = sorted(set(unit_contracts) & set(sib_contracts))

    if overlapping_files:
        cause_key = f"FILE_OVERLAP_CONFLICT:{','.join(overlapping_files)}"
        return {
            "ok": False,
            "category": "FILE_OVERLAP_CONFLICT",
            "code": "FILE_OVERLAP_CONFLICT",
            "is_conflict": True,
            "disjoint_files": False,
            "eligible_for_reuse": False,
            "overlapping_files": overlapping_files,
            "overlapping_contracts": overlapping_contracts,
            "unit_product_files": unit_prod,
            "sibling_product_files": sib_prod,
            "cause_key": cause_key,
            "error": f"Direct file overlap conflict on: {overlapping_files}",
        }

    if overlapping_contracts:
        cause_key = f"SHARED_CONTRACT_SEMANTIC_CONFLICT:{','.join(overlapping_contracts)}"
        return {
            "ok": False,
            "category": "SHARED_CONTRACT_SEMANTIC_CONFLICT",
            "code": "SHARED_CONTRACT_SEMANTIC_CONFLICT",
            "is_conflict": True,
            "disjoint_files": True,
            "eligible_for_reuse": False,
            "overlapping_files": [],
            "overlapping_contracts": overlapping_contracts,
            "unit_product_files": unit_prod,
            "sibling_product_files": sib_prod,
            "cause_key": cause_key,
            "error": (
                "Disjoint files touch overlapping shared contracts "
                f"({overlapping_contracts}); semantic conflict rejected."
            ),
        }

    if not sib_prod and not _normalize_str_list(contract_changed_files, as_paths=True):
        return {
            "ok": True,
            "category": "COORDINATION_CHURN_NON_CONFLICT",
            "code": "COORDINATION_CHURN_NON_CONFLICT",
            "is_conflict": False,
            "disjoint_files": True,
            "eligible_for_reuse": True,
            "overlapping_files": [],
            "overlapping_contracts": [],
            "unit_product_files": unit_prod,
            "sibling_product_files": sib_prod,
            "cause_key": "",
        }

    return {
        "ok": True,
        "category": "DISJOINT_PRODUCT_CHANGE",
        "code": "DISJOINT_PRODUCT_CHANGE",
        "is_conflict": False,
        "disjoint_files": True,
        "eligible_for_reuse": False,
        "overlapping_files": [],
        "overlapping_contracts": [],
        "unit_product_files": unit_prod,
        "sibling_product_files": sib_prod,
        "cause_key": "",
    }

def _record_conflict_and_maybe_degrade(
    coord: dict[str, Any],
    *,
    unit_key: str,
    goal_id: str,
    task_id: str,
    owner: str,
    classification: dict[str, Any],
    degradation_threshold: int = DEFAULT_DEGRADATION_THRESHOLD,
    now_iso: str = "",
) -> dict[str, Any]:
    """Append a conflict to `coord['conflict_history']` and auto-degrade to serial on repeated identical causes."""
    cause_key = str(classification.get("cause_key") or "").strip()
    is_conflict = bool(classification.get("is_conflict"))
    cur_max = int(coord.get("max_concurrency", 1) or 1)
    if not is_conflict or not cause_key:
        return {
            "degraded_to_serial": bool(coord.get("degraded_to_serial", False)),
            "degradation_reason": str(coord.get("degradation_reason") or ""),
            "max_concurrency": cur_max,
            "consecutive_identical_conflicts": 0,
            "cause_key": cause_key,
        }

    ts = now_iso or _COORD._format_iso_utc(datetime.now(UTC))
    history = coord.setdefault("conflict_history", [])
    if not isinstance(history, list):
        history = []
        coord["conflict_history"] = history

    history.append({
        "unit_key": unit_key,
        "goal_id": goal_id,
        "task_id": task_id,
        "owner": owner,
        "category": str(classification.get("category") or ""),
        "cause_key": cause_key,
        "overlapping_files": list(classification.get("overlapping_files") or []),
        "overlapping_contracts": list(classification.get("overlapping_contracts") or []),
        "recorded_at": ts,
    })

    consecutive = 0
    for item in reversed(history):
        if isinstance(item, dict) and str(item.get("cause_key") or "").strip() == cause_key:
            consecutive += 1
        else:
            break

    threshold = max(1, int(degradation_threshold))
    degraded = bool(coord.get("degraded_to_serial", False))
    degradation_reason = str(coord.get("degradation_reason") or "")
    if consecutive >= threshold:
        coord["max_concurrency"] = 1
        coord["degraded_to_serial"] = True
        coord["degradation_reason"] = "REPEATED_IDENTICAL_CONFLICT"
        coord["degraded_at"] = ts
        degraded = True
        degradation_reason = "REPEATED_IDENTICAL_CONFLICT"

    return {
        "degraded_to_serial": degraded,
        "degradation_reason": degradation_reason,
        "max_concurrency": int(coord.get("max_concurrency", 1) or 1),
        "consecutive_identical_conflicts": consecutive,
        "cause_key": cause_key,
        "conflict_history_len": len(history),
    }

def record_integration_conflict(
    repo_root: Path,
    *,
    classification: dict[str, Any],
    goal_id: str = "",
    task_id: str = "",
    owner: str = "",
    degradation_threshold: int = DEFAULT_DEGRADATION_THRESHOLD,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Persist a classified integration conflict into `.agents/coordination.json` and apply serial degradation."""
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required to record integration conflicts.",
        }
    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    unit_key = f"{gid}/{tid}" if gid and tid else (tid or gid)
    now_iso = _COORD._format_iso_utc(now or datetime.now(UTC))
    deg = _record_conflict_and_maybe_degrade(
        coord,
        unit_key=unit_key,
        goal_id=gid,
        task_id=tid,
        owner=str(owner or "").strip(),
        classification=classification,
        degradation_threshold=degradation_threshold,
        now_iso=now_iso,
    )
    _COORD.save_coordination(root, coord)
    return {"ok": True, **deg}

def _find_queue_index(queue: list[dict[str, Any]], unit_key: str) -> int:
    for idx, entry in enumerate(queue):
        if isinstance(entry, dict) and str(entry.get("unit_key") or "").strip() == unit_key:
            return idx
    return -1

def _upsert_queue_entry(
    queue: list[dict[str, Any]],
    *,
    unit_key: str,
    goal_id: str,
    task_id: str,
    owner: str,
    tx_id: str,
    priority_after_retries: int,
    now_iso: str,
) -> tuple[dict[str, Any], int]:
    threshold = max(1, int(priority_after_retries))
    idx = _find_queue_index(queue, unit_key)
    if idx >= 0:
        entry = queue[idx]
        retries = int(entry.get("retries", 0) or 0) + 1
        entry["retries"] = retries
        entry["owner"] = owner or str(entry.get("owner") or "")
        if tx_id:
            entry["tx_id"] = tx_id
        entry["last_attempt_at"] = now_iso
        entry["priority_promoted"] = bool(entry.get("priority_promoted", False)) or (retries >= threshold)
        return entry, idx

    entry = {
        "unit_key": unit_key,
        "goal_id": goal_id,
        "task_id": task_id,
        "owner": owner,
        "tx_id": tx_id,
        "retries": 1,
        "enqueued_at": now_iso,
        "last_attempt_at": now_iso,
        "priority_promoted": 1 >= threshold,
    }
    queue.append(entry)
    return entry, len(queue) - 1

def _remove_queue_entry(queue: list[dict[str, Any]], unit_key: str) -> bool:
    idx = _find_queue_index(queue, unit_key)
    if idx >= 0:
        queue.pop(idx)
        return True
    return False

def check_fair_cas_turn(
    coord: dict[str, Any],
    unit_key: str,
    *,
    priority_after_retries: int = DEFAULT_PRIORITY_AFTER_RETRIES,
) -> tuple[bool, dict[str, Any] | None]:
    """Return `(allowed, head_priority_waiter)` for bounded fair CAS ordering."""
    threshold = max(1, int(priority_after_retries))
    queue = coord.get("integration_queue") or []
    head_waiter: dict[str, Any] | None = None
    for entry in queue:
        if not isinstance(entry, dict):
            continue
        retries = int(entry.get("retries", 0) or 0)
        promoted = bool(entry.get("priority_promoted", False)) or (retries >= threshold)
        if promoted:
            head_waiter = entry
            break
    if head_waiter is not None and str(head_waiter.get("unit_key") or "").strip() != unit_key:
        return False, head_waiter
    return True, head_waiter

def enqueue_fair_cas_waiter(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    tx_id: str = "",
    priority_after_retries: int = DEFAULT_PRIORITY_AFTER_RETRIES,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record CAS contention for a work unit in the bounded fair `integration_queue`."""
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for fair CAS queue.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    if not gid or not tid or not own:
        return {
            "ok": False,
            "code": "INVALID_QUEUE_PARAMS",
            "error": "goal_id, task_id, and owner must be non-empty.",
        }
    unit_key = f"{gid}/{tid}"
    now_iso = _COORD._format_iso_utc(now or datetime.now(UTC))
    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
    queue = coord["integration_queue"]
    entry, pos = _upsert_queue_entry(
        queue,
        unit_key=unit_key,
        goal_id=gid,
        task_id=tid,
        owner=own,
        tx_id=str(tx_id or "").strip(),
        priority_after_retries=priority_after_retries,
        now_iso=now_iso,
    )
    _COORD.save_coordination(root, coord)
    return {
        "ok": True,
        "code": "ENQUEUED",
        "unit_key": unit_key,
        "retries": entry["retries"],
        "priority_promoted": entry["priority_promoted"],
        "priority_after_retries": max(1, int(priority_after_retries)),
        "queue_position": pos,
        "queue_length": len(queue),
        "entry": entry,
    }

def _reconcile_committed_tx_lease(
    coord: dict[str, Any],
    *,
    tx_id: str,
    unit_key: str = "",
    now_iso: str = "",
) -> tuple[str, bool]:
    """Reconcile any lingering in-flight lease for an already-committed `tx_id` to `INTEGRATED`."""
    ts = now_iso or _COORD._format_iso_utc(datetime.now(UTC))
    meta = coord.get("committed_tx_meta") or {}
    target_uk = str(unit_key or "").strip()
    if not target_uk and isinstance(meta.get(tx_id), dict):
        target_uk = str(meta[tx_id].get("unit_key") or "").strip()

    leases = coord.get("leases") or {}
    if not target_uk:
        for uk, lobj in leases.items():
            if isinstance(lobj, dict) and str(lobj.get("tx_id") or "").strip() == tx_id:
                target_uk = uk
                break

    reconciled = False
    if target_uk and isinstance(leases.get(target_uk), dict):
        lease = leases[target_uk]
        if _COORD._lease_state(lease) != "INTEGRATED" or str(lease.get("tx_id") or "").strip() != tx_id:
            for res in lease.get("resources") or []:
                r_key = str(res).strip()
                if r_key and r_key in coord["resources"]:
                    del coord["resources"][r_key]
            lease["state"] = "INTEGRATED"
            lease["tx_id"] = tx_id
            lease["resources"] = []
            lease["reconciled_at"] = ts
            lease.setdefault("integrated_at", ts)
            reconciled = True
        if _remove_queue_entry(coord["integration_queue"], target_uk):
            reconciled = True

    return target_uk, reconciled

def confirm_committed_tx(
    repo_root: Path,
    *,
    tx_id: str,
    goal_id: str = "",
    task_id: str = "",
    remote: str = "",
    branch: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Idempotent crash recovery via `committed_tx_ids` (§5.3, U5-C4).

    - When `remote` and `branch` are provided, Forge itself fetches `<remote>/<branch>`,
      reads `.agents/coordination.json` directly from `<remote>/<branch>` via `git show`,
      verifies `tx_id in committed_tx_ids`, and idempotently reconciles local state after
      a lost-confirmation crash with zero duplicate merges.
    - If `tx_id` is in `committed_tx_ids`: returns `ok: True, status: "ALREADY_COMMITTED",
      idempotent_replay: True, duplicate_merge_prevented: True` and reconciles any lingering
      in-flight lease cleanly to `INTEGRATED` with zero duplicate merges.
    - If `tx_id` is NOT in `committed_tx_ids`: returns `ok: False, status: "NOT_COMMITTED",
      error_code: "TX_NOT_FOUND"` so the caller knows it is safe to retry.
    """
    root = Path(repo_root)
    tx = str(tx_id or "").strip()
    if not tx:
        return {
            "ok": False,
            "code": "INVALID_TX_ID",
            "error_code": "INVALID_TX_ID",
            "status": "ERROR",
            "error": "tx_id must be non-empty.",
        }

    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    unit_key = f"{gid}/{tid}" if gid and tid else ""
    now_iso = _COORD._format_iso_utc(now or datetime.now(UTC))

    norm_remote = str(remote or "").strip()
    norm_branch = str(branch or "").strip()
    if norm_remote and norm_branch:
        fetch_proc = _COORD._git_run(root, "fetch", "--no-tags", norm_remote, f"refs/heads/{norm_branch}")
        if fetch_proc.returncode != 0:
            return {
                "ok": False,
                "code": "REMOTE_FETCH_FAILED",
                "error_code": "REMOTE_FETCH_FAILED",
                "status": "ERROR",
                "remote": norm_remote,
                "branch": norm_branch,
                "error": (fetch_proc.stderr or fetch_proc.stdout).strip() or f"git fetch {norm_remote} {norm_branch} failed",
            }
        remote_tip = _COORD._git_output(root, "rev-parse", "FETCH_HEAD").strip()
        raw_remote_coord = _COORD._git_output(root, "show", f"{remote_tip}:{_COORD.COORDINATION_REL}")
        if not raw_remote_coord.strip():
            return {
                "ok": False,
                "code": "UNIFIED_STATE_REQUIRED",
                "error_code": "UNIFIED_STATE_REQUIRED",
                "status": "ERROR",
                "remote": norm_remote,
                "branch": norm_branch,
                "remote_head": remote_tip,
                "error": f"Remote {norm_remote}/{norm_branch} does not contain {_COORD.COORDINATION_REL}.",
            }
        remote_coord = _COORD._ensure_coord_defaults(json.loads(raw_remote_coord))
        if tx in remote_coord["committed_tx_ids"]:
            synced = _COORD._sync_local_after_remote_cas(root, norm_remote, norm_branch)
            reconciled_uk = unit_key
            changed = synced
            if _COORD.is_unified_state(root):
                local_coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))
                if tx not in local_coord["committed_tx_ids"]:
                    local_coord["committed_tx_ids"].append(tx)
                    changed = True
                if tx in remote_coord.get("committed_tx_meta", {}):
                    local_coord["committed_tx_meta"][tx] = dict(remote_coord["committed_tx_meta"][tx])
                reconciled_uk, lease_changed = _reconcile_committed_tx_lease(
                    local_coord, tx_id=tx, unit_key=unit_key, now_iso=now_iso
                )
                if lease_changed or changed:
                    _COORD.save_coordination(root, local_coord)
                    changed = True
            else:
                meta = remote_coord.get("committed_tx_meta", {}).get(tx)
                if isinstance(meta, dict) and not reconciled_uk:
                    reconciled_uk = str(meta.get("unit_key") or "")
            return {
                "ok": True,
                "code": "ALREADY_COMMITTED",
                "status": "ALREADY_COMMITTED",
                "tx_id": tx,
                "unit_key": reconciled_uk,
                "remote": norm_remote,
                "branch": norm_branch,
                "remote_head": remote_tip,
                "local_synced": synced,
                "idempotent_replay": True,
                "duplicate_merge_prevented": True,
                "lease_reconciled": changed,
            }
        return {
            "ok": False,
            "code": "TX_NOT_FOUND",
            "error_code": "TX_NOT_FOUND",
            "status": "NOT_COMMITTED",
            "tx_id": tx,
            "unit_key": unit_key,
            "remote": norm_remote,
            "branch": norm_branch,
            "remote_head": remote_tip,
            "idempotent_replay": False,
            "duplicate_merge_prevented": False,
            "error": f"Transaction {tx!r} not found in {norm_remote}/{norm_branch} committed_tx_ids; safe to retry.",
        }

    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "status": "ERROR",
            "error": "Unified state (.agents/coordination.json) is required for confirm-tx.",
        }
    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))

    if tx in coord["committed_tx_ids"]:
        reconciled_uk, changed = _reconcile_committed_tx_lease(
            coord, tx_id=tx, unit_key=unit_key, now_iso=now_iso
        )
        if changed:
            _COORD.save_coordination(root, coord)
        return {
            "ok": True,
            "code": "ALREADY_COMMITTED",
            "status": "ALREADY_COMMITTED",
            "tx_id": tx,
            "unit_key": reconciled_uk,
            "idempotent_replay": True,
            "duplicate_merge_prevented": True,
            "lease_reconciled": changed,
        }

    return {
        "ok": False,
        "code": "TX_NOT_FOUND",
        "error_code": "TX_NOT_FOUND",
        "status": "NOT_COMMITTED",
        "tx_id": tx,
        "unit_key": unit_key,
        "idempotent_replay": False,
        "duplicate_merge_prevented": False,
        "error": f"Transaction {tx!r} not found in committed_tx_ids; safe to retry.",
    }

def integrate_work_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int,
    tx_id: str,
    base_digest: str = "",
    current_digest: str = "",
    worktree: str | Path | None = None,
    remote: str = "",
    branch: str = "",
    worker_commit: str = "",
    product_changed_files: list[str] | tuple[str, ...] | None = None,
    contract_changed_files: list[str] | tuple[str, ...] | None = None,
    shared_contracts: list[str] | tuple[str, ...] | None = None,
    sibling_changed_files: list[str] | tuple[str, ...] | None = None,
    sibling_shared_contracts: list[str] | tuple[str, ...] | None = None,
    max_cas_retries: int = DEFAULT_PRIORITY_AFTER_RETRIES,
    priority_after_retries: int | None = None,
    expected_fencing_token: int | None = None,
    cas_contention: bool = False,
    plan_revision: int | None = None,
    degradation_threshold: int = DEFAULT_DEGRADATION_THRESHOLD,
    scope_paths: list[str] | tuple[str, ...] | None = None,
    shared_contract_paths: list[str] | tuple[str, ...] | None = None,
    base_scoped_digest: str = "",
    current_scoped_digest: str = "",
    verified_base_sha: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Optimistic prepare + `verification_input_digest` equivalence CAS integration (§5.2–§5.3, U5-C4).

    Enforces:
    1. Idempotent replay check against `committed_tx_ids` (`ALREADY_COMMITTED`).
    2. Upstream artifact freeze (`UPSTREAM_ARTIFACT_INVALIDATED`), stale `lease_epoch`
       (`STALE_LEASE_EPOCH`), owner match (`LEASE_OWNER_MISMATCH`), and stale `plan_revision`
       (`STALE_PLAN_REVISION`).
    3. Bounded fair CAS ordering (`FAIRNESS_YIELD` / `CAS_CONTENTION` with aging promotion).
    4. Conflict classification (`FILE_OVERLAP_CONFLICT`, `SHARED_CONTRACT_SEMANTIC_CONFLICT`,
       `COORDINATION_CHURN_NON_CONFLICT`) + automatic serial degradation (`max_concurrency=1`)
       on repeated identical-cause conflicts.
    5. Verification digest equivalence CAS:
       - Unrelated coordination churn with `base_digest == current_digest` -> deterministic reuse
         (`verification_reused: True`), preserving sibling leases, recording `tx_id` in
         `committed_tx_ids`, and marking unit `INTEGRATED`.
       - Digest mismatch or product/contract drift -> reject with `VERIFICATION_DIGEST_DRIFT`
         (`verification_reused: False`, `requires_reverify: True`) without losing sibling state.
    """
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "verification_reused": False,
            "error": "Unified state (.agents/coordination.json) is required for integrate-unit.",
        }

    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    tx = str(tx_id or "").strip()
    if not gid or not tid or not own or not tx:
        return {
            "ok": False,
            "code": "INVALID_INTEGRATE_PARAMS",
            "verification_reused": False,
            "error": "goal_id, task_id, owner, and tx_id must be non-empty.",
        }

    unit_key = f"{gid}/{tid}"
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    now_iso = _COORD._format_iso_utc(now_utc)

    norm_remote = str(remote or "").strip()
    norm_branch = str(branch or "").strip()
    if norm_remote and norm_branch:
        wt_src = Path(worktree).resolve() if worktree is not None and str(worktree).strip() else root
        target_worker_sha = str(worker_commit or "").strip() or _COORD._git_output(wt_src, "rev-parse", "HEAD").strip()
        if not target_worker_sha:
            return {
                "ok": False,
                "code": "INVALID_WORKER_COMMIT",
                "unit_key": unit_key,
                "verification_reused": False,
                "error": f"Could not resolve worker commit from worktree {wt_src}.",
            }
        # Ensure worker_sha object is reachable in root's object database (if wt_src is a separate clone)
        if _COORD._git_run(root, "cat-file", "-e", f"{target_worker_sha}^{{commit}}").returncode != 0:
            _COORD._git_run(root, "fetch", "--no-tags", str(wt_src), target_worker_sha)
        if _COORD._git_run(root, "cat-file", "-e", f"{target_worker_sha}^{{commit}}").returncode != 0:
            return {
                "ok": False,
                "code": "WORKER_COMMIT_NOT_FOUND",
                "unit_key": unit_key,
                "worker_commit": target_worker_sha,
                "verification_reused": False,
                "error": f"Worker commit {target_worker_sha} is not reachable in repository.",
            }

        attempts = max(1, int(max_cas_retries or 3))
        last_push_err = ""
        for attempt in range(1, attempts + 1):
            fetch_proc = _COORD._git_run(root, "fetch", "--no-tags", norm_remote, f"refs/heads/{norm_branch}")
            if fetch_proc.returncode != 0:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "unit_key": unit_key,
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "verification_reused": False,
                    "error": (fetch_proc.stderr or fetch_proc.stdout).strip(),
                }
            remote_tip = _COORD._git_output(root, "rev-parse", "FETCH_HEAD").strip()
            raw_remote_coord = _COORD._git_output(root, "show", f"{remote_tip}:{_COORD.COORDINATION_REL}")
            if not raw_remote_coord.strip():
                return {
                    "ok": False,
                    "code": "UNIFIED_STATE_REQUIRED",
                    "unit_key": unit_key,
                    "verification_reused": False,
                    "error": f"Remote {norm_remote}/{norm_branch} does not contain {_COORD.COORDINATION_REL}.",
                }
            remote_coord = _COORD._ensure_coord_defaults(json.loads(raw_remote_coord))
            if tx in remote_coord["committed_tx_ids"]:
                _COORD._sync_local_after_remote_cas(root, norm_remote, norm_branch)
                return {
                    "ok": True,
                    "code": "ALREADY_COMMITTED",
                    "status": "ALREADY_COMMITTED",
                    "tx_id": tx,
                    "unit_key": unit_key,
                    "goal_id": gid,
                    "task_id": tid,
                    "owner": own,
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "remote_head": remote_tip,
                    "idempotent_replay": True,
                    "duplicate_merge_prevented": True,
                    "verification_reused": False,
                }

            lease = remote_coord["leases"].get(unit_key)
            if not isinstance(lease, dict):
                return {
                    "ok": False,
                    "code": "LEASE_NOT_FOUND",
                    "unit_key": unit_key,
                    "verification_reused": False,
                    "error": f"No lease found for {unit_key} on {norm_remote}/{norm_branch}.",
                }

            explicit_base = str(verified_base_sha or "").strip()
            orig_lease_base = str(lease.get("base_sha") or "").strip()
            if explicit_base:
                if (
                    _COORD._git_run(root, "cat-file", "-e", f"{explicit_base}^{{commit}}").returncode != 0
                    or _COORD._git_run(root, "merge-base", "--is-ancestor", explicit_base, target_worker_sha).returncode != 0
                ):
                    return {
                        "ok": False,
                        "code": "INVALID_VERIFIED_BASE_SHA",
                        "unit_key": unit_key,
                        "verified_base_sha": explicit_base,
                        "worker_commit": target_worker_sha,
                        "remote": norm_remote,
                        "branch": norm_branch,
                        "remote_head": remote_tip,
                        "verification_reused": False,
                        "requires_reverify": True,
                        "error": (
                            f"verified_base_sha {explicit_base[:12]} is not a valid ancestor of "
                            f"worker commit {target_worker_sha[:12]}."
                        ),
                    }
                if orig_lease_base and explicit_base != orig_lease_base:
                    tasks_rel = f"{_COORD.GOALS_DIR_REL}/{gid}/TASKS.yaml"
                    raw_tasks = _COORD._git_output(root, "show", f"{target_worker_sha}:{tasks_rel}")
                    if raw_tasks.strip():
                        from . import auto_exec, fsm_ops
                        parsed_t = fsm_ops.parse_tasks_yaml(raw_tasks)
                        t_obj = next(
                            (t for t in (parsed_t.get("tasks") or []) if str(t.get("id") or "").strip() == tid),
                            None,
                        )
                        if isinstance(t_obj, dict) and str(t_obj.get("verify_cmd") or "").strip():
                            v_errors = auto_exec.validate_verify_receipt(
                                root,
                                task_id=tid,
                                task_obj=t_obj,
                                goal_id=gid,
                                ref=target_worker_sha,
                                check_digest=True,
                                expected_fencing_token=int(lease_epoch),
                                expected_owner=own,
                                require_head_descendant_of=explicit_base,
                            )
                            if v_errors:
                                return {
                                    "ok": False,
                                    "code": "REVERIFY_RECEIPT_INVALID",
                                    "unit_key": unit_key,
                                    "verified_base_sha": explicit_base,
                                    "worker_commit": target_worker_sha,
                                    "remote": norm_remote,
                                    "branch": norm_branch,
                                    "remote_head": remote_tip,
                                    "verification_reused": False,
                                    "requires_reverify": True,
                                    "errors": v_errors,
                                    "error": "; ".join(v_errors),
                                }
            lease_base = explicit_base or orig_lease_base
            if lease_base == remote_tip:
                worker_base_sha = remote_tip
            elif lease_base and _COORD._git_run(root, "cat-file", "-e", f"{lease_base}^{{commit}}").returncode == 0:
                worker_base_sha = lease_base
            else:
                worker_base_sha = _COORD._git_output(root, "merge-base", target_worker_sha, remote_tip).strip()
            if not worker_base_sha:
                worker_base_sha = _COORD._git_output(root, "rev-parse", f"{target_worker_sha}~1").strip()

            norm_scope_git = _normalize_str_list(scope_paths, as_paths=True)
            eff_shared_git = (
                _normalize_str_list(shared_contract_paths, as_paths=True)
                if shared_contract_paths is not None
                else list(_COORD.DEFAULT_SHARED_CONTRACT_PATHS)
            )
            base_dig_info = _COORD.compute_repo_verification_input_digest(
                root,
                goal_id=gid,
                task_id=tid,
                ref=worker_base_sha,
                scope_paths=norm_scope_git or None,
                shared_contract_paths=eff_shared_git if norm_scope_git else None,
            )
            if worker_base_sha == remote_tip:
                cur_dig_info = base_dig_info
                remote_changed: list[str] = []
            else:
                cur_dig_info = _COORD.compute_repo_verification_input_digest(
                    root,
                    goal_id=gid,
                    task_id=tid,
                    ref=remote_tip,
                    scope_paths=norm_scope_git or None,
                    shared_contract_paths=eff_shared_git if norm_scope_git else None,
                )
                remote_changed = [
                    p.strip()
                    for p in _COORD._git_output(root, "diff", "--name-only", f"{worker_base_sha}..{remote_tip}").splitlines()
                    if p.strip()
                ]
            computed_base_digest = str(base_dig_info.get("verification_input_digest") or "")
            computed_current_digest = str(cur_dig_info.get("verification_input_digest") or "")
            computed_base_scoped = str(base_dig_info.get("scoped_digest") or "")
            computed_cur_scoped = str(cur_dig_info.get("scoped_digest") or "")
            remote_non_coord = [p for p in remote_changed if not _is_coordination_churn_path(p)]

            worker_changed = [
                p.strip()
                for p in _COORD._git_output(root, "diff", "--name-only", f"{worker_base_sha}..{target_worker_sha}").splitlines()
                if p.strip()
            ]
            worker_product = [p for p in worker_changed if not _is_coordination_churn_path(p)]

            tmp_dir = Path(tempfile.mkdtemp(prefix="forge-integrate-cas-"))
            wt_dir = tmp_dir / "wt"
            try:
                wt_add = _COORD._git_run(root, "worktree", "add", "--detach", str(wt_dir), remote_tip)
                if wt_add.returncode != 0:
                    return {
                        "ok": False,
                        "code": "WORKTREE_CREATE_FAILED",
                        "unit_key": unit_key,
                        "verification_reused": False,
                        "error": (wt_add.stderr or wt_add.stdout).strip(),
                    }

                # Run Forge's authoritative state-machine checks on the fetched remote tip
                eval_res = integrate_work_unit(
                    wt_dir,
                    goal_id=gid,
                    task_id=tid,
                    owner=own,
                    lease_epoch=lease_epoch,
                    tx_id=tx,
                    base_digest=base_digest or computed_base_digest,
                    current_digest=current_digest or computed_current_digest,
                    product_changed_files=product_changed_files if product_changed_files is not None else [],
                    contract_changed_files=contract_changed_files if contract_changed_files is not None else [],
                    shared_contracts=shared_contracts,
                    sibling_changed_files=sibling_changed_files if sibling_changed_files is not None else remote_non_coord,
                    sibling_shared_contracts=sibling_shared_contracts,
                    max_cas_retries=max_cas_retries,
                    priority_after_retries=priority_after_retries,
                    expected_fencing_token=expected_fencing_token,
                    cas_contention=cas_contention,
                    plan_revision=plan_revision,
                    degradation_threshold=degradation_threshold,
                    scope_paths=norm_scope_git or None,
                    shared_contract_paths=eff_shared_git if norm_scope_git else shared_contract_paths,
                    base_scoped_digest=base_scoped_digest or computed_base_scoped,
                    current_scoped_digest=current_scoped_digest or computed_cur_scoped,
                    verified_base_sha=worker_base_sha,
                    now=now_utc,
                )
                if not eval_res.get("ok"):
                    eval_res["remote"] = norm_remote
                    eval_res["branch"] = norm_branch
                    eval_res["remote_head"] = remote_tip
                    eval_res["worker_base_sha"] = worker_base_sha
                    eval_res["worker_commit"] = target_worker_sha
                    eval_res["computed_base_digest"] = computed_base_digest
                    eval_res["computed_current_digest"] = computed_current_digest
                    return eval_res

                # Save updated coordination.json produced by integrate_work_unit before cherry-picking,
                # merging any newly published artifacts produced by this unit in target_worker_sha.
                updated_coord_obj = _COORD._ensure_coord_defaults(
                    json.loads((wt_dir / _COORD.COORDINATION_REL).read_text(encoding="utf-8"))
                )
                raw_worker_coord = _COORD._git_output(root, "show", f"{target_worker_sha}:{_COORD.COORDINATION_REL}")
                if raw_worker_coord.strip():
                    try:
                        worker_coord_obj = _COORD._ensure_coord_defaults(json.loads(raw_worker_coord))
                        for a_key, a_val in (worker_coord_obj.get("artifacts") or {}).items():
                            if not isinstance(a_val, dict):
                                continue
                            if (
                                str(a_val.get("goal_id") or a_val.get("producer_goal") or "").strip() == gid
                                and str(a_val.get("producer_task") or "").strip() == tid
                                and a_key not in updated_coord_obj["artifacts"]
                            ):
                                updated_coord_obj["artifacts"][a_key] = a_val
                    except ValueError:
                        pass
                updated_coord_bytes = (
                    json.dumps(updated_coord_obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
                ).encode("utf-8")
                _COORD._git_run(wt_dir, "checkout", "--", _COORD.COORDINATION_REL)

                # Cherry-pick worker product commit(s) onto remote_tip without committing yet
                rev_list_out = _COORD._git_output(
                    root, "rev-list", "--reverse", "--first-parent", f"{worker_base_sha}..{target_worker_sha}"
                ).splitlines()
                commits_to_pick = [c.strip() for c in rev_list_out if c.strip()]
                picked_any = False
                for csha in commits_to_pick:
                    if len(commits_to_pick) == 1 and worker_product:
                        c_files = worker_product
                    else:
                        c_files = [
                            f.strip()
                            for f in _COORD._git_output(root, "diff-tree", "--no-commit-id", "--name-only", "-r", csha).splitlines()
                            if f.strip()
                        ]
                    if not c_files or all(_is_coordination_churn_path(f) for f in c_files):
                        continue
                    cp_proc = _COORD._git_run(wt_dir, "cherry-pick", "--no-commit", csha)
                    if cp_proc.returncode != 0:
                        unmerged = [
                            u.strip()
                            for u in _COORD._git_output(wt_dir, "diff", "--name-only", "--diff-filter=U").splitlines()
                            if u.strip()
                        ]
                        _g_prog = f"{_COORD.GOALS_DIR_REL}/{gid}/PROGRESS.jsonl"
                        _g_tasks = f"{_COORD.GOALS_DIR_REL}/{gid}/TASKS.yaml"
                        _g_handoff = f"{_COORD.GOALS_DIR_REL}/{gid}/HANDOFF.md"
                        _allowed_auto = {_COORD.COORDINATION_REL, _g_prog, _g_tasks, _g_handoff}
                        if unmerged and all(u in _allowed_auto for u in unmerged):
                            for u in unmerged:
                                if u == _COORD.COORDINATION_REL:
                                    (wt_dir / u).write_bytes(updated_coord_bytes)
                                elif u == _g_handoff:
                                    ours_h = _COORD._git_output(wt_dir, "show", f":2:{u}")
                                    theirs_h = _COORD._git_output(wt_dir, "show", f":3:{u}")
                                    (wt_dir / u).write_text(theirs_h if len(theirs_h) >= len(ours_h) else ours_h, encoding="utf-8")
                                elif u == _g_prog:
                                    ours_lines = [l for l in _COORD._git_output(wt_dir, "show", f":2:{u}").splitlines() if l.strip()]
                                    theirs_lines = [l for l in _COORD._git_output(wt_dir, "show", f":3:{u}").splitlines() if l.strip()]
                                    seen_l = set(ours_lines)
                                    merged_l = list(ours_lines) + [l for l in theirs_lines if l not in seen_l]
                                    (wt_dir / u).write_text(("\n".join(merged_l) + "\n") if merged_l else "", encoding="utf-8")
                                elif u == _g_tasks:
                                    ours_txt = _COORD._git_output(wt_dir, "show", f":2:{u}")
                                    theirs_txt = _COORD._git_output(wt_dir, "show", f":3:{u}")
                                    # Extract tid's status from theirs and apply ONLY to tid in ours
                                    t_status = ""
                                    in_t = False
                                    for tl in theirs_txt.splitlines():
                                        if tl.strip().startswith("- id:") and tl.split(":", 1)[1].strip() == tid:
                                            in_t = True
                                        elif tl.strip().startswith("- id:"):
                                            in_t = False
                                        elif in_t and tl.strip().startswith("status:"):
                                            t_status = tl.split(":", 1)[1].strip()
                                            break
                                    if t_status:
                                        out_lines = []
                                        in_o = False
                                        for ol in ours_txt.splitlines():
                                            if ol.strip().startswith("- id:") and ol.split(":", 1)[1].strip() == tid:
                                                in_o = True
                                            elif ol.strip().startswith("- id:"):
                                                in_o = False
                                            if in_o and ol.strip().startswith("status:"):
                                                indent = ol[: len(ol) - len(ol.lstrip())]
                                                out_lines.append(f"{indent}status: {t_status}")
                                                continue
                                            out_lines.append(ol)
                                        (wt_dir / u).write_text("\n".join(out_lines) + "\n", encoding="utf-8")
                                    else:
                                        (wt_dir / u).write_text(ours_txt, encoding="utf-8")
                                _COORD._git_run(wt_dir, "add", u)
                        else:
                            _COORD._git_run(wt_dir, "cherry-pick", "--abort")
                            return {
                                "ok": False,
                                "code": "GIT_CHERRY_PICK_CONFLICT",
                                "unit_key": unit_key,
                                "failed_commit": csha,
                                "verification_reused": False,
                                "requires_reverify": True,
                                "error": f"Cherry-pick conflict for {csha}: {(cp_proc.stderr or cp_proc.stdout).strip()}",
                            }
                    picked_any = True

                # Restore our authoritative merged coordination.json (preserving sibling leases + committed_tx_ids + unit artifacts)
                (wt_dir / _COORD.COORDINATION_REL).write_bytes(updated_coord_bytes)
                _COORD._git_ensure_identity(wt_dir, owner=own)
                _COORD._git_run(wt_dir, "add", "-A")
                c_msg = f"forge(integrate): {unit_key} tx={tx} [reused={eval_res.get('verification_reused')}]"
                commit_proc = _COORD._git_run(wt_dir, "commit", "-m", c_msg)
                if commit_proc.returncode != 0:
                    return {
                        "ok": False,
                        "code": "INTEGRATE_COMMIT_FAILED",
                        "unit_key": unit_key,
                        "verification_reused": False,
                        "error": (commit_proc.stderr or commit_proc.stdout).strip(),
                    }
                integrated_sha = _COORD._git_output(wt_dir, "rev-parse", "HEAD").strip()
                push_proc = _COORD._git_run(wt_dir, "push", norm_remote, f"HEAD:refs/heads/{norm_branch}")
                if push_proc.returncode == 0:
                    _COORD._sync_local_after_remote_cas(root, norm_remote, norm_branch, target_sha=integrated_sha)
                    eval_res["remote"] = norm_remote
                    eval_res["branch"] = norm_branch
                    eval_res["commit_sha"] = integrated_sha
                    eval_res["worker_base_sha"] = worker_base_sha
                    eval_res["worker_commit"] = target_worker_sha
                    eval_res["worker_product_files"] = worker_product
                    eval_res["picked_worker_commits"] = picked_any
                    eval_res["cas_attempts"] = attempt
                    return eval_res
                last_push_err = (push_proc.stderr or push_proc.stdout).strip()
            finally:
                _COORD._git_run(root, "worktree", "remove", "--force", str(wt_dir))
                shutil.rmtree(tmp_dir, ignore_errors=True)
        return {
            "ok": False,
            "code": "CAS_PUSH_FAILED",
            "unit_key": unit_key,
            "remote": norm_remote,
            "branch": norm_branch,
            "cas_attempts": attempts,
            "verification_reused": False,
            "error": f"Non-force CAS push failed after {attempts} attempts: {last_push_err}",
        }

    coord = _COORD._ensure_coord_defaults(_COORD.load_coordination(root))

    # 1. Idempotent replay check against committed_tx_ids FIRST
    if tx in coord["committed_tx_ids"]:
        reconciled_uk, changed = _reconcile_committed_tx_lease(
            coord, tx_id=tx, unit_key=unit_key, now_iso=now_iso
        )
        if changed:
            _COORD.save_coordination(root, coord)
        return {
            "ok": True,
            "code": "ALREADY_COMMITTED",
            "status": "ALREADY_COMMITTED",
            "tx_id": tx,
            "unit_key": reconciled_uk or unit_key,
            "goal_id": gid,
            "task_id": tid,
            "owner": own,
            "idempotent_replay": True,
            "duplicate_merge_prevented": True,
            "lease_reconciled": changed,
            "verification_reused": False,
        }

    # 2. Upstream freeze & lease validation
    lease = coord["leases"].get(unit_key)
    if unit_key in coord["frozen_units"] or (isinstance(lease, dict) and _COORD._lease_state(lease) == "FROZEN"):
        return {
            "ok": False,
            "code": "UPSTREAM_ARTIFACT_INVALIDATED",
            "unit_key": unit_key,
            "verification_reused": False,
            "requires_reverify": True,
            "error": f"Cannot integrate frozen work unit {unit_key} (upstream artifact invalidated).",
        }
    if not isinstance(lease, dict):
        return {
            "ok": False,
            "code": "LEASE_NOT_FOUND",
            "unit_key": unit_key,
            "verification_reused": False,
            "error": f"No lease found for {unit_key}.",
        }
    if int(lease.get("lease_epoch", 0) or 0) != int(lease_epoch):
        return {
            "ok": False,
            "code": "STALE_LEASE_EPOCH",
            "unit_key": unit_key,
            "expected_lease_epoch": int(lease.get("lease_epoch", 0) or 0),
            "provided_lease_epoch": int(lease_epoch),
            "verification_reused": False,
            "error": f"Stale lease_epoch {lease_epoch} (active is {lease.get('lease_epoch')}).",
        }
    if str(lease.get("owner") or "").strip() != own:
        return {
            "ok": False,
            "code": "LEASE_OWNER_MISMATCH",
            "unit_key": unit_key,
            "expected_owner": str(lease.get("owner") or "").strip(),
            "provided_owner": own,
            "verification_reused": False,
            "error": f"Lease owner mismatch for {unit_key}.",
        }

    current_rev = int(coord.get("plan_revision", 1) or 1)
    lease_rev = int(lease.get("plan_revision", 1) or 1)
    provided_rev = int(plan_revision) if plan_revision is not None else lease_rev
    if _COORD._lease_state(lease) == "NEEDS_REVERIFY" or lease_rev < current_rev or provided_rev < current_rev:
        return {
            "ok": False,
            "code": "STALE_PLAN_REVISION",
            "unit_key": unit_key,
            "current_plan_revision": current_rev,
            "lease_plan_revision": lease_rev,
            "provided_plan_revision": provided_rev,
            "verification_reused": False,
            "requires_reverify": True,
            "error": (
                f"Stale plan_revision for {unit_key}: current={current_rev}, "
                f"lease={lease_rev}, provided={provided_rev}; re-verification required."
            ),
        }

    l_state = _COORD._lease_state(lease)
    if l_state not in {"ACTIVE", "SEALED"}:
        return {
            "ok": False,
            "code": "LEASE_NOT_INTEGRATABLE",
            "unit_key": unit_key,
            "state": l_state,
            "verification_reused": False,
            "error": f"Lease {unit_key} cannot be integrated from state={l_state}.",
        }
    if l_state == "ACTIVE" and _COORD._is_lease_expired(lease, now_utc):
        return {
            "ok": False,
            "code": "LEASE_EXPIRED",
            "unit_key": unit_key,
            "verification_reused": False,
            "error": f"Lease {unit_key} expired at {_COORD._lease_expires_at(lease)}.",
        }

    # 3. Bounded fair CAS ordering check
    fair_threshold = (
        max(1, int(priority_after_retries))
        if priority_after_retries is not None
        else max(1, int(max_cas_retries))
    )
    allowed, head_waiter = check_fair_cas_turn(coord, unit_key, priority_after_retries=fair_threshold)
    if not allowed and head_waiter is not None:
        entry, pos = _upsert_queue_entry(
            coord["integration_queue"],
            unit_key=unit_key,
            goal_id=gid,
            task_id=tid,
            owner=own,
            tx_id=tx,
            priority_after_retries=fair_threshold,
            now_iso=now_iso,
        )
        _COORD.save_coordination(root, coord)
        return {
            "ok": False,
            "code": "FAIRNESS_YIELD",
            "unit_key": unit_key,
            "priority_unit_key": str(head_waiter.get("unit_key") or ""),
            "priority_owner": str(head_waiter.get("owner") or ""),
            "retries": entry["retries"],
            "priority_promoted": entry["priority_promoted"],
            "queue_position": pos,
            "queue_length": len(coord["integration_queue"]),
            "verification_reused": False,
            "error": (
                f"Yielding to aged head-of-line priority waiter {head_waiter.get('unit_key')} "
                f"(retries={head_waiter.get('retries')})."
            ),
        }

    cur_token = int(coord.get("fencing_token", 0) or 0)
    if cas_contention or (expected_fencing_token is not None and cur_token != int(expected_fencing_token)):
        entry, pos = _upsert_queue_entry(
            coord["integration_queue"],
            unit_key=unit_key,
            goal_id=gid,
            task_id=tid,
            owner=own,
            tx_id=tx,
            priority_after_retries=fair_threshold,
            now_iso=now_iso,
        )
        _COORD.save_coordination(root, coord)
        return {
            "ok": False,
            "code": "CAS_CONTENTION",
            "unit_key": unit_key,
            "expected_fencing_token": expected_fencing_token,
            "actual_fencing_token": cur_token,
            "retries": entry["retries"],
            "priority_promoted": entry["priority_promoted"],
            "priority_after_retries": fair_threshold,
            "queue_position": pos,
            "queue_length": len(coord["integration_queue"]),
            "verification_reused": False,
            "error": (
                f"CAS contention for {unit_key} (retries={entry['retries']}, "
                f"priority_promoted={entry['priority_promoted']})."
            ),
        }

    # 4. Conflict classification & auto-degradation to serial
    classification = classify_integration_conflict(
        unit_changed_files=product_changed_files,
        sibling_changed_files=sibling_changed_files,
        unit_shared_contracts=shared_contracts,
        sibling_shared_contracts=sibling_shared_contracts,
        contract_changed_files=contract_changed_files,
    )
    if classification["is_conflict"]:
        deg = _record_conflict_and_maybe_degrade(
            coord,
            unit_key=unit_key,
            goal_id=gid,
            task_id=tid,
            owner=own,
            classification=classification,
            degradation_threshold=degradation_threshold,
            now_iso=now_iso,
        )
        _COORD.save_coordination(root, coord)
        return {
            "ok": False,
            "code": classification["category"],
            "category": classification["category"],
            "unit_key": unit_key,
            "verification_reused": False,
            "requires_reverify": True,
            "conflict": classification,
            "cause_key": deg["cause_key"],
            "consecutive_identical_conflicts": deg["consecutive_identical_conflicts"],
            "degraded_to_serial": deg["degraded_to_serial"],
            "degradation_reason": deg["degradation_reason"],
            "max_concurrency": deg["max_concurrency"],
            "error": classification.get("error") or f"Integration conflict: {classification['category']}",
        }

    # 5. Verification digest & product/contract drift check (sound full-digest reuse only)
    b_dig = str(base_digest or "").strip()
    c_dig = str(current_digest or "").strip()
    prod_drift = [p for p in _normalize_str_list(product_changed_files, as_paths=True) if not _is_coordination_churn_path(p)]
    contract_drift = [p for p in _normalize_str_list(contract_changed_files, as_paths=True) if not _is_coordination_churn_path(p)]
    sib_prod_drift = [p for p in _normalize_str_list(sibling_changed_files, as_paths=True) if not _is_coordination_churn_path(p)]

    verification_reuse_mode = "full_digest_match"
    full_match_ok = bool(
        b_dig and c_dig and b_dig == c_dig and not prod_drift and not contract_drift and not sib_prod_drift
    )
    if not full_match_ok:
        norm_scope = _normalize_str_list(scope_paths, as_paths=True)
        eff_shared = (
            _normalize_str_list(shared_contract_paths, as_paths=True)
            if shared_contract_paths is not None
            else list(_COORD.DEFAULT_SHARED_CONTRACT_PATHS)
        )
        b_scoped = str(base_scoped_digest or "").strip()
        c_scoped = str(current_scoped_digest or "").strip()
        drift_files = sorted(set(sib_prod_drift) | set(prod_drift))
        overlapping_scope = [p for p in drift_files if _COORD._path_matches_any_scope(p, norm_scope)]
        overlapping_shared = [p for p in drift_files if _COORD._path_matches_any_scope(p, eff_shared)]
        return {
            "ok": False,
            "code": "VERIFICATION_DIGEST_DRIFT",
            "unit_key": unit_key,
            "base_digest": b_dig,
            "current_digest": c_dig,
            "base_scoped_digest": b_scoped,
            "current_scoped_digest": c_scoped,
            "product_changed_files": prod_drift,
            "contract_changed_files": contract_drift,
            "sibling_changed_files": sib_prod_drift,
            "overlapping_scope_files": overlapping_scope,
            "overlapping_shared_contract_files": overlapping_shared,
            "verification_reused": False,
            "verification_reuse": "rejected",
            "requires_reverify": True,
            "error": (
                "Verification reuse rejected due to digest or product/contract drift; "
                "fresh re-verification required."
            ),
        }

    # 6. Deterministic verification reuse & commit (preserving all sibling leases/state)
    released_resources = list(lease.get("resources") or [])
    for res in released_resources:
        r_key = str(res).strip()
        if r_key and r_key in coord["resources"]:
            del coord["resources"][r_key]

    lease["state"] = "INTEGRATED"
    lease["integrated_at"] = now_iso
    lease["heartbeat_at"] = now_iso
    lease["tx_id"] = tx
    lease["verification_input_digest"] = c_dig
    lease["verification_reused"] = True
    lease["verification_reuse"] = verification_reuse_mode
    lease["resources"] = []
    if released_resources:
        lease["released_resources"] = released_resources

    if tx not in coord["committed_tx_ids"]:
        coord["committed_tx_ids"].append(tx)
    coord["committed_tx_meta"][tx] = {
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": int(lease_epoch),
        "verification_input_digest": c_dig,
        "verification_reused": True,
        "verification_reuse": verification_reuse_mode,
        "committed_at": now_iso,
    }
    _remove_queue_entry(coord["integration_queue"], unit_key)
    coord["fencing_token"] = cur_token + 1

    _COORD.save_coordination(root, coord)
    return {
        "ok": True,
        "code": "INTEGRATED",
        "status": "INTEGRATED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": int(lease_epoch),
        "tx_id": tx,
        "fencing_token": coord["fencing_token"],
        "plan_revision": current_rev,
        "verification_input_digest": c_dig,
        "verification_reused": True,
        "verification_reuse": verification_reuse_mode,
        "requires_reverify": False,
        "idempotent_replay": False,
        "duplicate_merge_prevented": False,
        "conflict_category": classification["category"],
        "released_resources": released_resources,
        "lease": lease,
    }

def _scopes_overlap(scope_a: list[str] | tuple[str, ...], scope_b: list[str] | tuple[str, ...]) -> bool:
    norm_a = [_COORD._normalize_rel_path(str(p)) for p in scope_a if _COORD._normalize_rel_path(str(p))]
    norm_b = [_COORD._normalize_rel_path(str(p)) for p in scope_b if _COORD._normalize_rel_path(str(p))]
    if not norm_a or not norm_b:
        return True
    for pa in norm_a:
        for pb in norm_b:
            if _COORD._scope_path_matches(pa, pb) or _COORD._scope_path_matches(pb, pa):
                return True
            a_base = pa.split("*", 1)[0].rstrip("/")
            b_base = pb.split("*", 1)[0].rstrip("/")
            if a_base and b_base and (
                a_base == b_base or a_base.startswith(b_base + "/") or b_base.startswith(a_base + "/")
            ):
                return True
    return False

def are_task_scopes_disjoint(tasks: list[dict[str, Any]]) -> bool:
    """Return True when all provided runnable tasks declare pairwise disjoint write_scope patterns."""
    if len(tasks) <= 1:
        return True
    scopes = [list(t.get("write_scope") or []) for t in tasks]
    for i in range(len(scopes)):
        if not scopes[i]:
            return False
        for j in range(i + 1, len(scopes)):
            if _scopes_overlap(scopes[i], scopes[j]):
                return False
    return True

def recommend_execution_mode(
    *,
    runnable_count: int,
    scopes_disjoint: bool = True,
    cpu_count: int | None = None,
    avg_verify_seconds: float | None = None,
    max_parallel: int = 4,
) -> dict[str, Any]:
    """Smart concurrency admission policy (U6-C4).

    Recommends:
      - `serial` (`max_workers=1`) when `runnable_count <= 1`, `not scopes_disjoint`,
        `max_parallel <= 1`, or (`cpu_count <= 2` and `avg_verify_seconds < 5.0`),
        avoiding CPU/CAS contention penalty on short CPU-bound tasks.
      - bounded `parallel` (`max_workers = min(runnable_count, max_parallel, max(2, cpu_count // 2))`)
        when `runnable_count >= 2`, `scopes_disjoint`, `max_parallel >= 2`, and
        (`cpu_count >= 4` or `avg_verify_seconds >= 5.0`).
    """
    eff_runnable = max(0, int(runnable_count))
    eff_cpu = max(1, int(cpu_count if cpu_count is not None else (os.cpu_count() or 1)))
    eff_max_parallel = max(1, int(max_parallel or 1))
    eff_avg_verify = float(avg_verify_seconds) if avg_verify_seconds is not None else 0.0

    factors = {
        "runnable_count": eff_runnable,
        "scopes_disjoint": bool(scopes_disjoint),
        "cpu_count": eff_cpu,
        "avg_verify_seconds": round(float(avg_verify_seconds), 4) if avg_verify_seconds is not None else None,
        "max_parallel": eff_max_parallel,
    }

    if eff_runnable <= 1:
        return {
            "mode": "serial",
            "max_workers": 1,
            "reason": "Only 0 or 1 runnable work unit available; serial avoids unnecessary CAS overhead.",
            "factors": factors,
        }
    if not scopes_disjoint:
        return {
            "mode": "serial",
            "max_workers": 1,
            "reason": "Runnable work units have overlapping or undeclared write_scope; serial prevents merge conflicts.",
            "factors": factors,
        }
    if eff_max_parallel <= 1:
        return {
            "mode": "serial",
            "max_workers": 1,
            "reason": "Configured max_parallel <= 1; enforcing serial execution.",
            "factors": factors,
        }
    if eff_cpu <= 2 and eff_avg_verify < 5.0:
        return {
            "mode": "serial",
            "max_workers": 1,
            "reason": (
                f"Low vCPU host (cpu_count={eff_cpu}) with short verification "
                f"(avg_verify_seconds={eff_avg_verify:.2f}s < 5.0s); serial avoids CPU/CAS contention."
            ),
            "factors": factors,
        }
    if eff_cpu >= 4 or eff_avg_verify >= 5.0:
        workers = min(eff_runnable, eff_max_parallel, max(2, eff_cpu // 2))
        return {
            "mode": "parallel",
            "max_workers": max(2, workers),
            "reason": (
                f"{eff_runnable} disjoint runnable units on cpu_count={eff_cpu} "
                f"(avg_verify_seconds={eff_avg_verify:.2f}s); bounded parallel with {max(2, workers)} workers."
            ),
            "factors": factors,
        }
    return {
        "mode": "serial",
        "max_workers": 1,
        "reason": (
            f"Moderate vCPU host (cpu_count={eff_cpu}) with short verification "
            f"(avg_verify_seconds={eff_avg_verify:.2f}s < 5.0s); defaulting to serial."
        ),
        "factors": factors,
    }


def preserve_worker_commit(
    repo_root: Path,
    *,
    gid: str,
    tid: str,
    lease_epoch: int,
    worker_sha: str,
    wt: Path | None = None,
) -> str:
    """Pin a completed worker commit to a durable ref before worktree cleanup."""
    sha = str(worker_sha or "").strip()
    if not sha:
        return ""
    if subprocess.run(["git", "-C", str(repo_root), "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True, check=False).returncode != 0:
        if wt is not None:
            subprocess.run(["git", "-C", str(repo_root), "fetch", "--no-tags", str(wt), sha], capture_output=True, check=False)
    if subprocess.run(["git", "-C", str(repo_root), "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True, check=False).returncode != 0:
        return ""
    safe_gid = re.sub(r"[^A-Za-z0-9._-]+", "_", gid)
    safe_tid = re.sub(r"[^A-Za-z0-9._-]+", "_", tid)
    ref_name = f"refs/forge/preserved/{safe_gid}/{safe_tid}-e{lease_epoch}"
    upd = subprocess.run(
        ["git", "-C", str(repo_root), "update-ref", ref_name, sha],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return ref_name if upd.returncode == 0 else ""


def _resolve_metadata_conflict_in_wt(wt: Path, *, gid: str, tid: str) -> bool:
    """Resolve conflicts ONLY when all unmerged paths are Forge goal metadata files."""
    unmerged_proc = subprocess.run(
        ["git", "-C", str(wt), "diff", "--name-only", "--diff-filter=U"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    unmerged = [u.strip() for u in (unmerged_proc.stdout or "").splitlines() if u.strip()]
    g_prog = f".agents/goals/{gid}/PROGRESS.jsonl"
    g_tasks = f".agents/goals/{gid}/TASKS.yaml"
    g_handoff = f".agents/goals/{gid}/HANDOFF.md"
    allowed = {".agents/coordination.json", g_prog, g_tasks, g_handoff}
    if not unmerged or not all(u in allowed for u in unmerged):
        return False

    def _git_show(spec_ref: str) -> str:
        p = subprocess.run(
            ["git", "-C", str(wt), "show", spec_ref],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return p.stdout or ""

    for u in unmerged:
        if u == ".agents/coordination.json":
            (wt / u).write_text(_git_show(f":2:{u}"), encoding="utf-8")
        elif u == g_handoff:
            ours_h = _git_show(f":2:{u}")
            theirs_h = _git_show(f":3:{u}")
            (wt / u).write_text(theirs_h if len(theirs_h) >= len(ours_h) else ours_h, encoding="utf-8")
        elif u == g_prog:
            ours_l = [l for l in _git_show(f":2:{u}").splitlines() if l.strip()]
            theirs_l = [l for l in _git_show(f":3:{u}").splitlines() if l.strip()]
            seen = set(ours_l)
            merged = list(ours_l) + [l for l in theirs_l if l not in seen]
            (wt / u).write_text(("\n".join(merged) + "\n") if merged else "", encoding="utf-8")
        elif u == g_tasks:
            ours_txt = _git_show(f":2:{u}")
            theirs_txt = _git_show(f":3:{u}")
            t_status = ""
            in_t = False
            for tl in theirs_txt.splitlines():
                if tl.strip().startswith("- id:") and tl.split(":", 1)[1].strip() == tid:
                    in_t = True
                elif tl.strip().startswith("- id:"):
                    in_t = False
                elif in_t and tl.strip().startswith("status:"):
                    t_status = tl.split(":", 1)[1].strip()
                    break
            if t_status:
                out_lines = []
                in_o = False
                for ol in ours_txt.splitlines():
                    if ol.strip().startswith("- id:") and ol.split(":", 1)[1].strip() == tid:
                        in_o = True
                    elif ol.strip().startswith("- id:"):
                        in_o = False
                    if in_o and ol.strip().startswith("status:"):
                        indent = ol[: len(ol) - len(ol.lstrip())]
                        out_lines.append(f"{indent}status: {t_status}")
                        continue
                    out_lines.append(ol)
                (wt / u).write_text("\n".join(out_lines) + "\n", encoding="utf-8")
            else:
                (wt / u).write_text(ours_txt, encoding="utf-8")
        subprocess.run(["git", "-C", str(wt), "add", "--", u], capture_output=True, check=False)
    return True


def stage_scoped_worktree_paths(
    wt: Path,
    *,
    gid: str,
    scope_list: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Stage only authoritative Forge files, evidence, and paths allowed by task write_scope.

    Returns (staged_paths, skipped_product_paths). Never runs blind `git add -A`.
    """
    grel = f".agents/goals/{gid}"
    auth_set = {
        ".agents/coordination.json",
        f"{grel}/TASKS.yaml",
        f"{grel}/PROGRESS.jsonl",
        f"{grel}/HANDOFF.md",
        f"{grel}/RELEASE.json",
    }
    norm_scope = [str(p).strip() for p in (scope_list or []) if str(p).strip()]
    st_u = subprocess.run(
        ["git", "-C", str(wt), "status", "--porcelain", "-uall"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    stage_paths: list[str] = []
    skipped_product: list[str] = []
    for ln in (st_u.stdout or "").splitlines():
        if len(ln) < 4:
            continue
        code_xy = ln[:2]
        raw_f = ln[3:].strip()
        candidates: list[str] = []
        if " -> " in raw_f:
            old_p, new_p = raw_f.split(" -> ", 1)
            candidates.extend([old_p.strip().strip('"'), new_p.strip().strip('"')])
        else:
            candidates.append(raw_f.strip('"'))
        for rel_f in candidates:
            rel_norm = rel_f.replace("\\", "/")
            while rel_norm.startswith("./"):
                rel_norm = rel_norm[2:]
            if rel_norm in auth_set or rel_norm.startswith(f"{grel}/evidence/"):
                stage_paths.append(rel_f)
            elif norm_scope and _COORD._path_matches_any_scope(rel_norm, norm_scope):
                stage_paths.append(rel_f)
            elif not norm_scope and code_xy != "??":
                stage_paths.append(rel_f)
            elif not rel_norm.startswith(".agents/"):
                skipped_product.append(rel_norm)
    dedup_stage = list(dict.fromkeys(stage_paths))
    if dedup_stage:
        subprocess.run(["git", "-C", str(wt), "add", "--", *dedup_stage], capture_output=True, check=False)
    return dedup_stage, list(dict.fromkeys(skipped_product))


def reverify_and_integrate_unit(
    repo_root: Path,
    *,
    wt: Path,
    gid: str,
    tid: str,
    uk: str,
    w_owner: str,
    lease_epoch: int,
    tx_id: str,
    branch: str,
    scope_list: list[str],
    orig_base_sha: str,
    orig_worker_sha: str,
    max_attempts: int = 3,
) -> tuple[bool, str, str, int]:
    """Rebase a completed worker commit onto latest origin/<branch>, re-run native verify_cmd, and integrate."""
    from . import auto_exec, fsm_ops

    rev_proc = subprocess.run(
        ["git", "-C", str(wt), "rev-list", "--reverse", "--first-parent", f"{orig_base_sha}..{orig_worker_sha}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    commits_to_replay = [c.strip() for c in (rev_proc.stdout or "").splitlines() if c.strip()]
    if not commits_to_replay:
        ref = preserve_worker_commit(repo_root, gid=gid, tid=tid, lease_epoch=lease_epoch, worker_sha=orig_worker_sha, wt=wt)
        return False, "reverify_no_commits", ref, 1

    # Capture VERIFIED artifacts published by (gid, tid) in orig_worker_sha before resetting coordination.json
    worker_artifacts: list[dict[str, Any]] = []
    raw_orig_coord = _COORD._git_output(wt, "show", f"{orig_worker_sha}:{_COORD.COORDINATION_REL}")
    if raw_orig_coord.strip():
        try:
            orig_coord_obj = _COORD._ensure_coord_defaults(json.loads(raw_orig_coord))
            for _a_key, a_val in (orig_coord_obj.get("artifacts") or {}).items():
                if not isinstance(a_val, dict):
                    continue
                if (
                    str(a_val.get("goal_id") or a_val.get("producer_goal") or "").strip() == gid
                    and str(a_val.get("producer_task") or "").strip() == tid
                    and str(a_val.get("status") or "").strip().upper() == "VERIFIED"
                ):
                    worker_artifacts.append(a_val)
        except ValueError:
            pass

    last_reason = "reverify_exhausted"
    last_rc = 1
    for attempt in range(1, max(1, max_attempts) + 1):
        fetch_p = subprocess.run(
            ["git", "-C", str(wt), "fetch", "--no-tags", "origin", f"refs/heads/{branch}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if fetch_p.returncode != 0:
            last_reason, last_rc = "reverify_fetch_failed", fetch_p.returncode or 1
            break
        new_base_sha = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "FETCH_HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        ).stdout.strip()
        if not new_base_sha:
            last_reason, last_rc = "reverify_fetch_failed", 1
            break

        subprocess.run(["git", "-C", str(wt), "cherry-pick", "--abort"], capture_output=True, check=False)
        co_p = subprocess.run(
            ["git", "-C", str(wt), "checkout", "--detach", "--force", new_base_sha],
            capture_output=True,
            check=False,
        )
        subprocess.run(["git", "-C", str(wt), "clean", "-fd", "-e", ".tmp"], capture_output=True, check=False)
        if co_p.returncode != 0:
            last_reason, last_rc = "reverify_checkout_failed", co_p.returncode or 1
            break

        conflict_hit = False
        for csha in commits_to_replay:
            cp = subprocess.run(
                ["git", "-C", str(wt), "cherry-pick", "--no-commit", csha],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if cp.returncode != 0:
                if not _resolve_metadata_conflict_in_wt(wt, gid=gid, tid=tid):
                    subprocess.run(["git", "-C", str(wt), "cherry-pick", "--abort"], capture_output=True, check=False)
                    conflict_hit = True
                    break
        if conflict_hit:
            last_reason, last_rc = "reverify_git_conflict", 1
            break

        subprocess.run(["git", "-C", str(wt), "checkout", "HEAD", "--", ".agents/coordination.json"], capture_output=True, check=False)

        pre_verify_digest = auto_exec.compute_product_tree_digest(wt)
        tasks_p = wt / ".agents" / "goals" / gid / "TASKS.yaml"
        verify_cmd = ""
        if tasks_p.is_file():
            parsed_t = fsm_ops.parse_tasks_yaml(tasks_p.read_text(encoding="utf-8"))
            t_obj = next((t for t in (parsed_t.get("tasks") or []) if str(t.get("id") or "").strip() == tid), None)
            if isinstance(t_obj, dict):
                verify_cmd = str(t_obj.get("verify_cmd") or "").strip()
        if verify_cmd:
            vrc = fsm_ops.cmd_run_verify(
                wt,
                task_id=tid,
                goal_id=gid,
                owner=w_owner,
                fencing_token=lease_epoch,
                allow_reuse=False,
                as_json=True,
            )
            if vrc != 0:
                last_reason, last_rc = "reverify_failed", vrc or 1
                break
            post_verify_digest = auto_exec.compute_product_tree_digest(wt)
            if post_verify_digest != pre_verify_digest:
                last_reason, last_rc = "reverify_dirty_worktree", 1
                break

        # Re-bind this task's published artifacts onto latest coordination.json without restoring stale state
        art_failed = False
        for a_val in worker_artifacts:
            aid = str(a_val.get("artifact_id") or "").strip()
            if not aid:
                continue
            ap = str(a_val.get("artifact_path") or "").strip()
            adigest = str(a_val.get("artifact_digest") or "").strip()
            vby = str(a_val.get("verified_by") or w_owner).strip()
            meta = a_val.get("metadata") if isinstance(a_val.get("metadata"), dict) else None
            pub = (
                _COORD.publish_artifact(wt, goal_id=gid, producer_task=tid, artifact_id=aid, artifact_path=ap, verified_by=vby, metadata=meta)
                if ap
                else _COORD.publish_artifact(wt, goal_id=gid, producer_task=tid, artifact_id=aid, artifact_digest=adigest, verified_by=vby, metadata=meta)
            )
            if not pub.get("ok"):
                art_failed = True
                last_reason, last_rc = str(pub.get("code") or "reverify_artifact_invalid").lower(), 1
                break
        if art_failed:
            break

        _staged, skipped_product = stage_scoped_worktree_paths(wt, gid=gid, scope_list=scope_list)
        if skipped_product:
            last_reason, last_rc = "reverify_scope_violation", 1
            break

        commit_p = subprocess.run(
            ["git", "-C", str(wt), "commit", "-m", f"forge(reverify): {uk} [epoch={lease_epoch} attempt={attempt}]"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if commit_p.returncode != 0:
            last_reason, last_rc = "reverify_commit_failed", commit_p.returncode or 1
            break
        reverified_sha = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        ).stdout.strip()
        idata = integrate_work_unit(
            wt,
            goal_id=gid,
            task_id=tid,
            owner=w_owner,
            lease_epoch=lease_epoch,
            tx_id=tx_id,
            worktree=str(wt),
            worker_commit=reverified_sha,
            verified_base_sha=new_base_sha,
            remote="origin",
            branch=branch,
            scope_paths=scope_list or None,
            max_cas_retries=5,
        )
        if idata.get("ok"):
            print(f"[forge:driver] PARALLEL_REVERIFY_INTEGRATED unit={uk} base={new_base_sha[:12]} attempts={attempt}")
            return True, "INTEGRATED", "", 0
        code = str(idata.get("code") or "")
        if code == "VERIFICATION_DIGEST_DRIFT" and idata.get("requires_reverify"):
            last_reason, last_rc = "reverify_exhausted", 1
            continue
        last_reason, last_rc = code.lower() or "integrate_unit_failed", 1
        break

    preserved_ref = preserve_worker_commit(
        repo_root,
        gid=gid,
        tid=tid,
        lease_epoch=lease_epoch,
        worker_sha=orig_worker_sha,
        wt=wt,
    )
    return False, last_reason, preserved_ref, last_rc
