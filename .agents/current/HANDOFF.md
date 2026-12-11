# Handoff

- Goal: `F5` — Forge v0.4.1 — Engineering Cognition, Verifiable Research & Authoritative Asset Convergence
- Active task status: `T502` -> `IN_REVIEW` (epoch 100, `forge-v041-worker`)
- Verified clauses (unit/contract): `F5-C1`, `F5-C2` (independently reviewed `DONE`), `F5-C3` (implemented, pending independent review + `T999` target-env acceptance)
- Unverified clauses: `F5-C4`

## T502 Implementation Summary (`IN_REVIEW`, epoch 100)
- **v0.4.0 Post-Release Defect 1 (`runtime/scripts/proto.py`)**: `cmd_init_goal` now defaults `include_t999 = (acceptance_mode != "none")`, so `proto.py init-goal --acceptance-mode none` omits release-gated `T999` and passes `proto.py check` from init through completion without manual `TASKS.yaml` surgery. `--acceptance-mode task` and `--acceptance-mode bootstrap` remain 100% unchanged.
- **v0.4.0 Post-Release Defect 2 (`runtime/scripts/forge_lib/auto_exec.py` & `runtime/scripts/proto.py`)**: `compute_metrics` and `proto.py metrics` now resolve sibling `TASKS.yaml` alongside `--progress-file` by default (e.g. `.agents/archive/<Goal>/TASKS.yaml`) and also accept explicit `--tasks-file <path>`.
- **Install vs Goal Init Separation & Single-Source Default Config (`runtime/scripts/forge_lib/config_policy.py`, `templates/install.sh`, `runtime/manifest.json`)**:
  - Enriched `config_policy.DEFAULT_CONFIG` as the single authoritative config source with `build_default_config()` / `render_default_config_json()`.
  - Updated `templates/install.sh` to generate `.agents/config.json` directly from staged `config_policy.py` and initialize fresh hosts in a genuine `halted` + empty tasks ready state (`lock.json` `status: "halted"`, empty `TASKS.yaml`, no fake `G1` Goal, no fake `ACCEPTANCE.json`) that passes `proto.py check` and `hygiene_check.py` immediately. Upgrades preserve all existing host state untouched.
  - Trimmed `runtime/manifest.json` `init_templates` to the 4 static host templates (`PLAYBOOK.md`, `DECISIONS.md`, `AGENTS.md`, `CLAUDE.md`).
- **Single-Source Entry Pointers & Docs Convergence**:
  - Unified `templates/AGENTS.md` and `templates/CLAUDE.md` as identical thin pointers to `.agents/skills/autodev-protocol/SKILL.md` and `.agents/PROTOCOL.md`.
  - Shrunk `runtime/TEMPLATES.md` to 27 lines of thin entry pointers deferring state-machine prose to `SKILL.md` / `PROTOCOL.md`.
  - Updated `docs/ADOPTION-GUIDE.md`: removed all stale `v0.2.2` references and documented install-vs-init separation.
- **Legacy Test Fixture Adjustment (transparently added to `T502` `write_scope` in `TASKS.yaml`)**: Updated fixture setup only (zero assertions weakened) in `tests/unit/test_connector_turn.py`, `tests/unit/test_forge_adoption.py`, and `tests/unit/test_v03_product_acceptance.py` where pre-v0.4.1 tests assumed `install.sh` seeded an unlocked fake `G1` Goal.
- **Verification**: `sh -n templates/install.sh` OK; `pytest -q tests/unit/test_v041_asset_convergence.py` **6/6 passed** (`# contract: F5-C3`); full `pytest -q tests/unit` **128/128 passed** (0 failures); root `v0.4.0` `.agents/` controller untouched.

## Prior Completed Tasks
- `T501` (`DONE`, epoch 99, `forge-v041-reviewer` PASS): `research_evidence.py`, `proto.py` research CLI, manifest 18/18, `SKILL.md` & `PROTOCOL.md`, 8/8 contract tests, 122/122 unit tests.
- `T001` (`DONE`, epoch 97, `forge-v041-reviewer` PASS): Factual alignment of `v0.4x-engineering-cognition.md` & `docs/research/README.md` + materialized `.agents/current/ACCEPTANCE.json` (`F5-C1`–`F5-C4`).
- `T000` (`DONE`, epoch 95, `forge-v041-reviewer` PASS): Baseline 114/114 unit tests & v0.4.0 controller SHA-256 baseline recorded.

## v0.4.0 Controller SHA-256 Baseline (Must Remain Untouched)
- `.agents/scripts/proto.py`: `119c3702a564448ea23d163cfa5d05372c08f0fc0a17141f4399a616e715c0a8`
- `.agents/scripts/forge-loop.sh`: `6f2e583f86163e4f7c8983b125a6fa4d5bf4ef043f65f73994bd8d24f17f73e0`
- `.agents/scripts/hygiene_check.py`: `fea9d82d7cff31741c45be436076068be68c45f19db606e20c99aa98e9ea043e`
- `.agents/scripts/connector_turn.py`: `aaa7cefcf0849bc3c64a40605d9850ec7cf96bdb52a1c3a4cedb99ae5796c32c`
- `.agents/scripts/init.sh`: `cfb1881490a6936de6a034ce2f0dc523900dcdb917a10359fa6667a92fefa6ba`
- `.agents/scripts/forge_lib/__init__.py`: `68137870b1fa1697e4d85e3a2fc56d571a9c47a47913cac7307452d3f9606108`
- `.agents/scripts/forge_lib/auto_exec.py`: `7bd93d5e7f4af33d21009c162677265c89b609998d66d354470672ab5dcea63f`
- `.agents/scripts/forge_lib/config_policy.py`: `4c58255e430f282ce896af1f17a701e0183d5c0c6784cdbe236559246ffb7bb5`

## Next Step
- Independent review of `T502` (`F5-C3`), then proceed to `T503` (`F5-C3`/`F5-C4` single structured `execution_contract`, engineering cost metrics, and conditional single-coordinator vs remote CAS evaluation).
