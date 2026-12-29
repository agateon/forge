# Agateon Forge Playbook

- **Project**: Agateon Forge (*Goal-Driven Autonomous Engineering*)
- **Verify Command**: `pytest -q -n auto --dist worksteal tests/unit` (Windows smoke: `python -m pytest -q tests/unit/ -m windows_smoke`)
- **Protocol Gate**: `python3 .agents/scripts/proto.py check` and `python3 .agents/scripts/proto.py check-neutral` (on `main`)
- **Controller Sync Gate**: `python3 scripts/sync_controller.py --check --json`
- **Hygiene Gate**: `python3 .agents/scripts/hygiene_check.py --strict-contracts`
- **Version & Release Gate**: `python3 scripts/bump_version.py check` (follow `RELEASE_POLICY.md`; bump via `scripts/bump_version.py bump <major|minor|patch>`, release via annotated `v*.*.*` tag on `main`)
- **Invariants**: Keep `.agents/PROTOCOL.md`, `.agents/skills/autodev-protocol/SKILL.md`, and `.agents/scripts/{proto.py,hygiene_check.py,connector_turn.py,init.sh,forge-loop.sh,forge-loop.py,forge_lib/*}` 100% project-agnostic and Python 3.11+ stdlib-only.
