"""Lightweight explicit executor plugin registry (no discovery or hidden globals)."""

from __future__ import annotations

import contextvars
from dataclasses import dataclass
from typing import Callable

from .heartbeat import HEARTBEAT_INTERVAL_SECONDS, StageHeartbeatHook

ExecutorHandler = Callable[[list[str], str | None], int]

_ACTIVE_HEARTBEAT: contextvars.ContextVar[StageHeartbeatHook | None] = contextvars.ContextVar(
    "forge_active_executor_heartbeat", default=None
)


@dataclass(frozen=True)
class ExecutorSpec:
    name: str
    handler: ExecutorHandler
    description: str = ""
    source: str = "builtin"
    heartbeat_hook: StageHeartbeatHook | None = None


@dataclass(frozen=True)
class ExecutorPlugin:
    """Explicit lightweight executor plugin descriptor."""

    name: str
    handler: ExecutorHandler
    description: str = ""
    stage: str = "invoke"
    heartbeat_interval_seconds: float = HEARTBEAT_INTERVAL_SECONDS
    source: str = "plugin"


_EXECUTORS: dict[str, ExecutorSpec] = {}


def register_executor(
    name: str,
    handler: ExecutorHandler,
    *,
    description: str = "",
    source: str = "builtin",
    replace: bool = False,
    heartbeat_hook: StageHeartbeatHook | None = None,
) -> ExecutorSpec:
    """Explicitly register an executor handler under ``name``."""
    if not name:
        raise ValueError("Executor name must be non-empty")
    if name in _EXECUTORS and not replace:
        return _EXECUTORS[name]
    spec = ExecutorSpec(
        name=name,
        handler=handler,
        description=description,
        source=source,
        heartbeat_hook=heartbeat_hook,
    )
    _EXECUTORS[name] = spec
    return spec


def register_plugin(plugin: ExecutorPlugin, *, replace: bool = False) -> ExecutorSpec:
    """Register a lightweight explicit executor plugin (no entry-point scanning)."""
    if not isinstance(plugin, ExecutorPlugin):
        raise TypeError("register_plugin expects an ExecutorPlugin")
    hook = StageHeartbeatHook(interval_seconds=plugin.heartbeat_interval_seconds)
    return register_executor(
        plugin.name,
        plugin.handler,
        description=plugin.description,
        source=plugin.source,
        replace=replace,
        heartbeat_hook=hook,
    )


def resolve_executor(name: str) -> ExecutorSpec | None:
    return _EXECUTORS.get(name)


def list_executors() -> tuple[ExecutorSpec, ...]:
    return tuple(_EXECUTORS[key] for key in sorted(_EXECUTORS))


def active_stage_heartbeat() -> StageHeartbeatHook | None:
    return _ACTIVE_HEARTBEAT.get()


def checkpoint_active_stage(stage: str | None = None) -> bool:
    hook = _ACTIVE_HEARTBEAT.get()
    if hook is None:
        return False
    return hook.checkpoint(stage)


def invoke_executor(
    name: str,
    args: list[str],
    leading_root: str | None,
    *,
    stage: str | None = None,
    heartbeat_hook: StageHeartbeatHook | None = None,
) -> int:
    """Run a registered executor with its optional silent stage heartbeat hook."""
    spec = resolve_executor(name)
    if spec is None:
        raise RuntimeError(f"Executor not registered: {name}")
    hook = heartbeat_hook or spec.heartbeat_hook
    token: contextvars.Token[StageHeartbeatHook | None] | None = None
    if hook is not None:
        hook.start_stage(stage or name)
        token = _ACTIVE_HEARTBEAT.set(hook)
    try:
        return int(spec.handler(args, leading_root))
    finally:
        if token is not None:
            _ACTIVE_HEARTBEAT.reset(token)
        if hook is not None:
            hook.finish_stage()
