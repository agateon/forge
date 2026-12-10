# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (epoch 54).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401`..`T407` (`M1` + `M2`): `DONE` (all independently reviewed `review_pass`).
- `T408` (`F4-C4`): `IN_REVIEW` (epoch 76, `worker-t408`).
  - Hardened `cmd_execute_writeback` (`--sink github` or `--persist-intent`) to commit and non-force CAS push `.agents/project-state.json` `pending` intent via `auto_exec.persist_writeback_intent_to_git` BEFORE calling `_write_github_comment`, aborting before external POST (`aborted_before_side_effect=true`, `intent_persisted_in_git=false`, exit 1) on Git/CAS rejection.
  - Hardened `cmd_recover_preclaim(workspace_mode="cross_node")` (CLI `--mode` / `--workspace-mode`) via `auto_exec.fetch_remote_authoritative_state` to execute real non-destructive `git fetch origin` (returning exit 1 + `status: "remote_fetch_failed"` on failure), read remote `.agents/lock.json` and `.agents/project-state.json` from authoritative remote ref, compute `lease_expired` / `can_attempt_cas_takeover`, and set `side_effect_guard_blocked=true` & `block_blind_repost=true` whenever unconfirmed (`pending`/`failed`/`UNKNOWN`) writebacks exist.
  - Updated `runtime/PROTOCOL.md` and added 3 `# contract: F4-C4` bare-remote tests in `tests/unit/test_v04_reliability_and_writeback.py`.
  - Verification: full `pytest -q tests/unit` (with external `--basetemp`) `111 passed`, `hygiene_check.py` OK, `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T408 --strict-scope` OK.
- Remaining tasks: `REVIEW` `T408`, then `T409` (`depends_on: [T408]`) -> `T998` -> `T999`.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Next step: Independent `REVIEW` of `T408`.
