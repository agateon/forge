# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (epoch 54).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401`..`T406` (`M1` + `M2`): `DONE` (all independently reviewed `review_pass`).
- `T407` (`F4-C1`, `F4-C3`): `DONE` (epoch 75, `reviewer-clean-e75-review-T407`, independent `review_pass` on `e141ef0`).
  - Verified `config.json` `project_policy.input_sources.github_enabled` and `github_repo` wiring across `discover_inputs`, `compute_project_decision` (including `ERROR` on `source_error`), and `forge-loop.sh`, plus 3-layer `capability_matrix` (`component_present`, `configured`, `actually_usable`) in `probe_capabilities`.
  - Verification: full `pytest -q tests/unit` (with external `--basetemp`) `108 passed`, `sh -n runtime/scripts/forge-loop.sh` OK, `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T407 --strict-scope` OK.
- Added remediation task `T409` (`F4-C1`, `F4-C2`, `depends_on: [T408]`, before `T998`) per user ruling to unify dispatch, `forge-loop.sh`, `SKILL.md`, and `gemini-task-sandbox.md` lock/unlock stage-commit-push-CAS contract.
- `T999` (`F4` — Validate the release candidate in the target environment): reopened (`TODO`, depends on `T998` -> `T409` -> `T408`; prior epoch 69 candidate `c4dcc4332833244969d826d2e8cbaf90b007490c` was `BLOCKED`).
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Next step: `IMPLEMENT` `T408` (Harden remote writeback Git-intent persistence, cross-node remote lock/state fetch, and side-effect guard), followed by `T409` -> `T998` -> `T999`.
