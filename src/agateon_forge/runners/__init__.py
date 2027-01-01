"""Runners layer: bundled legacy execution bridge and explicit executor registry.

May import ``domain``, ``store``, and ``gitops`` only.
"""

from __future__ import annotations

from . import bridge, heartbeat, registry, version_guard
from .builtin import register_builtin_runners
from .heartbeat import HEARTBEAT_INTERVAL_SECONDS, HeartbeatEvent, StageHeartbeatHook
from .registry import (
    ExecutorPlugin,
    ExecutorSpec,
    checkpoint_active_stage,
    invoke_executor,
    list_executors,
    register_executor,
    register_plugin,
    resolve_executor,
)

register_builtin_runners()

__all__ = [
    "ExecutorPlugin",
    "ExecutorSpec",
    "HEARTBEAT_INTERVAL_SECONDS",
    "HeartbeatEvent",
    "StageHeartbeatHook",
    "bridge",
    "checkpoint_active_stage",
    "heartbeat",
    "invoke_executor",
    "list_executors",
    "register_builtin_runners",
    "register_executor",
    "register_plugin",
    "registry",
    "resolve_executor",
    "version_guard",
]
