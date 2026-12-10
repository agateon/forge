# Handoff

- **Last Action**: `T103` independent review **REJECTED** (`c11760b`, epoch 11, `forge-coord-e11-review-T103`); `T103` returned to `TODO` (`review_rounds: 1`).
- **Verified**: `pytest -q tests/unit/test_autodev_protocol.py` (29/29 passed), `python3 .agents/scripts/hygiene_check.py` (42 Markdown files, 0 broken links, 0 stale claims), root `.agents/` controller files and `.github/workflows/**` untouched in `c11760b`.
- **Rejection Findings (Must Fix in Rework)**:
  1. **Mismatched `project-decide` `project_action` enum names (contradicts `runtime/scripts/proto.py` & `runtime/scripts/forge-loop.sh`)**:
     - Actual `project_action` values in `runtime/scripts/proto.py` (`compute_project_decision`) and `runtime/scripts/forge-loop.sh` are: `WRONG_BRANCH`, `STOP_REVOKED`, `WAIT_ACTIVE_LEASE`, `RELEASE_OR_RECOVER`, `EXECUTE_SLICE`, `BLOCKED_GOAL`, `RETRY_WRITEBACK`, `ROLLOVER_ARCHIVE_AND_TRIAGE`, `TRIAGE_AND_INIT_GOAL`, `WAIT_FOR_WORK`, `STOP_GOAL_COMPLETED`.
     - `runtime/PROTOCOL.md` (§2.2.2) and `runtime/TEMPLATES.md` (`<execution_loop>` step 1) currently document non-existent names (`STOP_SINGLE_GOAL`, `ACTIVE_LEASE`, `ROLLOVER_OR_TRIAGE`, `TRIAGE_OR_WAIT`, `ACTIVE_GOAL_WORK`) and omit `RETRY_WRITEBACK` / `BLOCKED_GOAL`; `runtime/skills/autodev-protocol/SKILL.md` also uses `STOP_SINGLE_GOAL` instead of `STOP_GOAL_COMPLETED`. Align all three files with `runtime/scripts/proto.py` and assert the real action names in `tests/unit/test_autodev_protocol.py`.
  2. **Unrecognized contract clause markers in `tests/unit/test_autodev_protocol.py`**:
     - `test_t103_runtime_docs_codify_cognition_impact_and_continuous_contract` uses `[F1-C1][F3-C1][F1-C2][F3-C2]` in a docstring, which does not match `hygiene_check.py` `DEFAULT_CONTRACT_MARKER_PATTERNS` (`0/12 mapped to contract tests`), and omits `F1-C3`/`F1-C4` (`T103` declares `clauses: [F1-C1, F1-C2, F1-C3, F1-C4]`). Add valid `# contract: F1-C1`..`F1-C4` (and `F3-C1`..`F3-C4`) markers recognized by `hygiene_check.py`.
- **Note for T104**: `test_bootstrap_trust_boundary.py` copies live `.agents/` (now containing F1 `ACCEPTANCE.json`) into a dummy repo without `T999`; fix test fixture isolation in `T104`.
- **Next Entry Point**: `REWORK` of `T103` to align `project-decide` action enums with `runtime/scripts/proto.py` and fix `hygiene_check.py` contract clause markers.
