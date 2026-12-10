# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401` (`M1` — Modularize `proto.py` + deterministic AUTO execution & progress verification): `DONE` (epoch 58, `reviewer-beta-e58-review-T401`, independent `review_pass`).
- `T402` (`M1` — Intent-native self-discovery, verifiable config transaction, and non-destructive host pointer merge): `DONE` (epoch 60, `verifier-gamma-e60-review-T402`, independent `review_pass` for `5ea7c76`).
- `T403` (`M1` — P0-P3 structured review grading, §6.2 objective metrics, and early §5.6 environment probe): `IN_REVIEW` (epoch 61, `worker-alpha-e61-implement-T403`).
  - Added `evaluate_review_findings` / `record_review_entry` (`proto.py record-review`) enforcing P0/P1 blocking vs P2/P3 non-blocking and forcing `REJECT` (`REQUIRED_OBLIGATION_FAILED`) whenever `required_obligations_passed=False` even with P2/P3 or zero findings; documented in `runtime/PROTOCOL.md` and `runtime/RELEASE-ACCEPTANCE.md`.
  - Added `compute_metrics` (`proto.py metrics --json`) aggregating `total_turns`, `auto_turns`, `agent_turns`, `auto_ratio`, `idle_wakes_avoided`, `review_rounds_total`, `p0_count`..`p3_count`, `failure_count`, `recovery_count`, `no_progress_exit_zero_count`, `tasks_done`/`tasks_total`.
  - Enhanced `probe_capabilities` (`proto.py probe-capabilities --json`) with `section_5_6_probe` (`AVAILABLE` vs `BLOCKED` + `blocker_reason`, zero `os.environ` reads). Real sandbox probe observation: `overall_status=BLOCKED` (`scheduler=AVAILABLE[systemctl]`, `forge_loop=AVAILABLE`, `git_remote=AVAILABLE`, `gh_cli=BLOCKED` [missing binary], `cli_harness=BLOCKED` [no codex/claude/opencode binary]).
  - Full `pytest` suite **97/97 passed** (including `tests/unit/test_v04_review_and_metrics.py` tagged `# contract: F4-C5` and `# contract: F4-C3`).
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (unit/contract): F4-C1, F4-C2, F4-C6 (F4-C3, F4-C5 implemented in T403, awaiting independent review)
- Unverified clauses: F4-C3, F4-C4, F4-C5
- Next step: independent review of `T403`, then proceed to `T404`.
