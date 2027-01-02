"""Internal modular runtime library for Agateon Forge `proto.py`.

Stdlib-only, zero third-party dependencies. Distributed alongside `proto.py`
via `runtime/manifest.json` under `.agents/scripts/forge_lib/`.
"""

from __future__ import annotations

from . import auto_exec, config_policy

__all__ = ["auto_exec", "config_policy"]
