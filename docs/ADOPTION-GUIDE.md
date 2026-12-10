# Adopting Agateon Forge in Another Repository

This guide explains how to equip any new or existing software repository with **Agateon Forge** (*Goal-Driven Autonomous Engineering*).

## Prerequisites

- **Python 3.11+** on the runner/machine (used only to execute `.agents/scripts/*.py` and the staged installer, with zero third-party Python packages required). Your target project can be written in any language (TypeScript, Go, Rust, Python, etc.).

## 1. Install or Upgrade Into Your Repository

### Option A: One-Sentence Agent Bootstrap (Recommended)

Ask any terminal-capable coding agent in your repository:

> Set up `https://github.com/agateon/forge` in this repository (`install.sh --with-ci`, integration branch `dev/auto-dev`) and start working on: `<your goal>`

### Option B: CLI Install (Pinned Release or `main`)

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/v0.2.2/templates/install.sh | FORGE_REF=v0.2.2 bash -s -- . --with-ci
```

*(Pass `--with-auto-pr` to also install `auto-pr.yml`, `--require-sha` to fail unless an immutable 40-char commit SHA is resolved, `--source-dir /path/to/forge` or `sh /path/to/forge/templates/install.sh /path/to/your-repo --with-ci` offline, or omit `FORGE_REF` to install from `main`.)*

### Staged Atomic Install, Rollback, Immutable SHA & `.agents/forge-install.json` (v0.3.0)

`templates/install.sh` is driven strictly by `runtime/manifest.json` so only necessary Forge runtime assets and missing starter templates are installed—Forge internal research docs, tests, release scripts, and history are never copied into host repositories:

- **Immutable SHA resolution**: For remote installs, `install.sh` resolves `--ref` / `FORGE_REF` to a single 40-character commit SHA (via `git ls-remote`, or directly when a 40-char SHA is supplied) so every asset in one installation comes from the exact same commit. For local `--source-dir` / checkout installs, `install.sh` records the actual checkout `HEAD` SHA and refuses to proceed if an explicit `--ref` does not match the checked-out commit.
- **Staged atomic swap & automatic rollback**: All runtime assets and missing init templates are fetched into a temporary staging directory on the target filesystem, verified for completeness, Python syntax, and SHA-256 digests, and backed up before atomic replacement (`os.replace`). If any swap step fails mid-upgrade, `install.sh` automatically restores every backed-up file and removes partially created files so old and new Forge versions are never mixed.
- **Host state preservation**: Re-running `install.sh` (including upgrading a `v0.2.2` host to `v0.3.0`) refreshes managed runtime assets (`PROTOCOL.md`, `RELEASE-ACCEPTANCE.md`, `TEMPLATES.md`, `adapters/`, `skills/autodev-protocol/SKILL.md`, `scripts/`) and applies legacy migrations while preserving host-owned state: `.agents/config.json` (including `project_policy`), `.agents/PLAYBOOK.md`, `.agents/lock.json`, `.agents/project-state.json`, `.agents/current/`, `.agents/archive/`, `AGENTS.md`, `CLAUDE.md`, and CI workflows.
- **Installation identity (`.agents/forge-install.json`)**: Every completed install or upgrade atomically writes `.agents/forge-install.json` recording `version` (SemVer from `VERSION`), `commit_sha` (resolved 40-char SHA or `null` in unversioned offline copies), `source_ref`, `source_origin`, `source_dirty`, `installed_at`, `manifest_sha256`, and per-file SHA-256 digests (`assets`) for all installed runtime files.

## 2. Configure Project-Specific Rules (2 Files + CI Test Job + Integration Branch)

1. **`.agents/config.json`**:
   - `project_name`: Your project name.
   - `default_branch`: Usually `main`.
   - `integration_branch`: Configurable per project (default `dev/auto-dev`, or any branch such as `dev/forge` / `dev/next`). Ensure `.github/workflows/ci.yml` includes the same branch pattern.
   - `hygiene.stale_patterns`: Optional deprecated terms to flag across docs.
   - `hygiene.ignore_globs`: Optional glob patterns (default `[]`, e.g. `["scripts/seed-data/**/*.md"]`) skipped by broken-link, stale-claim, and orphan-doc checks.
   - `hygiene.standard_entrypoints`: Optional list of root/index Markdown files recognized as non-orphan entrypoints.
   - `hygiene.max_evidence_file_kb`: Non-blocking warning threshold for `.agents/current/evidence/` files (default `512` KB).
   - `hygiene.contract_test_globs` / `hygiene.contract_marker_patterns`: Optional overrides for custom test paths or contract marker syntax.
2. **`.agents/PLAYBOOK.md`**: Document your tech stack, build/test commands, and hard engineering invariants (recommended <= 200 lines).
3. **`.github/workflows/ci.yml` (`project-tests` job)**: Protocol checks (`protocol-gate`) are intentionally separate from business verification. Configure your real build and test command (e.g., `npm ci && npm test`, `pytest -q`, `go test ./...`, `cargo test`) in the `project-tests` job—`auto-pr.yml` refuses to auto-merge unless a non-protocol project test job passes.

   **Unified Reusable Workflow option for `protocol-gate`** (avoids copying gate updates into every host repo while enforcing identical intermediate-PR vs formal-delivery policies; pin `@v0.2.2` or `@main`, and keep the inline `protocol-gate` job if you need per-push `verify-diff` or Connector Adapter 3D staging steps):

   ```yaml
   jobs:
     protocol-gate:
       uses: agateon/forge/.github/workflows/protocol-gate.yml@v0.2.2
       with:
         ref: ${{ inputs.candidate_sha || github.sha }}
         run_verify_history: ${{ inputs.candidate_sha != '' || github.event_name == 'pull_request' }}
         allow_pending_review: ${{ inputs.candidate_sha == '' && github.event_name == 'pull_request' && github.base_ref != github.event.repository.default_branch }}
         require_release: ${{ inputs.candidate_sha != '' || (github.event_name == 'pull_request' && github.base_ref == github.event.repository.default_branch) }}
         run_hygiene: true
   ```

   - **Intermediate development** (`push` on `integration_branch`/`feat/**`, or `pull_request` into `integration_branch`): runs `proto.py check` + `hygiene_check.py`, and on intermediate PRs runs `verify-history --allow-pending-review` without blocking on `require_release`.
   - **Formal delivery** (`pull_request` into `default_branch`, or `auto-pr.yml` `workflow_call` with `inputs.candidate_sha`): verifies the exact candidate SHA, runs full `verify-history` (requiring independent baseline review and untouched merge-tree state files), and enforces `proto.py check --require-release`.
4. **Create & switch to your integration branch**: Before running `proto.py status` or claiming tasks, create `integration_branch` from `default_branch` (e.g. `git checkout -b dev/auto-dev`).

## 3. Author Your First Goal & Validate

1. Write numbered acceptance clauses (`G1-C1..Cn`) in `.agents/current/GOAL.md` (optional `[P1]`/`[P2]` phase tags for large multi-phase Goals).
2. Define dependency-ordered tasks in `.agents/current/TASKS.yaml` (starting with `T000` bootstrap and ending with `T998` hygiene/audit and optional `T999` end-to-end verification).
3. Optional CLI lifecycle helpers (zero third-party dependencies):
   - Archive a completed Goal cleanly to `.agents/archive/<goal_id>/` and enter `halted` dormant state (preserving `fencing_token`): `python3 .agents/scripts/proto.py archive`
   - Bootstrap a new Goal from a structured JSON spec (with `Authority Refs`, DAG check, `write_scope` overlap warnings, and `T001` holistic kickoff review by default): `python3 .agents/scripts/proto.py init-goal --from-json goal-spec.json`
4. Validate locally on `integration_branch`:

```bash
python3 .agents/scripts/proto.py check
python3 .agents/scripts/hygiene_check.py
```

*(If `hygiene_check.py` flags existing host directories or standalone docs, follow its printed `.agents/config.json` hints to whitelist `hygiene.ignore_globs` or `hygiene.standard_entrypoints`. `hygiene_check.py --strict-contracts` is language-agnostic: it scans project test files across Python, TypeScript/JS, Go, Rust, etc. for `@pytest.mark.contract("G1-C1")`, `contract("G1-C1")`, or comment/tag markers like `// contract: G1-C1` / `# contract: G1-C1`. If `GOAL.md` has no `[P*]` tags, `--phase` safely falls back to all clauses instead of blocking.)*

## Workspace 3-Zone Hygiene Contract (Project-Agnostic)

Instead of hardcoding directory names, Forge separates files by lifecycle so any existing host repository keeps its own directory structure intact:

| Zone | 6-Month Survival Test | Boundary | Git & Retention |
| :--- | :--- | :--- | :--- |
| **Product truth** | Will the product or a future teammate still consume this after the Goal ends? | Your repository's existing code, test, CI, and evergreen doc layout | Tracked; update in place (never add per-Goal/per-Task scratch files) |
| **Active Goal box** | Serves only the current Goal's plan, decisions, handoff, or L3 evidence | `.agents/current/` & `.agents/current/evidence/` (link external specs via `GOAL.md` `Authority Refs`, no per-task `.md`) | Tracked; archived intact to `.agents/archive/<goal-id>/` via `proto.py archive` (read-only) |
| **Scratch** | Needed only for a local command, probe, or current turn | `$TMPDIR` (outside repo) or `.tmp/` | **Never tracked** (deterministic `hygiene_check.py` error if committed under `.tmp/`) |

Deterministic violations (tracked `.tmp/` files, broken `Authority Refs` / relative links, configured `stale_patterns`) block CI immediately. Semantic-judgment items (unreferenced Markdown files, evidence files exceeding `hygiene.max_evidence_file_kb`, default `512` KB) emit non-blocking `INFO`/`WARN` for `T998` review—never auto-deleting valid host assets.

## 4. Execution Modes & Multi-Harness Matrix

| Priority & Mode | Best For | How to Run |
| :--- | :--- | :--- |
| **1. Continuous Self-Driving (`forge-loop.sh`)** | Unattended local CLI runners (`codex`, `claude`, `opencode`, `dsh`) without timers | `sh .agents/scripts/forge-loop.sh --harness codex --owner local-codex` |
| **2. Coordinator SubAgent / Child-Process Dispatch** | Interactive harnesses with SubAgent or shell delegation (Claude Code, Codex, OpenCode, DSH) | Coordinator loops `python3 .agents/scripts/proto.py dispatch --owner <SLOT_ID> --json`, serially spawning one fresh SubAgent (`worker_prompt`) or running `child_process_cmd` per slice |
| **3. Scheduled Unattended (Template B)** | Cloud sandboxes with native timers (Gemini Task) or `crontab` / CI `schedule:` | Use Template B in `.agents/TEMPLATES.md` with `.agents/adapters/<id>.md` |
| **4. Single-Session Interactive Fallback** | Restricted chat environments without loop or SubAgent delegation | Advance slices via `proto.py` (never self-review `IN_REVIEW`), or work on `feat/*` PRs |

**Multi-Harness Rules**:
- Only Native Git nodes following the FSM or Connector nodes following the [Connector adapter](../.agents/adapters/connector-3d.md) may update `integration_branch`. Both require non-force coordination, exact candidate checks and the same independent review obligations.
- `forge-loop.sh` spawns a **fresh isolated process** per task slice so `IMPLEMENT` and `IN_REVIEW` never share the same context window.

## Release eligibility & concurrent-base protection

Use the [release acceptance records](../.agents/RELEASE-ACCEPTANCE.md) to define Goal obligations and retain candidate-bound observations for T999. Existing installations that use the optional CI and auto-merge workflows can adopt the updated templates after reviewing project-specific workflow changes.

When enabling `auto-pr.yml`, protect exact-candidate merges against concurrent `default_branch` updates at two layers:
1. **Workflow serialization (built-in)**: `auto-pr.yml` places the `merge` job in `concurrency: { group: auto-pr-merge-${{ needs.prepare.outputs.base }}, cancel-in-progress: false }` so concurrent Auto-PR runs never race each other between `CHECKED_BASE == CURRENT_BASE` and `gh pr merge`.
2. **Repository rule (recommended for manual/external merges)**: Enable GitHub Branch Protection or a Repository Ruleset on `default_branch` with **Require branches to be up to date before merging** (`strict: true`) and required checks (`protocol-gate`, `project-tests`), or enable **GitHub Merge Queue** so the server atomically rejects merges if `default_branch` moves outside `auto-pr.yml`.

## 5. Unified Decision Loop, Mechanism Tests vs. Real-Harness Acceptance, and Branch Sync

### Unified `project-decide` / `dispatch` + `discover-inputs` + `execute-writeback` Flow

All four Forge execution modes (`forge-loop.sh`, Coordinator `proto.py dispatch`, scheduled wake, and interactive drivers) delegate to the same project-level decision engine (`compute_project_decision`):

1. **Dormant input discovery & wake**: Pass `--inputs-file <feed.json>` (or `--fetch-github`) to `proto.py project-decide`, `proto.py dispatch`, `proto.py discover-inputs`, or `forge-loop.sh`. When the repository is dormant (`halted`), unseen or updated revisions from allowed sources (`design_doc`, `roadmap`, `github_issue`, `pr_review`) wake `TRIAGE_AND_INIT_GOAL`; unchanged revisions stay cleanly at `WAIT_FOR_WORK` without busy-polling.
2. **Real idempotent external writeback**: After release or triage closure, run `proto.py execute-writeback --id <wb_id> --sink <file-or-github> ...` to deliver the result to a real external sink and record completion in `.agents/project-state.json`. Re-running a completed `wb_id` skips duplicate writes idempotently; transient failures enter `RETRY_WRITEBACK` until retried.
3. **Revocation precedence & clean recovery**: Setting `project_policy.explicit_stop: true` or `authorization_revoked: true` in `.agents/config.json` immediately halts `project-decide`, `dispatch`, `forge-loop.sh`, `lock`, `init-goal`, and `execute-writeback` with `STOP_REVOKED`. Clearing the flag restores normal dispatch and writeback execution without manual state repair.

### Deterministic Mechanism Tests vs. Real-Harness Product Acceptance

Keep these two verification layers explicitly separated when validating Forge or host upgrades:

- **Deterministic mechanism tests** (such as `tests/unit/test_autodev_protocol.py` and `tests/unit/test_v03_product_acceptance.py`): Scripted CLI tests that verify protocol state machines, staged atomic install/rollback, `runtime/manifest.json` alignment, discovery/triage/writeback mechanics, and `STOP_REVOKED` recovery invariants deterministically.
- **Real-Harness product acceptance**: Independent fresh Agent sessions running inside an isolated host repository installed from candidate `runtime/` via `templates/install.sh` (with zero simulated Python state-writing workers), verifying holistic Project/Goal/Task cognition, 4-axis quality review, independent `RELEASE.json` verification (`producer != verifier`), and end-to-end feedback closure. Mechanism tests must never be cited as a substitute for real-Harness product acceptance.

### Legal `dev/auto-dev` Sync After Controlled Controller Promotion

When `default_branch` (`main`) advances after a controlled controller promotion or release:

1. **Preserve full Git history**: Sync `integration_branch` (`dev/auto-dev`) via fast-forward or a normal non-force merge (`git merge origin/main`)—never `git reset --hard`, `git push --force`, or history rewriting.
2. **Preserve monotonic `fencing_token`**: Never regress `.agents/lock.json`'s `fencing_token` during merge conflict resolution; always keep the higher epoch (or the active `dev/auto-dev` token if higher than `main`).
3. **Re-verify before resuming**: Run `python3 .agents/scripts/proto.py check` and `python3 .agents/scripts/hygiene_check.py` on `dev/auto-dev` before dispatching the next slice.
