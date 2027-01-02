"""GitOps sync facade delegating to the canonical shared implementation.

The implementation lives in ``src/agateon_forge/engine/forge_lib/gitops_sync.py``
and is deterministically mirrored into ``runtime/scripts/forge_lib/`` so both the
packaged CLI and the standalone bundled loop execute identical fast-forward, CAS
push, branch-resolution, and asset-mirroring semantics. The import is performed
dynamically because this gitops-layer facade re-exports an engine-layer module
without introducing a static upward layer dependency.
"""

from __future__ import annotations

import importlib


def _load_sync_module():
    return importlib.import_module("agateon_forge.engine.forge_lib.gitops_sync")


_module = _load_sync_module()

GitSyncError = _module.GitSyncError
current_branch = _module.current_branch
fetch_branch = _module.fetch_branch
has_origin = _module.has_origin
head_sha = _module.head_sha
is_ancestor = _module.is_ancestor
mirror_runtime_assets = _module.mirror_runtime_assets
push_cas = _module.push_cas
resolve_integration_branch = _module.resolve_integration_branch
run_git = _module.run_git
sync_integration_branch = _module.sync_integration_branch

__all__ = [
    "GitSyncError",
    "current_branch",
    "fetch_branch",
    "has_origin",
    "head_sha",
    "is_ancestor",
    "mirror_runtime_assets",
    "push_cas",
    "resolve_integration_branch",
    "run_git",
    "sync_integration_branch",
]
