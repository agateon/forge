# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401` (`M1` — Modularize `proto.py` + deterministic AUTO execution & progress verification): `DONE` (epoch 58, `reviewer-beta-e58-review-T401`, independent `review_pass`).
- `T402` (`M1` — Intent-native self-discovery, verifiable config transaction, and non-destructive host pointer merge): `DONE` (epoch 60, `verifier-gamma-e60-review-T402`, independent `review_pass` for `5ea7c76`).
  - Audited `README.md`/`README.zh-CN.md` (pinned `v0.3.2` install + intent commands, zero `v0.2.2` refs), self-contained `runtime/skills/autodev-protocol/SKILL.md` (4-tier capability & honest degradation table + setup receipt), `runtime/scripts/forge_lib/config_policy.py` + `runtime/scripts/proto.py` (`configure` atomic transaction/receipt + `probe-capabilities` zero env/secret reads), and non-destructive idempotent `AGENTS.md`/`CLAUDE.md` pointer merge in `templates/install.sh`.
  - Full `pytest` suite **94/94 passed**, `hygiene_check.py` OK (3/6 clauses mapped: `F4-C1`, `F4-C2`, `F4-C6`).
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (unit/contract): F4-C1, F4-C2, F4-C6
- Unverified clauses: F4-C3, F4-C4, F4-C5
- Next step: implement `T403` (`M1` — P0-P3 structured review grading, §6.2 objective metrics, and early §5.6 real-environment probe).
