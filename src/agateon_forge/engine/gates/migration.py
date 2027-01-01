"""--to-thin migration safety gates: fail-closed active Goal, quoted/case YAML, full LF rules."""

from __future__ import annotations

from pathlib import Path

from agateon_forge.gitops.attributes import lf_rules_complete, missing_lf_rules, overridden_lf_rules
from agateon_forge.store.coordination_store import (
    CoordinationCorruptError,
    find_active_goals_for_migration,
)


def active_goals_migration_errors(target_dir: Path) -> list[str]:
    try:
        active = find_active_goals_for_migration(Path(target_dir))
    except CoordinationCorruptError as exc:
        return [f"MIGRATION_COORDINATION_CORRUPT: {exc}"]
    if active:
        return [
            "MIGRATION_ACTIVE_GOAL: refusing --to-thin while active Goal(s) exist "
            f"({', '.join(active)})"
        ]
    return []


def gitattributes_lf_errors(target_dir: Path) -> list[str]:
    ga_path = Path(target_dir) / ".agents" / ".gitattributes"
    if not ga_path.is_file():
        return ["MIGRATION_GITATTRIBUTES_MISSING: .agents/.gitattributes is required"]
    try:
        content = ga_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [f"MIGRATION_GITATTRIBUTES_UNREADABLE: {exc}"]
    if lf_rules_complete(content, target_dir):
        return []
    missing = missing_lf_rules(content)
    overridden = overridden_lf_rules(content, target_dir)
    details: list[str] = []
    if missing:
        details.append("missing managed LF rules " + ", ".join(missing))
    if overridden:
        details.append("later rules override managed LF rules " + ", ".join(overridden))
    return [
        "MIGRATION_GITATTRIBUTES_INCOMPLETE: " + "; ".join(details)
    ]


__all__ = [
    "active_goals_migration_errors",
    "gitattributes_lf_errors",
]
