# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (epoch 54).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401`..`T405` (`M1` + `M2`) & `T998` (convergence audit): `DONE` (all independently reviewed `review_pass`; `hygiene_check.py --strict-contracts` OK with `6/6` clauses mapped).
- `T999` (`F4` — Validate the release candidate in the target environment): `BLOCKED` (epoch 69, `worker-alpha-e69-implement-T999`, candidate `c4dcc4332833244969d826d2e8cbaf90b007490c`).
- `T406` (`F4-C2`, `F4-C6`): `DONE` (epoch 73, `reviewer-clean-e73-review-T406`, independent `review_pass` round 2 on `d5e26dd`).
  - Verified `run_auto_action` controlled Git commit + remote CAS verification + non-force `--push`, hardened `compare_snapshots` / `verify-progress --require-remote`, `forge-loop.sh --once` + upstream AUTO `--push`, and rework fix in `tests/unit/test_forge_adoption.py`.
  - Verification: full `pytest -q tests/unit` (with external `--basetemp`) `106 passed`, `sh -n runtime/scripts/forge-loop.sh` OK, `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T406 --strict-scope` OK.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Next step: `IMPLEMENT` `T407` (Wire configure `project_policy` into `project-decide`/`discover-inputs`/`forge-loop` and 3-layer capability probe).
