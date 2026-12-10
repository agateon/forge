# Handoff

- Goal: `F3` — Forge v0.3.2 Runtime Reliability & Engineering Convergence
- Completed: `T000` (baseline verified), `T001` (independent review passed for `74166a9`), `T301` (independent review passed for `5665b2b`: `F3-C1` post-release archive sync continuation in `verify_history` and `F3-C4` `T998 -> T999` ordering in `cmd_init_goal`/`check_invariants`; 36/36 unit tests passing), `T302` (independent review passed for `83aca6e`: `F3-C2` real GitHub Issue vs. PR Review discovery via `_github_api_get_json` + `pulls/{num}/reviews`, `_writeback_marker` + pre-post remote comment scan in `_write_github_comment`, and cross-interruption idempotent GitHub/JSONL reconciliation in `cmd_execute_writeback`; 39/39 unit tests passing)
- In review: `T303` (`F3-C3` & `F3-C4` docs: added `detect_pre_claim_anomaly`, `pre_claim_anomaly` in `build_dispatch_plan`/`cmd_status`, `proto.py recover-preclaim`, updated runtime `SKILL.md`/`PROTOCOL.md`/`TEMPLATES.md`/`gemini-task-sandbox.md`, and added 4 `# contract: F3-C3` tests; 43/43 unit tests and `hygiene_check.py` passing)
- Verified clauses: F3-C1, F3-C2, F3-C4 (independent review & unit contract tests passed for `T301` and `T302`; `F3-C3` unit contract tests passing, pending independent review; release acceptance pending `T999`)
- Unverified clauses: F3-C3 (in review)
- Next step: `REVIEW` `T303` (independent review of pre-claim anomaly awareness, bounded recovery, runtime docs, and contract tests).
