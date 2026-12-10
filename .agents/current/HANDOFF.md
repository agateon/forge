# Handoff

- **Last Action**: `T102` independent review REJECTED (`f5617f0`, epoch 7, `forge-coord-e7-review-T102`); `T102` returned to `TODO` (`review_rounds: 1`). Tests passed (`45 passed`, `sh -n` ok) and root `.agents/` controller files were untouched, but 3 substantive §5A/F1-C5 defects were found.
- **Required Fixes for `T102` (`review_fix`)**:
  1. **Archive + `verify_diff` conflict**: `cmd_archive` updates `.agents/project-state.json` when present, but `verify_diff` archival `bundled_non_doc` check rejects `.agents/project-state.json`. Allow `.agents/project-state.json` in archival commits (and include it in rollback safety).
  2. **Protected `project_policy` & `.agents/project-state.json`**: Enforce §5A ("授权变更与状态索引均不得被普通任务随意覆盖") in `verify_diff` so normal tasks cannot overwrite `.agents/config.json` (`project_policy`) or `.agents/project-state.json` without explicit protected authorization/scope.
  3. **Revocation / explicit-stop enforcement across mutating/dispatch paths**: Enforce `explicit_stop` and `authorization_revoked` in `cmd_lock`, `cmd_init_goal`, and `build_dispatch_plan` (`dispatch`) — not only `project-decide` and `triage-input`.
  4. **Test coverage**: Add unit tests in `tests/unit/test_project_continuous.py` covering `RELEASE_OR_RECOVER` and `BLOCKED_GOAL` priority order, `archive` + `verify_diff` with `.agents/project-state.json`, revocation blocking `lock`/`init-goal`/`dispatch`, and `verify_diff` protection of `config.json`/`project-state.json`.
- **Note for T104**: `test_bootstrap_trust_boundary.py` copies live `.agents/` (now containing F1 `ACCEPTANCE.json`) into a dummy repo without `T999`; fix test fixture isolation in `T104`.
- **Next Entry Point**: Implementation node claims `T102` (`review_rounds: 1`) to fix the 3 defects + test coverage and resubmit to `IN_REVIEW`.
