# Goal F8: Forge v0.4.5 — Unified Runtime Architecture

## Authority Refs

- [`docs/research/v0.4.5-unified-runtime-architecture.md`](../../docs/research/v0.4.5-unified-runtime-architecture.md)

## Acceptance Clauses

- **F8-C1**: [I-C1] GitHub is optional; single Git authority and existing distributed coordination (lease/CAS/fencing, expired takeover, stale-write rejection, controlled integration/archive) work cleanly on non-GitHub shared bare Git with receive-hook / atomic update-ref protection while preserving GitHub regressions.
- **F8-C2**: [I-C2] Optional collaboration facilities are reused natively without blocking no-PR/no-CI workflows; GitHub reference path uses GITHUB_TOKEN-only split low-privilege verify -> trusted controller seal/writeback with explicit Auto-PR handoff and single-step restricted handoff evaluation; real local Gitea 1.23.7 instance verifies Issue/PR/Review/Status/Merge/Writeback end-to-end.
- **F8-C3**: [I-C3] Trusted air-gapped install/upgrade/rollback from local release/bundle with zero public-network fallback, verified inside real unshare -rn network isolation; bounded recovery distinguishes timeout/hang as UNKNOWN without incrementing logic fail_count; real local offline Qwen2.5-Coder-1.5B Harness completes a real host task and independent review offline.
- **F8-C4**: [I-C4] Intent-native entry and Driver-Worker control inversion: programmatic Driver owns pre/post deterministic transactions and sole authoritative state writes (TASKS.yaml, PROGRESS.jsonl, HANDOFF.md, lock.json) via structured Worker delivery contract across implement, IN_REVIEW, BLOCKED, and T998/T999; rejects direct Worker state tampering or missing/stale verdicts; removes platform-specific core hardcoding while preserving all existing automation.
