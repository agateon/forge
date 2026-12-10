# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (epoch 54).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401`..`T405` (`M1` + `M2`) & `T998` (convergence audit): `DONE` (all independently reviewed `review_pass`; `hygiene_check.py --strict-contracts` OK with `6/6` clauses mapped).
- `T999` (`F4` — Validate the release candidate in the target environment): `BLOCKED` (epoch 69, `worker-alpha-e69-implement-T999`, candidate `c4dcc4332833244969d826d2e8cbaf90b007490c`).
- `T406` (`F4-C2`, `F4-C6`): `TODO` (`review_reject`, epoch 71, `verifier-gamma-e71-review-T406`, `review_rounds=1`).
  - **P1 Counterexample**: `pytest -q tests/unit` failed (`1 failed, 105 passed`) in `tests/unit/test_forge_adoption.py::test_subagent_dispatch_distinct_worker_owners_and_child_process_delegation` (returncode `4`, `NO_PROGRESS_EXIT_ZERO`). Its mock `harness_script` updates `.agents/current/TASKS.yaml` and calls `proto.py unlock` without `git add`/`git commit`, which the newly hardened `compare_snapshots` now rejects.
  - Added `tests/unit/test_forge_adoption.py` to `T406` `write_scope` and `context_files` so the next `IMPLEMENT` turn can update the mock harness to commit its slice transition and pass the full `tests/unit` suite.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Next step: rework `T406` to fix `tests/unit/test_forge_adoption.py::test_subagent_dispatch_distinct_worker_owners_and_child_process_delegation` and verify full `pytest tests/unit` passes.
