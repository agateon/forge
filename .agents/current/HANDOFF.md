# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (epoch 54).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401`..`T407` (`M1` + `M2`): `DONE` (all independently reviewed `review_pass`).
- `T408` (`F4-C4`): `DONE` (epoch 77, `reviewer-t408`, independent `review_pass` on `6c3a513`, `review_rounds=1`).
  - Verified `cmd_execute_writeback` commits and non-force CAS pushes `.agents/project-state.json` `pending` intent via `auto_exec.persist_writeback_intent_to_git` before `_write_github_comment` (aborting with `aborted_before_side_effect=true` and 0 POSTs on Git/CAS failure).
  - Verified `cmd_recover_preclaim(workspace_mode="cross_node")` fetches remote authoritative `.agents/lock.json` and `.agents/project-state.json`, checks lease expiry, blocks blind external re-POSTs (`side_effect_guard_blocked=true`, `block_blind_repost=true`), and fails closed on remote fetch failure (`remote_fetch_failed`).
  - Verification: full `pytest -q tests/unit` (with external `--basetemp`) `111 passed`, `hygiene_check.py --strict-contracts` OK (`6/6` clauses), `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T408 --strict-scope` OK.
- Remaining tasks: `IMPLEMENT` `T409` (`depends_on: [T408]`) -> `T998` -> `T999`.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Next step: `IMPLEMENT` `T409` (Unify dispatch, `forge-loop.sh`, `SKILL.md`, and `gemini-task-sandbox.md` lock/unlock stage-commit-push-CAS contract).
