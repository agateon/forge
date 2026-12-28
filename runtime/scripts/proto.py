#!/usr/bin/env python3
"""AutoDev Protocol — Deterministic Finite-State Machine & Guardrail CLI.

Thin CLI entrypoint & backward-compatible facade re-exporting all public
symbols from the modular forge_lib/*_ops.py submodules (Goal V513-C1).
100% project-agnostic, Python 3.11+ stdlib-only (zero third-party dependencies).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from forge_lib import (  # noqa: E402
    auto_exec,
    branch_ops,
    check_ops,
    cli_router,
    config_policy,
    coordination,
    delivery_ops,
    dispatch_ops,
    driver_ops,
    fsm_ops,
    hosting,
    init_goal_ops,
    release_ops,
    research_evidence,
    state_store,
    writeback_ops,
)

_SUBMODULES = (
    fsm_ops,
    check_ops,
    release_ops,
    init_goal_ops,
    dispatch_ops,
    writeback_ops,
    driver_ops,
    delivery_ops,
    cli_router,
)

import functools
import importlib.util as _importlib_util

class _FacadeProxy:
    def __init__(self, ns: dict[str, Any]) -> None:
        self._ns = ns
    def __getattr__(self, name: str) -> Any:
        return self._ns[name]

_SELF = sys.modules.get(__name__) or _FacadeProxy(globals())
for _mod in _SUBMODULES:
    _mod.bind_facade(_SELF)


def _make_bound_wrapper(fn: Any, facade: Any) -> Any:
    @functools.wraps(fn)
    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        prev = _SUBMODULES[0]._PROTO
        if prev is facade:
            return fn(*args, **kwargs)
        for _m in _SUBMODULES:
            _m.bind_facade(facade)
        try:
            return fn(*args, **kwargs)
        finally:
            for _m in _SUBMODULES:
                _m.bind_facade(prev)

    return _wrapped


_SKIP_EXPORTS = frozenset({
    "__name__", "__doc__", "__package__", "__loader__", "__spec__",
    "__file__", "__cached__", "_PROTO", "bind_facade", "_f",
    "_load_sibling", "_importlib_util", "_Path",
})

# Re-export all public and internal symbols from each domain submodule.
for _mod in _SUBMODULES:
    _mod_name = getattr(_mod, "__name__", "")
    for _k, _v in vars(_mod).items():
        if _k in _SKIP_EXPORTS:
            continue
        if (
            callable(_v)
            and not isinstance(_v, type)
            and getattr(_v, "__module__", "") == _mod_name
        ):
            globals().setdefault(_k, _make_bound_wrapper(_v, _SELF))
        else:
            globals().setdefault(_k, _v)

if __name__ == "__main__":
    raise SystemExit(main())
