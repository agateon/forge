# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
  - Independently verified `.agents/current/GOAL.md`, `.agents/current/TASKS.yaml`, and `.agents/current/ACCEPTANCE.json` against `docs/research/v0.4-product-architecture.md`.
  - Confirmed all 6 canonical obligations (`F4-C1`..`F4-C6`, zero clause-ID collisions), single-Goal `F4` structure with internal milestones `M1` (`T401`-`T403`) and `M2` (`T404`-`T405`), strict `T998 -> T999` closure ordering, and explicit §5.6/§9 `honest_degradation` boundary on `F4-C3`.
- `T401` (`M1` — Modularize `proto.py` + deterministic AUTO execution & progress verification): `IN_REVIEW` (epoch 57, `worker-alpha-e57-implement-T401`).
  - Added stdlib-only `runtime/scripts/forge_lib/` (`__init__.py`, `config_policy.py`, `auto_exec.py`) registered in `runtime/manifest.json` (17 runtime assets), with `sys.dont_write_bytecode = True` in `runtime/scripts/proto.py` so host repos never accumulate untracked `.pyc` files.
  - Added `execution_mode` (`AUTO`|`AGENT`|`STOP`) + `auto_actions` to `project-decide` and `dispatch`, plus `run-auto`, `snapshot-state`, and `verify-progress` subcommands; updated `runtime/scripts/forge-loop.sh` (`sh -n` OK) to execute `AUTO` actions without waking an LLM and fail on `NO_PROGRESS_EXIT_ZERO`.
  - Added contract tests `# contract: F4-C2` and `# contract: F4-C6` in `tests/unit/test_v04_auto_and_modules.py`; `pytest` passed **47/47** (`verify_cmd`) and **89/89** (full `tests/unit`).
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses: none yet (F4-C2, F4-C6 implemented in T401, awaiting independent review)
- Unverified clauses: F4-C1, F4-C2, F4-C3, F4-C4, F4-C5, F4-C6
- Next step: independent review of `T401`, then proceed to `T402`.
