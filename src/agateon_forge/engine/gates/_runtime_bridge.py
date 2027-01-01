"""Runtime module loading helpers for engine gate rules (bundled W531 input-binding reuse)."""

from __future__ import annotations

import importlib
import sys

from agateon_forge.store.runtime_bundle import get_scripts_dir


def load_forge_lib(name: str):
    scripts_dir = get_scripts_dir()
    scripts_str = str(scripts_dir)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    return importlib.import_module(f"forge_lib.{name}")
