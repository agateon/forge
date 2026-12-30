# Goal W530: W530 Hardening & v0.5.26 Release: Evidence Contract Enforcement, Tracked-File Digest Integrity, Harness Probe Accuracy & Test Cleanup

- **Goal Obligation Digest**: `0603a5d5795958e821aec8dbe2f20688da99a535ea3ceaadbd84be9776dd382a`

## Authority Refs

- [`VERSION`](../../../VERSION)
- [`RELEASE_POLICY.md`](../../../RELEASE_POLICY.md)
- [`README.md`](../../../README.md)

## Delivery & Release Intent

- **Delivery Intent**: `stable_release`
- **Planned Target Version**: `0.5.26`
- **Release Authorization**: `user-explicit-2026-12-30-release-v0.5.26`

## Acceptance Clauses

- **W530-C1**: Unify evidence_contract and required_evidence validation in verify_signals.validate_structured_evidence_contract so empty JSON, missing required_keys, non-JSON artifacts when format=='json', verify-*.json proxies when structured contract requires obligation evidence, and non-PASS/contradictory results are rejected; prove via independent counterexample tests.
- **W530-C2**: Fix compute_product_tree_digest in auto_exec.py so Git-tracked files under .tmp/ or custom local_tmp_dir are NEVER excluded from ref or WORKTREE digests, while untracked scratch files remain excluded; reject unsafe local_tmp_dir prefixes (., .., absolute paths); prove via independent counterexample tests.
- **W530-C3**: Fix probe_capabilities in config_policy.py so availability probing checks the actually selected harness (including custom FORGE_HARNESS_CMD even when native CLI binaries exist in PATH) and accurately sets harness_matrix_status and current_runnable_tier; prove via independent counterexample tests.
- **W530-C4**: Remove one-off hardcoded version assertions (e.g. VERSION == '0.5.25' in test_w529_ld82dm_closure.py), keep W528/W529 real runtime/contract tests intact, pass full unfiltered pytest and strict hygiene, sync controller post-review, land clean PR to main with green CI, and officially release v0.5.26.
