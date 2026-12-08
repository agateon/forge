# Agateon Forge Playbook

- **Project**: Agateon Forge (*Goal-Driven Autonomous Engineering*)
- **Verify Command**: `pytest -q tests/unit` (CI runs `pytest -q -n auto tests/unit`)
- **Protocol Gate**: `python3 .agents/scripts/proto.py check`
- **Hygiene Gate**: `python3 .agents/scripts/hygiene_check.py --strict-contracts`
- **Version Gate**: `python3 scripts/bump_version.py check` (bump via `scripts/bump_version.py bump <major|minor|patch>`, release via annotated `v*.*.*` tag on `main`)
- **Invariants**: Keep `.agents/PROTOCOL.md`, `.agents/skills/autodev-protocol/SKILL.md`, and `.agents/scripts/{proto.py,hygiene_check.py,connector_turn.py,init.sh,forge-loop.sh}` 100% project-agnostic and Python 3.11+ stdlib-only.
