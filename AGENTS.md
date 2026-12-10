# Fixture instructions
Use a standard-library Python health command and preserve this repository instruction.

<!-- FORGE:BEGIN -->
# Project Agent Entrypoint

- **Branch First**: Never inspect `.agents/` or claim tasks on `main`. Run `python3 .agents/scripts/proto.py status` first and switch to `integration_branch` (in `.agents/config.json`).
- Follow `.agents/skills/autodev-protocol/SKILL.md` for autonomous execution.
- Read `.agents/PLAYBOOK.md` for build, test, and project-specific rules.
- Full protocol reference: `.agents/PROTOCOL.md`.
<!-- FORGE:END -->
