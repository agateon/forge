# Goal `U5` (`Forge v0.5`) Holistic 4-Axis Integration Audit, Contract Hygiene & Historical Unobserved Ledger Check

- **Task**: `T998` (`M3-v0.5.2`)
- **Goal**: `U5` (`U5-C1`–`U5-C6`)
- **Worker / Epoch**: `u5-coord-e161-implement-T998` / epoch `161`
- **Branch / Base SHA / Claimed HEAD**: `dev/auto-dev` / `e1ec6e2` / `66de1f0`
- **Verdict**: **PASS** (`0` blocking gaps; ready for `T999` final joint `v0.5.2` release seal)
- **Companion Machine-Readable Evidence**: [t998-holistic-4axis-audit.json](t998-holistic-4axis-audit.json)

## 1. Live Verification Gates (Executed Fresh on `66de1f0`)

| Gate Command | Exit | Observed Result |
| --- | --- | --- |
| `python3 .agents/scripts/hygiene_check.py --repo-root . --strict-contracts` | `0` | `6/6` `U5-C1`–`U5-C6` clauses mapped; `101` Markdown files checked, `0` broken links, `0` stale claims |
| `python3 .agents/scripts/proto.py check` | `0` | `[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.` |
| `python3 scripts/bump_version.py check` | `0` | `[version] OK: VERSION=0.5.2 and CHANGELOG.md are valid and consistent.` |
| `pytest -q -n auto --dist worksteal tests/unit` | `0` | `218` total: `217 passed`, `1 skipped` (`test_real_gitea_instance_unified_lifecycle_end_to_end`, no live local Gitea instance), `0 failed`, `0 errors` |
| `git diff 354ec94..HEAD -- docs/research/v0.5-unified-product-architecture.md` | `0` | `0` diff lines; baseline SHA-256 `890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609` immutable |

## 2. Axis 1 — Local & Module Integrity

- **Pure Python 3.11+ Stdlib-Only AST Audit**: Direct AST inspection confirmed `0` third-party imports and `0` bare `import coordination` statements across all core runtime modules:
  - `runtime/scripts/forge_lib/coordination.py` (`5017` lines), `auto_exec.py` (`2393` lines), `research_evidence.py` (`994` lines), `runtime/scripts/proto.py` (`8564` lines), `connector_turn.py` (`851` lines), and `hygiene_check.py` (`522` lines).
- **Zero Dual-State Live Layout**: `.agents/coordination.json` and `.agents/goals/U5/` are active while legacy `.agents/lock.json` and `.agents/current/` are absent. The live promoted controller is `v0.5.1` (`6136baa39af417a306c956c5166e543a02588916`), `VERSION` is `0.5.2`, and `runtime/manifest.json` tracks `20` `runtime_assets`, `4` `init_templates`, `2` `optional_ci_templates`, `1` legacy migration, and `8` preserved host paths.
- **`proto.py` Unified/Legacy Lifecycle Parity**: All `56` CLI subcommands (including all `11` legacy-to-unified lifecycle commands plus all `20` new `v0.5` coordination/ensemble/artifact/concurrency/multi-goal/anti-piggyback commands) operate cleanly without resurrecting `.agents/lock.json` or `.agents/current/`.
- **`templates/install.sh` Out-of-Band Source Identity**: Verified presence and execution coverage of `--expected-manifest-sha256`, `--expected-sha`, `_verify_trusted_source_identity`, byte-for-byte `git show <expected_sha>:<src>`, and exact `git rev-parse --show-toplevel` boundary enforcement closing `DIRTY_SOURCE_ACCEPTED` and the `.tmp/` parent-`.git` leak.

## 3. Axis 2 — Vertical End-to-End Flow

- **`v0.4.8 -> v0.5.0 -> v0.5.1 -> v0.5.2` Progression**:
  - `T000`–`T001` (`a0d1b17`, `b9426b7`): verified `v0.4.8` baseline, `ACCEPTANCE.json` verbatim obligations, and `6/6` contract baseline tests.
  - `M1-v0.5.0` (`T501`–`T504`, `58c7f0a`–`a203d75`): unified state foundation, `v0.4.8 -> v0.5.0 -> v0.4.8` migration/upgrade/rollback ([v050-migration-upgrade-rollback.json](v050-migration-upgrade-rollback.json)), 5-cell source identity & 4-cell discriminability ([v050-source-identity-and-discriminability.json](v050-source-identity-and-discriminability.json)).
  - `M2-v0.5.1` (`T505`–`T507`, `a4dd793`–`6136baa`, promoted live at `f00f137`): activated bounded same-goal concurrency, `artifact_deps` early release/invalidation freeze, optimistic `verification_input_digest` CAS, fair ordering, crash recovery, and conflict degradation.
  - **Real Live `v0.5.1` Self-Hosting Chain**: `f00f137` (promoted `v0.5.1` controller on unified layout) → `bef88c8` (`T508` implemented on live unified layout) → `11d8b14` (post-promotion cleanup) → `e1ec6e2` (`T509` completed & approved).
  - `M3-v0.5.2` (`T508`–`T509`, `f5cee8e`, `e1ec6e2`): multi-independent-goal & `umbrella_ref` auto-continuation, `UNACCEPTED_GOAL_PIGGYBACK` gate, and full `v0.4.8 -> v0.5.2` CLI & rollback E2E (`test_v048_to_v052_real_upgrade_full_cli_surface_and_clean_rollback`) covering `init-goal` (`KICKOFF_REVIEW_REQUIRED`) through `claim-unit`, `publish-artifact`, `integrate-unit`, `check-umbrella`, and `check-release-gate`.

## 4. Axis 3 — Horizontal Cross-Feature & Counterexample Regressions

Every real counterexample discovered across `F12` and `U5` has been precipitated into an executable, zero-model-cost deterministic regression test:

| Counterexample | Root Fix (Task / Commit) | Deterministic Regression Test |
| --- | --- | --- |
| **Counterexample A** (Natural entrypoints `<=12` lines: `AGENTS.md` 9L, `templates/{AGENTS,CLAUDE}.md` 8L) | `T503` / `a31f7ec` | `tests/unit/test_v050_unified_foundation.py::test_counterexample_a_concise_natural_entrypoints_and_host_injection` |
| **Counterexample B** (`KICKOFF_REVIEW_REQUIRED` & `goal_obligation_digest` non-weakening) | `T501` / `58c7f0a` | `tests/unit/test_v050_unified_foundation.py::test_counterexample_b_obligation_inheritance_kickoff_gate_and_delivery_contract` |
| **`F12` `.tmp/` Parent-`.git` Leak** (`rev-parse --show-toplevel` isolation) | `T503` / `a31f7ec` | `tests/unit/test_v050_unified_foundation.py::test_install_sh_tmp_subdir_does_not_leak_parent_git_head` |
| **`DIRTY_SOURCE_ACCEPTED`** (5-cell out-of-band source identity) | `T503` / `a31f7ec` | `tests/unit/test_v050_unified_foundation.py::test_install_sh_five_cell_out_of_band_source_identity_and_v05_upgrade_preservation` |
| **`T501` R1 Bare-Import AST Defect** (`auto_exec.py` stdlib loader) | `T501` / `19c821e` | `tests/unit/test_v052_multigoal_and_convergence.py::test_u5_dogfooding_counterexamples_precipitated_as_deterministic_regressions` |
| **Stage 1 Live-Migration `proto.py` Lifecycle** (`91c2213` → `631f1e9` → `c97e011` → `f00f137`) | `T505` / `c97e011` | `tests/unit/test_v051_concurrency_and_dag.py::test_unified_layout_full_lifecycle_regression_no_dual_state` |
| **Multi-Worktree Concurrency & `UNACCEPTED_GOAL_PIGGYBACK`** | `T505`–`T508` / `a4dd793`–`f5cee8e` | `tests/unit/test_v051_concurrency_and_dag.py::test_real_multi_worktree_bare_git_concurrent_stress_and_counterexamples` & `tests/unit/test_v052_multigoal_and_convergence.py::test_real_bare_git_anti_piggyback_and_clean_candidate_extraction` |

## 5. Axis 4 — Global Goal `U5-C1`..`U5-C6` Mapping & Historical Unobserved Ledger

| Clause | Tasks / Key Commits | Contract & Integration Tests | Evidence Files | Status |
| --- | --- | --- | --- | --- |
| **`U5-C1`** | `T001`, `T501`, `T502`, `T504`, `T509` (`b9426b7`, `58c7f0a`, `99abc30`, `e1ec6e2`) | `test_u5_c1_verbatim_inheritance_and_acceptance_schema`, `test_counterexample_b_*`, `test_multi_party_capability_ensemble_*` | `ACCEPTANCE.json`, [v050-source-identity-and-discriminability.json](v050-source-identity-and-discriminability.json), [v052-end-to-end-closed-loop-and-economics.json](v052-end-to-end-closed-loop-and-economics.json) | **VERIFIED** (with explicit boundaries) |
| **`U5-C2`** | `T001`, `T501`, `T502`, `T503`, `T504`, `T509` (`58c7f0a`, `99abc30`, `a31f7ec`, `e1ec6e2`) | `test_u5_c2_real_host_closed_loop_and_offline_anchor_non_weakening`, `test_dual_phase_external_artifact_*`, `test_install_sh_five_cell_*`, `test_install_sh_tmp_subdir_*` | [v050-source-identity-and-discriminability.json](v050-source-identity-and-discriminability.json), [v050-stage1-host-loop-and-gate.md](v050-stage1-host-loop-and-gate.md), [v052-stage3-attribution-report.md](v052-stage3-attribution-report.md) | **VERIFIED** (with explicit boundaries) |
| **`U5-C3`** | `T001`, `T501`, `T505`, `T507`, `T508` (`58c7f0a`, `a4dd793`, `6136baa`, `f00f137`, `f5cee8e`) | `test_u5_c3_tasks_dag_acyclicity_and_post_migration_write_scope`, `test_v048_to_v05_migration_*`, `test_unified_layout_full_lifecycle_*`, `test_real_multi_worktree_*`, `test_multi_independent_goals_*`, `test_shared_umbrella_ref_*` | [v050-migration-upgrade-rollback.json](v050-migration-upgrade-rollback.json), [v052-end-to-end-closed-loop-and-economics.json](v052-end-to-end-closed-loop-and-economics.json) | **VERIFIED** |
| **`U5-C4`** | `T001`, `T502`, `T505`, `T506`, `T507`, `T508` (`99abc30`, `a4dd793`, `f2753d2`, `6136baa`, `f5cee8e`) | `test_u5_c4_pre_promotion_gate_separation_and_anti_piggyback_anchor`, `test_six_tuple_*`, `test_progress_aware_adaptive_circuit_breaker_*`, `test_integrate_unit_*`, `test_bounded_fair_cas_*`, `test_committed_tx_ids_*`, `test_conflict_classifier_*`, `test_real_bare_git_anti_piggyback_*` | [v050-source-identity-and-discriminability.json](v050-source-identity-and-discriminability.json), [v052-end-to-end-closed-loop-and-economics.json](v052-end-to-end-closed-loop-and-economics.json) | **VERIFIED** |
| **`U5-C5`** | `T001`, `T502`, `T504`, `T509` (`99abc30`, `a203d75`, `e1ec6e2`) | `test_u5_c5_f12_counterexample_evidence_and_regression_tracking`, `test_isolated_exploration_run_handles_*`, `test_u5_dogfooding_counterexamples_*` | [v050-stage1-host-loop-and-gate.md](v050-stage1-host-loop-and-gate.md), [v052-stage3-attribution-report.md](v052-stage3-attribution-report.md) | **VERIFIED** |
| **`U5-C6`** | `T001`, `T503`, `T504`, `T507`, `T509` (`a31f7ec`, `a203d75`, `6136baa`, `f00f137`, `11d8b14`, `e1ec6e2`) | `test_u5_c6_baseline_version_and_protocol_integrity`, `test_counterexample_a_*`, `test_v048_to_v052_real_upgrade_*`, `test_v05_unified_architecture_baseline_remains_immutable` | [v050-migration-upgrade-rollback.json](v050-migration-upgrade-rollback.json), [v052-end-to-end-closed-loop-and-economics.json](v052-end-to-end-closed-loop-and-economics.json), [v052-stage3-attribution-report.md](v052-stage3-attribution-report.md) | **VERIFIED** (with explicit boundaries) |

### Historical `UNOBSERVED` / `UNKNOWN` Ledger Verification

Per `.agents/goals/U5/ACCEPTANCE.json` (`historical_unobserved_ledger_policy.preserve_unobserved_and_unknown = true`, `forbid_retroactive_fabrication = true`), both preserved historical references (`docs/research/consolidation-provenance.md` and `.agents/archive/F12/evidence/f12-abort-findings.md`) remain intact, and all non-local/unbilled boundaries remain recorded honestly without retroactive backfill or obligation weakening:

- **Gemini cloud approval UI**: `UNOBSERVED`
- **Live local Gitea instance**: `UNOBSERVED_IN_SANDBOX` (explicitly skipped by pytest)
- **External Agateon & Recteon repositories / live browsers**: `UNOBSERVED_IN_SANDBOX`
- **LLM token usage, cloud CI billing minutes, external host wall time**: `UNKNOWN`
