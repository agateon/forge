# Stage 1 (`v0.5.0`) Real-Host Closed-Loop, Attribution & Pre-Promotion Exit Gate Report

- **Task**: `T504` (`M1-v0.5.0` Pre-Promotion Gate)
- **Goal**: `U5` (`U5-C1`, `U5-C2`, `U5-C5`, `U5-C6`)
- **Base SHA / HEAD**: `a31f7ec` / `c6b0f44331e39f6476c8d6eab303d995704c44f2`
- **Companion Machine-Readable Evidence**:
  - `.agents/current/evidence/v050-migration-upgrade-rollback.json`
  - `.agents/current/evidence/v050-source-identity-and-discriminability.json`

## 1. Sandbox Inventory & Honest Boundary Ledger

Inspection of `/working_dir/c_1141b197ee610ff2` confirmed only `forge` (and `artifacts/`) are mounted locally; no sibling Agateon or Recteon repository clones exist in this sandbox.

| Surface / Host | Stage 1 (`v0.5.0`) Status | Notes / Deferral |
| --- | --- | --- |
| `forge` (real dogfooding host, `dev/auto-dev`) | **OBSERVED & VERIFIED** | Full migration/upgrade/rollback, 5-cell source identity, 4-cell discriminability, and real defect-to-regression closed loops executed locally. |
| Agateon external host repo | **`UNOBSERVED_IN_SANDBOX`** | Not mounted in `/working_dir/c_1141b197ee610ff2`; deferred honestly to `T509` (`M3-v0.5.2`) without fabrication. |
| Recteon external host repo | **`UNOBSERVED_IN_SANDBOX`** | Not mounted in `/working_dir/c_1141b197ee610ff2`; deferred honestly to `T509` (`M3-v0.5.2`) without fabrication. |
| Live local Gitea server | **`UNOBSERVED_IN_SANDBOX`** | `test_real_gitea_instance_unified_lifecycle_end_to_end` skipped by pytest (`No live local Gitea instance available in this runner environment.`); all offline, Bare Git, mock Gitea/GitHub hosting tests passed. |
| Gemini cloud approval UI | **`UNOBSERVED`** | Not directly observable from local CLI sandbox; preserved as `UNOBSERVED` per `ACCEPTANCE.json` policy. |

## 2. Real Closed-Loop Traces (Observation -> Discovery -> Fix -> Deterministic Re-Verification -> Independent Review)

### Closed Loop 1: `T501` Bare-Import Regression Caught by Independent Review Gate (`forge` host)
1. **Observation & Defect Discovery**: `u5-coord-e141-implement-T501` (`0b17637aeb41`) passed targeted `T501` unit tests, but independent Reviewer R1 (`u5-coord-e142-review-T501`, `271b837e681a`) ran the full `pytest -q tests/unit` suite and **REJECTED (P1)**: a bare `import coordination` fallback in `runtime/scripts/forge_lib/auto_exec.py` broke `tests/unit/test_v04_review_and_metrics.py` (`ModuleNotFoundError: No module named 'coordination'`) and failed `test_forge_lib_modular_stdlib_manifest_and_install_upgrade` (`AssertionError: Non-stdlib import 'coordination' in auto_exec.py`).
2. **Fix**: Rework worker `u5-coord-e143-rework-T501` (`8cdab9a44d3e`, unlocked `19c821e`) replaced the bare import with a pure stdlib `importlib.util.spec_from_file_location` sibling loader and audited all other `forge_lib` scripts.
3. **Deterministic Re-Verification & Independent Review R2**: Reviewer R2 (`u5-coord-e144-review-T501`, `f132fbcb8ed7`, unlocked `58c7f0a`) re-verified standalone module loading, full `tests/unit`, `hygiene_check.py --strict-contracts`, and `proto.py check` (all exit 0, 0 P0/P1 defects).

### Closed Loop 2: Archived `F12` Baseline Counterexamples Precipitated into Zero-Model-Cost Deterministic Host Tests (`U5-C5`)
1. **Observation & Defect Discovery**: Archived `F12` baseline findings (`.agents/archive/F12/evidence/f12-abort-findings.md`) recorded three real failures:
   - `templates/install.sh` walking up from a non-Git offline directory under `.tmp/` into the parent repo `.git`;
   - **Counterexample A**: receiving a full authorized goal without naturally entering Forge (`AGENTS.md` / `CLAUDE.md` entrypoints);
   - **Counterexample B**: paraphrasing/weakening authority obligations (`U5-C1..U5-C6` -> `F12-C1..F12-C4`) and unlocking prematurely before independent kickoff review.
2. **Fix & Deterministic Precipitation (`T501`–`T503`)**:
   - `T501` (`58c7f0a`): enforced authority obligation inheritance (`goal_obligation_digest`) and `KICKOFF_REVIEW_REQUIRED` gate, precipitated into `test_counterexample_b_obligation_inheritance_kickoff_gate_and_delivery_contract`.
   - `T503` (`a31f7ec`): fixed exact toplevel Git detection (`git rev-parse --show-toplevel`) and concise `<=12`-line natural entrypoints, precipitated into `test_install_sh_tmp_subdir_does_not_leak_parent_git_head` and `test_counterexample_a_concise_natural_entrypoints_and_host_injection`.
3. **Deterministic Re-Verification (`T504`)**: All 10 tests in `tests/unit/test_v050_unified_foundation.py` and 199/200 total unit tests (1 skipped: live Gitea absent, 0 failed, 0 errors, `93.557s`) executed and passed with zero model cost.

## 3. Explicit Attribution: Forge Mechanism vs. Underlying Host/Tool Availability

| Verified Outcome | Forge Mechanism Attribution | Underlying Host / Tool Dependency |
| --- | --- | --- |
| Caught `T501` bare-import P1 regression before merge | Independent fresh-context Reviewer gate (`review_reject` -> rework -> R2 `review_pass`) + `forge_lib` stdlib manifest contract test | Python 3.11.2 + `pytest` execution engine |
| Zero-dual-state `v0.4.8 -> v0.5.0` migration & clean rollback | `proto.py migrate-v05` atomic state transfer + idempotency + `install.sh --expected-sha` staged atomic upgrade/rollback | Local Git CLI + POSIX `sh` + filesystem |
| 5-cell source identity (dirty Git & tampered offline bundle rejection) | `install.sh` `_verify_trusted_source_identity`, `--expected-sha`, `--expected-manifest-sha256` (`SOURCE_IDENTITY_REJECTED` / `UNTRUSTED_OR_TAMPERED_MANIFEST`) | Git object store (`git show`) + `sha256sum` / Python `hashlib` |
| 4-cell regression discriminability (TP/TN/FP-trap/No-progress loop) | `verification_input_digest` + `check_evidence_reuse_eligibility`, `proto.py verify-artifact` (`ARTIFACT_SHA256_MISMATCH`, `CANDIDATE_SHA_MISMATCH`), `proto.py check-ensemble` (`MISSING_CAPABILITY`), `proto.py check-breaker` (`TRIPPED: NO_PROGRESS_REPEAT_FAILURE` vs `CONTINUE: VERIFIED_PROGRESS_WITHIN_BUDGET`) | Python 3.11.2 stdlib (`hashlib`, `json`) |
| Strict contract traceability & doc hygiene | `hygiene_check.py --strict-contracts` mapping `6/6` `U5-C1..U5-C6` clauses | Local Markdown/test filesystem |

## 4. Stage 1 (`M1-v0.5.0`) Pre-Promotion Exit Gate Summary

| Gate Check | Result | Evidence |
| --- | --- | --- |
| `v0.4.8 -> v0.5.0` upgrade + `migrate-v05` (zero dual-state + idempotent) + `v0.4.8` rollback | **PASS** | `v050-migration-upgrade-rollback.json` (all 6 Goal artifacts SHA-256 identical across upgrade & rollback; `proto.py check` exit 0 pre-upgrade, post-migration, and post-rollback) |
| Full Forge regression suite (`tests/unit`) | **PASS** | `199 passed, 1 skipped (live Gitea absent), 0 failed, 0 errors` (`93.557s`) |
| 5-cell `install.sh` source identity matrix | **PASS (5/5)** | `v050-source-identity-and-discriminability.json` (clean Git & valid offline pass; dirty Git, tampered offline asset, and tampered asset+`bundle-meta.json` all rejected with zero leftover `.agents/`) |
| 4-cell regression discriminability | **PASS (4/4)** | `v050-source-identity-and-discriminability.json` (TP accepted, TN rejected, FP traps rejected with exact error codes, no-progress loop tripped vs real progress continued) |
| Stage 1 vs. Final Seal Boundary | **ENFORCED** | Stage 1 (`v0.5.0`) pre-promotion gate is ready for separate post-release `v0.5.0` tag on `main`, `install.sh --expected-sha` controller promotion, and one-time repo migration to `.agents/coordination.json` + `.agents/goals/U5/`. Does **not** replace the final joint `U5-C1..U5-C6` seal in `v0.5.2` (`T999`). |
