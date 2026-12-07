# Agateon Forge Playbook

- **Project**: Agateon Forge (*Goal-Driven Autonomous Engineering*)
- **Verify Command**: `pytest -q tests/unit/test_autodev_protocol.py`
- **Protocol Gate**: `python3 .agents/scripts/proto.py check`
- **Hygiene Gate**: `python3 .agents/scripts/hygiene_check.py`
- **Invariants**: Keep `.agents/scripts/proto.py` and `hygiene_check.py` zero-dependency Python 3.11+ stdlib only.
