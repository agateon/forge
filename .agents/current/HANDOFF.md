# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (epoch 54).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401`..`T408` (`M1` + `M2`): `DONE` (all independently reviewed `review_pass`).
- `T409` (`F4-C1`, `F4-C2`): `IN_REVIEW` (epoch 78, `worker-t409`).
  - Unified the `proto.py lock` / `proto.py unlock` local-mutation -> `git add` -> `git commit -F <commit_msg_file>` -> non-force `git push` (remote CAS/Fencing confirmation) contract across `runtime/scripts/proto.py` (`cmd_dispatch` `worker_prompt`), `runtime/scripts/forge-loop.sh`, `runtime/skills/autodev-protocol/SKILL.md`, and `runtime/adapters/gemini-task-sandbox.md`.
  - When `adapter=gemini-task-sandbox`, `worker_prompt` embeds single-command and separate-turn `git commit -F` discipline while preserving remote CAS, Fencing, and all acceptance gates (no `local_only` or `per_milestone` switches).
  - Added `# contract: F4-C1` / `# contract: F4-C2` unit test in `tests/unit/test_forge_adoption.py`.
  - Verification: full `pytest -q tests/unit` (with external `--basetemp`) `112 passed`, `sh -n runtime/scripts/forge-loop.sh` OK, `hygiene_check.py` OK, `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T409 --strict-scope` OK.
- Remaining tasks: `REVIEW` `T409`, then `T998` (`depends_on: [T409]`) -> `T999`.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Next step: Independent `REVIEW` of `T409`.
