"""Lightweight explicit executor registry (no plugin discovery or hidden globals)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

ExecutorHandler = Callable[[list[str], str | None], int]


@dataclass(frozen=True)
class ExecutorSpec:
    name: str
    handler: ExecutorHandler
    description: str = ""
    source: str = "builtin"


_EXECUTORS: dict[str, ExecutorSpec] = {}


def register_executor(
    name: str,
    handler: ExecutorHandler,
    *,
    description: str = "",
    source: str = "builtin",
    replace: bool = False,
) -> ExecutorSpec:
    """Explicitly register an executor handler under ``name``."""
    if not name:
        raise ValueError("Executor name must be non-empty")
    if name in _EXECUTORS and not replace:
        return _EXECUTORS[name]
    spec = ExecutorSpec(name=name, handler=handler, description=description, source=source)
    _EXECUTORS[name] = spec
    return spec


def resolve_executor(name: str) -> ExecutorSpec | None:
    return _EXECUTORS.get(name)


def list_executors() -> tuple[ExecutorSpec, ...]:
    return tuple(_EXECUTORS[key] for key in sorted(_EXECUTORS))
