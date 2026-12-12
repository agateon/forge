# Forge Prompt Templates (Thin Entry Pointers)

These templates are thin cold-start entry pointers only. Do **not** duplicate lock, CAS, review, or writeback state-machine prose here; authoritative rules live in `.agents/skills/autodev-protocol/SKILL.md` (and `.agents/PROTOCOL.md` on expansion triggers), and platform constraints live in `.agents/adapters/`.

## Template A: Initial Setup & Goal Kickoff

```text
Install or verify Forge in `<REPO_URL>` (fresh `templates/install.sh` leaves `.agents/lock.json` in `halted` ready state with no placeholder Goal; use `--offline --source-dir <bundle> --require-sha` in air-gapped environments).
Read `.agents/skills/autodev-protocol/SKILL.md` and `.agents/PLAYBOOK.md`, inspect Git authority via `proto.py inspect-authority --json`, then initialize a real Goal via `python3 .agents/scripts/proto.py init-goal` (binding Authority Refs, Acceptance Clauses, `ACCEPTANCE.json`, and `T998` -> `T999` ordering when release-gated) and push to `<INTEGRATION_BRANCH>`.
```

## Template B: Recurring Autonomous Execution Wake

```xml
<forge_wake>
  <repo>git_url=<REPO_URL> | branch=<INTEGRATION_BRANCH> | owner=<NODE_NAME></repo>
  <cold_start>
    Clone or fast-forward `<INTEGRATION_BRANCH>`. Read `.agents/skills/autodev-protocol/SKILL.md`, the active `.agents/adapters/<runtime>.md`, and `.agents/PLAYBOOK.md` (load `.agents/PROTOCOL.md` only when `context_expansion_triggers` fires).
    Treat `.agents/current/HANDOFF.md` as non-authoritative navigation; verify against `GOAL.md` (Authority Refs), `TASKS.yaml`, `lock.json`, and `config.json`.
  </cold_start>
  <entry>
    1. Run `python3 .agents/scripts/proto.py project-decide --json` (honoring `project_policy`, `bounded_continuous`, `explicit_stop`, `authorization_revoked`, and `pre_claim_anomaly` via `recover-preclaim`, `discover-inputs`, and `execute-writeback`).
    2. Route by exact `project_action` (`WRONG_BRANCH`, `STOP_REVOKED`, `WAIT_ACTIVE_LEASE`, `RELEASE_OR_RECOVER`, `EXECUTE_SLICE`, `BLOCKED_GOAL`, `RETRY_WRITEBACK`, `ROLLOVER_ARCHIVE_AND_TRIAGE`, `TRIAGE_AND_INIT_GOAL`, `WAIT_FOR_WORK`, `STOP_GOAL_COMPLETED`): exit cleanly on stop/wait actions, run `proto.py run-auto` on `AUTO`, or execute one bounded `AGENT` slice following `execution_contract` from `proto.py dispatch --owner <NODE_NAME> --json` (prefer `--driver-managed` + `proto.py deliver-result` when running under a Driver loop so Workers never directly mutate authoritative `.agents/` state).
  </entry>
</forge_wake>
```
