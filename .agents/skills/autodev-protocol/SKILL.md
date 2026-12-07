---
name: autodev-protocol
description: Use when the user asks to check Forge progress, advance one round, or start continuous autonomous development using `.agents/scripts/proto.py`.
---

# AutoDev Protocol Skill (Progressive Disclosure Entrypoint)

Do **not** memorize or recite `.agents/PROTOCOL.md` from memory. Drive every state transition through `.agents/scripts/proto.py` and load `.agents/PROTOCOL.md` only when resolving an edge case.

## User Intent Routing (Short Commands)

Always sync to `integration_branch` (from `.agents/config.json`) first — **never** read `.agents/` state or claim tasks on `main`:
`git fetch origin <branch> && git checkout <branch> && git pull --ff-only`

- **"Check Forge status / progress"**: Run `python3 .agents/scripts/proto.py status` on `integration_branch` and report branch, lock owner, task counts, and next task.
- **"Start autonomous development" (Default: Continuous Self-Driving, No Timer)**:
  1. Switch to `integration_branch` and run `python3 .agents/scripts/proto.py status`.
  2. Drive tasks **continuously one after another** until `SKIP` / `BLOCKED_ALL` / `completed`:
     - If running from a shell/CLI driver: start `sh .agents/scripts/forge-loop.sh --harness <codex|claude|opencode> --owner <SLOT_ID>` (spawns a fresh isolated session per task slice).
     - If running inside an active agent session (e.g., DSH / Claude Code / Codex): loop the 5-step cycle continuously (`lock` -> work -> gates -> `unlock` & `push` -> `proto.py next --json` for the next slice), **spawning a fresh subagent for `REVIEW` turns** so the author never reviews its own code.
  3. Only create a recurring timer (Template B in `.agents/PROTOCOL.md`) when the platform cannot run continuously (e.g., cloud cron sandboxes) or the user explicitly requests scheduled mode.
- **"Advance one round"**: Execute the 5-step loop below once.

## 5-Step Executable Loop

1. **Compute Next Action (Before Locking)**:
   Run `python3 .agents/scripts/proto.py next --json` (pass `--capabilities <caps>` if this node has local harness capabilities).
   - If `decision` is `WRONG_BRANCH`: switch to `integration_branch` and pull before continuing.
   - If `decision` is `SKIP`, `SKIP_CAPABILITY`, or `BLOCKED_ALL`: exit immediately without locking.
   - If `decision` is `RECOVER_RELEASE`: verify the release PR and default-branch CI status per `.agents/PROTOCOL.md` §2.2.4.
2. **Acquire Named Lease**:
   Run `python3 .agents/scripts/proto.py lock --owner <SLOT_ID>` (in `gemini-task-sandbox`, pass `--write-commit-msg "$TMPDIR/commit_msg.txt"` and commit via `git commit -F "$TMPDIR/commit_msg.txt"` in an isolated turn before pushing in the next turn). Non-zero push exit = immediate `SKIP` (never pull/rebase/retry).
3. **Bootstrap & Load Minimal Context**:
   Run `./.agents/scripts/init.sh` (all temporary/scratch files must use `$TMPDIR`, falling back only to gitignored `.tmp/`). Read only `.agents/PLAYBOOK.md`, `.agents/current/{GOAL.md,TASKS.yaml,DECISIONS.md,HANDOFF.md}`, the last 5 lines of `PROGRESS.jsonl`, and the target task's `context_files`.
4. **Execute One Slice & Pass Blocking Gates (Turn-Isolated)**:
   - `REVIEW`: Audit test diffs, assertions, and `write_scope`; `review_pass` -> `DONE`; `review_reject` -> return to `TODO` and increment `review_rounds + 1` (only on reject).
   - `IMPLEMENT` / `REWORK`: Follow BDD/TDD, bind `@pytest.mark.contract("G*-Cn")`, run `verify_cmd`, set `IN_REVIEW` (only pure non-protected Markdown changes may go straight to `DONE`).
   - **Turn-isolated gating**: Run `verify_cmd`, `python3 .agents/scripts/proto.py check`, and `python3 .agents/scripts/proto.py verify-diff --base-ref HEAD --task-id <ID> --strict-scope` first and confirm every command exits `0` **before** issuing `proto.py unlock`, `git add`, `git commit`, or `git push` in subsequent turns.
5. **Fencing Check & Release**:
   Run `git fetch`, verify remote `.agents/lock.json` still matches your `owner` and `fencing_token`, run `python3 .agents/scripts/proto.py unlock` (or enter `releasing` when all tasks including `T998`/`T999` are `DONE`), commit, and push in a separate turn.
