# Handoff

- **Last Action**: `T104` `IMPLEMENT` completed (epoch 14, `forge-coord-e14-implement-T104`); `T104` marked `IN_REVIEW`.
- **Changes**:
  1. `templates/install.sh`: Upgraded to manifest-driven (`runtime/manifest.json`) staged atomic install/upgrade with pre-swap completeness/syntax/SHA-256 verification, backup + automatic rollback on mid-swap failure, immutable 40-char SHA resolution (`git ls-remote` / local `HEAD` + `--require-sha` + local `--ref` mismatch guard), `--source-dir` support, and `.agents/forge-install.json` identity tracking.
  2. `runtime/manifest.json`: Added explicit `preserved_host_paths` boundary list.
  3. `docs/ADOPTION-GUIDE.md`: Documented v0.3.0 staged atomic install/upgrade, rollback, immutable SHA resolution, host state preservation, and `.agents/forge-install.json`.
  4. `tests/unit/test_bootstrap_trust_boundary.py`: Fixed live-Goal `ACCEPTANCE.json`/`RELEASE.json` fixture cleanup in `test_ordinary_candidate_turn_cannot_tamper_root_controller_or_ci`, aligned manifest check with manifest-driven `install.sh`, and added `# contract: F1-C6` / `# contract: F3-C6` markers.
  5. `tests/unit/test_forge_adoption.py`: Made pinned remote install test hermetic with local bare git remote + SHA verification and added `# contract: F1-C6` / `# contract: F3-C6` tests for host asset boundary, `.agents/forge-install.json`, local ref anti-spoofing, `v0.2.2 -> v0.3.0` upgrade preserving host state, and pre-swap/mid-swap rollback.
- **Verified**: `pytest -q tests/unit/test_forge_adoption.py tests/unit/test_bootstrap_trust_boundary.py` (21/21 passed); both `.agents/scripts/hygiene_check.py` and `runtime/scripts/hygiene_check.py` pass (42 Markdown files, 0 broken links, 10/12 Goal clauses mapped: only `F1-C5`/`F3-C5` remain for `T105`); `proto.py check` and `proto.py verify-diff --base-ref auto --task-id T104 --strict-scope` pass.
- **Next Entry Point**: Independent `REVIEW` of `T104`.
