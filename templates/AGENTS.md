# Forge Autonomous Engineering Entrypoint

This repository uses **Forge** autonomous engineering (unified state under `.agents/coordination.json` and `.agents/goals/<gid>/`).

- **Single deterministic entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json`, and execute the returned `next_action.driver_command` (or `next_action.recommended_command` / `runtime_resolution`) directly. Do **not** bypass Forge by ad-hoc planning, editing product code, or hand-maintaining task state outside a Forge Goal/lease.
- **Active workflow & intent routing**: `.agents/skills/autodev-protocol/SKILL.md`.
- **Full protocol reference**: `.agents/PROTOCOL.md` (state machine, CAS leases, independent review, release acceptance).
- **Project-local conventions**: `.agents/PLAYBOOK.md` and `.agents/config.json`.
