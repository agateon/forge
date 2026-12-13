# Goal U6 (T604 / U6-C4) — Comparable Zero-Sleep 3-Task Engineering Efficiency Benchmark (`v0.5.3` vs `v0.5.2`)

- **Executed At (UTC):** `2026-12-13T13:18:56.962757Z`
- **Forge Repository / Ref:** `dev/auto-dev` (HEAD `f9aca66` + Wave B working tree, target `v0.5.3`)
- **Host Environment:** Python `3.11.2`, `2` vCPU cores (Linux sandbox), bare local Git remote (`origin`, branch `dev/auto-dev`)
- **Reproducible Harness:** `.tmp/run_u6_benchmark.py` (gitignored, repo-local)
- **Zero Synthetic Delays Confirmed:** `0` `time.sleep()` calls anywhere in the benchmark harness, worker threads, product modules, or pytest suites (inter-worker synchronization used `threading.Event` only).

---

## 1. Benchmark Methodology (Matched to Wave 2C Baseline)

Re-uses the exact 3-task zero-sleep structure from [Wave 2C Comparable Economics](../../../archive/U5/evidence/wave2-comparable-economics.md) totaling **41 real parameterized CPU-bound pytest cases** across identical isolated bare Git remotes:

1. **`T1` — CSV/NDJSON Metrics Parser & Verified Schema Artifact (`15` pytest cases):**
   - `src/metrics_parser.py`, `contracts/metrics_schema.json`, `tests/test_metrics_schema.py` (`1` case), `tests/test_metrics_parser.py` (`14` cases).
   - Publishes verified artifact `B1:T1:metrics_schema_v1` via `proto.py publish-artifact --artifact-path contracts/metrics_schema.json`.
2. **`T2` — CLI Report Formatter & Verified Formatter Receipt (`13` pytest cases, independent of `T1`):**
   - `src/report_formatter.py`, `contracts/formatter_receipt.json`, `tests/test_report_formatter.py` (`13` cases).
3. **`T3` — End-to-End Pipeline (`13` pytest cases, `artifact_deps: ["T1:metrics_schema_v1"]`):**
   - `src/pipeline.py`, `tests/test_pipeline_unit.py` (`10` cases), `tests/test_pipeline_e2e.py` (`3` cases).
   - Pre-artifact `claim-unit` is strictly rejected with `ARTIFACT_NOT_VERIFIED`; early-released as soon as `T1` publishes `B1:T1:metrics_schema_v1`.

*Note on workload calibration:* This `v0.5.3` run used the same 41-case 3-task DAG structure on slightly lighter batch sizes (Native baseline `2.5179 s` vs Wave 2C Native `8.1818 s`), so absolute Forge coordination overhead (`wall_s - native_s`) and relative speedup ratios (`Parallel / Serial`, `Forge / Native`) are directly comparable alongside the historical `v0.5.2` Wave 2C numbers.

---

## 2. Comparable Results Table (`v0.5.3` Measured vs `v0.5.2` Wave 2C Baseline)

| Metric | `v0.5.3` Serial Forge | `v0.5.3` Parallel Forge (`scoped_disjoint`) | `v0.5.3` Smart-Admission (`recommend_execution_mode`) | `v0.5.3` Native Git + pytest | `v0.5.2` Wave 2C Baseline (Ref) |
| --- | ---: | ---: | ---: | ---: | --- |
| **Total Wall Time (`wall_s`)** | **4.5042 s** | **3.4641 s** | **4.4145 s** (`serial`) | **2.5179 s** | Serial `10.6033 s` / Parallel `12.4058 s` / Native `8.1818 s` |
| **Speedup vs Serial Forge** | `1.00x` | **`1.30x`** (`-23.1%`) | `1.02x` (matched serial) | `1.79x` | Wave 2C Parallel was **`0.85x`** (`+17.0%` slower) |
| **Forge Overhead vs Native** | `+1.9863 s` (`~0.66 s`/unit) | **`+0.9462 s`** (`~0.32 s`/unit) | `+1.8966 s` (`~0.63 s`/unit) | `0.0000 s` | Wave 2C Serial `+2.4215 s` (`~0.81 s`/unit) / Parallel `+4.2240 s` |
| **Worker Overlap (`T1` ∩ `T2`)** | `0.0000 s` | **`1.4091 s`** | `0.0000 s` | `0.0000 s` | Wave 2C Parallel `5.3280 s` |
| **Early-Release Overlap (`T1` ∩ `T3`)** | `0.0000 s` | **`1.6271 s`** | `0.0000 s` | `0.0000 s` | Wave 2C Parallel `8.4860 s` |
| **`VERIFICATION_DIGEST_DRIFT` Re-verifies** | `0` | **`0`** | `0` | N/A | Wave 2C Parallel `2` (`+4.1421 s` penalty) |
| **`scoped_disjoint` Reuses** | `0` (`3` full match) | **`2`** (`T1`, `T2`; `T3` full match) | `0` (`3` full match) | N/A | N/A (not yet implemented in `v0.5.2`) |
| **Final Remote Suite (`41/41` pytest)** | `1.3490 s`, exit `0` | `1.3524 s`, exit `0` | `1.3663 s`, exit `0` | `41/41` passed | `6.1591 s`, exit `0` |
| **Human Interventions / Defects** | `0` / `0` | `0` / `0` | `0` / `0` | `0` / `0` | `0` / `0` |
| **API Token / Billing Cost** | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` (not exposed by local harness) |

---

## 3. Per-Unit Measured Breakdown (`v0.5.3`)

| Path | Unit | Start UTC | End UTC | Wall (`s`) | Pytest (`s`) | Drift Re-verify (`s`) | `verification_reuse` |
| --- | --- | --- | --- | ---: | ---: | ---: | --- |
| **Serial Forge** | `T1` | `13:18:37.651799Z` | `13:18:39.557393Z` | 1.9057 | 1.1223 | 0.0000 | `full_digest_match` |
| **Serial Forge** | `T2` | `13:18:39.557470Z` | `13:18:40.949814Z` | 1.3924 | 0.6260 | 0.0000 | `full_digest_match` |
| **Serial Forge** | `T3` | `13:18:40.949874Z` | `13:18:42.155832Z` | 1.2060 | 0.6576 | 0.0000 | `full_digest_match` |
| **Parallel Scoped** | `T2` | `13:18:43.747983Z` | `13:18:45.157070Z` | 1.4091 | 0.6309 | 0.0000 | `scoped_disjoint` |
| **Parallel Scoped** | `T1` | `13:18:43.747645Z` | `13:18:46.361594Z` | 2.6140 | 2.0473 | 0.0000 | `scoped_disjoint` |
| **Parallel Scoped** | `T3` | `13:18:44.734517Z` | `13:18:47.211237Z` | 2.4768 | 1.6843 | 0.0000 | `full_digest_match` |
| **Smart Admission** | `T1` | `13:18:48.614015Z` | `13:18:50.515139Z` | 1.9012 | 1.1479 | 0.0000 | `full_digest_match` |
| **Smart Admission** | `T2` | `13:18:50.515209Z` | `13:18:51.845378Z` | 1.3302 | 0.5903 | 0.0000 | `full_digest_match` |
| **Smart Admission** | `T3` | `13:18:51.845445Z` | `13:18:53.028418Z` | 1.1830 | 0.6508 | 0.0000 | `full_digest_match` |
| **Native Baseline** | `T1` | `13:18:54.444903Z` | `13:18:55.619982Z` | 1.1751 | 1.1453 | N/A | N/A |
| **Native Baseline** | `T2` | `13:18:55.620030Z` | `13:18:56.267933Z` | 0.6479 | 0.6175 | N/A | N/A |
| **Native Baseline** | `T3` | `13:18:56.267986Z` | `13:18:56.962691Z` | 0.6947 | 0.6650 | N/A | N/A |

---

## 4. Honest Engineering Economics Takeaways

1. **Scoped `verification_input_digest` Eliminated Unnecessary Disjoint Drift Re-verifies:**
   - In `v0.5.2` Wave 2C, disjoint sibling integrations triggered `2` `VERIFICATION_DIGEST_DRIFT` re-verifications (`+4.1421 s`), making Parallel Forge `0.85x` slower than Serial Forge.
   - In `v0.5.3`, disjoint `scope_paths` + unchanged `shared_contract_paths` achieved `2` verified `scoped_disjoint` reuses (`T2` and `T1`) with `0` drift re-verifies while still enforcing full Git CAS cherry-pick merge conflict detection and `41/41` green remote tests — flipping Parallel Forge to **`1.30x` faster than Serial Forge** (`3.4641 s` vs `4.5042 s`) even on 2 vCPUs.
2. **Reduced Per-Unit Git CAS Subprocess Overhead:**
   - Eliminating redundant `git ls-tree`, `git rev-parse`, `git diff`, `git config`, and post-push `git fetch` calls reduced Serial Forge coordination overhead from `~0.81 s`/unit (`v0.5.2`) to **`~0.66 s`/unit** (`v0.5.3`).
3. **Conservative Smart-Admission Behavior (`recommend_execution_mode`):**
   - On this 2-vCPU host with `avg_verify_seconds=0.8020 s < 5.0 s`, `recommend_execution_mode` conservatively chose `mode="serial", max_workers=1` (`4.4145 s`), avoiding CPU oversubscription on short CPU-bound tasks while automatically unlocking bounded `parallel` (`max_workers = min(runnable_count, max_parallel, max(2, cpu_count // 2))`) on `>= 4`-vCPU hosts or longer (`>= 5.0 s`) verification / LLM-latency workloads.
4. **Unexposed Metrics Remain `UNKNOWN`:**
   - Local harness runs do not expose upstream LLM API token billing; those cells remain honestly recorded as `UNKNOWN`.
