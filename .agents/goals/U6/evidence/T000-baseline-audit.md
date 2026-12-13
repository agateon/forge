# T000 Baseline & Sync Audit — Goal U6 (Forge v0.5.3)

- **Audit Date (UTC)**: `2026-12-13`
- **Repository**: `forge` (`/working_dir/c_1141b197ee610ff2/forge`)
- **Active Branch**: `dev/auto-dev` (tracking `origin/dev/auto-dev`)
- **Audit Scope**: Baseline verification for Goal `U6` (`Forge v0.5.3`) kickoff (`T000`)

## 1. Git Baseline & Branch Sync

| Check | Verified Value | Status |
| --- | --- | --- |
| `HEAD` (full / short) | `c974dca53b7e1529456063466031e047064d2c1e` (`c974dca`) | PASS |
| `origin/main` (full / short) | `da288354570858c0d694960b3c48b103a3b95057` (`da288354`) | PASS |
| Tag `v0.5.2^{commit}` | `da288354570858c0d694960b3c48b103a3b95057` (`da288354`, matches `origin/main`) | PASS |
| `git merge-base --is-ancestor origin/main HEAD` | Exit `0` (`ANCESTOR_OK`) | PASS |
| `git rev-list --left-right --count origin/main...HEAD` | `0` behind / `391` ahead (merged via `27da073`) | PASS |

Recent commit lineage at kickoff:
- `c974dca` `chore(u6): archive Goal U5 to .agents/archive/U5 and initialize Goal U6 (Forge v0.5.3 stabilization)`
- `27da073` `Merge remote-tracking branch 'origin/main' into dev/auto-dev`
- `da28835` `Merge pull request #85 from agateon/release/v0.5.2`

## 2. Version, Controller Metadata & Protocol Integrity

- `VERSION`: `0.5.2`
- `python3 scripts/bump_version.py --repo-root . check`: Exit `0` (`[version] OK: VERSION=0.5.2 and CHANGELOG.md are valid and consistent.`)
- `python3 .agents/scripts/proto.py check`: Exit `0` (`[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.`)
- `.agents/controller-version.json`:
  - `controller_version`: `"0.5.2"`
  - `controller_sha`: `"7aa9a3d771d3fd11bbf66981f6a59f66be310dc8"`
  - Tracked controller assets: `20`
  - Kickoff observation (addressed by `T601` / `U6-C1`): `controller_ref` (`"v0.4.8"`) and `notes` retain stale pre-`v0.5.2` metadata from `install.sh` partial refresh.

## 3. Goal U5 Archive Integrity (`.agents/archive/U5/`)

- Total archived files verified via `find .agents/archive/U5 -type f | sort | wc -l`: **`32`**
- Core Goal U5 records (7 files):
  - `.agents/archive/U5/ACCEPTANCE.json`
  - `.agents/archive/U5/DECISIONS.md`
  - `.agents/archive/U5/GOAL.md`
  - `.agents/archive/U5/HANDOFF.md`
  - `.agents/archive/U5/PROGRESS.jsonl`
  - `.agents/archive/U5/RELEASE.json`
  - `.agents/archive/U5/TASKS.yaml`
- `RELEASE.json` verification:
  - `schema_version`: `1`, `goal_id`: `"U5"`, `release_version`: `"0.5.2"`
  - `candidate_sha`: `f74f6d2700c38a7aa13b38b05c78f418c189cc77`
  - `verdict`: `"PASS"`, `accepted`: `true`
  - `accepted_obligations`: `["U5-C1", "U5-C2", "U5-C3", "U5-C4", "U5-C5", "U5-C6"]`
  - `unobserved_obligations`: `[]`
- Evidence directory (25 files), including all Wave 2 evidence and release seals:
  - Wave 2 evidence: `evidence/wave2-comparable-economics.md`, `evidence/wave2-live-gitea-acceptance.md`, `evidence/wave2-real-host-agateon-loops.md`
  - Integration & seal reports: `evidence/T998-integration-audit.md`, `evidence/t998-holistic-4axis-audit.json`, `evidence/t998-holistic-4axis-audit.md`, `evidence/t999-release-acceptance-seal.md`
  - Stage 1–3 evidence (5 files): `v050-migration-upgrade-rollback.json`, `v050-source-identity-and-discriminability.json`, `v050-stage1-host-loop-and-gate.md`, `v052-end-to-end-closed-loop-and-economics.json`, `v052-stage3-attribution-report.md`
  - Verification receipts (13 files): `verify-T000.json`, `verify-T001.json`, `verify-T501.json`–`verify-T509.json`, `verify-T998.json`, `verify-T999.json`

## 4. Immutable Design Baseline Verification

- File: `docs/research/v0.5-unified-product-architecture.md`
- Baseline commit: `354ec94`
- `git diff 354ec94 -- docs/research/v0.5-unified-product-architecture.md | wc -l`: **`0`** (`0`-line diff)
- SHA-256: `890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609` (matches `.agents/archive/U5/RELEASE.json` `economics_and_historical_notes.design_baseline_immutable.sha256`)

## 5. Audit Conclusion

All `T000` baseline and sync invariants are verified and green. Goal `U6` (`Forge v0.5.3`) is cleared to proceed into `T001` contract baseline verification.
