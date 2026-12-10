# Handoff

- Goal: `F2` — Forge v0.3.1 Independent Production Acceptance & Autonomous Convergence
- Verified clauses: F2-C1, F2-C2, F2-C3 (deterministic mechanism tests verified and independently reviewed in T998; full release evidence pending T999)
- Unverified clauses: F2-C4 (real-Harness independent SubAgent two-Goal isolated-host acceptance in T999)
- Completed:
  - `T000`: baseline health verified under promoted `v0.3.0` controller (`ac4307f`, 14/14 asset SHA-256 match, 70/70 unit tests pass, `proto.py check` and `hygiene_check.py` pass).
  - `T001`: `.agents/current/ACCEPTANCE.json` (`799a620`) passed independent kickoff review (`forge-coord-e28-review-T001`, epoch 28).
  - `T201`: multi-source input discovery (`discover_inputs` / `discover-inputs`), dormant `halted` new/updated-input wake in `compute_project_decision` / `project-decide`, and idempotent real external writeback execution (`cmd_execute_writeback` / `execute-writeback`) in `runtime/scripts/proto.py` (`24b43d0`) passed independent review (`forge-coord-e30-review-T201`, epoch 30, 32/32 `test_autodev_protocol.py` tests passed, `# contract: F2-C1` coverage verified, controller/workflow boundary clean).
  - `T202`: unified `compute_project_decision` across `proto.py dispatch`, `runtime/scripts/forge-loop.sh`, and all 4 runtime driver docs (`runtime/PROTOCOL.md`, `runtime/skills/autodev-protocol/SKILL.md`, `runtime/TEMPLATES.md`, `runtime/adapters/README.md`) (`fa6b6ed`) passed independent review (`forge-coord-e32-review-T202`, epoch 32, 34/34 `test_autodev_protocol.py` tests passed, `sh -n` and both `hygiene_check.py` passed, `# contract: F2-C2` coverage verified, controller/workflow boundary clean).
  - `T203`: clarified deterministic mechanism-test vs. real-Harness Agent acceptance boundary in `tests/unit/test_v03_product_acceptance.py` and `docs/ADOPTION-GUIDE.md`, verified 14/14 1-to-1 `runtime/manifest.json` + `templates/install.sh` alignment, and added `# contract: F2-C3` mechanism test (`37be13d`) passed independent review (`forge-coord-e34-review-T203`, epoch 34, 28/28 pytest passed, both `hygiene_check.py` passed, controller/workflow boundary clean).
  - `T998`: Goal F2 convergence audit (`db97a14`) passed independent review (`forge-coord-e36-review-T998`, epoch 36):
    - Full unit regression: `pytest -q tests/unit` -> **76 passed**, 1 warning (exit 0).
    - Shell syntax: `sh -n runtime/scripts/forge-loop.sh` and `sh -n templates/install.sh` -> **PASS** (exit 0).
    - Hygiene checks: `python3 .agents/scripts/hygiene_check.py` and `python3 runtime/scripts/hygiene_check.py` -> **PASS** (exit 0; `45 Markdown files checked, 0 broken links, 0 stale claims`; `3/4` clauses mapped, INFO unmapped: `F2-C4`).
    - Strict contract boundary: `F2-C1` (3 tags in `tests/unit/test_autodev_protocol.py`), `F2-C2` (2 tags in `tests/unit/test_autodev_protocol.py`), and `F2-C3` (1 tag in `tests/unit/test_v03_product_acceptance.py`) are mapped to deterministic mechanism tests; `F2-C4` is intentionally NOT faked in unit tests (both `--strict-contracts` exit 1 solely on `F2-C4`), reserved for real-Harness independent SubAgent E2E acceptance in `T999`.
    - History verification: `python3 .agents/scripts/proto.py verify-history --base-ref f1fef2edd8e945a742f04921a7b0f058d013193f` -> **PASS** (exit 0).
    - Trusted `v0.3.0` controller verification: **14/14** pinned files in `.agents/controller-version.json` (`ac4307f98850ae58b14fee175535b8dce9dc67df`) match exact SHA-256 on disk (0 mismatches).
    - Runtime manifest alignment: `runtime/manifest.json` (`runtime_assets`) has exact **14/14** 1-to-1 alignment with files under `runtime/` on disk (0 missing, 0 extra).
- Next step: execute `T999` (real-Harness independent SubAgent two-Goal product acceptance in an isolated host installed from candidate `runtime/` and record evidence in `RELEASE.json`).
