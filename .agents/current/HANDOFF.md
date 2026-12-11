# Handoff

- Goal: `F5` — Forge v0.4.1 — Engineering Cognition, Verifiable Research & Authoritative Asset Convergence
- Active task status: `T504` -> `IN_REVIEW` (epoch 104, `forge-v041-worker`, awaiting independent review)
- Verified clauses (unit/contract): `F5-C1`, `F5-C2`, `F5-C3`, `F5-C4` (`4/4` mapped; `T504` awaiting independent review, `T998` convergence & `T999` target-env acceptance next)

## T504 Implementation Summary (`IN_REVIEW`, epoch 104)
- **Version Bump & Release Notes (`VERSION`, `CHANGELOG.md`)**:
  - Bumped `VERSION` from `0.4.0` to `0.4.1` via `python3 scripts/bump_version.py bump patch`, promoting `## [0.4.1] - 2026-12-11` and updating `[Unreleased]` / `[0.4.1]` compare links.
  - Documented `F5-C1`–`F5-C4` and both `v0.4.0` post-release defect fixes accurately in `CHANGELOG.md`.
  - Verified `python3 scripts/bump_version.py check` -> **OK**.
- **Bilingual Documentation Sync (`README.md`, `README.zh-CN.md`)**:
  - Updated pinned release tag examples to `v0.4.1` and documented `v0.4.1` capabilities (install-vs-init `halted` ready state, engineering cognition & verifiable research evidence, canonical `execution_contract`, observable `engineering_cost` metrics).
- **Manifest Integrity & `v0.4.0 -> v0.4.1` Upgrade/Rollback Tests (`tests/unit/test_v041_execution_cost_and_contract.py`)**:
  - Added `# contract: F5-C3` / `# contract: F5-C4` tests verifying `runtime/manifest.json` has exactly `18` `runtime_assets` and `4` `init_templates` (zero duplicates, all files exist on disk) plus full `v0.4.0 -> v0.4.1` host upgrade (preserving active Goal `G7`, `TASKS.yaml`, `config.json`, `PLAYBOOK.md`, `lock.json`, `.agents/archive/G0/`, and user `AGENTS.md`/`CLAUDE.md` content) and rollback restoration on simulated failed upgrade.
- **Verification**: `bump_version.py check` OK, **139/139** unit tests PASS (68.87s), `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T504` OK, `hygiene_check.py --strict-contracts` OK (`4/4` clauses mapped), root `.agents/` `v0.4.0` controller untouched.

## Prior Completed Tasks
- `T503` (`DONE`, epoch 103, `forge-v041-reviewer` PASS): Single structured `execution_contract`, observable `engineering_cost` metrics, `D-F5-01` `per_slice_remote_cas` evaluation across 6 counterexamples; 137/137 unit tests.
- `T502` (`DONE`, epoch 101, `forge-v041-reviewer` PASS): Asset convergence + 2 v0.4.0 post-release defect fixes; 128/128 unit tests.
- `T501` (`DONE`, epoch 99, `forge-v041-reviewer` PASS): `research_evidence.py`, `proto.py` research CLI, manifest 18/18, `SKILL.md` & `PROTOCOL.md`; 122/122 unit tests.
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
- Independent Reviewer audits `T504` (`IN_REVIEW`) for `0.4.1` version bump, `CHANGELOG.md`/`README.md`/`README.zh-CN.md` accuracy, `runtime/manifest.json` 18/18 integrity, and `v0.4.0 -> v0.4.1` upgrade/rollback compatibility.
