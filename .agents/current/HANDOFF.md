# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401` (`M1` — Modularize `proto.py` + deterministic AUTO execution & progress verification): `DONE` (epoch 58, `reviewer-beta-e58-review-T401`, independent `review_pass`).
- `T402` (`M1` — Intent-native self-discovery, verifiable config transaction, and non-destructive host pointer merge): `DONE` (epoch 60, `verifier-gamma-e60-review-T402`, independent `review_pass` for `5ea7c76`).
- `T403` (`M1` — P0-P3 structured review grading, §6.2 objective metrics, and early §5.6 environment probe): `DONE` (epoch 62, `verifier-gamma-e62-review-T403`, independent `review_pass` for `0a4b600`).
- `T404` (`M2` — Harden GitHub discovery with semantic revision, PR Review/comment separation, full pagination, and identity exclusion): `DONE` (epoch 64, `verifier-gamma-e64-review-T404`, independent `review_pass` for `6078e50`).
  - Verified object separation (`github_issue`, `github_pr`, `github_pr_review` bound to `commit_id`, `github_issue_comment`, `github_pr_review_comment`), `compute_semantic_revision` ignoring `updated_at` noise, `Link` `rel="next"` pagination + overlap dedup + safe cursor persistence, spoof-proof `is_trusted_own_writeback` (trusted publisher + recorded `writeback_id`), and `source_error=True` / `discovery_status="ERROR"` distinct from `EMPTY`.
  - Full `pytest` suite **101/101 passed**, `hygiene_check.py` OK (5/6 clauses mapped).
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (unit/contract): F4-C1, F4-C2, F4-C3, F4-C5, F4-C6
- Unverified clauses: F4-C4
- Next step: implement `T405` (`M2` — harden failure taxonomy, cross-node CAS/fencing recovery, writeback pre-check safety, and runtime docs).
