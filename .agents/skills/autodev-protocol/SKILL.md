---
name: autodev-protocol
description: Use when the user asks to check Forge progress, advance one round, or start continuous autonomous development using `.agents/scripts/proto.py`.
---

# AutoDev Protocol Skill (Progressive Disclosure Entrypoint)

Do **not** memorize or recite `.agents/PROTOCOL.md` from memory. Drive every state transition through `.agents/scripts/proto.py` and load `.agents/PROTOCOL.md` only when resolving an edge case.

## Select transport, runtime adapter, and driver

Load **only** the single runtime adapter file matching your active environment from [`.agents/adapters/README.md`](../../adapters/README.md):
- `gemini-task-sandbox` → [`adapters/gemini-task-sandbox.md`](../../adapters/gemini-task-sandbox.md) (cloud single-command zero-popup sandbox)
- `dsh` → [`adapters/dsh.md`](../../adapters/dsh.md) (DSH local sandbox)
- `local-cli` → [`adapters/local-cli.md`](../../adapters/local-cli.md) (OpenCode / Claude Code / Codex / local shell)
- `connector-3d` → [`adapters/connector-3d.md`](../../adapters/connector-3d.md) (GitHub Connector without networked Git shell; requires adapted project CI and exact staging commits—never treat a partial checkout or fabricated SHA as a candidate)

Scheduled, continuous, coordinator-dispatched, and interactive drivers share this loop. In a bounded chat, advance eligible turns while the session is active, then leave a durable handoff; do not promise unattended execution or review your own work.

## User Intent Routing (Short Commands)

Always sync to `integration_branch` (from `.agents/config.json`) first — **never** read `.agents/` state or claim tasks on `main` (run each `git` command separately if your runtime adapter forbids command chaining):
`git fetch origin <branch>` → `git checkout <branch>` → `git pull --ff-only`

- **"Check Forge status / progress"**: Run `python3 .agents/scripts/proto.py status` on `integration_branch` and report branch, lock owner, task counts, and next task.
- **"Start autonomous development" (Driver Priority Order)**:
  1. Switch to `integration_branch` and run `python3 .agents/scripts/proto.py status`.
  2. Select the highest-priority driver supported by your runtime and drive tasks **serially** until `STOP` (`SKIP` / `SKIP_CAPABILITY` / `BLOCKED_ALL` / `completed`):
     - **Priority 1 — Continuous External Loop (Unattended Shell/Terminal)**: Start `sh .agents/scripts/forge-loop.sh --harness <codex|claude|opencode> --owner <SLOT_ID>` (spawns a fresh isolated process per slice; auto-selects `.agents/adapters/local-cli.md` or override with `--adapter <id>`).
     - **Priority 2 — Coordinator SubAgent / Child-Process Dispatch (Preferred in Interactive Harnesses)**: Keep the parent coordinator session lightweight (do **not** load bulky source files or debug logs in the coordinator). Loop serially: pull `integration_branch`, run `python3 .agents/scripts/proto.py dispatch --owner <SLOT_ID> [--adapter <id>] --json`, and while `action == "DISPATCH"`, spawn **one** fresh SubAgent with `worker_prompt` (or run `child_process_cmd` via shell when native SubAgents are unavailable), wait for its <= 6-line summary, then dispatch the next slice. Never dispatch parallel SubAgents on the same `integration_branch` (single-lock CAS); each slice gets a distinct `worker_owner` so author and reviewer identities stay strictly isolated. If a worker exits `3` (`STALE_DISPATCH`) or loses lock CAS, discard the stale packet, sync `integration_branch`, and recompute `proto.py dispatch`; if a worker exits non-zero with a real failure, inspect the summary/error and recover or stop instead of treating it as success.
     - **Priority 3 — Scheduled Unattended Mode (Timer/Cron)**: Create a recurring timer using Template B in [`.agents/TEMPLATES.md`](../../TEMPLATES.md) when the platform cannot run continuously (e.g., cloud cron sandboxes) or the user explicitly requests scheduled mode.
     - **Priority 4 — Single-Session Interactive Fallback**: Only when neither external loop nor SubAgent/child-process delegation is available, loop the 5-step cycle directly inside the active session (still **forbidden** from self-reviewing `IN_REVIEW`—hand off or stop for another session/node).
- **"Plan / start a new Goal: `<idea>`"**: Archive any previous Goal first (`python3 .agents/scripts/proto.py archive`), reuse existing repository authority docs (when Spec Kit is installed, invoke its native upstream skills using your harness syntax—e.g. `/speckit.specify` / `/speckit-specify`, `clarify`, `plan`, `analyze`—and link `spec.md`/`plan.md` in `GOAL.md` `Authority Refs` without duplicating files; **never** run `/speckit.implement` or dual-maintain `tasks.md` as live state—`.agents/current/TASKS.yaml` is the sole task state source), and materialize via `python3 .agents/scripts/proto.py init-goal --from-json <spec.json>` (default `--acceptance-mode task` inserts `T001` holistic kickoff quality review before any functional task can run).
- **"Advance one round"**: Execute the 5-step loop below once.

## 5-Step Executable Loop

1. **Compute Next Action (Before Locking)**:
   Run `python3 .agents/scripts/proto.py next --json` (pass `--capabilities <caps>` if this node has local harness capabilities).
   - If `decision` is `WRONG_BRANCH`: switch to `integration_branch` and pull before continuing.
   - If `decision` is `SKIP`, `SKIP_CAPABILITY`, or `BLOCKED_ALL`: exit immediately without locking.
   - If `decision` is `RECOVER_RELEASE`: verify the release PR and default-branch CI status per `.agents/PROTOCOL.md` §2.2.4.
2. **Acquire Named Lease**:
   Run `python3 .agents/scripts/proto.py lock --owner <SLOT_ID>` (following your runtime adapter's commit/push discipline—e.g. `--write-commit-msg "$TMPDIR/commit_msg.txt"` + `git commit -F` in single-command sandboxes). If `proto.py lock` exits `2` (expired takeover blocked the last task), commit & push `.agents/current/TASKS.yaml` + `.agents/lock.json` and exit. Non-zero push exit = immediate `SKIP` (never pull/rebase/retry).
3. **Bootstrap, File Hygiene & Minimal Context**:
   Run `./.agents/scripts/init.sh` and enforce the 3-zone workspace boundary (works with any host directory layout): (a) **Product truth** (code, tests, CI, and existing evergreen docs updated in place—never add per-Goal/per-Task scratch files here); (b) **Active Goal box** (`.agents/current/` + `.agents/current/evidence/` only, archived intact via `proto.py archive`, no standalone per-task `.md`); (c) **Scratch** (`$TMPDIR` or gitignored `.tmp/`, never tracked). Start with `.agents/PLAYBOOK.md`, `.agents/current/{GOAL.md,TASKS.yaml,DECISIONS.md,HANDOFF.md}`, recent `PROGRESS.jsonl` and task `context_files`. Follow references to requirements, design and evidence when integration or impact differs from the handoff.
4. **Execute One Slice & Pass Blocking Gates (Turn-Isolated)**:
   - `REVIEW`: Audit test diffs, assertions, and `write_scope`; `review_pass` -> `DONE`; `review_reject` -> return to `TODO` and increment `review_rounds + 1` (only on reject). **Never auto-pass a task with real acceptance blockers** just because `review_rounds` reached the soft threshold—prioritize autonomous fix, re-scoping/splitting, or recovery, and set `BLOCKED` only when unable to resolve autonomously.
   - `IMPLEMENT` / `REWORK`: Follow BDD/TDD using the project's native test runner, bind Goal clauses with language-agnostic contract markers (`@pytest.mark.contract("G*-Cn")`, `contract("G*-Cn")`, or `// contract: G*-Cn` / `# contract: G*-Cn`), run `verify_cmd`, and set `IN_REVIEW` (only non-protected Markdown matching `doc_only_globs` may go straight to `DONE`).
   - **Goal continuity & autonomous remediation**. Reconcile `HANDOFF.md` against `GOAL.md`, `Authority Refs`, and the current candidate every turn. Never treat all tasks `DONE` as Goal achieved:
     - **Holistic kickoff review (`T001`)**: Independent review verifies semantic completeness across user intent, specs, design, plan, and `ACCEPTANCE.json` (never judge quality by clause-link ratio alone).
     - **Convergence (`T998`)**: Audit the integrated candidate against `GOAL.md` and `Authority Refs` (when Spec Kit is installed, you may run its read-only `converge` skill as gap discovery input, then translate any gaps into `.agents/current/TASKS.yaml` rather than executing Spec Kit `tasks.md`). Review `hygiene_check.py` `INFO`/`WARN` items (orphan docs, oversized evidence) semantically—never blindly delete valid host assets; decide per item to link/keep, distill into existing evergreen docs, or remove obsolete scratch. If gaps remain, append remediation tasks (`plan_update`), add them to `T998.depends_on`, and keep `T998` `TODO` until zero gaps remain.
     - **Acceptance remediation (`T999`)**: If target-environment testing observes a solvable product defect (`OBSERVED/FAIL`), do **not** escalate to `BLOCKED`; record the counterexample, append a fix task, return `T999` to `TODO`, and re-verify affected obligations on the new candidate SHA. Only mark `BLOCKED/UNKNOWN` for non-autonomously-resolvable external blockers (e.g. missing credentials or unavailable target runtime).
   - **Turn-isolated gating**: Run `verify_cmd`, `python3 .agents/scripts/proto.py check`, and `python3 .agents/scripts/proto.py verify-diff --base-ref auto --task-id <ID> --strict-scope` first and confirm every command exits `0` **before** issuing `proto.py unlock`, `git add`, `git commit`, or `git push` in subsequent turns.
5. **Fencing Check & Release**:
   Run `git fetch`, verify remote `.agents/lock.json` still matches your `owner` and `fencing_token`, run `python3 .agents/scripts/proto.py unlock` (or enter `releasing` when the Goal is ready, real project tests pass and `proto.py check --require-release` validates T999), commit, and push in a separate turn.
