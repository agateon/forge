# Handoff

- Goal: `F2` — Forge v0.3.1 Independent Production Acceptance & Autonomous Convergence
- Verified clauses: none yet
- Unverified clauses: F2-C1, F2-C2, F2-C3, F2-C4
- Completed:
  - `T000`: baseline health verified under promoted `v0.3.0` controller (`ac4307f`, 14/14 asset SHA-256 match, 70/70 unit tests pass, `proto.py check` and `hygiene_check.py` pass).
  - `T001`: `.agents/current/ACCEPTANCE.json` (`799a620`) passed independent kickoff review (`forge-coord-e28-review-T001`, epoch 28).
- Ready for independent review:
  - `T201` (`IN_REVIEW`, epoch 29): implemented `discover_inputs` + CLI `discover-inputs`, `project_policy.input_sources` (`design_globs`, `external_feed`, `writeback_sink`), dormant `halted` new/updated-input wake in `compute_project_decision` / `project-decide` (with `WAIT_FOR_WORK` anti-busy-polling and `STOP_REVOKED` precedence), and idempotent real external writeback execution (`cmd_execute_writeback` / `execute-writeback`) in `runtime/scripts/proto.py`; added `# contract: F2-C1` mechanism tests in `tests/unit/test_autodev_protocol.py` (32 passed).
- Next step: run independent `REVIEW` of `T201` (verify `F2-C1` mechanism tests, edge cases, and write scope).
