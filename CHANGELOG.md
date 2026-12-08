# Changelog

All notable changes to **Agateon Forge** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-08

### Added
- **Project-Agnostic AutoDev Protocol** (`.agents/PROTOCOL.md`, `.agents/RELEASE-ACCEPTANCE.md`, `.agents/CONNECTOR-ADAPTER.md`) and AAIF progressive-disclosure skill (`.agents/skills/autodev-protocol/SKILL.md`).
- **Deterministic FSM & Guardrail CLI** (`.agents/scripts/proto.py`): zero-dependency Python 3.11+ state machine supporting `status`, `next`, `lock`, `unlock`, `check`, `verify-diff`, `verify-history`, `archive`, and `init-goal` with atomic rollback, monotonic `fencing_token` CAS, `T001` holistic kickoff review, and `T998`/`T999` autonomous remediation loops.
- **Repository Hygiene & Contract Gate** (`.agents/scripts/hygiene_check.py`): Markdown broken-link detection, configurable stale-claim scanning, language-agnostic Goal contract coverage (`--strict-contracts [--phase]`), orphan doc surfacing, tracked `.tmp/` blocking, oversized evidence warnings, and actionable `.agents/config.json` remediation hints.
- **Connector Adapter (3D)** (`.agents/scripts/connector_turn.py`) and reusable GitHub Actions workflow (`.github/workflows/protocol-gate.yml`) for exact-SHA staging verification and non-force CAS updates.
- **Execution Drivers & Host Adoption Tooling**: `init.sh`, `forge-loop.sh`, `templates/install.sh` (supporting `FORGE_REF=<branch|tag|sha>`), starter `.agents/` / CI / Auto-PR templates, and `docs/ADOPTION-GUIDE.md`.
- **Release Versioning & Changelog Tooling**: root `VERSION`, Keep a Changelog `CHANGELOG.md`, stdlib-only `scripts/bump_version.py` (`show`, `check`, `bump`, `notes`), and tag-driven `.github/workflows/release.yml`.
- **Behavior-Level Regression Suite** (`tests/unit/`): deterministic FSM, Connector Adapter 3D, multi-harness host adoption/upgrade, and versioning tests.

[Unreleased]: https://github.com/agateon/forge/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/agateon/forge/releases/tag/v0.1.0
