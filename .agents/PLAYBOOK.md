# Agateon Forge Playbook

- **Project**: Agateon Forge (*Goal-Driven Autonomous Engineering*)
- **Verify Command**: `pytest -q tests/unit`
- **Protocol Gate**: `python3 .agents/scripts/proto.py check`
- **Hygiene Gate**: `python3 .agents/scripts/hygiene_check.py --strict-contracts`
- **Invariants**: Keep `.agents/scripts/proto.py`, `hygiene_check.py`, and `connector_turn.py` 100% project-agnostic and zero-dependency Python 3.11+ stdlib only.
