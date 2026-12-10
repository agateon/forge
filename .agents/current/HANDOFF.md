# Handoff

- Goal: `F2` — Forge v0.3.1 Independent Production Acceptance & Autonomous Convergence
- Verified clauses: none yet
- Unverified clauses: F2-C1, F2-C2, F2-C3, F2-C4
- Completed:
  - `T000`: baseline health verified under promoted `v0.3.0` controller (`ac4307f`, 14/14 asset SHA-256 match, 70/70 unit tests pass, `proto.py check` and `hygiene_check.py` pass).
  - `T001`: `.agents/current/ACCEPTANCE.json` (`799a620`) passed independent kickoff review (`forge-coord-e28-review-T001`, epoch 28); covers `F2-C1`..`F2-C4` (`REQUIRED`/`TARGET`/`independent: true`), distinguishes deterministic mechanism tests (`F2-C1`..`F2-C3`) from real-Harness independent SubAgent two-Goal isolated-host acceptance (`F2-C4`, rejecting simulated scripts), and passes `proto.py check`.
- Next step: claim and implement `T201` — multi-source input discovery, dormant-state new-input wake, and real external writeback execution in `runtime/scripts/proto.py` with unit tests in `tests/unit/test_autodev_protocol.py`.
