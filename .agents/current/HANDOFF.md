# Handoff

- Goal: `F4` — Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering
- Baseline (`T000`): `DONE` (epoch 54).
- Kickoff Review (`T001`): `DONE` (epoch 56, `verifier-gamma-e56-review-T001`, independent `review_pass`).
- `T401`..`T409` & `T998`: `DONE` (all independently reviewed `review_pass`).
- `T999` (`F4` — Validate the release candidate in the target environment): `BLOCKED` (epoch 82, `worker-t999`, candidate `230b1552042dc5f756743f60de0e116aef3dd01f`).
  - `F4-C1`, `F4-C2`, `F4-C4`, `F4-C5`, `F4-C6`: `OBSERVED` / `PASS` with real target-environment command outputs and SHA-256 digests in `.agents/current/evidence/f4-c*.txt` and `.agents/current/RELEASE.json`.
  - `F4-C3`: `BLOCKED` / `UNKNOWN` per §5.6/§9 `honest_degradation` (`discover-inputs --fetch-github` succeeded live read-only, but `gh` CLI, local CLI harness `codex|claude|opencode`, and `crontab` are absent in this cloud sandbox).
  - Note: On a target host equipped with `gh` CLI, a local CLI harness, and `cron`/`systemd` (and an independent verifier session per `ACCEPTANCE.json` `independent: true`), run `F4-C3` end-to-end and re-verify `T999` to unblock release.
- Environment note: `./.agents/scripts/init.sh` currently runs pytest with repo-internal `.tmp`, causing 2 tests to see the parent `.git` repo; always pass an external `--basetemp` outside the repo when running pytest in this sandbox.
- Next step: Unblock `T999` on a target host with `gh` CLI + local CLI harness + native scheduler to complete `F4-C3` real-environment verification and independent release sign-off.
