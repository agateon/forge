"""Canonical package loading helpers for engine gate rules (bundled W531 input-binding reuse).

Gate rules resolve their shared forge_lib implementations from the maintainable
``agateon_forge.engine.forge_lib`` package so the runtime copies remain generated
artifacts rather than a second source authority.
"""

from __future__ import annotations

import importlib


def load_forge_lib(name: str):
    return importlib.import_module(f"agateon_forge.engine.forge_lib.{name}")
