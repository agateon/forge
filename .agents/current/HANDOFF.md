# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (epoch 54).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`).
- `T401` (`M1`): `DONE` (epoch 58, `reviewer-beta-e58-review-T401`).
- `T402` (`M1`): `DONE` (epoch 60, `verifier-gamma-e60-review-T402`).
- `T403` (`M1`): `DONE` (epoch 62, `verifier-gamma-e62-review-T403`).
- `T404` (`M2`): `DONE` (epoch 64, `verifier-gamma-e64-review-T404`).
- `T405` (`M2`): `DONE` (epoch 66, `verifier-gamma-e66-review-T405`).
- `T998` (`F4` — Goal convergence audit, integration review, and repository hygiene): `DONE` (epoch 68, `verifier-gamma-e68-review-T998`, independent `review_pass` for `f293d82`).
  - Independently verified `pytest -q tests/unit` (**104/104 passed**), `hygiene_check.py --strict-contracts` (**OK**, 6/6 clauses mapped, 54 Markdown files, 0 broken links, 0 stale claims), `runtime/manifest.json` (**17/17** runtime files covered), `.agents/controller-version.json` (**14/14** v0.3.2 controller hashes untouched), and 0 uncovered Goal gaps against `docs/research/v0.4-product-architecture.md` and `ACCEPTANCE.json`.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (unit/contract): F4-C1, F4-C2, F4-C3, F4-C4, F4-C5, F4-C6
- Unverified clauses (target-environment acceptance): F4-C1..F4-C6 pending `T999`.
- Next step: execute `T999` (`F4` — validate the release candidate in the target environment and record candidate-bound evidence in `RELEASE.json`, honoring §5.6/§9 `honest_degradation` on `F4-C3`).
