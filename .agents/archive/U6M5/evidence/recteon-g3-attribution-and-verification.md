# Recteon G3 7-Item Root-Cause Attribution & Forge v0.5.7 Verification Evidence

- **Goal**: `U6M5` (Forge `v0.5.7`)
- **Runtime Commit**: `67c3cd87ab8f55adf7f6fee00ccc10e3d80546df`
- **Date**: 2026-12-16

## 1. Root-Cause Attribution of Recteon Goal G3 Feedback (7 Items)

| # | Recteon G3 Symptom / Feedback | Root-Cause Category | Concrete Finding & Forge v0.5.7 Resolution |
| :--- | :--- | :--- | :--- |
| 1 | Per-slice orchestration required too many sequential CLI calls (`status` -> `dispatch` -> `lock` -> `deliver-result` -> `verify-diff`), inflating round-trips and context in non-shell-spawning Harnesses | **Shared UX / Driver Ergonomics** | Added compound `proto.py driver-begin` and `proto.py driver-settle` reusing existing dispatch/lock/deliver-result/verify-diff semantics with compact JSON output and `result_template` (`U6M5-C1`), without restricting `forge-loop.sh` or other execution modes. |
| 2 | `coordination.verify_evidence_artifact(Path('.'), ...)` failed with false-positive path-escape rejection on valid relative paths | **Core Bug** | `Path('.').resolve()` vs un-resolved relative target comparison caused false-positive escape errors. Fixed relative `repo_root` resolution in `coordination.verify_evidence_artifact` while preserving symlink escape protection (`U6M5-C1`). |
| 3 | Workers emitted `role` instead of `delivery_type` in delivery JSON, causing opaque rejection without clear remediation | **Shared UX / Delivery Envelope** | Added inline concrete `result_template` in `dispatch` / `driver-begin` and actionable diagnostics in `validate_worker_delivery` when `role` is provided instead of `delivery_type` (`U6M5-C1`). |
| 4 | `SKILL.md` and `gemini-task-sandbox.md` coupled capability guidance too tightly to specific Harness branding | **Capability Adapter Separation** | Refactored `runtime/skills/autodev-protocol/SKILL.md`, `runtime/adapters/gemini-task-sandbox.md`, and `runtime/PROTOCOL.md` around capability characteristics (subagent spawning, shell access, headless scheduling) rather than brand lock-in (`U6M5-C1`). |
| 5 | `T999` release gate hit two bootstrap conflicts: (a) `T999` updating `RELEASE.json` tripped `write_scope`, and (b) `verify-T999.json` failed when post-candidate lock/settle commit had `head_sha` after `candidate` | **Core Bug + Legacy Layout Edge** | Included `{goal_rel}/RELEASE.json` in default `T999` `write_scope`, allowed legacy `T999` without explicit `write_scope` to update only its own `RELEASE.json`, and validated `verify-T999.json` via `candidate` ancestor-of `receipt.head_sha` + matching `product_tree_digest` (`U6M5-C2`). |
| 6 | Manual `lock.json` / `coordination.json` edits were needed to mark release completion, and single `integration_branch` config caused friction on multi-branch workflows | **Core Bug / Lifecycle Closure + Shared UX** | Added protected `proto.py complete-release` transitioning legacy `lock.json` -> `completed` and unified goal status -> `COMPLETED` after `check --require-release`, plus `integration_branches` list and local `FORGE_INTEGRATION_BRANCH` / `git config forge.integrationBranch` override (`U6M5-C2`). |
| 7 | Full CI (`project-tests`) ran on pure `.agents/` state pushes, and identical `verify_cmd` / doc-only changes re-ran heavy verification unnecessarily | **Host CI Layering + Verification Economy** | Preserved full `compute_product_tree_digest` integrity while extending `_conservative_incremental_reuse_holds` for unreferenced `doc_only_globs` on non-hygiene product tasks, adding same-candidate identical-`verify_cmd` reuse (`reused_from_task`, `--no-reuse` opt-out), and layering `templates/.github/workflows/ci.yml` (`protocol-gate` on all pushes/PRs, `project-tests` on product changes and formal candidates) as an optional reference integration (`U6M5-C3`). |

## 2. Real Verification Evidence (Verified in Local Sandbox & `U6M5`)

1. **Unit & Adversarial Regression Suite (`tests/unit/test_v057_low_friction_and_tx.py` + `v0.5.6` + `v0.5.5`)**:
   - `pytest -q tests/unit/test_v057_low_friction_and_tx.py tests/unit/test_v056_maintenance_closure.py tests/unit/test_v055_engineering_fulfillment.py`: **30 passed** (14 new tests in `test_v057_low_friction_and_tx.py`), after independent adversarial review (`VERDICT: APPROVE`) resolved 3 P1 defects in `driver-begin` CAS push rollback, expired-lease `TASKS.yaml` staging, and unified-state `head_sha_valid` enforcement.
2. **Real `proto.py` Lifecycle Verification in `U6M5`**:
   - `T921`, `T922`, `T923`, `T998`: Verified via `proto.cmd_run_verify` generating `verify-T921.json`, `verify-T922.json`, `verify-T923.json`, `verify-T998.json`, including real same-candidate `verify_cmd` reuse (`reused_from_task`) where applicable.
   - `T999` & `complete-release`: Verified live in `U6M5` via `proto.py check --require-release` against `.agents/goals/U6M5/RELEASE.json` (`U6M5-C2` `verify-T999` ancestor-of + digest validation) and `proto.py complete-release`.
   - `driver-begin` / `driver-settle`: Verified end-to-end in `test_v057_low_friction_and_tx.py` against real bare Git remotes (CAS push conflict rollback, expired-lease takeover, `deliver-result` + `verify-diff` settlement) and CLI schema/execution in `U6M5`.

## 3. Explicit Scope Boundary (Verified vs. Unobserved External Environments)

- **Verified**: All Forge core protocol changes (`proto.py`, `coordination.py`, `auto_exec.py`, `config_policy.py`), capability-based docs/adapters (`SKILL.md`, `gemini-task-sandbox.md`, `PROTOCOL.md`, `ADOPTION-GUIDE.md`), `templates/.github/workflows/ci.yml` structure, full `pytest` suite against live Gitea `1.23.7` (`http://127.0.0.1:3000`), `hygiene_check.py --strict-contracts`, and GitHub Actions CI on `agateon/forge`.
- **Unobserved in Local Sandbox**: Live execution inside `randomgitsrc/recteon`, non-GitHub CI runners (e.g., GitLab CI / Woodpecker), and cloud-hosted Gemini Task scheduling UI.
