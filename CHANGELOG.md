# Changelog

All notable changes to **Agateon Forge** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/agateon/forge/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/agateon/forge/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/agateon/forge/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/agateon/forge/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/agateon/forge/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/agateon/forge/releases/tag/v0.1.0
