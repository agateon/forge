# Goal V6B1R1: Forge v0.6.0-beta.1 P0 Remediation (tbs6v3): Unified Run Loop, Authoritative Control Plane, Fail-Closed Revision & Thin-Install Proof

- **Goal Obligation Digest**: `3710a658af4a0e70d166282bdf82b30c34dde057b810c8ec4203237539189766`

## Authority Refs

- [`RELEASE_POLICY.md`](../../../RELEASE_POLICY.md)
- [`runtime/PROTOCOL.md`](../../../runtime/PROTOCOL.md)
- [`runtime/manifest.json`](../../../runtime/manifest.json)

## Acceptance Clauses

- **V6B1R1-C1**: P0-1: forge run invokes trusted target-repo forge loop --driver-managed continuously (never bare --once against installed script root), bootstraps new Goals via init-goal + activation (no manual bypass), and enforces honest completion/incomplete/no-progress/detached status semantics.
- **V6B1R1-C2**: P0-2: forge pause/stop/resume/status and conflict checks drive authoritative coordination.json (PAUSED/HALTED/ACTIVE + lease revocation + fencing); paused/stopped Goals are refused by project-decide and forge loop; resume never reports RUNNING without an active process/lease; conflicting ACTIVE Goals on the same integration branch are rejected even under --dry-run.
- **V6B1R1-C3**: P0-3: forge revise atomically updates INTENT.json + coordination.json + TASKS.yaml + evidence invalidation; driver-begin binds program-owned claimed_goal_revision onto the lease; driver-settle & deliver-result fail-closed on stale, future, or missing revision on v0.6+ claims; invalidated evidence cannot satisfy check --require-release or verify-proof reuse.
- **V6B1R1-C4**: Thin-installed isolated-repo end-to-end verification on the fixed v0.6.0-beta.1 candidate with Linux opencode 1.19.6 + xrouter/nx5 (multi-unit run, pause/refuse/manual-git/resume, revise/invalidated-evidence/re-settlement), updated net-gain & verification report with honest compact dispatch & OS boundaries, all 3 hard redlines, and full unit test + CI pass.
