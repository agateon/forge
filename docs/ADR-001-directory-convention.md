# ADR-001: Retain `.agents/` as the In-Repo State & Skill Directory

- **Status**: Accepted (2026-12-07)
- **Project**: Agateon Forge (`agateon/forge`)

## Context

When extracting the project-agnostic autonomous engineering protocol (`AutoDev Protocol v7.0`) from `agateon/agateon-legacy` into the standalone **Agateon Forge** repository, a natural question arises: should the hidden workspace directory `.agents/` in adopting repositories be renamed to `.forge/` or `.agateonforge/`?

## Decision

**Retain `.agents/` as the standard hidden directory in adopting repositories.** Do not rename `.agents/` to `.forge/` or `.agateonforge/`.

## Rationale

1. **AAIF & Cross-Harness Auto-Discovery**: Modern coding agents and harnesses (Codex, OpenCode, Gemini-based agents, and AAIF-compatible tools) natively discover project skills at `.agents/skills/<name>/SKILL.md`. Renaming `.agents/` to `.forge/` or `.agateonforge/` breaks native auto-discovery across harnesses and forces users to maintain symlinks or custom flags.
2. **Ecosystem Precedent (Convention over Brand)**: Repository dot-directories work best when they name the *domain* rather than a single tool brand — just as `.git/` and `.github/` are stable conventions. Keeping `.agents/` means a repository's goal state, decisions, and skills remain tool-neutral even if the orchestration CLI evolves.
3. **Zero-Breakage Continuity**: `.agents/scripts/proto.py`, `.agents/scripts/hygiene_check.py`, `.agents/scripts/init.sh`, `.agents/PROTOCOL.md`, and regression tests all anchor on `.agents/` paths. Keeping `.agents/` preserves 100% compatibility without churn.
4. **Clear Separation of Concerns**:
   - **Project & Tool Brand**: `Agateon Forge` (`agateon/forge`, CLI/templates).
   - **In-Repo Workspace Convention**: `.agents/` (`PROTOCOL.md`, `config.json`, `PLAYBOOK.md`, `lock.json`, `scripts/`, `skills/`, `current/`, `archive/`).

## Consequences

- All Forge templates, installer scripts, and documentation bootstrap `.agents/` inside target repositories.
- External harnesses continue to load `.agents/skills/autodev-protocol/SKILL.md` automatically with zero extra configuration.
