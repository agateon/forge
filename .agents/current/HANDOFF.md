# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401` (`M1` — Modularize `proto.py` + deterministic AUTO execution & progress verification): `DONE` (epoch 58, `reviewer-beta-e58-review-T401`, independent `review_pass`).
- `T402` (`M1` — Intent-native self-discovery, verifiable config transaction, and non-destructive host pointer merge): `DONE` (epoch 60, `verifier-gamma-e60-review-T402`, independent `review_pass` for `5ea7c76`).
- `T403` (`M1` — P0-P3 structured review grading, §6.2 objective metrics, and early §5.6 environment probe): `DONE` (epoch 62, `verifier-gamma-e62-review-T403`, independent `review_pass` for `0a4b600`).
- `T404` (`M2` — Harden GitHub discovery with semantic revision, PR Review/comment separation, full pagination, and identity exclusion): `IN_REVIEW` (epoch 63, `reviewer-beta-e63-implement-T404`).
  - Added `parse_link_next`, `compute_semantic_revision`, `is_trusted_own_writeback`, `fetch_github_paginated`, and `advance_github_cursors` to `runtime/scripts/forge_lib/config_policy.py` and wired `_github_api_get_page`, `_github_api_get_paginated`, `_fetch_github_inputs`, and `discover_inputs` in `runtime/scripts/proto.py`.
  - Cleanly separates `github_issue`, `github_pr`, `github_pr_review` (bound to `commit_id`), `github_issue_comment`, and `github_pr_review_comment` (`pulls/{num}/comments`) with semantic revision hashes ignoring `updated_at` noise.
  - Enforces full `Link` `rel="next"` pagination + overlap deduplication + safe cursor advancement, trusted-publisher + recorded `writeback_id` own-writeback exclusion (rejecting spoofed markers from external users), and explicit `source_error=True` / `discovery_status="ERROR"` distinct from `EMPTY`.
  - Added 4 `# contract: F4-C3` tests in `tests/unit/test_v04_github_discovery.py`; **47/47 passed** (`test_v04_github_discovery.py` + `test_autodev_protocol.py`).
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (unit/contract): F4-C1, F4-C2, F4-C3 (probe + hardened discovery awaiting T404 review), F4-C5, F4-C6
- Unverified clauses: F4-C4
- Next step: independent reviewer reviews `T404` (`IN_REVIEW` -> `DONE`), unlocking `T405`.
