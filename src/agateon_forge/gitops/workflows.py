"""Host CI workflow Forge-ref synchronization."""

from __future__ import annotations

import re
from pathlib import Path

_WORKFLOW_GATE_REF_RE = re.compile(
    r"(agateon/forge/\.github/workflows/protocol-gate\.yml@)v?[0-9A-Za-z._-]+"
)
_WORKFLOW_FORGE_REF_RE = re.compile(
    r"(^\s*FORGE_REF:\s*)v?[0-9A-Za-z._-]+",
    re.MULTILINE,
)
_WORKFLOW_INPUT_FORGE_REF_RE = re.compile(
    r"(^\s*forge_ref:\s*)v?[0-9A-Za-z._-]+",
    re.MULTILINE,
)


def update_ci_workflow_refs(target_dir: Path, target_version: str, *, dry_run: bool = False) -> list[str]:
    """Update ``agateon/forge/.github/workflows/protocol-gate.yml@v...`` refs in host workflows."""
    wf_dir = target_dir / ".github" / "workflows"
    if not wf_dir.is_dir():
        return []
    tag = f"v{target_version.lstrip('v')}"
    updated: list[str] = []
    for yml in sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml")):
        if not yml.is_file():
            continue
        text = yml.read_text(encoding="utf-8")
        new_text = _WORKFLOW_GATE_REF_RE.sub(rf"\g<1>{tag}", text)
        new_text = _WORKFLOW_FORGE_REF_RE.sub(rf"\g<1>{tag}", new_text)
        new_text = _WORKFLOW_INPUT_FORGE_REF_RE.sub(rf"\g<1>{tag}", new_text)
        if new_text != text:
            rel = yml.relative_to(target_dir).as_posix()
            updated.append(rel)
            if not dry_run:
                yml.write_bytes(new_text.replace("\r\n", "\n").encode("utf-8"))
    return updated
