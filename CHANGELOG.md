# Changelog

All notable changes to **Agateon Forge** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/agateon/forge/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/agateon/forge/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/agateon/forge/releases/tag/v0.1.0
