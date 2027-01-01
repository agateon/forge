"""Unified state-storage adapter for Forge v0.5.13+.

Encapsulates legacy (`.agents/lock.json`, `.agents/current/`) vs unified
(`.agents/coordination.json`, `.agents/goals/<goal_id>/`) layout detection,
active goal directory/relative-path resolution, lock/lease state load/save,
control-state persistence, and lock-file path resolution.

100% project-agnostic, Python 3.11+ stdlib-only (zero third-party dependencies).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

COORDINATION_REL = ".agents/coordination.json"
GOALS_DIR_REL = ".agents/goals"
LEGACY_CURRENT_REL = ".agents/current"
LEGACY_LOCK_REL = ".agents/lock.json"


def _atomic_write_text(path: Path, text: str) -> Path:
    """Crash-safe sibling temp-file write + atomic replace (stdlib-only, vendored-safe)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = -1
    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(
            dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
        )
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_path, target.stat().st_mode & 0o777)
        except OSError:
            pass
        os.replace(tmp_path, target)
        tmp_path = ""
        if os.name != "nt":
            try:
                dfd = os.open(str(target.parent), os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    return target


def atomic_write_json(path: Path, payload: dict[str, Any], *, sort_keys: bool = False) -> Path:
    rendered = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=sort_keys,
    ) + "\n"
    return _atomic_write_text(path, rendered)


AUTHORITATIVE_GOAL_FILENAMES = frozenset({
    "TASKS.yaml",
    "PROGRESS.jsonl",
    "HANDOFF.md",
    "RELEASE.json",
})

UNIFIED_GOAL_AUTHORITATIVE_RE = re.compile(
    r"^\.agents/goals/[^/]+/(?:TASKS\.yaml|PROGRESS\.jsonl|HANDOFF\.md|RELEASE\.json)$"
)


def _normalize_rel_path(rel_path: str) -> str:
    norm = str(rel_path or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.rstrip("/")


def parse_iso_utc(raw: str) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime, or None."""
    if not raw or not str(raw).strip():
        return None
    normalized = str(raw).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def format_iso_utc(dt: datetime) -> str:
    """Format a datetime as canonical UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`)."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_unified_state(repo_root: Path) -> bool:
    """Return True when the repository uses unified v0.5+ state (`.agents/coordination.json`)."""
    return (Path(repo_root) / COORDINATION_REL).is_file()


def has_legacy_state(repo_root: Path) -> bool:
    """Return True when legacy `.agents/lock.json` or `.agents/current/` exists."""
    root = Path(repo_root)
    return (root / LEGACY_LOCK_REL).exists() or (root / LEGACY_CURRENT_REL).exists()


def has_dual_state(repo_root: Path) -> bool:
    """Return True when unified `.agents/coordination.json` coexists with legacy state."""
    return is_unified_state(repo_root) and has_legacy_state(repo_root)


def state_layout(repo_root: Path) -> str:
    """Return `'unified'` when `.agents/coordination.json` is present, else `'legacy'`."""
    return "unified" if is_unified_state(repo_root) else "legacy"


def resolve_lock_rel(repo_root: Path) -> str:
    """Return the repo-relative POSIX path to the active lock/control state file."""
    return COORDINATION_REL if is_unified_state(repo_root) else LEGACY_LOCK_REL


def resolve_lock_path(repo_root: Path) -> Path:
    """Return the absolute/joined Path to the active lock/control state file."""
    return Path(repo_root) / resolve_lock_rel(repo_root)


def has_lock_state(repo_root: Path) -> bool:
    """Return True when either unified `.agents/coordination.json` or legacy `.agents/lock.json` exists."""
    root = Path(repo_root)
    return is_unified_state(root) or (root / LEGACY_LOCK_REL).is_file()


def is_authoritative_state_path(rel_path: str) -> bool:
    """Return True if `rel_path` is a Driver-owned authoritative protocol state file.

    Covers both legacy v0.4.8 (`.agents/lock.json`, `.agents/current/{TASKS.yaml,
    PROGRESS.jsonl,HANDOFF.md,RELEASE.json}`) and unified v0.5+ (`.agents/coordination.json`,
    `.agents/goals/<goal_id>/{TASKS.yaml,PROGRESS.jsonl,HANDOFF.md,RELEASE.json}`).
    """
    norm = _normalize_rel_path(rel_path)
    if norm in {LEGACY_LOCK_REL, COORDINATION_REL}:
        return True
    if norm.startswith(f"{LEGACY_CURRENT_REL}/"):
        name = norm[len(LEGACY_CURRENT_REL) + 1 :]
        return "/" not in name and name in AUTHORITATIVE_GOAL_FILENAMES
    return bool(UNIFIED_GOAL_AUTHORITATIVE_RE.match(norm))


def ensure_coord_defaults(coord: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of `coord` with all schema defaults normalized."""
    out = dict(coord)
    out.setdefault("schema_version", 1)
    max_conc = out.get("max_concurrency", 1)
    if not isinstance(max_conc, int) or isinstance(max_conc, bool) or max_conc < 1:
        max_conc = 1
    out["max_concurrency"] = max_conc
    ft = out.get("fencing_token", 0)
    if not isinstance(ft, int) or isinstance(ft, bool) or ft < 0:
        ft = 0
    out["fencing_token"] = ft
    pr = out.get("plan_revision", 1)
    if not isinstance(pr, int) or isinstance(pr, bool) or pr < 1:
        pr = 1
    out["plan_revision"] = pr
    if not isinstance(out.get("plan_revisions"), list):
        out["plan_revisions"] = []
    if not isinstance(out.get("active_goals"), dict):
        out["active_goals"] = {}
    if not isinstance(out.get("leases"), dict):
        out["leases"] = {}
    if not isinstance(out.get("resources"), dict):
        out["resources"] = {}
    if not isinstance(out.get("artifacts"), dict):
        out["artifacts"] = {}
    if not isinstance(out.get("frozen_units"), dict):
        out["frozen_units"] = {}
    if not isinstance(out.get("committed_tx_ids"), list):
        out["committed_tx_ids"] = []
    if not isinstance(out.get("committed_tx_meta"), dict):
        out["committed_tx_meta"] = {}
    if not isinstance(out.get("integration_queue"), list):
        out["integration_queue"] = []
    if not isinstance(out.get("conflict_history"), list):
        out["conflict_history"] = []
    if not isinstance(out.get("umbrellas"), dict):
        out["umbrellas"] = {}
    if not isinstance(out.get("goal_commits"), dict):
        out["goal_commits"] = {}
    return out


def load_coordination(repo_root: Path) -> dict[str, Any]:
    """Load `.agents/coordination.json` if present; otherwise return an empty dict."""
    coord_path = Path(repo_root) / COORDINATION_REL
    if not coord_path.is_file():
        return {}
    try:
        data = json.loads(coord_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_coordination(repo_root: Path, coord: dict[str, Any]) -> Path:
    """Persist `.agents/coordination.json` deterministically."""
    root = Path(repo_root)
    coord_path = root / COORDINATION_REL
    return atomic_write_json(coord_path, coord, sort_keys=True)


def load_control_state(repo_root: Path) -> dict[str, Any]:
    """Load the active control-state JSON (`.agents/coordination.json` if unified, else `.agents/lock.json`)."""
    root = Path(repo_root)
    path = resolve_lock_path(root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_control_state(repo_root: Path, payload: dict[str, Any]) -> Path:
    """Persist the active control-state JSON deterministically without creating dual state."""
    root = Path(repo_root)
    if is_unified_state(root):
        return save_coordination(root, payload)
    lock_path = root / LEGACY_LOCK_REL
    return atomic_write_json(lock_path, payload)


CURRENT_GOAL_STATUSES = frozenset({"ACTIVE", "ACCEPTED", "COMPLETED"})


def list_current_goal_ids(coord: dict[str, Any]) -> list[str]:
    """Return sorted goal IDs currently occupying the single-branch slot (ACTIVE/ACCEPTED/COMPLETED)."""
    active_goals = coord.get("active_goals") or {}
    if not isinstance(active_goals, dict):
        return []
    out: list[str] = []
    for gid in sorted(active_goals):
        entry = active_goals.get(gid)
        if isinstance(entry, dict) and str(entry.get("status", "")).strip().upper() in CURRENT_GOAL_STATUSES:
            out.append(str(gid).strip())
    return out


def resolve_single_current_goal(coord: dict[str, Any]) -> tuple[str | None, str | None]:
    """Resolve the single current Goal on this branch, failing closed if >1 occupy the slot.

    PAUSED and HALTED goals are frozen and never returned as the implicit current Goal.
    """
    current = list_current_goal_ids(coord)
    if len(current) == 1:
        return current[0], None
    if len(current) > 1:
        return None, f"MULTIPLE_CURRENT_GOALS: branch has {len(current)} concurrent current goals {current}"
    return None, None


def resolve_goal_dir(repo_root: Path, goal_id: str | None = None) -> Path:
    """Resolve the active goal directory across unified v0.5+ and legacy v0.4.8 layouts.

    - Post-migration (`.agents/coordination.json` present): returns `.agents/goals/<goal_id>/`
      for an explicit `goal_id` or the unique current Goal (ACTIVE/ACCEPTED/COMPLETED).
      Never silently falls back to a PAUSED goal or scans `.agents/goals/` subdirs.
    - Pre-migration (legacy v0.4.8): returns `.agents/current/`.
    """
    root = Path(repo_root)
    if not is_unified_state(root):
        return root / LEGACY_CURRENT_REL

    coord = load_coordination(root)
    active_goals = coord.get("active_goals")
    if goal_id and str(goal_id).strip():
        gid = str(goal_id).strip()
        if isinstance(active_goals, dict):
            entry = active_goals.get(gid)
            if isinstance(entry, dict) and entry.get("goal_dir"):
                return root / _normalize_rel_path(str(entry["goal_dir"]))
        return root / GOALS_DIR_REL / gid

    cur_gid, cur_err = resolve_single_current_goal(coord)
    if cur_gid and cur_err is None and isinstance(active_goals, dict):
        entry = active_goals.get(cur_gid)
        if isinstance(entry, dict) and entry.get("goal_dir"):
            return root / _normalize_rel_path(str(entry["goal_dir"]))
        return root / GOALS_DIR_REL / cur_gid

    return root / GOALS_DIR_REL


def resolve_goal_rel(repo_root: Path, goal_id: str | None = None) -> str:
    """Return the repo-relative POSIX path of the active goal directory."""
    root = Path(repo_root).resolve()
    target = resolve_goal_dir(root, goal_id=goal_id).resolve()
    try:
        return target.relative_to(root).as_posix()
    except ValueError:
        return LEGACY_CURRENT_REL


def lease_state(lease: dict[str, Any]) -> str:
    """Return the normalized uppercase lease state string."""
    return str(lease.get("state") or "ACTIVE").strip().upper()


def lease_expires_at(lease: dict[str, Any]) -> str:
    """Return the lease expiration timestamp string (`expires_at` or legacy `expire_at`)."""
    return str(lease.get("expires_at") or lease.get("expire_at") or "").strip()


def is_lease_expired(lease: dict[str, Any], now_utc: datetime) -> bool:
    """Return True when the lease expiration timestamp is missing/invalid or in the past."""
    exp_dt = parse_iso_utc(lease_expires_at(lease))
    return exp_dt is None or now_utc >= exp_dt


def is_lease_active(lease: dict[str, Any], now_utc: datetime) -> bool:
    """Return True when `lease` is in an active state and not expired at `now_utc`."""
    if not isinstance(lease, dict):
        return False
    if lease_state(lease) not in {"ACTIVE", "LOCKED", "RELEASING"}:
        return False
    return not is_lease_expired(lease, now_utc)


def prune_expired_resources(coord: dict[str, Any], now_utc: datetime) -> None:
    """Drop resource locks held by expired/inactive leases while preserving manual locks."""
    leases = coord.get("leases") or {}
    active_res_owners: dict[str, str] = {}
    for unit_key, lease in leases.items():
        if not isinstance(lease, dict):
            continue
        if is_lease_active(lease, now_utc):
            for res in lease.get("resources") or []:
                r = str(res).strip()
                if r:
                    active_res_owners[r] = str(lease.get("owner") or unit_key).strip()
    existing_res = coord.get("resources") or {}
    inactive_res: set[str] = set()
    for lease in leases.values():
        if isinstance(lease, dict) and not is_lease_active(lease, now_utc):
            for res in lease.get("resources") or []:
                r = str(res).strip()
                if r:
                    inactive_res.add(r)
    new_res: dict[str, str] = {}
    for r, holder in existing_res.items():
        r_key = str(r).strip()
        if not r_key:
            continue
        if r_key in active_res_owners:
            new_res[r_key] = active_res_owners[r_key]
        elif r_key not in inactive_res:
            new_res[r_key] = str(holder).strip()
    for r, holder in active_res_owners.items():
        new_res[r] = holder
    coord["resources"] = new_res


def resolve_default_goal_id(coord: dict[str, Any], goal_id: str | None = None) -> str:
    """Resolve explicit `goal_id` or the unique current Goal (never falls back to PAUSED or >1 ambiguous goals)."""
    if goal_id and str(goal_id).strip():
        return str(goal_id).strip()
    cur_gid, cur_err = resolve_single_current_goal(coord)
    if cur_gid and cur_err is None:
        return cur_gid
    return ""


def read_lock_view(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], bool]:
    """Return `(lock_dict, is_unified)` across legacy `.agents/lock.json` and unified `.agents/coordination.json`."""
    root = Path(repo_root)
    if not is_unified_state(root):
        lock_path = root / LEGACY_LOCK_REL
        if not lock_path.is_file():
            return {}, False
        try:
            data = json.loads(lock_path.read_text(encoding="utf-8"))
            return (data if isinstance(data, dict) else {}), False
        except (OSError, ValueError):
            return {}, False

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = ensure_coord_defaults(load_coordination(root))
    gid = resolve_default_goal_id(coord, goal_id=goal_id)
    token = int(coord.get("fencing_token", 0) or 0)
    max_conc = int(coord.get("max_concurrency", 1) or 1)
    active_goals = coord.get("active_goals") or {}
    goal_entry = active_goals.get(gid) if isinstance(active_goals, dict) and gid else None
    goal_status = str(goal_entry.get("status", "ACTIVE")).strip().upper() if isinstance(goal_entry, dict) else "HALTED"

    leases = coord.get("leases") or {}
    active_leases: list[tuple[str, dict[str, Any]]] = []
    expired_active_leases: list[tuple[str, dict[str, Any]]] = []
    for unit_key in sorted(leases):
        lease = leases.get(unit_key)
        if not isinstance(lease, dict):
            continue
        l_state = lease_state(lease)
        if l_state not in {"ACTIVE", "LOCKED", "RELEASING"}:
            continue
        if is_lease_expired(lease, now_utc):
            expired_active_leases.append((unit_key, lease))
        else:
            active_leases.append((unit_key, lease))

    base_view: dict[str, Any] = {
        "schema_version": 2,
        "status": "unlocked",
        "owner": "",
        "task_id": "",
        "goal_id": gid,
        "fencing_token": token,
        "acquired_at": "",
        "heartbeat_at": "",
        "expire_at": "",
        "base_sha": "",
        "max_concurrency": max_conc,
        "active_lease_count": len(active_leases),
        "plan_revision": int(coord.get("plan_revision", 1) or 1),
    }

    if goal_status == "COMPLETED":
        base_view["status"] = "completed"
        return base_view, True
    if goal_status == "HALTED" and not active_leases:
        base_view["status"] = "halted"
        return base_view, True

    chosen: tuple[str, dict[str, Any]] | None = None
    if active_leases:
        for item in active_leases:
            uk, lobj = item
            if gid and (str(lobj.get("goal_id") or "") == gid or uk.startswith(f"{gid}/")):
                chosen = item
                break
        if chosen is None:
            chosen = active_leases[0]
        uk, lobj = chosen
        tid = str(lobj.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)).strip()
        l_st = "releasing" if lease_state(lobj) == "RELEASING" else "locked"
        base_view.update({
            "status": l_st,
            "owner": str(lobj.get("owner") or "").strip(),
            "task_id": tid,
            "acquired_at": str(lobj.get("acquired_at") or "").strip(),
            "heartbeat_at": str(lobj.get("heartbeat_at") or "").strip(),
            "expire_at": lease_expires_at(lobj),
            "base_sha": str(lobj.get("base_sha") or "").strip(),
            "lease_epoch": int(lobj.get("lease_epoch", token) or token),
        })
        return base_view, True

    if expired_active_leases:
        uk, lobj = expired_active_leases[0]
        tid = str(lobj.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)).strip()
        l_st = "releasing" if lease_state(lobj) == "RELEASING" else "locked"
        base_view.update({
            "status": l_st,
            "owner": str(lobj.get("owner") or "").strip(),
            "task_id": tid,
            "acquired_at": str(lobj.get("acquired_at") or "").strip(),
            "heartbeat_at": str(lobj.get("heartbeat_at") or "").strip(),
            "expire_at": lease_expires_at(lobj),
            "base_sha": str(lobj.get("base_sha") or "").strip(),
            "lease_epoch": int(lobj.get("lease_epoch", token) or token),
        })
        return base_view, True

    return base_view, True


def write_unified_lock(
    repo_root: Path,
    *,
    status: str,
    owner: str = "",
    task_id: str = "",
    goal_id: str = "",
    fencing_token: int | None = None,
    base_sha: str = "",
    acquired_at: str = "",
    heartbeat_at: str = "",
    expire_at: str = "",
) -> dict[str, Any]:
    """Update `.agents/coordination.json` for `lock`/`unlock` transitions without ever creating `.agents/lock.json`."""
    root = Path(repo_root)
    coord = ensure_coord_defaults(load_coordination(root))
    gid = resolve_default_goal_id(coord, goal_id=goal_id)
    cur_token = int(coord.get("fencing_token", 0) or 0)
    new_token = max(cur_token, int(fencing_token)) if fencing_token is not None else cur_token
    coord["fencing_token"] = new_token

    norm_status = str(status or "unlocked").strip().lower()
    leases = coord["leases"]
    resources = coord["resources"]

    def _release_lease_resources(lobj: dict[str, Any]) -> None:
        for res in lobj.get("resources") or []:
            r_key = str(res).strip()
            if r_key and r_key in resources:
                del resources[r_key]

    if norm_status in {"locked", "releasing"} and task_id:
        if gid and gid not in coord["active_goals"]:
            coord["active_goals"][gid] = {
                "status": "ACTIVE",
                "umbrella_ref": None,
                "goal_dir": f"{GOALS_DIR_REL}/{gid}",
            }
        unit_key = f"{gid}/{task_id}" if gid else task_id
        if int(coord.get("max_concurrency", 1) or 1) == 1:
            for uk in list(leases.keys()):
                if uk != unit_key and lease_state(leases[uk]) in {"ACTIVE", "LOCKED", "RELEASING"}:
                    _release_lease_resources(leases[uk])
                    del leases[uk]
        _claimed_rev = 1
        _gmeta = coord["active_goals"].get(gid) if gid else None
        if isinstance(_gmeta, dict):
            try:
                _claimed_rev = max(1, int(_gmeta.get("goal_revision", 1) or 1))
            except (ValueError, TypeError):
                _claimed_rev = 1
        if gid:
            from . import intent_control as _ic_lock

            _claimed_rev = max(_claimed_rev, _ic_lock.get_current_goal_revision(root, gid))
        leases[unit_key] = {
            "goal_id": gid,
            "task_id": task_id,
            "owner": owner,
            "lease_epoch": new_token,
            "state": "RELEASING" if norm_status == "releasing" else "ACTIVE",
            "base_sha": base_sha,
            "plan_revision": int(coord.get("plan_revision", 1) or 1),
            "claimed_goal_revision": _claimed_rev,
            "resources": [],
            "acquired_at": acquired_at,
            "heartbeat_at": heartbeat_at,
            "expires_at": expire_at,
        }
    elif norm_status == "unlocked":
        if task_id:
            unit_key = f"{gid}/{task_id}" if gid else task_id
            if unit_key in leases:
                _release_lease_resources(leases[unit_key])
                del leases[unit_key]
        else:
            for uk in list(leases.keys()):
                lobj = leases[uk]
                if not isinstance(lobj, dict):
                    continue
                if lease_state(lobj) in {"ACTIVE", "LOCKED", "RELEASING"}:
                    if not gid or str(lobj.get("goal_id") or "") == gid or uk.startswith(f"{gid}/"):
                        _release_lease_resources(lobj)
                        del leases[uk]
    elif norm_status in {"completed", "halted"}:
        if gid and gid in coord["active_goals"]:
            coord["active_goals"][gid]["status"] = norm_status.upper()
        for uk in list(leases.keys()):
            lobj = leases[uk]
            if isinstance(lobj, dict) and (not gid or str(lobj.get("goal_id") or "") == gid or uk.startswith(f"{gid}/")):
                _release_lease_resources(lobj)
                del leases[uk]

    save_coordination(root, coord)
    return coord


def load_lock_state(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], bool]:
    """Alias for `read_lock_view` providing symmetrical load/save naming."""
    return read_lock_view(repo_root, goal_id=goal_id, now=now)


def save_lock_state(
    repo_root: Path,
    lock_payload: dict[str, Any],
    *,
    goal_id: str | None = None,
) -> None:
    """Persist a lock-state update to unified `.agents/coordination.json` or legacy `.agents/lock.json`."""
    root = Path(repo_root)
    if is_unified_state(root):
        write_unified_lock(
            root,
            status=str(lock_payload.get("status", "unlocked")),
            owner=str(lock_payload.get("owner") or ""),
            task_id=str(lock_payload.get("task_id") or ""),
            goal_id=goal_id or str(lock_payload.get("goal_id") or ""),
            fencing_token=int(lock_payload.get("fencing_token", 0) or 0),
            base_sha=str(lock_payload.get("base_sha") or ""),
            acquired_at=str(lock_payload.get("acquired_at") or ""),
            heartbeat_at=str(lock_payload.get("heartbeat_at") or ""),
            expire_at=str(lock_payload.get("expire_at") or ""),
        )
        return
    lock_path = root / LEGACY_LOCK_REL
    atomic_write_json(lock_path, lock_payload)


# Backwards-compatible aliases matching coordination.py naming
resolve_active_goal_dir = resolve_goal_dir
resolve_active_goal_rel = resolve_goal_rel
