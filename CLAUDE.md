# Fixture instructions
Preserve the existing host instructions.

<!-- FORGE:BEGIN -->
# Project Agent Entrypoint (Claude Code)

- **Branch First**: Never inspect `.agents/` or claim tasks on `main`. Run `python3 .agents/scripts/proto.py status` first and switch to `integration_branch` (in `.agents/config.json`).
- Follow `AGENTS.md` and `.agents/skills/autodev-protocol/SKILL.md` for autonomous execution.
- Read `.agents/PLAYBOOK.md` for build, test, and project-specific rules.
- Full protocol reference: `.agents/PROTOCOL.md`.
<!-- FORGE:END -->
