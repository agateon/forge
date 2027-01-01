"""Legal-source causal epoch validation wrappers (canonical runtime gates_ops implementation)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ._runtime_bridge import load_forge_lib


def _ops():
    return load_forge_lib("gates_ops")


def parse_progress_text(text: str) -> list[dict[str, Any]]:
    return _ops().parse_progress_text(text)


def collect_state_epoch_sources(repo_root: Path, ref: str = "HEAD") -> dict[str, Any]:
    return _ops().collect_state_epoch_sources(repo_root, ref=ref)


def state_epochs_at_commit(
    repo_root: Path,
    commit: str,
    cache: dict[str, set[int] | None] | None = None,
) -> set[int] | None:
    return _ops().state_epochs_at_commit(repo_root, commit, cache)


def validate_progress_entries(
    entries: list[dict[str, Any]],
    *,
    legal_source_epochs: set[int] | None = None,
    source_state_lookup: Callable[[str], set[int] | None] | None = None,
    report_from_index: int = 0,
) -> list[str]:
    return _ops().validate_progress_entries(
        entries,
        legal_source_epochs=legal_source_epochs,
        source_state_lookup=source_state_lookup,
        report_from_index=report_from_index,
    )


def validate_progress_causality(
    repo_root: Path,
    entries: list[dict[str, Any]],
    *,
    ref: str = "HEAD",
    report_from_index: int = 0,
    goal_id: str = "",
) -> list[str]:
    return _ops().validate_progress_causality(
        repo_root,
        entries,
        ref=ref,
        report_from_index=report_from_index,
        goal_id=goal_id,
    )


__all__ = [
    "BOOTSTRAP_LEGAL_SOURCES",
    "collect_state_epoch_sources",
    "parse_progress_text",
    "state_epochs_at_commit",
    "validate_progress_causality",
    "validate_progress_entries",
]

BOOTSTRAP_LEGAL_SOURCES = frozenset({"init-goal", "activate-goal"})
