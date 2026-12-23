# Goal U6M8: Forge v0.5.10: Targeted Closure Remediation (T001 Baseline Consistency, T998 Re-Convergence Loop, Native Harness Session Continuation)

- **Goal Obligation Digest**: `230fc0241e3f817f41f2a4b8bbb0fc1b5a2d299b8f7a653d6e700d4b36e46e3e`

## Acceptance Clauses

- **U6M8-C1**: Align T001 acceptance baseline creation, independent semantic review, and single-pass settlement: creating or modifying ACCEPTANCE.json/GOAL.md in T001 settles cleanly to IN_REVIEW (matching _baseline_transition with zero conflict), omitting ACCEPTANCE.json when T001 scopes it is rejected (MISSING_ACCEPTANCE_BASELINE) and never unblocks implementation, while unchanged pre-existing valid ACCEPTANCE.json permits fresh independent single-pass DONE.
- **U6M8-C2**: Fix T998 discovery -> plan_updates -> remediation -> re-verify -> re-convergence -> T999 closed loop: T998 submitting non-release plan_updates always wires them into T998.depends_on and keeps/resets T998 to TODO (never premature DONE, T999 stays blocked until remediation tasks finish and T998 re-runs convergence with zero new gaps); enforce PREMATURE_DONE_WITH_UNMET_DEPENDENCY in check and verify-diff.
- **U6M8-C3**: Implement native CLI session ID capture and resume argv in forge-loop.py for Codex (codex exec --json / resume <id>), Claude Code (claude -p --output-format json / --resume <id>), and OpenCode (opencode run --format json / --session <id>) with strict reset at evaluation boundaries and fallback on resume failure; expose honest per-harness session_continuation boundaries (including DSH platform/custom-cmd-only limit) in config_policy.py, adapters, and docs without conflating stub tests with live binary runs; bump VERSION=0.5.10, sync .agents/ assets, pin TRUSTED_CONTROLLER_SHA, and pass full pytest + hygiene + GitHub CI.

## Anti-Goals

- Do not expand architecture or introduce parallel mechanisms
- Do not regress v0.5.9 verified fixes or tamper with v0.5.3-v0.5.9 tags or .agents/archive/**
- Do not claim stub/fake CLI tests prove live binary execution on unverified hosts
