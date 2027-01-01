"""Canonical host entrypoint templates, pointer blocks, and managed metadata."""

from __future__ import annotations

from .paths import safe_relative_path

FORGE_POINTER_BEGIN = "<!-- FORGE:BEGIN -->"
FORGE_POINTER_END = "<!-- FORGE:END -->"
HOST_ENTRYPOINT_PATHS = ("AGENTS.md", "CLAUDE.md", ".agents/PLAYBOOK.md", ".agents/config.json")

DEFAULT_HOST_ENTRYPOINT_MD = """# Forge Autonomous Engineering Entrypoint

This repository uses **Forge** autonomous engineering (unified state under `.agents/coordination.json` and `.agents/goals/<gid>/`).

- **Single deterministic entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json`, and execute the returned `next_action.driver_command` (or `next_action.recommended_command` / `runtime_resolution`) directly. Do **not** bypass Forge by ad-hoc planning, editing product code, or hand-maintaining task state outside a Forge Goal/lease.
- **Active workflow & intent routing**: `.agents/skills/autodev-protocol/SKILL.md`.
- **Full protocol reference**: `.agents/PROTOCOL.md` (state machine, CAS leases, independent review, release acceptance).
- **Project-local conventions**: `.agents/PLAYBOOK.md` and `.agents/config.json`.
"""

DEFAULT_THIN_HOST_ENTRYPOINT_MD = """# Forge Autonomous Engineering Entrypoint (Thin-Repo)

This repository uses **Forge** in **Thin-Repo** mode (program lives in the installed `forge` CLI; only project data lives under `.agents/`).

- **Single deterministic entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `forge project-decide --json`, and execute the returned `next_action.driver_command` (or `next_action.recommended_command` / `runtime_resolution`) directly. Do **not** bypass Forge by ad-hoc planning, editing product code, or hand-maintaining task state outside a Forge Goal/lease.
- **Control surface & diagnostics**: `forge run`, `forge status`, `forge pause` / `forge resume` / `forge revise`, and `forge doctor` (run `forge --help` for all subcommands).
- **Active workflow & intent routing**: run `forge skill` (or read your global `~/.claude/skills/autodev-protocol/SKILL.md` / `~/.codex/skills/autodev-protocol/SKILL.md` installed via `forge setup-host`).
- **Full protocol reference**: run `forge protocol` (and `forge protocol --list` for release acceptance, templates, and adapters).
- **Project-local conventions & state**: `.agents/PLAYBOOK.md`, `.agents/config.json`, `.agents/coordination.json`, and `.agents/goals/<gid>/`.
"""

DEFAULT_PLAYBOOK_MD = """# Project Playbook

- **Tech Stack**: <fill in language / framework>
- **Test Command**: `<fill in test command>`
- **Hard Invariants**:
  - <fill in project-specific rules>
- **Workspace 3-Zone Boundary** *(will the product or a future teammate still need this in 6 months?)*:
  - **Product truth** (your existing code/test/doc layout): update long-lived assets in place; never drop per-Goal/per-Task scratch files here. If existing standalone docs or special folders trigger `forge hygiene`, whitelist them in `.agents/config.json` (`hygiene.ignore_globs` / `hygiene.standard_entrypoints`).
  - **Active Goal box** (`.agents/goals/<gid>/` & `.agents/goals/<gid>/evidence/`, with backward-compatible read support for legacy v0.4.8 layouts): keep all Goal-scoped state and sanitized evidence here (no per-task `.md`); archive intact via `forge archive`.
  - **Scratch** (`$TMPDIR` or `.tmp/`): temporary logs, probes, commit messages (`.tmp/commit_msg.txt`); never commit to Git.
"""

AGENTS_GITATTRIBUTES_CONTENT = """# Managed by Agateon Forge: deterministic LF line endings for evidence & state files
# Prevents core.autocrlf=true on Windows from mutating evidence SHA-256 digests.
* text=auto eol=lf
*.json text eol=lf
*.jsonl text eol=lf
*.yaml text eol=lf
*.yml text eol=lf
*.md text eol=lf
*.txt text eol=lf
*.py text eol=lf
*.sh text eol=lf
*.png binary
*.jpg binary
*.webp binary
"""

MANAGED_EXTRA_FILES = (
    ".agents/forge-install.json",
    ".agents/controller-version.json",
    ".claude/skills/autodev-protocol/SKILL.md",
)

PRUNABLE_MANAGED_DIRS = (
    ".agents/scripts/forge_lib",
    ".agents/scripts",
    ".agents/adapters",
    ".agents/skills/autodev-protocol",
    ".agents/skills",
    ".claude/skills/autodev-protocol",
    ".claude/skills",
    ".claude",
)

PROTOCOL_TOPICS: dict[str, str] = {
    "protocol": "PROTOCOL.md",
    "release-acceptance": "RELEASE-ACCEPTANCE.md",
    "templates": "TEMPLATES.md",
    "adapters": "adapters/README.md",
    "adapters/dsh": "adapters/dsh.md",
    "adapters/local-cli": "adapters/local-cli.md",
    "adapters/connector-3d": "adapters/connector-3d.md",
    "adapters/gemini-task-sandbox": "adapters/gemini-task-sandbox.md",
}


def build_pointer_block(template_text: str) -> str:
    body = template_text.strip()
    return f"{FORGE_POINTER_BEGIN}\n{body}\n{FORGE_POINTER_END}\n"


def merge_forge_pointer_block(
    existing_text: str,
    template_text: str,
    *,
    force_update_existing: bool = False,
    prepend_on_legacy: bool = False,
) -> str:
    """Non-destructively merge or update the delimited Forge pointer block in AGENTS.md / CLAUDE.md."""
    block = build_pointer_block(template_text)
    begin_idx = existing_text.find(FORGE_POINTER_BEGIN)
    end_idx = existing_text.find(FORGE_POINTER_END)
    if begin_idx != -1 and end_idx != -1 and begin_idx < end_idx:
        after_end = end_idx + len(FORGE_POINTER_END)
        if after_end < len(existing_text) and existing_text[after_end] == "\n":
            after_end += 1
        return existing_text[:begin_idx] + block + existing_text[after_end:]
    has_legacy_vendored = (
        "proto.py project-decide" in existing_text
        or ".agents/skills/autodev-protocol/SKILL.md" in existing_text
    )
    has_thin_pointer = "forge project-decide" in existing_text
    if not force_update_existing and (has_legacy_vendored or has_thin_pointer):
        return existing_text
    if force_update_existing and has_thin_pointer and not has_legacy_vendored:
        return existing_text
    if not existing_text.strip():
        return block
    if prepend_on_legacy and has_legacy_vendored:
        return block + "\n" + existing_text.lstrip("\n")
    sep = "\n\n" if not existing_text.endswith("\n\n") else ""
    if existing_text.endswith("\n") and sep == "\n\n":
        sep = "\n"
    return existing_text + sep + block


__all__ = [
    "AGENTS_GITATTRIBUTES_CONTENT",
    "DEFAULT_HOST_ENTRYPOINT_MD",
    "DEFAULT_PLAYBOOK_MD",
    "DEFAULT_THIN_HOST_ENTRYPOINT_MD",
    "FORGE_POINTER_BEGIN",
    "FORGE_POINTER_END",
    "HOST_ENTRYPOINT_PATHS",
    "MANAGED_EXTRA_FILES",
    "PROTOCOL_TOPICS",
    "PRUNABLE_MANAGED_DIRS",
    "build_pointer_block",
    "merge_forge_pointer_block",
    "safe_relative_path",
]
