<!-- FORGE:BEGIN -->
# Forge Autonomous Engineering Entrypoint

This repository uses **Forge** autonomous engineering.

- **Natural entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json` (or `status`), and follow `.agents/skills/autodev-protocol/SKILL.md`.
- **Active workflow & intent routing**: `.agents/skills/autodev-protocol/SKILL.md`.
- **Full protocol reference**: `.agents/PROTOCOL.md` (state machine, CAS leases, independent review, release acceptance).
- **Project-local conventions**: `.agents/PLAYBOOK.md` and `.agents/config.json`.
<!-- FORGE:END -->
