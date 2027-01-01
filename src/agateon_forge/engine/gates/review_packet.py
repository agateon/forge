"""Targeted review packet wrappers (canonical runtime gates_ops implementation)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._runtime_bridge import load_forge_lib


def _ops():
    return load_forge_lib("gates_ops")


def path_in_write_scope(path: str, write_scope: list[str]) -> bool:
    return _ops().path_in_write_scope(path, write_scope)


def build_review_packet(
    repo_root: Path,
    *,
    task_id: str,
    goal_id: str | None = None,
    base_ref: str = "auto",
    head_ref: str = "HEAD",
) -> dict[str, Any]:
    return _ops().build_review_packet(
        repo_root,
        task_id=task_id,
        goal_id=goal_id,
        base_ref=base_ref,
        head_ref=head_ref,
    )


__all__ = ["build_review_packet", "path_in_write_scope"]
