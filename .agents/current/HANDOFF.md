# Handoff

- Goal: `F7` — Forge v0.4.2 Final Closure — verify_cmd Proof Hardening, Q-C1-C4 Evidence Audit & Stable Controller Promotion
- Completed:
  - `T000` (epoch 111, `forge-f7-e111-implement-T000`) — baseline verified on `dev/auto-dev` (`proto.py check` OK, `pytest tests/unit` 157/157 passed, zero code changes).
- Plan update:
  - `T701` (epoch 112, `forge-f7-e112-implement-T701`, `plan_update`, kept `TODO`) — implementing default-on `verify_cmd` proof across `proto.py unlock`, `check --require-release`, `verify-diff`, and `verify-history` confirmed 3 additional files outside committed `T701.write_scope` require coordinated updates so `pytest tests/unit` passes 100% without weakening F7-C1 gates: `runtime/scripts/connector_turn.py`, `tests/unit/test_connector_turn.py`, and `tests/unit/test_forge_adoption.py` (total 8 legacy fixture failures across those + the 4 already-scoped test files; 149/157 passed). Expanded `T701.write_scope` in `TASKS.yaml` and safely unlocked `T701` (`TODO`) with a clean tree.
- Verified clauses: none yet
- Unverified clauses: F7-C1, F7-C2
- Next step: re-claim and implement `T701` (epoch 113) with the updated committed `write_scope` including `runtime/scripts/connector_turn.py`, `tests/unit/test_connector_turn.py`, and `tests/unit/test_forge_adoption.py`.
