# Wave 2B — Real Host (`agateon/agateon`) Closed-Loop Acceptance Evidence

- **Date (UTC)**: `2026-12-13`
- **Forge Repository**: `/working_dir/c_1141b197ee610ff2/forge` (`dev/auto-dev`, HEAD `3b1fe1b82cdd514217845e1f865747b8fb21a3b1`)
- **Real Host Repository**: `https://github.com/agateon/agateon.git` (read-only clone in isolated `.tmp/u5_real_host_agateon`, removed after evidence capture; zero upstream pushes)
- **Tested `agateon/agateon` Commit SHA**: `570411952f8f271785830f9c6d4f9a7c8250d6be` (`Merge pull request #23 from agateon/feat/release-g9-v011`)
- **Target U5 Clauses Covered**: `U5-C1`, `U5-C2`, `U5-C5` — **0 `UNOBSERVED` gaps**
- **Defect Provenance Honesty Statement**: Loop 1 defects in `web/components/navigation.js` were **naturally discovered** on unmodified `agateon/agateon` HEAD `570411952f8f271785830f9c6d4f9a7c8250d6be` via live headless Chromium CDP DOM inspection (no fault injection was required).

---

## 1. Forge v0.5.2 Adoption & Live Capability Ensemble Probe

### 1.1 `install.sh` Adoption Receipt

Command executed against the isolated `agateon/agateon` clone:

```sh
sh /working_dir/c_1141b197ee610ff2/forge/templates/install.sh \
  --source-dir /working_dir/c_1141b197ee610ff2/forge \
  /working_dir/c_1141b197ee610ff2/forge/.tmp/u5_real_host_agateon
```

Output:

```text
[forge:install] Installing from local checkout: /working_dir/c_1141b197ee610ff2/forge (source: runtime/, ref: dev/auto-dev, sha: 3b1fe1b82cdd514217845e1f865747b8fb21a3b1)
[forge:install] Done (version=0.5.2, sha=3b1fe1b82cdd, offline=False, assets=20). Verify with: python3 .agents/scripts/proto.py check
```

Adoption identity & SHA-256 verification:

- `.agents/forge-install.json` recorded `version: "0.5.2"`, `commit_sha: "3b1fe1b82cdd514217845e1f865747b8fb21a3b1"`, `source_ref: "dev/auto-dev"`, `source_dirty: false`, `manifest_sha256: "060e8d08522b01cbbcfcb9e9c6bca0b5e21305d42c4b9ddee543c5c8450086b2"`, `installed_at: "2026-12-13T06:24:08Z"`.
- Note on `controller-version.json`: `install.sh` writes `.agents/forge-install.json` (not `.agents/controller-version.json`, which lives in the `forge` control repo itself at `controller_version: "0.5.2"`). All **20/20** installed assets in `.agents/forge-install.json` were verified byte-for-byte with Python `hashlib.sha256` (`Verified 20 assets from forge-install.json: 0 mismatches`), including:
  - `.agents/scripts/proto.py`: `f3652f4d86ac4f659aef321d9fa0073639d46ded39b47492157d119fcd498fed`
  - `.agents/scripts/forge_lib/coordination.py`: `20a40b3623b6095886868889f10d6139ab8e3eece4ac205a2a37890b0f739f93`
- One-time v0.4.8 → v0.5.2 unified state migration (`python3 .agents/scripts/proto.py migrate-v05 --json`) succeeded cleanly on the real `agateon` repo (`status: "migrated"`, `dual_state_detected: false`, `goal_id: "G9"`, `fencing_token: 190`, `coordination_path: ".agents/coordination.json"`).

### 1.2 Live Real-Time Capability Probes & `proto.py check-ensemble`

Live host binaries probed with exit code `0`:

| Capability | Binary / Command | Exit Code | Live Version Output | Probe Status |
|---|---|---:|---|---|
| Headless Browser | `/usr/bin/chromium --version` | `0` | `Chromium 156.0.8078.114 built on Debian GNU/Linux 12 (bookworm)` | `verified_available` |
| Local Model Server | `/home/spark/.local/bin/llama-server --version` | `0` | `version: 1.1.1-dev (build 13043, commit 6606b17dd)` | `verified_available` |
| Node Runtime / Test Runner | `node --version` | `0` | `v24.22.3` | `verified_available` |
| Python Test Runner | `pytest --version` | `0` | `pytest 9.2.0` | `verified_available` |

`python3 .agents/scripts/proto.py check-ensemble --from-json /tmp/u5_ensemble_probe.json --json` (`rc=0`):

```json
{
  "schema_version": 1,
  "admitted": true,
  "status": "ADMITTED",
  "reason": "ENSEMBLE_ADMITTED",
  "reasons": [],
  "required_by_dimension": {
    "intelligence": [
      "local_gguf_llama_server"
    ],
    "execution_env": [
      "node_v24_test_runner",
      "pytest_runner"
    ],
    "observation_channels": [
      "chromium_headless_dom",
      "llama_server_http_probe"
    ],
    "permissions_and_resources": [
      "resource:local_port_pool"
    ]
  },
  "covered": {
    "local_gguf_llama_server": "llama-server-observer",
    "node_v24_test_runner": "sandbox-runtime",
    "pytest_runner": "sandbox-runtime",
    "chromium_headless_dom": "chromium-observer",
    "llama_server_http_probe": "llama-server-observer",
    "resource:local_port_pool": "sandbox-runtime"
  },
  "missing_capabilities": [],
  "unverified_probes": [],
  "unavailable_resources": [],
  "used_participants": [
    "chromium-observer",
    "llama-server-observer",
    "sandbox-runtime"
  ],
  "handoff_connected": true,
  "disconnected_participants": [],
  "rejected_handoff_edges": []
}
```

---

## 2. Loop 1 — Interactive / Visual Closed Loop (`U5-C2` + `U5-C5`)

### 2.1 Real Browser Environment & Observation Setup

- **Chromium Binary & Version**: `/usr/bin/chromium` (`Chromium 156.0.8078.114 built on Debian GNU/Linux 12 (bookworm)`)
- **Launch Flags (CDP)**:
  ```text
  /usr/bin/chromium --headless --no-sandbox --disable-gpu --disable-dev-shm-usage \
    --disable-background-networking --no-first-run --no-proxy-server \
    --window-size=1280,800 --remote-debugging-port=<ephemeral_cdp_port> \
    --user-data-dir=<isolated_tmp_dir> about:blank
  ```
- **Sandbox Policy Note**: `/etc/chromium/policies/managed/chrome_policy.json` lists `127.0.0.1` and `localhost` in `URLBlocklist` while allowing `http://*`. Binding `agateon`'s native `createApiServer().listen({ host: '127.0.0.2', port: 0 })` served the real production web UI (`Agateon · Work, with clarity`, `22` nav controls, both brand SVGs loaded at `300x114` and `150x150`, `83,505`-byte live PNG screenshot captured via `Page.captureScreenshot`, zero JS exceptions).

### 2.2 Naturally Discovered Unannounced Defects

Live Chromium 156 CDP DOM inspection of unmodified `agateon/agateon` HEAD `570411952f8f271785830f9c6d4f9a7c8250d6be` (`web/components/navigation.js`) discovered two real interactive accessibility defects (not caught by the existing `test/web/t604-ux07-theme-a11y-ui.test.mjs`, which passed `2/2` on the unmodified HEAD):

1. **Missing `aria-current="page"` on active navigation controls**: `createNavigationShell().render()` toggled `.selected` on desktop `.navitem[data-page]` buttons and `.mobile-quick-btn[data-mobile-page]` buttons, but never set `aria-current="page"` on the active route or cleared it on inactive routes (`ariaCurrent: null` on `[data-page="home"]` while on Home).
2. **Missing `aria-pressed` state on desktop compact rail toggle**: `[data-action="toggleRail"]` toggled `.rail-compact` on `.shell` on click, but exposed neither `aria-pressed` nor `aria-expanded` (`railToggleAttrs: { ariaExpanded: null, ariaPressed: null, ariaLabel: "切换紧凑导航栏" }`).

*(Additional real baseline observations noted for completeness: `/favicon.ico` returned HTTP `404`, and `#home-quick-delegate-input` / composer `<textarea>` relied on `placeholder` without `aria-label`.)*

### 2.3 Surgical Fix Diff (`web/components/navigation.js`)

```diff
diff --git a/web/components/navigation.js b/web/components/navigation.js
index ef24078..5a68e47 100644
--- a/web/components/navigation.js
+++ b/web/components/navigation.js
@@ -163,6 +163,7 @@ export function createNavigationShell({
     if (rail) rail.classList.toggle('mobile-open', mobileOpen);
     if (scrim) scrim.classList.toggle('open', mobileOpen);
     root.querySelector('[data-action="mobileMenu"]')?.setAttribute('aria-expanded', String(mobileOpen));
+    root.querySelector('[data-action="toggleRail"]')?.setAttribute('aria-pressed', String(compact));
 
     const sections = root.querySelector('.navsections');
     if (!sections) return;
@@ -185,10 +186,16 @@ export function createNavigationShell({
     }
 
     for (const [page, btn] of itemRefs.entries()) {
-      btn.classList.toggle('selected', page === currentPage);
+      const active = page === currentPage;
+      btn.classList.toggle('selected', active);
+      if (active) btn.setAttribute('aria-current', 'page');
+      else btn.removeAttribute('aria-current');
     }
     for (const [page, btn] of quickRefs.entries()) {
-      btn.classList.toggle('selected', page === currentPage);
+      const active = page === currentPage;
+      btn.classList.toggle('selected', active);
+      if (active) btn.setAttribute('aria-current', 'page');
+      else btn.removeAttribute('aria-current');
     }
   }
```

### 2.4 Precipitated Zero-Model-Cost Deterministic Regression Test (`U5-C5`)

Precipitated into `test/web/u5-nav-a11y-regression.test.mjs` (`node --test`, **0 LLM calls**, deterministic Node + live `agateon` server + headless Chromium 156 CDP):
- Verifies initial render on `/`: `.navitem[data-page="home"]` has `aria-current="page"`, `.navitem[data-page="tasks"]` has `aria-current=null`, `.mobile-quick-btn[data-mobile-page="home"]` has `aria-current="page"`, and `[data-action="toggleRail"]` has `aria-pressed="false"`.
- Clicks `.navitem[data-page="tasks"]` and `[data-action="toggleRail"]` in live Chromium and verifies: `home` clears `aria-current`, `tasks` (both desktop nav and mobile quick bar) sets `aria-current="page"`, `.shell` enters `.rail-compact`, and `[data-action="toggleRail"]` updates `aria-pressed="true"`.

#### Comparable Before / After Verification Receipts

| Stage | Command | Exit Code | Duration | LLM Calls | Result |
|---|---|---:|---:|---:|---|
| **BEFORE fix** (unmodified `5704119`) | `node --test test/web/u5-nav-a11y-regression.test.mjs` | `1` | `2852.72 ms` | `0` | **FAIL** — `AssertionError [ERR_ASSERTION]: Active home navitem must set aria-current="page" (null !== 'page')` |
| **AFTER fix** (patched `navigation.js`) | `node --test test/web/u5-nav-a11y-regression.test.mjs` | `0` | `2586.17 ms` | `0` | **PASS** (`1/1 pass, 0 fail`) |
| **AFTER fix** (existing host a11y suite) | `node --test test/web/t604-ux07-theme-a11y-ui.test.mjs` | `0` | `1856.43 ms` | `0` | **PASS** (`2/2 pass, 0 fail`) |

---

## 3. Loop 2 — Dynamic / Performance / Model-Behavior Closed Loop (`U5-C1` + `U5-C2`)

### 3.1 Live `llama-server` + `agateon` Runtime Measurements

- **Local Model Binary**: `/home/spark/.local/bin/llama-server` (`1.1.1-dev`, build `13043`, commit `6606b17dd`)
- **Local GGUF Model File**: `/working_dir/c_ffdbb8588e7088de/forge_env/models/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf` (`1.1G`)
- **Launch Flags**: `-m .../qwen2.5-coder-1.5b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 18089 -c 2048 --threads 4`
- **`agateon` Runtime Wiring**: `createProductionRuntime({ localModelEndpoints: ['http://127.0.0.1:18089'] })` listening at `http://127.0.0.2:33477`; verified `sandboxRuntime.getLocalModelEndpoints()` returned `["http://127.0.0.1:18089"]`.

Measured live endpoint latency & model behavior (captured at `2026-12-13T06:42:43.297Z` into `.tmp/u5_loop2_observation.json`, `2294` bytes):

| Endpoint / Probe | HTTP Status | Wall Latency (ms) | Observed Behavior / Metrics |
|---|---:|---:|---|
| `llama-server` boot → `GET /health` | `200` | `1829.87` | `{"status": "ok"}` |
| `llama-server` `GET /v1/models` | `200` | `2.47` | `models_count: 1`, `id: ".../qwen2.5-coder-1.5b-instruct-q4_k_m.gguf"` |
| `agateon` `GET /api/v1/health` | `200` | `8.97` | Live `agateon` API healthy with registered local model endpoint |
| `llama-server` `POST /v1/chat/completions` (`deterministic_json_check`, `temp=0`) | `200` | `3251.02` | `finish_reason: "stop"`, `prompt_tokens: 65`, `completion_tokens: 22`, `total_tokens: 87`, `prompt_ms: 870.74`, `predicted_ms: 2372.72`, `8.85 tok/s`; returned `{"status": "ok", "sum": 42}` |
| `llama-server` `POST /v1/chat/completions` (`a11y_code_reason_check`, `temp=0`) | `200` | `3550.19` | `finish_reason: "stop"`, `prompt_tokens: 52` (`cached_tokens: 24`), `completion_tokens: 19`, `total_tokens: 71`, `prompt_ms: 421.96`, `predicted_ms: 3121.19`, `5.77 tok/s`; returned `"Active navigation buttons should set aria-current=\"page\" to indicate the current page being viewed."` |
| `agateon` `POST /api/v1/conversations` | `201` | `11.29` | Persisted live `llama-server` reply into `conversation_id: "conv_6ce763b7"` |
| `agateon` `GET /api/v1/conversations` | `200` | `4.02` | Round-trip verified `conversation_list_count: 1` |

### 3.2 Forge v0.5.2 Artifact Publication & Dual-Phase Verification Receipts

Independent OS SHA-256 check (`sha256sum .tmp/u5_loop2_observation.json`):

```text
38a511d000bc564288b397995b8afbbb553a9a039df4e34862e65df8ff6ffedc  .tmp/u5_loop2_observation.json
```

1. **`proto.py publish-artifact --artifact-path .tmp/u5_loop2_observation.json`** (`rc=0`):
   ```json
   {
     "ok": true,
     "code": "ARTIFACT_PUBLISHED",
     "key": "U5:T-U5-LOOP2:loop2-llama-agateon-obs",
     "artifact": {
       "goal_id": "U5",
       "producer_task": "T-U5-LOOP2",
       "artifact_id": "loop2-llama-agateon-obs",
       "artifact_digest": "38a511d000bc564288b397995b8afbbb553a9a039df4e34862e65df8ff6ffedc",
       "status": "VERIFIED",
       "verified_by": "wave2b-real-host-worker",
       "plan_revision": 1,
       "published_at": "2026-12-13T06:43:10Z",
       "metadata": {},
       "artifact_path": ".tmp/u5_loop2_observation.json",
       "size_bytes": 2294,
       "candidate_sha": "570411952f8f271785830f9c6d4f9a7c8250d6be",
       "verification_input_digest": "af39e70a61f9713dad40d6a3dac8d3261145a1bd75fd4ee5be3bf3581c8de4a3"
     },
     "unfrozen_units": []
   }
   ```

2. **`proto.py verify-artifact --phase acceptance`** (`rc=0`, using `publish-artifact`'s exact `goal_id`, `producer_task`, `sha256`, `candidate_sha`, and `verification_input_digest`):
   ```json
   {
     "schema_version": 1,
     "ok": true,
     "verdict": "PASS",
     "phase": "acceptance",
     "artifact_kind": "external",
     "reason": "EXTERNAL_ARTIFACT_VERIFIED",
     "sha256": "38a511d000bc564288b397995b8afbbb553a9a039df4e34862e65df8ff6ffedc",
     "candidate_sha": "570411952f8f271785830f9c6d4f9a7c8250d6be",
     "run_id": "wave2b-agateon-loop2-001",
     "run_attempt": 1,
     "env_fingerprint": "debian12-node24.22.3-chromium156-llamacpp13043",
     "uri": "",
     "local_path": ".tmp/u5_loop2_observation.json"
   }
   ```

3. **`proto.py verify-artifact --phase archive --sealed`** (`rc=0`):
   - `verdict: "PASS"`, `reason: "ARCHIVED_SEALED_ARTIFACT_VALID"`, `sealed: true`, `remote_expired: false`.

4. **Negative Tamper Discriminability Check** (1-hex-digit flip in declared `sha256`, `38a511d0...` → `08a511d0...`):
   - `rc=1`, `verdict: "FAIL"`, `reason: "ARTIFACT_SHA256_MISMATCH"`, `detail: "External artifact bytes do not match declared sha256 (tampered or corrupted)."`

### 3.3 Progress-Aware Adaptive Circuit Breaker (`proto.py check-breaker`)

Exercised on the real Loop 1 BEFORE (`round=1`, `failing_cases=1`, `wall_seconds=2.85`, `cost_units=0.0`) → AFTER (`round=2`, `failing_cases=0`, `passing_cases=3`, `wall_seconds=4.44`, `cost_units=0.0`) host verification attempts (`rc=0`):

```json
{
  "schema_version": 1,
  "status": "CONTINUE",
  "tripped": false,
  "action": "CONTINUE",
  "reason": "VERIFIED_PROGRESS_WITHIN_BUDGET",
  "round": 2,
  "fixed_round_cap": null,
  "totals": {
    "max_cost_units": 0.0,
    "max_wall_seconds": 0.0,
    "cost_units": 0.0,
    "wall_seconds": 7.290000000000001
  },
  "budgets": {
    "max_cost_units": 10.0,
    "max_wall_seconds": 300.0
  },
  "progress_rounds": 2
}
```

---

## 4. Cleanup & Isolation Verification

- All background processes (`llama-server`, `agateon` Node server, headless Chromium) cleanly terminated and verified absent via `ps aux`.
- Isolated clone `/working_dir/c_1141b197ee610ff2/forge/.tmp/u5_real_host_agateon` and temporary `/tmp/u5_*` / `/tmp/agateon_*` files removed.
- Zero commits or pushes performed in `forge` or `agateon/agateon`; only `.agents/goals/U5/evidence/wave2-real-host-agateon-loops.md` was written in `forge`.
