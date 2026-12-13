# Stage 3 (`v0.5.2`) Real-Host Closed-Loop, Attribution Economics & Convergence Report

- **Task**: `T509` (`M3-v0.5.2` Real-Host E2E Closed-Loop, Attribution Economics, `v0.4.8 -> v0.5.2` Upgrade/Rollback & Docs Convergence)
- **Goal**: `U5` (`U5-C1`, `U5-C2`, `U5-C3`, `U5-C4`, `U5-C5`, `U5-C6`)
- **Base SHA / Claimed HEAD**: `11d8b14` / `382a0c443caf31662392831224b7e1de1eaff13f`
- **Companion Machine-Readable Evidence**: [v052-end-to-end-closed-loop-and-economics.json](v052-end-to-end-closed-loop-and-economics.json)

## 1. Sandbox Inventory & Honest Boundary Ledger

Inspection of `/working_dir/c_1141b197ee610ff2` confirmed only `forge` and `artifacts/` are mounted locally; no external Agateon/Recteon repositories or live browser instances are present.

| Surface / Host | Stage 3 (`v0.5.2`) Status | Exact Boundary / Reason |
| --- | --- | --- |
| `forge` (real dogfooding host, `dev/auto-dev`) | **OBSERVED & VERIFIED** | Running live on unified `.agents/coordination.json` + `.agents/goals/U5/`; full `U5-C1`–`U5-C6` CLI surface, `v0.4.8 -> v0.5.2` upgrade/rollback, real dogfooding closed loops, and timed multi-worktree benchmark executed locally. |
| Agateon external host repo (visual/UI) | **`UNOBSERVED_IN_SANDBOX`** | External Agateon repository and live browser are not mounted in `/working_dir/c_1141b197ee610ff2`; zero external host numbers fabricated. |
| Recteon external host repo (visual/UI) | **`UNOBSERVED_IN_SANDBOX`** | External Recteon repository and live browser are not mounted in `/working_dir/c_1141b197ee610ff2`; zero external host numbers fabricated. |
| Live local Gitea server | **`UNOBSERVED_IN_SANDBOX`** | `test_real_gitea_instance_unified_lifecycle_end_to_end` skipped by pytest (`No live local Gitea instance available in this runner environment.`); all offline, Bare Git, and mock Gitea/GitHub hosting tests passed. |
| Gemini cloud approval UI | **`UNOBSERVED`** | Cloud approval UI is not directly observable from the local CLI sandbox. |

## 2. Real-Host Observation → Defect → Fix → Deterministic Regression Loops (`U5-C5`)

1. **Live Self-Hosting Migration Counterexample (`91c2213` → rollback `631f1e9` → `T505` `c97e011` → live `f00f137` + `bef88c8`)**:
   - **Observation**: Promoting `v0.5.0` live on `forge` (`91c2213`) migrated `.agents/lock.json` + `.agents/current/` to `.agents/coordination.json` + `.agents/goals/U5/`, immediately exposing legacy-layout assumptions in `proto.py status` / `lock` and requiring rollback (`631f1e9`).
   - **Fix & Live Re-Verification**: `T505` (`c97e011`) migrated the full `proto.py` lifecycle (`status`, `next`, `dispatch`, `project-decide`, `lock`, `deliver-result`, `record-review`, `run-verify`, `unlock`, `verify-diff`, `check`) to operate natively on unified `.agents/coordination.json` + `.agents/goals/<goal_id>/` without resurrecting legacy files; verified live on `forge` (`f00f137`, `bef88c8`).
   - **Zero-Model-Cost Regression**: Precipitated into `tests/unit/test_v052_multigoal_and_convergence.py::test_u5_dogfooding_counterexamples_precipitated_as_deterministic_regressions`.
2. **`T501` R1 Bare-Import AST Defect & `F12` Counterexamples (`c_1382fae9204abef2` → `19c821e`)**:
   - **Observation**: Independent Reviewer R1 (`c_1382fae9204abef2`) **REJECTED (P1)** `T501` on a bare `import coordination` in `runtime/scripts/forge_lib/auto_exec.py`; archived `F12` baseline findings also recorded the `install.sh` `.tmp/` parent-`.git` leak and Counterexamples A/B (`AGENTS.md`/`CLAUDE.md` natural entrypoints & `KICKOFF_REVIEW_REQUIRED`).
   - **Fix & Zero-Model-Cost Regressions**: Fixed in `19c821e` (`T501`) and `T503`, and precipitated into deterministic AST, `.tmp/` isolation, and `KICKOFF_REVIEW_REQUIRED` tests in `tests/unit/test_v050_unified_foundation.py` and `tests/unit/test_v052_multigoal_and_convergence.py`.
3. **Post-`v0.5.1` Promotion Unified-Layout Cleanup (`11d8b14`)**:
   - **Observation**: Live `v0.5.1` promotion (`f00f137`) surfaced duplicate `AGENTS.md` pointer blocks, `.agents/goals/U5/GOAL.md` relative link depth, and `test_bootstrap_trust_boundary.py` unified-layout isolation issues.
   - **Fix & Regression**: Resolved in `11d8b14` and guarded continuously by `hygiene_check.py --strict-contracts` and `tests/unit/test_bootstrap_trust_boundary.py`.

## 3. Comparable Serial-vs-Parallel Multi-Worktree Benchmark (`U5-C3`, `U5-C5`)

Executed locally in `/tmp/u5_t509_bench` (cleaned up post-run) on identical 3-unit Git worktree workloads (`T1`: `350 ms` pre-artifact + `350 ms` post-artifact; `T2`: `700 ms` independent; `T3`: `400 ms` consuming `T1`'s `schema-v1` via `artifact_deps`; theoretical serial work `1800 ms`, theoretical parallel critical path `750 ms`):

| Mode | `max_concurrency` | Measured Wall Time | `T3` Early Release | Critical Path Ratio | Speedup | Human Touches | LLM Tokens / Cloud CI Billing |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Serial | `1` | `1864.8 ms` (`1.865 s`) | N/A (`1442.7 ms` start) | `1.000` | `1.000x` | `0` | `UNKNOWN` |
| Bounded Parallel (`artifact_deps`) | `3` | `784.7 ms` (`0.785 s`) | Yes (`362.8 ms < 723.5 ms`) | `0.421` | `2.376x` | `0` | `UNKNOWN` |

## 4. Explicit Attribution: Forge Mechanism vs. Underlying Host / Tool Availability

| Verified Capability / Outcome | Forge Mechanism Attribution | Underlying Host / Tool Dependency |
| --- | --- | --- |
| `2.376x` wall-time speedup (`0.421` critical path ratio) with zero human touches | Per-work-unit lease CAS (`claim-unit` / `integrate-unit`) + `artifact_deps` early release (`publish-artifact` unblocking `T3` at `362.8 ms`) | Python 3.11.2, Git `worktree`, local sandbox CPU scheduler |
| Deterministic reuse on coordination churn vs. drift/piggyback blocking | `verification_input_digest` CAS, `plan-revision` (`STALE_PLAN_REVISION`), and anti-piggyback release gate (`check-release-gate` / `UNACCEPTED_GOAL_PIGGYBACK`) | Python 3.11.2 stdlib (`hashlib`, `json`) + Git ancestry (`git merge-base --is-ancestor`) |
| Catching `T501` R1 bare-import defect before merge | Independent fresh-context Reviewer gate (`review_reject` → rework → R2 `APPROVE`) + stdlib AST guardrail | `pytest` + Python `ast` module |
| Zero-dual-state `v0.4.8 -> v0.5.2` upgrade & clean rollback | `install.sh --expected-sha` staged atomic replacement + `proto.py migrate-v05` idempotent state migration | POSIX `sh`, Git CLI, local filesystem |

## 5. `v0.4.8 -> v0.5.2` Upgrade/Rollback, Hosting Zero-Regression & Baseline Immutability

- **End-to-End Upgrade/Rollback**: `tests/unit/test_v052_multigoal_and_convergence.py::test_v048_to_v052_real_upgrade_full_cli_surface_and_clean_rollback` verified `v0.4.8` install → `v0.5.2` upgrade → zero-dual-state `migrate-v05` → all `U5-C1`–`U5-C6` CLI commands (`check-ensemble`, `verify-artifact`, `check-breaker`, `claim-unit`, `publish-artifact`, `invalidate-artifact`, `plan-revision`, `integrate-unit`, `confirm-tx`, `register-goal`, `next-multigoal`, `check-umbrella`, `check-release-gate`) → clean rollback to `v0.4.8` with byte-identical Goal artifacts.
- **Full Regression Suite (`pytest -q -n auto --dist worksteal tests/unit`)**: **PASS** (`218 total`, `217 passed`, `1 skipped` [live local Gitea absent], `0 failed`, `0 errors`), covering offline bundle, Bare Git, and mock Gitea/GitHub lifecycles with zero regressions.
- **Baseline Immutability**: `docs/research/v0.5-unified-product-architecture.md` matches baseline SHA-256 `890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609` with empty `git diff 354ec94..HEAD -- docs/research/v0.5-unified-product-architecture.md`.
