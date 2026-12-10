# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401` (`M1` — Modularize `proto.py` + deterministic AUTO execution & progress verification): `DONE` (epoch 58, `reviewer-beta-e58-review-T401`, independent `review_pass`).
- `T402` (`M1` — Intent-native self-discovery, verifiable config transaction, and non-destructive host pointer merge): `IN_REVIEW` (epoch 59, `reviewer-beta-e59-implement-T402`).
  - Updated `README.md` and `README.zh-CN.md`: replaced stale `v0.2.2` install examples with pinned `v0.3.2` (`--ref` / `FORGE_REF` + `--require-sha`) and documented natural-language intent usage (install, configure, adjust, pause/resume/stop, upgrade).
  - Updated `runtime/skills/autodev-protocol/SKILL.md`: self-contained host discovery, full intent routing, 4-tier trigger capability & honest degradation table (Tier 1–4 + idle model cost), and verifiable setup receipt (project-agnostic, zero external `ADOPTION-GUIDE.md` dependency).
  - Implemented `configure_project` and `probe_capabilities` in existing registered `runtime/scripts/forge_lib/config_policy.py` and wired `proto.py configure` + `proto.py probe-capabilities` in `runtime/scripts/proto.py` (schema validation, safe defaults, atomic write, revoke re-auth guard, honest 4-tier probing with zero env/secret reads).
  - Implemented non-destructive `AGENTS.md` / `CLAUDE.md` delimited pointer merge (`<!-- FORGE:BEGIN -->` ... `<!-- FORGE:END -->`) in `templates/install.sh` preserving 100% of existing host content verbatim and idempotent across repeated upgrades.
  - Added 5 contract tests (`# contract: F4-C1`) in `tests/unit/test_v04_intent_and_config.py`; full `pytest` suite **94/94 passed**, `hygiene_check.py` OK.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (unit/contract): F4-C2, F4-C6 (F4-C1 implemented in T402, awaiting independent review)
- Unverified clauses: F4-C1, F4-C3, F4-C4, F4-C5
- Next step: independent reviewer reviews `T402` (`IN_REVIEW` -> `DONE`), unlocking `T403`.
