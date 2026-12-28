# Agateon Forge

This repository uses **Forge** autonomous engineering.

- **Natural entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json` (or `status`), and follow [.agents/skills/autodev-protocol/SKILL.md](.agents/skills/autodev-protocol/SKILL.md).
- **Release & versioning authority (mandatory for any release-related Goal)**: Read [RELEASE_POLICY.md](RELEASE_POLICY.md) and include it in `GOAL.md` `## Authority Refs`. Versions identify formally accepted, authorized external deliveries—never review/rework rounds; iterate via commit SHA, PR #, CI run ID, and `CHANGELOG.md` `## [Unreleased]`; never rewrite published tags/releases; never bump `VERSION` or push a tag without full acceptance, actual `main` delivery, and valid release authorization.
- Overview & quick start: [README.md](README.md) ([中文](README.zh-CN.md))
- Protocol specification: [.agents/PROTOCOL.md](.agents/PROTOCOL.md)
- Adoption guide: [docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)
- Versioning & release history: [CHANGELOG.md](CHANGELOG.md) (`VERSION`, `scripts/bump_version.py`)
