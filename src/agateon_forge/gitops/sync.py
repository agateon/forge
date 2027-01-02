"""GitOps sync facade over the generated shared runtime implementation.

The maintainable implementation lives in
``src/agateon_forge/engine/forge_lib/gitops_sync.py`` and is deterministically
generated into ``runtime/scripts/forge_lib/`` by ``scripts/sync_controller.py``.
This lower gitops-layer facade consumes that byte-identical runtime artifact so
it never imports the higher engine layer while preserving identical
fast-forward, CAS push, branch-resolution, and asset-mirroring semantics.
"""

from __future__ import annotations

import importlib
import sys

from agateon_forge.store.runtime_bundle import get_scripts_dir


def _load_sync_module():
    scripts_dir = get_scripts_dir()
    scripts_str = str(scripts_dir)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    return importlib.import_module("forge_lib.gitops_sync")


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
