# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (epoch 54).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401`..`T406` (`M1` + `M2`) & `T998` (convergence audit): `DONE` (all independently reviewed `review_pass`).
- `T999` (`F4` — Validate the release candidate in the target environment): `BLOCKED` (epoch 69, `worker-alpha-e69-implement-T999`, candidate `c4dcc4332833244969d826d2e8cbaf90b007490c`).
- `T407` (`F4-C1`, `F4-C3`): `IN_REVIEW` (epoch 74, `worker-clean-e74-implement-T407`).
  - Wired `config.json` `project_policy.input_sources.github_enabled` and `github_repo` into `discover_inputs`, `compute_project_decision`, CLI `--fetch-github` (`default=None`), and `forge-loop.sh`; surfaced `github_discovery_effective`, `configured_github_repo`, and `project_action=ERROR` on GitHub `source_error` instead of silent `WAIT_FOR_WORK`.
  - Added 3-layer `capability_matrix` (`component_present`, `configured`, `actually_usable`, `status`, `detail`) for `github`, `scheduler`, and `harness` in `probe_capabilities` while preserving all existing keys and zero `os.environ` reads.
  - Verification: full `pytest -q tests/unit` (with external `--basetemp`) `108 passed`, `sh -n runtime/scripts/forge-loop.sh` OK, `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T407 --strict-scope` OK.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Next step: independent `REVIEW` of `T407`, then proceed to `T408`.
