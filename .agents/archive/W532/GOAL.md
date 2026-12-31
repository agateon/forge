# Goal W532: Forge v0.6.0-alpha.1 Thin-Repo Program/Data Separation & Prerelease Pipeline

- **Goal Obligation Digest**: `b91b99cf8932580139728f867d833cc31801939a2b76a9edaf83d5355581d63b`

## Authority Refs

- [`README.md`](../../../README.md)
- [`docs/ADOPTION-GUIDE.md`](../../../docs/ADOPTION-GUIDE.md)
- [`RELEASE_POLICY.md`](../../../RELEASE_POLICY.md)

## Acceptance Clauses

- **W532-C1**: Canonical SemVer 2.0.0 + PEP 440 prerelease pipeline: bump_version.py, build_release_artifacts.py, pyproject.toml, and release.yml support MAJOR.MINOR.PATCH[-(alpha|beta|rc).N] with strict ordering, PEP 440 wheel mapping (aN/bN/rcN), and automatic --prerelease release tagging.
- **W532-C2**: Unified forge CLI, Agent cold-start & version guard: src/agateon_forge/cli.py exposes proto/hygiene/loop/connector/skill/protocol/setup-host/vendor/doctor and enforces forge_version compatibility on startup.
- **W532-C3**: Thin-Repo default mode, schema_compat & lossless upgrade: forge install defaults to --mode thin (0 vendored scripts), preserves --mode vendored, adds schema_compat.py + archive untouched-exemption, and implements ownership-verified forge upgrade [--to <ver>] [--to-thin] [--dry-run].
- **W532-C4**: Thin-shell trusted CI & onboarding alignment: protocol-gate.yml runs pinned agateon-forge package without executing untrusted PR gate scripts, templates/.github/workflows/ci-thin.yml added, and onboarding docs + existing tests aligned.
- **W532-C5**: Dogfooding E2E verification & v0.6.0-alpha.1 release readiness: Thin-Repo + Vendored dual-mode E2E, lossless migration, controller sync, hygiene strict-contracts, Windows smoke compatibility, and prerelease wheel/offline bundle smoke build all pass.
