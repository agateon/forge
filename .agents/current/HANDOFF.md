# Handoff

- Goal: `F5` — Forge v0.4.1 — Engineering Cognition, Verifiable Research & Authoritative Asset Convergence
- Active task status: `T502` -> `DONE` (epoch 101, `forge-v041-reviewer`)
- Verified clauses (unit/contract + independent review): `F5-C1`, `F5-C2`, `F5-C3` (pending `T503` `execution_contract` convergence & `T999` target-env acceptance)
- Unverified clauses: `F5-C4`

## T502 Implementation & Independent Review Summary (`DONE`, epoch 101)
- **v0.4.0 Post-Release Defect 1 (`runtime/scripts/proto.py`)**: `cmd_init_goal` now defaults `include_t999 = (acceptance_mode != "none")`, so `proto.py init-goal --acceptance-mode none` omits release-gated `T999` and passes `proto.py check` from init through completion without manual `TASKS.yaml` surgery. `--acceptance-mode task` and `--acceptance-mode bootstrap` remain 100% unchanged.
- **v0.4.0 Post-Release Defect 2 (`runtime/scripts/forge_lib/auto_exec.py` & `runtime/scripts/proto.py`)**: `compute_metrics` and `proto.py metrics` now resolve sibling `TASKS.yaml` alongside `--progress-file` by default (e.g. `.agents/archive/<Goal>/TASKS.yaml`) and also accept explicit `--tasks-file <path>`.
- **Install vs Goal Init Separation & Single-Source Default Config (`runtime/scripts/forge_lib/config_policy.py`, `templates/install.sh`, `runtime/manifest.json`)**:
  - Enriched `config_policy.DEFAULT_CONFIG` as the single authoritative config source with `build_default_config()` / `render_default_config_json()`.
  - Updated `templates/install.sh` to generate `.agents/config.json` directly from staged `config_policy.py` and initialize fresh hosts in a genuine `halted` + empty tasks ready state (`lock.json` `status: "halted"`, empty `TASKS.yaml`, no fake `G1` Goal, no fake `ACCEPTANCE.json`) that passes `proto.py check` and `hygiene_check.py` immediately. Upgrades preserve all existing host state untouched.
  - Trimmed `runtime/manifest.json` `init_templates` to the 4 static host templates (`PLAYBOOK.md`, `DECISIONS.md`, `AGENTS.md`, `CLAUDE.md`).
- **Single-Source Entry Pointers & Docs Convergence**: Unified `templates/AGENTS.md` and `templates/CLAUDE.md` (identical 9-line thin pointers), shrunk `runtime/TEMPLATES.md` (27 lines), updated `docs/ADOPTION-GUIDE.md` (zero `v0.2.2` drift).
- **Independent review (`forge-v041-reviewer`, epoch 101, candidate `bfc2b19`)**: **PASS** (`review_rounds: 1`, 0 P0/P1/P2/P3 findings). Audited legacy test fixture updates (`test_connector_turn.py`, `test_forge_adoption.py`, `test_v03_product_acceptance.py` — fixture setup only, zero assertions weakened); independently verified `sh -n templates/install.sh` OK, **6/6** contract tests (`test_v041_asset_convergence.py`, 1.63s), **128/128** full unit suite (63.23s), `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T502` OK, `hygiene_check.py` OK (3/4 clauses mapped, 62 Markdown files, 0 broken links, 0 stale claims), and untouched `v0.4.0` root `.agents/` controller (`git diff --stat 4f13542` empty).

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
- Proceed to `T503` (`F5-C3`/`F5-C4` single structured `execution_contract` across dispatch/forge-loop/SKILL/TEMPLATES/Adapters, engineering cost metrics, and evidence-based conditional single-coordinator vs remote CAS evaluation).
