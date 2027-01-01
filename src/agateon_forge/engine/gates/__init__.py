"""Engine layer: governance gate rule registry, causal epoch validation, and review packets.

May import ``domain``, ``store``, ``gitops``, and ``runners`` only.
"""

from __future__ import annotations

from . import epoch, migration, review_packet, verification
from .registry import (
    GateContext,
    GateRule,
    list_gates,
    register_builtin_gates,
    register_gate,
    resolve_gate,
    run_gates,
)

__all__ = [
    "GateContext",
    "GateRule",
    "epoch",
    "list_gates",
    "migration",
    "register_builtin_gates",
    "register_gate",
    "resolve_gate",
    "review_packet",
    "run_gates",
    "verification",
]
