# Handoff

- Goal: `F2` — Forge v0.3.1 Independent Production Acceptance & Autonomous Convergence
- Verified clauses: none yet
- Unverified clauses: F2-C1, F2-C2, F2-C3, F2-C4
- Completed: `T000` baseline health verified under promoted `v0.3.0` controller (`ac4307f`, 14/14 asset SHA-256 match, 70/70 unit tests pass, `proto.py check` and `hygiene_check.py` pass).
- In review: `T001` — established `.agents/current/ACCEPTANCE.json` covering `F2-C1`..`F2-C4` (`REQUIRED`/`TARGET`/`independent: true`), explicitly distinguishing deterministic mechanism tests (`F2-C1`..`F2-C3`) from real-Harness independent SubAgent two-Goal isolated-host acceptance (`F2-C4`, rejecting simulated Python state-writing scripts).
- Next step: run independent kickoff review for `T001` to verify `.agents/current/ACCEPTANCE.json` against `.agents/current/GOAL.md` and `.agents/RELEASE-ACCEPTANCE.md`.
