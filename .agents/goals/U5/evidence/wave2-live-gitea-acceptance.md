# Wave 2A — Live Local Gitea & 4-Platform Acceptance Evidence (`U5-C6`)

- **Repository**: `/working_dir/c_1141b197ee610ff2/forge`
- **Branch / HEAD**: `dev/auto-dev` @ `3b1fe1b`
- **Verification Window (UTC)**: `2026-12-13T06:24:19Z` – `2026-12-13T06:39:20Z`
- **Runner Environment**: Linux, Python `3.11.2`, `pytest 9.2.0`, `pytest-xdist 3.8.0`

## 1. Live Local Gitea Server Verification

- **Startup Command**: `python3 /working_dir/c_ffdbb8588e7088de/forge_env/start_gitea.py`
- **Observed Startup Output**: `GITEA_UP pid=264885 version={"version":"1.23.7"}`
- **Endpoint Checked**: `http://127.0.0.1:3000/api/v1/version`
- **Timestamp (UTC)**: `2026-12-13T06:24:19Z`
- **Exact Response Body**: `{"version":"1.23.7"}`
- **Credentials File**: `/working_dir/c_ffdbb8588e7088de/forge_env/gitea_creds.json` (passed via `FORGE_GITEA_CREDS_PATH`)

## 2. Pytest Acceptance Results (0 Skipped, 0 Failed)

### Full Unit Test Suite
- **Command**:
  ```bash
  FORGE_GITEA_CREDS_PATH=/working_dir/c_ffdbb8588e7088de/forge_env/gitea_creds.json \
    pytest -q -n auto --dist worksteal tests/unit
  ```
- **Collected**: `227 tests collected` (`pytest --collect-only -W ignore tests/unit`)
- **Result**: **227 passed, 0 skipped, 0 failed** (exit code `0`; all 227 `.` markers observed across 4 progress lines: `72 + 72 + 72 + 11 = 227`, zero `s`/`F`/`E`).

### Hosting Neutrality Suite (Verbose)
- **Command**:
  ```bash
  FORGE_GITEA_CREDS_PATH=/working_dir/c_ffdbb8588e7088de/forge_env/gitea_creds.json \
    pytest -vv tests/unit/test_v045_hosting_neutrality.py
  ```
- **Result**: `6 passed, 1 warning in 17.93s` (`0 skipped, 0 failed`, exit code `0`).

### 4-Platform Hosting & Offline Combined Run (Verbose)
- **Command**:
  ```bash
  FORGE_GITEA_CREDS_PATH=/working_dir/c_ffdbb8588e7088de/forge_env/gitea_creds.json \
    pytest -vv -W ignore \
    tests/unit/test_v045_hosting_neutrality.py \
    tests/unit/test_v045_offline_and_recovery.py \
    tests/unit/test_v04_github_discovery.py
  ```
- **Result**: `14 passed in 36.30s` (`0 skipped, 0 failed`, exit code `0`).

## 3. Exact Passing Tests by Hosting Mode (4-Platform Matrix)

### Offline / Air-Gapped Mode
- `tests/unit/test_v045_offline_and_recovery.py::test_air_gapped_offline_install_upgrade_rollback_and_negative_checks` — `PASSED`
- `tests/unit/test_v045_offline_and_recovery.py::test_disconnect_reconnect_stale_head_and_force_push_rejected` — `PASSED`
- `tests/unit/test_v045_offline_and_recovery.py::test_bounded_recovery_timeout_unknown_no_logic_fail_count_increment` — `PASSED`
- `tests/unit/test_v045_offline_and_recovery.py::test_real_offline_local_llm_harness_implement_and_review_under_unshare` — `PASSED`

### Bare Git Authority Mode
- `tests/unit/test_v045_hosting_neutrality.py::test_detect_git_authority_providers` — `PASSED`
- `tests/unit/test_v045_hosting_neutrality.py::test_bare_git_unified_lifecycle_contention_release_gate_and_archive` — `PASSED`
- `tests/unit/test_v045_hosting_neutrality.py::test_integrate_bare_and_gitea_reject_unverified_descendant_commits` — `PASSED`
- `tests/unit/test_v045_hosting_neutrality.py::test_integrate_bare_passes_immutable_verified_sha_not_mutable_ref` — `PASSED`

### Live Local Gitea (`1.23.7`) Mode
- `tests/unit/test_v045_hosting_neutrality.py::test_real_gitea_instance_unified_lifecycle_end_to_end` — `PASSED`
  - Verified live Gitea API `/api/v1/version`, repo creation & collaborator assignment, `proto.py discover-inputs` error-on-missing-token and live `gitea:<owner>/<repo>#<N>` issue discovery, Driver-managed `forge-loop.sh` (`IMPLEMENT` + independent `REVIEW`), PR creation, unsealed `proto.py integrate-gitea` rejection (`RELEASE_GATE_FAILED`), `RELEASE.json` seal + independent Gitea PR `APPROVED` review, unverified descendant rejection (`CANDIDATE_CONTENT_MISMATCH`), `proto.py integrate-gitea` commit status + SHA-bound merge, and idempotent `record-writeback` / `execute-writeback` reconciliation (`POSTED` -> `ALREADY_POSTED`, 1 comment total).
- `tests/unit/test_v045_hosting_neutrality.py::test_integrate_bare_and_gitea_reject_unverified_descendant_commits` — `PASSED`

### GitHub Hosting Mode
- `tests/unit/test_v045_hosting_neutrality.py::test_ci_workflow_trusted_tx_split_boundary_contract` — `PASSED`
- `tests/unit/test_v04_github_discovery.py::test_github_discovery_separates_types_and_ignores_updated_at_noise` — `PASSED`
- `tests/unit/test_v04_github_discovery.py::test_github_link_pagination_overlap_dedup_and_safe_cursor` — `PASSED`
- `tests/unit/test_v04_github_discovery.py::test_trusted_publisher_and_recorded_identity_prevents_spoofed_exclusion` — `PASSED`
- `tests/unit/test_v04_github_discovery.py::test_github_source_read_error_is_distinct_from_empty` — `PASSED`

## 4. Direct Forge `v0.5.2` (`runtime/scripts/proto.py`) Live Gitea Probe

Installed the current `runtime/manifest.json` assets into a temporary clone of a freshly created live Gitea repo (`forgeadmin/forge-v052-accept-1797143729`), pushed `dev/auto-dev`, opened Issue `#1` (`Wave 2A v0.5.2 live check`), and executed `proto.py` directly against `http://127.0.0.1:3000`:

- `proto.py inspect-authority --json`:
  ```json
  {
    "remote": "origin",
    "has_remote": true,
    "provider": "generic_git",
    "transport": "http",
    "instance_url": "http://127.0.0.1:3000",
    "repo_slug": "forgeadmin/forge-v052-accept-1797143729",
    "default_branch": "main",
    "integration_branch": "dev/auto-dev"
  }
  ```
- `proto.py discover-inputs --json`:
  ```json
  {
    "discovery_status": "OK",
    "source_error": false,
    "gitea_discovery_effective": true,
    "actionable_ids": ["gitea:forgeadmin/forge-v052-accept-1797143729#1"]
  }
  ```
- Temporary local directory was removed immediately after the probe.

## 5. Clean Process Shutdown Confirmation

- Stopped the local Gitea server (`pid=264885`) via `kill -TERM 264885`.
- Verified at `2026-12-13T06:39:20Z`:
  - `pgrep -ax gitea`: no active `gitea` process (only reaped/terminated `264885 [gitea] <defunct>`).
  - `curl -sS --max-time 2 http://127.0.0.1:3000/api/v1/version`: `curl: (7) Failed to connect to 127.0.0.1 port 3000 after 0 ms: Couldn't connect to server` (`PORT_3000_DOWN`).
- Repository working tree verified clean prior to writing this evidence file (`git status --short` empty; no code, tests, or coordination/goal metadata files modified).
