# Changelog

All notable changes to **Agateon Forge** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.5.20] - 2026-12-28
### Fixed & Hardened (`uh2wkj` Independent Review Closure)
- **Single Trusted Source-Candidate Acceptance Gate (`uh2wkj` P0-1)**: Added `branch_ops.validate_candidate_acceptance_at_ref` wired into both `build_delivery_projection` and `verify_delivery_projection` (and therefore `verify-diff` and CI `protocol-gate`). Rejects `FAIL` obligations, non-zero exit codes (`*_rc != 0`, `failed > 0`), missing obligations, or forged trailers even when top-level `RELEASE.json` claims `verdict=PASS`.
- **Strict Append-Only Archive Verification (`uh2wkj` P0-2)**: Added `branch_ops.verify_archive_only_commit` wired into `check_ops.verify_diff` to reject deletions, overwrites, cross-Goal writes, product/state changes, and missing/failing `RELEASE.json` on `Forge-Archive-Only: v1` commits. Hardened `archive_goal_to_main` to require verified source acceptance and refuse overwriting existing archives.
- **Dynamic Branch Write Boundary Closure (`uh2wkj` P0-3)**: Hardened `coordination_leases.claim_work_unit` to fail closed with `GOAL_NOT_REGISTERED` when `active_goals` is empty (half-initialized branch), and to reject cross-branch remote CAS writes (`CROSS_BRANCH_CLAIM_FORBIDDEN` / `BRANCH_GOAL_MISMATCH`) from `dev/goal/<A>` targeting `dev/goal/<B>` BEFORE entering the detached CAS worktree.
- **Neutral `main` State (`uh2wkj` P0-4)**: Safely cleared residual `V518` `PAUSED` active state from `main` while keeping `dev/goal/V518` (`b979c5108baa97764d1c5073a51ac00b4fb4bb60`) 100% preserved and untouched (never activated or mis-archived).
- **Normal Workflow Integration & Atomic Expected-Base CAS (`uh2wkj` P1)**: Updated `forge-loop.py::_integration_branch` and `hosting.detect_git_authority` to resolve concrete `dev/goal/<goal_id>` HEAD branches; updated `writeback_ops.compute_project_decision` so neutral `main` returns `IDLE` instead of `WRONG_BRANCH`; upgraded `branch_ops.conditional_land_projection` to strict atomic expected-base fast-forward CAS (`--force-with-lease=<ref>:<expected_base_sha>` after verifying ancestry).

## [0.5.19] - 2026-12-28
### Added & Fixed
- **Single-Branch Execution Domain Hard Invariants (`wf0ew6` / M1.1)**: Enforced at most one current Goal (`ACTIVE`, `ACCEPTED`, or unarchived `COMPLETED`) per branch in `state_store.py`, `coordination_goals.py`, `coordination_leases.py`, and `fsm_ops.py`; removed silent fallback to `PAUSED` or lexicographically first directories (`PAUSED` Goals now return `IDLE` on `compute_next` / `project-decide` and fail closed with `GOAL_PAUSED` on `claim_work_unit`); added explicit `pause-goal` (revoking active leases & bumping `fencing_token`) and `resume-goal`.
- **All-Goal History Gate Closure (`pr9zyb` §1 / M1.2)**: Hardened `check_ops.py` (`verify-diff` / `verify-history`) to audit every registered Goal in `.agents/coordination.json` — blocking unarchived deletion of non-default Goals, protecting retained Goals' active leases during archive, and blocking illegal task transitions or mutations on `PAUSED` / non-active Goals.
- **Release Gate & Acceptance Authenticity (`pr9zyb` §2 / M1.3)**: Wired `check_release_piggyback` into `proto.py check --require-release` and root/template CI `protocol-gate`, removed `paths-ignore` and bot-skip bypasses on `protocol-gate`, hardened `verify_signals.py` to fail closed on missing `candidate_sha` or non-zero exit codes / `failed > 0` beneath a `PASS` claim, and honestly reconciled `docs/research/v0.5.17-dual-harness-proof.json` vs `v0.5.17-dual-harness-closure-evidence.md`.
- **Guard Override Trust Boundary (`pr9zyb` §3 / M1.4)**: Hardened `guard_ops.py` to reject self-asserted CLI `--actor` alone (requiring verifiable CI/environment identity) and reject nonexistent, dirty, or untracked `override_policy_ref` files.
- **On-Demand Git Integration Branches & Trusted Delivery Projection (`wf0ew6` / M2)**: Added stdlib-only `runtime/scripts/forge_lib/branch_ops.py` supporting `integration_branch_patterns` (`dev/goal/*`) with native Git CAS `start-goal-branch`, guarded `cleanup-goal-branch` (refusing dirty/PAUSED/active-lease/undelivered/drifted branches), programmatic merge-DAG `build-delivery-projection` & `verify-delivery-projection` (exact product tree equality, neutral `main` state, zero archive loss), deterministic `sync-goal-branch` with stale-candidate invalidation and conflict fail-closed reporting, strict CAS `land-delivery-projection` (`STALE_MAIN_BASE`), and idempotent `archive-goal-main`; verified via real bare-remote multi-worktree dual-branch E2E (`tests/unit/test_wf0ew6_m2_dual_branch_e2e.py`).

## [0.5.18] - 2026-12-28
### Fixed & Hardened
- **Real Continuous Autonomy Closure (`i1genn` / P1-1)**: Wired `evaluate_single_clarification_resume` into `cmd_triage_input` (adding `needs_clarification` to `VALID_SOURCE_DISPOSITIONS`), wired `resolve_host_neutral_backend` and `evaluate_pr_native_closure` into `cmd_execute_writeback` (blocking premature source close before verified merge to authorized target branch), persisted cross-round stall state across restarts in `.tmp/forge-loop-stall-state.json` using product-tree digest (never mutated during `--dry-run`), and verified live GitHub E2E lifecycle (`docs/research/v0.5.17-c3-github-e2e-proof.json`).
- **Real Dual-Harness Proof (`i1genn` / P1-2)**: Executed real authorized `opencode@1.19.6` and `pi@0.73.1` runs under Forge `run-verify` with interruption recovery and cross-Harness independent review (`docs/research/v0.5.17-dual-harness-proof.json`, `docs/research/v0.5.17-dual-harness-closure-evidence.md`).
- **Structured Obligation-Evidence Contract (`i1genn` / P1-3)**: Added stdlib-only `verify_signals.validate_structured_evidence_contract` & `validate_release_result_evidence` wired into `release_ops.check_release` to enforce structured JSON evidence contracts (`required_evidence`, `candidate_sha`, `min_distinct_harnesses`) and block unattributed shared non-JSON rubber-stamp logs (verified by replaying archived `V517/RELEASE.json`).
- **Guard Mandatory Verify Command Authorization (`i1genn` / P2)**: Made `.forge-guard/config.json` loading fail-closed (`INVALID_GUARD_CONFIG`), enforced `required_verify_cmd`, and blocked self-declared `--allow-cmd-override` unless repo config explicitly enables `allow_cmd_override=true` with matching `authorized_override_actors` or `override_policy_ref`.
- **Multi-Goal Archive History Gate (`dsrwgs` / P0-1)**: Fixed `runtime/scripts/forge_lib/check_ops.py` (`verify-diff` / `verify-history`) so single-Goal archival in unified multi-Goal repos (archiving one completed goal while retaining coexisting `PAUSED`/`ACTIVE` goals) is recognized without false-positive `goal_id` swap rejection, while strictly blocking unarchived removal, direct replacement, unfinished archives, archive tampering, and mutations to retained coexisting goals.
- **Paused-Goal Hygiene CI Compatibility**: Updated `hygiene_check.py` so `--strict-contracts` skips `PAUSED` goals in `.agents/coordination.json` when no goal is `ACTIVE`.

## [0.5.17] - 2026-12-27

### Added & Fixed
- **Trusted Verification Closure & Invariant Warning Aggregation (`V517-C1`)**: Independently recompute blast-radius triggers from trusted candidate/base diffs (or trusted Driver evidence) in `verify_signals.recompute_blast_radius_hits` / `validate_receipt_signals` across both `auto_exec.validate_verify_receipt` and `fsm_ops.validate_verify_receipt` (worktree + historical refs), rejecting tampered `blast_radius_hits` / `invariant_results` receipts even with recomputed `receipt_sha256`. Aggregate non-blocking `invariant_results[].warnings_detected` alongside top-level `warnings_detected` in `load_goal_verify_warnings` / `load_task_verify_warnings` with source task IDs and deduplication (0 extra chars when clean).
- **Guard Semantic Closure & Standalone CI Template (`V517-C2`)**: `guard_ops.py` now enforces `default_verify_cmd` and `require_independent_review` from `.forge-guard/config.json`, requires `candidate_sha` binding, explicitly fails with `REVIEW_INDEPENDENCE_UNKNOWN` when reviewer independence cannot be proven, and ships canonical `templates/.github/workflows/forge-guard.yml` verified on an isolated host repository without `.agents/` or `runtime/`.
- **Thin Continuous Autonomy Loop Hardening (`V517-C3`)**: Added cross-round stall/no-progress detection (`evaluate_cross_round_stall` + `--max-stall-rounds`) to `forge-loop.py`, non-blocking `queued_sources` filtering (skipping `awaiting_clarification`/`blocked` items), pure-stdlib PR-native closure/in-place review/auto-merge helpers, single-clarification auto-resume, and host-neutral backend detection (`github`, `gitea`, `bare_git`, `offline`) in `writeback_ops.py` (zero SQLite, zero daemon, zero second state machine).
- **Real Bundler E2E & Adoption Cost Baseline (`V517-C4`)**: Verified real `esbuild 0.28.2` build-artifact volume gating (`discover -> block` at 3,517 bytes > 2,048-byte budget → `fix -> pass` at 41 bytes), factual Harness availability/compatibility matrix, and identical-condition `v0.5.17` vs `v0.5.16` cost benchmark in `docs/research/v0.5.17-harness-and-adoption-evidence.md`.
- **Docs & Redlines (`V517-C5`, `V517-C6`)**: Aligned `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md` while keeping `SKILL.md` at `12,089` bytes, `auto_exec.py` at `1,990` lines (`<= 2,000`), and `verify_signals.py` / `guard_ops.py` strictly Python stdlib-only.

## [0.5.16] - 2026-12-27
### Fixed
- **Historical Ref Config Binding (`V516-C1`)**: Passed `ref=ref` from `auto_exec.validate_verify_receipt` to stdlib-only `verify_signals.validate_receipt_signals` (`auto_exec.py` remains 1,990 lines `<= 2,000`), loading `.agents/config.json` via `git show <ref>:.agents/config.json` for historical commits so `proto.py verify-history` never breaks after hosts tighten `fail_on_warning_patterns` or `invariant_cmds`, while strictly enforcing live working-tree config on current candidates (`ref=None` / `"WORKTREE"`).
- **Hard-Gate Completeness & Invalid Regex Fail-Closed Rejection (`V516-C2`)**: Enforced complete passing (`type(exit_code) is int and exit_code == 0`) `invariant_results` for every configured `protocol.invariant_cmds` entry when triggered (`T998`/`T999` or non-empty `blast_radius_hits`), failing closed on missing `invariant_results`/`blast_radius_hits` keys or tampered receipts with recomputed `receipt_sha256`; blocked invalid receipt reuse in `fsm_ops.cmd_run_verify`; and failed closed explicitly on invalid `protocol.fail_on_warning_patterns` regular expressions while keeping unconfigured hosts 100% backward-compatible.

### Added
- **T998 Goal-Wide Deduplicated Warning Aggregation & E2E Bundle-Budget Regression (`V516-C3`)**: Deduplicated repeated warning lines in `verify_signals.scan_warnings` (preserving total `warnings_count` and distinct anomalies up to 10 lines), added `verify_signals.load_goal_verify_warnings` wired into `driver_ops.cmd_driver_begin` for `T998` to inject deduplicated prior-task warnings with source task IDs into both `worker_prompt_file` and `payload_out["verify_warnings"]` (0 extra characters when clean), and added an end-to-end host bundle-budget regression (`discover -> block -> fix -> pass`) in `tests/unit/test_v0516_deterministic_closure.py`.

### Changed
- **Release Promotion (`V516-C4`)**: Synced all 40 `.agents/` runtime assets byte-for-byte, bumped `VERSION=0.5.16`, updated active release URLs (`v0.5.16`), and updated `TRUSTED_CONTROLLER_SHA`.

## [0.5.15] - 2026-12-26
### Added
- **Deterministic Verification Warning Signals & Fail-Closed Warning Gate (`V515-C1`)**: Added stdlib-only `runtime/scripts/forge_lib/verify_signals.py` (40th `runtime_asset` in `runtime/manifest.json`) with full CSI ANSI + `\r` stripping, warning capture (`warnings_detected` capped at 10 lines x 200 chars, `warnings_count`, `warning_gate_failed`, `warning_config_sha256`), fail-closed `exit_code=1` when `protocol.fail_on_warning_patterns` triggers, config-hash reuse checking in `fsm_ops.cmd_run_verify`, and a 2-line delegation in `auto_exec.validate_verify_receipt` (`auto_exec.py` stays at 1,990 lines `<= 2,000`, 100% backward-compatible when unconfigured).
- **Monorepo Blast-Radius Globs & Automatic Invariant Commands (`V515-C2`)**: Added `protocol.high_blast_radius_globs` (14 Monorepo-safe `**/` defaults plus `.github/workflows/**`), `protocol.invariant_cmds` (default `[]`), and `protocol.invariant_timeout_seconds` (default `300`) to `config_policy.DEFAULT_CONFIG`, `templates/.agents/config.json`, and root `.agents/config.json`; `fsm_ops.cmd_run_verify` auto-runs `invariant_cmds` on blast-radius hits or `T998`/`T999` with timeout (`124`) and missing-binary (`127`) handling while keeping main `verify_cmd` `output_sha256`/`stdout_tail`/`stderr_tail` strictly isolated.
- **Host-Driver-Safe Factual Prompt Signals (`V515-C3`)**: Injected `- Verify warnings observed`, `- Blast-radius files touched` (on `REVIEW` from `PROGRESS.jsonl` commits), and `- Whole-goal diff` (`goal_diff_anchor` on `T998`) into `raw_worker_prompt` before writing `worker_prompt_file` in `driver_ops.cmd_driver_begin`, adding 0 extra characters when clean while keeping `SKILL.md` at 12,089 bytes (`<= 12,089`) with zero new mandatory `deliver-result` fields.

### Changed
- **Adoption Guide & Release Promotion (`V515-C4`)**: Documented `protocol.invariant_cmds`, `protocol.high_blast_radius_globs`, `protocol.invariant_timeout_seconds`, and `protocol.fail_on_warning_patterns` in `docs/ADOPTION-GUIDE.md`; synced all 40 `.agents/` runtime assets byte-for-byte, bumped `VERSION=0.5.15`, updated active release URLs (`v0.5.15`), and updated `TRUSTED_CONTROLLER_SHA`.

## [0.5.14] - 2026-12-25
### Fixed
- **Unified-Layout Config Protection (`V514-C1`)**: Updated `runtime/scripts/forge_lib/config_policy.py` (`DEFAULT_CONFIG`), `templates/.agents/config.json`, and root `.agents/config.json` so `protected_docs` protects `.agents/goals/*/GOAL.md` and `.agents/goals/*/ACCEPTANCE.json` and `state_files_prefix` converges to `.agents/goals/`, with regression tests in `tests/unit/test_v0514_config_and_governance.py`.
- **Read-Only `status` UX & Test Suite Hygiene (`V514-C2`)**: Updated `cli_router.py` and `report_ops.py` so read-only `status --brief`/`--html`/`--json` return exit code `0` on non-integration branches (`main`, detached `HEAD`) with a non-error branch notice while keeping write/claim/loop branch gates strict; isolated CLI probe tests in `tests/unit/test_startup_and_runtime_resolution.py` from ambient host `PATH`; and eliminated permanent `U5`/`U6` archived-goal `pytest.skip` noise in `tests/unit/test_u5_contract_baseline.py` and `tests/unit/test_u6_contract_baseline.py`.

### Added
- **Release Last-Mile Packaging & CI Wheel Smoke Gate (`V514-C3`)**: Added zero-dependency `scripts/build_release_artifacts.py` (`offline-bundle`, `smoke-wheel`, `smoke-build` with `bundle-meta.json` and `SHA256SUMS.txt`), wired `.github/workflows/release.yml` to build, isolated-smoke-test, and upload wheel/sdist/offline-bundle/checksum assets to GitHub Releases, and added a lightweight wheel smoke check to `.github/workflows/ci.yml`.

### Changed
- **Unified Docs Governance & Release Promotion (`V514-C4`, `V514-C5`)**: Aligned `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md` to `.agents/goals/<goal_id>/`, `agateon-forge` wheel/`pipx`/`uvx` + offline install paths, and `forge guard` / `forge status --brief/--html` onboarding with zero brittle hardcoded counts; layered `docs/research/README.md` into Current Authoritative Baseline vs Historical Version Archives; synced all `.agents/` controller assets, bumped `VERSION=0.5.14`, and updated `TRUSTED_CONTROLLER_SHA`.

## [0.5.13] - 2026-12-25
### Added
- **Modular Kernel & Unified Storage Adapter (`V513-C1`)**: Extracted `runtime/scripts/forge_lib/state_store.py`, decomposed `runtime/scripts/proto.py` into a 118-line thin facade re-exporting all public symbols plus 24 stdlib-only `runtime/scripts/forge_lib/*.py` submodules (each `<= 2,000` lines, 0 third-party runtime imports), split `coordination.py` into focused `coordination_{digest,evidence,goals,integration,leases}.py` modules, registered all 39 assets in `runtime/manifest.json`, and cleaned stale `.agents/current/` runtime asset references.
- **Elastic Multi-Harness Routing & Deterministic AUTO Closure (`V513-C2`)**: Added optional `config.json` `harness_routing` (`implement`/`review`/`meta_audit` primary/fallback queues) with automatic failover in `forge-loop.py` and `PROGRESS.jsonl` routing audit fields, while preserving zero-config single-harness defaults; brought deterministic `RELEASE_OR_RECOVER` (`integrate-bare`, `integrate-gitea`, `complete-release`) and `ROLLOVER` pre-archive checks under `run-auto --apply`.
- **Dual-Layer CLI & Progressive `SKILL.md` Entrypoint (`V513-C3`)**: Slimmed `runtime/skills/autodev-protocol/SKILL.md` to 12 KB (`<= 15 KB`) and added `runtime/scripts/forge_lib/cli_router.py` exposing 8 primary human commands (`init`, `guard`, `goal`, `run`, `status`, `verify`, `release`, `archive`), `internal <subcommand>` primitives, and silent legacy top-level compatibility.
- **Stateless `forge guard` & Read-Only Status Reporting (`V513-C4`)**: Added `runtime/scripts/forge_lib/guard_ops.py` (`guard init [--with-ci]`, `verify --cmd`, `check [--review-file]`) operating strictly inside `.forge-guard/` without mutating Goal state or forcing branch switches (rejecting stale receipts and same-session self-review), and `runtime/scripts/forge_lib/report_ops.py` (`status --brief` and self-contained zero-CDN `status --html --out <path>`).
- **Standard Wheel Packaging & Split-Manifest Offline Installer (`V513-C5`)**: Completed `pyproject.toml` PEP 517/621 metadata (0 runtime deps) with thin `src/agateon_forge/` wrapper exposing `forge = agateon_forge.cli:main` without polluting top-level `proto`/`forge_lib` namespaces, and updated `templates/install.sh` for all split `runtime/manifest.json` submodules with air-gapped dual-anchor verification and atomic rollback.
- **Honest Capability Gating, Zero-Network Demo & Docs Diet (`V513-C6`)**: Marked unverified native CLI `session_continuation` as `experimental: true` and disabled by default in `config_policy.py`, added 5-minute zero-network runnable `examples/guard-demo/run_demo.py`, trimmed README/adoption docs under single-source-of-truth discipline, and aligned `.agents/config.json`, all 39 `.agents/` controller assets, `VERSION=0.5.13`, and `TRUSTED_CONTROLLER_SHA`.

## [0.5.12] - 2026-12-25
### Fixed
- **Hard Evaluation-Boundary & Host-Driver Session Isolation (`driver-begin` / `driver-settle` / `deliver-result` / `record-review`)**: Closed the field-reported single-session self-review loophole where omitting `--owner` minted distinct synthetic `<base>-e<epoch>-<mode>-<task>` strings or where a main session ignored advisory `requires_fresh_independent_session: true`:
  - Added `canonical_base_owner()` and `is_same_logical_owner()` in `runtime/scripts/forge_lib/auto_exec.py` and wired them into `cmd_record_review` and `_is_owner_independent_for_meta_task` so synthetic per-epoch dispatch suffixes from the same base identity can no longer bypass reviewer independence.
  - Added pre-lock hard gates in `proto.py driver-begin`: evaluation boundaries (`REVIEW`, `T001`, `T998`, `T999`) now reject anonymous/default `driver` owners (`INDEPENDENT_WORKER_OWNER_REQUIRED`) and `REVIEW` slices reject same-author callers (`SELF_REVIEW_FORBIDDEN`) **before** acquiring a lock or committing an epoch.
  - Added `--host-driver`, `--driver-session-id`, and `--inline-prompt` to `driver-begin` (emitted by default in `runtime_resolution.driver_command` for `host_driver` environments): `driver-begin --host-driver` writes full Worker instructions to `.tmp/worker-prompt-<task>-e<epoch>.md` (`worker_prompt_file`), suppresses inline prompt dumping into the Driver context, and persists slice isolation context to `.tmp/driver-slice-context.json`.
  - Enforced deterministic isolation validation in `validate_worker_delivery` / `deliver-result` / `driver-settle`: unconditionally rejects `isolation_mode="same_session"` (`SAME_SESSION_EVALUATION_FORBIDDEN`) and `driver_session_id` / prior-implementer `worker_session_id` collisions (`DRIVER_SESSION_COLLISION`, `SESSION_ISOLATION_VIOLATION`) on evaluation boundaries, requires explicit independent `isolation_mode` + non-empty `worker_session_id` in `--host-driver` mode, and durably records both fields in `PROGRESS.jsonl`.
- **Regression Suite**: Added `tests/unit/test_v0512_isolation_enforcement.py` verifying synthetic-owner collision detection, pre-lock anonymous/self-review blocking, prompt-file handoff, and Host-Driver `REVIEW`/`T998` session-isolation enforcement.

## [0.5.11] - 2026-12-25
### Added
- **Orthogonal Deterministic Runtime Resolution (`runtime_resolution`) & `init-goal --schema`**: Added 4-axis `runtime_resolution` (`control_plane`, `trigger`, `transport`, `adapter`, `selected_harness`, `driver_command`, `degradation_reasons`) in `runtime/scripts/forge_lib/config_policy.py` and embedded it in `proto.py project-decide --json` alongside `next_action.driver_command` and `entry_hint`. Added `proto.py init-goal --schema` (and `--schema` error hints on invalid goal specs) to eliminate cold-start Goal spec guesswork.
- **Claude Code Native Skill Auto-Discovery**: `templates/install.sh` now mirrors `.agents/skills/autodev-protocol/SKILL.md` to `.claude/skills/autodev-protocol/SKILL.md` with rewritten relative links (`../../../.agents/`), passing `hygiene_check.py` with zero broken links.
- **Startup & Runtime Resolution Regression Suite**: Added `tests/unit/test_startup_and_runtime_resolution.py` covering fresh install + Claude skill mirror, `probe_capabilities` matrix, `forge-loop.py` auto-harness detection + Host-Driver guidance, `init-goal --schema`, and real Git E2E Driver-managed tamper-rejection/recovery + Host-Driver handoff.

### Fixed
- **Cold-Start Entrypoint Dead-End & Mode Ambiguity**: Broke the idle `STOP_GOAL_COMPLETED -> status --json` dead-end by emitting `init-goal --from-json <spec.json>` and `init-goal --schema` guidance in `next_action`, converged `templates/AGENTS.md` and `templates/CLAUDE.md` onto a single deterministic `project-decide --json` entrypoint, merged duplicated routing lists in `SKILL.md` and `runtime/adapters/README.md`, and added `default_adapter` to `templates/.agents/config.json`.
- **Capability Probe & `forge-loop.py` Default Traps**: Fixed `probe_capabilities()` so `FORGE_HARNESS_CMD` counts as a configured CLI harness (`external_loop`/`custom`) and plain `.github/workflows/ci.yml` no longer falsely triggers `tier_3`; replaced `forge-loop.py`'s hardcoded `--harness codex` default with automatic `FORGE_HARNESS_CMD` / `PATH` detection (`codex` / `claude` / `opencode`) and explicit Host-Driver (`driver-begin`/`driver-settle`) fallback guidance on exit 2.

### Changed
- **CI Workflow Fail-Fast & Release Efficiency**: Optimized `.github/workflows/{ci.yml,release.yml,auto-pr.yml}` with fail-fast protocol-gate ordering, release CI reuse, and explicit job timeouts.
- **`v0.5.11` Release Sync**: Bumped `VERSION` to `0.5.11`, updated active pinned docs (`README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`, `docs/research/README.md`), synced all 21 `.agents/` controller assets, and pinned `TRUSTED_CONTROLLER_SHA`.

## [0.5.10] - 2026-12-22
### Fixed
- **`T001` Acceptance Baseline, Independent Semantic Review & Single-Pass Consistency (`U6M8-C1`)**: Resolved the conflict between `T001` creating `ACCEPTANCE.json` and single-pass `DONE` settlement. When `T001` scopes `ACCEPTANCE.json`, missing or invalid `ACCEPTANCE.json` (or missing numbered `GOAL.md` clauses) is now rejected before any state mutation (`MISSING_ACCEPTANCE_BASELINE`) across `deliver-result`, `check`, and `verify-diff`, closing the bypass where omitting `ACCEPTANCE.json` allowed `T001 -> DONE`. When `T001` creates or modifies `ACCEPTANCE.json` or `GOAL.md`, `cmd_deliver_result` cleanly settles `T001` to `IN_REVIEW` (matching `_baseline_transition` with zero conflict) so an independent reviewer approves the authored baseline before unlocking implementation tasks; an unchanged pre-existing valid baseline still allows fresh independent single-pass `DONE`.
- **`T998` Discovery -> `plan_updates` -> Remediation -> Re-Verify -> Re-Convergence Closed Loop (`U6M8-C2`)**: Fixed premature `T998 -> DONE` after submitting remediation `plan_updates`. `_apply_plan_updates()` now always wires non-release appended tasks into `T998.depends_on`, resets `DONE`/`IN_REVIEW` `T998` to `TODO`, and keeps `T999` dependent on `T998`; `cmd_deliver_result()` keeps `T998` at `TODO` (`reconvergence_required: true`, `action: "plan_update"`) whenever remediation tasks are appended or unmet dependencies exist, ensuring `T999` unlocks only after remediation finishes and `T998` re-runs full convergence cleanly. Added hard invariant `PREMATURE_DONE_WITH_UNMET_DEPENDENCY` to `check_invariants()` and `verify_diff()`.

### Added
- **Native CLI Session Continuation & Honest Capability Boundaries (`U6M8-C3`)**: Implemented real native CLI session ID capture and resume argv construction in `runtime/scripts/forge-loop.py` for Codex (`codex exec --json` / `codex exec resume <id> --json`), Claude Code (`claude -p --output-format json` / `claude -p --resume <id> --output-format json`), and OpenCode (`opencode run --format json` / `opencode run --session <id> --format json`) with bounded stdout capture, strict session reset (no resume flags) at evaluation boundaries (`REVIEW`/`T001`/`T998`/`T999`), and automatic `native_session_id` clearing on resume failure. Added per-harness `session_continuation` metadata in `runtime/scripts/forge_lib/config_policy.py` (marking `live_binary_verified: false` until verified on a host with live binaries and `native_cli_resume: false` for DSH), updated `runtime/adapters/local-cli.md`, `runtime/adapters/dsh.md`, `runtime/PROTOCOL.md`, and `docs/ADOPTION-GUIDE.md`, and added 9 positive/negative tests in `tests/unit/test_v0510_targeted_closure.py`.

### Changed
- **`v0.5.10` Targeted Closure Sync (`U6M8-C3`)**: Bumped `VERSION` to `0.5.10`, updated active pinned docs (`README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`, `docs/research/README.md`), synced all 21 `.agents/` controller assets (`66c21e55997bc00bb26c01b547ad0c46d1aabf18`), and pinned `TRUSTED_CONTROLLER_SHA`.

## [0.5.9] - 2026-12-22
### Fixed
- **Protocol Reliability & Autonomous Closure (`U6M7-C1`)**: Enforced a single authoritative review verdict across `PROGRESS.jsonl`, `TASKS.yaml`, lease, commit, and downstream clone claims (strict `type(...) is bool` for `required_obligations_passed`, non-default blank `verdict` in `result_template`, blocking P0/P1 or `required_obligations_passed=False` never marking `DONE` even if `verdict: "APPROVE"`, and `CONTRADICTORY_REVIEW_VERDICT` detection in `check` and `verify-diff`). Switched fresh `templates/install.sh` installs to unified v0.5 state (`.agents/coordination.json` + `.agents/goals/`, zero legacy `halted` deadlock) while preserving legacy v0.4 upgrades, added `proto.py activate-goal`, atomic `driver-settle` protocol rollback on commit-hook failure, stopped `VERIFY_CMD_FAILED` from self-triggering `WORKER_STATE_TAMPERED`, bounded staging to `write_scope` + tracked changes (excluding out-of-scope untracked files), aligned post-lock `worker_prompt` `Base SHA` with `result_template.base_sha`, and improved `forge(...)` settlement commit messages.
- **Cross-Task Independence & Meta-Task Integrity (`U6M7-C1`, `U6M7-C4`)**: Added shared `_is_owner_independent_for_meta_task()` enforced in both `cmd_deliver_result()` and `verify_diff()` so `T000`/product authors cannot single-pass self-approve `T001`/`T998`/`T999`, while preserving single-pass sign-off for genuinely independent sessions and `T999` `READY_FOR_REVIEW -> IN_REVIEW` backward compatibility.

### Added
- **`forge-loop.py` Orchestration & Harness Adaptation (`U6M7-C2`)**: Migrated core loop orchestration from `runtime/scripts/forge-loop.sh` into `runtime/scripts/forge-loop.py` (registered in `runtime/manifest.json` alongside a thin POSIX `forge-loop.sh` wrapper) reusing `proto.py` and `forge_lib` directly with zero second controller. Added pre-claim `preflight_harness()` (eliminating DSH `WAIT_ACTIVE_LEASE` leaks when `FORGE_HARNESS_CMD` is unset), lock-free signal handling + process-group timeout cleanup (`unknown_timeout` lease release without incrementing logic `fail_count`), bounded same-role `IMPLEMENT`/`REWORK` session reuse with fresh independent evaluation boundaries (`REVIEW`/`T001`/`T998`/`T999`), and honest capability separation (`forge_protocol_ready`, `project_ci_configured`, native CLI vs `FORGE_HARNESS_CMD` vs external platform automation).
- **Dynamic Plan Remediation & 4D Quality Governance (`U6M7-C3`)**: Added Driver-validated `plan_updates` in `T001`/`T998` delivery envelopes and `proto.py plan-update` backed by `coordination.bump_plan_revision` (validating DAG acyclicity, duplicate IDs, and `T998`/`T999` auto-wiring), and aligned `runtime/skills/autodev-protocol/SKILL.md`, `runtime/PROTOCOL.md`, `runtime/adapters/dsh.md`, `runtime/adapters/local-cli.md`, and `docs/ADOPTION-GUIDE.md` around continuous Goal-level cognition, 4D engineering quality, and defect-vs-preference triage.
- **Engineering Economics & `v0.5.9` Regression Matrix (`U6M7-C4`)**: Added `--allow-pending-release-task` on `check --require-release` for pre-`T999` checks, `T998` stale-receipt surfacing, and 21 positive/negative regression tests in `tests/unit/test_v059_reliability_and_loop.py` covering bare-Git multi-clone verdict enforcement, fresh unified install + legacy preservation, `forge-loop.py` preflight/session reuse/timeout recovery, and autonomous defect discovery -> `plan_updates` -> rework -> re-verify -> independent pass.

### Changed
- **`v0.5.9` Release Sync (`U6M7-C4`)**: Bumped `VERSION` to `0.5.9`, updated active pinned docs (`README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`, `docs/research/README.md`), synced all 21 `.agents/` controller assets (`262161d0804d9e1d891c2b2079f920b5c223268b`, including `.agents/scripts/forge-loop.py`), and pinned `TRUSTED_CONTROLLER_SHA`.

## [0.5.8] - 2026-12-16
### Fixed
- **Delivery-Fact Verification in `complete-release` (`U6M6-C1`)**: Hardened `proto.py complete-release` to verify actual delivery on the hosting authority's `default_branch` (reusing `hosting.detect_git_authority`, explicit refspec fetch with fail-closed `DELIVERY_FETCH_FAILED`, strict `--merge-sha` ancestry check `MERGE_SHA_NOT_ON_DEFAULT_BRANCH`, `candidate` ancestry or `product_tree_digest` + `goal_id`-matched accepted `RELEASE.json` verification, and `acceptance_mode == "none"` `.agents/`-only bypass protection), rejecting undelivered releases with `DELIVERY_NOT_CONFIRMED`.
- **Fail-Closed `run-verify` Reuse & Exact Provenance (`U6M6-C2`)**: Tightened `cmd_run_verify` default receipt reuse to fail closed unless the task explicitly declares `verify_deterministic: true` / `deterministic: true` and has no disqualifiers (blocking `T001`/`T998`/`T999`, `independent: true`, `node_requirement`, real/target/live environments, `EXPERIENTIAL_OBLIGATION_KINDS` in task or mapped `ACCEPTANCE.json` obligations, and chained reuse), while accurately preserving original `owner`, `executed_at`, `fencing_token`, and full provenance metadata (`reused_from_task`, `reused_from_receipt`, `reused_from_receipt_sha256`, `reused_at`, `reused_by`, `reused_fencing_token`, `original_head_sha`, `original_execution_source`, `reuse_basis`) across both unified and legacy `validate_verify_receipt`.
- **Narrow CI Template Skip Scope & Doc Alignment (`U6M6-C3`)**: Restricted `project-tests` skipping in `templates/.github/workflows/ci.yml` strictly to explicit coordination/administrative state paths (never skipping on `.agents/scripts/**`, `.agents/config.json`, `.agents/controller-version.json`, `PROTOCOL.md`, `PLAYBOOK.md`, `GOAL.md`, `ACCEPTANCE.json`, or `RELEASE.json`), and aligned `paths-ignore`, `runtime/PROTOCOL.md`, and `docs/ADOPTION-GUIDE.md` with actual trigger behavior.

### Changed
- **`v0.5.8` Release Sync (`U6M6-C3`)**: Added `tests/unit/test_v058_closure_hardening.py`, bumped `VERSION` to `0.5.8`, synced all 20 `.agents/` controller assets (`034deb1ac3e943e5fa02bb0718d5de968a9873a7`), and pinned `TRUSTED_CONTROLLER_SHA`.

## [0.5.7] - 2026-12-16
### Added
- **Low-Friction Compound Driver CLI & Delivery Envelope (`U6M5-C1`)**: Added deterministic `proto.py driver-begin` and `proto.py driver-settle` reusing existing dispatch/lock/deliver-result/verify-diff semantics (with CAS push rollback and atomic expired-lease `TASKS.yaml` staging) to cut per-slice round-trips without restricting `forge-loop.sh` or other modes; inlined concrete `result_template` in `dispatch`/`driver-begin` and improved `validate_worker_delivery` diagnostics (`role` vs `delivery_type`).
- **Protected Release Closure & Multi-Branch Integration (`U6M5-C2`)**: Added `proto.py complete-release` transitioning legacy `lock.json` to `completed` and unified goal status to `COMPLETED` after `check --require-release` passes, plus `integration_branches` list in `.agents/config.json` and local non-tracked override (`FORGE_INTEGRATION_BRANCH` / `git config forge.integrationBranch`).
- **Controlled Verification Economy & Layered Reference CI (`U6M5-C3`)**: Added same-candidate identical-`verify_cmd` receipt reuse in `cmd_run_verify` (`reused_from_task`, opt-out via `--no-reuse`), extended `_conservative_incremental_reuse_holds` for unreferenced `doc_only_globs` on non-hygiene product tasks while keeping full `compute_product_tree_digest` integrity, and layered `templates/.github/workflows/ci.yml` (`protocol-gate` on all pushes/PRs, `project-tests` on product changes and formal candidates).

### Fixed
- **Relative `repo_root` Evidence Verification & `T999` Bootstrap Closure (`U6M5-C1`, `U6M5-C2`)**: Fixed relative `Path('.')` false-positive failure in `coordination.verify_evidence_artifact` while preserving symlink escape protection; included `{goal_rel}/RELEASE.json` in default `T999` `write_scope` (plus legacy empty-`write_scope` `RELEASE.json`-only allowance) and validated `verify-T999.json` via `candidate` ancestor-of `receipt.head_sha` + matching `product_tree_digest` (enforcing `head_sha_valid` in unified state).

### Changed
- **Capability-Based Adapter/Skill Guidance & `v0.5.7` Release Sync (`U6M5-C1`, `U6M5-C3`)**: Aligned `runtime/skills/autodev-protocol/SKILL.md`, `runtime/adapters/gemini-task-sandbox.md`, `runtime/PROTOCOL.md`, and `docs/ADOPTION-GUIDE.md` around capability characteristics rather than Harness brand lock-in, recorded Recteon G3 7-item attribution and real verification evidence, bumped `VERSION` to `0.5.7`, synced all 20 `.agents/` controller assets (`67c3cd87ab8f55adf7f6fee00ccc10e3d80546df`), and pinned `TRUSTED_CONTROLLER_SHA`.

## [0.5.6] - 2026-12-15
### Fixed
- **Clause-Bound Evidence–Obligation Association & Zero NLP Keyword Guessing (`U6M4-C1`)**: Tightened `_has_non_hygiene_supporting_verify_receipt` in `runtime/scripts/proto.py` to enforce existing `TASKS.yaml` `clauses` / `ACCEPTANCE.json` `refines` associations (blocking unrelated product verify receipts from substituting for another obligation, while allowing subsuming non-hygiene `T998` receipts and preserving legacy backward compatibility). Removed the natural-language `_HYGIENE_EXEMPT_PRODUCT_KEYWORDS` heuristic from `_obligation_only_requires_hygiene` in favor of structured task-clause association or explicit `verification_scope: "hygiene"`.
- **Session Lifecycle Alignment (`U6M4-C2`)**: Resolved the contradiction between `runtime/skills/autodev-protocol/SKILL.md` Priority 2 (previously mandating a fresh SubAgent per slice) and `execution_contract.session_policy`, aligning `SKILL.md`, `runtime/adapters/gemini-task-sandbox.md`, and `runtime/PROTOCOL.md` to reuse active same-role `IMPLEMENT`/`REWORK` sessions via native Harness continuation while strictly enforcing fresh independent sessions and distinct `worker_owner` at `T001`/`REVIEW`/`T998`/`T999` boundaries.

### Changed
- **Evidence Grade Calibration & `v0.5.6` Maintenance Closure (`U6M4-C2`, `U6M4-C3`)**: Added the 4-grade Evidence Grades & Observation Boundaries rubric in `runtime/RELEASE-ACCEPTANCE.md` (distinguishing Directed Review Replay, Unprompted Autonomous Discovery, End-to-End Engineering Loop, and Controlled Comparative Experiment, and explicitly noting that stronger prompt wording alone does not equal proven intelligence gain), calibrated `U6M3`'s Agateon G11 validation in `docs/research/README.md` as a hint-free directed review replay without modifying `.agents/archive/**`, added `tests/unit/test_v056_maintenance_closure.py`, bumped `VERSION` to `0.5.6`, synced all 20 `.agents/` controller assets (`25735533a597be63cf638795079826477f85df56`), and pinned `TRUSTED_CONTROLLER_SHA`.

## [0.5.5] - 2026-12-14
### Added
- **Full Professional Contract Delivery & Stage-Specific Engineering Duties (`U6M3-C2`)**: Extended `runtime/scripts/forge_lib/auto_exec.py` and `runtime/scripts/proto.py` to deliver full `ROLE_QUALITY_OBLIGATIONS` body text (fixing title-only truncation in `worker_prompt`), stage-specific duties (`stage_obligations` for `T001`, `IMPLEMENT`, `REVIEW`, `T998`, `T999`), parsed Goal title/anti-goals context (`_extract_goal_context`), and explicit `verify_cmd` across all serial, parallel, and native CLI Harness paths (`runtime/scripts/forge-loop.sh` via `FORGE_EXECUTION_CONTRACT_FILE` with guaranteed cleanup).
- **Decoupled Session Lifecycle Policy (`U6M3-C3`)**: Added `build_session_policy` and `execution_contract.session_policy` in `auto_exec.py`, decoupling bounded same-role `IMPLEMENT`/`REWORK` session continuity and graceful platform turn/quota handoff from strict fresh-session, distinct-`worker_owner` evaluation boundaries (`T001`/`REVIEW`/`T998`/`T999`), and aligned `runtime/skills/autodev-protocol/SKILL.md`, `runtime/PROTOCOL.md`, `runtime/RELEASE-ACCEPTANCE.md`, and `runtime/TEMPLATES.md`.
- **Forensic Attribution & Hint-Free Blind Defect Replay (`U6M3-C4`)**: Grounded `v0.5.5` in real Agateon G11 commits (`a8617a6`, `2069275`, `e6ccb9a`) in `.agents/goals/U6M3/evidence/agateon-g11-forensic-attribution.md`, added deterministic regression suite `tests/unit/test_v055_engineering_fulfillment.py`, and validated hint-free blind defect replay against `a8617a6` in `.agents/goals/U6M3/evidence/blind-defect-replay-report.md`.

### Fixed
- **Verification Scope & Hygiene-Receipt Anti-Substitution (`U6M3-C1`)**: Removed blind `has_t998_receipt` digest relaxation in `proto.py check_release`, classified hygiene/meta verification commands (`is_hygiene_or_meta_verify_cmd`, `verify_cmd_subsumes`) with shell-wrapper hardening, blocked hygiene-only `verify-*.json` receipts from substituting for `REQUIRED TARGET` product obligations in `RELEASE.json` while preserving conservative scoped incremental reuse, and updated `init-goal` `T998` default verification guidance.

### Changed
- **`v0.5.5` Versioning, Controller Promotion & Release Docs (`U6M3-C4`)**: Bumped `VERSION` to `0.5.5`, synced root `.agents/` controller with `runtime/` (`835e6e5e6f139cbbcb9370fa59e06b036376bea1`), pinned `TRUSTED_CONTROLLER_SHA`, updated active pinned release references (`README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`, `docs/research/README.md`), and kept `coordination.py` and `docs/research/v0.5-unified-product-architecture.md` at `0`-line diff.

## [0.5.4] - 2026-12-14
### Added
- **Parallel Driver–Worker Contract Parity & Anti-Bypass (`U6M2-C1`)**: Extended `proto.py deliver-result` with `--unit-mode`, `--goal-id`, and `--task-id` (validating per-work-unit leases in `.agents/coordination.json` with identical authoritative-state anti-tampering, `validate_worker_delivery`, real `verify_cmd` receipt generation, authoritative artifact publishing, and `IMPLEMENT -> IN_REVIEW` / independent `REVIEW -> DONE` state transitions) and enforced mandatory Driver-owned settlement across `runtime/scripts/forge-loop.sh`'s `parallel_worktree` path.
- **Per-Work-Unit Lease Release & Parallel Reliability (`U6M2-C2`)**: Added `coordination.release_work_unit` and `proto.py release-unit` (idempotent, remote non-force CAS push with bounded retries), applied uniform `timeout --signal=TERM --kill-after=5` across all parallel native harnesses (`codex`, `claude`, `opencode`, `FORGE_HARNESS_CMD`), hardened `cleanup_parallel_worktrees` to terminate worker subshells and child processes before worktree removal, and added automatic unit lease release with classified parallel batch exit codes (`UNKNOWN_TIMEOUT` `124`, `NO_PROGRESS` `4`, `HARNESS_FAILED`).

### Fixed
- **U6M1 Maintenance Closure & Conservative Verification Reuse (`U6M1-C1`–`U6M1-C3`)**: Includes `U6M1` real bounded parallel worktree execution across multi-Goal / `artifact_deps` DAGs with clean serial degradation, conservative cross-module static import and shared fixture (`__init__.py`/`conftest.py`) safety in scoped `verification_input_digest` (preserving the conservative reuse boundary), and unified-state path convergence in `runtime/TEMPLATES.md` and `runtime/RELEASE-ACCEPTANCE.md`.

### Changed
- **`v0.5.4` Versioning, Controller Sync & Release Docs (`U6M2-C3`)**: Bumped `VERSION` to `0.5.4`, synced root `.agents/` controller with `runtime/`, updated active pinned release references (`README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`, `docs/research/README.md`), and preserved historical `v0.5.3` records and immutable `docs/research/v0.5-unified-product-architecture.md`.

## [0.5.3] - 2026-12-13
### Added
- **Scoped `verification_input_digest` & Smart Concurrency Admission (`U6-C4`)**: Added path-scoped `verification_input_digest` with disjoint sibling reuse (`scoped_disjoint`) while hard-blocking overlapping or shared-contract drift (`VERIFICATION_DIGEST_DRIFT`), plus `recommend_execution_mode` (`proto.py recommend-mode --json`) and reduced per-unit Git CAS overhead (verified at `1.30x` parallel speedup over serial on the zero-sleep 3-task benchmark, vs `0.85x` in `v0.5.2`).
- **Self-Contained `next_action` Discovery & Real-Host Practice Evidence (`U6-C3`, `U6-C5`)**: Added self-contained `next_action` (`recommended_command`, `mode`, `reason`) across `proto.py status --json`, `project-decide --json`, and `dispatch --json`, and recorded real-host (`agateon/agateon`, `randomgitsrc/recteon`) upgrade/mode-switch practice and Forge `v0.5.3` vs. Native Harness comparable validation in `.agents/goals/U6/evidence/u6-real-host-and-harness-comparison.md`.

### Fixed
- **Unified-Layout Lifecycle Closure & Controller Metadata Refresh (`U6-C1`)**: Converged `proto.py archive`, `init-goal`, `verify-history`/`verify-diff`, and `T999` `deliver-result` onto unified `.agents/coordination.json` + `.agents/goals/<goal_id>/` without recreating legacy `.agents/lock.json` or `.agents/current/`, and fixed `templates/install.sh` to refresh `controller_version`, `controller_sha`, `controller_ref`, `notes`, and `assets` in `.agents/controller-version.json` on upgrade.

### Changed
- **Multi-Mode Execution Convergence & Entrypoint Alignment (`U6-C2`, `U6-C3`, `U6-C6`)**: Converged `runtime/scripts/forge-loop.sh` onto unified state with interrupt lease release, `--max-iterations`, and `STOP_REVOKED`, wired multi-goal selection, `artifact_deps`, and `orchestration_context` into `proto.py dispatch`, and aligned `runtime/skills/autodev-protocol/SKILL.md`, `runtime/adapters/gemini-task-sandbox.md`, and `templates/` onto unified `v0.5.3` state and repo-local `.tmp/commit_msg.txt`.

## [0.5.2] - 2026-12-12
### Added
- **Multi-Independent-Goal & Shared `umbrella_ref` Auto-Continuation (`U5-C3`)**: Added `proto.py register-goal` and `proto.py next-multigoal` (`--umbrella-ref`) in `runtime/scripts/forge_lib/coordination.py` and `runtime/scripts/proto.py` to manage multiple concurrent independent Goals and shared-umbrella member Goals on the single unified `.agents/coordination.json` without state migration, respecting `max_concurrency`, per-unit leases, `artifact_deps`, and `frozen_units`.
- **Umbrella Top-Level Acceptance Gate (`U5-C3`)**: Added `proto.py check-umbrella` and `proto.py record-umbrella-acceptance`, rejecting incomplete member Goals/obligations (`UMBRELLA_OBLIGATION_INCOMPLETE`) and unverified integrated candidates (`UMBRELLA_INTEGRATED_CANDIDATE_MISSING`) before allowing umbrella-level acceptance.
- **Anti-Piggyback Release Gate & Clean Candidate Extraction (`U5-C4`)**: Added `proto.py check-release-gate` (`check_release_piggyback`) and `prepare_clean_release_candidate`, hard-rejecting shared integration branches carrying unaccepted Goal commits with `UNACCEPTED_GOAL_PIGGYBACK` (both explicit `--branch-goals` and Git ancestry inference) and requiring re-verification (`CANDIDATE_REVERIFICATION_REQUIRED`) on extracted clean candidate branches.
- **Real-Host `U5-C1`–`U5-C6` Closed-Loop Regression, Attribution Economics & `v0.4.8 -> v0.5.2` Upgrade/Rollback Convergence (`U5-C1`, `U5-C2`, `U5-C5`, `U5-C6`)**: Extended `tests/unit/test_v052_multigoal_and_convergence.py` with end-to-end `v0.4.8 -> v0.5.2` upgrade/`migrate-v05`/full-CLI-surface/rollback verification, deterministic precipitation of real `U5` dogfooding counterexamples, and `v0.5` baseline immutability checks, alongside real-host closed-loop and serial-vs-parallel benchmark evidence in `.agents/goals/U5/evidence/`.

### Changed
- **`v0.5.2` Versioning & Docs Convergence (`U5-C6`)**: Bumped `VERSION` to `0.5.2`, updated pinned release references in `README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`, and `docs/research/README.md`, and documented `v0.5.2` multi-goal, umbrella acceptance, and anti-piggyback release gate commands across `runtime/PROTOCOL.md`, `runtime/RELEASE-ACCEPTANCE.md`, and `runtime/skills/autodev-protocol/SKILL.md`.

## [0.5.1] - 2026-12-12
### Added
- **Bounded Same-Goal Concurrency, Per-Work-Unit Leases & Artifact-Driven DAG (`U5-C3`, `U5-C4`)**: Added `proto.py claim-unit`, `renew-lease`, `seal-unit`, `publish-artifact`, `invalidate-artifact`, and `plan-revision` in `runtime/scripts/forge_lib/coordination.py` and `runtime/scripts/proto.py` supporting `max_concurrency > 1` parallel work-unit claims, mutex resource isolation, cross-edge (`depends_on` + `artifact_deps`) DAG cycle rejection (`DAG_CYCLE_DETECTED`), early downstream release on authoritatively verified artifacts, atomic upstream invalidation freeze (`UPSTREAM_ARTIFACT_INVALIDATED`), and controlled `plan_revision` invalidation of older seals (`STALE_PLAN_REVISION`).
- **Optimistic Prepare + `verification_input_digest` CAS, Bounded Fair Ordering, Crash Recovery & Conflict Degradation (`U5-C4`)**: Added `proto.py integrate-unit`, `confirm-tx`, and `classify-conflict` implementing deterministic verification reuse on unrelated coordination churn vs. hard rejection on product/contract drift (`VERIFICATION_DIGEST_DRIFT`), head-of-line bounded fair CAS ordering (`FAIRNESS_YIELD`), `committed_tx_ids` lost-confirmation crash recovery (`ALREADY_COMMITTED` with zero duplicate merges), and disjoint-file shared-contract semantic conflict classification (`SHARED_CONTRACT_SEMANTIC_CONFLICT`) with automatic serial degradation (`max_concurrency -> 1`, `REPEATED_IDENTICAL_CONFLICT`).
- **Real Multi-Worktree Bare-Git Concurrent Stress & Counterexample Suite (`U5-C3`, `U5-C4`)**: Extended `tests/unit/test_v051_concurrency_and_dag.py` with a real `git init --bare` + `git worktree add` multi-worktree concurrent stress test verifying true wall-clock overlap across isolated worktrees, early release of a 3rd worker via `artifact_deps`, and all negative counterexamples deterministically.

### Fixed
- **Unified-Layout Full Lifecycle Regression (`U5-C3`, `U5-C5`)**: Resolved the Stage 1 dogfooding defect so `status`, `next`, `dispatch`, `project-decide`, `lock`, `deliver-result`, `record-review`, `run-verify`, `unlock`, `verify-diff`, and `check` run end-to-end on unified `.agents/coordination.json` + `.agents/goals/<goal_id>/` without ever recreating `.agents/lock.json` or `.agents/current/`.

### Changed
- **`v0.5.1` Versioning & Docs Convergence (`U5-C6`)**: Bumped `VERSION` to `0.5.1`, updated pinned release references in `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md`, and documented `v0.5.1` concurrency/DAG/CAS CLI commands across `runtime/PROTOCOL.md`, `runtime/RELEASE-ACCEPTANCE.md`, and `runtime/skills/autodev-protocol/SKILL.md`.

## [0.5.0] - 2026-12-12
### Added
- **Unified Authoritative State & Zero-Dual-State Migration (`U5-C3`, `proto.py migrate-v05`)**: Added `runtime/scripts/forge_lib/coordination.py` (registered 20/20 in `runtime/manifest.json`) supporting one-time idempotent migration from legacy `.agents/current/` + `.agents/lock.json` to `.agents/coordination.json` + `.agents/goals/<goal_id>/` (default `max_concurrency: 1`), dual-state detection (`DUAL_STATE_DETECTED`), and authoritative-state tamper guards across `auto_exec.py`, `connector_turn.py`, and `hygiene_check.py`.
- **Six-Tuple Trusted Identity, `verification-digest` & Out-of-Band Source Verification (`U5-C2`)**: Added `proto.py verification-digest` (deterministic evidence reuse on coordination-only churn vs. fresh observation for product drift or non-deterministic/experiential obligations) and hardened `templates/install.sh` with `--expected-manifest-sha256` and `_verify_trusted_source_identity` (closing `DIRTY_SOURCE_ACCEPTED` across Git trees and offline bundles with zero target residue).
- **Multi-Party Capability Ensemble, Dual-Phase External Artifact Verification, Isolated Run Handles & Adaptive Circuit Breaker (`U5-C1`, `U5-C2`, `U5-C4`, `U5-C5`)**: Added `proto.py check-ensemble`, `proto.py verify-artifact`, `proto.py record-run-handle` / `list-run-handles` (under `.agents/research/run-handles/` with zero write lease and auto-PR branch prefix guard), `proto.py check-breaker` (progress-aware breaker with no fixed round cap), and `KICKOFF_REVIEW_REQUIRED` / authority obligation inheritance enforcement on `proto.py init-goal`.

### Fixed
- **`.tmp/` Parent-`.git` Leak in `templates/install.sh` (`U5-C2`, `U5-C6`)**: Restricted Git repository detection in `templates/install.sh` to exact `git rev-parse --show-toplevel == source_root` resolution so non-Git offline bundles placed inside a Git repository subdirectory (such as `.tmp/` during `pytest --basetemp=.tmp/...`) never inherit parent HEAD.
- **Research Index Hygiene (`docs/research/README.md`)**: Linked `consolidation-provenance.md` and `experiments/README.md` cleanly and removed stale cleanup phrasing.

### Changed
- **Concise Natural Entrypoints & `v0.5.0` Docs Convergence (`U5-C6`)**: Aligned root `AGENTS.md`, `templates/AGENTS.md`, and `templates/CLAUDE.md` (<= 12 lines each) with the one-line Forge natural entrypoint (`integration_branch` + `proto.py project-decide --json` / `status` + `SKILL.md`), preserved `.agents/coordination.json` and `.agents/goals/` on `install.sh` upgrades, and converged `README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`, `runtime/PROTOCOL.md`, `runtime/RELEASE-ACCEPTANCE.md`, and `runtime/skills/autodev-protocol/SKILL.md` for `v0.5.0`.

## [0.4.8] - 2026-12-12
### Fixed
- **Immutable Verified SHA Integration (`proto.py integrate-bare`)**: Passed the resolved immutable 40-char `source_sha` (instead of mutable `source_ref`) into `controlled_bare_integrate` and verified `confirmed_sha == source_sha` (`IMMUTABLE_SHA_MISMATCH`), closing the TOCTOU window between content-binding verification and `git update-ref`.

### Changed
- **Promoted Live GitHub Connector Trusted-Tx Evidence (Run `48972221201`)**: Recorded end-to-end verification on the promoted `v0.4.7` controller (`c72c9ce`, `aa94674`) — staging `forge/connector/work/v047-live-tx` (`79bf86d3`) -> low-privilege `protocol-gate`/`unit-tests`/`connector-seal` (`ci.trusted` receipt `77d06f999eaa`) -> high-privilege `trusted-tx-writeback` (`Forge Trusted Executor` commit `cf00a761` on `dev/auto-dev`, archived in `F11`).
- **CI Guardrails & Docs Hygiene**: Added explicit `timeout-minutes` bounds to all jobs in `.github/workflows/ci.yml` and `.github/workflows/auto-pr.yml`, aligned pinned release install docs (`README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`) to `v0.4.8`, and cleaned up superseded temporary dev/staging branches while preserving `research/*` branches.

## [0.4.7] - 2026-12-12
### Fixed
- **Strict Bare Git & Gitea Candidate Content Binding (`F10-C1`)**: Enforced `product_tree_digest` validation, release-seal allowlist checks, and `RELEASE.json` matching across Bare Git (`integrate-bare`) and Gitea (`integrate-gitea`) integration paths.
- **Live GitHub Connector CI/CAS Gaps (`F10-C2`)**: Passed `--repo-root .` on all four `connector_turn.py` invocations in `.github/workflows/ci.yml` and `templates/.github/workflows/ci.yml`, added cached `pytest`/`pytest-xdist` setup to `.github/workflows/ci.yml`'s low-privilege `connector-seal` job, updated `connector_turn.py` `--repo-root` default resolution to fall back to `Path.cwd()` when extracted outside a `.git` checkout, and silently propagated local `http.*.extraheader` Git config into `apply_cas`'s temporary push clone without leaking credentials.

## [0.4.6] - 2026-12-12
### Added
- **Connector Structured Delivery & Tamper Rejection (`F9-C4`, `I-C4`)**: Added `.agents/connector-result.json` structured delivery handling to `runtime/scripts/connector_turn.py` with authoritative-state tamper rejection so Connector Workers follow the same Driver–Worker delivery boundary without directly mutating authoritative protocol state.
- **Unified Native Harness Driver–Worker Contract (`F9-C4`, `I-C4`)**: Added `proto.py dispatch --driver-managed` and unified `runtime/scripts/forge-loop.sh` (`run_harness_cmd`) across `codex`, `claude`, `opencode`, and custom `FORGE_HARNESS_CMD` so all native Harnesses receive shared `FORGE_*` delivery environment variables, `--driver-managed` prompts, `--harness-timeout` bounded `UNKNOWN_TIMEOUT` lifecycle control, and authoritative-state tamper restoration on `driver_release_lock`.
- **Bare Git & Gitea Unified Lifecycle Integration (`F9-C1`, `F9-C2`, `F9-C3`)**: Integrated Bare Git (`proto.py setup-bare-guard`, RELEASE/policy-gated `proto.py integrate-bare`) and Gitea (`proto.py discover-inputs`, idempotent `proto.py execute-writeback`, and RELEASE/policy-gated `proto.py integrate-gitea` with async merge-check 405 retry) directly into the unified Forge lifecycle across `runtime/scripts/forge_lib/hosting.py`, `runtime/scripts/forge_lib/auto_exec.py`, and `runtime/scripts/proto.py`.

### Fixed
- **Trusted Transaction Permission Boundary (`F9-C2`, `I-C2`)**: Enforced strict low-privilege `connector-seal` (read-only candidate validation using trusted sibling `proto.py`/`hygiene_check.py` self-invocation, emitting a sealed JSON artifact via `connector_turn.py seal --output-json`) → high-privilege `trusted-tx-writeback` (running exclusively on the pinned default-branch trusted controller via `connector_turn.py apply-cas --sealed-payload` with expected-head CAS and zero candidate code, candidate controller, or candidate `verify_cmd` execution) across `runtime/scripts/connector_turn.py`, `.github/workflows/ci.yml`, and `templates/.github/workflows/ci.yml`.
- **Isolated Git Environment in Hosting-Neutrality Tests (`F9-C1`, `F9-C2`)**: Isolated Git identity and environment variables in `tests/unit/test_v045_hosting_neutrality.py` so bare Git and Gitea lifecycle tests run deterministically without host environment leakage.

### Changed
- **Research Index Unification, Honest `I-C1`–`I-C4` Evidence & Documentation Convergence (`F9-C1`–`F9-C4`)**: Unified `docs/research/README.md` and `docs/research/v0.4.5-unified-runtime-architecture.md` status tracking (`v0.4.5` released at `b82dc46` / controller `d5d8ea3` / `F8` archived; `v0.4.6` Goal `F9` maintenance closure explicitly retaining unobservable cloud approval UI limitations), and aligned `README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`, `runtime/PROTOCOL.md`, and `runtime/RELEASE-ACCEPTANCE.md` for `v0.4.6`.

## [0.4.5] - 2026-12-12
### Added
- **Driver-Worker Control Inversion & `deliver-result` Settlement Contract (`F8-C4`)**: Added `proto.py deliver-result` and `forge-loop.sh --driver-managed` so the Driver owns pre-claim CAS (`proto.py lock`), spawns isolated Workers restricted to product/test edits emitting structured delivery JSON (`FORGE_RESULT_FILE`), and settles authoritative state (`TASKS.yaml`, `PROGRESS.jsonl`, `HANDOFF.md`, `lock.json`, `RELEASE.json`) deterministically while checking committed-state tampering, rejecting stale epochs, and safely unlocking on delivery failures.
- **Independent Trusted Transaction Executor & `GITHUB_TOKEN`-Only Split Workflows (`F8-C2`)**: Extended `runtime/scripts/connector_turn.py` with `propose`, `apply-cas`, and `reconcile` trusted transaction execution (with idempotent replay and negative guards), and converged CI and Auto-PR workflows (`.github/workflows/ci.yml`, `.github/workflows/auto-pr.yml`, and `templates/.github/workflows/`) onto `GITHUB_TOKEN`-only split verification and seal/merge boundaries.
- **Hosting Neutrality, Bare Git Authority & Real Gitea 1.23.7 Adapter (`F8-C1`, `F8-C2`)**: Added `runtime/scripts/forge_lib/hosting.py` (registered 19/19 in `runtime/manifest.json`) providing `detect_git_authority`, `install_bare_receive_hook`, `controlled_bare_integrate`, and `GiteaClient`, wired `proto.py inspect-authority --json`, and verified bare Git 2-node contention/receive-hook/atomic `update-ref` integration plus real Gitea 1.23.7 end-to-end Issue → PR → Status → Independent Review → Merge → Idempotent Writeback.
- **Air-Gapped Offline Install & Bounded `UNKNOWN_TIMEOUT` Recovery (`F8-C3`, `F8-C4`)**: Hardened `templates/install.sh` with `--offline`, `--source-dir`, `--expected-sha`, and offline `bundle-meta.json` validation (zero public network fallback and staged atomic rollback on failure), and added `--harness-timeout` bounded `UNKNOWN_TIMEOUT` non-logic recovery to `runtime/scripts/forge-loop.sh` (verified under `unshare -rn` network isolation and a real offline `Qwen2.5-Coder-1.5B` implement+review loop).

### Changed
- **Platform-Neutral Dispatch, Asset Convergence & Release Docs (`F8-C1`–`F8-C4`)**: Removed `gemini-task-sandbox` hardcoding from `runtime/scripts/proto.py`, aligned runtime assets (`SKILL.md`, `TEMPLATES.md`, `adapters/README.md`, `adapters/gemini-task-sandbox.md`, `adapters/local-cli.md`, `adapters/connector-3d.md`), and converged `runtime/PROTOCOL.md`, `runtime/RELEASE-ACCEPTANCE.md`, `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md` for `v0.4.5`.

## [0.4.4] - 2026-12-12
### Changed
- **Dual-Job Parallel CI & Strict Contract Hygiene (`.github/workflows/ci.yml`, `.github/workflows/auto-pr.yml`)**: Split Forge CI into parallel `protocol-gate` (pure Python 3.11 stdlib, zero `pip install`, enforcing `hygiene_check.py --strict-contracts`) and `unit-tests` (cached `pip` environment + `pytest -q -n auto --dist worksteal`), plus a gated `connector-seal` job depending on both; aligned `auto-pr.yml` `REQUIRED_JOBS` to `["protocol-gate","unit-tests"]`.
- **Pytest Tiering & Reusable Host Template Fixtures (`pyproject.toml`, `tests/unit/conftest.py`)**: Added root `pyproject.toml` with `--strict-markers` and registered `fast`/`integration`/`contract` markers, plus `tests/unit/conftest.py` auto-classifying pure logic (`pytest -m fast`) vs. Git/install subprocess (`pytest -m integration`) tests and providing a session-cached `installed_host_template` / `clone_installed_host` fixture without dropping any existing test coverage.
- **Documentation Version Alignment**: Updated pinned release install references in `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md` to `v0.4.4`.

## [0.4.3] - 2026-12-12
### Changed
- **Maintenance Release Aligning Published Tag with Promoted Stable Controller**: Publishes the `F7` final-closure hardened `runtime/` implementation as `v0.4.3` so the released Git tag aligns 1-to-1 with the promoted root `.agents/` stable controller and pinned CI `TRUSTED_CONTROLLER_SHA`, while preserving all published version tags (`v0.4.0`, `v0.4.1`, `v0.4.2`) and `.agents/archive/` history intact.
- **Explicit Local `verify_cmd` Receipt Trust Boundary**: Clarified across `runtime/PROTOCOL.md`, `runtime/RELEASE-ACCEPTANCE.md`, and `runtime/skills/autodev-protocol/SKILL.md` that local `verify-<ID>.json` receipts provide **integrity and candidate-binding verification** (blocking omitted flags, stale/subset runs, and accidental or self-reported bypasses) rather than cryptographic execution attestation on an untrusted local host; true execution trustworthiness continues to rely on **trusted CI** (`ci.trusted` / pinned controller gates) and **independent verification**, without adding a signing infrastructure or security subsystem.
- **Documentation Version Alignment**: Updated pinned release install references in `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md` to `v0.4.3`.

### Notes
- **Deferred Real-Host Observations & Design Baseline**: Unproven `Q-C1`–`Q-C4` real-world capability gains and engineering economics observations are carried forward into continuous engineering practice on real host repositories (such as Agateon and Recteon) rather than repetitive self-bootstrap experiments. Future platform-neutral, collaborative engineering, and domain-adaptive design baselines remain preserved without premature implementation.

## [0.4.2] - 2026-12-11
### Added
- **Minimal-Sufficient `execution_contract` & Structured Engineering Quality (`Q-C1` / `F6-C1`)**: Separated minimal-sufficient `authority_files` (omitting unconditional `PROTOCOL.md` load on routine slices) from explicit `context_expansion_triggers` in `runtime/scripts/forge_lib/auto_exec.py` and `runtime/scripts/proto.py`, surfaced Goal `authority_refs`, `bdd_criteria`, and role-tailored `quality_obligations`, slimmed repetitive `worker_prompt` procedural boilerplate with `instruction_bytes`, and added optional non-blocking `quality_dimensions` (`design_boundaries`, `complexity_control`, `four_axis_impact`, `evidence_sufficiency`) to `proto.py record-review`.
- **Agateon S3 (G4) Candidate-Bound `verify_cmd` Execution Proof & Anti-Exemption Hardening (`Q-C3` / `F6-C3`)**: Added `proto.py run-verify`, `compute_product_tree_digest`, and `validate_verify_receipt` (reusing `execution_contract`, `.agents/current/evidence/`, `RELEASE.json`, and trusted CI with no new subsystem) to hard-block completion `unlock` transitions (`IN_REVIEW`/`DONE`) and `check --require-release` on missing, failed, stale, or subset-only `verify_cmd` verification while preserving safe `unlock` on `BLOCKED`/`TODO`/`review_reject`; added explicit `anti_exemption_rule` in `execution_contract` / `worker_prompt` prohibiting unverified verbal sandbox or environment limit exemptions.
- **Observable §6.1 Proxy Metrics (`Q-C4` / `F6-C4`)**: Extended `proto.py metrics --json` (`compute_metrics` / `compute_engineering_cost`) with `observable_proxies` reporting static `instruction_bytes` file proxy vs. `token_usage=UNKNOWN` when hidden, `ineffective_wakes`, deduplicated `rework` vs. `normal_plan_updates`, categorized `manual_interventions`, and effective progress without fabricated savings claims.

### Changed
- **Semantic Convergence & Honest Capability Boundaries (`Q-C2` / `F6-C2`)**: Converged `runtime/scripts/forge_lib/research_evidence.py` and `runtime/scripts/proto.py` so `validate_external_source()` reports explicit unverified-data semantics (`NO_PATTERN_MATCH_UNVERIFIED`, `unmatched_unverified_lines`, `verified_as_fact=false`, `safe_as_security_boundary=false`, `authorization_granted=false`) with benign security-documentation handling, and `evaluate_research_need()` uses non-exclusive advisory semantics (`advisory_only`, `sufficiency_verdict=UNKNOWN`, `code_tests_sufficient=None` for unknown/undeclared/complex artifacts) without expanding static dictionaries.
- **Runtime Documentation & Upgrade/Rollback Convergence (`Q-C1`–`Q-C4`)**: Aligned `runtime/skills/autodev-protocol/SKILL.md`, `runtime/PROTOCOL.md`, `runtime/RELEASE-ACCEPTANCE.md`, `runtime/TEMPLATES.md`, `docs/ADOPTION-GUIDE.md`, `docs/research/README.md`, `README.md`, and `README.zh-CN.md` with `v0.4.2` minimal-sufficient instructions, quality obligations, unverified-data semantics, candidate-bound `verify_cmd` proof, safe-unlock distinction, and anti-exemption rules, and verified isolated `v0.4.1` -> `v0.4.2` upgrade and rollback compatibility.

### Fixed
- **Final-Closure `verify_cmd` Proof Trustworthiness, Git-Ref Candidate Binding & Default-On Gates (`F7-C1` / `F7-C2`)**: Upgraded `compute_product_tree_digest(repo_root, ref=...)` to hash Git refs canonically via `git ls-tree`/`git cat-file --batch`, added `compute_verify_receipt_digest` + `execution_source`/`output_truncated`/`receipt_sha256`/`head_sha` ancestry/lease-owner & fencing checks in `validate_verify_receipt`, made `verify_cmd` execution proof default-on across `proto.py unlock`, `check --require-release`, `verify-diff`, and `verify-history` (closing direct-commit and flag-omission bypasses while preserving safe unlock on `BLOCKED`/`TODO`/`IN_PROGRESS`), and updated `connector_turn.py seal` to emit `ci.trusted` receipts.
- **§4.4 Controlled Write-Boundary Negative Counterexamples (`Q-C3` / `F6-C3`)**: Hardened Native Git (`runtime/scripts/proto.py`) and Connector 3D (`runtime/scripts/connector_turn.py`) controlled write boundaries to hard-reject all 6 deterministic negative counterexamples (including `T998` direct-jump guard, self-approval guard, and Connector 3D `STOP_REVOKED` enforcement) without introducing a second FSM.

## [0.4.1] - 2026-12-11
### Added
- **Engineering Cognition & Composite-Artifact / Network-Boundary Awareness (`F5-C1`)**: Codified cognitive sufficiency checks, composite-artifact quality attribute recognition (`ui`/`visual`/`audio`/`interactive`/`document`/`data`/`performance`/`hardware`), and network/privacy boundary rules across `runtime/skills/autodev-protocol/SKILL.md` and `runtime/PROTOCOL.md`.
- **Verifiable Research Evidence, Change-Driven Invalidation & Evidence/Authorization Separation (`F5-C2`)**: Added `runtime/scripts/forge_lib/research_evidence.py` (registered 18/18 in `runtime/manifest.json`) and `proto.py` CLI subcommands (`record-research`, `check-research-freshness`, `validate-external-source`) implementing traceable `.agents/current/evidence/` records, change-driven invalidation (file digest, dependency version, platform, or counterexample — no arbitrary global TTL), honest offline degradation (`DEGRADED_OFFLINE`), and strict evidence-vs-authorization separation rejecting prompt-injection, unauthorized-command, and exfiltration directives.
- **Single Structured `execution_contract` (`F5-C3`)**: Emitted canonical `execution_contract` (`contract_version`, `action`, `role`, `task_id`, `goal_id`, `fencing_token`, `branch`, `authority_files`, `write_scope`, `verify_cmd`, `git_protocol`, `required_gates`) from `proto.py dispatch --json` (preserving all legacy top-level fields) and aligned `runtime/scripts/forge-loop.sh` (`FORGE_EXECUTION_CONTRACT` / `FORGE_LOCK_MODE`), `SKILL.md`, `TEMPLATES.md`, and `runtime/adapters/README.md`.
- **Observable `engineering_cost` Metrics & Conditional Lock/CAS Evaluation (`F5-C4`)**: Extended `proto.py metrics --json` with observable `engineering_cost` indicators (`runtime_asset_count`, `init_template_count`, `duplicate_authority_points`, `research_evidence`, `execution_overhead`) with zero fabricated savings percentages, and documented evidence-based retention of `per_slice_remote_cas` across 6 executable safety/recovery counterexamples with full `v0.5` (`P`) unified lease compatibility.

### Changed
- **Authoritative Asset Convergence (`F5-C3`)**: Separated `templates/install.sh` fresh-host initialization (`halted` + empty ready state, no fake `G1` Goal) from `proto.py init-goal`, converged `.agents/config.json` defaults to single-source `config_policy.DEFAULT_CONFIG`, unified `templates/AGENTS.md` and `templates/CLAUDE.md` pointers, trimmed `runtime/manifest.json` `init_templates` to 4 static templates, shrunk `runtime/TEMPLATES.md` (27 lines), and removed `v0.2.2` drift from `docs/ADOPTION-GUIDE.md`.

### Fixed
- **Post-Release Defect 1 (`init-goal --acceptance-mode none`)**: Defaulted `include_t999 = (acceptance_mode != "none")` in `cmd_init_goal` so non-release-gated Goals omit `T999` and pass `proto.py check` from init through completion without manual `TASKS.yaml` edits.
- **Post-Release Defect 2 (`metrics --progress-file` archived lookup)**: Resolved sibling `TASKS.yaml` alongside `--progress-file` by default in `compute_metrics` / `proto.py metrics` and added explicit `--tasks-file <path>` support.

## [0.4.0] - 2026-12-10
### Added
- Installed intent-routing guidance, verifiable configuration receipts, and explicit trigger capability reporting.
- Deterministic AUTO execution, structured Harness dispatch and measured driver outcomes.
- Semantic GitHub input revisions, pagination, and identity-bound writeback reconciliation.

### Fixed
- Restrict AUTO commits to the active operation and bind worker progress to an audited lease and the live integration branch.
- Persist external writeback reservations before posting and stop when the authoritative intent, publisher or remote response cannot be verified.

## [0.3.2] - 2026-12-10
### Fixed
- **Post-Release Integration Sync Continuation (`F3-C1`)**: Updated `verify_history` in `runtime/scripts/proto.py` to legally accept a clean post-release archive sync merge (`main` -> `dev/auto-dev`) when `.agents/current/` and `.agents/lock.json` match the archived `halted` parent byte-for-byte, the superseded Goal is preserved under `.agents/archive/<goal_id>/TASKS.yaml`, and `fencing_token` is monotonic—while continuing to reject tampered, unarchived, or half-synced merges without weakening any gate.
- **Real GitHub PR Review Discovery & Cross-Interruption Idempotent Writeback (`F3-C2`)**: Updated `_fetch_github_inputs` to skip PR items in `/issues` and fetch actual submitted PR reviews from `pulls/{num}/reviews` (`pr_review:{slug}#{num}:{review_id}`); upgraded `_write_github_comment` and `cmd_execute_writeback` with deterministic `<!-- forge-writeback-id: ... -->` markers and pre-post remote comment / local JSONL sink reconciliation so crash-retries never post duplicate comments.
- **`T998 -> T999` Generation & DAG Ordering Invariant (`F3-C4`)**: Enforced `T998 -> T999` ordering in both `cmd_init_goal` (rejecting inverted `T998`->`T999` specs and auto-wiring `T998` into explicit `T999.depends_on`) and `check_invariants` (`proto.py check`) so overall convergence always precedes final acceptance.

### Added
- **Pre-Claim Anomaly Awareness & Bounded Recovery (`F3-C3`)**: Added `detect_pre_claim_anomaly` (surfaced in `proto.py status` and `proto.py dispatch --json`) and `proto.py recover-preclaim` (restoring only uncommitted `.agents/lock.json` when zero uncommitted product files exist, refusing otherwise), and codified Harness-native silent-blocking recovery, staged remote persistence, legal post-release sync, and `T998 -> T999` ordering across runtime docs (85/85 unit tests passing).

## [0.3.1] - 2026-12-10
### Added
- **Multi-Source Input Discovery & Dormant Wake (`F2-C1`)**: Added `discover_inputs` / `proto.py discover-inputs` (GitHub Issues/PR Reviews, local inbox/input files, and repository design/spec documents), dormant `halted` wake on new or updated external inputs in `compute_project_decision` / `project-decide`, and real idempotent external writeback execution (`cmd_execute_writeback` / `proto.py execute-writeback`) in `runtime/scripts/proto.py`.
- **Real-Harness Two-Goal Isolated-Host Acceptance Evidence (`F2-C4`)**: Completed independent fresh-SubAgent two-Goal acceptance in an isolated host repository (`LedgerLite`) installed from candidate `runtime/` via `templates/install.sh --require-sha`, verifying auto-discovery, Goal G1 -> archive -> dormant `WAIT_FOR_WORK`, dormant wake on new GitHub Issue `#42` + anti-hijack rejection of unsafe PR Review `#17` -> Goal G2, genuine independent reviewer reject -> rework -> pass, idempotent writeback, and `explicit_stop` (`STOP_REVOKED`) -> clean recovery (`WAIT_FOR_WORK`). Archived full evidence and engineering retrospective under `.agents/archive/F2/evidence/`.

### Changed
- **Unified `project-decide` Across All 4 Driver Paths (`F2-C2`)**: Unified `build_dispatch_plan` / `proto.py dispatch`, `runtime/scripts/forge-loop.sh` (fixing silent `|| true` failure masking and adding `--inputs-file` / `--fetch-github`), and all 4 runtime driver docs (`runtime/PROTOCOL.md`, `runtime/skills/autodev-protocol/SKILL.md`, `runtime/TEMPLATES.md`, `runtime/adapters/README.md`) around `compute_project_decision`.
- **Mechanism-Test vs. Real-Acceptance Boundary (`F2-C3`)**: Clarified deterministic mechanism tests vs. real-Harness Agent product acceptance in `tests/unit/test_v03_product_acceptance.py` and `docs/ADOPTION-GUIDE.md`, and verified 14/14 1-to-1 `runtime/manifest.json` + `templates/install.sh` alignment (76/76 unit tests passing).

## [0.3.0] - 2026-12-09
### Added
- **Project-Level Bounded Continuous Autonomy (`F3-C5`)**: Added protected `project_policy` governance, minimal `.agents/project-state.json`, deterministic `proto.py project-decide` (§5A multi-Goal rollover, idle wait without busy-polling, and strict `paused`/`revoked` precedence over completed/halted wake across `lock`, `init-goal`, and `dispatch`), and continuous wake orchestration in `runtime/scripts/forge-loop.sh`.
- **Multi-Source Feedback Ingestion, Triage & Idempotent Writeback (`F3-C3`, `F3-C4`)**: Added `proto.py triage-input` (verifying, deduplicating identical revisions, and re-evaluating new revisions under explicit authorization without 1-to-1 ticket-to-Goal spam) and idempotent `proto.py record-writeback` retry semantics.
- **Holistic Cognition Recovery & Risk-Adapted Impact Checks (`F3-C1`, `F3-C2`)**: Codified Project/Goal/Task three-level cognition recovery, non-authoritative `HANDOFF.md` orientation rules, risk-adapted local/vertical/horizontal/global impact verification, and external feedback/continuous wake contracts across `runtime/PROTOCOL.md`, `runtime/skills/autodev-protocol/SKILL.md`, `runtime/RELEASE-ACCEPTANCE.md`, `runtime/TEMPLATES.md`, and `runtime/adapters/`.
- **Staged Atomic Host Install, Upgrade & Rollback (`F3-C6`)**: Separated candidate release assets into `runtime/` + `runtime/manifest.json` and upgraded `templates/install.sh` with staged atomic installation/upgrade, automatic rollback on partial failure, immutable SHA resolution, host history/state preservation (`v0.2.2` → `v0.3.0`), and `.agents/forge-install.json` provenance identity.
- **Isolated-Host End-to-End Product Acceptance Suite**: Added `tests/unit/test_v03_product_acceptance.py` and `tests/unit/test_bootstrap_trust_boundary.py` validating all six `v0.3.0` product obligations in isolated host repositories installed via `templates/install.sh` (70/70 unit & acceptance tests passing).

### Changed
- **Controller vs. Candidate Boundary & Trusted CI Gate**: Established clean separation between Forge's pinned stable controller in root `.agents/` and candidate release source in `runtime/`, backed by `.agents/controller-version.json` SHA-256 verification and trusted controller execution in `.github/workflows/ci.yml`.
- **Unified Protocol State & Archival Closure**: Closed direct-skip cross-Goal bypasses in `proto.py`, unified `archive --force-incomplete` audit metadata (`ARCHIVE_META.json` with `aborted_incomplete` and `unfulfilled_release`), fixed `READY_TO_RELEASE` / `RECOVER_RELEASE` dispatch handling, and fixed `_path_in_scope` baseline `write_scope` matching for `.agents/current/ACCEPTANCE.json`.

## [0.2.2] - 2026-12-09
### Changed
- **Progressive Disclosure for Runtime Adapters & Templates**: Trimmed `.agents/PROTOCOL.md` (235 → 139 lines) to Layer 1 + Layer 2 core specification; extracted per-runtime adapters into `.agents/adapters/{README,gemini-task-sandbox,dsh,local-cli,connector-3d}.md` (relocating `.agents/CONNECTOR-ADAPTER.md` cleanly) and extracted Templates A / B into `.agents/TEMPLATES.md` with an explicit Pre-Clone vs. In-Repo adapter boundary.
- **Unified Runtime Adapter Routing Across All 4 Driver Modes**: Added `--adapter` / `FORGE_ADAPTER` to `proto.py dispatch` and `.agents/scripts/forge-loop.sh` (with automatic harness-to-adapter inference in `forge-loop.sh`), updated `SKILL.md` to route cleanly through `.agents/adapters/README.md`, and tightened zero-popup execution rules in `adapters/gemini-task-sandbox.md`.

### Fixed
- **Unified Goal Archival Transition Guard**: Consolidated archival validation in `proto.py verify_diff` into a single authoritative guard that preserves non-ASCII path handling and valid archival transitions while strictly enforcing formal delivery (`lock=completed` + `RELEASE.json`), full `.agents/current/` tree preservation, `halted` status, monotonic `fencing_token`, and no bundled product-code changes.
- **Connector 3D Dispatch Isolation**: Eliminated Native Git command conflicts when dispatching `--adapter connector-3d` (`proto.py dispatch` now emits pure Connector 3D staging/CAS instructions with empty `child_process_cmd`, and `forge-loop.sh` rejects `--adapter connector-3d` with exit code `2`).
- **Legacy Connector Doc Upgrade Migration**: Updated `templates/install.sh` to automatically remove legacy `.agents/CONNECTOR-ADAPTER.md` after syncing `.agents/adapters/connector-3d.md`, preventing duplicate authority files on upgrade.

## [0.2.1] - 2026-12-09
### Fixed
- **Goal Archive Transition in `verify-diff` / `verify-history`**: Included completed-Goal archival to dormant state (`is_goal_archive`: `old_goal_id` present, `new_goal_id` empty, `new_tasks` empty) in `is_cross_goal` within `.agents/scripts/proto.py` so legitimate `proto.py archive` commits are never misclassified as same-Goal baseline removals (`baseline: cannot remove the active acceptance baseline`), while still enforcing 100% task completion (`T999 == DONE`), full `.agents/current/` tree preservation under `.agents/archive/<name>/`, and no bundled product-code changes.
- **Non-ASCII Path Handling in `verify-diff`**: Switched `git diff --name-only` and `git ls-files --others` to NUL-delimited (`-z`) output so non-ASCII filenames in `.agents/current/` and `.agents/archive/` are matched accurately.
- **Archive & History Regression Tests**: Added unit tests covering `proto.py archive` + `verify-diff`, consecutive `archive` → `init-goal` + `verify-history`, and blocking manual task/baseline clearing on unfinished Goals.

## [0.2.0] - 2026-12-09
### Added
- **Coordinator SubAgent / Child-Process Dispatch Mode**: Added Priority #2 dispatch mode (ahead of scheduled and single-session interactive fallback) across `.agents/skills/autodev-protocol/SKILL.md`, `.agents/PROTOCOL.md`, `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md` so orchestrator sessions delegate each single slice to a fresh subagent or child process without exhausting main-session context.
- **Deterministic Dispatch & Stale-Lock CLI**: Added `proto.py dispatch --owner <SLOT_ID> [--capabilities ...] [--harness ...] [--json]` emitting epoch-unique `worker_owner`, bounded `worker_prompt`, `child_process_cmd`, `expected_epoch`, `capabilities`, and `base_sha`, plus `proto.py lock --expected-epoch` (`STALE_DISPATCH`, exit code `3`) to reject stale dispatches and force recomputation.
- **Explicit Version Flag & Loop Guards**: Added `--ref <branch|tag|sha>` to `templates/install.sh` and `--expected-epoch` / `--expected-task-id` stale-dispatch guards to `.agents/scripts/forge-loop.sh`.
- **End-to-End Dispatch & Install Regression Tests**: Added unit tests verifying version-pinned pipe/flag installs, stale-dispatch rejection, single-slice error propagation, and a full `IMPLEMENT` → independent `REVIEW` + `verify-history` loop.

### Fixed
- **Pinned Install Pipe Env Scoping**: Fixed `FORGE_REF` environment-variable scoping in pinned install commands (`curl ... | FORGE_REF=<tag> bash -s -- . --with-ci`) across `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md`.
- **Single-Slice Failure Propagation**: Fixed child-process failure masking in `.agents/scripts/forge-loop.sh` so non-zero harness exit codes propagate immediately on `--max-rounds 1` and final-round failures, and skipped trailing sleep on the final round.

## [0.1.1] - 2026-12-08
### Changed
- **CI & Auto-PR Speed**: Enabled `~/.cache/pip` caching, parallel `pytest -n auto` (`pytest-xdist`), consolidated lightweight gate checks in `.github/workflows/ci.yml` and `release.yml`, removed redundant full checkout in `auto-pr.yml` `prepare`, and tightened stepped polling intervals.
- **Documentation Governance**: Added 5-stage end-to-end workflow, archive/new-Goal short command, version-pinned install/upgrade guidance, and 3-step first-run checklist across `README.md`, `README.zh-CN.md`, and `docs/ADOPTION-GUIDE.md`; synced `.agents/PROTOCOL.md`, `AGENTS.md`, `PLAYBOOK.md`, and `HANDOFF.md`.

### Fixed
- **Version-Agnostic Unit Tests**: Decoupled `tests/unit/test_versioning.py` from live `VERSION`/`CHANGELOG.md` using isolated synthetic fixtures so future version bumps do not break test expectations.
- **Release Branch Ancestry Guard**: Verified in `.github/workflows/release.yml` that tagged release commits are ancestors of `default_branch` (`identical` or `behind`) before creating a GitHub Release.

## [0.1.0] - 2026-12-08

### Added
- **Project-Agnostic AutoDev Protocol** (`.agents/PROTOCOL.md`, `.agents/RELEASE-ACCEPTANCE.md`, `.agents/CONNECTOR-ADAPTER.md`) and AAIF progressive-disclosure skill (`.agents/skills/autodev-protocol/SKILL.md`).
- **Deterministic FSM & Guardrail CLI** (`.agents/scripts/proto.py`): zero-dependency Python 3.11+ state machine supporting `status`, `next`, `lock`, `unlock`, `check`, `verify-diff`, `verify-history`, `archive`, and `init-goal` with atomic rollback, monotonic `fencing_token` CAS, `T001` holistic kickoff review, and `T998`/`T999` autonomous remediation loops.
- **Repository Hygiene & Contract Gate** (`.agents/scripts/hygiene_check.py`): Markdown broken-link detection, configurable stale-claim scanning, language-agnostic Goal contract coverage (`--strict-contracts [--phase]`), orphan doc surfacing, tracked `.tmp/` blocking, oversized evidence warnings, and actionable `.agents/config.json` remediation hints.
- **Connector Adapter (3D)** (`.agents/scripts/connector_turn.py`) and reusable GitHub Actions workflow (`.github/workflows/protocol-gate.yml`) for exact-SHA staging verification and non-force CAS updates.
- **Execution Drivers & Host Adoption Tooling**: `init.sh`, `forge-loop.sh`, `templates/install.sh` (supporting `FORGE_REF=<branch|tag|sha>`), starter `.agents/` / CI / Auto-PR templates, and `docs/ADOPTION-GUIDE.md`.
- **Release Versioning & Changelog Tooling**: root `VERSION`, Keep a Changelog `CHANGELOG.md`, stdlib-only `scripts/bump_version.py` (`show`, `check`, `bump`, `notes`), and tag-driven `.github/workflows/release.yml`.
- **Behavior-Level Regression Suite** (`tests/unit/`): deterministic FSM, Connector Adapter 3D, multi-harness host adoption/upgrade, and versioning tests.

[Unreleased]: https://github.com/agateon/forge/compare/v0.5.20...HEAD
[0.5.20]: https://github.com/agateon/forge/compare/v0.5.19...v0.5.20
[0.5.19]: https://github.com/agateon/forge/compare/v0.5.18...v0.5.19
[0.5.18]: https://github.com/agateon/forge/compare/v0.5.17...v0.5.18
[0.5.17]: https://github.com/agateon/forge/compare/v0.5.16...v0.5.17
[0.5.16]: https://github.com/agateon/forge/compare/v0.5.15...v0.5.16
[0.5.15]: https://github.com/agateon/forge/compare/v0.5.14...v0.5.15
[0.5.14]: https://github.com/agateon/forge/compare/v0.5.13...v0.5.14
[0.5.13]: https://github.com/agateon/forge/compare/v0.5.12...v0.5.13
[0.5.12]: https://github.com/agateon/forge/compare/v0.5.11...v0.5.12
[0.5.11]: https://github.com/agateon/forge/compare/v0.5.10...v0.5.11
[0.5.10]: https://github.com/agateon/forge/compare/v0.5.9...v0.5.10
[0.5.9]: https://github.com/agateon/forge/compare/v0.5.8...v0.5.9
[0.5.8]: https://github.com/agateon/forge/compare/v0.5.7...v0.5.8
[0.5.7]: https://github.com/agateon/forge/compare/v0.5.6...v0.5.7
[0.5.6]: https://github.com/agateon/forge/compare/v0.5.5...v0.5.6
[0.5.5]: https://github.com/agateon/forge/compare/v0.5.4...v0.5.5
[0.5.4]: https://github.com/agateon/forge/compare/v0.5.3...v0.5.4
[0.5.3]: https://github.com/agateon/forge/compare/v0.5.2...v0.5.3
[0.5.2]: https://github.com/agateon/forge/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/agateon/forge/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/agateon/forge/compare/v0.4.8...v0.5.0
[0.4.8]: https://github.com/agateon/forge/compare/v0.4.7...v0.4.8
[0.4.7]: https://github.com/agateon/forge/compare/v0.4.6...v0.4.7
[0.4.6]: https://github.com/agateon/forge/compare/v0.4.5...v0.4.6
[0.4.5]: https://github.com/agateon/forge/compare/v0.4.4...v0.4.5
[0.4.4]: https://github.com/agateon/forge/compare/v0.4.3...v0.4.4
[0.4.3]: https://github.com/agateon/forge/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/agateon/forge/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/agateon/forge/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/agateon/forge/compare/v0.3.2...v0.4.0
[0.3.2]: https://github.com/agateon/forge/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/agateon/forge/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/agateon/forge/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/agateon/forge/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/agateon/forge/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/agateon/forge/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/agateon/forge/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/agateon/forge/releases/tag/v0.1.0
