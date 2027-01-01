"""Compatibility entrypoint for the ``forge`` CLI.

The implementation now lives in the ``agateon_forge.cli`` package, with
``cli/composition.py`` providing centralized command assembly. This module is
kept as a thin shim so historical ``agateon_forge.cli`` imports and wheel
layouts remain valid.
"""

from __future__ import annotations

from agateon_forge.cli import (  # noqa: F401
    FORGE_POINTER_BEGIN,
    FORGE_POINTER_END,
    _DEFAULT_THIN_HOST_ENTRYPOINT_MD,
    _ensure_agents_gitattributes,
    get_runtime_dir,
    get_scripts_dir,
)
from agateon_forge.cli.composition import main

if __name__ == "__main__":
    raise SystemExit(main())
