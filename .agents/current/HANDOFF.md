# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401` (`M1` — Modularize `proto.py` + deterministic AUTO execution & progress verification): `DONE` (epoch 58, `reviewer-beta-e58-review-T401`, independent `review_pass`).
- `T402` (`M1` — Intent-native self-discovery, verifiable config transaction, and non-destructive host pointer merge): `DONE` (epoch 60, `verifier-gamma-e60-review-T402`, independent `review_pass` for `5ea7c76`).
- `T403` (`M1` — P0-P3 structured review grading, §6.2 objective metrics, and early §5.6 environment probe): `DONE` (epoch 62, `verifier-gamma-e62-review-T403`, independent `review_pass` for `0a4b600`).
- `T404` (`M2` — Harden GitHub discovery with semantic revision, PR Review/comment separation, full pagination, and identity exclusion): `DONE` (epoch 64, `verifier-gamma-e64-review-T404`, independent `review_pass` for `6078e50`).
- `T405` (`M2` — Harden failure taxonomy, cross-node CAS/fencing recovery, writeback pre-check safety, and runtime docs): `DONE` (epoch 66, `verifier-gamma-e66-review-T405`, independent `review_pass` for `dcb5143`).
  - Verified 5-class failure taxonomy (`classify_failure` / `proto.py classify-failure` + `forge-loop.sh`), `same_workspace` vs `cross_node` recovery model (`recover-preclaim --mode`, `git_fencing_protects_external_api=False`), intent-first writeback + paginated `Link rel="next"` dedup + `WritebackPrecheckError` hard stop (`0` POSTs on pre-check error), and updated `runtime/PROTOCOL.md`, `runtime/TEMPLATES.md`, `runtime/adapters/local-cli.md`.
  - Full `pytest` unit suite **104/104 passed**, `sh -n runtime/scripts/forge-loop.sh` OK, `hygiene_check.py` OK (6/6 clauses mapped).
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (unit/contract): F4-C1, F4-C2, F4-C3, F4-C4, F4-C5, F4-C6
- Unverified clauses: none at unit/contract level (target-environment acceptance in `T999` pending `T998` convergence)
- Next step: execute `T998` (`F4` — Goal convergence audit, integration review, and repository hygiene with `--strict-contracts`).
