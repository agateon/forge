"""CLI argument parser and command dispatch router for proto.py."""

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

if __package__:
    from . import auto_exec, branch_ops, cli_schema, config_policy, coordination, hosting, research_evidence, state_store
else:
    import importlib.util as _importlib_util
    from pathlib import Path as _Path

    def _load_sibling(_name: str):
        _p = _Path(__file__).resolve().with_name(f'{_name}.py')
        _spec = _importlib_util.spec_from_file_location(f'forge_lib_{_name}', _p)
        if _spec is None or _spec.loader is None:
            raise ImportError(f'Unable to load {_name} from {_p}')
        _mod = _importlib_util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod

    auto_exec = _load_sibling('auto_exec')
    cli_schema = _load_sibling('cli_schema')
    branch_ops = _load_sibling('branch_ops')
    config_policy = _load_sibling('config_policy')
    coordination = _load_sibling('coordination')
    hosting = _load_sibling('hosting')
    research_evidence = _load_sibling('research_evidence')
    state_store = _load_sibling('state_store')

_PROTO: Any = None
_JSON_MODE = False

_CliArgumentParser = cli_schema._CliArgumentParser


def _emit_cli_failure(message: str, *, error_code: str = "COMMAND_ERROR", hint: str = "") -> int:
    return cli_schema._emit_cli_failure(message, error_code=error_code, hint=hint)


def _augment_subcommand_contracts(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    return cli_schema._augment_subcommand_contracts(parser)


def _detect_command_token(argv: list[str], choices: dict[str, Any]) -> str | None:
    return cli_schema._detect_command_token(argv, choices)


def _schema_for_subparser(name: str, subparser: argparse.ArgumentParser) -> dict[str, Any]:
    return cli_schema._schema_for_subparser(name, subparser)


def bind_facade(facade: Any) -> None:
    global _PROTO
    _PROTO = facade


def _f(name: str) -> Any:
    if _PROTO is None:
        raise RuntimeError(f"{__name__} facade not bound before accessing {name}")
    return getattr(_PROTO, name)


PRIMARY_COMMANDS: tuple[tuple[str, str], ...] = (
    ("init", "Initialize Forge policy/config, probe capabilities, or start a Goal"),
    ("guard", "Stateless lightweight guard (init / verify / check)"),
    ("goal", "Manage Goals, plans, revisions, and umbrella status"),
    ("run", "Execute autonomous loop, decisions, dispatch, or AUTO actions"),
    ("status", "Show branch check, lease state, task counts, and loop status"),
    ("verify", "Run protocol invariants, task verify proofs, diff/history, and checks"),
    ("release", "Complete release verification and hosting-neutral integration"),
    ("archive", "Archive a completed or authorized Goal and enter halted state"),
)

PRIMARY_GROUP_ROUTES: dict[str, dict[str, tuple[str, str]]] = {
    "init": {
        "config": ("configure", "Validate and update .agents/config.json project_policy"),
        "goal": ("init-goal", "Validate and materialize a new Goal from structured JSON spec"),
        "probe": ("probe-capabilities", "Probe local host trigger & execution capabilities"),
        "authority": ("inspect-authority", "Inspect hosting-neutral Git authority metadata"),
    },
    "goal": {
        "init": ("init-goal", "Validate and materialize a new Goal from structured JSON spec"),
        "activate": ("activate-goal", "Audited activation of an initialized Goal"),
        "plan-update": ("plan-update", "Driver-validated dynamic TASKS.yaml update"),
        "plan-revision": ("plan-revision", "Increment plan_revision and flag older sealed leases"),
        "register": ("register-goal", "Register or update a concurrent/umbrella Goal"),
        "next": ("next-multigoal", "Evaluate all ACTIVE goals for continuation"),
        "umbrella": ("check-umbrella", "Verify umbrella REQUIRED obligations & candidate"),
        "umbrella-accept": ("record-umbrella-acceptance", "Record verified umbrella acceptance"),
    },
    "run": {
        "auto": ("run-auto", "Execute deterministic AUTO actions without invoking an LLM"),
        "decide": ("project-decide", "Compute project-level operational decision"),
        "next": ("next", "Compute lock status and next claimable task"),
        "dispatch": ("dispatch", "Build a single-slice dispatch packet"),
        "discover": ("discover-inputs", "Discover and classify multi-source inputs"),
        "triage": ("triage-input", "Record triage disposition for an external input"),
        "writeback": ("execute-writeback", "Execute an idempotent external writeback"),
    },
    "verify": {
        "check": ("check", "Blocking invariant validation of .agents/ state files"),
        "task": ("run-verify", "Execute exact TASKS.yaml verify_cmd and record proof"),
        "diff": ("verify-diff", "Blocking transition & write_scope audit"),
        "history": ("verify-history", "Audit the separate turns of a proposed merge"),
        "progress": ("verify-progress", "Verify Git/protocol state advanced since snapshot"),
        "artifact": ("verify-artifact", "Dual-phase verification for controlled artifacts"),
        "research": ("check-research-freshness", "Check research evidence freshness triggers"),
        "external": ("validate-external-source", "Validate untrusted external source text"),
        "digest": ("verification-digest", "Compute six-tuple verification_input_digest"),
        "breaker": ("check-breaker", "Evaluate progress-aware adaptive circuit breaker"),
        "ensemble": ("check-ensemble", "Evaluate multi-party capability ensemble admission"),
    },
    "release": {
        "complete": ("complete-release", "Mark a release-verified Goal completed"),
        "gate": ("check-release-gate", "Anti-piggyback release gate for shared branches"),
        "integrate-bare": ("integrate-bare", "RELEASE-gated atomic update-ref on bare Git"),
        "integrate-gitea": ("integrate-gitea", "RELEASE-gated PR merge on Gitea"),
        "setup-bare-guard": ("setup-bare-guard", "Install pre-receive guard hook on bare Git"),
    },
}

INTERNAL_COMMANDS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "State & Lease Primitives",
        (
            ("lock", "Acquire named lease in .agents/coordination.json"),
            ("unlock", "Release lease while preserving fencing_token"),
            ("recover-preclaim", "Safely restore uncommitted lease state from HEAD"),
            ("snapshot-state", "Emit deterministic snapshot of Git + protocol state"),
            ("project-state", "Show minimal project-state.json index and policy"),
            ("migrate-v05", "One-time idempotent migration to unified v0.5 state"),
        ),
    ),
    (
        "Driver & Delivery Primitives",
        (
            ("driver-begin", "Compound Driver begin: sync -> dispatch -> lock -> commit -> push"),
            ("driver-settle", "Compound Driver settle: deliver-result -> verify-diff -> commit -> push"),
            ("deliver-result", "Driver-owned post-worker settlement via delivery contract"),
            ("record-review", "Evaluate P0-P3 review findings and record verdict"),
            ("record-writeback", "Record idempotent external writeback intent/result"),
            ("execute-writeback", "Execute idempotent external writeback to sink"),
            ("check-harness-context", "Refuse AGENT execution with GitHub API credentials"),
            ("classify-failure", "Classify failure into transient|environment|conflict|logic|permission"),
            ("metrics", "Compute objective effectiveness metrics from PROGRESS.jsonl"),
        ),
    ),
    (
        "Bounded Concurrency & Artifact DAG",
        (
            ("claim-unit", "Claim a per-work-unit lease"),
            ("release-unit", "Release a claimed per-work-unit lease"),
            ("renew-lease", "Renew an active per-work-unit lease"),
            ("seal-unit", "Seal an active per-work-unit lease"),
            ("publish-artifact", "Publish a verified producer artifact"),
            ("invalidate-artifact", "Invalidate an artifact and freeze downstream units"),
            ("integrate-unit", "Optimistic prepare + digest equivalence CAS integration"),
            ("confirm-tx", "Check committed_tx_ids for idempotent crash recovery"),
            ("classify-conflict", "Classify file/contract overlap vs benign churn"),
        ),
    ),
    (
        "Research & Run Handles",
        (
            ("record-research", "Record structured research evidence"),
            ("check-research-freshness", "Check research evidence invalidation triggers"),
            ("validate-external-source", "Validate untrusted external source text"),
            ("record-run-handle", "Persist an isolated exploration native Run Handle"),
            ("list-run-handles", "List persisted isolated exploration Run Handles"),
        ),
    ),
    (
        "All Other Legacy Top-Level Commands",
        (
            ("status", "Show branch check, lock state, task counts, and loop status"),
            ("next", "Compute lock status and next claimable task"),
            ("dispatch", "Build a single-slice dispatch packet"),
            ("run-verify", "Execute exact TASKS.yaml verify_cmd and record proof"),
            ("check", "Blocking invariant validation of .agents/ state files"),
            ("activate-goal", "Audited activation of an initialized Goal"),
            ("plan-update", "Driver-validated dynamic TASKS.yaml update"),
            ("plan-revision", "Increment plan_revision and flag older sealed leases"),
            ("verify-diff", "Blocking transition & write_scope audit"),
            ("verify-history", "Audit the separate turns of a proposed merge"),
            ("verify-progress", "Verify Git/protocol state advanced since snapshot"),
            ("verify-artifact", "Dual-phase verification for controlled artifacts"),
            ("verification-digest", "Compute six-tuple verification_input_digest"),
            ("check-ensemble", "Evaluate multi-party capability ensemble admission"),
            ("check-breaker", "Evaluate progress-aware adaptive circuit breaker"),
            ("archive", "Archive completed Goal and enter halted state"),
            ("init-goal", "Validate and materialize a new Goal from JSON spec"),
            ("project-decide", "Compute project-level operational decision"),
            ("discover-inputs", "Discover and classify multi-source inputs"),
            ("triage-input", "Record triage disposition for an external input"),
            ("run-auto", "Execute deterministic AUTO actions without invoking an LLM"),
            ("configure", "Validate and update .agents/config.json project_policy"),
            ("probe-capabilities", "Probe local host trigger & execution capabilities"),
            ("complete-release", "Mark a release-verified Goal completed"),
            ("inspect-authority", "Inspect hosting-neutral Git authority metadata"),
            ("setup-bare-guard", "Install pre-receive guard hook on bare Git authority"),
            ("integrate-bare", "RELEASE-gated atomic update-ref on bare Git authority"),
            ("integrate-gitea", "RELEASE-gated PR merge on Gitea"),
            ("register-goal", "Register or update a concurrent/umbrella Goal"),
            ("next-multigoal", "Evaluate all ACTIVE goals for continuation"),
            ("check-umbrella", "Verify umbrella REQUIRED obligations & candidate"),
            ("record-umbrella-acceptance", "Record verified umbrella acceptance"),
            ("check-release-gate", "Anti-piggyback release gate for shared branches"),
            ("start-goal-branch", "Create/recover an on-demand dev/goal/<goal_id> branch"), ("cleanup-goal-branch", "Guarded cleanup of delivered/archived Goal branch"), ("verify-landed-delivery", "Verify post-merge default-branch ancestry/neutrality"),
            ("check-neutral", "Verify default-branch ref has no live Goal state/leases"), ("build-delivery-projection", "Build trusted delivery projection commit from (M, C)"), ("verify-delivery-projection", "Verify trusted Forge delivery projection commit"),
            ("land-delivery-projection", "Conditionally land verified projection via strict CAS"), ("archive-goal-main", "Idempotent archive-only follow-up sync onto main"), ("sync-goal-branch", "Sync active Goal branch with latest main"),
            ("pause-goal", "Pause ACTIVE Goal and revoke active leases"), ("resume-goal", "Resume PAUSED Goal when current slot is free"), ("revise-goal", "Record Goal correction and bump goal_revision"),
        ),
    ),
)

_ALL_INTERNAL_NAMES: frozenset[str] = frozenset(
    cmd for _, items in INTERNAL_COMMANDS for cmd, _ in items
)


def _format_primary_help(prog: str = "proto.py") -> str:
    lines = [
        f"usage: {prog} [--repo-root REPO_ROOT] <command> [args...]",
        "",
        "AutoDev Protocol deterministic FSM CLI",
        "",
        "primary commands:",
    ]
    for name, desc in PRIMARY_COMMANDS:
        lines.append(f"  {name:<12} {desc}")
    lines.extend([
        "",
        "options:",
        "  -h, --help            Show this concise help message and exit",
        "  --help-all            Show all primary and internal/legacy commands",
        "  --repo-root REPO_ROOT Repository root directory",
        "",
        f"Advanced low-level primitives: run `{prog} internal --help`.",
        "All legacy top-level subcommands remain silently supported for compatibility.",
    ])
    return "\n".join(lines) + "\n"


def _format_group_help(group: str, prog: str = "proto.py") -> str:
    actions = PRIMARY_GROUP_ROUTES[group]
    lines = [
        f"usage: {prog} [--repo-root REPO_ROOT] {group} <action> [args...]",
        "",
        f"actions for `{group}`:",
    ]
    for action, (target, desc) in actions.items():
        lines.append(f"  {action:<18} {desc} (maps to `{target}`)")
    lines.extend([
        "",
        f"Run `{prog} {group} <action> --help` for full flags.",
    ])
    return "\n".join(lines) + "\n"


def _format_internal_help(prog: str = "proto.py") -> str:
    lines = [
        f"usage: {prog} [--repo-root REPO_ROOT] internal <subcommand> [args...]",
        "",
        "AutoDev Protocol low-level internal & legacy commands:",
    ]
    for section, items in INTERNAL_COMMANDS:
        lines.append("")
        lines.append(f"{section}:")
        for name, desc in items:
            lines.append(f"  {name:<28} {desc}")
    lines.extend([
        "",
        f"Run `{prog} internal <subcommand> --help` (or legacy `{prog} <subcommand> --help`) for flags.",
    ])
    return "\n".join(lines) + "\n"


def _extract_global_prefix(argv: list[str]) -> tuple[list[str], list[str]]:
    """Extract leading global options (--repo-root) before the command token."""
    prefix: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--repo-root" and i + 1 < len(argv):
            prefix.extend([tok, argv[i + 1]])
            i += 2
            continue
        if tok.startswith("--repo-root="):
            prefix.append(tok)
            i += 1
            continue
        break
    return prefix, argv[i:]


def _dispatch_guard(prefix: list[str], rest: list[str], prog: str) -> int:
    """Route `guard` subcommands to forge_lib.guard_ops when installed (V513-C4)."""
    if rest and "--schema" in rest:
        action = next((tok for tok in rest if tok in ("init", "verify", "check")), "")
        payload = {
            "schema_version": 1,
            "ok": True,
            "command": f"guard {action}".strip(),
            "description": "Stateless lightweight guard (never mutates authoritative state).",
            "options": [
                {"flag": "--schema", "dest": "schema_output", "required": False, "type": "flag", "description": "Print command schema JSON and exit"},
                {"flag": "--json", "dest": "as_json", "required": False, "type": "flag", "description": "Emit unified JSON output envelope"},
                {"flag": "--repo-root", "dest": "repo_root", "required": False, "type": "string", "description": "Repository root directory"},
            ],
            "output_keys": ["ok"],
            "error_keys": dict(cli_schema._ERROR_KEY_HINTS),
            "examples": [{"argv": ["guard", action or "check", "--json"]}],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if not rest or rest[0] in ("-h", "--help"):
        print(
            f"usage: {prog} [--repo-root REPO_ROOT] guard <action> [args...]\n\n"
            "Stateless lightweight guard (never creates/mutates coordination.json, GOAL.md, or TASKS.yaml):\n"
            "  init [--with-ci]        Initialize lightweight guard config\n"
            "  verify --cmd <CMD>      Run verification command and emit candidate-bound receipt\n"
            "  check [--review-file]   Validate fresh receipt and independent review status\n"
        )
        return 0
    guard_mod = None
    try:
        if __package__:
            from . import guard_ops as guard_mod  # type: ignore[import-not-found]
        else:
            guard_mod = _load_sibling("guard_ops")
    except (ImportError, FileNotFoundError):
        guard_mod = None
    if guard_mod is not None and hasattr(guard_mod, "main"):
        return int(guard_mod.main(prefix + rest))
    print(
        "[proto] INFO: `guard` subcommand is registered in the dual-layer CLI; "
        "full guard_ops implementation is scheduled in task T203 (V513-C4).",
        file=sys.stderr,
    )
    return 2


def main(argv: list[str] | None = None) -> int:
    global _JSON_MODE
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    _JSON_MODE = any(tok in ("--json", "--json-output") for tok in raw_argv)
    cli_schema._JSON_MODE = _JSON_MODE
    prog = Path(sys.argv[0]).name if sys.argv else "proto.py"
    prefix, rest = _extract_global_prefix(raw_argv)

    if not rest or rest[0] in ("-h", "--help"):
        if not rest:
            print(_format_primary_help(prog), file=sys.stderr, end="")
            return 2
        print(_format_primary_help(prog), end="")
        return 0

    if rest[0] == "--help-all":
        print(_format_primary_help(prog), end="")
        print("\n" + _format_internal_help(prog), end="")
        return 0

    cmd_tok = rest[0]
    cmd_args = rest[1:]

    if cmd_tok == "internal":
        if not cmd_args or cmd_args[0] in ("-h", "--help"):
            print(_format_internal_help(prog), end="")
            return 0
        inner_cmd = cmd_args[0]
        if inner_cmd not in _ALL_INTERNAL_NAMES:
            return _emit_cli_failure(
                f"Unknown internal subcommand {inner_cmd!r}. Run `{prog} internal --help` to list available primitives.",
                error_code="UNKNOWN_SUBCOMMAND",
                hint=f"Run `{prog} internal --help` or this command with --schema.",
            )
        argv = prefix + cmd_args
    elif cmd_tok == "guard":
        return _dispatch_guard(prefix, cmd_args, prog)
    elif cmd_tok in PRIMARY_GROUP_ROUTES:
        if not cmd_args or cmd_args[0] in ("-h", "--help"):
            print(_format_group_help(cmd_tok, prog), end="")
            return 0 if cmd_args else 2
        action = cmd_args[0]
        routes = PRIMARY_GROUP_ROUTES[cmd_tok]
        if "--schema" in cmd_args and action not in routes:
            print(json.dumps(cli_schema._schema_for_group(cmd_tok, routes, dict(PRIMARY_COMMANDS).get(cmd_tok, "")), ensure_ascii=False, indent=2))
            return 0
        if action not in routes:
            valid = ", ".join(routes.keys())
            return _emit_cli_failure(
                f"Unknown action {action!r} for `{cmd_tok}`. Valid actions: {valid}.",
                error_code="UNKNOWN_ACTION",
                hint=f"Run `{prog} {cmd_tok} --help` or this command with --schema.",
            )
        legacy_target = routes[action][0]
        argv = prefix + [legacy_target] + cmd_args[1:]
    else:
        argv = raw_argv

    parser = _CliArgumentParser(description="AutoDev Protocol deterministic FSM CLI")
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parents[3]),
        help="Repository root directory",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rev = sub.add_parser("revise-goal", help="Record a user goal correction, bump goal_revision, and invalidate affected evidence")
    p_rev.add_argument("--goal", default="", help="Target Goal ID (defaults to active Goal)")
    p_rev.add_argument("--correction", required=True, help="User correction or updated constraint text")
    p_rev.add_argument("--actor", default="user", help="Actor injecting the correction")
    p_rev.add_argument("--affected-task", action="append", default=[], help="Affected task ID (repeatable)")
    p_rev.add_argument("--invalidate-evidence", action="append", default=[], help="Evidence filename/substring to invalidate (repeatable)")
    p_rev.add_argument("--authorization-change", default="", help="Optional updated authorization boundary")
    p_rev.add_argument("--json", action="store_true", dest="json_output", help="Emit structured JSON output")

    p_status = sub.add_parser("status", help="Show branch check, lock state, task counts, and loop status")
    p_status.add_argument("--capabilities", default="", help="Comma-separated local capabilities")
    p_status.add_argument("--json", action="store_true", dest="as_json", help="JSON output")
    p_status.add_argument("--brief", action="store_true", help="Concise read-only status summary (V513-C4)")
    p_status.add_argument("--html", action="store_true", help="Render self-contained zero-CDN HTML status report (V513-C4)")
    p_status.add_argument("--out", default="", help="Output file path for --html status report (V513-C4)")

    p_recover = sub.add_parser(
        "recover-preclaim",
        help="Safely restore uncommitted .agents/lock.json from HEAD when no product files are dirty",
    )
    p_recover.add_argument("--mode", "--workspace-mode", dest="mode", choices=["same_workspace", "cross_node"], default="same_workspace", help="Recovery scope model")
    p_recover.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_next = sub.add_parser("next", help="Compute lock status and next claimable task")
    p_next.add_argument("--capabilities", default="", help="Comma-separated local capabilities")
    p_next.add_argument("--json", action="store_true", dest="as_json", help="JSON output")
    p_next.add_argument("--allow-any-branch", action="store_true", help="Skip integration_branch guard")

    p_dispatch = sub.add_parser("dispatch", help="Build a fresh SubAgent / child-process single-slice dispatch packet")
    p_dispatch.add_argument("--owner", required=True, help="Base coordinator slot owner ID")
    p_dispatch.add_argument("--fixed-owner", action="store_true", help="Use the owner already assigned to this native worker")
    p_dispatch.add_argument("--capabilities", default="", help="Comma-separated local capabilities")
    p_dispatch.add_argument("--harness", default="codex", help="Fallback child-process harness name")
    p_dispatch.add_argument("--adapter", default="", help="Optional runtime adapter ID under .agents/adapters/<id>.md (defaults to FORGE_ADAPTER)")
    p_dispatch.add_argument("--inputs-file", default=None, help="Optional JSON feed file of external Issue/PR Review inputs")
    p_dispatch.add_argument("--fetch-github", action="store_true", default=None, help="Also query live GitHub Issues/PRs for origin repo")
    p_dispatch.add_argument("--driver-managed", action="store_true", help="Emit Driver-managed worker contract (Driver owns lease, verify, settlement, commit, push)")
    p_dispatch.add_argument("--json", action="store_true", dest="as_json", help="JSON output")
    p_dispatch.add_argument("--allow-any-branch", action="store_true", help="Skip integration_branch guard")

    p_lock = sub.add_parser("lock", help="Acquire named lease in .agents/lock.json")
    p_lock.add_argument("--owner", required=True, help="Slot owner ID")
    p_lock.add_argument("--task-id", default=None, help="Explicit task ID (defaults to next)")
    p_lock.add_argument("--capabilities", default="", help="Comma-separated local capabilities")
    p_lock.add_argument("--expected-epoch", type=int, default=None, help="Fail with STALE_DISPATCH (exit 3) if current fencing_token differs")
    p_lock.add_argument(
        "--write-commit-msg",
        default=None,
        help="Optional path to write a plain-text, shell-safe commit message for `git commit -F`",
    )

    p_rver = sub.add_parser("run-verify", help="Execute exact TASKS.yaml verify_cmd and record candidate-bound proof receipt")
    p_rver.add_argument("--task-id", required=True, help="Task ID whose TASKS.yaml verify_cmd will be executed")
    p_rver.add_argument("--no-reuse", action="store_true", help="Force fresh verify_cmd execution without reusing identical same-candidate receipts")
    p_rver.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_unlock = sub.add_parser("unlock", help="Release lease while preserving fencing_token")
    p_unlock.add_argument(
        "--write-commit-msg",
        default=None,
        help="Optional path to write a plain-text, shell-safe commit message for `git commit -F`",
    )
    p_unlock.add_argument(
        "--require-verify-proof",
        action="store_true",
        default=True,
        help="Default-on (compatible flag): require a passing candidate-bound verify-<task_id>.json receipt from `proto.py run-verify` on IN_REVIEW/DONE transitions",
    )

    p_check = sub.add_parser("check", help="Blocking invariant validation of .agents/ state files")
    p_check.add_argument(
        "--strict-lock",
        action="store_true",
        help="Also reject legacy task_id='acquiring' placeholder",
    )
    p_check.add_argument(
        "--strict-soft-caps",
        action="store_true",
        help="Also treat empirical soft caps (DECISIONS.md lines, review_rounds threshold) as errors",
    )

    p_check.add_argument("--require-release", action="store_true", help="Require valid T999 closure")
    p_check.add_argument(
        "--allow-pending-release-task",
        action="store_true",
        help="With --require-release, allow T999 itself to be pending (for intra-T999 verification)",
    )
    p_check.add_argument(
        "--stale-receipts",
        action="store_true",
        help="Surface tasks whose verify receipt digest no longer matches the current product tree",
    )
    p_check.add_argument("--json", action="store_true", dest="as_json", help="JSON output")
    p_check.add_argument(
        "--require-verify-proof",
        action="store_true",
        default=True,
        help="Default-on (compatible flag): with --require-release, require candidate-bound verify_cmd execution proof",
    )

    p_activate = sub.add_parser("activate-goal", help="Audited unlock/activation of an initialized Goal")
    p_activate.add_argument("--goal-id", default=None, help="Target Goal ID (default: active primary goal)")
    p_activate.add_argument("--authorization-ref", default="", help="Optional authorization reference for audit log")
    p_activate.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_pupdate = sub.add_parser("plan-update", help="Driver-validated dynamic TASKS.yaml update (U6M7-C3)")
    p_pupdate.add_argument("--goal-id", default=None, help="Target Goal ID (default: active primary goal)")
    p_pupdate.add_argument("--from-json", required=True, help="Path to plan_updates JSON file")
    p_pupdate.add_argument("--reason", default="", help="Audit reason for plan revision bump")
    p_pupdate.add_argument("--in-lease", action="store_true", dest="in_lease", help="Allow updating caller's own leased IN_PROGRESS task without unlock/relock")
    p_pupdate.add_argument("--owner", default="", help="Active lease owner (required with --in-lease)")
    p_pupdate.add_argument("--expected-epoch", type=int, default=None, help="Active lease epoch (required with --in-lease)")
    p_pupdate.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_vdiff = sub.add_parser("verify-diff", help="Blocking transition & write_scope audit")
    p_vdiff.add_argument("--base-ref", default="HEAD~1", help="Git ref to diff against (or 'auto' to use lock.json base_sha)")
    p_vdiff.add_argument("--task-id", default=None, help="Task ID for write_scope verification")
    p_vdiff.add_argument("--strict-scope", action="store_true", help="Fail on write_scope escape")

    p_history = sub.add_parser("verify-history", help="Audit the separate turns of a proposed merge")
    p_history.add_argument("--base-ref", required=True)
    p_history.add_argument("--head-ref", default="HEAD")
    p_history.add_argument("--allow-pending-review", action="store_true")

    p_archive = sub.add_parser("archive", help="Archive completed Goal to .agents/archive/ and enter halted state")
    p_archive.add_argument("--goal-id", default=None, help="Target Goal ID to archive in unified state (default: primary goal)")
    p_archive.add_argument("--archive-name", default=None, help="Override archive directory name under .agents/archive/")
    p_archive.add_argument("--force-incomplete", action="store_true", help="Allow archiving an incomplete Goal (requires --reason)")
    p_archive.add_argument("--reason", default="", help="Required reason when --force-incomplete is used")
    p_archive.add_argument("--write-commit-msg", default=None, help="Optional path to write commit message for `git commit -F`")
    p_archive.add_argument("--dry-run", action="store_true", help="Validate preconditions without modifying files")

    p_init = sub.add_parser("init-goal", help="Validate and materialize a new Goal from structured JSON spec")
    p_init.add_argument("--from-json", default=None, help="Path to structured goal-spec JSON file")
    p_init.add_argument("--schema", action="store_true", help="Print a minimal valid goal-spec JSON template and exit")
    p_init.add_argument(
        "--acceptance-mode",
        choices=["task", "bootstrap", "none"],
        default="task",
        help="How to establish ACCEPTANCE.json (default: task -> insert T001 holistic kickoff review)",
    )
    p_init.add_argument("--strict-disjoint", action="store_true", help="Fail if concurrent tasks have overlapping write_scope")
    p_init.add_argument("--unlock", action="store_true", help="Set lock.json to unlocked (default stays halted for review)")
    p_init.add_argument(
        "--force-skip-kickoff-review",
        action="store_true",
        help="Explicitly override KICKOFF_REVIEW_REQUIRED when combining --acceptance-mode task with --unlock",
    )
    p_init.add_argument("--write-commit-msg", default=None, help="Optional path to write commit message for `git commit -F`")
    p_init.add_argument("--scaffold-acceptance", action="store_true", help="Deterministically scaffold ACCEPTANCE.json with goal_obligation_digest even in task mode")
    p_init.add_argument("--check-release-ancestor", action="store_true", help="Fail init-goal if origin/<release_branch> is not an ancestor of HEAD")
    p_init.add_argument("--dry-run", action="store_true", help="Validate spec without modifying files")

    p_pdecide = sub.add_parser("project-decide", help="Compute project-level operational decision (v0.3 §5A)")
    p_pdecide.add_argument("--capabilities", default="", help="Comma-separated local capabilities")
    p_pdecide.add_argument("--pending-inputs-count", type=int, default=0, help="Count of newly observed actionable external inputs")
    p_pdecide.add_argument("--inputs-file", default=None, help="Optional JSON feed file of external Issue/PR Review inputs")
    p_pdecide.add_argument("--fetch-github", action="store_true", default=None, help="Also query live GitHub Issues/PRs for origin repo")
    p_pdecide.add_argument("--allow-any-branch", action="store_true", help="Bypass integration_branch guard (read-only)")
    p_pdecide.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_discover = sub.add_parser("discover-inputs", help="Discover multi-source inputs and classify against project-state.json")
    p_discover.add_argument("--inputs-file", default=None, help="Optional JSON feed file of external Issue/PR Review inputs")
    p_discover.add_argument("--fetch-github", action="store_true", default=None, help="Also query live GitHub Issues/PRs for origin repo")
    p_discover.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_pstate = sub.add_parser("project-state", help="Show minimal project-state.json index and active project_policy")
    p_pstate.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_triage = sub.add_parser("triage-input", help="Record deduplicated/revision-tracked triage disposition for an external input")
    p_triage.add_argument("--source-id", required=True)
    p_triage.add_argument("--source-type", required=True)
    p_triage.add_argument("--revision", required=True)
    p_triage.add_argument("--disposition", required=True)
    p_triage.add_argument("--source-ref", default="")
    p_triage.add_argument("--candidate", default="")
    p_triage.add_argument("--goal-id", default="")
    p_triage.add_argument("--rationale", default="")
    p_triage.add_argument("--json", action="store_true", dest="as_json")

    p_wb = sub.add_parser("record-writeback", help="Record or update an idempotent external writeback intent/result")
    p_wb.add_argument("--id", required=True, dest="wb_id")
    p_wb.add_argument("--source-id", required=True)
    p_wb.add_argument("--goal-id", required=True)
    p_wb.add_argument("--candidate", required=True)
    p_wb.add_argument("--delivery-state", required=True)
    p_wb.add_argument("--status", required=True)
    p_wb.add_argument("--source-ref", default="")
    p_wb.add_argument("--error", default="")
    p_wb.add_argument("--json", action="store_true", dest="as_json")

    p_ewb = sub.add_parser("execute-writeback", help="Execute an idempotent external writeback to configured sink")
    p_ewb.add_argument("--id", required=True, dest="wb_id")
    p_ewb.add_argument("--body", required=True)
    p_ewb.add_argument("--sink", default=None)
    p_ewb.add_argument("--source-id", default="")
    p_ewb.add_argument("--source-ref", default="")
    p_ewb.add_argument("--goal-id", default="")
    p_ewb.add_argument("--candidate", default="")
    p_ewb.add_argument("--delivery-state", default="")
    p_ewb.add_argument("--persist-intent", action="store_true", help="Commit and non-force CAS push pending intent in Git before executing writeback")
    p_ewb.add_argument("--dry-run", action="store_true")
    p_ewb.add_argument("--json", action="store_true", dest="as_json")

    p_auto = sub.add_parser("run-auto", help="Execute deterministic AUTO actions without invoking an LLM")
    p_auto.add_argument("--owner", default="forge-auto", help="Logical actor name for auto execution")
    p_auto.add_argument("--inputs-file", default=None, help="Optional JSON feed file of external Issue/PR Review inputs")
    p_auto.add_argument("--fetch-github", action="store_true", default=None, help="Also query live GitHub Issues/PRs for origin repo")
    p_auto.add_argument("--allow-any-branch", action="store_true", help="Bypass integration_branch guard")
    p_auto.add_argument("--dry-run", action="store_true", help="Report deterministic action without mutating state")
    p_auto.add_argument("--apply", action="store_true", help="Apply deterministic AUTO action")
    p_auto.add_argument("--push", action="store_true", help="Commit and non-force push sealed AUTO state with remote CAS check")
    p_auto.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_snap = sub.add_parser("snapshot-state", help="Emit deterministic snapshot of Git + protocol state")
    p_snap.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    sub.add_parser("check-harness-context", help="Refuse AGENT execution with GitHub API credentials when writeback is enabled")

    p_vprog = sub.add_parser("verify-progress", help="Verify Git/protocol state advanced since --before-json snapshot")
    p_vprog.add_argument("--before-json", required=True, help="Prior snapshot JSON string, file path, or Git SHA")
    p_vprog.add_argument("--require-remote", action="store_true", help="Require the live origin branch to match the local outcome")
    p_vprog.add_argument("--task-id", default="", help="Require an outcome for this task")
    p_vprog.add_argument("--owner", default="", help="Require this lease owner to produce the task outcome")
    p_vprog.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_cfg = sub.add_parser("configure", help="Validate and atomically update .agents/config.json project_policy")
    p_cfg.add_argument("--mode", default=None, help="Policy mode: single_goal | continuous | bounded_continuous")
    p_cfg.add_argument("--github-repo", default=None, help="Target GitHub repository in owner/repo format")
    p_cfg.add_argument("--enable-github", action="store_true", help="Enable GitHub Issue and PR Review sources")
    p_cfg.add_argument("--authorization-ref", default=None, help="Explicit user authorization reference string")
    p_cfg.add_argument("--stop", action="store_true", help="Pause autonomous execution (explicit_stop=true)")
    p_cfg.add_argument("--resume", action="store_true", help="Resume paused execution (requires --authorization-ref if revoked)")
    p_cfg.add_argument("--revoke", action="store_true", help="Revoke authorization and stop execution")
    p_cfg.add_argument("--max-goals", type=int, default=None, help="Optional maximum Goals budget (>= 1)")
    p_cfg.add_argument("--dry-run", action="store_true", help="Validate and preview setup receipt without writing")
    p_cfg.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_probe = sub.add_parser("probe-capabilities", help="Probe local host trigger & execution capabilities honestly")
    p_probe.add_argument("--no-remote", action="store_true", help="Skip network git ls-remote / gh auth checks")
    p_probe.add_argument("--verify-harness", action="store_true", help="Run opt-in live CLI harness preflight check")
    p_probe.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_rrev = sub.add_parser("record-review", help="Evaluate P0-P3 review findings and record structured verdict in PROGRESS.jsonl")
    p_rrev.add_argument("--task-id", required=True, help="Reviewed task ID")
    p_rrev.add_argument("--node", required=True, help="Independent reviewer node identifier")
    p_rrev.add_argument("--commit", default="HEAD", help="Candidate commit SHA")
    p_rrev.add_argument("--summary", required=True, help="Review verdict summary")
    p_rrev.add_argument("--finding", action="append", default=[], help="Structured finding ('P0|P1|P2|P3:message' or JSON)")
    p_rrev.add_argument("--findings-json", default=None, help="JSON array or file path of structured findings")
    p_rrev.add_argument("--quality-dimension", action="append", default=[], help="Structured engineering quality dimension ('key=PASS|CONCERN|N/A')")
    p_rrev.add_argument("--quality-dimensions-json", default=None, help="JSON object or file path of structured engineering quality dimensions")
    p_rrev.add_argument("--required-obligations-failed", action="store_true", help="Mark REQUIRED obligation as failed (forces REJECT even on P2/P3)")
    p_rrev.add_argument("--epoch", type=int, default=None, help="Fencing token epoch (defaults to lock.json)")
    p_rrev.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_met = sub.add_parser("metrics", help="Compute §6.2 objective effectiveness metrics from PROGRESS.jsonl and TASKS.yaml")
    p_met.add_argument("--progress-file", default=None, help="Optional alternate PROGRESS.jsonl path")
    p_met.add_argument(
        "--tasks-file",
        default=None,
        help="Optional alternate TASKS.yaml path (defaults to sibling of --progress-file if present)",
    )
    p_met.add_argument("--driver-log", default=None, help="Native forge-loop.sh output for observed invocation counts")
    p_met.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_cf = sub.add_parser("classify-failure", help="Classify a failure into transient|environment|conflict|logic|permission")
    p_cf.add_argument("--message", default="", help="Failure message or stderr")
    p_cf.add_argument("--exit-code", type=int, default=1, help="Process exit code")
    p_cf.add_argument("--context", default="", help="Optional operation context")
    p_cf.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_rres = sub.add_parser("record-research", help="Record structured verifiable research evidence into the active Goal's evidence/ directory and DECISIONS.md")
    p_rres.add_argument("--from-json", required=True, help="Path to research evidence JSON file or inline JSON string")
    p_rres.add_argument("--no-decision", action="store_true", help="Do not append summary entry to .agents/current/DECISIONS.md")
    p_rres.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_rfresh = sub.add_parser("check-research-freshness", help="Check recorded research evidence against change-driven invalidation triggers (no global TTL)")
    p_rfresh.add_argument("--record-id", default=None, help="Optional specific research record_id to check")
    p_rfresh.add_argument("--platform-change", action="append", default=[], help="Observed platform/version change in key=value format")
    p_rfresh.add_argument("--counterexample-json", default=None, help="JSON list or file path of observed counterexamples")
    p_rfresh.add_argument("--network-status", choices=["online", "restricted", "offline"], default=None, help="Override current network boundary status")
    p_rfresh.add_argument("--fail-on-stale", action="store_true", help="Exit 1 if any recorded research evidence is STALE")
    p_rfresh.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_vext = sub.add_parser("validate-external-source", help="Validate untrusted external source for evidence-vs-authorization separation")
    p_vext.add_argument("--input-file", default=None, help="Path to file containing external source text")
    p_vext.add_argument("--text", default=None, help="Inline external source text")
    p_vext.add_argument("--locator", default="", help="Source locator (URL, file path, or citation)")
    p_vext.add_argument("--trust-tier", default="untrusted_external", choices=["local_fact", "authoritative_external", "untrusted_external"], help="Source trust tier")
    p_vext.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_deliv = sub.add_parser("deliver-result", help="Driver-owned post-worker settlement via structured delivery contract")
    p_deliv.add_argument("--result-file", required=True, help="Path to Worker structured JSON delivery result")
    p_deliv.add_argument("--owner", required=True, help="Expected active lock owner")
    p_deliv.add_argument("--expected-epoch", required=True, type=int, help="Expected active lock fencing_token")
    p_deliv.add_argument("--base-sha", default="", help="Optional expected base SHA")
    p_deliv.add_argument("--unit-mode", action="store_true", help="Validate against per-work-unit lease in coordination.json")
    p_deliv.add_argument("--goal-id", default=None, help="Target goal_id (required with --unit-mode)")
    p_deliv.add_argument("--task-id", default=None, help="Target task_id (required with --unit-mode)")
    p_deliv.add_argument("--skip-verify", action="store_true", help="Skip running verify_cmd (only for non-verify paths)")
    p_deliv.add_argument("--no-unlock", action="store_true", help="Materialize state without calling unlock")
    p_deliv.add_argument("--write-commit-msg", default=None, help="Optional path to write unlock commit message")
    p_deliv.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_db = sub.add_parser(
        "driver-begin",
        help="Deterministic low-friction Driver compound command: sync -> dispatch -> lock -> commit -> push",
    )
    p_db.add_argument("--owner", default="", help="Driver/worker owner identity")
    p_db.add_argument("--harness", default="generic", help="Execution harness name (default: generic)")
    p_db.add_argument("--adapter", default="", help="Optional execution adapter name")
    p_db.add_argument("--capabilities", default="", help="Comma-separated worker capabilities")
    p_db.add_argument("--result-file", default=".tmp/worker-result.json", help="Worker result JSON path")
    p_db.add_argument("--no-sync", action="store_true", help="Skip git fetch/pull --ff-only")
    p_db.add_argument("--no-push", action="store_true", help="Skip non-force push to origin")
    p_db.add_argument("--allow-any-branch", action="store_true", help="Allow dispatching outside configured integration branch")
    p_db.add_argument("--host-driver", action="store_true", help="Enforce strict Host-Driver delegation & evaluation-boundary session isolation")
    p_db.add_argument("--driver-session-id", default="", help="Optional Driver session ID to prevent evaluation self-execution")
    p_db.add_argument("--inline-prompt", action="store_true", help="Include full worker_prompt inline even in --host-driver mode")
    p_db.add_argument("--json", action="store_true", dest="as_json", help="Compact JSON output")

    p_ds = sub.add_parser(
        "driver-settle",
        help="Deterministic low-friction Driver compound command: deliver-result -> verify-diff -> commit -> push",
    )
    p_ds.add_argument("--result-file", default=".tmp/worker-result.json", help="Worker result JSON path")
    p_ds.add_argument("--owner", default="", help="Active lock owner (inferred from lock if omitted)")
    p_ds.add_argument("--expected-epoch", type=int, default=None, help="Expected active epoch (inferred from lock if omitted)")
    p_ds.add_argument("--base-sha", default="", help="Expected base SHA (inferred from lock/HEAD if omitted)")
    p_ds.add_argument("--goal-id", default=None, help="Goal ID (required for --unit-mode)")
    p_ds.add_argument("--task-id", default=None, help="Task ID (required for --unit-mode)")
    p_ds.add_argument("--unit-mode", action="store_true", help="Settle a per-work-unit lease in coordination.json")
    p_ds.add_argument("--no-verify", action="store_true", help="Skip verify_cmd and verify-proof checks")
    p_ds.add_argument("--no-push", action="store_true", help="Skip non-force push to origin")
    p_ds.add_argument("--json", action="store_true", dest="as_json", help="Compact JSON output")

    p_cr = sub.add_parser(
        "complete-release",
        help="Mark a release-verified Goal completed (protected transition for lock.json or coordination.json)",
    )
    p_cr.add_argument("--goal-id", default=None, help="Goal ID (unified layout)")
    p_cr.add_argument("--merge-sha", default="", help="Optional merge commit SHA on default_branch")
    p_cr.add_argument("--no-fetch", action="store_true", help="Skip git fetch of authoritative default_branch before verifying delivery")
    p_cr.add_argument("--write-commit-msg", default="", help="Write standard commit message to file")
    p_cr.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_auth = sub.add_parser("inspect-authority", help="Inspect hosting-neutral Git authority metadata")
    p_auth.add_argument("--remote", default="origin", help="Git remote name (default: origin)")
    p_auth.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_bguard = sub.add_parser("setup-bare-guard", help="Install pre-receive guard hook on a bare Git authority")
    p_bguard.add_argument("--bare-repo", required=True, help="Path to bare Git authority repository")
    p_bguard.add_argument("--default-branch", default="main", help="Protected default branch (default: main)")
    p_bguard.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_ibare = sub.add_parser("integrate-bare", help="RELEASE-gated atomic update-ref integration on a bare Git authority")
    p_ibare.add_argument("--bare-repo", required=True, help="Path to bare Git authority repository")
    p_ibare.add_argument("--source-ref", default="refs/heads/dev/auto-dev", help="Source ref in bare repo")
    p_ibare.add_argument("--target-branch", default="main", help="Target branch in bare repo (default: main)")
    p_ibare.add_argument("--expected-old-sha", default="", help="Optional expected old SHA for CAS (resolved from bare target if omitted)")
    p_ibare.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_igitea = sub.add_parser("integrate-gitea", help="RELEASE-gated commit status + candidate-bound PR merge on Gitea")
    p_igitea.add_argument("--url", required=True, help="Gitea instance base URL")
    p_igitea.add_argument("--repo", required=True, help="Gitea repository in owner/repo format")
    p_igitea.add_argument("--pr-number", required=True, type=int, help="Pull request number to merge")
    p_igitea.add_argument("--head-sha", required=True, help="Expected PR head commit SHA")
    p_igitea.add_argument("--status-context", default="forge/protocol-gate", help="Commit status context name")
    p_igitea.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_mig = sub.add_parser("migrate-v05", help="One-time idempotent migration from v0.4.8 to unified v0.5 state")
    p_mig.add_argument("--goal-id", default=None, help="Optional explicit goal_id override")
    p_mig.add_argument("--dry-run", action="store_true", help="Preview migration without modifying files")
    p_mig.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_vdig = sub.add_parser("verification-digest", help="Compute six-tuple verification_input_digest")
    p_vdig.add_argument("--goal-id", default=None, help="Optional goal_id")
    p_vdig.add_argument("--task-id", default="", help="Optional task_id")
    p_vdig.add_argument("--trusted-controller-sha", default="", help="Trusted controller commit SHA")
    p_vdig.add_argument("--env-fingerprint", default="", help="Environment fingerprint string")
    p_vdig.add_argument("--dep-digests-json", default=None, help="Optional JSON object or list of dependency digests")
    p_vdig.add_argument("--ref", default="", help="Optional Git ref (default: working tree)")
    p_vdig.add_argument("--scope-paths", default="", help="Optional comma-separated scope paths for scoped digest")
    p_vdig.add_argument("--shared-contract-paths", default="", help="Optional comma-separated shared contract paths")
    p_vdig.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_ens = sub.add_parser("check-ensemble", help="Evaluate multi-party capability ensemble admission across 4 predicate dimensions")
    p_ens.add_argument("--from-json", required=True, help="Path to ensemble JSON file or inline JSON string")
    p_ens.add_argument("--use-repo-resources", action="store_true", help="Also check mutex resources from .agents/coordination.json")
    p_ens.add_argument("--owner", default="", help="Optional requester owner for mutex resource ownership check")
    p_ens.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_vart = sub.add_parser("verify-artifact", help="Dual-phase verification for controlled local or external large artifacts")
    p_vart.add_argument("--from-json", required=True, help="Path to evidence JSON file or inline JSON string")
    p_vart.add_argument("--phase", choices=["acceptance", "archive"], default="acceptance", help="Verification phase")
    p_vart.add_argument("--candidate-sha", default="", help="Expected candidate commit SHA")
    p_vart.add_argument("--run-id", default="", help="Expected native run_id")
    p_vart.add_argument("--run-attempt", type=int, default=None, help="Expected native run_attempt")
    p_vart.add_argument("--env-fingerprint", default="", help="Expected environment fingerprint")
    p_vart.add_argument("--sealed", action="store_true", default=None, help="Mark artifact as sealed in immutable ACCEPTANCE.json/RELEASE.json")
    p_vart.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_rh = sub.add_parser("record-run-handle", help="Persist an isolated exploration native Run Handle under .agents/research/run-handles/")
    p_rh.add_argument("--from-json", default=None, help="Path to Run Handle JSON file or inline JSON string")
    p_rh.add_argument("--handle-id", default="", help="Optional explicit handle ID")
    p_rh.add_argument("--branch", default="", help="Isolated exploration branch (research/*, probe/*, exp/*)")
    p_rh.add_argument("--commit-sha", default="", help="Immutable commit SHA")
    p_rh.add_argument("--provider", default="ci_runner", help="Source provider (e.g. github_actions, gitea_actions, local_sandbox)")
    p_rh.add_argument("--run-id", default="", help="Native run ID")
    p_rh.add_argument("--run-attempt", type=int, default=1, help="Native run attempt (>= 1)")
    p_rh.add_argument("--workflow-ref", default="", help="Optional workflow/job reference")
    p_rh.add_argument("--env-fingerprint", default="", help="Optional environment fingerprint")
    p_rh.add_argument("--summary", default="", help="Optional concise summary")
    p_rh.add_argument("--goal-id", default="", help="Optional read-only goal reference")
    p_rh.add_argument("--task-id", default="", help="Optional read-only task reference")
    p_rh.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_lrh = sub.add_parser("list-run-handles", help="List persisted isolated exploration Run Handles")
    p_lrh.add_argument("--handle-id", default=None, help="Filter by handle_id")
    p_lrh.add_argument("--branch", default=None, help="Filter by branch")
    p_lrh.add_argument("--run-id", default=None, help="Filter by run_id")
    p_lrh.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_brk = sub.add_parser("check-breaker", help="Evaluate progress-aware adaptive circuit breaker (no fixed round cap)")
    p_brk.add_argument("--from-json", required=True, help="Path to breaker attempts/budgets JSON file or inline JSON string")
    p_brk.add_argument("--max-cost-units", type=float, default=None, help="Optional cost_units budget ceiling")
    p_brk.add_argument("--max-wall-seconds", type=float, default=None, help="Optional wall_seconds budget ceiling")
    p_brk.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_cu = sub.add_parser("claim-unit", help="Claim a per-work-unit lease in .agents/coordination.json")
    p_cu.add_argument("--goal", "--goal-id", required=True, dest="goal_id", help="Goal ID")
    p_cu.add_argument("--task-id", required=True, help="Task ID")
    p_cu.add_argument("--owner", required=True, help="Worker/Driver owner identity")
    p_cu.add_argument("--ttl-minutes", type=int, default=30, help="Lease TTL in minutes")
    p_cu.add_argument("--resources", default="", help="Comma-separated mutex resource names")
    p_cu.add_argument("--expected-fencing-token", type=int, default=None, help="Expected coordination fencing_token")
    p_cu.add_argument("--remote", default="", help="Optional Git remote for authoritative non-force CAS push")
    p_cu.add_argument("--branch", default="", help="Optional Git branch for authoritative non-force CAS push")
    p_cu.add_argument("--max-cas-retries", type=int, default=5, help="Max retries on benign sibling CAS contention")
    p_cu.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_ru = sub.add_parser("release-unit", help="Release a claimed per-work-unit lease in .agents/coordination.json")
    p_ru.add_argument("--goal", "--goal-id", required=True, dest="goal_id", help="Goal ID")
    p_ru.add_argument("--task-id", required=True, help="Task ID")
    p_ru.add_argument("--owner", required=True, help="Lease owner")
    p_ru.add_argument("--lease-epoch", type=int, default=None, help="Expected active lease_epoch")
    p_ru.add_argument("--remote", default="", help="Optional Git remote for authoritative non-force CAS push")
    p_ru.add_argument("--branch", default="", help="Optional Git branch for authoritative non-force CAS push")
    p_ru.add_argument("--reason", default="", help="Optional release reason")
    p_ru.add_argument("--max-cas-retries", type=int, default=5, help="Max retries on benign sibling CAS contention")
    p_ru.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_rl = sub.add_parser("renew-lease", help="Renew an active per-work-unit lease")
    p_rl.add_argument("--goal", "--goal-id", required=True, dest="goal_id", help="Goal ID")
    p_rl.add_argument("--task-id", required=True, help="Task ID")
    p_rl.add_argument("--owner", required=True, help="Lease owner")
    p_rl.add_argument("--lease-epoch", type=int, required=True, help="Active lease_epoch")
    p_rl.add_argument("--ttl-minutes", type=int, default=30, help="New TTL in minutes")
    p_rl.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_su = sub.add_parser("seal-unit", help="Seal an active per-work-unit lease and release mutex resources")
    p_su.add_argument("--goal", "--goal-id", required=True, dest="goal_id", help="Goal ID")
    p_su.add_argument("--task-id", required=True, help="Task ID")
    p_su.add_argument("--owner", required=True, help="Lease owner")
    p_su.add_argument("--lease-epoch", type=int, required=True, help="Active lease_epoch")
    p_su.add_argument("--artifact-id", default="", help="Optional producer artifact ID")
    p_su.add_argument("--artifact-digest", default="", help="Optional producer artifact SHA-256 digest")
    p_su.add_argument("--verification-digest", default="", help="Optional verification_input_digest")
    p_su.add_argument("--plan-revision", type=int, default=None, help="Expected plan_revision")
    p_su.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_pa = sub.add_parser("publish-artifact", help="Publish an authoritatively verified producer artifact")
    p_pa.add_argument("--goal", "--goal-id", required=True, dest="goal_id", help="Goal ID")
    p_pa.add_argument("--producer-task", "--task-id", required=True, dest="producer_task", help="Producer task ID")
    p_pa.add_argument("--artifact-id", required=True, help="Artifact ID")
    p_pa.add_argument("--artifact-digest", default="", help="Authoritative SHA-256 digest (optional if --artifact-path is given)")
    p_pa.add_argument("--artifact-path", default="", help="Path to real artifact file; Forge computes SHA-256, candidate_sha, and verification_input_digest")
    p_pa.add_argument("--verified-by", default="", help="Verifier identity")
    p_pa.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_ia = sub.add_parser("invalidate-artifact", help="Invalidate a producer artifact and atomically freeze downstream units")
    p_ia.add_argument("--goal", "--goal-id", required=True, dest="goal_id", help="Goal ID")
    p_ia.add_argument("--producer-task", "--task-id", required=True, dest="producer_task", help="Producer task ID")
    p_ia.add_argument("--artifact-id", required=True, help="Artifact ID")
    p_ia.add_argument("--reason", default="", help="Invalidation reason")
    p_ia.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_pr = sub.add_parser("plan-revision", help="Atomically increment plan_revision and flag older sealed leases for re-verification")
    p_pr.add_argument("--goal", "--goal-id", required=True, dest="goal_id", help="Goal ID")
    p_pr.add_argument("--reason", required=True, help="Reason for plan revision")
    p_pr.add_argument("--expected-revision", type=int, default=None, help="Expected current plan_revision")
    p_pr.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_iu = sub.add_parser(
        "integrate-unit",
        help="Optimistic prepare + verification_input_digest equivalence CAS integration",
    )
    p_iu.add_argument("--goal", "--goal-id", required=True, dest="goal_id", help="Goal ID")
    p_iu.add_argument("--task-id", required=True, help="Task ID")
    p_iu.add_argument("--owner", required=True, help="Lease owner")
    p_iu.add_argument("--lease-epoch", type=int, default=None, help="Active lease_epoch (auto-resolved if omitted)")
    p_iu.add_argument("--tx-id", default="", help="Idempotent transaction ID (auto-generated if omitted)")
    p_iu.add_argument("--base-digest", default="", help="Base verification_input_digest (computed from Git tree when --remote/--branch given)")
    p_iu.add_argument("--current-digest", default="", help="Current verification_input_digest (computed from Git tree when --remote/--branch given)")
    p_iu.add_argument("--worktree", default="", help="Worker worktree path for real Git-backed CAS integration")
    p_iu.add_argument("--remote", default="", help="Git remote name for real Git-backed CAS integration")
    p_iu.add_argument("--branch", default="", help="Git branch name for real Git-backed CAS integration")
    p_iu.add_argument("--worker-commit", default="", help="Optional explicit worker commit SHA to integrate")
    p_iu.add_argument("--product-changed-files", default="", help="Comma-separated changed product files")
    p_iu.add_argument("--contract-changed-files", default="", help="Comma-separated changed contract files")
    p_iu.add_argument("--shared-contracts", default="", help="Comma-separated shared contract IDs touched by unit")
    p_iu.add_argument("--sibling-changed-files", default="", help="Comma-separated changed sibling files")
    p_iu.add_argument("--sibling-shared-contracts", default="", help="Comma-separated shared contract IDs touched by sibling")
    p_iu.add_argument("--max-cas-retries", type=int, default=2, help="Fairness promotion retry threshold")
    p_iu.add_argument("--expected-fencing-token", type=int, default=None, help="Expected fencing_token for CAS check")
    p_iu.add_argument("--plan-revision", type=int, default=None, help="Expected plan_revision")
    p_iu.add_argument("--degradation-threshold", type=int, default=2, help="Consecutive identical conflicts before serial degradation")
    p_iu.add_argument("--cas-contention", action="store_true", help="Signal CAS contention for fair queue aging")
    p_iu.add_argument("--scope-paths", default="", help="Comma-separated unit write_scope/read_deps paths for scoped verification reuse")
    p_iu.add_argument("--shared-contract-paths", default="", help="Optional comma-separated shared contract paths")
    p_iu.add_argument("--base-scoped-digest", default="", help="Optional scoped digest computed at verified base SHA")
    p_iu.add_argument("--current-scoped-digest", default="", help="Optional scoped digest computed at current base SHA")
    p_iu.add_argument("--verified-base-sha", default="", help="Optional explicit verified base commit SHA")
    p_iu.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_ctx = sub.add_parser(
        "confirm-tx",
        help="Check committed_tx_ids for idempotent crash recovery and reconcile lingering leases",
    )
    p_ctx.add_argument("--tx-id", required=True, help="Transaction ID to confirm")
    p_ctx.add_argument("--goal", "--goal-id", default="", dest="goal_id", help="Optional Goal ID")
    p_ctx.add_argument("--task-id", default="", help="Optional Task ID")
    p_ctx.add_argument("--remote", default="", help="Optional Git remote to fetch and inspect committed_tx_ids")
    p_ctx.add_argument("--branch", default="", help="Optional Git branch to fetch and inspect committed_tx_ids")
    p_ctx.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_cc = sub.add_parser(
        "classify-conflict",
        help="Classify file/contract overlap vs benign coordination churn and optionally record degradation",
    )
    p_cc.add_argument("--product-changed-files", "--unit-files", default="", dest="product_changed_files", help="Comma-separated unit changed files")
    p_cc.add_argument("--contract-changed-files", default="", help="Comma-separated contract changed files")
    p_cc.add_argument("--shared-contracts", default="", help="Comma-separated unit shared contract IDs")
    p_cc.add_argument("--sibling-changed-files", "--sibling-files", default="", dest="sibling_changed_files", help="Comma-separated sibling changed files")
    p_cc.add_argument("--sibling-shared-contracts", default="", help="Comma-separated sibling shared contract IDs")
    p_cc.add_argument("--goal", default="", dest="goal_id", help="Optional Goal ID when recording conflict")
    p_cc.add_argument("--task-id", default="", help="Optional Task ID when recording conflict")
    p_cc.add_argument("--owner", default="", help="Optional owner when recording conflict")
    p_cc.add_argument("--record", action="store_true", help="Record conflict into coordination.json and auto-degrade on repeated causes")
    p_cc.add_argument("--degradation-threshold", type=int, default=2, help="Consecutive identical conflicts before serial degradation")
    p_cc.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_rg = sub.add_parser(
        "register-goal",
        help="Register or update a concurrent or umbrella-grouped Goal in .agents/coordination.json",
    )
    p_rg.add_argument("--goal", required=True, dest="goal_id", help="Goal ID")
    p_rg.add_argument("--umbrella-ref", default=None, help="Optional shared umbrella_ref ID")
    p_rg.add_argument("--status", default="ACTIVE", help="Goal status (ACTIVE, ACCEPTED, COMPLETED, HALTED, PAUSED, ARCHIVED)")
    p_rg.add_argument("--obligations-required", default=None, help="Comma-separated REQUIRED obligation IDs")
    p_rg.add_argument("--obligations-accepted", default=None, help="Comma-separated ACCEPTED obligation IDs")
    p_rg.add_argument("--goal-dir", default=None, help="Optional relative goal directory override")
    p_rg.add_argument("--commits", default=None, help="Comma-separated commit SHAs associated with this goal")
    p_rg.add_argument("--no-init-dir", action="store_true", help="Do not initialize .agents/goals/<goal_id>/ directory metadata")
    p_rg.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_nm = sub.add_parser(
        "next-multigoal",
        help="Evaluate all ACTIVE goals (independent or shared umbrella_ref) for auto-continuation",
    )
    p_nm.add_argument("--umbrella-ref", default=None, help="Optional umbrella_ref filter")
    p_nm.add_argument("--capabilities", default="", help="Comma-separated local capabilities")
    p_nm.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_cu_umb = sub.add_parser(
        "check-umbrella",
        help="Verify all REQUIRED obligations across member goals and integrated candidate acceptance under umbrella_ref",
    )
    p_cu_umb.add_argument("--umbrella-ref", required=True, help="Umbrella reference ID")
    p_cu_umb.add_argument("--candidate-sha", default="", help="Optional expected integrated candidate commit SHA")
    p_cu_umb.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_rua = sub.add_parser(
        "record-umbrella-acceptance",
        help="Record verified integrated candidate acceptance for an umbrella_ref",
    )
    p_rua.add_argument("--umbrella-ref", required=True, help="Umbrella reference ID")
    p_rua.add_argument("--candidate-sha", required=True, help="Verified integrated candidate commit SHA")
    p_rua.add_argument("--verified-by", default="", help="Verifier identity")
    p_rua.add_argument("--notes", default="", help="Optional verification notes")
    p_rua.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_crg = sub.add_parser(
        "check-release-gate",
        help="Anti-piggyback release gate rejecting unaccepted goals on shared integration branches (UNACCEPTED_GOAL_PIGGYBACK)",
    )
    p_crg.add_argument("--target-goals", required=True, help="Comma-separated target goal IDs being released")
    p_crg.add_argument("--branch-goals", default="", help="Comma-separated goal IDs present on the candidate branch (inferred if omitted)")
    p_crg.add_argument("--candidate-sha", default="", help="Optional release candidate commit SHA")
    p_crg.add_argument("--candidate-reverified", action="store_true", help="Confirm clean independent candidate passed full re-verification")
    p_crg.add_argument("--extract-clean-branch", default="", help="Extract an independent clean release candidate branch excluding unaccepted goals")
    p_crg.add_argument("--base-ref", default="main", help="Base ref for --extract-clean-branch (default: main)")
    p_crg.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_sgb = sub.add_parser("start-goal-branch", help="Create or recover an on-demand dev/goal/<goal_id> branch from main")
    p_sgb.add_argument("--goal", required=True, dest="goal_id")
    p_sgb.add_argument("--base-branch", default="main")
    p_sgb.add_argument("--remote", default="origin")
    p_sgb.add_argument("--worktree", default="")
    p_sgb.add_argument("--json", action="store_true", dest="as_json")

    p_vld = sub.add_parser("verify-landed-delivery", help="Verify post-merge actual default-branch ancestry and neutrality for a landed Goal delivery")
    p_vld.add_argument("--repo-root", default=argparse.SUPPRESS, help="Repository root path (defaults to repository root).")
    p_vld.add_argument("--goal", "--goal-id", dest="goal_id", required=True, help="Goal ID to verify.")
    p_vld.add_argument("--base-ref", default="main", help="Actual default branch/ref to check (default: main).")
    p_vld.add_argument("--projection-ref", default="", help="Optional delivery projection commit SHA/ref.")
    p_vld.add_argument("--candidate-ref", default="", help="Optional source candidate commit SHA/ref.")
    p_vld.add_argument("--json", dest="as_json", action="store_true", help="Emit unified JSON output.")

    p_cgb = sub.add_parser("cleanup-goal-branch", help="Guarded cleanup of a delivered and archived dev/goal/<goal_id> branch")
    p_cgb.add_argument("--repo-root", default=argparse.SUPPRESS, help="Repository root path (defaults to repository root).")
    p_cgb.add_argument("--goal", required=True, dest="goal_id")
    p_cgb.add_argument("--base-branch", default="main")
    p_cgb.add_argument("--remote", default="origin")
    p_cgb.add_argument("--expected-remote-sha", default="")
    p_cgb.add_argument("--worktree", default="")
    p_cgb.add_argument("--projection-ref", default="", help="Optional delivery projection commit SHA/ref.")
    p_cgb.add_argument("--allow-legacy-non-projection", action="store_true", help="Allow cleanup only for genuine legacy non-projection goals without any projection ref.")
    p_cgb.add_argument("--json", action="store_true", dest="as_json")

    p_pg = sub.add_parser("pause-goal", help="Explicitly pause an ACTIVE Goal and revoke active leases")
    p_pg.add_argument("--goal", required=True, dest="goal_id")
    p_pg.add_argument("--reason", default="")
    p_pg.add_argument("--json", action="store_true", dest="as_json")

    p_rg = sub.add_parser("resume-goal", help="Explicitly resume a PAUSED Goal when current slot is free")
    p_rg.add_argument("--goal", required=True, dest="goal_id")
    p_rg.add_argument("--json", action="store_true", dest="as_json")

    p_bdp = sub.add_parser("build-delivery-projection", help="Build programmatic trusted delivery projection commit P from (M, C)")
    p_bdp.add_argument("--goal", required=True, dest="goal_id")
    p_bdp.add_argument("--base-ref", default="main")
    p_bdp.add_argument("--source-ref", default="HEAD")
    p_bdp.add_argument("--source-branch", default="")
    p_bdp.add_argument("--projection-branch", default="")
    p_bdp.add_argument("--no-archive", action="store_true")
    p_bdp.add_argument("--json", action="store_true", dest="as_json")

    p_vdp = sub.add_parser("verify-delivery-projection", help="Verify a Forge trusted delivery projection commit P")
    p_vdp.add_argument("--projection-ref", required=True)
    p_vdp.add_argument("--expected-base-ref", default="")
    p_vdp.add_argument("--expected-goal", default="")
    p_vdp.add_argument("--json", action="store_true", dest="as_json")

    p_cn = sub.add_parser("check-neutral", help="Verify a default-branch ref tree contains no live Goal state or active leases")
    p_cn.add_argument("--ref", default="HEAD")
    p_cn.add_argument("--json", action="store_true", dest="as_json")

    p_sync = sub.add_parser("sync-goal-branch", help="Deterministically sync an active Goal branch with latest main")
    p_sync.add_argument("--goal", required=True, dest="goal_id")
    p_sync.add_argument("--main-ref", default="origin/main")
    p_sync.add_argument("--remote", default="origin")
    p_sync.add_argument("--json", action="store_true", dest="as_json")

    p_ldp = sub.add_parser("land-delivery-projection", help="Conditionally land verified projection P onto main via strict CAS")
    p_ldp.add_argument("--projection-ref", required=True)
    p_ldp.add_argument("--target-branch", default="main")
    p_ldp.add_argument("--expected-base-sha", required=True)
    p_ldp.add_argument("--remote", default="origin")
    p_ldp.add_argument("--json", action="store_true", dest="as_json")

    p_agm = sub.add_parser("archive-goal-main", help="Idempotent archive-only follow-up sync onto main")
    p_agm.add_argument("--goal", required=True, dest="goal_id")
    p_agm.add_argument("--source-ref", default="HEAD")
    p_agm.add_argument("--target-branch", default="main")
    p_agm.add_argument("--expected-base-sha", default="")
    p_agm.add_argument("--remote", default="origin")
    p_agm.add_argument("--json", action="store_true", dest="as_json")

    sub_action = _augment_subcommand_contracts(parser)
    if "--schema" in argv and sub_action is not None:
        schema_cmd = _detect_command_token(argv, sub_action.choices)
        if schema_cmd and schema_cmd != "init-goal":
            print(json.dumps(_schema_for_subparser(schema_cmd, sub_action.choices[schema_cmd]), ensure_ascii=False, indent=2))
            return 0

    args = parser.parse_args(argv)
    json_flag = bool(getattr(args, "as_json", False) or getattr(args, "json_output", False))
    if hasattr(args, "as_json"):
        args.as_json = json_flag
    repo_root = Path(args.repo_root).resolve()

    if args.cmd == "revise-goal":
        from . import intent_control as _ic_cli

        gid = str(args.goal or "").strip()
        if not gid:
            coord = coordination.load_coordination(repo_root)
            for g, meta in (coord.get("active_goals") or {}).items():
                if isinstance(meta, dict) and str(meta.get("status") or "").upper() == "ACTIVE":
                    gid = str(g)
                    break
        if not gid:
            return _emit_cli_failure(
                "No active Goal found to revise.",
                error_code="NO_ACTIVE_GOAL",
                hint="Run `proto.py status --json` or pass `--goal <GOAL_ID>`.",
            )
        out = _ic_cli.revise_goal_intent(
            repo_root,
            gid,
            correction=args.correction,
            actor=args.actor,
            affected_tasks=args.affected_task,
            invalidate_evidence=args.invalidate_evidence,
            authorization_change=args.authorization_change,
        )
        if json_flag:
            print(json.dumps(out, indent=2, ensure_ascii=False))
        else:
            print(f"[proto] Revised Goal {gid} -> goal_revision={out['goal_revision']} (fencing_token={out['fencing_token']})")
        return 0
    if args.cmd == "status":
        caps = _PROTO._parse_capabilities(args.capabilities)
        if getattr(args, "brief", False) or getattr(args, "html", False):
            if __package__:
                from . import report_ops as _report_ops
            else:
                _report_ops = _load_sibling("report_ops")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = _PROTO.cmd_status(repo_root, capabilities=caps, as_json=True)
            base_status = json.loads(buf.getvalue()) if buf.getvalue().strip() else {}
            report_data = _report_ops.build_status_report_data(repo_root, base_status=base_status)
            branch_ok = bool((report_data.get("branch") or {}).get("ok", rc == 0))
            if args.html:
                if args.out:
                    out_path = Path(args.out)
                    if not out_path.is_absolute():
                        out_path = repo_root / out_path
                    _report_ops.write_status_html(report_data, out_path)
                    if args.as_json:
                        print(json.dumps({"ok": True, "branch_ok": branch_ok, "html_path": str(out_path), "report": report_data}, ensure_ascii=False, indent=2))
                    else:
                        print(f"[forge:status] HTML report written to {out_path}")
                else:
                    print(_report_ops.render_status_html(report_data), end="")
            else:
                if args.as_json:
                    print(json.dumps(report_data, ensure_ascii=False, indent=2))
                else:
                    print(_report_ops.render_status_brief(report_data), end="")
            return 0
        rc = _PROTO.cmd_status(repo_root, capabilities=caps, as_json=args.as_json)
        return 0 if args.as_json else rc

    if args.cmd == "recover-preclaim":
        return _PROTO.cmd_recover_preclaim(repo_root, workspace_mode=args.mode, as_json=args.as_json)

    if args.cmd == "next":
        res = _PROTO.compute_next(
            repo_root,
            capabilities=_PROTO._parse_capabilities(args.capabilities),
            allow_any_branch=args.allow_any_branch,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(
                f"[proto] decision={res['decision']} task={res.get('task_id', '-')} "
                f"{res.get('reason', '')}"
            )
        return 0 if res["decision"] != "ERROR" else 1

    if args.cmd == "dispatch":
        return _PROTO.cmd_dispatch(
            repo_root,
            owner=args.owner,
            capabilities=_PROTO._parse_capabilities(args.capabilities),
            harness=args.harness,
            adapter=args.adapter,
            inputs_file=args.inputs_file,
            fetch_github=args.fetch_github,
            as_json=args.as_json,
            allow_any_branch=args.allow_any_branch,
            fixed_owner=args.fixed_owner,
            driver_managed=args.driver_managed,
        )

    if args.cmd == "lock":
        return _PROTO.cmd_lock(
            repo_root,
            owner=args.owner,
            task_id=args.task_id,
            capabilities=_PROTO._parse_capabilities(args.capabilities),
            expected_epoch=args.expected_epoch,
            write_commit_msg=Path(args.write_commit_msg) if args.write_commit_msg else None,
        )

    if args.cmd == "run-verify":
        return _PROTO.cmd_run_verify(
            repo_root,
            task_id=args.task_id,
            allow_reuse=not args.no_reuse,
            as_json=args.as_json,
        )

    if args.cmd == "unlock":
        return _PROTO.cmd_unlock(
            repo_root,
            write_commit_msg=Path(args.write_commit_msg) if args.write_commit_msg else None,
            require_verify_proof=args.require_verify_proof,
        )

    if args.cmd == "check":
        errs = _PROTO.check_invariants(
            repo_root,
            strict_lock=args.strict_lock,
            strict_soft_caps=args.strict_soft_caps,
            require_release=args.require_release,
            allow_pending_release_task=args.allow_pending_release_task,
            require_verify_proof=args.require_verify_proof,
        )
        stale_receipts = _PROTO._detect_stale_receipts(repo_root) if (args.stale_receipts or args.as_json) else []
        if args.as_json:
            print(
                json.dumps(
                    {
                        "ok": not errs,
                        "errors": errs,
                        "stale_receipts": stale_receipts,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1 if errs else 0
        if errs:
            print("[proto] FAIL: Protocol state invariant violations:")
            for e in errs:
                print(f"  - {e}")
            return 1
        if args.stale_receipts and stale_receipts:
            print(f"[proto] WARN: {len(stale_receipts)} stale verify receipt(s) detected:")
            for sr in stale_receipts:
                print(f"  - {sr['task_id']} ({sr['status']}): {'; '.join(sr['reasons'])}")
        print("[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.")
        return 0

    if args.cmd == "activate-goal":
        return _PROTO.cmd_activate_goal(
            repo_root,
            goal_id=args.goal_id,
            authorization_ref=args.authorization_ref,
            as_json=args.as_json,
        )

    if args.cmd == "plan-update":
        return _PROTO.cmd_plan_update(
            repo_root,
            from_json=Path(args.from_json),
            goal_id=args.goal_id,
            reason=args.reason,
            in_lease=bool(getattr(args, "in_lease", False)),
            lease_owner=str(getattr(args, "owner", "") or ""),
            expected_epoch=getattr(args, "expected_epoch", None),
            as_json=args.as_json,
        )

    if args.cmd == "verify-history":
        problems = _PROTO.verify_history(
            repo_root, args.base_ref, args.head_ref,
            require_reviewed_baseline=not args.allow_pending_review,
        )
        if json_flag:
            print(json.dumps({"ok": not problems, "errors": problems, "problems": problems, "base_ref": args.base_ref, "head_ref": args.head_ref}, ensure_ascii=False, indent=2))
            return int(bool(problems))
        for problem in problems:
            print(f"[proto] FAIL: {problem}")
        if not problems:
            print("[proto] OK: Proposed history passed its turn-level guardrails.")
        return int(bool(problems))

    if args.cmd == "verify-diff":
        errs = _PROTO.verify_diff(
            repo_root,
            base_ref=args.base_ref,
            task_id=args.task_id,
            strict_scope=args.strict_scope,
        )
        if json_flag:
            print(json.dumps({"ok": not errs, "errors": errs, "base_ref": args.base_ref, "task_id": args.task_id}, ensure_ascii=False, indent=2))
            return 1 if errs else 0
        if errs:
            print("[proto] FAIL: Transition/scope guardrail violations:")
            for e in errs:
                print(f"  - {e}")
            return 1
        print("[proto] OK: Diff transition guardrails passed.")
        return 0

    if args.cmd == "archive":
        return _PROTO.cmd_archive(
            repo_root,
            goal_id=args.goal_id,
            archive_name=args.archive_name,
            force_incomplete=args.force_incomplete,
            reason=args.reason,
            write_commit_msg=Path(args.write_commit_msg) if args.write_commit_msg else None,
            dry_run=args.dry_run,
        )

    if args.cmd == "init-goal":
        if getattr(args, "schema", False):
            print(json.dumps(_PROTO._INIT_GOAL_SPEC_SCHEMA_EXAMPLE, ensure_ascii=False, indent=2))
            return 0
        if not args.from_json:
            print("[proto] FAIL: --from-json <spec.json> is required.")
            print(_PROTO._INIT_GOAL_SCHEMA_HINT)
            return 1
        return _PROTO.cmd_init_goal(
            repo_root,
            from_json=Path(args.from_json),
            acceptance_mode=args.acceptance_mode,
            strict_disjoint=args.strict_disjoint,
            unlock=args.unlock,
            force_skip_kickoff_review=bool(args.force_skip_kickoff_review),
            write_commit_msg=Path(args.write_commit_msg) if args.write_commit_msg else None,
            dry_run=args.dry_run,
            scaffold_acceptance=bool(getattr(args, "scaffold_acceptance", False)),
            check_release_ancestor=bool(getattr(args, "check_release_ancestor", False)),
        )

    if args.cmd == "project-decide":
        res = _PROTO.compute_project_decision(
            repo_root,
            capabilities=_PROTO._parse_capabilities(args.capabilities),
            pending_inputs_count=args.pending_inputs_count,
            inputs_file=args.inputs_file,
            fetch_github=args.fetch_github,
            allow_any_branch=args.allow_any_branch,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] project_action={res['project_action']} mode={res['mode']} {res.get('reason', '')}")
        return 1 if res["project_action"] in {"WRONG_BRANCH", "ERROR"} else 0

    if args.cmd == "discover-inputs":
        res = _PROTO.discover_inputs(
            repo_root,
            inputs_file=args.inputs_file,
            fetch_github=args.fetch_github,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            c = res["counts"]
            print(
                f"[proto] discover-inputs total={c['total']} actionable={c['actionable']} "
                f"new={c['new']} updated={c['updated']} unchanged={c['unchanged']} disallowed={c['disallowed']}"
            )
            for err in res.get("errors") or []:
                print(f"[proto] WARN: discover-inputs error: {err}")
        return 0

    if args.cmd == "project-state":
        payload = {"project_policy": _PROTO._load_project_policy(repo_root), "project_state": _PROTO.load_project_state(repo_root)}
        if args.as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] mode={payload['project_policy']['mode']} sources={len(payload['project_state']['sources'])} writebacks={len(payload['project_state']['pending_writebacks'])}")
        return 0

    if args.cmd == "triage-input":
        return _PROTO.cmd_triage_input(
            repo_root,
            source_id=args.source_id,
            source_type=args.source_type,
            revision=args.revision,
            disposition=args.disposition,
            source_ref=args.source_ref,
            candidate=args.candidate,
            goal_id=args.goal_id,
            rationale=args.rationale,
            as_json=args.as_json,
        )

    if args.cmd == "record-writeback":
        return _PROTO.cmd_record_writeback(
            repo_root,
            wb_id=args.wb_id,
            source_id=args.source_id,
            goal_id=args.goal_id,
            candidate=args.candidate,
            delivery_state=args.delivery_state,
            status=args.status,
            source_ref=args.source_ref,
            error=args.error,
            as_json=args.as_json,
        )

    if args.cmd == "execute-writeback":
        return _PROTO.cmd_execute_writeback(
            repo_root,
            wb_id=args.wb_id,
            body=args.body,
            sink=args.sink,
            source_id=args.source_id,
            source_ref=args.source_ref,
            goal_id=args.goal_id,
            candidate=args.candidate,
            delivery_state=args.delivery_state,
            persist_intent=args.persist_intent,
            dry_run=args.dry_run,
            as_json=args.as_json,
        )

    if args.cmd == "run-auto":
        return _PROTO.cmd_run_auto(
            repo_root,
            owner=args.owner,
            inputs_file=args.inputs_file,
            fetch_github=args.fetch_github,
            allow_any_branch=args.allow_any_branch,
            dry_run=args.dry_run,
            apply=args.apply,
            push=args.push,
            as_json=args.as_json,
        )

    if args.cmd == "snapshot-state":
        return _PROTO.cmd_snapshot_state(repo_root, as_json=args.as_json)

    if args.cmd == "check-harness-context":
        return _PROTO.cmd_check_harness_context(repo_root)

    if args.cmd == "verify-progress":
        return _PROTO.cmd_verify_progress(
            repo_root,
            before_json=args.before_json,
            require_remote=args.require_remote,
            task_id=args.task_id,
            owner=args.owner,
            as_json=args.as_json,
        )

    if args.cmd == "configure":
        return _PROTO.cmd_configure(
            repo_root,
            mode=args.mode,
            github_repo=args.github_repo,
            enable_github=args.enable_github,
            authorization_ref=args.authorization_ref,
            stop=args.stop,
            resume=args.resume,
            revoke=args.revoke,
            max_goals=args.max_goals,
            dry_run=args.dry_run,
            as_json=args.as_json,
        )

    if args.cmd == "probe-capabilities":
        return _PROTO.cmd_probe_capabilities(
            repo_root,
            as_json=args.as_json,
            check_remote=not args.no_remote,
            verify_harness=bool(getattr(args, "verify_harness", False)),
        )

    if args.cmd == "record-review":
        return _PROTO.cmd_record_review(
            repo_root,
            task_id=args.task_id,
            node=args.node,
            commit=args.commit,
            summary=args.summary,
            raw_findings=args.finding,
            findings_json=args.findings_json,
            required_obligations_passed=not args.required_obligations_failed,
            raw_quality_dimensions=args.quality_dimension,
            quality_dimensions_json=args.quality_dimensions_json,
            epoch=args.epoch,
            as_json=args.as_json,
        )

    if args.cmd == "metrics":
        return _PROTO.cmd_metrics(
            repo_root,
            progress_file=args.progress_file,
            tasks_file=args.tasks_file,
            driver_log=args.driver_log,
            as_json=args.as_json,
        )

    if args.cmd == "classify-failure":
        return _PROTO.cmd_classify_failure(
            message=args.message,
            exit_code=args.exit_code,
            context=args.context,
            as_json=args.as_json,
        )

    if args.cmd == "record-research":
        return _PROTO.cmd_record_research(
            repo_root,
            from_json=args.from_json,
            append_decision=not args.no_decision,
            as_json=args.as_json,
        )

    if args.cmd == "check-research-freshness":
        return _PROTO.cmd_check_research_freshness(
            repo_root,
            record_id=args.record_id,
            platform_changes_raw=args.platform_change,
            counterexamples_json=args.counterexample_json,
            network_status=args.network_status,
            fail_on_stale=args.fail_on_stale,
            as_json=args.as_json,
        )

    if args.cmd == "inspect-authority":
        return _PROTO.cmd_inspect_authority(repo_root, remote=args.remote, as_json=args.as_json)

    if args.cmd == "setup-bare-guard":
        return _PROTO.cmd_setup_bare_guard(
            repo_root,
            bare_repo=args.bare_repo,
            default_branch=args.default_branch,
            as_json=args.as_json,
        )

    if args.cmd == "integrate-bare":
        return _PROTO.cmd_integrate_bare(
            repo_root,
            bare_repo=args.bare_repo,
            source_ref=args.source_ref,
            target_branch=args.target_branch,
            expected_old_sha=args.expected_old_sha,
            as_json=args.as_json,
        )

    if args.cmd == "integrate-gitea":
        return _PROTO.cmd_integrate_gitea(
            repo_root,
            url=args.url,
            repo=args.repo,
            pr_number=args.pr_number,
            head_sha=args.head_sha,
            status_context=args.status_context,
            as_json=args.as_json,
        )

    if args.cmd == "deliver-result":
        rf = Path(args.result_file)
        if not rf.is_absolute():
            rf = repo_root / rf
        wcm = Path(args.write_commit_msg) if args.write_commit_msg else None
        return _PROTO.cmd_deliver_result(
            repo_root,
            result_file=rf,
            owner=args.owner,
            expected_epoch=args.expected_epoch,
            base_sha=args.base_sha,
            unit_mode=args.unit_mode,
            goal_id=args.goal_id,
            task_id=args.task_id,
            run_verify=not args.skip_verify,
            unlock=not args.no_unlock,
            write_commit_msg=wcm,
            as_json=args.as_json,
        )


    if args.cmd == "driver-begin":
        return _PROTO.cmd_driver_begin(
            repo_root,
            owner=args.owner,
            harness=args.harness,
            adapter=args.adapter,
            capabilities=_PROTO._parse_capabilities(args.capabilities),
            result_file=args.result_file,
            no_sync=args.no_sync,
            no_push=args.no_push,
            allow_any_branch=args.allow_any_branch,
            host_driver=args.host_driver,
            driver_session_id=args.driver_session_id,
            inline_prompt=args.inline_prompt,
            as_json=args.as_json,
        )

    if args.cmd == "driver-settle":
        return _PROTO.cmd_driver_settle(
            repo_root,
            result_file=args.result_file,
            owner=args.owner,
            expected_epoch=args.expected_epoch,
            base_sha=args.base_sha,
            goal_id=args.goal_id,
            task_id=args.task_id,
            unit_mode=args.unit_mode,
            no_verify=args.no_verify,
            no_push=args.no_push,
            as_json=args.as_json,
        )

    if args.cmd == "complete-release":
        wcm = Path(args.write_commit_msg) if args.write_commit_msg else None
        return _PROTO.cmd_complete_release(
            repo_root,
            goal_id=args.goal_id,
            merge_sha=args.merge_sha,
            fetch=not args.no_fetch,
            write_commit_msg=wcm,
            as_json=args.as_json,
        )

    if args.cmd == "validate-external-source":
        return _PROTO.cmd_validate_external_source(
            input_file=args.input_file,
            text=args.text,
            locator=args.locator,
            trust_tier=args.trust_tier,
            as_json=args.as_json,
        )

    if args.cmd == "migrate-v05":
        return _PROTO.cmd_migrate_v05(
            repo_root,
            goal_id=args.goal_id,
            dry_run=args.dry_run,
            as_json=args.as_json,
        )

    if args.cmd == "verification-digest":
        return _PROTO.cmd_verification_digest(
            repo_root,
            goal_id=args.goal_id,
            task_id=args.task_id,
            trusted_controller_sha=args.trusted_controller_sha,
            env_fingerprint=args.env_fingerprint,
            dep_digests_json=args.dep_digests_json,
            ref=args.ref,
            scope_paths_raw=args.scope_paths,
            shared_contract_paths_raw=args.shared_contract_paths,
            as_json=args.as_json,
        )

    if args.cmd == "check-ensemble":
        return _PROTO.cmd_check_ensemble(
            repo_root,
            from_json=args.from_json,
            use_repo_resources=args.use_repo_resources,
            owner=args.owner,
            as_json=args.as_json,
        )

    if args.cmd == "verify-artifact":
        return _PROTO.cmd_verify_artifact(
            repo_root,
            from_json=args.from_json,
            phase=args.phase,
            candidate_sha=args.candidate_sha,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            env_fingerprint=args.env_fingerprint,
            sealed=args.sealed,
            as_json=args.as_json,
        )

    if args.cmd == "record-run-handle":
        return _PROTO.cmd_record_run_handle(
            repo_root,
            from_json=args.from_json,
            handle_id=args.handle_id,
            branch=args.branch,
            commit_sha=args.commit_sha,
            provider=args.provider,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            workflow_ref=args.workflow_ref,
            env_fingerprint=args.env_fingerprint,
            summary=args.summary,
            goal_id=args.goal_id,
            task_id=args.task_id,
            as_json=args.as_json,
        )

    if args.cmd == "list-run-handles":
        return _PROTO.cmd_list_run_handles(
            repo_root,
            handle_id=args.handle_id,
            branch=args.branch,
            run_id=args.run_id,
            as_json=args.as_json,
        )

    if args.cmd == "check-breaker":
        return _PROTO.cmd_check_breaker(
            from_json=args.from_json,
            max_cost_units=args.max_cost_units,
            max_wall_seconds=args.max_wall_seconds,
            as_json=args.as_json,
        )

    if args.cmd == "claim-unit":
        return _PROTO.cmd_claim_unit(
            repo_root,
            goal_id=args.goal_id,
            task_id=args.task_id,
            owner=args.owner,
            ttl_minutes=args.ttl_minutes,
            resources_raw=args.resources,
            expected_fencing_token=args.expected_fencing_token,
            remote=args.remote,
            branch=args.branch,
            max_cas_retries=args.max_cas_retries,
            as_json=args.as_json,
        )

    if args.cmd == "release-unit":
        return _PROTO.cmd_release_unit(
            repo_root,
            goal_id=args.goal_id,
            task_id=args.task_id,
            owner=args.owner,
            lease_epoch=args.lease_epoch,
            reason=args.reason,
            remote=args.remote,
            branch=args.branch,
            max_cas_retries=args.max_cas_retries,
            as_json=args.as_json,
        )

    if args.cmd == "renew-lease":
        return _PROTO.cmd_renew_lease(
            repo_root,
            goal_id=args.goal_id,
            task_id=args.task_id,
            owner=args.owner,
            lease_epoch=args.lease_epoch,
            ttl_minutes=args.ttl_minutes,
            as_json=args.as_json,
        )

    if args.cmd == "seal-unit":
        return _PROTO.cmd_seal_unit(
            repo_root,
            goal_id=args.goal_id,
            task_id=args.task_id,
            owner=args.owner,
            lease_epoch=args.lease_epoch,
            artifact_id=args.artifact_id,
            artifact_digest=args.artifact_digest,
            verification_digest=args.verification_digest,
            plan_revision=args.plan_revision,
            as_json=args.as_json,
        )

    if args.cmd == "publish-artifact":
        return _PROTO.cmd_publish_artifact(
            repo_root,
            goal_id=args.goal_id,
            producer_task=args.producer_task,
            artifact_id=args.artifact_id,
            artifact_digest=args.artifact_digest,
            artifact_path=args.artifact_path,
            verified_by=args.verified_by,
            as_json=args.as_json,
        )

    if args.cmd == "invalidate-artifact":
        return _PROTO.cmd_invalidate_artifact(
            repo_root,
            goal_id=args.goal_id,
            producer_task=args.producer_task,
            artifact_id=args.artifact_id,
            reason=args.reason,
            as_json=args.as_json,
        )

    if args.cmd == "plan-revision":
        return _PROTO.cmd_plan_revision(
            repo_root,
            goal_id=args.goal_id,
            reason=args.reason,
            expected_revision=args.expected_revision,
            as_json=args.as_json,
        )

    if args.cmd == "integrate-unit":
        return _PROTO.cmd_integrate_unit(
            repo_root,
            goal_id=args.goal_id,
            task_id=args.task_id,
            owner=args.owner,
            lease_epoch=args.lease_epoch,
            tx_id=args.tx_id,
            base_digest=args.base_digest,
            current_digest=args.current_digest,
            worktree=args.worktree,
            remote=args.remote,
            branch=args.branch,
            worker_commit=args.worker_commit,
            product_changed_files_raw=args.product_changed_files,
            contract_changed_files_raw=args.contract_changed_files,
            shared_contracts_raw=args.shared_contracts,
            sibling_changed_files_raw=args.sibling_changed_files,
            sibling_shared_contracts_raw=args.sibling_shared_contracts,
            max_cas_retries=args.max_cas_retries,
            expected_fencing_token=args.expected_fencing_token,
            plan_revision=args.plan_revision,
            degradation_threshold=args.degradation_threshold,
            cas_contention=args.cas_contention,
            scope_paths_raw=args.scope_paths,
            shared_contract_paths_raw=args.shared_contract_paths,
            base_scoped_digest=args.base_scoped_digest,
            current_scoped_digest=args.current_scoped_digest,
            verified_base_sha=args.verified_base_sha,
            as_json=args.as_json,
        )

    if args.cmd == "confirm-tx":
        return _PROTO.cmd_confirm_tx(
            repo_root,
            tx_id=args.tx_id,
            goal_id=args.goal_id,
            task_id=args.task_id,
            remote=args.remote,
            branch=args.branch,
            as_json=args.as_json,
        )

    if args.cmd == "classify-conflict":
        return _PROTO.cmd_classify_conflict(
            repo_root,
            product_changed_files_raw=args.product_changed_files,
            contract_changed_files_raw=args.contract_changed_files,
            shared_contracts_raw=args.shared_contracts,
            sibling_changed_files_raw=args.sibling_changed_files,
            sibling_shared_contracts_raw=args.sibling_shared_contracts,
            goal_id=args.goal_id,
            task_id=args.task_id,
            owner=args.owner,
            record=args.record,
            degradation_threshold=args.degradation_threshold,
            as_json=args.as_json,
        )

    if args.cmd == "register-goal":
        return _PROTO.cmd_register_goal(
            repo_root,
            goal_id=args.goal_id,
            umbrella_ref=args.umbrella_ref,
            status=args.status,
            obligations_required_raw=args.obligations_required,
            obligations_accepted_raw=args.obligations_accepted,
            goal_dir=args.goal_dir,
            goal_commits_raw=args.commits,
            init_dir=not args.no_init_dir,
            as_json=args.as_json,
        )

    if args.cmd == "next-multigoal":
        return _PROTO.cmd_next_multigoal(
            repo_root,
            umbrella_ref=args.umbrella_ref,
            capabilities=_PROTO._parse_capabilities(args.capabilities),
            as_json=args.as_json,
        )

    if args.cmd == "check-umbrella":
        return _PROTO.cmd_check_umbrella(
            repo_root,
            umbrella_ref=args.umbrella_ref,
            candidate_sha=args.candidate_sha,
            as_json=args.as_json,
        )

    if args.cmd == "record-umbrella-acceptance":
        return _PROTO.cmd_record_umbrella_acceptance(
            repo_root,
            umbrella_ref=args.umbrella_ref,
            candidate_sha=args.candidate_sha,
            verified_by=args.verified_by,
            notes=args.notes,
            as_json=args.as_json,
        )

    if args.cmd == "check-release-gate":
        return _PROTO.cmd_check_release_gate(
            repo_root,
            target_goals_raw=args.target_goals,
            branch_goals_raw=args.branch_goals,
            candidate_sha=args.candidate_sha,
            candidate_reverified=args.candidate_reverified,
            extract_clean_branch=args.extract_clean_branch,
            base_ref=args.base_ref,
            as_json=args.as_json,
        )

    def _emit_res(res: dict[str, Any], as_json: bool) -> int:
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            status = "OK" if res.get("ok") else f"FAIL ({res.get('code') or res.get('errors') or 'error'})"
            print(f"[proto] {status}: {res.get('message') or res.get('branch') or res.get('goal_id') or ''}")
        return 0 if res.get("ok") else 1

    if args.cmd == "start-goal-branch":
        return _emit_res(branch_ops.start_goal_branch(
            repo_root, args.goal_id, base_branch=args.base_branch, remote=args.remote,
            worktree_path=Path(args.worktree) if args.worktree else None,
        ), args.as_json)

    if args.cmd == "cleanup-goal-branch":
        return _emit_res(branch_ops.cleanup_goal_branch(
            repo_root, args.goal_id, base_branch=args.base_branch, remote=args.remote,
            expected_remote_sha=args.expected_remote_sha,
            worktree_path=Path(args.worktree) if args.worktree else None,
            projection_ref=args.projection_ref or None,
            allow_legacy_non_projection=bool(args.allow_legacy_non_projection),
        ), args.as_json)

    if args.cmd == "verify-landed-delivery":
        return _emit_res(branch_ops.verify_landed_delivery(
            repo_root, goal_id=args.goal_id, base_ref=args.base_ref, projection_ref=args.projection_ref,
            candidate_ref=args.candidate_ref), args.as_json)

    if args.cmd == "pause-goal":
        return _emit_res(coordination.pause_goal(repo_root, goal_id=args.goal_id, reason=args.reason), args.as_json)

    if args.cmd == "resume-goal":
        return _emit_res(coordination.resume_goal(repo_root, goal_id=args.goal_id), args.as_json)

    if args.cmd == "build-delivery-projection":
        return _emit_res(branch_ops.build_delivery_projection(
            repo_root, args.goal_id, base_ref=args.base_ref, source_ref=args.source_ref,
            source_branch=args.source_branch, projection_branch=args.projection_branch,
            archive_on_projection=not args.no_archive,
        ), args.as_json)

    if args.cmd == "verify-delivery-projection":
        return _emit_res(branch_ops.verify_delivery_projection(
            repo_root, args.projection_ref, expected_base_ref=args.expected_base_ref,
            expected_goal_id=args.expected_goal,
        ), args.as_json)

    if args.cmd == "check-neutral":
        return _emit_res(branch_ops.check_default_branch_neutral(
            repo_root, ref=args.ref,
        ), args.as_json)

    if args.cmd == "sync-goal-branch":
        return _emit_res(branch_ops.sync_goal_branch_with_main(
            repo_root, args.goal_id, main_ref=args.main_ref, remote=args.remote,
        ), args.as_json)

    if args.cmd == "land-delivery-projection":
        return _emit_res(branch_ops.conditional_land_projection(
            repo_root, args.projection_ref, target_branch=args.target_branch,
            expected_base_sha=args.expected_base_sha, remote=args.remote,
        ), args.as_json)

    if args.cmd == "archive-goal-main":
        return _emit_res(branch_ops.archive_goal_to_main(
            repo_root, args.goal_id, source_ref=args.source_ref, target_branch=args.target_branch,
            expected_base_sha=args.expected_base_sha, remote=args.remote,
        ), args.as_json)

    return 1
