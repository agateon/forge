# Goal `U6` (`Forge v0.5.3`) — T998 4-Axis Global Integration Audit

- **Task**: `T998` (`Goal U6` — Forge `v0.5.3` Stabilization)
- **Goal / Clauses**: `U6` (`U6-C1`, `U6-C2`, `U6-C3`, `U6-C4`, `U6-C5`, `U6-C6`)
- **Branch / Audited HEAD / Epoch**: `dev/auto-dev` @ `d5ffa23` (`d5ffa23562a7aa31df82b61ea2297c96d723b35d`, `fencing_token=167`)
- **Commit Lineage (`U6`)**:
  - `c974dca`: Archive Goal `U5` to `.agents/archive/U5/` (32 files) and initialize Goal `U6`
  - `45cfab6`: Complete `T000` baseline audit and `T001` `U6` contract baseline (`6/6` mapped)
  - `f9aca66`: Complete `T601`/`T602` unified lifecycle, `forge-loop.sh` convergence, and multi-mode dispatch
  - `01900cf`: Complete `T603`/`T604` UX convergence, scoped verification reuse, and smart concurrency
  - `d5ffa23`: Complete `T605` real-host practice, native Harness comparison, and `v0.5.3` controller sync
- **Audit Date (UTC)**: `2026-12-13`
- **Verdict**: **PASS** (`0` failures across all 4 axes; `0` skips across all 236 active unit/integration tests including live Gitea `1.23.7` E2E and offline local LLM; ready for independent `T998` review and `T999` release seal)

## Live Verification Summary (Executed on `d5ffa23`)

| Verification Command | Exit Code | Observed Result |
| --- | ---: | --- |
| Live Gitea `1.23.7` startup (`/working_dir/c_ffdbb8588e7088de/forge_env/start_gitea.py`) | `0` | `GITEA_UP pid=300418 version={"version":"1.23.7"}` on `http://127.0.0.1:3000/api/v1/version` |
| `python3 .tmp/run_t998_pytest.py` (`pytest -q -rs -n auto --dist worksteal tests/unit` with live Gitea creds) | `0` | **`242` collected: `236 passed, 6 skipped, 0 failed`**. All `6` skips are expected archived-goal checks in `tests/unit/test_u5_contract_baseline.py:55` (`Goal U5 has been archived into .agents/archive/U5/; skipping active-goal check.`). **`0` active tests skipped** (`236/236` active tests passed, including live Gitea `1.23.7` E2E and offline `unshare` local LLM). |
| `pytest -v tests/unit/test_v045_hosting_neutrality.py -k test_real_gitea_instance_unified_lifecycle_end_to_end` | `0` | `1 passed, 5 deselected, 1 warning in 12.45s` against live Gitea `1.23.7` |
| `pytest -q tests/unit/test_bootstrap_trust_boundary.py` | `0` | `3 passed, 0 failed` |
| `python3 .agents/scripts/proto.py check` | `0` | `[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.` |
| `python3 .agents/scripts/hygiene_check.py --repo-root . --strict-contracts` | `0` | `[hygiene] Goal contract clauses: 6/6 mapped to contract tests` / `[hygiene] OK (113 Markdown files checked, 0 broken links, 0 stale claims).` |
| `python3 scripts/bump_version.py check` | `0` | `[version] OK: VERSION=0.5.3 and CHANGELOG.md are valid and consistent.` |
| `git diff 354ec94 -- docs/research/v0.5-unified-product-architecture.md` | `0` | `0` diff lines; SHA-256 `890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609` immutable |
| AST stdlib-only & `shell=True` audit (`runtime/scripts/forge_lib/*.py` + `runtime/scripts/proto.py`) | `0` | `7` Python files checked: `0` non-stdlib imports, `0` AST `shell=True` hits, `0` raw `shell=True` matches across `runtime/` |
| `runtime/scripts/` vs `.agents/scripts/` parity & `.agents/forge-install.json` audit | `0` | `11/11` script files SHA-256 identical (`0` missing, `0` extra, `0` diffs); `20/20` installed assets in `.agents/forge-install.json` match on-disk SHA-256 (`0` mismatches) |
| `.agents/archive/U5/` completeness check (`find .agents/archive/U5 -type f`) | `0` | **`32/32`** archived files intact |

## Axis 1 — Architecture, Unified State & Controller Parity

1. **Immutable Design Baseline**:
   - `git diff 354ec94 -- docs/research/v0.5-unified-product-architecture.md` returned `0` lines (`rc=0`).
   - Verified SHA-256 of [v0.5-unified-product-architecture.md](../../../../docs/research/v0.5-unified-product-architecture.md) remains `890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609`.
2. **Zero Dual-State Leakage**:
   - Verified `.agents/coordination.json` (`true`) and `.agents/goals/U6/` (`true`) are active while legacy `.agents/lock.json` (`false`) and `.agents/current/` (`false`) are absent.
3. **Self-Hosted Controller Promotion & Parity (`v0.5.3`)**:
   - `.agents/controller-version.json` records `controller_version: "0.5.3"`, `controller_ref: "dev/auto-dev"`, `controller_sha: "98def743d38648ffa221f056f3e37cdb17764380"`, `promoted_at: "2026-12-13T13:41:54Z"`, tracking `20` controller assets.
   - SHA-256 parity audit confirmed `11/11` files under `runtime/scripts/` are bit-identical to `.agents/scripts/` (`0` diffs, `0` extra/missing files) and `20/20` assets in `.agents/forge-install.json` match on-disk digests (`0` mismatches).
4. **Goal `U5` Archive Integrity**:
   - `.agents/archive/U5/` retains all `32/32` files intact, including [RELEASE.json](../../../archive/U5/RELEASE.json) and [wave2-comparable-economics.md](../../../archive/U5/evidence/wave2-comparable-economics.md).

## Axis 2 — `U6-C1`–`U6-C5` Evidence Verification & Live Gitea Zero-Skip Coverage

All `U6-C1`–`U6-C5` evidence files and verification receipts are verified present on disk under `.agents/goals/U6/evidence/`:

- Baseline & Contract Setup: [T000-baseline-audit.md](T000-baseline-audit.md), [verify-T000.json](verify-T000.json), [verify-T001.json](verify-T001.json)
- `T601`–`T605` Verification Receipts: [verify-T601.json](verify-T601.json), [verify-T602.json](verify-T602.json), [verify-T603.json](verify-T603.json), [verify-T604.json](verify-T604.json), [verify-T605.json](verify-T605.json)
- Engineering Economics & Real-Host Practice Reports: [u6-efficiency-benchmark.md](u6-efficiency-benchmark.md), [u6-real-host-and-harness-comparison.md](u6-real-host-and-harness-comparison.md)

| Clause | Verified Evidence & Test Coverage | Status |
| --- | --- | --- |
| **`U6-C1`** | Unified lifecycle closure (`archive`, `init-goal`, `verify-history`, `T999` `deliver-result`, `install.sh` metadata refresh) in `f9aca66`, [T000-baseline-audit.md](T000-baseline-audit.md), [verify-T601.json](verify-T601.json), `tests/unit/test_v053_lifecycle_and_modes.py`, `tests/unit/test_u6_contract_baseline.py` | **VERIFIED** |
| **`U6-C2`** | `forge-loop.sh` unified-state convergence & multi-mode `dispatch`/`run-auto` orchestration in `f9aca66`, [verify-T602.json](verify-T602.json), `tests/unit/test_v053_lifecycle_and_modes.py`, `tests/unit/test_u6_contract_baseline.py` | **VERIFIED** |
| **`U6-C3`** | Converged `SKILL.md`, `adapters/*.md`, scheduling templates, and self-discovery UX in `01900cf`, [verify-T603.json](verify-T603.json), `tests/unit/test_v053_ux_and_efficiency.py`, `tests/unit/test_u6_contract_baseline.py` | **VERIFIED** |
| **`U6-C4`** | Scoped `verification_input_digest` (`scoped_disjoint` reuse, `0` drift re-verifies, `1.30x` parallel speedup over serial) & smart admission (`recommend_execution_mode`) in `01900cf`, [u6-efficiency-benchmark.md](u6-efficiency-benchmark.md), [verify-T604.json](verify-T604.json), `tests/unit/test_v053_ux_and_efficiency.py` | **VERIFIED** |
| **`U6-C5`** | Real-host engineering practice on `agateon/agateon` and `randomgitsrc/recteon` (`STOP_REVOKED`, atomic rollback, zero host intrusion) + Forge `v0.5.3` vs. Native Harness comparison (`API billing = UNKNOWN`) in `d5ffa23`, [u6-real-host-and-harness-comparison.md](u6-real-host-and-harness-comparison.md), [verify-T605.json](verify-T605.json) | **VERIFIED** |
| **`U6-C6`** | Live Gitea `1.23.7` + Offline + Bare Git + GitHub unit/integration suite (`236/236` active tests passed, `0` active skips, `0` failed), `v0.5.3` version & controller promotion verified; awaiting independent `T998` review, `T999` seal, and CI merge to `main` | **IN PROGRESS (READY FOR T998 REVIEW / T999)** |

## Axis 3 — Protocol, Contract Mapping & Documentation Hygiene

- `python3 .agents/scripts/proto.py check` exited `0`: `[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.`
- `python3 .agents/scripts/hygiene_check.py --repo-root . --strict-contracts` exited `0`: `6/6` `U6-C1`–`U6-C6` contract clauses mapped to contract tests, `113` Markdown files checked, `0` broken links, `0` stale claims.
- `python3 scripts/bump_version.py check` exited `0`: `[version] OK: VERSION=0.5.3 and CHANGELOG.md are valid and consistent.`

## Axis 4 — Regression & Security Boundary Verification

- **Full Unit & Live-Gitea Suite (`d5ffa23`)**: `python3 .tmp/run_t998_pytest.py` (`pytest -q -rs -n auto --dist worksteal tests/unit` with `FORGE_GITEA_CREDS_PATH` and live Gitea `1.23.7` tokens) exited `0`: **`236 passed, 6 skipped, 0 failed`** (`242` collected).
  - The `6` skipped tests are exclusively `tests/unit/test_u5_contract_baseline.py` active-goal checks (`Goal U5 has been archived into .agents/archive/U5/; skipping active-goal check.`).
  - **Live Gitea `1.23.7` E2E** (`tests/unit/test_v045_hosting_neutrality.py::test_real_gitea_instance_unified_lifecycle_end_to_end`) **PASSED** (`0` skips).
  - **Offline Local LLM under `unshare`** (`tests/unit/test_v045_offline_and_recovery.py`) **PASSED** (`0` skips).
- **Bootstrap Trust Boundary**: `pytest -q tests/unit/test_bootstrap_trust_boundary.py` exited `0` (`3 passed, 0 failed`).
- **Stdlib-Only Runtime Engine**: AST import audit across all `7` Python modules (`runtime/scripts/forge_lib/*.py` + `runtime/scripts/proto.py`) verified **`0` non-stdlib imports**.
- **Zero Shell Injection Surface**: Both AST keyword inspection (`shell=True`) on the `7` core runtime modules and raw text scan across all of `runtime/` returned **`0` matches**.
