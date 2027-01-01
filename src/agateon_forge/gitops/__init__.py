"""GitOps layer: repository-managed files, CI workflow refs, and mode detection.

May import ``domain`` and ``store`` only.
"""

from __future__ import annotations

from .attributes import ensure_agents_gitattributes
from .repository import detect_repo_mode
from .sync import (
    GitSyncError,
    current_branch,
    fetch_branch,
    has_origin,
    head_sha,
    is_ancestor,
    mirror_runtime_assets,
    push_cas,
    resolve_integration_branch,
    run_git,
    sync_integration_branch,
)
from .workflows import update_ci_workflow_refs

__all__ = [
    "GitSyncError",
    "current_branch",
    "detect_repo_mode",
    "ensure_agents_gitattributes",
    "fetch_branch",
    "has_origin",
    "head_sha",
    "is_ancestor",
    "mirror_runtime_assets",
    "push_cas",
    "resolve_integration_branch",
    "run_git",
    "sync_integration_branch",
    "update_ci_workflow_refs",
]
