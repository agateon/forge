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
   - **Current Tooling Support**: `scripts/bump_version.py`, `scripts/build_release_artifacts.py`, `pyproject.toml`, and `.github/workflows/release.yml` natively support SemVer 2.0.0 pre-releases (`MAJOR.MINOR.PATCH-(alpha|beta|rc).N`) with deterministic PEP 440 wheel mapping (`aN`/`bN`/`rcN`) and automatic GitHub `--prerelease` publication without overriding the latest stable release.
4. **Formal Stable Release Gate & Closure Ordering**:
   - A formal stable release (`VERSION` bump, `CHANGELOG.md` promotion, `vX.Y.Z` tag, GitHub Release & release assets) is permitted **only** when ALL three conditions hold:
     1. Full Goal quality acceptance (`ACCEPTANCE.json` / `RELEASE.json` with `"verdict": "PASS"` / `T999` PASS, or explicitly waived/scoped obligations under project authority);
     2. Verified actual delivery onto `main` (green `main` CI);
     3. Explicit or pre-existing valid release authorization for the Goal.
   - `T999` passing or an ordinary PR merging to `main` NEVER automatically implies bumping `VERSION`, pushing a tag, or publishing packages.
   - For **release-oriented Goals** (`stable_release` / `pre_release`), execute closure in this exact order:
     1. **Quality acceptance**: `T999` PASS with `RELEASE.json` `"verdict": "PASS"`.
     2. **`main` integration (`--no-archive`)**: integrate onto `main` via trusted delivery projection with `--no-archive`, keeping Goal closure open until live release verification completes.
     3. **Actual release verification**: push the real annotated tag on merged `main`, verify the live Release workflow and artifact `sha256sum` digests, and confirm `main`/tag consistency.
     4. **Final trusted archive**: run `proto.py archive` / cleanup only after live release verification succeeds.
5. **Non-Release (`source_delivery`) Goals**:
   - Documentation updates, internal refactors, review/rework closures, policy updates, and `source_delivery` / source-only Goals do **not** require a version bump, Git tag, or formal GitHub Release.
   - Their closure sequence is simply: quality acceptance (`T999`, `RELEASE.json` `"verdict": "PASS"`) → trusted delivery projection to `main` → archive.
6. **Immutability of Published Releases**:
   - Never delete, overwrite, move, or reuse any published Git tag or GitHub Release artifact (including historical tags `v0.5.17`–`v0.5.23`).
   - Current baseline: root [`VERSION`](VERSION) and [GitHub Releases](https://github.com/agateon/forge/releases) are the single source of truth for the published stable baseline (all historical tags `v0.5.17`+ remain immutable). Ongoing Goal iterations stay under `CHANGELOG.md` `## [Unreleased]` without bumping `VERSION` until full acceptance and release authorization.

## 3. Verification & Host Enforcement Boundaries

- **Local/CI Checks**: `python3 scripts/bump_version.py check` enforces `VERSION` / `CHANGELOG.md` consistency and exact tag matching (`--tag vX.Y.Z`), and `.github/workflows/release.yml` gates artifact builds and GitHub Release publication on version tags.
- **Merge-Commit-Only Host PR Delivery (`Forge-Delivery-Projection: v1`)**: Trusted delivery projection PRs MUST be merged onto `main` using a **merge commit (`--merge` / `merge_method: "merge"` / `git merge --no-ff`)** — **NEVER squash or rebase** — across GitHub (including manual PR merges bypassing `auto-pr.yml`) and equivalent Git hosts (GitLab, Gitea, Bitbucket). Squash and rebase merges rewrite commit SHAs and destroy both `projection_sha` and `candidate_sha` ancestry even when the tree is byte-for-byte identical.
- **Post-Merge Actual-`main` Ancestry Gate**: After any host PR merge lands on `main`, MUST run `python3 .agents/scripts/proto.py verify-landed-delivery --goal <G> --base-ref main --projection-ref <projection_sha_or_branch> [--candidate-ref <candidate_sha>] --json` against actual `main` to verify that both `projection_sha` and `candidate_sha` are true Git ancestors of `main`, `.agents/archive/<G>/RELEASE.json` has top-level `"verdict": "PASS"`, and `main` remains neutral. Never treat "PR merged", an identical tree, or green CI as a substitute for actual `main` ancestry, and never run `cleanup-goal-branch` until `verify-landed-delivery` exits `0` (`LANDED_VERIFIED`).
- **Host Boundary**: Documentation and `authority_refs` provide discoverable rules and auditability, not cryptographic prevention of manual pushes. True enforcement against unauthorized direct pushes, squash/rebase merges, or tag creation on `agateon/forge` requires GitHub Branch Protection / Tag Protection / Rulesets on the host repository.

