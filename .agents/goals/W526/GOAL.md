# Goal W526: W525 Independent Audit Remediation: Merge-Commit Ancestry Enforcement, Conservative Verify Subsumption, and Complete Windows Host Onboarding

- **Goal Obligation Digest**: `f7783e59f40ec1a9127fef3571a7a96207245fa56d296bdde7840563c455ba77`

## Delivery & Release Intent

- **Delivery Intent**: `source_delivery`

## Acceptance Clauses

- **W526-C1**: Enforce merge-commit-only host PR delivery and post-merge actual-main ancestry verification (rejecting squash/rebase even on identical tree) before cleanup-goal-branch, with regression tests and GitHub/multi-host policy docs.
- **W526-C2**: Restore conservative, sound semantics in auto_exec.verify_cmd_subsumes (removing unordered set subset inference) and init_goal_ops.deduplicate_verify_cmds (preserving stateful/cwd/order/side-effect commands), with release-gate and shell counterexample regression tests.
- **W526-C3**: Align README/ADOPTION-GUIDE to distinguish released v0.5.24 from unreleased main source, upgrade pure-Python forge install to fulfill the full non-destructive host onboarding contract (AGENTS.md, CLAUDE.md, .agents/PLAYBOOK.md, .agents/config.json + runtime), and verify full native windows-latest E2E onboarding through merge-commit ancestry check and cleanup.

## Baseline

- **Base `main` commit**: `7a36886685a182ad5cf3fae6dfe17c19b06015ce` (`Merge pull request #117 from agateon/restore/w525-ancestry`, restoring W525 candidate `b3d20a9` and trusted delivery projection `416631f` ancestry onto `main`)
- **Goal branch**: `dev/goal/W526`

## Version & Release Policy

- `delivery_intent`: `source_delivery`
- `VERSION` stays `0.5.24` throughout W526. **NO** version bump and **NO** `v0.5.25` tag or GitHub Release without explicit user authorization.

## Implementation Scope Notes

- **P0-1 (C1 scope)**: Post-merge actual-`main` ancestry verification (`proto.py verify-landed-delivery`) checks both `projection_sha` and `candidate_sha`, rejecting squash/rebase merges even on identical trees before `cleanup-goal-branch`; merge-commit-only host PR delivery policy codified in `RELEASE_POLICY.md`, `runtime/RELEASE-ACCEPTANCE.md`, and `runtime/TEMPLATES.md`.
- **P0-2 (C2 scope)**: Remove unordered set subset inference in `auto_exec.verify_cmd_subsumes` and preserve stateful/cwd/order/side-effect commands in `init_goal_ops.deduplicate_verify_cmds`, keeping `auto_exec.py <= 2000` lines, with release-gate and shell counterexample regression tests.
- **P1 (C3 scope)**: Distinguish released `v0.5.24` from unreleased `main` source in `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md` (without claiming `v0.5.24` wheel ships `forge install`); upgrade pure-Python `forge install` to fulfill the full non-destructive host onboarding contract (`AGENTS.md`, `CLAUDE.md`, `.agents/PLAYBOOK.md`, `.agents/config.json`, 41 runtime assets, `controller-version.json`) while keeping `forge init runtime` runtime-only with explicit next steps; verify full native `windows-latest` E2E onboarding through `--no-ff` merge, `verify-landed-delivery`, and `cleanup-goal-branch`.

## Simulation vs. Real Harness Boundaries

- Native `windows-latest` E2E tests execute the real onboarding, Git, CLI, and Goal lifecycle machinery on real Windows runners, while **explicitly distinguishing simulated worker responses from a live LLM harness** (no claim of live autonomous LLM execution where a simulated worker is used).

