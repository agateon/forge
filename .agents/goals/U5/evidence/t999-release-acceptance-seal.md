# Goal U5 — T999 Joint Release Acceptance Seal (Forge v0.5.2 Pre-Promotion Gate)

- **Goal**: `U5` — Forge v0.5 Unified Autonomous Software Engineering System (`v0.5.0 -> v0.5.1 -> v0.5.2` Full Convergence)
- **Task**: `T999` (Pre-Promotion Gate; final `v0.5.2` tag and stable controller promotion on `main` executed separately)
- **Owner / Epoch**: `u5-coord-e163-implement-T999` / epoch `163`
- **Branch**: `dev/auto-dev`
- **Candidate Commit**: `2a95f9464a9729b6332306f0e8c5b6a86e92a62d` (`2a95f94`)
- **Product Tree Digest**: `ceaa402a11adbe6958a77b321b15424c41a80deeee069417bc4607a77e199569`
- **Target Version**: `0.5.2` (`VERSION` and `CHANGELOG.md` verified via `python3 scripts/bump_version.py check`)
- **Architecture Baseline Immutability**: `docs/research/v0.5-unified-product-architecture.md` (`SHA-256: 890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609`, `git diff 354ec94..HEAD` = `0` lines)
- **Live Verification Summary**:
  - `python3 .agents/scripts/hygiene_check.py --repo-root . --strict-contracts`: PASS (`6/6` clauses mapped, `0` broken links, `0` stale claims)
  - `python3 scripts/bump_version.py check`: PASS (`VERSION=0.5.2` consistent with `CHANGELOG.md`)
  - `pytest -q -n auto --dist worksteal tests/unit`: PASS (`217 passed, 1 skipped` — live Gitea absent, `0 failed`)
  - `proto.py check_release(..., "U5", require_verify_proof=True)`: PASS (`0` errors against `.agents/goals/U5/RELEASE.json` and `verify-T998.json`)

## 1. Stage Milestones & 12 Preceding `DONE` Tasks

| Milestone | Task | Status | Key Commit(s) | Scope Summary |
| --- | --- | --- | --- | --- |
| Baseline | `T000` | `DONE` | `25f0220`, `a0d1b17` | Baseline environment, protocol invariants, fast suite, and F12 findings inventory |
| Baseline | `T001` | `DONE` | `b9426b7` | Verbatim `U5-C1`..`U5-C6` `ACCEPTANCE.json` baseline and 6/6 executable contract tests |
| `M1-v0.5.0` | `T501` | `DONE` | `58c7f0a`, `19c821e` | Unified `.agents/coordination.json` + `.agents/goals/`, zero-dual-state migration, six-tuple identity, obligation inheritance |
| `M1-v0.5.0` | `T502` | `DONE` | `99abc30` | Multi-party capability ensemble, dual-phase artifact verification, isolated Run Handles, adaptive circuit breaker |
| `M1-v0.5.0` | `T503` | `DONE` | `a31f7ec` | `install.sh` out-of-band source identity (`--expected-sha`, `--expected-manifest-sha256`, `.tmp/` git-leak fix), concise entrypoints, v0.5.0 docs |
| `M1-v0.5.0` | `T504` | `DONE` | `a203d75` | Stage 1 migration/upgrade/rollback verification, 5-cell source identity, 4-cell regression discriminability, Stage 1 gate |
| `M2-v0.5.1` | `T505` | `DONE` | `c97e011`, `a4dd793` | Unified-layout proto lifecycle fix, per-work-unit lease CLI, `artifact_deps` early release/invalidation freeze, controlled `plan-revision` |
| `M2-v0.5.1` | `T506` | `DONE` | `143ed77`, `f2753d2` | Optimistic prepare + `verification_input_digest` CAS, bounded fair ordering (`FAIRNESS_YIELD`), `committed_tx_ids` crash recovery, conflict classification |
| `M2-v0.5.1` | `T507` | `DONE` | `e6a33de`, `6136baa`, `f00f137` | Real multi-worktree bare-Git concurrent stress & counterexamples, v0.5.1 docs/versioning, live v0.5.1 controller promotion & migration |
| `M3-v0.5.2` | `T508` | `DONE` | `bef88c8`, `f5cee8e`, `11d8b14` | Multi-independent-goal & `umbrella_ref` auto-continuation/top-level acceptance, `UNACCEPTED_GOAL_PIGGYBACK` gate & clean candidate extraction |
| `M3-v0.5.2` | `T509` | `DONE` | `45edbfe`, `e1ec6e2` | Real `v0.4.8 -> v0.5.2` upgrade/rollback E2E, dogfooding counterexample regressions, timed serial-vs-parallel benchmark (`1864.8ms` vs `784.7ms`, `2.376x`), v0.5.2 docs |
| `M3-v0.5.2` | `T998` | `DONE` | `954f250`, `2a95f94` | Holistic 4-axis integration audit (`0` blocking gaps), stdlib-only AST check, 56 proto subcommands, strict contract hygiene, historical ledger audit |

## 2. Joint `U5-C1`..`U5-C6` Acceptance Seal

| Clause | Verdict | Env | Primary Verification Evidence |
| --- | --- | --- | --- |
| `U5-C1` | `OBSERVED` / `PASS` | `TARGET` | Verbatim obligation inheritance (`goal_obligation_digest`, `KICKOFF_REVIEW_REQUIRED`), 3-party heterogeneous capability ensemble admission & negative rejection, simple CLI non-bloat. Tests: `test_u5_c1_verbatim_inheritance_and_acceptance_schema`, `test_counterexample_b_obligation_inheritance_kickoff_gate_and_delivery_contract`, `test_multi_party_capability_ensemble_admission_and_counterexamples`. |
| `U5-C2` | `OBSERVED` / `PASS` | `TARGET` | Dual-phase local/external artifact verification (acceptance rejection vs sealed archive persistence), 5-cell `install.sh` out-of-band source identity (`--expected-sha`, `--expected-manifest-sha256`, `.tmp/` parent `.git` leak closed), Forge dogfooding closed loops (`91c2213 -> 631f1e9 -> c97e011 -> f00f137`). External Agateon/Recteon honestly marked `UNOBSERVED_IN_SANDBOX`. |
| `U5-C3` | `OBSERVED` / `PASS` | `TARGET` | Zero-dual-state `v0.4.8 -> v0.5` migration live on `.agents/coordination.json` + `.agents/goals/U5/`, real multi-worktree overlapping workers + `artifact_deps` early release/invalidation freeze, cross-edge cycle rejection, multi-independent-goal & `umbrella_ref` auto-continuation and top-level acceptance. |
| `U5-C4` | `OBSERVED` / `PASS` | `TARGET` | Six-tuple trusted identity + `verification_input_digest` churn reuse vs product/contract drift rejection, progress-aware adaptive circuit breaker, `FAIRNESS_YIELD` bounded fairness, `committed_tx_ids` idempotent crash recovery, disjoint-file shared-contract conflict & serial auto-degradation, `UNACCEPTED_GOAL_PIGGYBACK` rejection & clean candidate extraction. |
| `U5-C5` | `OBSERVED` / `PASS` | `TARGET` | Isolated exploration Run Handles rejecting auto-PR branch prefixes; 7 real counterexamples (`CE-A`, `CE-B`, `F12-TMP-GIT-LEAK`, `DIRTY_SOURCE_ACCEPTED`, `T501-R1-BARE-IMPORT`, `STAGE1-LIVE-MIGRATION-PROTO-LIFECYCLE`, `MULTI-WORKTREE-CONCURRENCY-AND-PIGGYBACK`) precipitated into zero-model-cost deterministic tests. |
| `U5-C6` | `OBSERVED` / `PASS` | `TARGET` | Concise `<=12`-line natural entrypoints, timed multi-worktree benchmark (`1864.8ms` serial vs `784.7ms` parallel early-release, `2.376x` speedup, Forge vs host/tool attribution separated), `v0.4.8 -> v0.5.2 -> v0.4.8` upgrade/rollback E2E, `217 passed / 1 skipped` regression suite, immutable architecture baseline, controlled `v0.5.0 -> v0.5.1 -> v0.5.2` self-hosting convergence. |

## 3. Historical `UNOBSERVED` / `UNKNOWN` Boundary Ledger (Preserved Honestly)

No unverified external or billing claim has been fabricated or backfilled:

- `gemini_cloud_approval_ui`: `UNOBSERVED` — Cloud approval UI popup is not directly observable from this headless CLI sandbox.
- `live_local_gitea_server`: `UNOBSERVED_IN_SANDBOX` — `tests/unit/test_v045_hosting_neutrality.py::test_real_gitea_instance_unified_lifecycle_end_to_end` skipped because no live local Gitea server runs in this runner; mock Gitea & Bare Git suites pass.
- `agateon_external_host`: `UNOBSERVED_IN_SANDBOX` — External Agateon repository and live browser are not mounted in `/working_dir/c_1141b197ee610ff2`.
- `recteon_external_host`: `UNOBSERVED_IN_SANDBOX` — External Recteon repository and live browser are not mounted in `/working_dir/c_1141b197ee610ff2`.
- `llm_token_usage`: `UNKNOWN` — Token billing telemetry is unavailable in the local sandbox.
- `cloud_ci_billing_minutes`: `UNKNOWN` — External CI billing minutes are unavailable in the local sandbox.
- `external_host_wall_time`: `UNKNOWN` — External Agateon/Recteon host wall times are unavailable in the local sandbox.
- **Preserved Historical Authority Refs**:
  - `docs/research/consolidation-provenance.md` (`SHA-256: b063ef9e128ada47b20046f9c8aad05313603b5ddf0d1a9cf8194f344f32084c`)
  - `.agents/archive/F12/evidence/f12-abort-findings.md` (`SHA-256: 41ca5246bddf0e655033293bf505ae2bfe062adc2d6d2cf79f0a3aeb7f6a1ecc`)

## 4. Pre-Promotion Readiness

Goal `U5` (`v0.5.2`, candidate `2a95f9464a9729b6332306f0e8c5b6a86e92a62d`) satisfies all 6 formal acceptance clauses (`U5-C1`..`U5-C6`) with candidate-bound receipts in `.agents/goals/U5/RELEASE.json` and `0` blocking defects. Once independent review approves `T999` and transitions `T999` to `DONE`, the separate post-release sequence (`v0.5.2` merge/tag on `main`, `install.sh --expected-sha` stable controller promotion, and `dev/auto-dev` archive/halted convergence) is ready to execute.
