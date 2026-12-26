# Goal V514: Agateon Forge v0.5.14 remediation and full project governance

- **Goal Obligation Digest**: `23fb11dff8286bec1f905b2b707921e20af74536174abd814dff58434a694663`

## Authority Refs

- [`pyproject.toml`](../../../pyproject.toml)
- [`runtime/manifest.json`](../../../runtime/manifest.json)

## Acceptance Clauses

- **V514-C1**: Fix config_policy.DEFAULT_CONFIG and root .agents/config.json (promoted in T999) so protected_docs explicitly protects .agents/goals/*/GOAL.md and .agents/goals/*/ACCEPTANCE.json and state_files_prefix converges to .agents/goals/, with regression unit tests enforcing unified-layout config drift prevention.
- **V514-C2**: Fix read-only status --brief/--html/--json exit code to return 0 on non-integration branches (e.g., main, detached HEAD) with a non-error branch notice while keeping write/claim/loop branch gates strict; isolate CLI probe unit tests from ambient host PATH; eliminate permanent U5/U6 archived-goal pytest.skip noise.
- **V514-C3**: Complete release last-mile in .github/workflows/release.yml (build wheel/sdist, isolated venv zero-dep smoke test, build offline bundle tarball with bundle-meta.json & SHA256SUMS.txt, upload all assets to GitHub Release) and add lightweight wheel build + install smoke test to .github/workflows/ci.yml.
- **V514-C4**: Update README.md, README.zh-CN.md, and docs/ADOPTION-GUIDE.md to unified .agents/goals/<goal_id>/ layout, agateon-forge wheel/offline install paths, and forge guard / forge status --brief/--html onboarding with zero brittle hardcoded counts; index current vs archived docs in docs/research/README.md.
- **V514-C5**: Promote v0.5.14 in T999: sync runtime/ into .agents/ byte-for-byte, align root .agents/config.json, bump VERSION=0.5.14, CHANGELOG.md, and TRUSTED_CONTROLLER_SHA, pass unfiltered pytest + protocol/hygiene/version gates, publish GitHub Release with attached assets, and complete-release + archive V514.
