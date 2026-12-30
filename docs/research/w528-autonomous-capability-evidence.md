# W528 Real-Harness Autonomous Capability & Unattended Recovery Evidence (`i8stkx`)

- **Goal**: `W528` (`delivery_intent: "source_delivery"`, no version bump, `VERSION` remains `0.5.25`)
- **Mission Brief**: `https://hub.recteon.com/i8stkx`
- **Real Harness**: `codex-cli 0.180.0` (`/home/spark/.local/bin/codex`), provider `xrouter` (`https://xrouter.gsis.top/v1`, `wire_api = "responses"`, model `nx5`)
- **Frozen Real Target Repo**: `agateon/agateon.github.io` @ `4b8f0000b8b87b58738898f88c64a0bf1e539388`
- **Structured Raw Evidence**: [`docs/research/w528-baseline-ac.json`](w528-baseline-ac.json), [`docs/research/w528-experiment-summary.json`](w528-experiment-summary.json)

## 1. Three Verified Forge Fixes & Minimal Isolation Hardening

1. **`auto_metrics.py` (`manual_touches` double-counting)**: Aligned `compute_engineering_cost["execution_overhead"]["manual_touches"]` with `compute_observable_proxies["manual_interventions"]["observed_total"]`, excluding normal `plan_update` entries.
2. **`init_goal_ops.py` (`include_t999: false` conflict)**: `proto.py init-goal` now fails closed (exit `1`) when `include_t999=false` conflicts with `acceptance_mode != "none"`.
3. **`config_policy.py` & `proto.py probe-capabilities` (`UNVERIFIED` vs `--verify-harness`)**: Binary presence alone no longer claims `actually_usable: true`. Default probes report `live_verified: false` / `status: "UNVERIFIED"`, while opt-in `--verify-harness` runs a non-quota-burning CLI preflight.
4. **`forge-loop.py` Real-Harness Execution & Worker Isolation**:
   - Fixed headless `codex exec` hang by passing `stdin=subprocess.DEVNULL` to harness subprocesses.
   - Passed `-C <cwd>` to `codex exec` and set `PWD=<cwd>` so workers always execute inside the target worktree.
   - Added `build_isolated_worker_env`: strips Driver credentials (`GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`, `GITHUB_API_TOKEN`, `FORGE_DRIVER_TOKEN`, `FORGE_DRIVER_SECRET*`) while preserving model API keys, and allocates a per-slice `FORGE_ISOLATED_HOME` outside `/tmp` (copying minimal read-only CLI config so `apply_patch` and provider config work without allowing mutations to real `$HOME`).
5. **`research_evidence.py` Minimal Capability Provenance**: Added optional `capabilities` provenance entries (`name`, `source`, `version_pin`, `purpose`, `invocation_proof`, `revoked`, `offline_preset`) inside existing `research-*.json` with deterministic `capability_revoked` and `capability_missing` invalidation (zero new capability hub).

## 2. Real-Harness A / C / D Layer-1 Autonomous Comparison

Frozen independent hidden evaluator (`H1` build + feeds, `H2_H3` Atom 1.0 RFC 4287 + locale/dist URL mapping, `H4` HTML `<link rel="alternate" type="application/atom+xml">` + `SiteFooter.vue`, `H5` XML `&`/`<`/`>`/`"` escaping stress test):

| Group | Setup | Budget / Exit | Hidden Eval (Layer 1) | External Capability | State / Recovery |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A** | Native `codex-cli 0.180.0` (no Forge) | 360s (`rc=124`) | **3/4** (`H1`, `H2_H3`, `H4` PASS; `H5` FAIL `stress build rc=1`) | Discovered & installed XML library | 7 dirty uncommitted files; no resumable state |
| **C** | Frozen Forge `91315bd` + single `codex` session | 360s (`rc=124`) | **0/4** (timed out mid-`T101`) | Installed `fast-xml-parser@^5.12.2` | Goal initialized, `T000` done, active lease left on `T101` |
| **D** | Improved Forge (`W528`) + real unattended `forge-loop.py --driver-managed --harness codex` across real `SIGKILL` | Phase A `SIGKILL` (`rc=-9`) -> Phase B recovery + 420s slice (`rc=124`) | **2/4** (`H2_H3` 18 EN + 18 ZH PASS, `H4` PASS; `H1`/`H5` failed on own `verify-feeds.mjs` sort-order assertion) | Installed & invoked `fast-xml-parser@^5.12.2` in `scripts/verify-feeds.mjs` | **Real `SIGKILL` lease reclaimed automatically** (`driver-d1` -> `driver-d2`, `T000 DONE` at `7116d90`); `UNKNOWN_TIMEOUT` cleanly reconciled (`6e4d942`, `d4a9e84`) with `fail_count=0` |

### Honest Trade-Off Observed
- **Where improved Forge clearly won**: Real `SIGKILL` crash recovery (`driver-d1` killed with `-9` mid-lease -> `driver-d2` reclaimed expired lease and settled `T000` with zero human edits), clean `UNKNOWN_TIMEOUT` reconciliation without corrupting `fail_count`, stripped Driver tokens, and isolated `HOME`.
- **Where Forge still pays a real cost**: Under `nx5` model latency on a slow-build VitePress repo (~16–20s per build), reading `.agents/` protocol files + running `proto.py run-verify` / `verify-diff` leaves less wall-clock headroom inside a single 240–420s slice than bare `codex`. In Group D, `driver-d3`'s own `fast-xml-parser` verifier caught a real feed `<updated>` sort-order bug (`2026-12-29` vs `2026-08-26`) seconds before timeout.

## 3. Second-Stack Low-Cost Transfer Check (Python 3.11 + SQLite)

- Installed improved Forge with **0 lines** of stack-specific Forge changes on a fresh Python/SQLite repo (`/tmp/exp-transfer-py`).
- `forge-loop.py --driver-managed --harness codex` autonomously settled `T000 DONE` (`f313b1a`) and implemented `migrate_v2(conn)` + `check_integrity(conn)` with **4/4 unit tests passing in 0.003s** (`unittest`).
- **Honest limitation**: Fresh Codex turns on `nx5` still hit the 180s per-slice timeout before completing `T101` settlement, confirming that per-slice timeout budgets on higher-latency models should be sized >= 300–420s.

## 4. Honest PStack (`cursor/plugins`) Native Compatibility Trial

- Audited real upstream `https://github.com/cursor/plugins.git` @ `af458a9b16b38f5777f6961c27cd628910380dfa`: `187` `SKILL.md` files, `623` `plugin.json` manifests, `5` `.mdc` rules, `3` `hooks.json`, `590` `*mcp*.json` files.
- Copied `advisor/skills/advisor/SKILL.md` into `.agents/skills/` and tested with real `codex-cli 0.180.0` (`rc=0`).
- **Conclusion**: Standard `SKILL.md` markdown instructions from `cursor/plugins` are portable and readable by `codex-cli`, whereas Cursor-specific `.cursor-plugin/plugin.json` lifecycle hooks, `hooks.json`, and `.mdc` IDE rules do **not** auto-execute natively in `codex-cli`.
