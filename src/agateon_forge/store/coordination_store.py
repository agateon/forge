"""Authoritative project state discovery helpers and initial state creation."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def default_coordination_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "max_concurrency": 1,
        "fencing_token": 0,
        "plan_revision": 1,
        "plan_revisions": [],
        "active_goals": {},
        "leases": {},
        "resources": {},
        "artifacts": {},
        "frozen_units": {},
        "committed_tx_ids": [],
        "committed_tx_meta": {},
        "integration_queue": [],
        "conflict_history": [],
        "umbrellas": {},
        "goal_commits": {},
    }


def init_coordination_if_absent(target_dir: Path) -> bool:
    """Initialize unified empty coordination state only when absent and not a legacy v0.4 host."""
    coord_path = target_dir / ".agents" / "coordination.json"
    is_legacy = (target_dir / ".agents" / "lock.json").exists() or (target_dir / ".agents" / "current").exists()
    if coord_path.exists() or is_legacy:
        return False
    coord_payload = default_coordination_payload()
    coord_path.parent.mkdir(parents=True, exist_ok=True)
    coord_path.write_bytes((json.dumps(coord_payload, indent=2) + "\n").encode("utf-8"))
    goals_gitkeep = target_dir / ".agents" / "goals" / ".gitkeep"
    if not goals_gitkeep.exists():
        goals_gitkeep.parent.mkdir(parents=True, exist_ok=True)
        goals_gitkeep.write_bytes(b"")
    return True


def find_active_goals_for_migration(target_dir: Path) -> list[str]:
    """Return active/in-progress Goal IDs that must be completed or archived before `--to-thin`."""
    active: list[str] = []
    coord_path = target_dir / ".agents" / "coordination.json"
    if coord_path.is_file():
        try:
            coord = json.loads(coord_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            coord = {}
        active_goals = coord.get("active_goals") if isinstance(coord, dict) else None
        if isinstance(active_goals, dict):
            for gid, meta in active_goals.items():
                status = str(meta.get("status", "")).strip().upper() if isinstance(meta, dict) else ""
                if status not in {"ARCHIVED", "COMPLETED"}:
                    active.append(str(gid))

    # Legacy v0.4.x layout (.agents/current/TASKS.yaml or active .agents/lock.json)
    legacy_tasks = target_dir / ".agents" / "current" / "TASKS.yaml"
    legacy_lock = target_dir / ".agents" / "lock.json"
    legacy_active = False
    if legacy_tasks.is_file():
        try:
            raw_tasks = legacy_tasks.read_text(encoding="utf-8", errors="replace")
            if re.search(r"^\s*status:\s*(TODO|IN_PROGRESS|IN_REVIEW|BLOCKED)\b", raw_tasks, re.MULTILINE):
                legacy_active = True
        except OSError:
            pass
    if not legacy_active and legacy_lock.is_file():
        try:
            lock_data = json.loads(legacy_lock.read_text(encoding="utf-8"))
            lock_status = str(lock_data.get("status", "")).strip().lower() if isinstance(lock_data, dict) else ""
            if lock_status not in {"", "halted", "completed"}:
                legacy_active = True
        except (OSError, json.JSONDecodeError):
            pass
    if legacy_active:
        active.append("legacy:.agents/current")
    return active
