"""GitOps layer: repository-managed files, CI workflow refs, and mode detection.

May import ``domain`` and ``store`` only.
"""

from __future__ import annotations

from .attributes import ensure_agents_gitattributes
from .repository import detect_repo_mode
from .workflows import update_ci_workflow_refs

__all__ = [
    "detect_repo_mode",
    "ensure_agents_gitattributes",
    "update_ci_workflow_refs",
]
