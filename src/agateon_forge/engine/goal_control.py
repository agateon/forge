"""Goal control operations delegated to the canonical ``agateon_forge.engine.forge_lib.user_control`` module."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agateon_forge.runners.bridge import load_user_control_module
from agateon_forge.store.runtime_bundle import get_scripts_dir


def run_user_goal(
    repo_root: Path,
    *,
    prompt: str,
    input_file: str,
    goal_id: str,
    harness: str,
    detach: bool,
    sensitive: bool,
    dry_run: bool,
    max_rounds: int | None,
) -> dict[str, Any]:
    uc = load_user_control_module()
    return uc.run_user_goal(
        repo_root,
        prompt=prompt,
        input_file=input_file,
        goal_id=goal_id,
        harness=harness,
        detach=detach,
        sensitive=sensitive,
        dry_run=dry_run,
        max_rounds=max_rounds,
        loop_script=get_scripts_dir() / "forge-loop.py",
    )


def get_user_status(repo_root: Path, *, goal_id: str | None = None) -> dict[str, Any]:
    uc = load_user_control_module()
    return uc.get_user_status(repo_root, goal_id=goal_id)


def pause_or_stop_goal(
    repo_root: Path,
    *,
    mode: str,
    goal_id: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    uc = load_user_control_module()
    return uc.pause_or_stop_goal(repo_root, mode=mode, goal_id=goal_id, reason=reason)


def resume_goal(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    run_now: bool = False,
    detach: bool = False,
    harness: str = "",
) -> dict[str, Any]:
    uc = load_user_control_module()
    return uc.resume_goal(
        repo_root,
        goal_id=goal_id,
        run_now=run_now,
        detach=detach,
        harness=harness,
    )


def revise_user_goal(
    repo_root: Path,
    *,
    correction: str,
    goal_id: str | None = None,
    affected_tasks: list[str] | None = None,
    invalidate_evidence: list[str] | None = None,
    authorization_change: str = "",
) -> dict[str, Any]:
    uc = load_user_control_module()
    return uc.revise_user_goal(
        repo_root,
        correction=correction,
        goal_id=goal_id,
        affected_tasks=affected_tasks or [],
        invalidate_evidence=invalidate_evidence or [],
        authorization_change=authorization_change,
    )
