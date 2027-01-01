"""Project-local ``.agents/.gitattributes`` LF enforcement."""

from __future__ import annotations

from pathlib import Path

from agateon_forge.domain.entrypoints import AGENTS_GITATTRIBUTES_CONTENT


def ensure_agents_gitattributes(target_dir: Path, *, dry_run: bool = False) -> bool:
    """Ensure project-local .agents/.gitattributes enforces LF for Forge evidence/state files."""
    ga_path = target_dir / ".agents" / ".gitattributes"
    if ga_path.is_file():
        existing = ga_path.read_text(encoding="utf-8", errors="replace")
        if "eol=lf" in existing:
            return False
    if not dry_run:
        ga_path.parent.mkdir(parents=True, exist_ok=True)
        ga_path.write_bytes(AGENTS_GITATTRIBUTES_CONTENT.encode("utf-8"))
    return True
