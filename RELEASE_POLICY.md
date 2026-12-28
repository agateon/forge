# Agateon Forge Release Policy

This document is the single authoritative project-level release policy for **Agateon Forge** (`agateon/forge`). All release-oriented Goals in this repository MUST reference `RELEASE_POLICY.md` in `GOAL.md` `## Authority Refs` (via `proto.py init-goal --from-json` `authority_refs`).

## 1. Core Identity Separation

Forge strictly separates three distinct identities:

- **Goal ID** (e.g. `V518`, `wf0ew6`): Stable objective identity. Never bound to a software version number and never changes if the target version adjusts.
- **Git SHA** (commit / PR # / CI run ID): Immutable identity for implementation, review, rework, verification, and `main` integration candidates.
- **Version** (`VERSION`, Git tag `vX.Y.Z`, GitHub Release): External product release identity and quality maturity signal — **not** an iteration counter for engineering progress, review rounds, or rework cycles.

## 2. Goal-Driven Release Lifecycle

1. **Planned Target Version (No Repo-Wide Lock)**:
   - A release-oriented Goal declares a planned `target_version` (for example `0.5.23`), its `delivery_intent` (`source_only`, `prerelease_and_stable`, or `stable_release`), and its `release_authorization` in `GOAL.md`.
   - The planned target version is a traceable planning value, **not** a permanent reservation or global lock. If other legitimate deliveries advance `main` first, adjust the final target version before release according to actual `main` state while keeping the Goal ID unchanged and re-binding candidate verification.
2. **Iteration Within a Goal (Zero Mechanical Version Bumps)**:
   - Implementation, independent review, rejection, rework, and re-verification within a Goal MUST iterate using Git commit SHAs, PR numbers, CI run IDs, and `CHANGELOG.md` `## [Unreleased]`.
   - **Never** bump `VERSION`, rewrite README/docs install URLs, push a new Git tag, or publish a GitHub Release solely to mark a review round, rework pass, or PR merge.
3. **Pre-Releases (`alpha` / `beta` / `rc`)**:
   - Pre-releases are used **only** when external testing has genuine delivery value and is authorized by the Goal/project. Ordinary commits and rework rounds do not need pre-release tags.
   - Pre-releases MUST NEVER claim formal acceptance completion, trigger stable release promotion, or prematurely close/archive a Goal.
   - **Current Tooling Boundary**: `scripts/bump_version.py` and `.github/workflows/release.yml` currently support 3-part stable SemVer (`MAJOR.MINOR.PATCH`) only. Pre-release packaging/tag/workflow support is **not yet implemented** and will only be adapted in a bounded change when an actual external pre-release need arises.
4. **Formal Stable Release Gate**:
   - A formal stable release (`VERSION` bump, `CHANGELOG.md` promotion, `vX.Y.Z` tag, GitHub Release & release assets) is permitted **only** when ALL three conditions hold:
     1. Full Goal quality acceptance (`ACCEPTANCE.json` / `RELEASE.json` / `T999` PASS, or explicitly waived/scoped obligations under project authority);
     2. Verified actual delivery onto `main` (green `main` CI);
     3. Explicit or pre-existing valid release authorization for the Goal.
   - `T999` passing or an ordinary PR merging to `main` NEVER automatically implies bumping `VERSION`, pushing a tag, or publishing packages.
   - If publishing is an explicit obligation of the Goal, verify the live published tag, release assets, and `main` commit consistency before archiving the Goal.
5. **Non-Release Goals**:
   - Documentation updates, internal refactors, review/rework closures, policy updates, and source-only Goals do **not** require a version bump or release.
6. **Immutability of Published Releases**:
   - Never delete, overwrite, move, or reuse any published Git tag or GitHub Release artifact (including historical tags `v0.5.17`–`v0.5.23`).
   - Current baseline: `v0.5.23` is the published stable baseline (`v0.5.17`–`v0.5.22` remain untouched). Ongoing Goal iterations stay under `CHANGELOG.md` `## [Unreleased]` without bumping `VERSION` until full acceptance and release authorization.

## 3. Verification & Host Enforcement Boundaries

- **Local/CI Checks**: `python3 scripts/bump_version.py check` enforces `VERSION` / `CHANGELOG.md` consistency and exact tag matching (`--tag vX.Y.Z`), and `.github/workflows/release.yml` gates artifact builds and GitHub Release publication on version tags.
- **Host Boundary**: Documentation and `authority_refs` provide discoverable rules and auditability, not cryptographic prevention of manual pushes. True enforcement against unauthorized direct pushes or tag creation on `agateon/forge` requires GitHub Branch Protection / Tag Protection / Rulesets on the host repository.
