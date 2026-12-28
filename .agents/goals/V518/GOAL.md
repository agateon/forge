# Goal V518: Agateon Forge v0.5.24: Official Native Windows Support (Cross-Platform Execution, UTF-8/LF Hygiene & Windows CI Smoke Matrix)

- **Goal Obligation Digest**: `fcec94e74cf1422737d439a12704eb5f03d72de7bd3433bf59523e59cf8d5255`

## Authority Refs

- [`RELEASE_POLICY.md`](../../../RELEASE_POLICY.md)
- [`VERSION`](../../../VERSION)
- [`runtime/manifest.json`](../../../runtime/manifest.json)
- [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml)
- [`docs/ADOPTION-GUIDE.md`](../../../docs/ADOPTION-GUIDE.md)
- Acceptance authorization: RELEASE_POLICY.md

## Delivery & Release Intent

- **Delivery Intent**: `stable_release`
- **Planned Target Version**: `0.5.24`
- **Release Authorization**: `authorized-after-full-dual-platform-acceptance`

## Acceptance Clauses

- **V518-C1**: LF & UTF-8 hygiene: add .gitattributes enforcing eol=lf on *.sh, *.py, *.yaml, *.yml, *.jsonl, .gitattributes, and .gitignore (plus templates/.gitattributes); ensure LF-safe digest/hash handling across coordination/check modules (including check_ops.py and init_goal_ops.py) where Windows autocrlf would cause false drift; enforce explicit encoding='utf-8' across all text-mode subprocess calls in runtime/scripts/ (including branch_ops.py, config_policy.py, dispatch_ops.py, init_goal_ops.py, check_ops.py, fsm_ops.py, verify_signals.py, hosting.py, forge-loop.py, connector_turn.py, and hygiene_check.py) and src/agateon_forge/.
- **V518-C2**: Cross-platform command execution & Windows runtime safety: replace hardcoded ['sh', '-c', ...] in fsm_ops.py, verify_signals.py, and forge-loop.py with a unified cross-platform shell/argv runner supporting native Windows (with CREATE_NEW_PROCESS_GROUP timeout cleanup), replace hardcoded python3 in generated commands/defaults across branch_ops.py, config_policy.py, dispatch_ops.py, init_goal_ops.py, check_ops.py, hosting.py, forge-loop.py, connector_turn.py, and src/agateon_forge/ with sys.executable / Windows Store placeholder-safe Python probing (supporting FORGE_PYTHON override), and ensure atomic lock/PID checks and symlink-to-copy fallback work without Windows Developer Mode.
- **V518-C3**: Platform-assumption static scanner (R1-R6): integrate stdlib-only platform-assumption checks (R1 hardcoded /usr|/bin PATH, R2 bare python3, R3 POSIX-only -L symlink assertions, R4 hardcoded /tmp, R5 bare Unix tools bc/seq/timeout, R6 subprocess text mode without encoding=) into runtime/scripts/hygiene_check.py covering runtime/scripts/ (including forge_lib/ modules such as branch_ops.py, config_policy.py, dispatch_ops.py, init_goal_ops.py, check_ops.py, fsm_ops.py, verify_signals.py, hosting.py, forge-loop.py, and connector_turn.py) and src/agateon_forge/ so Linux-side changes cannot regress Windows support.
- **V518-C4**: Windows CI smoke matrix & native onboarding docs: add windows-latest CI job in .github/workflows/ci.yml (and mirror in templates/.github/workflows/ci.yml where applicable) running python -m pytest tests/unit/ -m windows_smoke (PYTHONIOENCODING=utf-8) covering encoding, CRLF/LF, path separators, subprocess timeout/exit codes, src/agateon_forge/ wheel CLI, and guard/verify flows; document native Windows installation and usage in README.md, README.zh-CN.md, and docs/ADOPTION-GUIDE.md.
- **V518-C5**: v0.5.24 release promotion & dual-platform verification (built on published v0.5.23 baseline per RELEASE_POLICY.md): iterate via Git commit SHAs and CHANGELOG.md ## [Unreleased] during V518 implementation/review; only after full Linux + native windows-latest acceptance passes and release authorization is verified, sync all runtime_assets byte-for-byte from runtime/ to .agents/, promote VERSION=0.5.24, CHANGELOG.md, active docs, and TRUSTED_CONTROLLER_SHA, pass 100% unfiltered Linux pytest + windows-latest windows_smoke CI + bump_version.py check + hygiene_check.py --strict-contracts + smoke-build + proto.py check --require-release + verify-history, publish GitHub Release v0.5.24 with 4 assets, and archive V518.
