"""Runtime passthrough commands resolved through the runners executor registry."""

from __future__ import annotations

import os
from pathlib import Path

from agateon_forge.cli.contracts import ForgeArgumentParser, error_envelope, print_json
from agateon_forge.domain.paths import extract_repo_root_from_argv
from agateon_forge.engine.gates.review_packet import build_review_packet
from agateon_forge.gitops import sync as gitops_sync
from agateon_forge.runners.registry import invoke_executor


def handle_review_packet(args: list[str], leading_root: str | None) -> int:
    json_mode = "--json" in args
    parser = ForgeArgumentParser(
        prog="forge review-packet",
        description="Build a targeted review package for one task (read-only).",
        json_mode=json_mode,
        command="review-packet",
    )
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--task-id", required=True, help="Task ID to package for targeted review.")
    parser.add_argument("--goal-id", default=None, help="Optional Goal ID (defaults to active Goal).")
    parser.add_argument("--base-ref", default="auto", help="Diff base ref (auto resolves lock base/HEAD).")
    parser.add_argument("--head-ref", default="HEAD", help="Diff head ref / candidate.")
    parser.add_argument("--json", action="store_true", help="Emit JSON review packet.")
    ns = parser.parse_args(args)
    packet = build_review_packet(
        Path(ns.repo_root).resolve(),
        task_id=ns.task_id,
        goal_id=ns.goal_id,
        base_ref=ns.base_ref,
        head_ref=ns.head_ref,
    )
    if not packet.get("ok"):
        if ns.json:
            print_json(
                error_envelope(
                    "review-packet",
                    str(packet.get("error") or "review packet failed"),
                    error_code=str(packet.get("error_code") or "REVIEW_PACKET_FAILED"),
                    extra=packet,
                )
            )
        else:
            print(f"ERROR: {packet.get('error') or packet.get('error_code')}")
        return 2
    if ns.json:
        print_json(packet)
    else:
        scope = packet["targeted_review_scope"]
        print(
            f"[forge review-packet] {packet['goal_id']}/{packet['task_id']} "
            f"changed={len(scope['changed_files'])} in_scope={len(scope['in_scope_changed_files'])} "
            f"gates_ok={packet['gates']['ok']}"
        )
    return 0


def _run_registered(name: str, args: list[str], leading_root: str | None) -> int:
    return invoke_executor(name, args, leading_root)


def run_hygiene(args: list[str], leading_root: str | None) -> int:
    return _run_registered("hygiene", args, leading_root)


def run_loop(args: list[str], leading_root: str | None) -> int:
    repo_root = extract_repo_root_from_argv(args, leading_root)
    if "--dry-run" not in args and gitops_sync.has_origin(repo_root):
        branch = gitops_sync.resolve_integration_branch(repo_root)
        if gitops_sync.current_branch(repo_root) == branch:
            sync_result = gitops_sync.sync_integration_branch(repo_root, branch=branch)
            if not sync_result.get("ok"):
                print(f"[forge loop] ERROR: {sync_result.get('error') or sync_result}")
                return 1
    return _run_registered("loop", args, leading_root)


def run_connector(args: list[str], leading_root: str | None) -> int:
    return _run_registered("connector", args, leading_root)


def run_proto(args: list[str], leading_root: str | None) -> int:
    return _run_registered("proto", args, leading_root)


def run_proto_passthrough(argv: list[str], leading_root: str | None) -> int:
    return _run_registered("proto-passthrough", argv, leading_root)
