# Goal V517: Agateon Forge v0.5.17: Trusted Verification Closure, Low-Attention Continuous Autonomy & Dual-Harness Validation (Recteon y8ois0)

- **Goal Obligation Digest**: `1fcb9d4eb1fedf6d7cd7b7af7eceef63e2cbb7dcbafffa57a74e62cbe46ddecb`

## Authority Refs

- [`VERSION`](../../../VERSION)
- [`runtime/manifest.json`](../../../runtime/manifest.json)
- [`docs/ADOPTION-GUIDE.md`](../../../docs/ADOPTION-GUIDE.md)
- [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml)

## Acceptance Clauses

- **V517-C1**: Trusted verification closure: independently recompute blast-radius triggers from trusted candidate/base diff (or trusted Driver evidence) inside validate_verify_receipt/validate_receipt_signals for both historical refs and current worktree (rejecting tampered receipts with removed blast_radius_hits and/or invariant_results), and aggregate non-blocking invariant_results[].warnings_detected alongside top-level warnings_detected in T998 load_goal_verify_warnings with source task IDs and deduplication.
- **V517-C2**: Guard semantic closure & runnable CI onboarding: enforce require_independent_review and default_verify_cmd from config in guard_ops.py, bind review verdicts to candidate SHA and distinct reviewer identity (explicitly failing or reporting UNKNOWN when independence cannot be proven), and verify standalone Guard CI runs cleanly on an isolated host repository.
- **V517-C3**: Re-entrant thin continuous autonomy loop: reuse bounded_continuous, discover-inputs, triage-input, dispatch, driver-begin, driver-settle, writeback, complete-release, and archive without a second authoritative state machine or daemon; support explicit revocable authorization, unauthorized/duplicate/fixture rejection, single focused clarification + auto-resume, PR-native closing only after verified merge to authorized target branch, in-place PR review feedback closure, crash/restart recovery with zero duplicate side effects, and GitHub/Gitea/Bare Git/offline neutrality.
- **V517-C4**: Real bundler E2E, dual real Harness validation & adoption cost baseline: verify real build-artifact bundle-budget gating (discover -> block -> fix -> pass) on a real buildable host project with explicit artifact and threshold; execute real end-to-end tasks, failure recovery, and independent review on at least 2 real authorized Harnesses (e.g. OpenCode and Pi) with a factual compatibility matrix (distinguishing native resume vs protocol-level recovery) and adoption-cost comparison against v0.5.16 and bare Harness baselines.
- **V517-C5**: Low-friction onboarding & CLI/docs de-duplication: provide concise real Ready/CI/capability diagnostics without unnecessary command-surface rewrites, preserve wheel/offline install and host-native entrypoints, and keep SQLite/runtime relocation/mandatory guard-first explicitly deferred per Recteon y8ois0.
- **V517-C6**: v0.5.17 release promotion & full unfiltered verification: sync all runtime_assets byte-for-byte from runtime/ to .agents/, bump VERSION=0.5.17, CHANGELOG.md, active docs, and TRUSTED_CONTROLLER_SHA, pass 100% unfiltered pytest, bump_version.py check, hygiene_check.py --strict-contracts, smoke-build, proto.py check --require-release, and verify-history, publish GitHub Release v0.5.17 with 4 assets, and archive V517.
