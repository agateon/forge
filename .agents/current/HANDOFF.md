# Handoff

- Goal: `F2` — Forge v0.3.1 Independent Production Acceptance & Autonomous Convergence
- Verified clauses: none yet
- Unverified clauses: F2-C1, F2-C2, F2-C3, F2-C4
- Completed:
  - `T000`: baseline health verified under promoted `v0.3.0` controller (`ac4307f`, 14/14 asset SHA-256 match, 70/70 unit tests pass, `proto.py check` and `hygiene_check.py` pass).
  - `T001`: `.agents/current/ACCEPTANCE.json` (`799a620`) passed independent kickoff review (`forge-coord-e28-review-T001`, epoch 28).
  - `T201`: multi-source input discovery (`discover_inputs` / `discover-inputs`), dormant `halted` new/updated-input wake in `compute_project_decision` / `project-decide`, and idempotent real external writeback execution (`cmd_execute_writeback` / `execute-writeback`) in `runtime/scripts/proto.py` (`24b43d0`) passed independent review (`forge-coord-e30-review-T201`, epoch 30, 32/32 `test_autodev_protocol.py` tests passed, `# contract: F2-C1` coverage verified, controller/workflow boundary clean).
  - `T202`: unified `compute_project_decision` across `proto.py dispatch`, `runtime/scripts/forge-loop.sh`, and all 4 runtime driver docs (`runtime/PROTOCOL.md`, `runtime/skills/autodev-protocol/SKILL.md`, `runtime/TEMPLATES.md`, `runtime/adapters/README.md`) (`fa6b6ed`) passed independent review (`forge-coord-e32-review-T202`, epoch 32, 34/34 `test_autodev_protocol.py` tests passed, `sh -n` and both `hygiene_check.py` passed, `# contract: F2-C2` coverage verified, controller/workflow boundary clean).
  - `T203` (`IN_REVIEW`, `forge-coord-e33-implement-T203`, epoch 33): clarified deterministic mechanism-test vs. real-Harness Agent acceptance boundary in `tests/unit/test_v03_product_acceptance.py`, added `# contract: F2-C3` mechanism test verifying 1-to-1 `runtime/manifest.json` alignment, `install.sh --source-dir <repo> --ref HEAD --require-sha`, dormant `halted` wake via `dispatch --inputs-file`, idempotent file-sink `execute-writeback`, and `explicit_stop` (`STOP_REVOKED`) + clean recovery; documented unified decision/discovery/writeback flow, mechanism-vs-real acceptance boundary, and legal `dev/auto-dev` sync in `docs/ADOPTION-GUIDE.md` (28/28 pytest passed, both `hygiene_check.py` passed).
- Next step: independent `REVIEW` of `T203`.
