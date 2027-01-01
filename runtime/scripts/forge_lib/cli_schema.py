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
    "archive": ["ok", "goal_id", "archive_path", "fencing_token"],
    "verify-landed-delivery": ["ok", "code", "goal_id", "base_ref", "base_sha", "projection_ref", "candidate_ref", "errors"],
    "cleanup-goal-branch": ["ok", "code", "branch", "goal_id", "message", "errors"],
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
    "cleanup-goal-branch": [
        {
            "argv": ["cleanup-goal-branch", "--goal", "G1", "--base-branch", "main", "--json"],
            "response_keys": ["ok", "code", "branch", "goal_id", "message", "errors"],
        }
    ],
}


class _CliArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        if _JSON_MODE:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": message,
                        "error_code": "ARGUMENT_ERROR",
                        "errors": [message],
                        "hint": "Run this command with --schema for valid options and error keys.",
                        "error_keys": dict(_ERROR_KEY_HINTS),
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
        if action.default is not None and action.default is not False and action.default != "":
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


