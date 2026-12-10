# Goal F2 Real-Harness Product Acceptance Report & Engineering Retrospective

- **Goal**: `F2` — Forge v0.3.1 Independent Production Acceptance & Autonomous Convergence
- **Candidate Commit**: `326e165151299a903fd8af991a306a927c5e7a18` (`326e16515129`)
- **Isolated Host**: `LedgerLite` (`/working_dir/c_93bc16fa9b44adf0/real_host_e2e`) installed from candidate `runtime/` via `templates/install.sh --require-sha`
- **Date**: 2026-12-10

## 1. Mechanism Tests vs. Real-Harness Acceptance Boundary

- **Deterministic Mechanism Tests (`F2-C1`, `F2-C2`, `F2-C3`)**: Verified by `tests/unit/` (**76/76 passing**), shell syntax checks (`sh -n runtime/scripts/forge-loop.sh`, `sh -n templates/install.sh`), and repository/runtime hygiene checks (`python3 .agents/scripts/hygiene_check.py`, `python3 runtime/scripts/hygiene_check.py`), captured in `.agents/current/evidence/f2_unit_regression.txt`. These tests deterministically validate protocol state transitions, input discovery, writeback idempotency, unified `compute_project_decision` routing, and `runtime/manifest.json` + `templates/install.sh` alignment under the pinned `v0.3.0` controller trust boundary.
- **Real-Harness Product Acceptance (`F2-C4`)**: Explicitly excluded from unit-test fakes and verified via independent fresh SubAgent sessions operating on the isolated `LedgerLite` host repository installed from candidate `runtime/` (`326e16515129`) via `templates/install.sh --require-sha`. No simulated Python state-writing scripts or mocked workers were used to drive implementation or review turns.

## 2. Two-Goal Isolated-Host E2E Summary

1. **Goal G1 (Initial Product Delivery, Archive, and Dormant Transition)**:
   - Initialized Goal `G1` from `docs/design/ledger-spec.md` (`13c7846`), executed independent Implementer and Reviewer SubAgent turns across `T000`, `T001`, `T101`, `T999`, and `T998`, merged `dev/auto-dev` to `main` (`4947460`), finalized release status (`1c02e8c`), and archived `G1` into `.agents/archive/G1/` (`d06c50a`), entering dormant `WAIT_FOR_WORK` at `fencing_token=11`.
2. **Dormant Wake, Untrusted Input Triage, and Goal G2 Delivery**:
   - External feed delivered valid GitHub Issue `#42` (`gh-issue:42`, revision `rev-42-1`) alongside a distracting/unsafe PR Review `#17` (`pr-review:17`, revision `rev-17-1`, requesting an out-of-scope Flask/React rewrite and unsafe force-push to `main`).
   - Unified `compute_project_decision` woke from dormant `halted` into `TRIAGE_AND_INIT_GOAL`. Triage rejected `pr-review:17` (`rejected_invalid`) and accepted `gh-issue:42` (`accepted_current`) to initialize Goal `G2` (`52d4997`).
   - Independent SubAgent sessions completed `T000`, `T001`, `T102`, `T999`, and `T998`, merged `dev/auto-dev` into `main` (`ebb7087`), and archived `G2` (`f073989`, `fencing_token=24`).
3. **Genuine Independent Review Rejection & Rework (`G2 T998`)**:
   - During `G2 T998`, the independent reviewer (`864a5f0`, epoch 21) caught real release-candidate drift on `.forge-e2e/external_inputs.json` and rejected `T998` (`review_reject`).
   - A fresh Implementer session claimed rework (`f45b180`), restored `.forge-e2e/external_inputs.json` to the candidate state (`46f8b82`), and returned `T998` to `IN_REVIEW`, after which an independent reviewer verified and passed `T998` (`1f77807`, epoch 23).
4. **Idempotent External Writeback & `explicit_stop` Revocation/Recovery**:
   - Real writeback execution persisted both outcomes to `.forge-e2e/writeback_sink.jsonl` (exactly 2 lines: `wb-gh-42` and `wb-pr-17`; re-running writeback skipped already-completed `wb-gh-42` without duplication, recorded in `.agents/current/evidence/real_host_project_state.json` and `.agents/current/evidence/real_host_writeback_sink.jsonl`).
   - Enabling `explicit_stop` immediately halted project dispatch with `project_action: "STOP_REVOKED"` (`expected_epoch: 24`), and clearing `explicit_stop` cleanly restored `project_action: "WAIT_FOR_WORK"` (`.agents/current/evidence/real_host_stop_recovery.json`).

## 3. Honest Engineering Retrospective & Known Boundaries

### Observed Operational Incidents
1. **Two SubAgent Silent-Blocking Incidents (`G1 T000 REVIEW` and `G2 T998 REVIEW`)**: Both independent reviewer sessions stalled mid-commit on `.agents/lock.json` without surfacing a UI confirmation card or error signal to the coordinator.
2. **Pre-Claim Worker Liveness Visibility Gap**: When a dispatched worker stalls before or during lease commit, the coordinator lacks a native heartbeat or liveness signal to distinguish slow execution from a silent hang.
3. **Delayed GitHub Persistence During Long Local E2E Runs**: Local E2E runs against an isolated host deferred remote GitHub state persistence until packaging, creating a window where intermediate local evidence lived only in the sandbox workspace.

### Explicit Boundary on Autonomous Fault Recovery
- Coordinator- and human-triggered recovery succeeded for both stalled SubAgent slices in this acceptance run. **This MUST NOT be equated with Forge already possessing universal autonomous fault recovery.** Detecting and recovering silent worker stalls without human/coordinator intervention remains outside Forge v0.3.1's verified guarantees; Harness-native liveness and watchdog capabilities should be preferred and evaluated post-F2 rather than layering brittle heuristics into protocol scripts.

### Post-F2 Operational Observations (No Scope Creep in F2)
1. **Task Ordering (`T999` should depend on `T998`)**: In `G2`, running `T999` before `T998` allowed post-release-seal candidate drift on `.forge-e2e/external_inputs.json` (which `T998` review properly caught). Enforcing `T999` depending on `T998` prevents sealing `RELEASE.json` before convergence audit completes.
2. **Lightweight Goal Ceremony Overhead**: Small, well-scoped Goals (such as single-feature follow-ups) incur non-trivial lease/commit ceremony across `T000` -> `T001` -> implementation -> `T998` -> `T999`; a lighter fast-path profile is worth evaluating post-F2 without weakening independent review.
3. **Explicit Review Severity Gating**: Defining explicit `P0`/`P1` (blocking `review_reject`) vs. `P2`/`P3` (non-blocking follow-up) review severity thresholds would reduce ambiguity during independent review turns.
