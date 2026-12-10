# Handoff

- Goal: `F2` — Forge v0.3.1 Independent Production Acceptance & Autonomous Convergence
- Verified clauses: none yet
- Unverified clauses: F2-C1, F2-C2, F2-C3, F2-C4
- Completed:
  - `T000`: baseline health verified under promoted `v0.3.0` controller (`ac4307f`, 14/14 asset SHA-256 match, 70/70 unit tests pass, `proto.py check` and `hygiene_check.py` pass).
  - `T001`: `.agents/current/ACCEPTANCE.json` (`799a620`) passed independent kickoff review (`forge-coord-e28-review-T001`, epoch 28).
  - `T201`: multi-source input discovery (`discover_inputs` / `discover-inputs`), dormant `halted` new/updated-input wake in `compute_project_decision` / `project-decide`, and idempotent real external writeback execution (`cmd_execute_writeback` / `execute-writeback`) in `runtime/scripts/proto.py` (`24b43d0`) passed independent review (`forge-coord-e30-review-T201`, epoch 30, 32/32 `test_autodev_protocol.py` tests passed, `# contract: F2-C1` coverage verified, controller/workflow boundary clean).
- In review:
  - `T202`: unified `compute_project_decision` across `proto.py dispatch` (`--inputs-file` / `--fetch-github`, `DISPATCH` for all 5 actionable project actions, `STOP` for stop/wait/blocked/error states, backward-compatible schema + `project_action`/`discovered_inputs`/`queued_sources`/`pending_writebacks`), `runtime/scripts/forge-loop.sh` (removed silent `|| true`, added `--inputs-file`/`FORGE_INPUTS_FILE` & `--fetch-github`/`FORGE_FETCH_GITHUB`, POSIX `sh -n` clean), all 4 runtime driver docs (`runtime/PROTOCOL.md`, `runtime/skills/autodev-protocol/SKILL.md`, `runtime/TEMPLATES.md`, `runtime/adapters/README.md`), and `# contract: F2-C2` mechanism tests in `tests/unit/test_autodev_protocol.py` (34/34 passed, 75/75 full unit suite passed, both `hygiene_check.py` passed).
- Next step: independent `REVIEW` of `T202`.
