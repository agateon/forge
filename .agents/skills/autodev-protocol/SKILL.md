---
name: autodev-protocol
description: Execute one autonomous Goal-driven development, review, or gate round using the AutoDev Protocol v7.0 deterministic state-machine CLI (`proto.py`) and hygiene gates.
---

# AutoDev Protocol Skill (Progressive Disclosure Entrypoint)

Do **not** memorize or recite `.agents/PROTOCOL.md` from memory. Drive every state transition through the deterministic CLI `.agents/scripts/proto.py` and load `.agents/PROTOCOL.md` only when resolving an edge case.

## Step 0: Verify Branch & Status First

Never inspect `.agents/` state or claim tasks on `main` / default branch.
- Run `python3 .agents/scripts/proto.py status` first.
- If it reports `WRONG_BRANCH`, immediately switch to `integration_branch` from `.agents/config.json` and fast-forward (`git fetch origin <branch> && git checkout <branch> && git pull --ff-only`).
- When the user asks to start continuous autonomous development, activate this platform's native scheduled task (if supported) or run `sh .agents/scripts/forge-loop.sh --harness <codex|claude|opencode> --owner <SLOT_ID>`.

## 5-Step Executable Loop

1. **Compute Next Action (Before Locking)**:
   Run `python3 .agents/scripts/proto.py next --json` (pass `--capabilities <caps>` if this node has local harness capabilities).
   - If `decision` is `WRONG_BRANCH`: switch to `integration_branch` and pull before continuing.
   - If `decision` is `SKIP`, `SKIP_CAPABILITY`, or `BLOCKED_ALL`: exit immediately without locking.
   - If `decision` is `RECOVER_RELEASE`: verify the release PR and default-branch CI status per `.agents/PROTOCOL.md` §2.2.4.
2. **Acquire Named Lease**:
   Run `python3 .agents/scripts/proto.py lock --owner <SLOT_ID>` (in `gemini-task-sandbox`, pass `--write-commit-msg "$TMPDIR/commit_msg.txt"` and commit via `git commit -F "$TMPDIR/commit_msg.txt"` in an isolated turn before pushing in the next turn). Non-zero push exit = immediate `SKIP` (never pull/rebase/retry).
3. **Bootstrap & Load Minimal Context**:
   Run `./.agents/scripts/init.sh` (all temporary/scratch files must use `$TMPDIR`, falling back only to gitignored `.tmp/`; never invent ad-hoc temp directories inside the repo). Read only `.agents/PLAYBOOK.md`, `.agents/current/{GOAL.md,TASKS.yaml,DECISIONS.md,HANDOFF.md}`, the last 5 lines of `PROGRESS.jsonl`, and the target task's `context_files`.
4. **Execute One Slice & Pass Blocking Gates (Turn-Isolated)**:
   - `REVIEW`: Audit test diffs, assertions, and `write_scope`; `review_pass` -> `DONE`; `review_reject` -> return to `TODO` and increment `review_rounds + 1` (only on reject).
   - `IMPLEMENT` / `REWORK`: Follow BDD/TDD, bind `@pytest.mark.contract("G*-Cn")`, run `verify_cmd`, set `IN_REVIEW` (only pure non-protected Markdown changes may go straight to `DONE`).
   - **Turn-isolated gating**: Run `verify_cmd`, `python3 .agents/scripts/proto.py check`, and `python3 .agents/scripts/proto.py verify-diff --base-ref HEAD --task-id <ID> --strict-scope` first and confirm every command exits `0` **before** issuing `proto.py unlock`, `git add`, `git commit`, or `git push` in subsequent turns.
5. **Fencing Check & Release**:
   Run `git fetch`, verify remote `.agents/lock.json` still matches your `owner` and `fencing_token`, run `python3 .agents/scripts/proto.py unlock` (or enter `releasing` when all tasks including `T998`/`T999` are `DONE`), commit, and push in a separate turn.
