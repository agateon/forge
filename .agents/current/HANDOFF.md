# Handoff

- Goal: `F5` — Forge v0.4.1 — Engineering Cognition, Verifiable Research & Authoritative Asset Convergence
- Active task status: `T999` -> `IN_REVIEW` (epoch 108, `forge-v041-acceptance-verifier`)
- Candidate SHA verified: `e979ed8d0d76beade6a961b119cc9d9ef409f653` (`producer: forge-v041-worker`, `verifier: forge-v041-acceptance-verifier`)
- Acceptance receipt: `.agents/current/RELEASE.json` (`F5-C1`..`F5-C4` all `OBSERVED` / `PASS`, SHA-256 digests bound to `.agents/current/evidence/f5-c*.json`)

## T999 Target-Environment Acceptance Summary (epoch 108, candidate `e979ed8d`)

| Obligation | Evidence Artifact | Observed Result | Verdict |
| :--- | :--- | :--- | :--- |
| **F5-C1** | `.agents/current/evidence/f5-c1-cognition.json` | Installed `research_evidence.py` + `proto.py record-research` triggered `targeted_research_and_probe` on time-sensitive dependency, verified live `tomllib` probe & revised route in `DECISIONS.md`; simple-edit control returned `skip_external_search` / `reuse_existing_evidence`; composite `ui`/`document` artifacts flagged `code_tests_sufficient=false` with explicit observation capabilities & `offline_degraded_probe` boundary. | `OBSERVED` / `PASS` |
| **F5-C2** | `.agents/current/evidence/f5-c2-research-evidence.json` | `record-research` persisted JSON evidence & rejected duplicate overwrite; `check-research-freshness` kept 2020-dated record `FRESH` (`change_driven_no_global_ttl`), then returned `rc=1` `STALE` with `file_digest` + `dependency_version` triggers after mutation; offline record required `unverified_risk` and reported `DEGRADED_OFFLINE`; `validate-external-source` returned `REJECT_DIRECTIVES_KEEP_FACTS` (`authorization_granted=false`) across all 3 threat categories while preserving 2 facts. | `OBSERVED` / `PASS` |
| **F5-C3** | `.agents/current/evidence/f5-c3-asset-convergence.json` | Fresh `templates/install.sh` produced `halted` lock (`fencing_token=0`), empty tasks with no fake `G1` or `ACCEPTANCE.json`, `config.json == build_default_config`, `AGENTS.md == CLAUDE.md`, `proto.py check` PASS; `init-goal --acceptance-mode none` omitted `T999` and passed `proto.py check`; `metrics --progress-file .agents/archive/F4/PROGRESS.jsonl` read archived sibling `TASKS.yaml`; `dispatch --json` emitted canonical `execution_contract` (v1, `per_slice_remote_cas`) aligned with `forge-loop.sh`, `SKILL.md`, `TEMPLATES.md`, and `runtime/adapters/README.md`. | `OBSERVED` / `PASS` |
| **F5-C4** | `.agents/current/evidence/f5-c4-cost-and-compat.json` | `runtime/scripts/proto.py metrics --json` emitted observable `engineering_cost` (`runtime_asset_count=18`, `init_template_count=4`, `duplicate_authority_points.total=0`, zero fabricated savings %); real `v0.4.0` (`4f13542`) -> `v0.4.1` upgrade preserved active Goal, `TASKS.yaml`, `config.json`, `archive/`, and `lock.json` byte-for-byte with clean simulated-failure rollback; competing-driver bare-remote CAS push rejected; `git diff --stat 4f13542` confirmed root `v0.4.0` `.agents/` controller untouched. | `OBSERVED` / `PASS` |

## Gate Snapshot (`T999` -> `IN_REVIEW`)
- `python3 .agents/scripts/proto.py check --require-release`: `RELEASE.json` schema, candidate SHA, distinct identities, and all 4 evidence SHA-256 digests validated with zero receipt errors (only expected pre-review status notice that `T999` is not yet `DONE`).
- `python3 .agents/scripts/proto.py verify-diff --base-ref auto --task-id T999`: **OK**
- `python3 .agents/scripts/hygiene_check.py --strict-contracts`: **OK** (`4/4` Goal contract clauses mapped, 62 Markdown files checked, 0 broken links, 0 stale claims)

## Next Step
- Independent reviewer (`forge-v041-reviewer`) to review `T999` acceptance receipt & evidence, transition `T999` -> `DONE`, verify `python3 .agents/scripts/proto.py check --require-release` exits 0, and proceed to `F5` release.
