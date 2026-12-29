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

_BASE_MAIN = globals()["main"]


def _dispatch_verify_landed_delivery(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="proto.py verify-landed-delivery",
        description="Verify post-merge actual default-branch ancestry and neutrality for a landed Goal delivery.",
    )
    parser.add_argument("--repo-root", default="", help="Repository root path (defaults to cwd).")
    parser.add_argument("--goal", "--goal-id", dest="goal_id", required=True, help="Goal ID to verify.")
    parser.add_argument("--base-ref", default="main", help="Actual default branch/ref to check (default: main).")
    parser.add_argument("--projection-ref", default="", help="Optional delivery projection commit SHA/ref.")
    parser.add_argument("--candidate-ref", default="", help="Optional source candidate commit SHA/ref.")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output.")
    # Allow --repo-root before or after the subcommand name.
    args = parser.parse_args(argv)
    repo_root = Path(args.repo_root).resolve() if args.repo_root else Path.cwd().resolve()
    result = branch_ops.verify_landed_delivery(
        repo_root,
        goal_id=args.goal_id,
        base_ref=args.base_ref,
        projection_ref=args.projection_ref,
        candidate_ref=args.candidate_ref,
    )
    if args.as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        status = "OK" if result.get("ok") else "FAIL"
        code = result.get("code", "")
        msg = result.get("message", "")
        print(f"[proto] {status} ({code}): {msg}".rstrip())
    return 0 if result.get("ok") else 1


def _dispatch_cleanup_goal_branch(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="proto.py cleanup-goal-branch",
        description="Guarded cleanup of a delivered and archived dev/goal/<goal_id> branch.",
    )
    parser.add_argument("--repo-root", default="", help="Repository root path (defaults to cwd).")
    parser.add_argument("--goal", required=True, dest="goal_id", help="Goal ID to clean up.")
    parser.add_argument("--base-branch", default="main", help="Base branch (default: main).")
    parser.add_argument("--remote", default="origin", help="Remote name (default: origin).")
    parser.add_argument("--expected-remote-sha", default="", help="Expected remote branch tip SHA.")
    parser.add_argument("--worktree", default="", help="Optional worktree path to remove.")
    parser.add_argument("--projection-ref", default="", help="Optional delivery projection commit SHA/ref.")
    parser.add_argument(
        "--allow-legacy-non-projection",
        action="store_true",
        help="Allow cleanup only for genuine legacy non-projection goals without any projection ref.",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)
    repo_root = Path(args.repo_root).resolve() if args.repo_root else Path.cwd().resolve()
    result = branch_ops.cleanup_goal_branch(
        repo_root,
        args.goal_id,
        base_branch=args.base_branch,
        remote=args.remote,
        expected_remote_sha=args.expected_remote_sha,
        worktree_path=Path(args.worktree) if args.worktree else None,
        projection_ref=args.projection_ref or None,
        allow_legacy_non_projection=bool(args.allow_legacy_non_projection),
    )
    if args.as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        status = "OK" if result.get("ok") else "FAIL"
        code = result.get("code", "")
        msg = result.get("message", "")
        print(f"[proto] {status} ({code}): {msg}".rstrip())
    return 0 if result.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # Extract optional leading --repo-root before checking subcommand name.
    leading_repo_root: list[str] = []
    rest = list(raw_argv)
    if len(rest) >= 2 and rest[0] == "--repo-root":
        leading_repo_root = rest[:2]
        rest = rest[2:]
    elif rest and rest[0].startswith("--repo-root="):
        leading_repo_root = [rest[0]]
        rest = rest[1:]
    if rest and rest[0] == "verify-landed-delivery":
        return _dispatch_verify_landed_delivery(leading_repo_root + rest[1:])
    if rest and rest[0] == "cleanup-goal-branch":
        return _dispatch_cleanup_goal_branch(leading_repo_root + rest[1:])
    return _BASE_MAIN(argv)


if __name__ == "__main__":
    raise SystemExit(main())

