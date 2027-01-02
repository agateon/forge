#!/usr/bin/env python3
"""Thin legacy entrypoint delegating to ``forge_lib.forge_loop_impl``.

The implementation file is executed in this module's namespace so historical
``forge-loop.py`` imports, monkeypatches, and direct script execution remain
byte-for-byte behavior compatible.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import proto  # noqa: E402

_IMPL_PATH = _SCRIPT_DIR / "forge_lib" / "forge_loop_impl.py"
if not _IMPL_PATH.is_file():
    print(f"[forge:loop] ERROR: Missing implementation {_IMPL_PATH}", file=sys.stderr)
    raise SystemExit(2)
exec(compile(_IMPL_PATH.read_text(encoding="utf-8"), str(_IMPL_PATH), "exec"), globals())
