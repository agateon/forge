# Decisions (W526)

## D001 — Baseline Verification & Audit Scope (T000, epoch 289)

- **Date**: 2026-12-28 (T000 IMPLEMENT, `worker-w526-t000`, `base_sha: e56971d1e51933342aa3114a0c6fc4813d7e4811`)
- **Base `main` commit**: `7a36886685a182ad5cf3fae6dfe17c19b06015ce` (`Merge pull request #117 from agateon/restore/w525-ancestry`)
- **Branch**: `dev/goal/W526` (initialized from `main @ 7a36886685a182ad5cf3fae6dfe17c19b06015ce` via `1bddb323cc64be33bc3c336ce54e46d47b2e51cb`)
- **PR #117 W525 Ancestry Restoration (verified)**:
  - `git merge-base --is-ancestor 416631f87b98b20d0c477e18d730edf3f8dee2e7 7a36886685a182ad5cf3fae6dfe17c19b06015ce` → **exit 0** (W525 trusted delivery projection `416631f` is an ancestor of `main`)
  - `git merge-base --is-ancestor b3d20a9753933c53c859dd6c7151640233c97b4d 7a36886685a182ad5cf3fae6dfe17c19b06015ce` → **exit 0** (W525 candidate `b3d20a9` is an ancestor of `main`)
- **Baseline Verify Command (verified)**:
  - `python3 .agents/scripts/proto.py check` → `[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.`
  - `python3 scripts/bump_version.py check` → `[version] OK: VERSION=0.5.24 and CHANGELOG.md are valid and consistent.`
- **Version & Delivery Intent**:
  - `VERSION=0.5.24` (kept at `0.5.24` throughout W526)
  - `delivery_intent=source_delivery`
- **Audit Scope (`avkqm2` independent audit remediation)**:
  - **W526-C1**: Enforce merge-commit-only host PR delivery and post-merge actual-main ancestry verification (`verify-landed-delivery`) rejecting squash/rebase merges even on identical trees before `cleanup-goal-branch`, with regression tests and GitHub/multi-host policy docs.
  - **W526-C2**: Restore conservative, sound semantics in `auto_exec.verify_cmd_subsumes` (removing unordered set subset inference) and `init_goal_ops.deduplicate_verify_cmds` (preserving stateful/cwd/order/side-effect commands), with release-gate and shell counterexample regression tests.
  - **W526-C3**: Align README/ADOPTION-GUIDE to distinguish released `v0.5.24` from unreleased `main` source, upgrade pure-Python `forge install` to fulfill the full non-destructive host onboarding contract (`AGENTS.md`, `CLAUDE.md`, `.agents/PLAYBOOK.md`, `.agents/config.json` + runtime), and verify full native `windows-latest` E2E onboarding through merge-commit ancestry check and cleanup.
