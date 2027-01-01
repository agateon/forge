"""Complete W531 verification input-binding reuse and validation gates (V6B2-C3)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._runtime_bridge import load_forge_lib


def _binding_module():
    return load_forge_lib("verify_binding")


def compute_verification_binding(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    verify_cmd: str,
    task_obj: dict[str, Any] | None,
    env_fingerprint: str = "",
    ref: str = "",
) -> dict[str, Any]:
    """Compute verify_cmd, input/scope digests, candidate binding, and non-stale claimed_goal_revision."""
    return _binding_module().compute_verification_binding(
        repo_root,
        goal_id=goal_id,
        task_id=task_id,
        verify_cmd=verify_cmd,
        task_obj=task_obj,
        env_fingerprint=env_fingerprint,
        ref=ref,
    )


def validate_receipt_binding(
    repo_root: Path,
    receipt: dict[str, Any],
    *,
    goal_id: str,
    task_id: str,
    task_obj: dict[str, Any] | None,
    verify_cmd: str,
    env_fingerprint: str = "",
    candidate_ref: str = "",
    ref: str = "",
    check_digest: bool = True,
    allow_descendant_candidate: bool = False,
) -> list[str]:
    return _binding_module().validate_receipt_binding(
        repo_root,
        receipt,
        goal_id=goal_id,
        task_id=task_id,
        task_obj=task_obj,
        verify_cmd=verify_cmd,
        env_fingerprint=env_fingerprint,
        candidate_ref=candidate_ref,
        ref=ref,
        check_digest=check_digest,
        allow_descendant_candidate=allow_descendant_candidate,
    )


def reuse_binding_errors(
    repo_root: Path,
    prev_receipt: dict[str, Any],
    *,
    goal_id: str,
    task_id: str,
    task_obj: dict[str, Any] | None,
    verify_cmd: str,
    env_fingerprint: str = "",
) -> list[str]:
    """Return why a prior receipt cannot be reused (empty means complete W531 input binding matched)."""
    return _binding_module().reuse_binding_errors(
        repo_root,
        prev_receipt,
        goal_id=goal_id,
        task_id=task_id,
        task_obj=task_obj,
        verify_cmd=verify_cmd,
        env_fingerprint=env_fingerprint,
    )


__all__ = [
    "compute_verification_binding",
    "reuse_binding_errors",
    "validate_receipt_binding",
]
