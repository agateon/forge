"""Artifact DAG dependencies, publish/invalidate, work-unit leases, sealing, and plan revision."""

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

if __package__:
    from . import config_policy
else:
    import importlib.util as _iu
    from pathlib import Path as _P
    _s = _iu.spec_from_file_location('forge_lib_config_policy', _P(__file__).resolve().with_name('config_policy.py'))
    config_policy = _iu.module_from_spec(_s)
    _s.loader.exec_module(config_policy)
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


_parse_iso_utc = state_store.parse_iso_utc

_format_iso_utc = state_store.format_iso_utc

_ensure_coord_defaults = state_store.ensure_coord_defaults

save_coordination = state_store.save_coordination

_lease_state = state_store.lease_state

_lease_expires_at = state_store.lease_expires_at

_is_lease_expired = state_store.is_lease_expired

_is_lease_active = state_store.is_lease_active

_prune_expired_resources = state_store.prune_expired_resources

_resolve_default_goal_id = state_store.resolve_default_goal_id

read_lock_view = state_store.read_lock_view

write_unified_lock = state_store.write_unified_lock

def normalize_artifact_deps(raw_deps: Any) -> list[dict[str, str]]:
    """Normalize `artifact_deps` from list of `{producer_task, artifact_id}` dicts or `producer_task:artifact_id` strings."""
    if not raw_deps:
        return []
    items = raw_deps if isinstance(raw_deps, (list, tuple)) else [raw_deps]
    normalized: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        producer = ""
        art_id = ""
        if isinstance(item, dict):
            producer = str(item.get("producer_task") or item.get("producer") or item.get("task_id") or "").strip()
            art_id = str(item.get("artifact_id") or item.get("artifact") or item.get("id") or "").strip()
        elif isinstance(item, str):
            s = item.strip()
            if ":" in s:
                left, right = s.split(":", 1)
                producer = left.strip()
                art_id = right.strip()
        if producer and art_id and (producer, art_id) not in seen:
            seen.add((producer, art_id))
            normalized.append({"producer_task": producer, "artifact_id": art_id})
    return normalized

def artifact_registry_key(goal_id: str, producer_task: str, artifact_id: str) -> str:
    return f"{str(goal_id).strip()}:{str(producer_task).strip()}:{str(artifact_id).strip()}"

def detect_dag_cycles(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Detect dependency cycles across the combined `depends_on` + `artifact_deps` graph."""
    task_map: dict[str, dict[str, Any]] = {}
    for t in tasks or []:
        if isinstance(t, dict):
            tid = str(t.get("id") or "").strip()
            if tid:
                task_map[tid] = t

    adj: dict[str, list[str]] = {}
    unknown_deps: list[dict[str, str]] = []
    for tid, t in task_map.items():
        edges: list[str] = []
        seen_e: set[str] = set()
        for dep in t.get("depends_on") or []:
            d = str(dep).strip()
            if not d:
                continue
            if d not in task_map:
                unknown_deps.append({"task_id": tid, "dep": d, "edge_type": "depends_on"})
            elif d not in seen_e:
                seen_e.add(d)
                edges.append(d)
        for adep in normalize_artifact_deps(t.get("artifact_deps")):
            p = adep["producer_task"]
            if p not in task_map:
                unknown_deps.append({"task_id": tid, "dep": p, "edge_type": "artifact_deps"})
            elif p not in seen_e:
                seen_e.add(p)
                edges.append(p)
        adj[tid] = edges

    color: dict[str, int] = {}
    stack: list[str] = []
    cycle_path: list[str] = []

    def _dfs(node: str) -> bool:
        nonlocal cycle_path
        color[node] = 1
        stack.append(node)
        for nxt in adj.get(node, []):
            c = color.get(nxt, 0)
            if c == 1:
                idx = stack.index(nxt)
                cycle_path = stack[idx:] + [nxt]
                return True
            if c == 0 and _dfs(nxt):
                return True
        stack.pop()
        color[node] = 2
        return False

    for tid in task_map:
        if color.get(tid, 0) == 0 and _dfs(tid):
            return {
                "ok": False,
                "has_cycle": True,
                "code": "DAG_CYCLE_DETECTED",
                "cycle": cycle_path,
                "unknown_deps": unknown_deps,
            }

    return {
        "ok": True,
        "has_cycle": False,
        "code": "OK",
        "cycle": [],
        "unknown_deps": unknown_deps,
    }

def _load_goal_tasks_lightweight(repo_root: Path, goal_id: str | None = None) -> list[dict[str, Any]]:
    """Minimal stdlib YAML reader for TASKS.yaml (`id`, `status`, `depends_on`, `artifact_deps`)."""
    goal_dir = _COORD.resolve_active_goal_dir(repo_root, goal_id=goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    if not tasks_path.is_file():
        return []
    text = tasks_path.read_text(encoding="utf-8", errors="ignore")
    tasks: list[dict[str, Any]] = []
    cur_task: dict[str, Any] | None = None
    cur_list_key: str | None = None
    cur_dict_item: dict[str, Any] | None = None
    in_tasks = False
    item_indent: int | None = None
    key_indent: int | None = None

    def _strip_val(v: str) -> str:
        s = v.strip()
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
            return s[1:-1]
        return s

    def _parse_inline(v: str) -> Any:
        s = v.strip()
        if s == "[]":
            return []
        if s.startswith("[") and s.endswith("]"):
            inner = s[1:-1].strip()
            if not inner:
                return []
            if "{" in inner:
                try:
                    return json.loads(s)
                except ValueError:
                    pass
            return [_strip_val(part) for part in inner.split(",") if part.strip()]
        return _strip_val(s)

    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()
        if indent == 0 and not (in_tasks and stripped.startswith("- ")):
            if stripped == "tasks:":
                in_tasks = True
            else:
                in_tasks = False
            cur_task = None
            cur_list_key = None
            cur_dict_item = None
            item_indent = None
            key_indent = None
            continue
        if not in_tasks:
            continue
        if cur_task is not None and cur_list_key is not None and key_indent is not None:
            if indent >= key_indent and stripped.startswith("- "):
                rest = stripped[2:].strip()
                lst = cur_task.setdefault(cur_list_key, [])
                if (
                    not rest.startswith(('"', "'"))
                    and re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*:\s*", rest)
                    and (": " in rest or rest.endswith(":"))
                ):
                    dk, dv = rest.split(":", 1)
                    cur_dict_item = {dk.strip(): _parse_inline(dv)}
                    lst.append(cur_dict_item)
                else:
                    cur_dict_item = None
                    lst.append(_parse_inline(rest))
                continue
            if cur_dict_item is not None and indent > key_indent and ":" in stripped and not stripped.startswith("- "):
                dk, dv = stripped.split(":", 1)
                cur_dict_item[dk.strip()] = _parse_inline(dv)
                continue
        if stripped.startswith("- ") and (item_indent is None or indent == item_indent):
            item_indent = indent
            key_indent = indent + 2
            cur_task = {}
            tasks.append(cur_task)
            cur_list_key = None
            cur_dict_item = None
            rest = stripped[2:].strip()
            if ":" in rest:
                k, v = rest.split(":", 1)
                key = k.strip()
                vs = v.strip()
                if vs == "":
                    cur_task[key] = []
                    cur_list_key = key
                else:
                    cur_task[key] = _parse_inline(vs)
            continue
        if cur_task is not None and item_indent is not None and indent > item_indent and ":" in stripped:
            if key_indent is None or indent < key_indent:
                key_indent = indent
            if indent == key_indent:
                cur_dict_item = None
                k, v = stripped.split(":", 1)
                key = k.strip()
                vs = v.strip()
                if vs == "":
                    cur_task[key] = []
                    cur_list_key = key
                else:
                    cur_task[key] = _parse_inline(vs)
                    cur_list_key = None
    return tasks

def check_artifact_deps_ready(
    coord: dict[str, Any],
    goal_id: str,
    task: dict[str, Any],
) -> tuple[bool, str, list[str]]:
    """Check whether a task's `artifact_deps` are all authoritatively VERIFIED and not frozen."""
    tid = str(task.get("id") or "").strip()
    unit_key = f"{goal_id}/{tid}" if goal_id else tid
    frozen_units = coord.get("frozen_units") or {}
    if unit_key in frozen_units:
        return False, "UPSTREAM_ARTIFACT_INVALIDATED", [unit_key]

    artifacts = coord.get("artifacts") or {}
    missing_or_unverified: list[str] = []
    invalidated: list[str] = []
    for dep in normalize_artifact_deps(task.get("artifact_deps")):
        key = artifact_registry_key(goal_id, dep["producer_task"], dep["artifact_id"])
        entry = artifacts.get(key)
        if isinstance(entry, dict) and str(entry.get("status") or "").strip().upper() == "INVALIDATED":
            invalidated.append(key)
        elif (
            not isinstance(entry, dict)
            or str(entry.get("status") or "").strip().upper() != "VERIFIED"
            or not str(entry.get("artifact_digest") or "").strip()
        ):
            missing_or_unverified.append(key)

    if invalidated:
        return False, "UPSTREAM_ARTIFACT_INVALIDATED", invalidated
    if missing_or_unverified:
        return False, "ARTIFACT_NOT_VERIFIED", missing_or_unverified
    return True, "OK", []

def publish_artifact(
    repo_root: Path,
    *,
    goal_id: str,
    producer_task: str,
    artifact_id: str,
    artifact_digest: str = "",
    artifact_path: str | Path | None = None,
    verified_by: str = "",
    metadata: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record an authoritatively VERIFIED producer artifact in `.agents/coordination.json`.

    When `artifact_path` is provided, Forge itself reads the real file bytes, computes
    its SHA-256 (rejecting missing/empty/symlink files or explicit digest mismatch),
    binds `candidate_sha = git rev-parse HEAD`, and computes `verification_input_digest`
    directly from the real Git tree.
    """
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for publish-artifact.",
        }
    gid = str(goal_id or "").strip()
    ptask = str(producer_task or "").strip()
    aid = str(artifact_id or "").strip()
    digest = str(artifact_digest or "").strip()
    raw_path = str(artifact_path or "").strip() if artifact_path is not None else ""

    if not gid or not ptask or not aid or (not digest and not raw_path):
        return {
            "ok": False,
            "code": "INVALID_ARTIFACT_PARAMS",
            "error": "goal_id, producer_task, artifact_id, and either artifact_digest or artifact_path must be non-empty.",
        }

    bound_candidate_sha = ""
    bound_verification_digest = ""
    stored_artifact_path = ""
    size_bytes: int | None = None

    if raw_path:
        resolved_root = root.resolve()
        raw_p = Path(raw_path)
        if ".." in raw_p.parts:
            return {
                "ok": False,
                "code": "INVALID_ARTIFACT_FILE",
                "error": f"Artifact path must not contain parent traversal ('..'): {raw_path}",
            }
        if raw_p.is_absolute():
            try:
                rel_p = raw_p.relative_to(root)
                walk_base = root
            except ValueError:
                try:
                    rel_p = raw_p.relative_to(resolved_root)
                    walk_base = resolved_root
                except ValueError:
                    return {
                        "ok": False,
                        "code": "INVALID_ARTIFACT_FILE",
                        "error": f"Artifact path is outside repository root: {raw_path}",
                    }
        else:
            rel_p = raw_p
            walk_base = root

        cur = walk_base
        for part in rel_p.parts:
            cur = cur / part
            if cur.is_symlink():
                return {
                    "ok": False,
                    "code": "INVALID_ARTIFACT_FILE",
                    "error": f"Artifact path traverses a symlink ({cur}): {raw_path}",
                }
        ap = cur
        if not ap.is_file():
            return {
                "ok": False,
                "code": "INVALID_ARTIFACT_FILE",
                "error": f"Artifact file is missing or not a regular file: {raw_path}",
            }
        try:
            stored_artifact_path = ap.resolve().relative_to(resolved_root).as_posix()
        except ValueError:
            return {
                "ok": False,
                "code": "INVALID_ARTIFACT_FILE",
                "error": f"Artifact path resolves outside repository root: {raw_path}",
            }
        try:
            st = ap.stat()
            if st.st_size <= 0:
                return {
                    "ok": False,
                    "code": "EMPTY_ARTIFACT_FILE",
                    "error": f"Artifact file is empty (0 bytes): {raw_path}",
                }
            size_bytes = int(st.st_size)
            with ap.open("rb") as stream:
                computed_sha = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError as exc:
            return {
                "ok": False,
                "code": "UNREADABLE_ARTIFACT_FILE",
                "error": f"Failed to read artifact file {raw_path}: {exc}",
            }
        if digest and digest.lower() != computed_sha:
            return {
                "ok": False,
                "code": "ARTIFACT_DIGEST_MISMATCH",
                "expected_digest": digest.lower(),
                "actual_digest": computed_sha,
                "error": f"Provided artifact_digest ({digest}) does not match real file SHA-256 ({computed_sha}).",
            }
        digest = computed_sha
        bound_candidate_sha = _COORD._git_output(root, "rev-parse", "HEAD").strip()
        vid_info = _COORD.compute_repo_verification_input_digest(
            root,
            goal_id=gid,
            task_id=ptask,
            ref=bound_candidate_sha,
        )
        bound_verification_digest = str(vid_info.get("verification_input_digest") or "")

    now_iso = _format_iso_utc(now or datetime.now(UTC))
    coord = _ensure_coord_defaults(_COORD.load_coordination(root))
    key = artifact_registry_key(gid, ptask, aid)
    entry: dict[str, Any] = {
        "goal_id": gid,
        "producer_task": ptask,
        "artifact_id": aid,
        "artifact_digest": digest,
        "status": "VERIFIED",
        "verified_by": str(verified_by or "").strip(),
        "plan_revision": int(coord.get("plan_revision", 1) or 1),
        "published_at": now_iso,
        "metadata": dict(metadata) if isinstance(metadata, dict) else {},
    }
    if stored_artifact_path:
        entry["artifact_path"] = stored_artifact_path
    if size_bytes is not None:
        entry["size_bytes"] = size_bytes
    if bound_candidate_sha:
        entry["candidate_sha"] = bound_candidate_sha
    if bound_verification_digest:
        entry["verification_input_digest"] = bound_verification_digest
    coord["artifacts"][key] = entry

    # Unfreeze downstream units whose invalidated_artifacts list is cleared by re-verification.
    unfrozen: list[str] = []
    frozen_units = coord["frozen_units"]
    for uk in list(frozen_units.keys()):
        finfo = frozen_units.get(uk)
        if not isinstance(finfo, dict):
            continue
        inv_list = [str(x) for x in (finfo.get("invalidated_artifacts") or []) if str(x) != key]
        if key in (finfo.get("invalidated_artifacts") or []):
            if not inv_list:
                del frozen_units[uk]
                unfrozen.append(uk)
            else:
                finfo["invalidated_artifacts"] = inv_list

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "ARTIFACT_PUBLISHED",
        "key": key,
        "artifact": entry,
        "unfrozen_units": sorted(unfrozen),
    }

def invalidate_artifact(
    repo_root: Path,
    *,
    goal_id: str,
    producer_task: str,
    artifact_id: str,
    reason: str = "",
    tasks: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Mark a producer artifact INVALIDATED and atomically freeze all downstream `artifact_deps` tasks."""
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for invalidate-artifact.",
        }
    gid = str(goal_id or "").strip()
    ptask = str(producer_task or "").strip()
    aid = str(artifact_id or "").strip()
    if not gid or not ptask or not aid:
        return {
            "ok": False,
            "code": "INVALID_ARTIFACT_PARAMS",
            "error": "goal_id, producer_task, and artifact_id must be non-empty.",
        }

    now_iso = _format_iso_utc(now or datetime.now(UTC))
    coord = _ensure_coord_defaults(_COORD.load_coordination(root))
    key = artifact_registry_key(gid, ptask, aid)

    existing = coord["artifacts"].get(key)
    art_entry = dict(existing) if isinstance(existing, dict) else {
        "goal_id": gid,
        "producer_task": ptask,
        "artifact_id": aid,
        "artifact_digest": "",
    }
    art_entry["status"] = "INVALIDATED"
    art_entry["invalidated_at"] = now_iso
    art_entry["invalidation_reason"] = str(reason or "upstream artifact invalidated").strip()
    coord["artifacts"][key] = art_entry

    goal_tasks = tasks if tasks is not None else _load_goal_tasks_lightweight(root, goal_id=gid)

    # Direct downstream consumers of (producer_task, artifact_id) + transitive dependents
    direct_downstream: set[str] = set()
    dependents_map: dict[str, set[str]] = {}
    for t in goal_tasks:
        if not isinstance(t, dict):
            continue
        tid = str(t.get("id") or "").strip()
        if not tid:
            continue
        for dep in t.get("depends_on") or []:
            d = str(dep).strip()
            if d:
                dependents_map.setdefault(d, set()).add(tid)
        for adep in normalize_artifact_deps(t.get("artifact_deps")):
            dependents_map.setdefault(adep["producer_task"], set()).add(tid)
            if adep["producer_task"] == ptask and adep["artifact_id"] == aid:
                direct_downstream.add(tid)

    affected: set[str] = set(direct_downstream)
    queue: deque[str] = deque(sorted(direct_downstream))
    while queue:
        cur = queue.popleft()
        for nxt in sorted(dependents_map.get(cur, set())):
            if nxt not in affected:
                affected.add(nxt)
                queue.append(nxt)

    frozen_unit_keys: list[str] = []
    frozen_lease_keys: list[str] = []
    resources = coord["resources"]

    for dtid in sorted(affected):
        unit_key = f"{gid}/{dtid}"
        prev_f = coord["frozen_units"].get(unit_key)
        inv_arts = list(prev_f.get("invalidated_artifacts") or []) if isinstance(prev_f, dict) else []
        if key not in inv_arts:
            inv_arts.append(key)
        coord["frozen_units"][unit_key] = {
            "goal_id": gid,
            "task_id": dtid,
            "reason": "UPSTREAM_ARTIFACT_INVALIDATED",
            "invalidated_artifacts": inv_arts,
            "frozen_at": now_iso,
            "detail": art_entry["invalidation_reason"],
        }
        frozen_unit_keys.append(unit_key)

        lease = coord["leases"].get(unit_key)
        if isinstance(lease, dict):
            lease["state"] = "FROZEN"
            lease["frozen_reason"] = "UPSTREAM_ARTIFACT_INVALIDATED"
            lease["frozen_by"] = key
            lease["frozen_at"] = now_iso
            for res in lease.get("resources") or []:
                r_key = str(res).strip()
                if r_key and r_key in resources:
                    del resources[r_key]
            frozen_lease_keys.append(unit_key)

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "ARTIFACT_INVALIDATED",
        "key": key,
        "status": "INVALIDATED",
        "reason": art_entry["invalidation_reason"],
        "frozen_units": sorted(frozen_unit_keys),
        "frozen_leases": sorted(frozen_lease_keys),
    }

def _git_run(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )

def _git_ensure_identity(wt_dir: Path, owner: str = "forge") -> None:
    existing = _COORD._git_output(wt_dir, "config", "--get-regexp", r"^user\.(name|email)$")
    has_name = False
    has_email = False
    for line in existing.splitlines():
        if line.startswith("user.name ") and line.split(" ", 1)[1].strip():
            has_name = True
        elif line.startswith("user.email ") and line.split(" ", 1)[1].strip():
            has_email = True
    if not has_name:
        _git_run(wt_dir, "config", "user.name", owner or "forge")
    if not has_email:
        _git_run(wt_dir, "config", "user.email", f"{owner or 'forge'}@forge.local")

def _sync_local_after_remote_cas(
    repo_root: Path,
    remote: str,
    branch: str,
    *,
    target_sha: str = "",
) -> bool:
    """Fast-forward local repo_root to <remote>/<branch> if clean and checked out on <branch>."""
    cur_branch = _COORD._git_output(repo_root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if cur_branch != branch:
        return False
    status = _COORD._git_output(repo_root, "status", "--porcelain").strip()
    if status:
        return False
    if target_sha:
        if _git_run(repo_root, "merge", "--ff-only", target_sha).returncode == 0:
            return True
    if _git_run(repo_root, "fetch", "--no-tags", remote, f"refs/heads/{branch}").returncode != 0:
        return False
    return _git_run(repo_root, "merge", "--ff-only", "FETCH_HEAD").returncode == 0

def claim_work_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    ttl_minutes: int = 30,
    resources: list[str] | tuple[str, ...] | None = None,
    expected_fencing_token: int | None = None,
    tasks: list[dict[str, Any]] | None = None,
    base_sha: str = "",
    remote: str = "",
    branch: str = "",
    max_cas_retries: int = 5,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Claim a per-work-unit lease in `.agents/coordination.json` enforcing bounded concurrency,
    single-winner isolation, mutex resources, DAG acyclicity, and `artifact_deps` verification.

    When `remote` and `branch` are provided, Forge itself fetches `<remote>/<branch>`,
    updates `.agents/coordination.json` on the fetched tip in an isolated worktree,
    commits, and performs atomic non-force CAS `git push <remote> HEAD:refs/heads/<branch>`
    (retrying cleanly on benign sibling contention and hard-rejecting same-unit races
    with `UNIT_ALREADY_LEASED`).
    """
    root = Path(repo_root)
    norm_remote = str(remote or "").strip()
    norm_branch = str(branch or "").strip()
    if norm_remote and norm_branch:
        # Enforce caller branch execution domain BEFORE fetching/entering detached CAS worktree (uh2wkj P0-3)
        _cfg_cas = config_policy.load_config(root)
        _pats_cas = getattr(config_policy, "get_integration_branch_patterns", lambda _c: ["dev/goal/*"])(_cfg_cas)
        _ext_fn = getattr(config_policy, "extract_goal_id_from_branch", None)
        if callable(_ext_fn):
            _target_br_gid = _ext_fn(norm_branch, _pats_cas)
            if _target_br_gid and _target_br_gid != str(goal_id or "").strip():
                return {
                    "ok": False,
                    "code": "BRANCH_GOAL_MISMATCH",
                    "branch": norm_branch,
                    "goal_id": str(goal_id or "").strip(),
                    "error": f"Cannot claim Goal {goal_id!r} on branch {norm_branch!r} (bound to {_target_br_gid!r}).",
                }
            _caller_br_p = _git_run(root, "symbolic-ref", "--quiet", "--short", "HEAD")
            _caller_br = _caller_br_p.stdout.strip() if _caller_br_p.returncode == 0 else ""
            _caller_gid = _ext_fn(_caller_br, _pats_cas) if _caller_br else None
            if _caller_gid:
                if _target_br_gid and _target_br_gid != _caller_gid:
                    return {
                        "ok": False,
                        "code": "CROSS_BRANCH_CLAIM_FORBIDDEN",
                        "caller_branch": _caller_br,
                        "target_branch": norm_branch,
                        "goal_id": str(goal_id or "").strip(),
                        "error": f"Caller on {_caller_br!r} cannot write lease to foreign branch {norm_branch!r}.",
                    }
                if str(goal_id or "").strip() != _caller_gid:
                    return {
                        "ok": False,
                        "code": "CROSS_BRANCH_CLAIM_FORBIDDEN",
                        "caller_branch": _caller_br,
                        "goal_id": str(goal_id or "").strip(),
                        "error": f"Caller on {_caller_br!r} cannot claim foreign Goal {goal_id!r}.",
                    }
        attempts = max(1, int(max_cas_retries or 1))
        last_push_err = ""
        for attempt in range(1, attempts + 1):
            fetch_proc = _git_run(root, "fetch", "--no-tags", norm_remote, f"refs/heads/{norm_branch}")
            if fetch_proc.returncode != 0:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "error": (fetch_proc.stderr or fetch_proc.stdout).strip() or f"git fetch {norm_remote} {norm_branch} failed",
                }
            remote_tip = _COORD._git_output(root, "rev-parse", "FETCH_HEAD").strip()
            if not remote_tip:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "error": f"Could not resolve FETCH_HEAD for {norm_remote}/{norm_branch}.",
                }
            tmp_dir = Path(tempfile.mkdtemp(prefix="forge-claim-cas-"))
            wt_dir = tmp_dir / "wt"
            try:
                wt_add = _git_run(root, "worktree", "add", "--detach", str(wt_dir), remote_tip)
                if wt_add.returncode != 0:
                    return {
                        "ok": False,
                        "code": "WORKTREE_CREATE_FAILED",
                        "error": (wt_add.stderr or wt_add.stdout).strip(),
                    }
                res = claim_work_unit(
                    wt_dir,
                    goal_id=goal_id,
                    task_id=task_id,
                    owner=owner,
                    ttl_minutes=ttl_minutes,
                    resources=resources,
                    expected_fencing_token=expected_fencing_token,
                    tasks=tasks,
                    base_sha=base_sha or remote_tip,
                    now=now,
                )
                if not res.get("ok"):
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["cas_attempts"] = attempt
                    return res

                _git_ensure_identity(wt_dir, owner=str(owner or "forge"))
                _git_run(wt_dir, "add", _COORD.COORDINATION_REL)
                commit_msg = f"forge(claim): {res['unit_key']} by {res['owner']} [epoch={res['lease_epoch']}]"
                c_proc = _git_run(wt_dir, "commit", "-m", commit_msg)
                if c_proc.returncode != 0:
                    return {
                        "ok": False,
                        "code": "CLAIM_COMMIT_FAILED",
                        "error": (c_proc.stderr or c_proc.stdout).strip(),
                    }
                claim_sha = _COORD._git_output(wt_dir, "rev-parse", "HEAD").strip()
                push_proc = _git_run(wt_dir, "push", norm_remote, f"HEAD:refs/heads/{norm_branch}")
                if push_proc.returncode == 0:
                    _sync_local_after_remote_cas(root, norm_remote, norm_branch, target_sha=claim_sha)
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["commit_sha"] = claim_sha
                    res["base_sha"] = remote_tip
                    res["cas_attempts"] = attempt
                    return res
                last_push_err = (push_proc.stderr or push_proc.stdout).strip()
            finally:
                _git_run(root, "worktree", "remove", "--force", str(wt_dir))
                shutil.rmtree(tmp_dir, ignore_errors=True)
        return {
            "ok": False,
            "code": "CAS_PUSH_FAILED",
            "remote": norm_remote,
            "branch": norm_branch,
            "cas_attempts": attempts,
            "error": f"Non-force CAS push failed after {attempts} attempts: {last_push_err}",
        }
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for claim-unit.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    if not gid or not tid or not own:
        return {
            "ok": False,
            "code": "INVALID_CLAIM_PARAMS",
            "error": "goal_id, task_id, and owner must be non-empty.",
        }
    if ttl_minutes < 1:
        return {
            "ok": False,
            "code": "INVALID_TTL",
            "error": "ttl_minutes must be >= 1.",
        }

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = _ensure_coord_defaults(_COORD.load_coordination(root))
    _prune_expired_resources(coord, now_utc)

    # Single-branch & ACTIVE-only hard invariant (wf0ew6 M1.1):
    # PAUSED, ACCEPTED, COMPLETED, HALTED, or non-current goals may NEVER claim work units.
    _active_goals = coord.get("active_goals") or {}
    if not isinstance(_active_goals, dict) or not _active_goals:
        return {
            "ok": False,
            "code": "GOAL_NOT_REGISTERED",
            "goal_id": gid,
            "error": f"No Goal is registered on this branch; register {gid!r} as ACTIVE before claiming work units.",
        }
    if True:
        _current_gids = [
            ogid for ogid, oentry in sorted(_active_goals.items())
            if isinstance(oentry, dict)
            and str(oentry.get("status", "")).strip().upper() in {"ACTIVE", "ACCEPTED", "COMPLETED"}
        ]
        if len(_current_gids) > 1:
            return {
                "ok": False,
                "code": "MULTIPLE_CURRENT_GOALS",
                "current_goals": _current_gids,
                "error": f"Branch has multiple concurrent current goals {_current_gids}; fail closed.",
            }
        _g_entry = _active_goals.get(gid)
        if not isinstance(_g_entry, dict):
            return {
                "ok": False,
                "code": "NON_CURRENT_GOAL" if _current_gids else "GOAL_NOT_REGISTERED",
                "goal_id": gid,
                "current_goals": _current_gids,
                "error": f"Goal {gid!r} is not registered as the active Goal on this branch.",
            }
        _g_status = str(_g_entry.get("status", "")).strip().upper()
        if _g_status == "PAUSED":
            return {
                "ok": False,
                "code": "GOAL_PAUSED",
                "goal_id": gid,
                "status": _g_status,
                "error": f"Goal {gid!r} is PAUSED (frozen); explicit resume is required before claiming work units.",
            }
        if _g_status != "ACTIVE":
            return {
                "ok": False,
                "code": "GOAL_NOT_ACTIVE",
                "goal_id": gid,
                "status": _g_status,
                "error": f"Goal {gid!r} has status {_g_status!r}; only ACTIVE goals may claim work units.",
            }
    _cur_br_claim = norm_branch or _COORD._git_output(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if _cur_br_claim.startswith("dev/goal/"):
        _bound_gid = _cur_br_claim[len("dev/goal/"):].strip()
        if _bound_gid and "/" not in _bound_gid and gid != _bound_gid:
            return {
                "ok": False,
                "code": "CROSS_BRANCH_CLAIM_FORBIDDEN",
                "branch": _cur_br_claim,
                "expected_goal_id": _bound_gid,
                "error": f"Branch {_cur_br_claim!r} is bound to {_bound_gid!r}; cannot claim {gid}/{tid}.",
            }

    cur_token = int(coord.get("fencing_token", 0) or 0)
    if expected_fencing_token is not None and cur_token != int(expected_fencing_token):
        return {
            "ok": False,
            "code": "FENCING_TOKEN_MISMATCH",
            "expected_fencing_token": int(expected_fencing_token),
            "actual_fencing_token": cur_token,
            "error": f"Expected fencing_token {expected_fencing_token}, actual {cur_token}.",
        }

    unit_key = f"{gid}/{tid}"
    if unit_key in (coord.get("frozen_units") or {}):
        return {
            "ok": False,
            "code": "UPSTREAM_ARTIFACT_INVALIDATED",
            "unit_key": unit_key,
            "frozen": coord["frozen_units"][unit_key],
            "error": f"Work unit {unit_key} is frozen due to invalidated upstream artifact.",
        }

    goal_tasks = tasks if tasks is not None else _load_goal_tasks_lightweight(root, goal_id=gid)
    if goal_tasks:
        dag_check = detect_dag_cycles(goal_tasks)
        if not dag_check["ok"]:
            return {
                "ok": False,
                "code": "DAG_CYCLE_DETECTED",
                "cycle": dag_check["cycle"],
                "error": f"Dependency cycle detected across depends_on/artifact_deps: {dag_check['cycle']}",
            }
        task_map = {str(t.get("id") or "").strip(): t for t in goal_tasks if isinstance(t, dict) and str(t.get("id") or "").strip()}
        if tid in task_map:
            t_obj = task_map[tid]
            done_ids = {
                k for k, v in task_map.items()
                if str(v.get("status") or "").strip().upper() in {"DONE", "DEFERRED"}
            }
            unmet_deps = [
                str(d).strip() for d in (t_obj.get("depends_on") or [])
                if str(d).strip() and str(d).strip() not in done_ids
            ]
            if unmet_deps:
                return {
                    "ok": False,
                    "code": "DEPENDENCY_NOT_MET",
                    "unit_key": unit_key,
                    "unmet_dependencies": unmet_deps,
                    "error": f"Work unit {unit_key} has unfinished depends_on: {unmet_deps}",
                }
            art_ok, art_code, art_details = check_artifact_deps_ready(coord, gid, t_obj)
            if not art_ok:
                return {
                    "ok": False,
                    "code": art_code,
                    "unit_key": unit_key,
                    "artifacts": art_details,
                    "error": f"Work unit {unit_key} blocked by artifact_deps ({art_code}): {art_details}",
                }

    leases = coord["leases"]
    existing = leases.get(unit_key)
    if isinstance(existing, dict):
        if _lease_state(existing) == "FROZEN":
            return {
                "ok": False,
                "code": "UPSTREAM_ARTIFACT_INVALIDATED",
                "unit_key": unit_key,
                "error": f"Work unit {unit_key} lease is FROZEN.",
            }
        if _is_lease_active(existing, now_utc):
            return {
                "ok": False,
                "code": "UNIT_ALREADY_LEASED",
                "unit_key": unit_key,
                "current_owner": existing.get("owner", ""),
                "lease_epoch": existing.get("lease_epoch", 0),
                "error": f"Work unit {unit_key} is already leased by {existing.get('owner', '')}.",
            }

    active_leases = [
        (uk, lobj) for uk, lobj in leases.items()
        if isinstance(lobj, dict) and _is_lease_active(lobj, now_utc)
    ]
    max_conc = int(coord.get("max_concurrency", 1) or 1)
    if len(active_leases) >= max_conc:
        return {
            "ok": False,
            "code": "CONCURRENCY_LIMIT_REACHED",
            "max_concurrency": max_conc,
            "active_leases": len(active_leases),
            "error": f"Active leases ({len(active_leases)}) reached max_concurrency ({max_conc}).",
        }

    norm_resources = sorted({str(r).strip() for r in (resources or []) if str(r).strip()})
    if norm_resources:
        # Check against both active leases and coordination.json resources map
        held_by_unit: dict[str, str] = {}
        for uk, lobj in active_leases:
            if uk == unit_key:
                continue
            for r in lobj.get("resources") or []:
                rs = str(r).strip()
                if rs:
                    held_by_unit[rs] = uk
        for r in norm_resources:
            if r in held_by_unit:
                return {
                    "ok": False,
                    "code": "RESOURCE_LOCKED",
                    "resource": r,
                    "held_by": held_by_unit[r],
                    "error": f"Resource {r!r} is locked by active lease {held_by_unit[r]}.",
                }
            if r in coord["resources"]:
                return {
                    "ok": False,
                    "code": "RESOURCE_LOCKED",
                    "resource": r,
                    "held_by": coord["resources"][r],
                    "error": f"Resource {r!r} is locked by {coord['resources'][r]}.",
                }

    new_token = cur_token + 1
    coord["fencing_token"] = new_token
    if gid not in coord["active_goals"]:
        coord["active_goals"][gid] = {
            "status": "ACTIVE",
            "umbrella_ref": None,
            "goal_dir": f"{_COORD.GOALS_DIR_REL}/{gid}",
        }

    now_iso = _format_iso_utc(now_utc)
    expire_iso = _format_iso_utc(now_utc + timedelta(minutes=int(ttl_minutes)))
    plan_rev = int(coord.get("plan_revision", 1) or 1)
    head_sha = str(base_sha or "").strip() or _COORD._git_output(root, "rev-parse", "HEAD").strip()

    _g_entry_rev = (coord.get("active_goals") or {}).get(gid)
    _claimed_goal_rev = int(_g_entry_rev.get("goal_revision", 1) or 1) if isinstance(_g_entry_rev, dict) else 1
    lease_rec: dict[str, Any] = {
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": new_token,
        "state": "ACTIVE",
        "base_sha": head_sha,
        "plan_revision": plan_rev,
        "claimed_goal_revision": _claimed_goal_rev,
        "resources": norm_resources,
        "acquired_at": now_iso,
        "heartbeat_at": now_iso,
        "expires_at": expire_iso,
    }
    leases[unit_key] = lease_rec
    for r in norm_resources:
        coord["resources"][r] = own

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "CLAIMED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": new_token,
        "fencing_token": new_token,
        "plan_revision": plan_rev,
        "resources": norm_resources,
        "expires_at": expire_iso,
        "lease": lease_rec,
    }

def release_work_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int | None = None,
    reason: str = "",
    remote: str = "",
    branch: str = "",
    max_cas_retries: int = 5,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Release a claimed per-work-unit lease in `.agents/coordination.json`.

    Idempotent if the lease is already absent or released. When `remote` and `branch`
    are provided, fetches `<remote>/<branch>`, releases the lease in an isolated
    worktree, commits, and performs non-force CAS `git push` with bounded retries.
    """
    root = Path(repo_root)
    norm_remote = str(remote or "").strip()
    norm_branch = str(branch or "").strip()
    if norm_remote and norm_branch:
        attempts = max(1, int(max_cas_retries or 1))
        last_push_err = ""
        for attempt in range(1, attempts + 1):
            fetch_proc = _git_run(root, "fetch", "--no-tags", norm_remote, f"refs/heads/{norm_branch}")
            if fetch_proc.returncode != 0:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "error": (fetch_proc.stderr or fetch_proc.stdout).strip()
                    or f"git fetch {norm_remote} {norm_branch} failed",
                }
            remote_tip = _COORD._git_output(root, "rev-parse", "FETCH_HEAD").strip()
            if not remote_tip:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "error": f"Could not resolve FETCH_HEAD for {norm_remote}/{norm_branch}.",
                }
            tmp_dir = Path(tempfile.mkdtemp(prefix="forge-release-cas-"))
            wt_dir = tmp_dir / "wt"
            try:
                wt_add = _git_run(root, "worktree", "add", "--detach", str(wt_dir), remote_tip)
                if wt_add.returncode != 0:
                    return {
                        "ok": False,
                        "code": "WORKTREE_CREATE_FAILED",
                        "error": (wt_add.stderr or wt_add.stdout).strip(),
                    }
                res = release_work_unit(
                    wt_dir,
                    goal_id=goal_id,
                    task_id=task_id,
                    owner=owner,
                    lease_epoch=lease_epoch,
                    reason=reason,
                    now=now,
                )
                if not res.get("ok"):
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["cas_attempts"] = attempt
                    return res
                if res.get("code") == "ALREADY_RELEASED":
                    _sync_local_after_remote_cas(root, norm_remote, norm_branch, target_sha=remote_tip)
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["commit_sha"] = remote_tip
                    res["cas_attempts"] = attempt
                    return res

                _git_ensure_identity(wt_dir, owner=str(owner or "forge"))
                _git_run(wt_dir, "add", _COORD.COORDINATION_REL)
                rsn_suffix = f" ({res['reason']})" if res.get("reason") else ""
                commit_msg = (
                    f"forge(release): {res['unit_key']} by {res['owner']} "
                    f"[epoch={res['lease_epoch']}]{rsn_suffix}"
                )
                c_proc = _git_run(wt_dir, "commit", "-m", commit_msg)
                if c_proc.returncode != 0:
                    return {
                        "ok": False,
                        "code": "RELEASE_COMMIT_FAILED",
                        "error": (c_proc.stderr or c_proc.stdout).strip(),
                    }
                release_sha = _COORD._git_output(wt_dir, "rev-parse", "HEAD").strip()
                push_proc = _git_run(wt_dir, "push", norm_remote, f"HEAD:refs/heads/{norm_branch}")
                if push_proc.returncode == 0:
                    _sync_local_after_remote_cas(root, norm_remote, norm_branch, target_sha=release_sha)
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["commit_sha"] = release_sha
                    res["base_sha"] = remote_tip
                    res["cas_attempts"] = attempt
                    return res
                last_push_err = (push_proc.stderr or push_proc.stdout).strip()
            finally:
                _git_run(root, "worktree", "remove", "--force", str(wt_dir))
                shutil.rmtree(tmp_dir, ignore_errors=True)
        return {
            "ok": False,
            "code": "CAS_PUSH_FAILED",
            "remote": norm_remote,
            "branch": norm_branch,
            "cas_attempts": attempts,
            "error": f"Non-force CAS push failed after {attempts} attempts: {last_push_err}",
        }

    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for release-unit.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    rsn = str(reason or "").strip()
    if not gid or not tid or not own:
        return {
            "ok": False,
            "code": "INVALID_RELEASE_PARAMS",
            "error": "goal_id, task_id, and owner must be non-empty.",
        }

    coord = _ensure_coord_defaults(_COORD.load_coordination(root))
    unit_key = f"{gid}/{tid}"
    leases = coord["leases"]
    existing = leases.get(unit_key)
    if not isinstance(existing, dict) or _lease_state(existing) in {"RELEASED", "INTEGRATED"}:
        return {
            "ok": True,
            "code": "ALREADY_RELEASED",
            "unit_key": unit_key,
            "goal_id": gid,
            "task_id": tid,
            "owner": own,
            "lease_epoch": int(lease_epoch or 0),
            "released": False,
            "reason": rsn,
        }

    cur_owner = str(existing.get("owner") or "").strip()
    cur_epoch = int(existing.get("lease_epoch", 0) or 0)
    if cur_owner != own:
        return {
            "ok": False,
            "code": "LEASE_OWNER_MISMATCH",
            "unit_key": unit_key,
            "current_owner": cur_owner,
            "requested_owner": own,
            "error": f"Work unit {unit_key} is leased by {cur_owner!r}, not {own!r}.",
        }
    if lease_epoch is not None and cur_epoch != int(lease_epoch):
        return {
            "ok": False,
            "code": "LEASE_EPOCH_MISMATCH",
            "unit_key": unit_key,
            "current_epoch": cur_epoch,
            "requested_epoch": int(lease_epoch),
            "error": f"Work unit {unit_key} lease_epoch is {cur_epoch}, not {int(lease_epoch)}.",
        }

    for r in existing.get("resources") or []:
        r_key = str(r).strip()
        if r_key and coord["resources"].get(r_key) == cur_owner:
            del coord["resources"][r_key]
    del leases[unit_key]
    _COORD._remove_queue_entry(coord["integration_queue"], unit_key)
    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "RELEASED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": cur_epoch,
        "released": True,
        "reason": rsn,
    }

def renew_work_unit_lease(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int,
    ttl_minutes: int = 30,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Renew an active per-work-unit lease after validating owner and `lease_epoch`."""
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for renew-lease.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    unit_key = f"{gid}/{tid}"
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = _ensure_coord_defaults(_COORD.load_coordination(root))

    lease = coord["leases"].get(unit_key)
    if not isinstance(lease, dict):
        return {
            "ok": False,
            "code": "LEASE_NOT_FOUND",
            "unit_key": unit_key,
            "error": f"No lease found for {unit_key}.",
        }
    if _lease_state(lease) == "FROZEN" or unit_key in coord["frozen_units"]:
        return {
            "ok": False,
            "code": "UPSTREAM_ARTIFACT_INVALIDATED",
            "unit_key": unit_key,
            "error": f"Lease {unit_key} is FROZEN due to invalidated upstream artifact.",
        }
    if int(lease.get("lease_epoch", 0) or 0) != int(lease_epoch):
        return {
            "ok": False,
            "code": "STALE_LEASE_EPOCH",
            "unit_key": unit_key,
            "expected_lease_epoch": int(lease.get("lease_epoch", 0) or 0),
            "provided_lease_epoch": int(lease_epoch),
            "error": f"Stale lease_epoch {lease_epoch} (active is {lease.get('lease_epoch')}).",
        }
    if str(lease.get("owner") or "").strip() != own:
        return {
            "ok": False,
            "code": "LEASE_OWNER_MISMATCH",
            "unit_key": unit_key,
            "expected_owner": str(lease.get("owner") or "").strip(),
            "provided_owner": own,
            "error": f"Lease owner mismatch for {unit_key}.",
        }
    if _lease_state(lease) != "ACTIVE":
        return {
            "ok": False,
            "code": "LEASE_NOT_ACTIVE",
            "unit_key": unit_key,
            "state": _lease_state(lease),
            "error": f"Lease {unit_key} is not ACTIVE (state={_lease_state(lease)}).",
        }
    if _is_lease_expired(lease, now_utc):
        return {
            "ok": False,
            "code": "LEASE_EXPIRED",
            "unit_key": unit_key,
            "error": f"Lease {unit_key} already expired at {_lease_expires_at(lease)}.",
        }

    now_iso = _format_iso_utc(now_utc)
    new_expire = _format_iso_utc(now_utc + timedelta(minutes=int(ttl_minutes)))
    lease["heartbeat_at"] = now_iso
    lease["expires_at"] = new_expire
    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "RENEWED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": int(lease_epoch),
        "expires_at": new_expire,
        "lease": lease,
    }

def seal_work_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int,
    artifact_id: str = "",
    artifact_digest: str = "",
    verification_digest: str = "",
    plan_revision: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Seal an active per-work-unit lease, validating `lease_epoch`, `plan_revision`, and upstream freeze state."""
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for seal-unit.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    unit_key = f"{gid}/{tid}"
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = _ensure_coord_defaults(_COORD.load_coordination(root))

    lease = coord["leases"].get(unit_key)
    if unit_key in coord["frozen_units"] or (isinstance(lease, dict) and _lease_state(lease) == "FROZEN"):
        return {
            "ok": False,
            "code": "UPSTREAM_ARTIFACT_INVALIDATED",
            "unit_key": unit_key,
            "error": f"Cannot seal frozen work unit {unit_key} (upstream artifact invalidated).",
        }
    if not isinstance(lease, dict):
        return {
            "ok": False,
            "code": "LEASE_NOT_FOUND",
            "unit_key": unit_key,
            "error": f"No lease found for {unit_key}.",
        }
    if int(lease.get("lease_epoch", 0) or 0) != int(lease_epoch):
        return {
            "ok": False,
            "code": "STALE_LEASE_EPOCH",
            "unit_key": unit_key,
            "expected_lease_epoch": int(lease.get("lease_epoch", 0) or 0),
            "provided_lease_epoch": int(lease_epoch),
            "error": f"Stale lease_epoch {lease_epoch} (active is {lease.get('lease_epoch')}).",
        }
    if str(lease.get("owner") or "").strip() != own:
        return {
            "ok": False,
            "code": "LEASE_OWNER_MISMATCH",
            "unit_key": unit_key,
            "expected_owner": str(lease.get("owner") or "").strip(),
            "provided_owner": own,
            "error": f"Lease owner mismatch for {unit_key}.",
        }

    current_rev = int(coord.get("plan_revision", 1) or 1)
    lease_rev = int(lease.get("plan_revision", 1) or 1)
    provided_rev = int(plan_revision) if plan_revision is not None else lease_rev
    if _lease_state(lease) == "NEEDS_REVERIFY" or lease_rev < current_rev or provided_rev < current_rev:
        return {
            "ok": False,
            "code": "STALE_PLAN_REVISION",
            "unit_key": unit_key,
            "current_plan_revision": current_rev,
            "lease_plan_revision": lease_rev,
            "provided_plan_revision": provided_rev,
            "error": (
                f"Stale plan_revision for {unit_key}: current={current_rev}, "
                f"lease={lease_rev}, provided={provided_rev}; re-verification required."
            ),
        }

    if _lease_state(lease) != "ACTIVE":
        return {
            "ok": False,
            "code": "LEASE_NOT_ACTIVE",
            "unit_key": unit_key,
            "state": _lease_state(lease),
            "error": f"Lease {unit_key} is not ACTIVE (state={_lease_state(lease)}).",
        }
    if _is_lease_expired(lease, now_utc):
        return {
            "ok": False,
            "code": "LEASE_EXPIRED",
            "unit_key": unit_key,
            "error": f"Lease {unit_key} expired at {_lease_expires_at(lease)}.",
        }

    now_iso = _format_iso_utc(now_utc)
    released_resources = list(lease.get("resources") or [])
    for res in released_resources:
        r_key = str(res).strip()
        if r_key and r_key in coord["resources"]:
            del coord["resources"][r_key]

    lease["state"] = "SEALED"
    lease["sealed_at"] = now_iso
    lease["heartbeat_at"] = now_iso
    lease["verification_input_digest"] = str(verification_digest or "").strip()
    lease["plan_revision"] = current_rev
    lease["resources"] = []
    lease["released_resources"] = released_resources

    art_id = str(artifact_id or "").strip()
    art_dig = str(artifact_digest or "").strip()
    published_key = ""
    if art_id and art_dig:
        published_key = artifact_registry_key(gid, tid, art_id)
        art_meta = {
            "goal_id": gid,
            "producer_task": tid,
            "artifact_id": art_id,
            "artifact_digest": art_dig,
            "status": "VERIFIED",
            "verified_by": own,
            "plan_revision": current_rev,
            "published_at": now_iso,
        }
        lease["artifact"] = art_meta
        coord["artifacts"][published_key] = art_meta

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "SEALED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": int(lease_epoch),
        "plan_revision": current_rev,
        "verification_input_digest": lease["verification_input_digest"],
        "released_resources": released_resources,
        "published_artifact_key": published_key,
        "lease": lease,
    }

def bump_plan_revision(
    repo_root: Path,
    *,
    goal_id: str,
    reason: str,
    expected_revision: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically increment `plan_revision` in `.agents/coordination.json` and flag older SEALED leases as NEEDS_REVERIFY."""
    root = Path(repo_root)
    if not _COORD.is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for plan-revision.",
        }
    gid = str(goal_id or "").strip()
    rsn = str(reason or "").strip()
    if not gid or not rsn:
        return {
            "ok": False,
            "code": "INVALID_PLAN_REVISION_PARAMS",
            "error": "goal_id and reason must be non-empty.",
        }

    now_iso = _format_iso_utc(now or datetime.now(UTC))
    coord = _ensure_coord_defaults(_COORD.load_coordination(root))
    cur_rev = int(coord.get("plan_revision", 1) or 1)
    if expected_revision is not None and cur_rev != int(expected_revision):
        return {
            "ok": False,
            "code": "PLAN_REVISION_MISMATCH",
            "expected_revision": int(expected_revision),
            "actual_revision": cur_rev,
            "error": f"Expected plan_revision {expected_revision}, actual {cur_rev}.",
        }

    new_rev = cur_rev + 1
    coord["plan_revision"] = new_rev
    coord["plan_revisions"].append({
        "revision": new_rev,
        "previous_revision": cur_rev,
        "goal_id": gid,
        "reason": rsn,
        "recorded_at": now_iso,
    })

    flagged_leases: list[str] = []
    for uk, lease in coord["leases"].items():
        if not isinstance(lease, dict):
            continue
        same_goal = str(lease.get("goal_id") or "") == gid or uk.startswith(f"{gid}/")
        if not same_goal:
            continue
        l_rev = int(lease.get("plan_revision", 1) or 1)
        if l_rev < new_rev and _lease_state(lease) == "SEALED":
            lease["state"] = "NEEDS_REVERIFY"
            lease["reverify_reason"] = "STALE_PLAN_REVISION"
            lease["invalidated_by_revision"] = new_rev
            flagged_leases.append(uk)

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "PLAN_REVISION_BUMPED",
        "goal_id": gid,
        "previous_revision": cur_rev,
        "plan_revision": new_rev,
        "reason": rsn,
        "flagged_leases": sorted(flagged_leases),
    }
