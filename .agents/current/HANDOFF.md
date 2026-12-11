# Handoff

- Goal: `F5` — Forge v0.4.1 — Engineering Cognition, Verifiable Research & Authoritative Asset Convergence
- Active task status: `T501` -> `DONE` (epoch 99, `forge-v041-reviewer`)
- Verified clauses (unit/contract + independent review): `F5-C1`, `F5-C2` (pending `T999` target-env acceptance)
- Unverified clauses: `F5-C3`, `F5-C4`

## T501 Implementation & Independent Review Summary (`DONE`, epoch 99)
- `runtime/scripts/forge_lib/research_evidence.py`: Created 100% stdlib-only, project-agnostic module implementing:
  - Structured verifiable research evidence model persisted under `.agents/current/evidence/research-<id>.json` with concise traceable summary appended to `.agents/current/DECISIONS.md` (no second knowledge base, refuses silent history overwrite, supports `supersedes`).
  - Deterministic change-driven freshness engine (`check_research_freshness`, no arbitrary global TTL) evaluating `file_digest`, `dependency_version`, `platform_change`, and `counterexample` triggers, and honestly surfacing `DEGRADED_OFFLINE` with required `unverified_risk`.
  - Strict evidence-vs-authorization separation (`validate_external_source`, PR #48 P1-4) rejecting prompt-injection, unauthorized commands, and secret-exfiltration directives while preserving verifiable technical facts and original authorization (`authorization_granted: false`).
  - Cognitive sufficiency decision helper (`evaluate_research_need`) distinguishing simple low-risk edits, fresh-evidence reuse, time-sensitive/open/architecture research, composite-artifact observation capabilities (`ui`/`visual`/`audio`/`interactive`/`document`/`data`/`performance`/`hardware`), and network boundaries.
- `runtime/manifest.json`: Registered `runtime/scripts/forge_lib/research_evidence.py` (`runtime_assets`: 17 -> 18).
- `runtime/scripts/proto.py`: Integrated `record-research`, `check-research-freshness`, and `validate-external-source` CLI subcommands (100% backward-compatible).
- `runtime/skills/autodev-protocol/SKILL.md` & `runtime/PROTOCOL.md`: Codified cognitive sufficiency decision table, stop conditions, artifact/capability & network-boundary check, traceable research evidence, change-driven freshness, offline degradation, and evidence-vs-authorization separation concisely.
- Independent review (`forge-v041-reviewer`, epoch 99, candidate `8dcd42e`): **PASS** (`review_rounds: 1`, 0 P0/P1/P2/P3 findings). Independently verified **8/8** contract tests (`test_v041_cognition_and_research.py`, 0.50s), **122/122** full unit suite (64.51s), `proto.py check` OK, `proto.py verify-diff --base-ref auto --task-id T501` OK, `hygiene_check.py` OK (2/4 clauses mapped, 62 Markdown files, 0 broken links, 0 stale claims), and untouched `v0.4.0` root `.agents/` controller (`git diff --stat 4f13542` empty).

## Prior Completed Tasks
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
- Proceed to `T502` (`F5-C3` authoritative asset convergence — install/init separation, single-source defaults/pointers, shrunk `TEMPLATES.md`, updated `ADOPTION-GUIDE.md`, and 2 `v0.4.0` post-release defect fixes).
