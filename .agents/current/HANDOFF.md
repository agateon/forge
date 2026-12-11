# Handoff

- Goal: `F5` — Forge v0.4.1 — Engineering Cognition, Verifiable Research & Authoritative Asset Convergence
- Active task status: `T001` -> `DONE` (epoch 97, `forge-v041-reviewer`)
- Verified clauses: none yet
- Unverified clauses: F5-C1, F5-C2, F5-C3, F5-C4

## T001 Kickoff Alignment & Acceptance Baseline Summary (`DONE`, epoch 97)
- `docs/research/v0.4x-engineering-cognition.md`: Light factual alignment from candidate v5 to active `v0.4.1` (`Goal F5`) delivery baseline grounded in released `v0.4.0` (`ee58b27e2297f77b90be1921411efcafaeafa804`), `main` (`54484ae`), and `docs/research/v0.4.0-post-release-verification.md` (PR #54 / `7a345f3`). Explicitly incorporates the two `v0.4.0` post-release defects under `K-C3` (`F5-C3`) while preserving all `K-C1`–`K-C4` obligations, v2–v5 independent review rulings (including PR #48 P1-4 evidence/authorization separation and conditional single-coordinator vs. remote CAS evaluation), and `P`/`D`/portable boundaries verbatim.
- `docs/research/README.md`: Updated `v0.4x-engineering-cognition.md` row and `Forward engineering baseline` note to reflect active `v0.4.1` (`Goal F5`) delivery grounded in released `v0.4.0` (`ee58b27`) and `v0.4.0-post-release-verification.md`.
- `.agents/current/ACCEPTANCE.json`: Materialized formal schema_version 1 acceptance baseline for `Goal F5` with all 4 obligations (`F5-C1`–`F5-C4`, all `REQUIRED`, `TARGET`, `independent: true`) mapped 1-to-1 to `K-C1`–`K-C4`.
- Independent review (`forge-v041-reviewer`, epoch 97, candidate `1a8695e`): **PASS** (`review_rounds: 1`, 0 P0/P1/P2/P3 findings). Verified light factual alignment only, complete `ACCEPTANCE.json` (`F5-C1`–`F5-C4` `REQUIRED`/`TARGET`/`independent: true`), `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T001` OK, `hygiene_check.py` OK (62 Markdown files, 0 broken links, 0 stale claims), and untouched `v0.4.0` root `.agents/` controller (`git diff --stat 4f13542` empty).

## T000 Baseline Verification & Review Summary (`DONE`, epoch 95)
- Unit tests (`pytest -q tests/unit`): **114 passed, 1 warning**; `bump_version.py check` (`0.4.0`), `proto.py check`, `verify-diff`, `hygiene_check.py` all OK.
- Independent review (`forge-v041-reviewer`, epoch 95): **PASS** (`review_rounds: 1`, 0 P0/P1/P2/P3 findings).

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
- Proceed to `T501` (`Implement engineering cognition, verifiable research evidence module, freshness/invalidation & evidence/authorization separation`).
