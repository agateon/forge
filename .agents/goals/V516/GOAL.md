# Goal V516: Agateon Forge v0.5.16: Close 3 P1 Deterministic Verification Defects (Recteon hryg8i)

- **Goal Obligation Digest**: `86a7bf94c5c91638b5a904b5a4ada8e27093990f4aef818057d867c53884b8e5`

## Acceptance Clauses

- **V516-C1**: Historical ref config binding in validate_verify_receipt: Pass ref to verify_signals.validate_receipt_signals (keeping auto_exec.py <= 2,000 lines); read historical .agents/config.json via git show <ref>:.agents/config.json when ref is a historical commit, while strictly enforcing current working-tree config on current candidates.
- **V516-C2**: Hard-gate completeness and invalid regex fail-closed rejection: Enforce complete passing invariant_results for every configured invariant_cmd when triggered (T998/T999 or blast_radius_hits), block invalid receipt reuse when invariant_results are incomplete, and explicitly fail closed on invalid fail_on_warning_patterns regexes without impacting unconfigured projects.
- **V516-C3**: T998 goal-wide deduplicated warning aggregation and E2E host bundle-budget regression: Deduplicate repeated warning lines in scan_warnings (preserving warnings_count and distinct anomalies), aggregate prior-task warnings with source task IDs into T998 worker_prompt_file and payload_out (0 extra chars when clean), and verify end-to-end host bundle-budget discover -> block -> fix -> pass.
- **V516-C4**: v0.5.16 release promotion, controller sync, and full unfiltered verification: Sync all 40 runtime_assets to .agents/, bump VERSION=0.5.16, CHANGELOG.md, active docs, and TRUSTED_CONTROLLER_SHA, preserve SKILL.md <= 12,089 bytes and auto_exec.py <= 2,000 lines, pass unfiltered pytest, bump_version.py check, hygiene_check.py --strict-contracts, smoke-build, and proto.py check --require-release, publish GitHub Release v0.5.16 with 4 assets, and archive V516.
