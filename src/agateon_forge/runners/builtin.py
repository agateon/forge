"""Built-in runner registrations delegating to bundled forge scripts."""

from __future__ import annotations

import os
from pathlib import Path

from agateon_forge.domain.paths import (
    extract_repo_root_from_argv,
    has_repo_root_flag,
)

from . import bridge
from .heartbeat import StageHeartbeatHook
from .registry import register_executor
from .version_guard import enforce_project_version_compat


def _run_hygiene(args: list[str], leading_root: str | None) -> int:
    effective_args = [tok for tok in args if tok != "--json"]
    if not has_repo_root_flag(effective_args) and not any(t in ("-h", "--help") for t in effective_args):
        effective_args = ["--repo-root", leading_root or os.getcwd(), *effective_args]
    repo_root = extract_repo_root_from_argv(effective_args, leading_root)
    compat_rc = enforce_project_version_compat(repo_root, effective_args)
    if compat_rc is not None:
        return compat_rc
    return bridge.run_bundled_hygiene(effective_args)


def _run_loop(args: list[str], leading_root: str | None) -> int:
    repo_root = Path(leading_root or os.getcwd()).resolve()
    effective_args = [tok for tok in args if tok != "--json"]
    compat_rc = enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    return bridge.run_bundled_loop(repo_root, effective_args)


def _run_connector(args: list[str], leading_root: str | None) -> int:
    effective_args = [tok for tok in args if tok != "--json"]
    if not has_repo_root_flag(effective_args) and not any(t in ("-h", "--help") for t in effective_args):
        effective_args = ["--repo-root", leading_root or os.getcwd(), *effective_args]
    repo_root = extract_repo_root_from_argv(effective_args, leading_root)
    compat_rc = enforce_project_version_compat(repo_root, effective_args)
    if compat_rc is not None:
        return compat_rc
    return bridge.run_bundled_connector(effective_args)


def _run_proto(args: list[str], leading_root: str | None) -> int:
    proto_args = list(args)
    if leading_root and not has_repo_root_flag(proto_args):
        proto_args = ["--repo-root", leading_root, *proto_args]
    elif not has_repo_root_flag(proto_args) and proto_args and proto_args[0] not in ("-h", "--help", "--help-all"):
        proto_args = ["--repo-root", os.getcwd(), *proto_args]
    repo_root = extract_repo_root_from_argv(proto_args, leading_root)
    compat_rc = enforce_project_version_compat(repo_root, proto_args)
    if compat_rc is not None:
        return compat_rc
    return bridge.run_bundled_proto(proto_args)


def _run_proto_passthrough(argv: list[str], leading_root: str | None) -> int:
    effective_argv = list(argv)
    if not has_repo_root_flag(effective_argv):
        if effective_argv and effective_argv[0] in ("-h", "--help", "--help-all"):
            pass
        elif not effective_argv:
            pass
        else:
            effective_argv = ["--repo-root", os.getcwd(), *effective_argv]

    if effective_argv and effective_argv[0] not in ("-h", "--help", "--help-all"):
        repo_root = extract_repo_root_from_argv(effective_argv, leading_root)
        compat_rc = enforce_project_version_compat(repo_root, effective_argv)
        if compat_rc is not None:
            return compat_rc
    return bridge.run_bundled_proto(effective_argv)


def register_builtin_runners() -> None:
    register_executor(
        "hygiene",
        _run_hygiene,
        description="Run bundled hygiene checker",
        heartbeat_hook=StageHeartbeatHook(),
    )
    register_executor(
        "loop",
        _run_loop,
        description="Run bundled autonomous loop",
        heartbeat_hook=StageHeartbeatHook(),
    )
    register_executor(
        "connector",
        _run_connector,
        description="Run bundled connector turn",
        heartbeat_hook=StageHeartbeatHook(),
    )
    register_executor(
        "proto",
        _run_proto,
        description="Run bundled proto subcommand",
        heartbeat_hook=StageHeartbeatHook(),
    )
    register_executor(
        "proto-passthrough",
        _run_proto_passthrough,
        description="Backward-compatible top-level proto passthrough",
        heartbeat_hook=StageHeartbeatHook(),
    )
