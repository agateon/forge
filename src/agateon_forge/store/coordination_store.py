"""Authoritative project state discovery helpers and idempotent bootstrap."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from agateon_forge.store.ledger import AtomicLedger, default_coordination_payload


def init_coordination_if_absent(target_dir: Path) -> bool:
    """Idempotently bootstrap unified empty coordination state without dual state."""
    receipt = AtomicLedger(Path(target_dir)).bootstrap()
    return bool(receipt.get("created", False))


def find_active_goals_for_migration(target_dir: Path) -> list[str]:
    """Return active/in-progress Goal IDs that must be completed or archived before `--to-thin`."""
    active: list[str] = []
    coord_path = target_dir / ".agents" / "coordination.json"
    if coord_path.is_file():
        try:
            coord = json.loads(coord_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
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
        except (OSError, ValueError):
            pass
    if legacy_active:
        active.append("legacy:.agents/current")
    return active


__all__ = [
    "default_coordination_payload",
    "find_active_goals_for_migration",
    "init_coordination_if_absent",
]
