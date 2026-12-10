# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK — 54 Markdown files, 0 broken links, 0 stale claims, 0/12 Goal clauses mapped; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses: none yet
- Unverified clauses: F4-C1, F4-C2, F4-C3, F4-C4, F4-C5, F4-C6
- Next step: run `T001` holistic kickoff quality review and acceptance baseline.
