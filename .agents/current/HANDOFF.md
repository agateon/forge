# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (Python 3.11.2; `proto.py check` OK; `hygiene_check.py` OK; `pytest -q tests/unit` **85 passed** with external `--basetemp`).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401`..`T405` (`M1` + `M2`) & `T998` (convergence audit): `DONE` (all independently reviewed `review_pass`; `104/104` unit tests pass; `hygiene_check.py --strict-contracts` OK with `6/6` clauses mapped).
- `T999` (`F4` — Validate the release candidate in the target environment): `BLOCKED` (epoch 69, `worker-alpha-e69-implement-T999`, candidate `c4dcc4332833244969d826d2e8cbaf90b007490c`).
  - Verified `OBSERVED/PASS` in `.agents/current/RELEASE.json` for `F4-C1`, `F4-C2`, `F4-C4`, `F4-C5`, `F4-C6`:
    - `pytest -q tests/unit`: **104/104 passed**; `hygiene_check.py --strict-contracts`: OK (`6/6` clauses, 54 Markdown files, 0 broken links, 0 stale claims).
    - Isolated host (`templates/install.sh --require-sha`): fresh install, `v0.3.2 -> v0.4.0` upgrade preserving `project-state.json` and `TASKS.yaml`, failed-upgrade rollback preserving `proto.py`, non-destructive `AGENTS.md`/`CLAUDE.md` pointer merge, and candidate `.agents/scripts/proto.py` (`probe-capabilities`, `configure`, `run-auto`, `metrics`, `snapshot-state`, `verify-progress`) + `forge-loop.sh --once`.
    - Live read-only GitHub API (`https://api.github.com/repos/agateon/forge/issues?state=open&per_page=5`): HTTP 200 (`0` open issues).
  - **Honest §5.6 / §9 Blocker (`F4-C3`)**: `BLOCKED/UNKNOWN` in `.agents/current/RELEASE.json` because the real target-environment probe (`runtime/scripts/proto.py probe-capabilities --json`) found `gh` CLI binary missing in `PATH` (no authenticated GitHub writeback), no local CLI harness (`codex|claude|opencode`) in `PATH`, and `crontab` unavailable.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests (`test_t201_discover_inputs_design_docs_external_feed_revisions_and_allowed_filter`, `test_install_sh_host_asset_boundary_identity_and_local_ref_guard`) to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Verified clauses (target-environment OBSERVED/PASS): F4-C1, F4-C2, F4-C4, F4-C5, F4-C6
- Blocked clauses (missing sandbox §5.6 prerequisites): F4-C3 (`gh` CLI, `codex|claude|opencode` CLI harness, `crontab`)
- Next step: run `T999` on an authorized target host with `gh` CLI + a CLI harness (`codex|claude|opencode`) + `cron`/`systemd` to complete `F4-C3` live §5.6 verification, then run `proto.py check --require-release` and proceed to release.
- `T406` (`F4-C2`, `F4-C6`): `IN_REVIEW` (epoch 70, `reviewer-beta-e70-implement-T406`; `run-auto --push` remote CAS sealing, hardened `verify-progress --require-remote`, `forge-loop.sh --once`; `49 passed`, `sh -n` OK).
