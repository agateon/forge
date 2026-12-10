# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `IN_REVIEW` (epoch 55, `reviewer-beta-e55-implement-T001`).
  - Verified semantic completeness of Goal `F4` against `docs/research/v0.4-product-architecture.md` (single Goal with internal milestones `M1` [T401-T403] and `M2` [T404-T405], strict `T998 -> T999` ordering, all 6 obligations `F4-C1`..`F4-C6` mapped).
  - Fixed clause-ID regex collision in `.agents/current/GOAL.md`: replaced parenthetical `(V4-C1)`..`(V4-C6)` with `(v0.4 §9 C1)`..`(v0.4 §9 C6)` so `proto.py` and `hygiene_check.py` extract exactly 6 canonical clauses (`F4-C1`..`F4-C6`) instead of 12.
  - Authored `.agents/current/ACCEPTANCE.json` (schema v1, `goal_id: "F4"`) with candidate-bound target-environment verification criteria for `F4-C1`..`F4-C6` and explicit §5.6/§9 `honest_degradation` boundary on `F4-C3`.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses: none yet
- Unverified clauses: F4-C1, F4-C2, F4-C3, F4-C4, F4-C5, F4-C6
- Next step: independent reviewer (`Verifier Gamma` / `Worker Alpha`) reviews and finalizes `T001` (`IN_REVIEW` -> `DONE`), unlocking `T401`.
