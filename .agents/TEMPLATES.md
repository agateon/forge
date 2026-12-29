# Forge Prompt Templates (Thin Entry Pointers)

These templates are thin cold-start entry pointers only. Do **not** duplicate lock, CAS, review, or writeback state-machine prose here; authoritative rules live in `.agents/skills/autodev-protocol/SKILL.md` (and `.agents/PROTOCOL.md` on expansion triggers), and platform constraints live in `.agents/adapters/`.

## Template A: Initial Setup & Goal Kickoff

```text
Install or verify Forge in `<REPO_URL>` (fresh `templates/install.sh` leaves unified `.agents/coordination.json` halted with no placeholder Goal — legacy v0.4.8 layouts remain backward-compatible via `proto.py migrate-v05`; use `--offline --source-dir <bundle> --require-sha` in air-gapped environments).
Read `.agents/skills/autodev-protocol/SKILL.md` and `.agents/PLAYBOOK.md`, inspect Git authority via `proto.py inspect-authority --json`, then initialize a real Goal via `python3 .agents/scripts/proto.py init-goal` (binding Authority Refs (including the project release policy when release-oriented), optional Delivery & Release Intent, Acceptance Clauses, `ACCEPTANCE.json`, and `T998` -> `T999` ordering when release-gated) and push to `<INTEGRATION_BRANCH>`.
```

## Template B: Recurring Autonomous Execution Wake

```xml
<forge_wake>
  <repo>git_url=<REPO_URL> | branch=<INTEGRATION_BRANCH> | owner=<NODE_NAME></repo>
  <cold_start>
    Clone or fast-forward `<INTEGRATION_BRANCH>`. Read `.agents/skills/autodev-protocol/SKILL.md`, the active `.agents/adapters/<runtime>.md`, and `.agents/PLAYBOOK.md` (load `.agents/PROTOCOL.md` only when `context_expansion_triggers` fires).
    Treat `.agents/goals/<goal_id>/HANDOFF.md` as non-authoritative navigation; verify against `GOAL.md` (Authority Refs), `TASKS.yaml`, `.agents/coordination.json`, and `config.json` (legacy v0.4.8 layouts remain backward-compatible until migrated).
  </cold_start>
  <entry>
    1. Run `python3 .agents/scripts/proto.py project-decide --json` (honoring `project_policy`, `bounded_continuous`, `explicit_stop`, `authorization_revoked`, and `pre_claim_anomaly` via `recover-preclaim`, `discover-inputs`, and `execute-writeback`).
    2. Route by exact `project_action` (`WRONG_BRANCH`, `STOP_REVOKED`, `WAIT_ACTIVE_LEASE`, `RELEASE_OR_RECOVER`, `EXECUTE_SLICE`, `BLOCKED_GOAL`, `RETRY_WRITEBACK`, `ROLLOVER_ARCHIVE_AND_TRIAGE`, `TRIAGE_AND_INIT_GOAL`, `WAIT_FOR_WORK`, `STOP_GOAL_COMPLETED`): exit cleanly on stop/wait actions, run `proto.py run-auto` on `AUTO`, or execute bounded `AGENT` work following the full `execution_contract` (`quality_obligations`, `stage_obligations`, `goal_context`, `verify_cmd`, `session_policy`) from `proto.py dispatch --owner <NODE_NAME> --json` (bounded same-role `IMPLEMENT`/`REWORK` continuation allowed after clean per-slice settlement when budget permits; fresh independent session required at `T001`/`REVIEW`/`T998`/`T999`; prefer `--driver-managed` + `proto.py deliver-result` under a Driver loop).
    3. For `RELEASE.json`, record top-level `"verdict": "PASS"` (quality verdict; distinct from Goal lifecycle state `ACCEPTED` / `COMPLETED` in `.agents/coordination.json`).
    4. Closure ordering: trusted delivery projections (`Forge-Delivery-Projection: v1`) MUST be merged onto `main` via **merge commit (`--merge` / `merge_method: "merge"` / `git merge --no-ff`)** — NEVER squash or rebase — across GitHub (including manual merges bypassing `auto-pr.yml`) and equivalent Git hosts (GitLab, Gitea, Bitbucket). After host merge, run `python3 .agents/scripts/proto.py verify-landed-delivery --goal <G> --base-ref main --projection-ref <sha_or_branch> --json` on actual `main` (confirming true ancestry of both `projection_sha` and `candidate_sha`, never substituting "PR merged", identical tree, or green CI) before declaring trusted delivery complete or running `cleanup-goal-branch`. For **release-oriented Goals** (`stable_release` / `pre_release`), run (a) quality acceptance (`T999`, `RELEASE.json` `"verdict": "PASS"`), (b) merge-commit delivery projection to `main` with `--no-archive` + `verify-landed-delivery`, (c) live release verification (annotated tag on merged `main`, Release workflow + artifact `sha256sum`, `main` consistency), then (d) final trusted archive (`proto.py archive`). For **`source_delivery` Goals**, close after quality acceptance + merge-commit delivery projection to `main` + `verify-landed-delivery` + archive (no version bump, tag, or formal Release required).
  </entry>
</forge_wake>
```
