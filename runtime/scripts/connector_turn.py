#!/usr/bin/env python3
"""Thin legacy entrypoint delegating to ``forge_lib.connector_turn_impl``."""

from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import proto  # noqa: E402
from forge_lib import connector_turn_impl as _impl  # noqa: E402

_impl.proto = proto
globals().update({k: v for k, v in vars(_impl).items() if not k.startswith("__")})

if __name__ == "__main__":
    raise SystemExit(_impl.main())
