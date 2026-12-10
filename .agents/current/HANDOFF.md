# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401` (`M1` — Modularize `proto.py` + deterministic AUTO execution & progress verification): `DONE` (epoch 58, `reviewer-beta-e58-review-T401`, independent `review_pass`).
- `T402` (`M1` — Intent-native self-discovery, verifiable config transaction, and non-destructive host pointer merge): `DONE` (epoch 60, `verifier-gamma-e60-review-T402`, independent `review_pass` for `5ea7c76`).
- `T403` (`M1` — P0-P3 structured review grading, §6.2 objective metrics, and early §5.6 environment probe): `DONE` (epoch 62, `verifier-gamma-e62-review-T403`, independent `review_pass` for `0a4b600`).
  - Verified `evaluate_review_findings` / `record_review_entry` (`proto.py record-review`) enforcing P0/P1 blocking and forcing `REJECT` (`REQUIRED_OBLIGATION_FAILED`) when `required_obligations_passed=False` even with P2/P3 or empty findings; documented in `runtime/PROTOCOL.md` and `runtime/RELEASE-ACCEPTANCE.md`.
  - Verified `compute_metrics` (`proto.py metrics --json`) §6.2 aggregation and `probe_capabilities` `section_5_6_probe` honest `AVAILABLE` vs `BLOCKED` reporting (real sandbox: `BLOCKED` due to missing `gh_cli` and `cli_harness`).
  - Full `pytest` suite **97/97 passed**, `hygiene_check.py` OK (5/6 clauses mapped: `F4-C1`, `F4-C2`, `F4-C3` [unit/probe], `F4-C5`, `F4-C6`).
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (unit/contract): F4-C1, F4-C2, F4-C3 (early §5.6 probe; full discovery in T404), F4-C5, F4-C6
- Unverified clauses: F4-C4 (and full F4-C3 discovery in T404)
- Next step: implement `T404` (`M2` — harden GitHub discovery with semantic revision, PR Review/comment separation, full pagination, and identity exclusion).
