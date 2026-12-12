# Goal F9: Forge v0.4.6 — v0.4.5 Engineering Closure

## Authority Refs

- [`docs/research/v0.4.5-unified-runtime-architecture.md`](../../docs/research/v0.4.5-unified-runtime-architecture.md)

## Acceptance Clauses

- **F9-C1**: [I-C1] Bare Git single authority integrated into unified Forge lifecycle (lease/CAS/fencing, expired takeover, stale-write rejection, receive-hook guard, RELEASE-gated atomic update-ref integration, and archive) while preserving GitHub regressions.
- **F9-C2**: [I-C2] Trusted transaction permission boundary fixed (high-privilege writeback job never executes candidate code, candidate controller, or candidate verify_cmd; verifies low-privilege receipt + pinned controller + expected-head CAS); Gitea 1.23.7 integrated into unified Forge lifecycle (discover-inputs, Driver-managed slices, PR/status/review/merge, idempotent execute-writeback); real GitHub split-tx & restricted handoff verified with honest limitation reporting.
- **F9-C3**: [I-C3] Air-gapped unshare -rn install/upgrade/rollback, negative identity/asset/reconnect checks, bounded process-kill/timeout recovery, and real offline Qwen2.5-Coder-1.5B completing a real host Goal (implement + independent review + Driver-materialized state).
- **F9-C4**: [I-C4] Complete Driver-Worker contract across native Harnesses (codex/claude/opencode + custom receiving unified delivery env, --driver-managed prompt, and --harness-timeout), Connector structured delivery, and restricted handoff; verified via fresh-host natural-intent entry without new architecture layers or prompt stacking.
