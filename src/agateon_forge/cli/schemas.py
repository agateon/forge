"""Lightweight explicit schema registry for every Forge CLI command."""

from __future__ import annotations

from typing import Any

from agateon_forge.cli.contracts import build_command_schema


def _opt(flag: str, description: str, *, required: bool = False, kind: str = "string") -> dict[str, Any]:
    return {"flag": flag, "description": description, "required": required, "type": kind}


COMMAND_SCHEMAS: dict[str, dict[str, Any]] = {
    "install": {
        "description": "Initialize Forge project files (Thin-Repo default or Vendored).",
        "group": "lifecycle",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--mode", "Install mode: thin or vendored.", kind="enum(thin|vendored)"),
            _opt("--json", "Emit JSON receipt.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "mode", "install_mode", "repo_root", "version", "installed_assets_count"],
        "examples": [
            {
                "argv": ["install", "--repo-root", ".", "--json"],
                "response_keys": ["ok", "install_mode", "installed_assets_count"],
            }
        ],
    },
    "vendor": {
        "description": "Vendor bundled Forge runtime scripts into .agents/.",
        "group": "lifecycle",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--json", "Emit JSON receipt.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "mode", "install_mode", "repo_root", "installed_assets_count"],
    },
    "init-runtime": {
        "description": "Install bundled Forge runtime assets only (vendored, cross-platform, no Bash/WSL required).",
        "group": "lifecycle",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--json", "Emit a JSON setup receipt.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": [
            "ok",
            "mode",
            "install_mode",
            "repo_root",
            "version",
            "runtime_assets_count",
            "missing_host_entrypoints",
            "next_steps",
            "source_origin",
        ],
        "examples": [
            {
                "argv": ["init", "runtime", "--repo-root", ".", "--json"],
                "response_keys": [
                    "ok",
                    "install_mode",
                    "runtime_assets_count",
                    "missing_host_entrypoints",
                    "next_steps",
                ],
            }
        ],
    },
    "upgrade": {
        "description": "Upgrade project metadata/CI refs or migrate to Thin-Repo.",
        "group": "lifecycle",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--to", "Target Forge version."),
            _opt("--to-thin", "Migrate vendored repo to Thin-Repo.", kind="flag"),
            _opt("--dry-run", "Preview only.", kind="flag"),
            _opt("--force-remove-modified", "Allow removing modified managed files.", kind="flag"),
            _opt("--backup-dir", "Backup directory for migration."),
            _opt("--json", "Emit JSON receipt.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "previous_mode", "target_mode", "target_version", "updated_files", "removed_files"],
    },
    "doctor": {
        "description": "Inspect Forge installation health and compatibility.",
        "group": "lifecycle",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--json", "Emit JSON report.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "repo_root", "install_mode", "version_compat", "recommendations"],
    },
    "skill": {
        "description": "Print bundled autodev-protocol SKILL.md.",
        "group": "knowledge",
        "options": [
            _opt("--path", "Print only the SKILL.md path.", kind="flag"),
            _opt("--json", "Emit JSON metadata and content.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "version", "path", "bytes", "content"],
    },
    "protocol": {
        "description": "Print bundled protocol documentation topics.",
        "group": "knowledge",
        "options": [
            _opt("--topic", "Documentation topic name."),
            _opt("--list", "List available topics.", kind="flag"),
            _opt("--path", "Print only the topic path.", kind="flag"),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "version", "topics", "topic", "path", "content"],
    },
    "setup-host": {
        "description": "Install global user-level Forge skill files.",
        "group": "knowledge",
        "options": [
            _opt("--home", "Override user home directory."),
            _opt("--agent", "Target agent home: all, claude, or codex.", kind="enum(all|claude|codex)"),
            _opt("--json", "Emit JSON receipt.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "version", "home", "installed_skills"],
    },
    "run": {
        "description": "Run or initialize an active Goal.",
        "group": "control",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--input", "Path to a spec/prompt file."),
            _opt("--goal-id", "Explicit Goal ID."),
            _opt("--harness", "Preferred harness."),
            _opt("--detach", "Run in background.", kind="flag"),
            _opt("--sensitive", "Store controlled ref only.", kind="flag"),
            _opt("--max-rounds", "Maximum loop rounds.", kind="integer"),
            _opt("--dry-run", "Resolve without spawning execution.", kind="flag"),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "status", "goal_id", "exit_code"],
    },
    "status": {
        "description": "Inspect active Goal status and control state.",
        "group": "control",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--goal", "Optional Goal ID."),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "status", "goal_id", "goal_revision", "fencing_token"],
    },
    "pause": {
        "description": "Pause the active Goal and fence leases.",
        "group": "control",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--goal", "Optional Goal ID."),
            _opt("--reason", "Optional pause reason."),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "status", "goal_id", "fencing_token"],
    },
    "stop": {
        "description": "Stop the active Goal and fence leases.",
        "group": "control",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--goal", "Optional Goal ID."),
            _opt("--reason", "Optional stop reason."),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "status", "goal_id", "fencing_token"],
    },
    "resume": {
        "description": "Resume a paused or stopped Goal.",
        "group": "control",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--goal", "Optional Goal ID."),
            _opt("--run", "Immediately run after resuming.", kind="flag"),
            _opt("--detach", "Spawn detached runner.", kind="flag"),
            _opt("--harness", "Optional harness."),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "status", "goal_id", "manual_changes_detected"],
    },
    "revise": {
        "description": "Inject a user correction into the active Goal.",
        "group": "control",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--goal", "Optional Goal ID."),
            _opt("--affected-task", "Affected task ID (repeatable).", kind="list"),
            _opt("--invalidate-evidence", "Evidence pattern (repeatable).", kind="list"),
            _opt("--authorization-change", "Updated authorization boundary."),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok", "goal_id", "goal_revision", "fencing_token"],
    },
    "hygiene": {
        "description": "Run bundled hygiene checks through the runner registry.",
        "group": "runtime",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--strict-contracts", "Fail on unmapped contract clauses.", kind="flag"),
            _opt("--phase", "Optional phase filter."),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok"],
    },
    "loop": {
        "description": "Run the bundled autonomous loop executor.",
        "group": "runtime",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--once", "Run a single round.", kind="flag"),
            _opt("--dry-run", "Resolve without executing.", kind="flag"),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok"],
    },
    "connector": {
        "description": "Run a connector turn.",
        "group": "runtime",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": ["ok"],
    },
    "proto": {
        "description": "Delegate to the bundled protocol CLI.",
        "group": "runtime",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--json", "Emit JSON output.", kind="flag"),
            _opt("--schema", "Print protocol command schema or delegate subcommand schema.", kind="flag"),
        ],
        "output_keys": ["ok"],
        "examples": [
            {
                "argv": ["proto", "driver-settle", "--schema", "--json"],
                "note": "Subcommand schemas are served by proto's own --schema contract.",
            }
        ],
    },
    "bootstrap": {
        "description": "Idempotently initialize .agents/coordination.json and Goal state scaffolding.",
        "group": "lifecycle",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--json", "Emit JSON bootstrap receipt.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": [
            "ok",
            "status",
            "created",
            "idempotent_replay",
            "legacy_preserved",
            "coordination_path",
            "goals_dir",
            "schema_version",
            "fencing_token",
            "active_goals_count",
            "coordination_sha256",
        ],
        "examples": [
            {
                "argv": ["bootstrap", "--repo-root", ".", "--json"],
                "response_keys": ["ok", "created", "status", "fencing_token", "coordination_sha256"],
            }
        ],
    },
    "review-packet": {
        "description": "Build a targeted review package for one task (read-only).",
        "group": "runtime",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--task-id", "Task ID to package for targeted review.", required=True),
            _opt("--goal-id", "Optional Goal ID (defaults to active Goal)."),
            _opt("--base-ref", "Diff base ref (auto resolves lock base/HEAD)."),
            _opt("--head-ref", "Diff head ref / candidate."),
            _opt("--json", "Emit JSON review packet.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": [
            "ok",
            "goal_id",
            "task_id",
            "targeted_review_scope",
            "gates",
            "review_contract",
        ],
        "examples": [
            {
                "argv": ["review-packet", "--task-id", "T101", "--base-ref", "auto", "--json"],
                "response_keys": ["ok", "task_id", "targeted_review_scope", "gates"],
            }
        ],
    },
    "settle": {
        "description": "Explicit settlement command routing strictly through existing driver-settle.",
        "group": "runtime",
        "options": [
            _opt("--repo-root", "Target repository root directory."),
            _opt("--result-file", "Worker result JSON path."),
            _opt("--owner", "Active lock owner."),
            _opt("--expected-epoch", "Expected active fencing epoch.", kind="integer"),
            _opt("--base-sha", "Expected base SHA."),
            _opt("--goal-id", "Goal ID (required for --unit-mode)."),
            _opt("--task-id", "Task ID (required for --unit-mode)."),
            _opt("--unit-mode", "Settle a per-work-unit lease.", kind="flag"),
            _opt("--no-verify", "Skip verify_cmd execution.", kind="flag"),
            _opt("--no-push", "Skip non-force CAS push.", kind="flag"),
            _opt("--json", "Emit JSON settlement output.", kind="flag"),
            _opt("--schema", "Print this command schema and exit.", kind="flag"),
        ],
        "output_keys": [
            "ok",
            "task_id",
            "owner",
            "epoch",
            "delivery_type",
            "verdict",
            "unlocked",
            "commit_sha",
            "pushed",
            "next_status",
        ],
        "error_keys": {
            "STALE_GOAL_REVISION": "Result or lease claimed_goal_revision is stale.",
            "INVALID_GOAL_REVISION": "Result goal_revision is malformed or non-integer.",
            "INVALID_LEASE_GOAL_REVISION": "Lease claimed_goal_revision is missing or malformed.",
            "STALE_DISPATCH": "Expected fencing epoch does not match the active lease.",
        },
        "examples": [
            {
                "argv": ["settle", "--result-file", ".tmp/worker-result.json", "--json"],
                "response_keys": ["ok", "task_id", "verdict", "commit_sha", "pushed"],
                "note": "Routes verbatim to `proto.py driver-settle`; never writes state directly.",
            }
        ],
    },
}


def get_command_schema(name: str, *, description: str = "", group: str = "") -> dict[str, Any]:
    entry = COMMAND_SCHEMAS.get(name)
    if entry is None:
        entry = {
            "description": description,
            "group": group,
            "options": [
                _opt("--json", "Emit unified JSON output.", kind="flag"),
                _opt("--schema", "Print this command schema and exit.", kind="flag"),
            ],
            "output_keys": ["ok"],
        }
    output_keys = list(entry.get("output_keys") or ["ok"])
    examples = list(entry.get("examples") or [])
    if not examples:
        examples = [{"argv": [name, "--json"], "response_keys": output_keys}]
    return build_command_schema(
        name,
        description=str(entry.get("description") or description),
        group=str(entry.get("group") or group),
        options=list(entry.get("options") or []),
        output_keys=output_keys,
        examples=examples,
        error_keys=entry.get("error_keys"),
    )


__all__ = ["COMMAND_SCHEMAS", "get_command_schema"]
