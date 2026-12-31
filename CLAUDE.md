<!-- FORGE:BEGIN -->
# Forge Autonomous Engineering Entrypoint

This repository uses **Forge** autonomous engineering (unified state under `.agents/coordination.json` and `.agents/goals/<gid>/`).

- **Natural entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json` (or `python3 .agents/scripts/proto.py status --json` and follow `next_action.recommended_command`), or drive externally via `python3 .agents/scripts/forge-loop.py --driver-managed`, and follow `.agents/skills/autodev-protocol/SKILL.md`.
- **Release & versioning authority**: Read `RELEASE_POLICY.md` and include it in `GOAL.md` `## Authority Refs`.
- **Active workflow & intent routing**: `.agents/skills/autodev-protocol/SKILL.md`.
- **Full protocol reference**: `.agents/PROTOCOL.md` (state machine, CAS leases, independent review, release acceptance).
- **Project-local conventions**: `.agents/PLAYBOOK.md` and `.agents/config.json`.
- **Overview, adoption & changelog**: `README.md` (`README.zh-CN.md`), `docs/ADOPTION-GUIDE.md`, `CHANGELOG.md` (`VERSION`, `scripts/bump_version.py`).
<!-- FORGE:END -->
