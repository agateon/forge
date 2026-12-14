# Forge v0.5.3 (`Goal U6M1`) Real-Host Practice & 4-Tier Evidence Audit Report

- **Date**: 2026-12-14
- **Forge Version**: `0.5.3` (baseline HEAD `a1f9db6`, immutable architecture spec `docs/research/v0.5-unified-product-architecture.md` 0-line diff from `354ec94`)
- **Upstream Isolation**: **0 upstream pushes** (`upstream_pushes = 0`). All real-host practice executed strictly against isolated local clones and local bare repos under `.tmp/`:
  - `.tmp/u6m1_agateon` → `.tmp/u6m1_bare_agateon.git` (branch `dev/forge`, initial HEAD `d2983eb23cdba313360b4f80fa9912d03d575ed9`)
  - `.tmp/u6m1_recteon` → `.tmp/u6m1_bare_recteon.git` (branch `dev/auto-forge`, initial HEAD `cf79bbbaf3979e345ddede3b915481a9ef157738`)
- **API / Model Billing Cost**: `UNKNOWN` (not exposed by sandbox / harness runtime; not estimated or fabricated).

---

## 1. 四层证据分类总览（4-Tier Evidence Classification）

| Evidence Tier | Scope | Observed Status | Honest Boundary |
| :--- | :--- | :--- | :--- |
| **Tier 1: 机制验证（Mechanism / Unit Verification）** | `U6M1-C1` (bounded parallel worktree batch + DAG `artifact_deps` + serial degradation), `U6M1-C2` (stdlib AST & JS/ESM cross-module static import + shared fixture `VERIFICATION_DIGEST_DRIFT` hard-block vs disjoint reuse), `U6M1-C3` (legacy path convergence + self-hosted sync) | **VERIFIED** (`tests/unit/test_v053_maintenance_closure.py`, full `tests/unit`, `proto.py check`, `hygiene_check.py --strict-contracts` 3/3 U6M1 clauses, `bump_version.py check`) | Deterministic local unit/integration verification in temporary Git repos; does not substitute for live multi-agent production traffic. |
| **Tier 2: 真实 Harness 运行（Real Harness Execution）** | Isolated clones of `agateon/agateon` and `randomgitsrc/recteon` upgraded offline via `templates/install.sh`, unfamiliar-Agent `proto.py status --json`, Agateon native verification suite (`node --test`, 45/45 tests) executed both directly (Native Harness) and under `forge-loop.sh --serial` + `proto.py run-verify`, plus `dispatch` ↔ `forge-loop.sh` ↔ `STOP_REVOKED` mode switching | **VERIFIED ON ISOLATED CLONES** (Agateon: 0 host source files touched, 45/45 native tests pass in `0.265s`, Forge slice completes with `rc=0` in `2.255s` and `verify-T101.json` `exit_code=0`; Recteon: 0 host source files touched, `migrate-v05` idempotent `already_migrated`, `compileall` `rc=0` in `0.117s`) | Recteon's `pytest backend/tests` exited `rc=4` (`0.505s`) due to missing sandbox Python dependency `sqlmodel` (`ModuleNotFoundError: No module named 'sqlmodel'` in `backend/tests/conftest.py:9`); recorded honestly without mocking or bypassing. |
| **Tier 3: 独立智能评审（Independent Intelligent Review）** | Independent U6M1 Reviewer code/contract/diff audit and sign-off on uncommitted working tree | **VERIFIED (APPROVED AFTER REMEDIATION)** | Round 1 independent adversarial review identified 2 blocking edge cases in `coordination.py` (non-UTF8 Git blob decoding & Python `SyntaxError`/`ValueError` fallback) plus missing edge-case tests; all remediated and re-audited to `VERDICT: APPROVE`. |
| **Tier 4: 完整产品使用验收（Full Real-Project Adoption Acceptance）** | Live multi-cycle autonomous development on upstream `agateon/agateon` and `randomgitsrc/recteon` with real LLM workers, PR merges, and full CI | **NOT CLAIMED IN THIS SANDBOX RUN** | Isolated local clone practice proves non-destructive upgrade, protocol self-discovery, real native test execution under Forge, and clean `STOP_REVOKED` governance, but **does not** prove multi-week live upstream adoption, multi-PR conflict rates, or real LLM API token/cost economics (`UNKNOWN`). |

---

## 2. 真实宿主实践与原生 Harness 诚实对照（Agateon & Recteon）

### 2.1 `agateon/agateon`（隔离克隆 `.tmp/u6m1_agateon`）

| Step / Comparison Dimension | Native Harness (Direct) | Forge v0.5.3 Runtime (`U6M1`) | Observed Evidence / Notes |
| :--- | :--- | :--- | :--- |
| **Non-destructive Upgrade** | N/A | `templates/install.sh . --offline --source-dir <forge>` → `rc=0` | `host_source_files_touched_on_upgrade = []` (0 host source files modified). |
| **Unfamiliar-Agent Self-Discovery** | Manual README/script inspection | `proto.py status --json` → `rc=0` | Immediately surfaced `next_action = STOP_REVOKED` honoring host `explicit_stop: true`. |
| **Native Contract Check** | `python3 docs/design-0.18/contracts/check_contracts.py` → `rc=0` (`0.025s`) | Same command callable via `verify_cmd` | Deterministic baseline check passes in sandbox. |
| **Real Native Verification Suite** | `node --test --test-concurrency=1 --test-timeout=60000 docs/design-0.18/verification/{test,trust.test,adapters.test}.mjs` → `rc=0` (`0.265s`, **45/45 pass, 0 fail**, `duration_ms 235.43`) | `proto.py dispatch` (`active_goal_id=U6M1P1`, `advisory_only=true`) + `forge-loop.sh --serial --max-rounds 1` invoking `proto.py run-verify --task-id T101` → `rc=0` (`2.255s` total including lock/verify/unlock/CAS push) | Created auditable receipt `.agents/goals/U6M1P1/evidence/verify-T101.json` (`exit_code=0`). Logged both scheduling advice (`recommended_mode=serial recommended_workers=1`) and actual execution (`actual_execution_mode=serial spawned_workers=1 fallback_reason=forced_serial`). Overhead vs. raw `node --test`: ~`1.99s` for Git lease/CAS/receipt/progress verification. |
| **Governance Mode Switch (`STOP_REVOKED`)** | Manual stop only | Re-enabled `project_policy.explicit_stop: true` → `forge-loop.sh --serial` → `rc=0`, `STOP_REVOKED` detected | Halts cleanly without spawning workers or modifying host files. |
| **API / Token Cost** | `UNKNOWN` | `UNKNOWN` | Not exposed by runtime; no synthetic dollar figures reported. |

### 2.2 `randomgitsrc/recteon`（隔离克隆 `.tmp/u6m1_recteon`）

| Check | Command | Exit Code / Duration | Observed Result |
| :--- | :--- | :--- | :--- |
| **Non-destructive Upgrade** | `sh templates/install.sh . --offline --source-dir <forge>` | `rc=0` | `host_source_files_touched_on_upgrade = []` (0 host source files touched). |
| **Unified State Migration** | `python3 .agents/scripts/proto.py migrate-v05 --json` | `rc=0` | `status = "already_migrated"`, `dual_state_detected = false`. |
| **Unfamiliar-Agent Self-Discovery** | `python3 .agents/scripts/proto.py status --json` | `rc=0` | `next_action = STOP_REVOKED` (clean single-command state discovery). |
| **Native Python Syntax Check** | `python3 -m compileall -q backend/recteon` | `rc=0` (`0.117s`) | All Recteon backend Python modules compile cleanly. |
| **Native Backend Pytest** | `python3 -m pytest -q backend/tests` | `rc=4` (`0.505s`) | Sandbox lacks third-party host package `sqlmodel` (`backend/tests/conftest.py:9: ModuleNotFoundError: No module named 'sqlmodel'`). Full Recteon pytest execution requires Recteon's virtualenv/Poetry/uv environment outside this stdlib sandbox. |

---

## 3. U6M1 Closure Summary (`T701` / `T702` / `T703`)

- **`T701` (`U6M1-C1`)**: `proto.py` (`build_dispatch_plan`) marks `execution_recommendation.advisory_only = True`, exposes `active_goal_id`, and computes bounded pairwise-disjoint `parallel_candidates` across all `ACTIVE` goals respecting both `depends_on` and `artifact_deps`. `forge-loop.sh` adds `--max-workers`, `--parallel`, and `--serial`, logs both recommendation and actual execution (`actual_execution_mode`, `spawned_workers`, `fallback_reason`), executes real concurrent isolated `git worktree` batches with `claim-unit` / `integrate-unit` / trap cleanup, and degrades cleanly to serial execution when constrained or overlapping.
- **`T702` (`U6M1-C2`)**: `forge_lib/coordination.py` adds 100% stdlib `extract_static_import_dependencies` (transitive Python `ast` absolute/relative imports, transitive JS/MJS/CJS/TS/TSX relative imports/requires, plus ancestor/same-directory `__init__.py`, `conftest.py`, `package.json`). `integrate_work_unit` hard-blocks with `VERIFICATION_DIGEST_DRIFT` (`reason: "CROSS_MODULE_DEPENDENCY_DRIFT"`, `verification_reused: False`, `requires_reverify: True`) whenever drift files intersect static semantic dependencies even if `write_scope`s are disjoint, while preserving `scoped_disjoint` reuse for truly independent modules.
- **`T703` (`U6M1-C3`)**: Converged legacy `.agents/lock.json` and `.agents/current/` primary directives in `runtime/TEMPLATES.md` and `runtime/RELEASE-ACCEPTANCE.md`, synced updated `runtime/` files into self-hosted `.agents/`, added contract & adversarial tests in `tests/unit/test_v053_maintenance_closure.py`, and recorded this 4-tier evidence report.
