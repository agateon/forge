"""Unified CLI schema registry, argument-error envelopes, and contract helpers (V6B2-C2)."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

_JSON_MODE = False

_ERROR_KEY_HINTS: dict[str, str] = {
    "ok": "Boolean success indicator for every JSON response.",
    "error": "Human-readable error message for failed commands.",
    "error_code": "Stable machine-readable failure code.",
    "errors": "List of validation or settlement errors.",
    "hint": "Corrective hint, usually pointing at --schema.",
    "command": "Invoked command name.",
    "schema_version": "Command schema contract version.",
}

_COMMAND_OUTPUT_KEYS: dict[str, list[str]] = {
    "status": ["ok", "branch", "goal_id", "lock", "tasks", "next", "next_action"],
    "next": ["ok", "decision", "task_id", "reason", "lock_status", "epoch"],
    "check": ["ok", "errors", "stale_receipts"],
    "configure": ["ok", "status", "effective_mode", "authorization_ref", "allowed_sources", "warnings"],
    "probe-capabilities": ["ok", "highest_supported_tier", "zero_idle_model_cost", "missing_capabilities", "degradation_reason"],
    "project-decide": ["ok", "project_action", "mode", "authorization_ref", "reason", "next", "execution_mode"],
    "driver-settle": ["ok", "task_id", "owner", "epoch", "delivery_type", "verdict", "effective_verdict", "unlocked", "commit_sha", "pushed", "summary", "next_decision"],
    "deliver-result": ["ok", "task_id", "owner", "epoch", "delivery_type", "verdict", "effective_verdict", "unlocked"],
    "init-goal": ["ok", "goal_id", "goal_revision", "fencing_token", "tasks_count"],
    "lock": ["ok", "status", "owner", "task_id", "fencing_token"],
    "unlock": ["ok", "status", "fencing_token"],
    "run-verify": ["ok", "task_id", "exit_code", "receipt_path", "reused"],
    "review-packet": ["ok", "goal_id", "task_id", "targeted_review_scope", "gates", "review_contract"],
    "archive": ["ok", "goal_id", "archive_path", "fencing_token"],
    "verify-landed-delivery": ["ok", "code", "goal_id", "base_ref", "base_sha", "projection_ref", "candidate_ref", "errors"],
    "cleanup-goal-branch": ["ok", "code", "branch", "goal_id", "message", "errors"],
    "guard init": [
        "ok",
        "mode",
        "config_path",
        "created_files",
        "skipped_files",
        "with_ci",
        "branch",
        "candidate_sha",
        "touched_agents_dir",
    ],
    "guard verify": [
        "ok",
        "passed",
        "receipt_path",
        "used_default_verify_cmd",
        "schema_version",
        "mode",
        "cmd",
        "exit_code",
        "timed_out",
        "candidate_sha",
        "branch",
        "tree_digest",
        "tree_mutated_during_verify",
        "implement_session_id",
        "actor",
        "duration_sec",
        "stdout_sha256",
        "stderr_sha256",
        "stdout_tail",
        "stderr_tail",
        "required_verify_cmd",
        "cmd_override",
        "override_reason",
        "created_at",
    ],
    "guard check": [
        "ok",
        "mode",
        "candidate_sha",
        "branch",
        "tree_digest",
        "receipt_path",
        "effective_require_review",
        "review_checked",
        "review_verdict",
        "review_independence_status",
        "errors",
        "reason_codes",
    ],
}

_GUARD_ERROR_KEYS: dict[str, str] = {
    "ARGUMENT_ERROR": "Invalid guard CLI arguments; inspect --schema/--help for valid options.",
    "INVALID_GUARD_CONFIG": "Malformed .forge-guard/config.json.",
    "EMPTY_VERIFY_CMD": "No verification command was provided or configured.",
    "UNAUTHORIZED_VERIFY_CMD_OVERRIDE": "Overriding required_verify_cmd is not authorized.",
    "MISSING_RECEIPT": "Guard receipt not found; run `guard verify` first.",
    "INVALID_RECEIPT_SCHEMA": "Unsupported guard receipt schema_version.",
    "RECEIPT_FAILED": "Guard verification receipt did not pass.",
    "STALE_RECEIPT_HEAD_MISMATCH": "Receipt candidate_sha does not match current HEAD.",
    "STALE_RECEIPT_TREE_DIRTY": "Working tree changed since the verification receipt was recorded.",
    "MISSING_REVIEW_FILE": "Independent review file is required but missing.",
    "INVALID_REVIEW_FILE": "Independent review file is malformed JSON or non-object.",
    "REVIEW_NOT_PASSED": "Independent review verdict is not PASS/APPROVED.",
    "MISSING_REVIEW_CANDIDATE_SHA": "Independent review is unbound: missing candidate_sha.",
    "STALE_REVIEW_HEAD_MISMATCH": "Independent review candidate_sha does not match current HEAD.",
    "REVIEW_BLOCKING_FINDINGS": "Independent review has open blocking findings.",
    "SAME_SESSION_SELF_REVIEW": "Implementer and reviewer session IDs are identical.",
    "SAME_ACTOR_SELF_REVIEW": "Implementer and reviewer actor identities are identical.",
    "REVIEW_INDEPENDENCE_UNKNOWN": "Reviewer independence cannot be proven.",
}

_COMMAND_ERROR_KEYS: dict[str, dict[str, str]] = {
    "driver-settle": {
        "STALE_GOAL_REVISION": "Result or lease claimed_goal_revision is stale.",
        "INVALID_GOAL_REVISION": "Result goal_revision is malformed or non-integer.",
        "INVALID_LEASE_GOAL_REVISION": "Lease claimed_goal_revision is missing or malformed.",
        "STALE_DISPATCH": "Expected fencing epoch does not match the active lease.",
        "VERIFY_FAILED": "verify_cmd did not pass or lacked a valid receipt.",
    },
    "deliver-result": {
        "STALE_GOAL_REVISION": "Result or lease claimed_goal_revision is stale.",
        "INVALID_GOAL_REVISION": "Result goal_revision is malformed or non-integer.",
        "STALE_DISPATCH": "Expected fencing epoch does not match the active lease.",
    },
    "configure": {
        "INVALID_MODE": "Unsupported project_policy mode.",
        "AUTHORIZATION_REQUIRED": "Resuming a revoked policy requires a fresh authorization ref.",
    },
    "init-goal": {
        "KICKOFF_REVIEW_REQUIRED": "Run T001 kickoff review or explicitly override with --force-skip-kickoff-review.",
        "DUAL_STATE_DETECTED": "Resolve legacy/unified dual state before initializing a Goal.",
    },
    "guard init": {
        "ARGUMENT_ERROR": _GUARD_ERROR_KEYS["ARGUMENT_ERROR"],
    },
    "guard verify": {
        "ARGUMENT_ERROR": _GUARD_ERROR_KEYS["ARGUMENT_ERROR"],
        "INVALID_GUARD_CONFIG": _GUARD_ERROR_KEYS["INVALID_GUARD_CONFIG"],
        "EMPTY_VERIFY_CMD": _GUARD_ERROR_KEYS["EMPTY_VERIFY_CMD"],
        "UNAUTHORIZED_VERIFY_CMD_OVERRIDE": _GUARD_ERROR_KEYS["UNAUTHORIZED_VERIFY_CMD_OVERRIDE"],
    },
    "guard check": {
        "ARGUMENT_ERROR": _GUARD_ERROR_KEYS["ARGUMENT_ERROR"],
        "INVALID_GUARD_CONFIG": _GUARD_ERROR_KEYS["INVALID_GUARD_CONFIG"],
        "MISSING_RECEIPT": _GUARD_ERROR_KEYS["MISSING_RECEIPT"],
        "INVALID_RECEIPT_SCHEMA": _GUARD_ERROR_KEYS["INVALID_RECEIPT_SCHEMA"],
        "RECEIPT_FAILED": _GUARD_ERROR_KEYS["RECEIPT_FAILED"],
        "STALE_RECEIPT_HEAD_MISMATCH": _GUARD_ERROR_KEYS["STALE_RECEIPT_HEAD_MISMATCH"],
        "STALE_RECEIPT_TREE_DIRTY": _GUARD_ERROR_KEYS["STALE_RECEIPT_TREE_DIRTY"],
        "MISSING_REVIEW_FILE": _GUARD_ERROR_KEYS["MISSING_REVIEW_FILE"],
        "INVALID_REVIEW_FILE": _GUARD_ERROR_KEYS["INVALID_REVIEW_FILE"],
        "REVIEW_NOT_PASSED": _GUARD_ERROR_KEYS["REVIEW_NOT_PASSED"],
        "MISSING_REVIEW_CANDIDATE_SHA": _GUARD_ERROR_KEYS["MISSING_REVIEW_CANDIDATE_SHA"],
        "STALE_REVIEW_HEAD_MISMATCH": _GUARD_ERROR_KEYS["STALE_REVIEW_HEAD_MISMATCH"],
        "REVIEW_BLOCKING_FINDINGS": _GUARD_ERROR_KEYS["REVIEW_BLOCKING_FINDINGS"],
        "SAME_SESSION_SELF_REVIEW": _GUARD_ERROR_KEYS["SAME_SESSION_SELF_REVIEW"],
        "SAME_ACTOR_SELF_REVIEW": _GUARD_ERROR_KEYS["SAME_ACTOR_SELF_REVIEW"],
        "REVIEW_INDEPENDENCE_UNKNOWN": _GUARD_ERROR_KEYS["REVIEW_INDEPENDENCE_UNKNOWN"],
    },
}

_COMMAND_EXAMPLES: dict[str, list[dict[str, Any]]] = {
    "configure": [
        {
            "argv": ["configure", "--mode", "single_goal", "--dry-run", "--json"],
            "response_keys": ["ok", "status", "effective_mode", "authorization_ref", "allowed_sources", "warnings"],
            "note": "Use --schema to inspect fields instead of static SKILL examples.",
        }
    ],
    "probe-capabilities": [
        {
            "argv": ["probe-capabilities", "--json"],
            "response_keys": ["ok", "highest_supported_tier", "zero_idle_model_cost", "missing_capabilities", "degradation_reason"],
        }
    ],
    "driver-settle": [
        {
            "argv": ["driver-settle", "--result-file", ".tmp/worker-result.json", "--json"],
            "response_keys": ["ok", "task_id", "owner", "epoch", "verdict", "unlocked", "commit_sha", "pushed"],
            "note": "Sole authoritative settlement entrypoint; do not add alternate mutation paths.",
        }
    ],
    "check": [
        {
            "argv": ["check", "--json"],
            "response_keys": ["ok", "errors", "stale_receipts"],
        }
    ],
    "init-goal": [
        {
            "argv": ["init-goal", "--schema"],
            "note": "init-goal --schema returns the full minimal goal-spec JSON template.",
        }
    ],
    "verify-landed-delivery": [
        {
            "argv": ["verify-landed-delivery", "--goal", "G1", "--base-ref", "main", "--projection-ref", "forge/deliver/G1", "--json"],
            "response_keys": ["ok", "code", "goal_id", "base_ref", "base_sha", "errors"],
        }
    ],
    "review-packet": [
        {
            "argv": ["review-packet", "--task-id", "T101", "--base-ref", "auto", "--json"],
            "response_keys": ["ok", "goal_id", "task_id", "targeted_review_scope", "gates"],
            "note": "Targeted review package includes protected write_scope, BDD criteria, mapped obligations, scoped diff, and gate report.",
        }
    ],
    "cleanup-goal-branch": [
        {
            "argv": ["cleanup-goal-branch", "--goal", "G1", "--base-branch", "main", "--json"],
            "response_keys": ["ok", "code", "branch", "goal_id", "message", "errors"],
        }
    ],
    "guard init": [
        {
            "argv": ["guard", "init", "--verify-cmd", "python3 -m pytest -q", "--require-review", "--json"],
            "response_keys": ["ok", "mode", "config_path", "created_files", "skipped_files", "branch"],
            "note": "Stateless guard config lives under .forge-guard/ and never touches .agents/.",
        }
    ],
    "guard verify": [
        {
            "argv": ["guard", "verify", "--cmd", "python3 -m pytest -q", "--json"],
            "response_keys": ["ok", "passed", "receipt_path", "candidate_sha", "tree_digest"],
        }
    ],
    "guard check": [
        {
            "argv": ["guard", "check", "--json"],
            "response_keys": ["ok", "candidate_sha", "tree_digest", "review_independence_status", "errors", "reason_codes"],
        }
    ],
}


class _CliArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args: Any, command: str = "", **kwargs: Any) -> None:
        self.command = command
        super().__init__(*args, **kwargs)

    def parse_args(self, args: Any = None, namespace: Any = None) -> argparse.Namespace:
        parsed, extras = self.parse_known_args(args, namespace)
        if extras:
            target: argparse.ArgumentParser = self
            sub_action = _subparsers_action(self)
            if sub_action is not None:
                invoked = getattr(parsed, "action", None) or getattr(parsed, "cmd", None)
                if invoked in sub_action.choices:
                    target = sub_action.choices[invoked]
            target.error(f"unrecognized arguments: {' '.join(extras)}")
        return parsed

    def _invoked_command(self) -> str:
        explicit = getattr(self, "_command_name", "") or getattr(self, "command", "")
        if explicit:
            return str(explicit)
        prog_tokens = str(getattr(self, "prog", "") or "").split()
        if len(prog_tokens) >= 2:
            return " ".join(prog_tokens[1:])
        return "proto"

    def error(self, message: str) -> None:
        if _JSON_MODE:
            invoked = self._invoked_command()
            error_keys = dict(_ERROR_KEY_HINTS)
            error_keys.update(_COMMAND_ERROR_KEYS.get(invoked, {}))
            print(
                json.dumps(
                    {
                        "ok": False,
                        "command": invoked,
                        "error": message,
                        "error_code": "ARGUMENT_ERROR",
                        "errors": [message],
                        "hint": "Run this command with --schema for valid options and error keys.",
                        "error_keys": error_keys,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            raise SystemExit(2)
        super().error(message)


def _emit_cli_failure(message: str, *, error_code: str = "COMMAND_ERROR", hint: str = "") -> int:
    if _JSON_MODE:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": message,
                    "error_code": error_code,
                    "errors": [message],
                    "hint": hint or "Run the command with --schema for valid options and error keys.",
                    "error_keys": dict(_ERROR_KEY_HINTS),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"[proto] FAIL: {message}", file=sys.stderr)
    return 2


def _subparsers_action(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action
    return None


def _augment_subcommand_contracts(parser: argparse.ArgumentParser) -> argparse._SubParsersAction | None:
    sub_action = _subparsers_action(parser)
    if sub_action is None:
        return None
    for _name, subp in sub_action.choices.items():
        if not getattr(subp, "_command_name", ""):
            setattr(subp, "_command_name", _name)
        action_list = list(subp._actions)
        has_json = any("--json" in getattr(act, "option_strings", []) for act in action_list)
        if not has_json:
            subp.add_argument("--json", action="store_true", dest="as_json", help="Emit unified JSON output envelope")
        if not any("--schema" in act.option_strings for act in action_list):
            subp.add_argument("--schema", action="store_true", dest="schema_output", help="Print command schema JSON and exit")
    return sub_action


def _detect_command_token(argv: list[str], choices: dict[str, Any]) -> str | None:
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--repo-root":
            i += 2
            continue
        if tok == "--repo-root=" or tok.startswith("--repo-root="):
            i += 1
            continue
        if tok in choices:
            return tok
        if tok in ("internal", "guard"):
            i += 1
            continue
        i += 1
    return None


def _schema_for_subparser(name: str, subparser: argparse.ArgumentParser) -> dict[str, Any]:
    options: list[dict[str, Any]] = []
    for action in subparser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        flags = [opt for opt in action.option_strings if opt.startswith("--")]
        if not flags and action.option_strings:
            flags = list(action.option_strings)
        if action.dest == "cmd" and not flags:
            continue
        if action.nargs == 0:
            kind = "flag"
        elif action.type is int:
            kind = "integer"
        elif action.type is float:
            kind = "number"
        else:
            kind = "string"
        entry: dict[str, Any] = {
            "dest": action.dest,
            "flags": flags,
            "flag": flags[0] if flags else action.dest,
            "required": bool(getattr(action, "required", False)),
            "type": kind,
            "description": str(action.help or ""),
        }
        if action.choices:
            entry["choices"] = list(action.choices)
        if (
            action.default is not None
            and action.default is not False
            and action.default != ""
            and action.default != argparse.SUPPRESS
        ):
            entry["default"] = action.default if isinstance(action.default, (str, int, float, bool)) else str(action.default)
        options.append(entry)
    error_keys = dict(_ERROR_KEY_HINTS)
    error_keys.update(_COMMAND_ERROR_KEYS.get(name, {}))
    examples = list(_COMMAND_EXAMPLES.get(name, []))
    if not examples:
        examples = [{"argv": [name, "--json"], "response_keys": _COMMAND_OUTPUT_KEYS.get(name, ["ok"])}]
    return {
        "schema_version": 1,
        "ok": True,
        "command": name,
        "description": str(subparser.description or f"proto.py {name}"),
        "options": options,
        "output_keys": list(_COMMAND_OUTPUT_KEYS.get(name, ["ok"])),
        "error_keys": error_keys,
        "examples": examples,
    }


def _schema_for_group(
    group: str,
    routes: dict[str, dict[str, tuple[str, str]]],
    description: str = "",
) -> dict[str, Any]:
    description = description or f"proto.py {group}"
    actions = [
        {"action": action, "maps_to": target, "description": desc}
        for action, (target, desc) in routes.items()
    ]
    return {
        "schema_version": 1,
        "ok": True,
        "command": group,
        "description": description,
        "actions": actions,
        "options": [
            {"flag": "--schema", "dest": "schema_output", "required": False, "type": "flag", "description": "Print command schema JSON and exit"},
            {"flag": "--json", "dest": "as_json", "required": False, "type": "flag", "description": "Emit unified JSON output envelope"},
            {"flag": "--repo-root", "dest": "repo_root", "required": False, "type": "string", "description": "Repository root directory"},
        ],
        "output_keys": list(_COMMAND_OUTPUT_KEYS.get(group, ["ok"])),
        "error_keys": dict(_ERROR_KEY_HINTS),
        "examples": [{"argv": [group, action, "--schema", "--json"]} for action in list(routes)[:1]],
    }
