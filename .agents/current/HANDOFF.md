# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
  - Independently verified `.agents/current/GOAL.md`, `.agents/current/TASKS.yaml`, and `.agents/current/ACCEPTANCE.json` against `docs/research/v0.4-product-architecture.md`.
  - Confirmed all 6 canonical obligations (`F4-C1`..`F4-C6`, zero clause-ID collisions), single-Goal `F4` structure with internal milestones `M1` (`T401`-`T403`) and `M2` (`T404`-`T405`), strict `T998 -> T999` closure ordering, and explicit §5.6/§9 `honest_degradation` boundary on `F4-C3`.
- `T401` (`M1` — Modularize `proto.py` + deterministic AUTO execution & progress verification): `DONE` (epoch 58, `reviewer-beta-e58-review-T401`, independent `review_pass` on `1e0442d`).
  - Verified stdlib-only `runtime/scripts/forge_lib/` (`__init__.py`, `config_policy.py`, `auto_exec.py`) registered in `runtime/manifest.json` (17 runtime assets), `sys.dont_write_bytecode = True` in `runtime/scripts/proto.py`, 100% CLI/symbol backward compatibility, and `templates/install.sh` fresh-install/upgrade SHA-256 verification.
  - Verified `execution_mode` (`AUTO`|`AGENT`|`STOP`) + `auto_actions` in `project-decide`/`dispatch`, `run-auto`, `snapshot-state`, `verify-progress`, and `runtime/scripts/forge-loop.sh` (`sh -n` OK, AUTO-first without LLM wake, `NO_PROGRESS_EXIT_ZERO` exit 4).
  - Independent verification: `pytest` **89/89 passed**, `sh -n` OK (`forge-loop.sh`, `install.sh`), `hygiene_check.py` OK (2/6 clauses mapped: `F4-C2`, `F4-C6`), zero root `.agents/` controller files modified. (P3 non-blocking note for `T405`: multi-round `forge-loop.sh` with upstream tracking branch should seal/commit `run-auto --apply` mutations before next round's `git pull --ff-only`.)
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (unit/contract): F4-C2, F4-C6
- Unverified clauses: F4-C1, F4-C3, F4-C4, F4-C5
- Next step: implement `T402` (intent-native self-discovery, verifiable config transaction, and non-destructive host pointer merge).
