#!/usr/bin/env python3
"""AutoDev Protocol — Deterministic Finite-State Machine & Guardrail CLI.

Thin CLI entrypoint & backward-compatible facade re-exporting all public
symbols from the modular forge_lib/*_ops.py submodules (Goal V513-C1).
100% project-agnostic, Python 3.11+ stdlib-only (zero third-party dependencies).
"""

from __future__ import annotations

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
    check_ops,
    cli_router,
    config_policy,
    coordination,
    delivery_ops,
    dispatch_ops,
    driver_ops,
    fsm_ops,
    gates_ops,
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
    gates_ops,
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

_BASE_MAIN = globals()["main"]


_PROTO_ERROR_KEYS = {
    "ok": "Boolean success indicator for every JSON response.",
    "error": "Human-readable error message for failed commands.",
    "error_code": "Stable machine-readable failure code.",
    "errors": "List of validation or settlement errors.",
    "hint": "Corrective hint, usually pointing at --schema.",
}


def _proto_command_name(argv: list[str]) -> str:
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--repo-root":
            i += 2
            continue
        if tok.startswith("--repo-root="):
            i += 1
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok
    return "proto"


def _normalize_proto_json(argv: list[str], output: str, rc: int) -> str:
    cmd_name = _proto_command_name(argv)
    stripped = output.strip()
    payload: dict[str, Any] | None = None
    prefix = ""
    if stripped:
        try:
            parsed = json.loads(stripped)
            payload = parsed if isinstance(parsed, dict) else {"result": parsed}
        except (ValueError, TypeError):
            for idx, char in enumerate(output):
                if char not in "{[":
                    continue
                if char == "{" and idx > 0 and output[idx - 1] not in "\n\r\t ":
                    continue
                try:
                    parsed = json.loads(output[idx:])
                except (ValueError, TypeError):
                    continue
                payload = parsed if isinstance(parsed, dict) else {"result": parsed}
                prefix = output[:idx]
                break
    if payload is None:
        payload = {"ok": rc == 0, "command": cmd_name, "output": output.rstrip("\n")}
        if rc != 0:
            message = output.strip() or f"{cmd_name} failed with exit code {rc}"
            payload.update(
                {
                    "error": message,
                    "error_code": "COMMAND_FAILED",
                    "errors": [message],
                    "hint": f"Run `proto.py {cmd_name} --schema` for valid options and error keys.",
                    "error_keys": dict(_PROTO_ERROR_KEYS),
                }
            )
    else:
        if "ok" not in payload:
            payload["ok"] = rc == 0
        if payload.get("ok") is False:
            if "error" not in payload:
                errs = payload.get("errors")
                reason = payload.get("reason") or payload.get("message")
                if isinstance(errs, list) and errs:
                    reason = str(errs[0])
                payload["error"] = str(reason or f"{cmd_name} failed")
            if "error_code" not in payload:
                payload["error_code"] = str(payload.get("code") or "COMMAND_FAILED")
            if "errors" not in payload:
                payload["errors"] = [payload["error"]]
            if "hint" not in payload:
                payload["hint"] = f"Run `proto.py {cmd_name} --schema` for valid options and error keys."
            if "error_keys" not in payload:
                payload["error_keys"] = dict(_PROTO_ERROR_KEYS)
    if prefix.strip():
        print(prefix.rstrip("\n"), file=sys.stderr)
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _proto_exception_json(argv: list[str], exc: Exception) -> str:
    cmd_name = _proto_command_name(argv)
    message = f"{type(exc).__name__}: {exc}"
    payload = {
        "ok": False,
        "command": cmd_name,
        "error": message,
        "error_code": "COMMAND_ERROR",
        "errors": [message],
        "hint": f"Run `proto.py {cmd_name} --schema` for valid options and error keys.",
        "error_keys": dict(_PROTO_ERROR_KEYS),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    json_mode = any(tok in ("--json", "--json-output") for tok in raw_argv)
    if not json_mode:
        return _BASE_MAIN(raw_argv)
    buf = io.StringIO()
    rc = 1
    caught: Exception | None = None
    try:
        with contextlib.redirect_stdout(buf):
            rc = _BASE_MAIN(raw_argv)
    except SystemExit as exc:
        code = exc.code
        rc = int(code) if isinstance(code, int) else (0 if code is None else 1)
    except Exception as exc:
        caught = exc
        rc = 1
    if caught is not None:
        sys.stdout.write(_proto_exception_json(raw_argv, caught))
        return rc
    output = buf.getvalue()
    sys.stdout.write(_normalize_proto_json(raw_argv, output, rc))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

