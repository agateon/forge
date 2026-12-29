# Goal W526: W525 Independent Audit Remediation: Merge-Commit Ancestry Enforcement, Conservative Verify Subsumption, and Complete Windows Host Onboarding

- **Goal Obligation Digest**: `f7783e59f40ec1a9127fef3571a7a96207245fa56d296bdde7840563c455ba77`

## Delivery & Release Intent

- **Delivery Intent**: `source_delivery`

## Acceptance Clauses

- **W526-C1**: Enforce merge-commit-only host PR delivery and post-merge actual-main ancestry verification (rejecting squash/rebase even on identical tree) before cleanup-goal-branch, with regression tests and GitHub/multi-host policy docs.
- **W526-C2**: Restore conservative, sound semantics in auto_exec.verify_cmd_subsumes (removing unordered set subset inference) and init_goal_ops.deduplicate_verify_cmds (preserving stateful/cwd/order/side-effect commands), with release-gate and shell counterexample regression tests.
- **W526-C3**: Align README/ADOPTION-GUIDE to distinguish released v0.5.24 from unreleased main source, upgrade pure-Python forge install to fulfill the full non-destructive host onboarding contract (AGENTS.md, CLAUDE.md, .agents/PLAYBOOK.md, .agents/config.json + runtime), and verify full native windows-latest E2E onboarding through merge-commit ancestry check and cleanup.
