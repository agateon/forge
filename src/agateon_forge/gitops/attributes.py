"""Project-local ``.agents/.gitattributes`` LF enforcement."""

from __future__ import annotations

from pathlib import Path

from agateon_forge.domain.entrypoints import AGENTS_GITATTRIBUTES_CONTENT


def _normalize_rule(line: str) -> str:
    return " ".join(line.strip().split())


def required_lf_rules() -> list[str]:
    """Return the complete managed set of LF enforcement rules."""
    rules: list[str] = []
    for raw in AGENTS_GITATTRIBUTES_CONTENT.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "eol=lf" in line:
            rules.append(_normalize_rule(line))
    return rules


def missing_lf_rules(content: str) -> list[str]:
    """Return managed LF rules absent from existing .gitattributes content."""
    present: set[str] = set()
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        present.add(_normalize_rule(line))
    return [rule for rule in required_lf_rules() if rule not in present]


def lf_rules_complete(content: str) -> bool:
    return not missing_lf_rules(content)


def ensure_agents_gitattributes(target_dir: Path, *, dry_run: bool = False) -> bool:
    """Ensure project-local .agents/.gitattributes enforces the complete managed LF rule set."""
    ga_path = target_dir / ".agents" / ".gitattributes"
    if ga_path.is_file():
        existing = ga_path.read_text(encoding="utf-8", errors="replace")
        missing = missing_lf_rules(existing)
        if not missing:
            return False
        if not dry_run:
            prefix = existing
            if prefix and not prefix.endswith("\n"):
                prefix += "\n"
            addition = "\n".join(missing) + "\n"
            ga_path.write_bytes((prefix + addition).encode("utf-8"))
        return True
    if not dry_run:
        ga_path.parent.mkdir(parents=True, exist_ok=True)
        ga_path.write_bytes(AGENTS_GITATTRIBUTES_CONTENT.encode("utf-8"))
    return True


__all__ = [
    "ensure_agents_gitattributes",
    "lf_rules_complete",
    "missing_lf_rules",
    "required_lf_rules",
]
