# Wave 2C — Real Comparable Engineering Economics & Concurrency Acceptance Evidence (`U5-C3`, `U5-C6`)

- **Executed At (UTC):** `2026-12-13T06:42:56Z`
- **Forge Repository / Ref:** `dev/auto-dev` @ `3b1fe1b82cdd514217845e1f865747b8fb21a3b1` (`v0.5.2`)
- **Host Environment:** Python `3.11.2`, `2` vCPU cores (Linux sandbox), bare local Git remote (`origin`, branch `dev/auto-dev`)
- **Zero Synthetic Delays Confirmed:** `0` `time.sleep()` calls anywhere in the benchmark harness, worker threads, product modules, or pytest suites (`grep -n "sleep("` returned zero matches; inter-worker synchronization used `threading.Event` only).

---

## 1. Benchmark Design & Workload

An isolated harness (`.tmp/u5_economics_bench`, cleaned up after capture) initialized identical bare Git remotes and Python project repositories across all three paths, executing three real engineering work units totaling **41 parameterized CPU-bound pytest cases**:

1. **`T1` — CSV/JSON Metrics Parser & Verified Schema Artifact (`15` pytest cases):**
   - Implements `src/metrics_parser.py` (CSV/NDJSON streaming ingestion, schema validation, deduplication, p50/p95/p99 percentiles, z-score anomaly detection, SHA-256 record fingerprinting) and `contracts/metrics_schema.json`.
   - Runs `tests/test_metrics_schema.py` (`1` case), publishes verified artifact `B1:T1:metrics_schema_v1` via `proto.py publish-artifact --artifact-path contracts/metrics_schema.json`, then runs `tests/test_metrics_parser.py` (`14` cases: 8×22,000-row CSV batches + 6×18,000-row NDJSON batches).
2. **`T2` — CLI Report Formatter & Verified Formatter Receipt (`13` pytest cases, independent of `T1`):**
   - Implements `src/report_formatter.py` (aligned Markdown tables, RFC-4180 CSV, canonical JSON, sparkline quantization, deterministic receipt hashing) and `contracts/formatter_receipt.json`.
   - Runs `tests/test_report_formatter.py` (`13` cases: 10×6,500-row multi-format determinism batches + 3 sparkline tests) and publishes verified artifact `B1:T2:formatter_receipt_v1` via `proto.py publish-artifact --artifact-path contracts/formatter_receipt.json`.
3. **`T3` — End-to-End Pipeline (`13` pytest cases, `artifact_deps: ["T1:metrics_schema_v1"]`):**
   - Implements `src/pipeline.py` integrating `T1`'s schema/parser and `T2`'s formatter.
   - Runs `tests/test_pipeline_unit.py` (`10` cases: 10×22,000-record schema validation & bucket aggregation batches) as soon as `T1`'s schema artifact is verified (early-released in Path B), then runs `tests/test_pipeline_e2e.py` (`3` cases: 2,500 / 5,000 / 7,500-row end-to-end CSV+NDJSON -> parser -> pipeline -> formatter runs).

---

## 2. Comparable Engineering Economics Table

| Metric | Path A — Serial Forge (`max_concurrency=1`) | Path B — Parallel Forge (`max_concurrency=3` + `artifact_deps`) | Path C — Native Git + pytest Baseline |
| --- | --- | --- | --- |
| **Start UTC** | `2026-12-13T06:42:56.416025Z` | `2026-12-13T06:43:07.368791Z` | `2026-12-13T06:43:26.003655Z` |
| **End UTC** | `2026-12-13T06:43:07.019313Z` | `2026-12-13T06:43:19.774638Z` | `2026-12-13T06:43:34.185446Z` |
| **Total Wall Time (`wall_s`)** | **10.6033 s** | **12.4058 s** | **8.1818 s** |
| **Critical Path (`critical_path_s`)** | 10.6033 s (`T1 -> T2 -> T3`) | 12.4058 s (`T1`/`T2` overlap + `T3` e2e + drift re-verify) | 8.1818 s (`T1 -> T2 -> T3`) |
| **Speedup vs Path A (Serial Forge)** | `1.00x` | `0.85x` (slower on 2 vCPUs; see §3) | `1.30x` (baseline without Forge) |
| **Speedup vs Path C (Native Baseline)** | `0.77x` (`+2.4215 s` / `+29.6%` Forge overhead) | `0.66x` (`+4.2240 s` / `+51.6%` vs Native) | `1.00x` |
| **Worker Overlap (`T1` ∩ `T2`)** | `0.0000 s` (serial; `CONCURRENCY_LIMIT_REACHED` verified) | **`5.3280 s`** (`06:43:07.370228Z` → `06:43:12.698275Z`) | `0.0000 s` |
| **Early-Release Overlap (`T1` ∩ `T3`)** | `0.0000 s` | **`8.4860 s`** (`T3` claimed at `+1.0636 s`, `8.49 s` before `T1` finished) | `0.0000 s` |
| **All-3-Workers Simultaneous Overlap** | `0.0000 s` | **`4.2640 s`** (`T1`, `T2`, `T3` active concurrently) | `0.0000 s` |
| **Remote CAS Pushes / Retries** | `8` pushes / `0` retries | `8` pushes / `0` retries (`+2` seal/re-claim cycles on drift) | `3` native pushes / `0` retries |
| **`VERIFICATION_DIGEST_DRIFT` Re-verifies** | `0` (`verification_reused=True` on all 3) | `2` (`T1`: `+3.0352 s`, `T3`: `+1.1069 s`; `T2` reused first) | N/A (no CAS digest gate) |
| **Human Interventions** | `0` | `0` | `0` |
| **Quality / Defect Attribution** | `41/41` pytest passed, `0` defects | `41/41` pytest passed, `0` defects (final remote full-suite: `6.1591 s`, exit `0`) | `41/41` pytest passed, `0` defects |
| **API Token / Billing Cost** | `UNKNOWN` (not exposed by local harness) | `UNKNOWN` (not exposed by local harness) | `UNKNOWN` (not exposed by local harness) |

### Per-Unit Measured Breakdown

| Path | Unit | Start UTC | End UTC | Wall (`s`) | Primary pytest (`s`) | Drift Re-verify (`s`) | `verification_reused` |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
| **Path A** | `T1` | `06:42:56.416071Z` | `06:43:00.972956Z` | 4.5569 | 3.5525 | 0.0000 | `True` |
| **Path A** | `T2` | `06:43:00.973027Z` | `06:43:04.828496Z` | 3.8555 | 3.0157 | 0.0000 | `True` |
| **Path A** | `T3` | `06:43:04.828555Z` | `06:43:07.019256Z` | 2.1907 | 1.6347 | 0.0000 | `True` |
| **Path B** | `T2` | `06:43:07.370228Z` | `06:43:12.698275Z` | 5.3280 | 4.4920 | 0.0000 | `True` (integrated 1st) |
| **Path B** | `T1` | `06:43:07.369097Z` | `06:43:16.920235Z` | 9.5511 | 4.9720 | 3.0352 | `True` (after drift rebase) |
| **Path B** | `T3` | `06:43:08.434243Z` | `06:43:19.774451Z` | 11.3402 | 2.5946 | 1.1069 | `True` (after drift rebase) |
| **Path C** | `T1` | `06:43:26.003688Z` | `06:43:29.553937Z` | 3.5503 | 3.5172 | 0.0000 | N/A |
| **Path C** | `T2` | `06:43:29.554014Z` | `06:43:32.541995Z` | 2.9880 | 2.9566 | 0.0000 | N/A |
| **Path C** | `T3` | `06:43:32.542056Z` | `06:43:34.185378Z` | 1.6434 | 1.6080 | 0.0000 | N/A |

---

## 3. Honest Engineering Economics Interpretation

1. **Real Concurrency & `artifact_deps` Early Release Proven (`U5-C3`):**
   - Pre-artifact `claim-unit --task-id T3 --remote origin --branch dev/auto-dev` was strictly rejected with `ARTIFACT_NOT_VERIFIED`.
   - `T1` published `B1:T1:metrics_schema_v1` at `06:43:08.432368Z` (`+1.0636 s`), and `T3` successfully claimed and began work at `06:43:08.434243Z` — **8.49 seconds before `T1` completed** (`06:43:16.920235Z`).
   - Real wall-clock overlap was `5.3280 s` (`T1` ∩ `T2`) and `4.2640 s` across all 3 workers simultaneously, with `0` human interventions and `41/41` tests passing on final remote `HEAD`.
2. **Honest Forge Coordination Overhead (Path A vs Path C):**
   - Serial Forge (`10.6033 s`) added **`+2.4215 s` (`+29.6%`, ~`0.81 s`/unit)** over bare native Git + pytest (`8.1818 s`) for real `claim-unit --remote`, `publish-artifact --artifact-path`, and `integrate-unit --worktree --remote` Git CAS transactions.
3. **Why Path B (`12.4058 s`) Was Slower Than Path A (`10.6033 s`) on This 2-vCPU Pure-CPU Workload:**
   - **2-vCPU CPU Saturation:** Running 3 CPU-bound Python pytest processes simultaneously on a 2-core container slowed individual unit pytest times by ~1.4×–1.5× (`T2`: `3.02 s` → `4.49 s`; `T1`: `3.55 s` → `4.97 s`; `T3`: `1.63 s` → `2.59 s`).
   - **Strict `VERIFICATION_DIGEST_DRIFT` Safety Re-verification:** Because `T2` integrated `src/report_formatter.py` first (`verification_reused=True`), Forge's `integrate-unit` honestly rejected `T1` and `T3` with `VERIFICATION_DIGEST_DRIFT`, requiring rebase + fresh pytest re-verification (`+3.0352 s` on `T1` and `+1.1069 s` on `T3`, totaling **`+4.1421 s`** of safety re-verification).
   - **Takeaway:** Forge v0.5's parallel execution provides real concurrent overlap and early release, and its speedup is positive when per-unit wall time is dominated by I/O or LLM latency (or when runner cores `>= max_concurrency` and drift re-verify is amortized over longer tasks); for short (<5 s) pure-CPU tasks on 2 cores, Forge's CAS coordination + drift re-verification safety overhead exceeds local CPU concurrency gains.

---

## 4. `v0.4.8` → `v0.5.2` Upgrade & Clean Rollback Receipt (`U5-C6`)

Executed on an isolated Git repository initialized with a valid `v0.4.8` legacy layout (`.agents/current/{GOAL.md,TASKS.yaml,ACCEPTANCE.json,PROGRESS.jsonl,HANDOFF.md,evidence/verify-T001.json}`, `.agents/lock.json` with `schema_version=2`, `status="unlocked"`, `fencing_token=11`), checked against real `v0.4.8` tag (`cd4db6e35e29f2860e879e08640e60068a304a90`) and migrated with `v0.5.2` (`3b1fe1b82cdd514217845e1f865747b8fb21a3b1`):

| Verification Step | Command / Action | Exit Code | Measured Result |
| --- | --- | ---: | --- |
| 1. Pre-upgrade `v0.4.8` check | `v0.4.8 proto.py check` (commit `e26ff30`) | `0` | `[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.` |
| 2. First `migrate-v05` run | `v0.5.2 proto.py migrate-v05 --json` | `0` | `status="migrated"`, `goal_id="U9"`, `fencing_token=11`, `dual_state_detected=false` |
| 3. Idempotent 2nd run | `v0.5.2 proto.py migrate-v05 --json` | `0` | `status="already_migrated"`, `migrated=false` |
| 4. Zero dual-state & digest check | Verify `.agents/current` & `lock.json` removed, `.agents/coordination.json` & `.agents/goals/U9/` present | `0` | `zero_dual_state=true`, `all_6_artifacts_sha256_preserved=true` (commit `1da0651`) |
| 5. Post-migration `proto.py check` | `v0.5.2 proto.py check` | `0` | `[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.` |
| 6. Post-migration strict hygiene | `v0.5.2 hygiene_check.py --strict-contracts` | `0` | `[hygiene] Goal contract clauses: 1/1 mapped to contract tests` / `[hygiene] OK (3 Markdown files checked, 0 broken links, 0 stale claims).` |
| 7. Clean rollback to `v0.4.8` | `git revert --no-edit HEAD` (commit `969a494`) | `0` | `rollback_clean_and_bit_identical=true` (`.agents/coordination.json` & `.agents/goals/` removed; `.agents/lock.json` & all 6 `.agents/current/` files bit-identical to pre-upgrade SHA-256) |
| 8. Post-rollback `v0.4.8` check | `v0.4.8 proto.py check` | `0` | `[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.` |
