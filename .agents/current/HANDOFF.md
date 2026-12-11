# Handoff

- Goal: `F7` — Forge v0.4.2 Final Closure — verify_cmd Proof Hardening, Q-C1-C4 Evidence Audit & Stable Controller Promotion
- Completed:
  - `T000` (epoch 111, `forge-f7-e111-implement-T000`) — baseline verified on `dev/auto-dev` (`proto.py check` OK, `pytest tests/unit` 157/157 passed, zero code changes).
  - `T701` (epoch 113 implement / epoch 114 independent review `PASS`, `forge-f7-e114-review-T701`) — independently verified F7-C1 & F7-C2 hardening in commit `5a00339`: default-on `verify_cmd` proof gates, forged/tampered receipt rejection, direct-commit bypass rejection, Git-ref candidate binding, Connector 3D `ci.trusted` receipts, safe unlock preserved; 159/159 unit tests PASS.
  - `T998` (epoch 115 implement / epoch 116 independent review `PASS`, `forge-f7-e116-review-T998`) — Goal F7 convergence audit PASS (159/159 unit tests, `bump_version.py check` OK, `hygiene_check.py --strict-contracts` OK, root `.agents/` untouched).
- Blocked on `T999` (`status: TODO`, epoch 117, `forge-f7-e117-implement-T999`):
  - All `F7-C1` and `F7-C2` target-environment checks PASSED and evidence files are saved under `.agents/current/evidence/f7-c1-verify-proof-hardening.json` (`sha256: b2adc500efca825aad13fd3946a6169b8ff79c89920f8ef7782745c8560c6438`) and `.agents/current/evidence/f7-c2-qc1-qc4-closure-audit.json` (`sha256: 926f9199b55dff8b3b82d3658a74005dae6b4de5e4ee2dcaf6a77d6a363a5098`).
  - **Root cause of `proto.py check --require-release` failure**: `.agents/scripts/proto.py:919` scans `.agents/current/GOAL.md` with `re.findall(r"\b([A-Z][A-Z0-9]*\d+-C\d+)\b", goal)`, which falsely extracts **`C1-C4`** from the prose substring `Q-C1-C4` on lines 1 and 11 of `.agents/current/GOAL.md` (returning `{'F7-C1', 'F7-C2', 'C1-C4'}`), while `.agents/current/ACCEPTANCE.json` only defines `F7-C1` and `F7-C2`. This causes `release: the baseline must cover every numbered Goal clause`.
  - Because `T999` has `write_scope: []` and `GOAL.md` is a protected baseline file, `T999` was returned to `TODO` and safely unlocked without modifying `GOAL.md`.
- Verified clauses (evidence generated, pending release gate): F7-C1, F7-C2
- Next step: Add a small authorized baseline-wording fix task (or amend `GOAL.md` with `- Acceptance authorization:` in a scoped reviewed slice) to replace `Q-C1-C4` with `Q-C1..Q-C4` on lines 1 and 11 of `.agents/current/GOAL.md`, then re-run `T999` on the new candidate SHA to pass `proto.py check --require-release`.
