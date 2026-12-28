# Goal V518: Agateon Forge v0.5.18: Official Native Windows Support (Cross-Platform Execution, UTF-8/LF Hygiene & Windows CI Smoke Matrix)

- **Goal Obligation Digest**: `146a639e7489ff09cbd296644c533d8f2a5e163a6ad6c9bcca8187998e7dbb83`

## Authority Refs

- [`VERSION`](../../../VERSION)
- [`runtime/manifest.json`](../../../runtime/manifest.json)
- [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml)
- [`docs/ADOPTION-GUIDE.md`](../../../docs/ADOPTION-GUIDE.md)

## Acceptance Clauses

- **V518-C1**: LF & UTF-8 hygiene: add .gitattributes enforcing eol=lf on *.sh, *.py, *.yaml, *.yml, *.jsonl, .gitattributes, and .gitignore (plus host template); ensure LF-safe digest/hash handling where Windows autocrlf would cause false drift; enforce explicit encoding='utf-8' across all text-mode subprocess calls in runtime/scripts/ and src/agateon_forge/.
- **V518-C2**: Cross-platform command execution & Windows runtime safety: replace hardcoded ['sh', '-c', ...] in fsm_ops.py, verify_signals.py, and forge-loop.py with a unified cross-platform shell/argv runner supporting native Windows (with CREATE_NEW_PROCESS_GROUP timeout cleanup), replace hardcoded python3 in generated commands/defaults with sys.executable / Windows Store placeholder-safe Python probing (supporting FORGE_PYTHON override), and ensure atomic lock/PID checks and symlink-to-copy fallback work without Windows Developer Mode.
- **V518-C3**: Platform-assumption static scanner (R1-R6): integrate stdlib-only platform-assumption checks (R1 hardcoded /usr|/bin PATH, R2 bare python3, R3 POSIX-only -L symlink assertions, R4 hardcoded /tmp, R5 bare Unix tools bc/seq/timeout, R6 subprocess text mode without encoding=) into hygiene_check.py so Linux-side changes cannot regress Windows support.
- **V518-C4**: Windows CI smoke matrix & native onboarding docs: add windows-latest CI job in .github/workflows/ci.yml running python -m pytest tests/unit/ -m windows_smoke (PYTHONIOENCODING=utf-8) covering encoding, CRLF/LF, path separators, subprocess timeout/exit codes, wheel CLI, and guard/verify flows; document native Windows installation and usage in README.md, README.zh-CN.md, and docs/ADOPTION-GUIDE.md.
- **V518-C5**: v0.5.18 release promotion & dual-platform verification: sync all runtime_assets byte-for-byte from runtime/ to .agents/, bump VERSION=0.5.18, CHANGELOG.md, active docs, and TRUSTED_CONTROLLER_SHA, pass 100% unfiltered Linux pytest + windows-latest windows_smoke CI + bump_version.py check + hygiene_check.py --strict-contracts + smoke-build + proto.py check --require-release + verify-history, publish GitHub Release v0.5.18 with 4 assets, and archive V518.
