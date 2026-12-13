# Agateon Forge

This repository uses **Forge** autonomous engineering.

- **Natural entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json` (or `status`), and follow [.agents/skills/autodev-protocol/SKILL.md](.agents/skills/autodev-protocol/SKILL.md).
- Overview & quick start: [README.md](README.md) ([中文](README.zh-CN.md))
- Protocol specification: [.agents/PROTOCOL.md](.agents/PROTOCOL.md)
- Adoption guide: [docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)
- Versioning & release history: [CHANGELOG.md](CHANGELOG.md) (`VERSION`, `scripts/bump_version.py`)

<!-- FORGE:BEGIN -->
# Forge Autonomous Engineering Entrypoint

This repository uses **Forge** autonomous engineering.

- **Natural entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json` (or `status`), and follow `.agents/skills/autodev-protocol/SKILL.md`.
- **Active workflow & intent routing**: `.agents/skills/autodev-protocol/SKILL.md`.
- **Full protocol reference**: `.agents/PROTOCOL.md` (state machine, CAS leases, independent review, release acceptance).
- **Project-local conventions**: `.agents/PLAYBOOK.md` and `.agents/config.json`.
<!-- FORGE:END -->
