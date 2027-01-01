"""Runners layer: bundled legacy execution bridge and explicit executor registry.

May import ``domain``, ``store``, and ``gitops`` only.
"""

from __future__ import annotations

from . import bridge, registry, version_guard
from .builtin import register_builtin_runners
from .registry import ExecutorSpec, list_executors, register_executor, resolve_executor

register_builtin_runners()

__all__ = [
    "ExecutorSpec",
    "bridge",
    "list_executors",
    "register_builtin_runners",
    "register_executor",
    "registry",
    "resolve_executor",
    "version_guard",
]
