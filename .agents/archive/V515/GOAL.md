# Goal V515: Agateon Forge v0.5.15 deterministic verification signals and low-friction regression guard

- **Goal Obligation Digest**: `46f72110046e089e04a5272782ee2de828cde8febbfc1fa1d2fd77812695385a`

## Authority Refs

- [`pyproject.toml`](../../../pyproject.toml)
- [`runtime/manifest.json`](../../../runtime/manifest.json)
- [`docs/ADOPTION-GUIDE.md`](../../../docs/ADOPTION-GUIDE.md)

## Acceptance Clauses

- **V515-C1**: Create stdlib-only runtime/scripts/forge_lib/verify_signals.py (registered in runtime/manifest.json) with full CSI ANSI + CR stripping, warning scanning (verify_warning_patterns & fail_on_warning_patterns), receipt signal/config-hash validation delegated in 2 lines from auto_exec.validate_verify_receipt (100% backward-compatible when unconfigured), reuse config-hash checking in fsm_ops.cmd_run_verify, and conditional verify_warnings injection into raw_worker_prompt before worker_prompt_file write in driver_ops.cmd_driver_begin (0 extra chars when empty), verified by tests/unit/test_v0515_verify_warnings.py.
- **V515-C2**: Add protocol.high_blast_radius_globs (with Monorepo **/ prefixes), protocol.invariant_cmds (default []), and protocol.invariant_timeout_seconds (default 300) to config_policy.DEFAULT_CONFIG and templates/.agents/config.json; implement zero-or-more **/ and trailing /** path matching in verify_signals.py; auto-run invariant_cmds in fsm_ops.cmd_run_verify when staged/unstaged/untracked or lock_base_sha..HEAD diff hits high_blast_radius_globs or on T998/T999, recording invariant_results & invariant_config_sha256 without altering main verify_cmd output_sha256 and handling timeouts (124) / missing binaries (127), verified by tests/unit/test_v0515_invariant_and_blast_radius.py.
- **V515-C3**: Surface deterministic objective facts in driver_ops.cmd_driver_begin before writing worker_prompt_file (consistent across host_driver and external_loop, 0 extra chars when empty): REVIEW blast_radius_files resolved from task implement/review_fix commits in PROGRESS.jsonl, and T998 goal_diff_anchor (base_sha from earliest PROGRESS.jsonl commit^ with merge-base fallback, changed_files_count, blast_radius_files); preserve SKILL.md <= 12,089 bytes and zero new mandatory deliver-result fields, verified by tests/unit/test_v0515_invariant_and_blast_radius.py.
- **V515-C4**: Document protocol.invariant_cmds, protocol.high_blast_radius_globs, protocol.invariant_timeout_seconds, and protocol.fail_on_warning_patterns in docs/ADOPTION-GUIDE.md; in T999 sync all 40 runtime_assets byte-for-byte to .agents/, align root .agents/config.json, bump VERSION=0.5.15, CHANGELOG.md, active docs, and TRUSTED_CONTROLLER_SHA, pass 100% unfiltered pytest + hygiene_check.py --strict-contracts + bump_version.py check + smoke-build + proto.py check --require-release, publish GitHub Release v0.5.15 with all 4 assets, and complete-release + archive V515.
