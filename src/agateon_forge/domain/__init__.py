"""Domain layer: pure constants, value rules, and path/version primitives.

This is the bottom of the six-layer dependency graph and imports no other
``agateon_forge`` layer.
"""

from __future__ import annotations

from .entrypoints import (
    AGENTS_GITATTRIBUTES_CONTENT,
    DEFAULT_HOST_ENTRYPOINT_MD,
    DEFAULT_PLAYBOOK_MD,
    DEFAULT_THIN_HOST_ENTRYPOINT_MD,
    FORGE_POINTER_BEGIN,
    FORGE_POINTER_END,
    HOST_ENTRYPOINT_PATHS,
    MANAGED_EXTRA_FILES,
    PROTOCOL_TOPICS,
    PRUNABLE_MANAGED_DIRS,
    build_pointer_block,
    merge_forge_pointer_block,
    safe_relative_path,
)
from .paths import (
    extract_leading_repo_root,
    extract_repo_root_from_argv,
    has_repo_root_flag,
)
from .version import VERSION, __version__, resolve_version

__all__ = [
    "AGENTS_GITATTRIBUTES_CONTENT",
    "DEFAULT_HOST_ENTRYPOINT_MD",
    "DEFAULT_PLAYBOOK_MD",
    "DEFAULT_THIN_HOST_ENTRYPOINT_MD",
    "FORGE_POINTER_BEGIN",
    "FORGE_POINTER_END",
    "HOST_ENTRYPOINT_PATHS",
    "MANAGED_EXTRA_FILES",
    "PROTOCOL_TOPICS",
    "PRUNABLE_MANAGED_DIRS",
    "VERSION",
    "__version__",
    "build_pointer_block",
    "extract_leading_repo_root",
    "extract_repo_root_from_argv",
    "has_repo_root_flag",
    "merge_forge_pointer_block",
    "resolve_version",
    "safe_relative_path",
]
