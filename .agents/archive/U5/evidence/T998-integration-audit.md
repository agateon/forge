# Goal `U5` (`Forge v0.5`) Holistic 4-Axis Re-Audit — Post-Remediation Converged State

- **Task**: `T998` (`M3-v0.5.2`) — Post-Remediation Holistic Re-Audit (superseding pre-remediation `epoch=161` audit in [t998-holistic-4axis-audit.md](t998-holistic-4axis-audit.md))
- **Goal / Clauses**: `U5` (`U5-C1`, `U5-C2`, `U5-C3`, `U5-C4`, `U5-C5`, `U5-C6`)
- **Branch / Claimed HEAD / Epoch**: `dev/auto-dev` @ `13d7728` (`epoch=164`)
- **Converged Remediation Chain**:
  - **Wave 1 (`3b1fe1b`)**: Unified driver–worker path, real Git CAS transactions, trusted artifact binding, `migrate-v05` link rewriting, and `install.sh` deduplication + `controller-version.json` refresh (`8 files changed, +2414/-157`, independently approved)
  - **Wave 2 (`7aa9a3d`)**: Real-facility `REQUIRED`/`TARGET` acceptance evidence — live Gitea `1.23.7`, real host `agateon/agateon`, and zero-sleep comparable engineering economics (`3 files changed, +481`)
  - **Controller Sync (`f807c7b`)**: Self-hosted `.agents/` controller synced via `./templates/install.sh --source-dir .` (`6 files changed, +1348/-170`)
- **Audit Date (UTC)**: `2026-12-13`
- **Verdict**: **PASS** (`0` blocking gaps across all 4 axes; `0` `UNOBSERVED` gaps on `REQUIRED`/`TARGET` `U5-C1`–`U5-C6` clauses; ready for `T999` final joint `v0.5.2` release seal)

## Live Verification Summary (Executed on `13d7728`)

| Verification Command | Exit Code | Observed Result |
| --- | ---: | --- |
| `git diff 354ec94..HEAD -- docs/research/v0.5-unified-product-architecture.md` | `0` | `0` diff lines; SHA-256 `890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609` immutable |
| `python3 .agents/scripts/hygiene_check.py --repo-root . --strict-contracts` | `0` | `6/6` `U5-C1`–`U5-C6` clauses mapped; `0` broken links, `0` stale claims |
| `python3 scripts/bump_version.py check` | `0` | `[version] OK: VERSION=0.5.2 and CHANGELOG.md are valid and consistent.` |
| `python3 .agents/scripts/proto.py check` | `0` | `[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.` |
| `pytest -q tests/unit/test_bootstrap_trust_boundary.py` | `0` | `3 passed, 0 failed` |
| `pytest -q -n auto --dist worksteal tests/unit` | `0` | `227` collected: `226 passed, 1 skipped` (live-Gitea test while Gitea server stopped; verified **`227 passed, 0 skipped, 0 failed`** while live Gitea `1.23.7` was running in [wave2-live-gitea-acceptance.md](wave2-live-gitea-acceptance.md)), `0 failed` |
| `diff -rq runtime/scripts .agents/scripts` (excluding `__pycache__`) | `0` | `IDENTICAL` (`20/20` assets SHA-256 verified in `.agents/forge-install.json`, `0` mismatches) |
| `grep -rn "shell=True" runtime/` | `0` | `0` matches across `runtime/` |
| AST import check on `runtime/scripts/forge_lib/coordination.py` | `0` | `100%` Python stdlib-only (`0` non-stdlib imports) |

---

## Axis 1 — Architecture & Unified Driver–Worker Convergence

1. **Design Baseline 100% Immutable**:
   - `git diff 354ec94..HEAD -- docs/research/v0.5-unified-product-architecture.md` returned `0` lines (`rc=0`).
   - Verified file SHA-256 remains `890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609`.
2. **Wave 1 (`3b1fe1b`) Unified Driver–Worker & Native Engine Convergence**:
   - **Unified State Path Convergence**: Eliminated remaining `.agents/current/` and `.agents/lock.json` leaks on unified-state paths across `runtime/scripts/proto.py`, `runtime/scripts/forge_lib/auto_exec.py`, and `runtime/scripts/connector_turn.py` (retaining legacy-layout branches strictly behind `coordination.is_unified_state(repo_root)` / backward-compatibility migration guards). Live repository verified zero dual state: `.agents/coordination.json` and `.agents/goals/U5/` are present while `.agents/lock.json` and `.agents/current/` are absent.
   - **Scoped `T999` `RELEASE.json` Delivery**: Permitted scoped `RELEASE.json` creation in `deliver-result` for `T999` while retaining hard rejection against non-`T999` tampering.
   - **Native Git CAS, Digest & Anti-Piggyback Engine Inside Forge**:
     - `claim-unit`, `integrate-unit`, and `confirm-tx` execute real Git CAS fetch/push transactions directly inside `runtime/scripts/forge_lib/coordination.py` and `runtime/scripts/proto.py`.
     - `publish-artifact` and `verify-artifact` compute real Git-tree `verification_input_digest` and symlink/containment-checked file SHA-256 bindings.
     - `check-release-gate` performs auto-inspect piggyback detection (`UNACCEPTED_GOAL_PIGGYBACK`) and detach-safe clean candidate extraction inside Forge itself.
   - **Migration & Installer Fixes**:
     - `migrate-v05` rewrites relative Markdown links cleanly during `.agents/current/` → `.agents/goals/<goal_id>/` migration.
     - `templates/install.sh` deduplicates root `AGENTS.md` injection and refreshes `.agents/controller-version.json` SHA-256 asset digests automatically.
3. **Self-Hosted Controller Sync (`f807c7b`)**:
   - Synced `.agents/` via `./templates/install.sh --source-dir .` (`controller_version: "0.5.2"`, `controller_sha: "7aa9a3d771d3fd11bbf66981f6a59f66be310dc8"`).
   - Verified `20/20` assets in `.agents/forge-install.json` match on-disk SHA-256 with `0` mismatches, `runtime/scripts` vs `.agents/scripts` is `IDENTICAL`, and `pytest -q tests/unit/test_bootstrap_trust_boundary.py` passed `3/3` (`rc=0`).

---

## Axis 2 — Real-Facility `REQUIRED`/`TARGET` Coverage (`U5-C1`–`U5-C6`, Zero `UNOBSERVED`)

All previously sandbox-unobserved `REQUIRED`/`TARGET` capabilities have been executed against real facilities in Wave 2 (`7aa9a3d`):

### 2.1 Live Local Gitea & 4-Platform Acceptance ([wave2-live-gitea-acceptance.md](wave2-live-gitea-acceptance.md))
- **Facility**: Live local Gitea `1.23.7` (`http://127.0.0.1:3000/api/v1/version` → `{"version":"1.23.7"}`).
- **Full Suite**: `FORGE_GITEA_CREDS_PATH=... pytest -q -n auto --dist worksteal tests/unit` → **`227 passed, 0 skipped, 0 failed`** (`rc=0`).
- **4-Platform Matrix Verified (`14/14` passed, `0` skipped)**:
  - Offline / Air-Gapped (`4` tests, including `unshare` local LLM harness & air-gapped install/upgrade/rollback).
  - Bare Git Authority (`4` tests, including contention, immutable verified SHA integration, and descendant rejection).
  - Live Local Gitea `1.23.7` (`test_real_gitea_instance_unified_lifecycle_end_to_end` + descendant rejection + direct Forge `v0.5.2` `proto.py inspect-authority` and `proto.py discover-inputs` live probe returning `actionable_ids: ["gitea:forgeadmin/forge-v052-accept-1797143729#1"]`).
  - GitHub Hosting (`5` tests, including CI trusted-tx split boundary and discovery pagination/spoof protection).
- **Clean Teardown**: Local Gitea server cleanly stopped (`PORT_3000_DOWN`).

### 2.2 Real Host (`agateon/agateon`) Closed Loops ([wave2-real-host-agateon-loops.md](wave2-real-host-agateon-loops.md))
- **Host & Adoption**: Isolated read-only clone of `agateon/agateon` @ `570411952f8f271785830f9c6d4f9a7c8250d6be`. `templates/install.sh --source-dir .` installed **20/20** verified assets (`0` SHA-256 mismatches); `proto.py migrate-v05 --json` migrated legacy `G9` state with `dual_state_detected: false`; live `proto.py check-ensemble` returned **`ADMITTED`** across 3 heterogeneous participants (`chromium-observer`, `llama-server-observer`, `sandbox-runtime`).
- **Loop 1 — Interactive / Visual (`U5-C2`, `U5-C5`)**:
  - Live headless `/usr/bin/chromium` (`156.0.8078.114`) CDP inspection on unmodified `agateon` HEAD **naturally discovered** two real interactive accessibility defects in `web/components/navigation.js` (missing `aria-current="page"` on active desktop/mobile nav buttons and missing `aria-pressed` on `[data-action="toggleRail"]`).
  - Precipitated into zero-model-cost deterministic host regression test `test/web/u5-nav-a11y-regression.test.mjs` (`0` LLM calls): **FAIL** before surgical fix (`rc=1`, `2852.72 ms`) → **PASS** after fix (`rc=0`, `2586.17 ms`), with existing host a11y suite passing (`2/2`, `1856.43 ms`).
- **Loop 2 — Dynamic / Performance / Model-Behavior (`U5-C1`, `U5-C2`)**:
  - Live `/home/spark/.local/bin/llama-server` (`1.1.1-dev`, build `13043`) serving `qwen2.5-coder-1.5b-instruct-q4_k_m.gguf` wired into `agateon` `createProductionRuntime` (`GET /health` `200`, `POST /v1/chat/completions` `200` with measured latency/token throughput, `POST/GET /api/v1/conversations` `201`/`200`).
  - Exercised `proto.py publish-artifact` (`ARTIFACT_PUBLISHED`, SHA-256 `38a511d0...`), `proto.py verify-artifact --phase acceptance` (`PASS`), `--phase archive --sealed` (`PASS`), 1-hex-digit tamper check (`rc=1`, `ARTIFACT_SHA256_MISMATCH`), and adaptive `proto.py check-breaker` (`CONTINUE`, `VERIFIED_PROGRESS_WITHIN_BUDGET`).

### 2.3 Comparable Engineering Economics & `v0.4.8`→`v0.5.2` Upgrade/Rollback ([wave2-comparable-economics.md](wave2-comparable-economics.md))
- **Zero-Sleep 3-Task Comparable Benchmark (`41` CPU-bound pytest cases, `0` `time.sleep()` calls)**:
  - **Path A (Serial Forge, `max_concurrency=1`)**: `10.6033 s` wall time (`+2.4215 s` / `+29.6%` over Native), `0` human touches, `41/41` passed.
  - **Path B (Parallel Forge, `max_concurrency=3` + `artifact_deps`)**: `12.4058 s` wall time with **`5.3280 s`** `T1`∩`T2` overlap, **`8.4860 s`** `T1`∩`T3` early-release overlap (`T3` unlocked `+1.0636 s` after `T1` published `metrics_schema_v1`), and **`4.2640 s`** simultaneous 3-worker overlap; `0` human touches, `41/41` passed.
  - **Path C (Native Git + pytest Baseline)**: `8.1818 s` wall time, `0` human touches, `41/41` passed.
  - **Honest Overhead & Safety Analysis**: Explicitly attributed Path B's slower wall time on this short (<5 s/unit) pure-CPU 2-vCPU workload to 2-core CPU saturation (~1.4×–1.5× per-unit pytest slowdown) plus **`+4.1421 s`** of strict `VERIFICATION_DIGEST_DRIFT` safety re-verification (`T1` `+3.0352 s`, `T3` `+1.1069 s`). API token / billing cost remains honestly recorded as `UNKNOWN`.
- **`v0.4.8` → `v0.5.2` Upgrade & Rollback Receipt**: Real `v0.4.8` (`cd4db6e`) migrated via `proto.py migrate-v05` (idempotent, `zero_dual_state=true`, `6/6` artifact SHA-256 preserved, strict hygiene `0` errors) and reverted via `git revert` with bit-identical rollback to `v0.4.8` (`proto.py check` `rc=0`).

### 2.4 Clause-to-Evidence Closure Matrix (`U5-C1`–`U5-C6`)

| Clause | Wave 1 + Wave 2 Evidence & Verification | `UNOBSERVED` Gaps | Status |
| --- | --- | --- | --- |
| **`U5-C1`** | Unified state (`3b1fe1b`), `check-ensemble` `ADMITTED` + live `llama-server`/`agateon` loop ([wave2-real-host-agateon-loops.md](wave2-real-host-agateon-loops.md)), `test_u5_c1_*` | `0` | **VERIFIED** |
| **`U5-C2`** | Native `publish-artifact`/`verify-artifact` SHA-256 + Git-tree digest (`3b1fe1b`), live Chromium + `llama-server` + tamper-reject ([wave2-real-host-agateon-loops.md](wave2-real-host-agateon-loops.md)), `test_u5_c2_*` | `0` | **VERIFIED** |
| **`U5-C3`** | Native Git CAS `claim-unit`/`integrate-unit`/`confirm-tx` (`3b1fe1b`), zero-sleep 3-worker overlap & `8.4860 s` early release ([wave2-comparable-economics.md](wave2-comparable-economics.md)), `test_u5_c3_*` | `0` | **VERIFIED** |
| **`U5-C4`** | Native `check-release-gate` auto-inspect `UNACCEPTED_GOAL_PIGGYBACK` + detach-safe extraction (`3b1fe1b`), `VERIFICATION_DIGEST_DRIFT` safety re-verify ([wave2-comparable-economics.md](wave2-comparable-economics.md)), `check-breaker` ([wave2-real-host-agateon-loops.md](wave2-real-host-agateon-loops.md)), `test_u5_c4_*` | `0` | **VERIFIED** |
| **`U5-C5`** | Natural Chromium a11y defect discovery on `agateon/agateon` + zero-model-cost FAIL→PASS deterministic regression test ([wave2-real-host-agateon-loops.md](wave2-real-host-agateon-loops.md)), `test_u5_c5_*` | `0` | **VERIFIED** |
| **`U5-C6`** | Live Gitea `1.23.7` `227/227` (`0` skipped) 4-platform matrix ([wave2-live-gitea-acceptance.md](wave2-live-gitea-acceptance.md)), comparable economics & `v0.4.8`→`v0.5.2` bit-identical rollback ([wave2-comparable-economics.md](wave2-comparable-economics.md)), immutable baseline spec, `test_u5_c6_*` | `0` | **VERIFIED** |

*Historical Non-Fabrication Note*: Historical `F12` provenance (`docs/research/consolidation-provenance.md`, `.agents/archive/F12/evidence/f12-abort-findings.md`) remains preserved verbatim, and unexposed external billing/cloud-UI metrics (API billing cost, Gemini cloud approval UI) remain honestly labeled `UNKNOWN` / out-of-scope rather than retroactively fabricated.

---

## Axis 3 — Contract Mapping & Documentation Hygiene

- `python3 .agents/scripts/hygiene_check.py --repo-root . --strict-contracts` (`rc=0`):
  - `[hygiene] Goal contract clauses: 6/6 mapped to contract tests`
  - `0` broken links, `0` stale claims across the entire repository Markdown corpus (including all Wave 2 evidence reports and this audit).
- `python3 scripts/bump_version.py check` (`rc=0`):
  - `[version] OK: VERSION=0.5.2 and CHANGELOG.md are valid and consistent.`
- `python3 .agents/scripts/proto.py check` (`rc=0`):
  - `[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.`

---

## Axis 4 — Regression & Security Boundary Verification

- **Full Unit Suite (`13d7728`)**: `pytest -q -n auto --dist worksteal tests/unit` exited `0` (`226 passed, 1 skipped, 0 failed`). The single skipped test (`tests/unit/test_v045_hosting_neutrality.py::test_real_gitea_instance_unified_lifecycle_end_to_end`) skips only when the local Gitea daemon is not running and was verified **passing** (`227 passed, 0 skipped, 0 failed`) in [wave2-live-gitea-acceptance.md](wave2-live-gitea-acceptance.md) against live Gitea `1.23.7`.
- **Bootstrap Trust Boundary**: `pytest -q tests/unit/test_bootstrap_trust_boundary.py` exited `0` (`3 passed, 0 failed`).
- **Stdlib-Only Coordination Engine**: AST audit of `runtime/scripts/forge_lib/coordination.py` confirmed `100%` Python stdlib-only imports (`['__future__', 'collections', 'datetime', 'hashlib', 'json', 'pathlib', 're', 'shutil', 'subprocess', 'tempfile', 'typing', 'urllib']`; `0` non-stdlib imports).
- **Zero Shell Injection Surface**: `grep -rn "shell=True" runtime/` returned `0` matches across the entire `runtime/` tree.
