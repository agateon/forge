"""Idempotent bootstrap and authoritative settlement command adapters."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from agateon_forge.cli.contracts import ForgeArgumentParser, error_envelope, print_json
from agateon_forge.engine.settlement import settle_via_driver_settle
from agateon_forge.runners import version_guard
from agateon_forge.store.ledger import AtomicLedger, LedgerError


def handle_bootstrap(args: list[str], leading_root: str | None) -> int:
    json_mode = "--json" in args
    parser = ForgeArgumentParser(
        prog="forge bootstrap",
        description="Idempotently initialize .agents/coordination.json and Goal state scaffolding.",
        json_mode=json_mode,
        command="bootstrap",
    )
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--json", action="store_true", help="Emit a JSON bootstrap receipt.")
    ns = parser.parse_args(args)
    repo_root = Path(ns.repo_root).resolve()
    compat_rc = version_guard.enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    try:
        receipt = AtomicLedger(repo_root).bootstrap()
    except LedgerError as exc:
        message = str(exc)
        code = str(getattr(exc, "error_code", "LEDGER_ERROR"))
        if ns.json:
            print_json(
                error_envelope(
                    "bootstrap",
                    message,
                    error_code=code,
                    hint="Run `forge bootstrap --schema --json` and inspect .agents/coordination.json before retrying.",
                )
            )
        else:
            print(f"ERROR: {message}", file=sys.stderr)
        return 2
    if ns.json:
        print_json(receipt)
    else:
        print(
            f"[forge bootstrap] {receipt['status']} coordination={receipt['coordination_path']} "
            f"created={receipt['created']} fencing_token={receipt['fencing_token']}"
        )
    return 0


def handle_settle(args: list[str], leading_root: str | None) -> int:
    json_mode = "--json" in args
    parser = ForgeArgumentParser(
        prog="forge settle",
        description=(
            "Explicit settlement command that routes strictly through existing proto.py driver-settle "
            "(deliver-result -> verify-diff -> scoped staging -> commit -> CAS push)."
        ),
        json_mode=json_mode,
        command="settle",
    )
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--result-file", default=".tmp/worker-result.json", help="Worker result JSON path.")
    parser.add_argument("--owner", default="", help="Active lock owner (inferred from lease if omitted).")
    parser.add_argument("--expected-epoch", type=int, default=None, help="Expected active fencing epoch.")
    parser.add_argument("--base-sha", default="", help="Expected base SHA.")
    parser.add_argument("--goal-id", default=None, help="Goal ID (required for --unit-mode).")
    parser.add_argument("--task-id", default=None, help="Task ID (required for --unit-mode).")
    parser.add_argument("--unit-mode", action="store_true", help="Settle a per-work-unit lease in coordination.json.")
    parser.add_argument("--no-verify", action="store_true", help="Skip verify_cmd execution.")
    parser.add_argument("--no-push", action="store_true", help="Skip non-force CAS push.")
    parser.add_argument("--json", action="store_true", help="Emit unified JSON settlement output.")
    ns = parser.parse_args(args)
    repo_root = Path(ns.repo_root).resolve()
    compat_rc = version_guard.enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    return settle_via_driver_settle(
        repo_root,
        result_file=ns.result_file,
        owner=ns.owner,
        expected_epoch=ns.expected_epoch,
        base_sha=ns.base_sha,
        goal_id=ns.goal_id,
        task_id=ns.task_id,
        unit_mode=bool(ns.unit_mode),
        no_verify=bool(ns.no_verify),
        no_push=bool(ns.no_push),
        as_json=bool(ns.json),
    )


__all__ = ["handle_bootstrap", "handle_settle"]
