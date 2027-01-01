"""Atomic authoritative coordination ledger and idempotent bootstrap.

This module owns durable persistence for ``.agents/coordination.json``. It
never creates legacy ``.agents/lock.json`` state, never overwrites corrupt or
existing authoritative state, and refuses dual-state creation. Authoritative
settlement orchestration remains exclusively the existing ``driver-settle``
path; this ledger provides the crash-safe storage and bootstrap primitives.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agateon_forge.store.atomic import (
    AtomicWriteError,
    LedgerLockTimeout,
    atomic_write_bytes,
    atomic_write_json,
    file_lock,
)

COORDINATION_REL = ".agents/coordination.json"
GOALS_DIR_REL = ".agents/goals"
LEGACY_LOCK_REL = ".agents/lock.json"
LEGACY_CURRENT_REL = ".agents/current"
LOCK_REL = ".agents/.coordination.lock"


class LedgerError(RuntimeError):
    """Base failure for authoritative ledger operations."""

    error_code = "LEDGER_ERROR"


class LedgerCorruptionError(LedgerError):
    """Raised when an existing coordination ledger is unreadable or malformed."""

    error_code = "COORDINATION_CORRUPT"


class LedgerMissingError(LedgerError):
    """Raised when an operation requires an already-bootstrapped ledger."""

    error_code = "LEDGER_NOT_BOOTSTRAPPED"


def _is_non_negative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


_REQUIRED_COORDINATION_KEYS = (
    "schema_version",
    "max_concurrency",
    "fencing_token",
    "plan_revision",
    "plan_revisions",
    "active_goals",
    "leases",
    "resources",
    "artifacts",
    "frozen_units",
    "committed_tx_ids",
    "committed_tx_meta",
    "integration_queue",
    "conflict_history",
    "umbrellas",
    "goal_commits",
)


def _validate_coordination_payload(data: dict[str, Any]) -> None:
    missing = [key for key in _REQUIRED_COORDINATION_KEYS if key not in data]
    if missing:
        raise LedgerCorruptionError(
            f"COORDINATION_CORRUPT: missing required coordination fields: {', '.join(missing)}."
        )
    schema_version = data.get("schema_version")
    if (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version < 1
    ):
        raise LedgerCorruptionError(
            f"COORDINATION_CORRUPT: schema_version must be a positive integer, got {schema_version!r}."
        )
    if not _is_non_negative_int(data.get("fencing_token")):
        raise LedgerCorruptionError(
            f"COORDINATION_CORRUPT: fencing_token must be a non-negative integer, got {data.get('fencing_token')!r}."
        )
    for key in ("max_concurrency", "plan_revision"):
        if (
            isinstance(data[key], bool)
            or not isinstance(data[key], int)
            or data[key] < 1
        ):
            raise LedgerCorruptionError(
                f"COORDINATION_CORRUPT: {key} must be a positive integer, got {data[key]!r}."
            )
    object_keys = (
        "active_goals",
        "leases",
        "resources",
        "artifacts",
        "frozen_units",
        "committed_tx_meta",
        "umbrellas",
        "goal_commits",
    )
    for key in object_keys:
        if not isinstance(data[key], dict):
            raise LedgerCorruptionError(
                f"COORDINATION_CORRUPT: {key} must be a JSON object, got {type(data[key]).__name__}."
            )
    list_keys = ("plan_revisions", "committed_tx_ids", "integration_queue", "conflict_history")
    for key in list_keys:
        if not isinstance(data[key], list):
            raise LedgerCorruptionError(
                f"COORDINATION_CORRUPT: {key} must be a JSON array, got {type(data[key]).__name__}."
            )
    for idx, item in enumerate(data["plan_revisions"]):
        if not isinstance(item, dict):
            raise LedgerCorruptionError(
                f"COORDINATION_CORRUPT: plan_revisions[{idx}] must be a JSON object."
            )
    for key in ("active_goals", "leases"):
        container = data.get(key)
        if isinstance(container, dict):
            for name, meta in container.items():
                if not isinstance(meta, dict):
                    raise LedgerCorruptionError(
                        f"COORDINATION_CORRUPT: {key}[{name!r}] must be a JSON object."
                    )
    goal_commits = data.get("goal_commits")
    if isinstance(goal_commits, dict):
        for gid, commits in goal_commits.items():
            if not isinstance(commits, list):
                raise LedgerCorruptionError(
                    f"COORDINATION_CORRUPT: goal_commits[{gid!r}] must be a JSON array."
                )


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


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class AtomicLedger:
    """Crash-safe coordination ledger rooted at a repository checkout."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.coordination_path = self.repo_root / COORDINATION_REL
        self.goals_dir = self.repo_root / GOALS_DIR_REL
        self.legacy_lock_path = self.repo_root / LEGACY_LOCK_REL
        self.legacy_current_path = self.repo_root / LEGACY_CURRENT_REL
        self.lock_path = self.repo_root / LOCK_REL

    def exists(self) -> bool:
        return self.coordination_path.is_file()

    def has_legacy_state(self) -> bool:
        return self.legacy_lock_path.exists() or self.legacy_current_path.exists()

    def read_raw(self) -> bytes | None:
        if not self.coordination_path.is_file():
            return None
        return self.coordination_path.read_bytes()

    def load_strict(self) -> dict[str, Any]:
        raw = self.read_raw()
        if raw is None:
            raise LedgerMissingError(
                f"{COORDINATION_REL} is absent; run an idempotent bootstrap first."
            )
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LedgerCorruptionError(
                f"COORDINATION_CORRUPT: {COORDINATION_REL} is not valid JSON: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise LedgerCorruptionError(
                f"COORDINATION_CORRUPT: {COORDINATION_REL} must contain a JSON object."
            )
        _validate_coordination_payload(data)
        return data

    def snapshot_digest(self) -> str:
        raw = self.read_raw()
        return _sha256_bytes(raw) if raw is not None else ""

    def _write_coordination(self, payload: dict[str, Any]) -> Path:
        return atomic_write_json(self.coordination_path, payload, sort_keys=True)

    def bootstrap(
        self,
        *,
        lock_timeout_seconds: float = 10.0,
        stale_lock_seconds: float = 300.0,
    ) -> dict[str, Any]:
        """Create initial coordination state exactly once, preserving valid existing state."""
        with file_lock(
            self.lock_path,
            timeout_seconds=lock_timeout_seconds,
            stale_after_seconds=stale_lock_seconds,
        ):
            if self.coordination_path.exists():
                data = self.load_strict()
                raw = self.coordination_path.read_bytes()
                return self._bootstrap_receipt(
                    data,
                    created=False,
                    status="already_initialized",
                    digest=_sha256_bytes(raw),
                    legacy_preserved=False,
                )
            if self.has_legacy_state():
                return {
                    "ok": True,
                    "status": "legacy_preserved",
                    "created": False,
                    "idempotent_replay": False,
                    "legacy_preserved": True,
                    "coordination_path": COORDINATION_REL,
                    "goals_dir": GOALS_DIR_REL,
                    "schema_version": 1,
                    "fencing_token": 0,
                    "active_goals_count": 0,
                    "coordination_sha256": "",
                    "goals_gitkeep_created": False,
                }
            payload = default_coordination_payload()
            written = self._write_coordination(payload)
            gitkeep = self.goals_dir / ".gitkeep"
            gitkeep_created = False
            if not gitkeep.exists():
                atomic_write_bytes(gitkeep, b"")
                gitkeep_created = True
            digest = _sha256_bytes(written.read_bytes())
            return self._bootstrap_receipt(
                payload,
                created=True,
                status="initialized",
                digest=digest,
                legacy_preserved=False,
                goals_gitkeep_created=gitkeep_created,
            )

    def _bootstrap_receipt(
        self,
        data: dict[str, Any],
        *,
        created: bool,
        status: str,
        digest: str,
        legacy_preserved: bool,
        goals_gitkeep_created: bool = False,
    ) -> dict[str, Any]:
        active = data.get("active_goals")
        active_count = len(active) if isinstance(active, dict) else 0
        token_raw = data.get("fencing_token", 0)
        try:
            token = int(token_raw)
        except (TypeError, ValueError):
            raise LedgerCorruptionError(
                f"COORDINATION_CORRUPT: fencing_token must be an integer, got {token_raw!r}."
            )
        return {
            "ok": True,
            "status": status,
            "created": bool(created),
            "idempotent_replay": not bool(created),
            "legacy_preserved": bool(legacy_preserved),
            "coordination_path": COORDINATION_REL,
            "goals_dir": GOALS_DIR_REL,
            "schema_version": int(data.get("schema_version", 1) or 1),
            "fencing_token": token,
            "active_goals_count": active_count,
            "coordination_sha256": digest,
            "goals_gitkeep_created": bool(goals_gitkeep_created),
        }


__all__ = [
    "AtomicLedger",
    "AtomicWriteError",
    "COORDINATION_REL",
    "GOALS_DIR_REL",
    "LEDGER_LOCK_REL",
    "LedgerCorruptionError",
    "LedgerError",
    "LedgerLockTimeout",
    "LedgerMissingError",
    "default_coordination_payload",
]

LEDGER_LOCK_REL = LOCK_REL
