# Adopting Agateon Forge in Another Repository

This guide explains how to equip any software repository with **Agateon Forge** (*Goal-Driven Autonomous Engineering*).

## Prerequisites

- **Python 3.11+** on the runner/machine (used only to execute `.agents/scripts/*.py`, with zero third-party Python packages required). Your target project can be written in any language (TypeScript, Go, Rust, Python, etc.).

## 1. Install Into Your Repository

### Option A: One-Sentence Agent Bootstrap (Recommended)

Ask any terminal-capable coding agent in your repository:

> Set up `https://github.com/agateon/forge` in this repository (`install.sh --with-ci`, integration branch `dev/auto-dev`) and start working on: `<your goal>`

### Option B: CLI Install

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- . --with-ci
```

*(Pass `--with-auto-pr` to also install `auto-pr.yml`, set `FORGE_REF=<tag|sha>` to pin a release, or run `sh /path/to/forge/templates/install.sh /path/to/your-repo --with-ci` offline.)*

This initializes `.agents/` (`PROTOCOL.md`, `skills/autodev-protocol/SKILL.md`, `scripts/`, `config.json`, `PLAYBOOK.md`, `lock.json`, `current/`), `AGENTS.md`, `CLAUDE.md` (if absent), `.github/workflows/ci.yml` (with `--with-ci`), and adds `.tmp/` to `.gitignore`.

## 2. Configure Project-Specific Rules (Only 2 Files + CI Test Job)

1. **`.agents/config.json`**:
   - `project_name`: Your project name.
   - `default_branch`: Usually `main`.
   - `integration_branch`: Configurable per project (default `dev/auto-dev`, or any branch such as `dev/forge` / `dev/next`). Ensure `.github/workflows/ci.yml` includes the same branch pattern.
   - `hygiene.stale_patterns`: Optional deprecated terms to flag across docs.
   - `hygiene.ignore_globs`: Optional glob patterns (default `[]`, e.g. `["scripts/seed-data/**/*.md"]`) skipped by broken-link, stale-claim, and orphan-doc checks.
   - `hygiene.contract_test_globs` / `hygiene.contract_marker_patterns`: Optional overrides for custom test paths or contract marker syntax.
2. **`.agents/PLAYBOOK.md`**: Document your tech stack, build/test commands, and hard engineering invariants (recommended <= 200 lines).
3. **`.github/workflows/ci.yml` (`project-tests` job)**: Protocol checks (`protocol-gate`) are intentionally separate from business verification. Configure your real build and test command (e.g., `npm ci && npm test`, `pytest -q`, `go test ./...`, `cargo test`) in the `project-tests` job—`auto-pr.yml` refuses to auto-merge unless a non-protocol project test job passes.

   **Unified Reusable Workflow option for `protocol-gate`** (avoids copying gate updates into every host repo while enforcing identical intermediate-PR vs formal-delivery policies; keep the inline `protocol-gate` job if you need per-push `verify-diff` or Connector Adapter 3D staging steps):

   ```yaml
   jobs:
     protocol-gate:
       uses: agateon/forge/.github/workflows/protocol-gate.yml@main
       with:
         ref: ${{ inputs.candidate_sha || github.sha }}
         run_verify_history: ${{ inputs.candidate_sha != '' || github.event_name == 'pull_request' }}
         allow_pending_review: ${{ inputs.candidate_sha == '' && github.event_name == 'pull_request' && github.base_ref != github.event.repository.default_branch }}
         require_release: ${{ inputs.candidate_sha != '' || (github.event_name == 'pull_request' && github.base_ref == github.event.repository.default_branch) }}
         run_hygiene: true
   ```

   - **Intermediate development** (`push` on `integration_branch`/`feat/**`, or `pull_request` into `integration_branch`): runs `proto.py check` + `hygiene_check.py`, and on intermediate PRs runs `verify-history --allow-pending-review` without blocking on `require_release`.
   - **Formal delivery** (`pull_request` into `default_branch`, or `auto-pr.yml` `workflow_call` with `inputs.candidate_sha`): verifies the exact candidate SHA, runs full `verify-history` (requiring independent baseline review and untouched merge-tree state files), and enforces `proto.py check --require-release`.

## 3. Author Your First Goal & Validate

1. Write numbered acceptance clauses (`G1-C1..Cn`) in `.agents/current/GOAL.md` (optional `[P1]`/`[P2]` phase tags for large multi-phase Goals).
2. Define dependency-ordered tasks in `.agents/current/TASKS.yaml` (starting with `T000` bootstrap and ending with `T998` hygiene/audit and optional `T999` end-to-end verification).
3. Optional CLI lifecycle helpers (zero third-party dependencies):
   - Archive a completed Goal cleanly to `.agents/archive/<goal_id>/` and enter `halted` dormant state (preserving `fencing_token`): `python3 .agents/scripts/proto.py archive`
   - Bootstrap a new Goal from a structured JSON spec (with `Authority Refs`, DAG check, `write_scope` overlap warnings, and `T001` holistic kickoff review by default): `python3 .agents/scripts/proto.py init-goal --from-json goal-spec.json`
4. Validate locally:

```bash
python3 .agents/scripts/proto.py check
python3 .agents/scripts/hygiene_check.py
```

*(`hygiene_check.py --strict-contracts` is language-agnostic: it scans project test files across Python, TypeScript/JS, Go, Rust, etc. for `@pytest.mark.contract("G1-C1")`, `contract("G1-C1")`, or comment/tag markers like `// contract: G1-C1` / `# contract: G1-C1`. If `GOAL.md` has no `[P*]` tags, `--phase` safely falls back to all clauses instead of blocking.)*

## File Placement & Retention Rules (For Host Projects)

Every developer and coding agent working in a Forge-enabled repository follows one simple placement contract:

| File Category | Examples | Where It Lives | Commit to Git? | After Goal Completion |
| :--- | :--- | :--- | :--- | :--- |
| **Temporary / scratch** | `commit_msg.txt`, `.pytest_tmp`, probe logs, `forge-loop.pid` | `$TMPDIR` (outside repo) or `.tmp/` | **No** (`.gitignore`) | Discard anytime; never commit |
| **Authoritative specs & designs** | Architecture docs, ADRs, Spec Kit `specs/<feat>/{spec.md,plan.md}` | Project `docs/` or `specs/`; link in `GOAL.md` (`Authority Refs`) | **Yes** | **Keep permanently** alongside code (never duplicate into `.agents/current/`) |
| **Cross-turn decisions & notes** | Irreversible interface agreements, environment gotchas | `.agents/current/DECISIONS.md` (distill long-term rules back to `docs/`) | **Yes** | Archived with Goal |
| **Active Goal state** | `GOAL.md`, `TASKS.yaml`, `HANDOFF.md`, `PROGRESS.jsonl`, `ACCEPTANCE.json` | `.agents/current/` | **Yes** | Moved intact to `.agents/archive/<goal-id>/` via `proto.py archive` (read-only) |
| **Target-environment evidence** | Sanitized run logs, screenshots, `RELEASE.json`, `L3-EVIDENCE.md` | `.agents/current/evidence/` & `.agents/current/` | **Yes** (sanitized, compact) | Archived intact with Goal for auditability |
| **Protocol assets & config** | `PROTOCOL.md`, `scripts/`, `skills/`, `config.json`, `PLAYBOOK.md`, `lock.json` | `.agents/` top level | **Yes** | **Keep permanently**; upgrade via `install.sh` |

## 4. Execution Modes & Multi-Harness Matrix

| Mode | Best For | How to Run |
| :--- | :--- | :--- |
| **Continuous Self-Driving (`forge-loop.sh`)** | Local CLI runners (`codex`, `claude`, `opencode`, `dsh`) without timers | `sh .agents/scripts/forge-loop.sh --harness codex --owner local-codex` |
| **Scheduled Unattended (Template B)** | Cloud sandboxes with native timers (Gemini Task) or `crontab` / CI `schedule:` | Use Template B in `.agents/PROTOCOL.md` with platform adapter 3A/3B/3C |
| **Interactive Session (e.g. ChatGPT Work)** | Human-in-the-loop planning, review, or feature PRs | Work on `feat/*` branches via PRs; do not push uncoordinated commits to `integration_branch` |

**Multi-Harness Rules**:
- Only Native Git nodes following the FSM or Connector nodes following the [Connector adapter](../.agents/CONNECTOR-ADAPTER.md) may update `integration_branch`. Both require non-force coordination, exact candidate checks and the same independent review obligations.
- `forge-loop.sh` spawns a **fresh isolated process** per task slice so `IMPLEMENT` and `IN_REVIEW` never share the same context window.

## Release eligibility & concurrent-base protection

Use the [release acceptance records](../.agents/RELEASE-ACCEPTANCE.md) to define Goal obligations and retain candidate-bound observations for T999. Existing installations that use the optional CI and auto-merge workflows can adopt the updated templates after reviewing project-specific workflow changes.

When enabling `auto-pr.yml`, protect exact-candidate merges against concurrent `default_branch` updates at two layers:
1. **Workflow serialization (built-in)**: `auto-pr.yml` places the `merge` job in `concurrency: { group: auto-pr-merge-${{ needs.prepare.outputs.base }}, cancel-in-progress: false }` so concurrent Auto-PR runs never race each other between `CHECKED_BASE == CURRENT_BASE` and `gh pr merge`.
2. **Repository rule (recommended for manual/external merges)**: Enable GitHub Branch Protection or a Repository Ruleset on `default_branch` with **Require branches to be up to date before merging** (`strict: true`) and required checks (`protocol-gate`, `project-tests`), or enable **GitHub Merge Queue** so the server atomically rejects merges if `default_branch` moves outside `auto-pr.yml`.
