# Decisions (F5)

## D-F5-01 (T503 / F5-C4): Retain Per-Slice Remote CAS Over Bounded Single-Coordinator Exclusivity Batching

- **Date**: 2026-12-11
- **Status**: Accepted (`F5-C4` / `K-C4`)
- **Context**: `docs/research/v0.4x-engineering-cognition.md` §4.4 requires an evidence-based conditional evaluation of whether a bounded single-coordinator exclusivity optimization (batching multiple local slices under one remote lease before pushing) is provably safe and worthwhile versus retaining the current **per-slice remote CAS** (`lock_mode: "per_slice_remote_cas"`), while sharing identical authority, lease, candidate, and recovery semantics with future `v0.5` (`P`) unified lease management.
- **Counterexample Evaluation (6 Required Safety & Recovery Cases — Verified in `tests/unit/test_v041_execution_cost_and_contract.py`)**:
  1. **Competing driver / concurrent claim on same remote ref**: Under `per_slice_remote_cas`, a concurrent driver pushing a claim commit causes non-force `git push` CAS rejection (`SKIP`) before any product work begins; batching local slices without remote claim confirmation widens the wasted-work window across multiple slices.
  2. **Lease expiry / revocation mid-slice**: `per_slice_remote_cas` checks `explicit_stop` / `authorization_revoked` (`STOP_REVOKED`) and remote `fencing_token` before every slice lock and unlock; an expired lease is cleanly reclaimed with monotonic `fencing_token + 1`, preventing stale coordinators from overwriting newer remote state.
  3. **Sandbox crash / loss before push**: A pre-claim crash leaving only `.agents/lock.json` dirty is deterministically detected (`pre_claim_anomaly`, `safe_auto_recoverable: true`) and recovered by `recover-preclaim` without data loss.
  4. **Unpushed candidate recovery**: When a crash leaves dirty product files alongside `.agents/lock.json`, `recover-preclaim` refuses automatic discard (`safe_auto_recoverable: false`), preserving unpushed work for explicit inspection; batching multiple unpushed slices would compound unpushed blast radius on ephemeral cloud sandboxes.
  5. **Batch CAS push failure / non-FF rejection**: When the remote branch advances during execution, non-force `git push` rejects the stale push atomically; keeping each slice bound to one remote CAS commit bounds rollback/re-sync to at most 1 slice instead of a multi-slice local queue.
  6. **Illegal history rewrite / non-linear ref rejection**: `verify-history` rejects non-monotonic `fencing_token` regressions and forged lock transitions, preserving an auditable linear remote ledger.
- **Decision**:
  - **Retain `per_slice_remote_cas`** as the sole lock state machine in `v0.4.1` (`execution_contract.git_protocol.lock_mode = "per_slice_remote_cas"`).
  - Do **not** introduce a second lock state machine (`local_only` / `per_milestone` deferred push) or any premature `v0.5` parallel scheduler.
  - Maintain 100% forward compatibility with `v0.5` (`P`) unified lease semantics: authority files, monotonic `fencing_token`, candidate SHA verification, and remote CAS recovery remain unchanged.
  - Track real engineering overhead via observable `proto.py metrics --json` `engineering_cost` (`runtime_asset_count`, `init_template_count`, `duplicate_authority_points`, `research_evidence`, `execution_overhead`) with zero fabricated savings percentages; revisit bounded single-coordinator batching only if empirical `execution_overhead` demonstrates material bottleneck without regressing any of the 6 counterexamples.
