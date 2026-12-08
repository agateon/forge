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

   **Minimal Reusable Workflow option for `protocol-gate`** (avoids copying gate updates into every host repo; keep the inline `protocol-gate` job if you need custom Connector Adapter 3D steps):

   ```yaml
   jobs:
     protocol-gate:
       uses: agateon/forge/.github/workflows/protocol-gate.yml@main
       with:
         run_verify_history: ${{ github.event_name == 'pull_request' }}
         run_hygiene: true
   ```

## 3. Author Your First Goal & Validate

1. Write numbered acceptance clauses (`G1-C1..Cn`) in `.agents/current/GOAL.md` (optional `[P1]`/`[P2]` phase tags for large multi-phase Goals).
2. Define dependency-ordered tasks in `.agents/current/TASKS.yaml` (starting with `T000` bootstrap and ending with `T998` hygiene/audit and optional `T999` end-to-end verification).
3. Validate locally:

```bash
python3 .agents/scripts/proto.py check
python3 .agents/scripts/hygiene_check.py
```

*(`hygiene_check.py --strict-contracts` is language-agnostic: it scans project test files across Python, TypeScript/JS, Go, Rust, etc. for `@pytest.mark.contract("G1-C1")`, `contract("G1-C1")`, or comment/tag markers like `// contract: G1-C1` / `# contract: G1-C1`. If `GOAL.md` has no `[P*]` tags, `--phase` safely falls back to all clauses instead of blocking.)*

## 4. Execution Modes & Multi-Harness Matrix

| Mode | Best For | How to Run |
| :--- | :--- | :--- |
| **Continuous Self-Driving (`forge-loop.sh`)** | Local CLI runners (`codex`, `claude`, `opencode`, `dsh`) without timers | `sh .agents/scripts/forge-loop.sh --harness codex --owner local-codex` |
| **Scheduled Unattended (Template B)** | Cloud sandboxes with native timers (Gemini Task) or `crontab` / CI `schedule:` | Use Template B in `.agents/PROTOCOL.md` with platform adapter 3A/3B/3C |
| **Interactive Session (e.g. ChatGPT Work)** | Human-in-the-loop planning, review, or feature PRs | Work on `feat/*` branches via PRs; do not push uncoordinated commits to `integration_branch` |

**Multi-Harness Rules**:
- Only Native Git nodes following the FSM or Connector nodes following the [Connector adapter](../.agents/CONNECTOR-ADAPTER.md) may update `integration_branch`. Both require non-force coordination, exact candidate checks and the same independent review obligations.
- `forge-loop.sh` spawns a **fresh isolated process** per task slice so `IMPLEMENT` and `IN_REVIEW` never share the same context window.

## Release eligibility

Use the [release acceptance records](../.agents/RELEASE-ACCEPTANCE.md) to define Goal obligations and retain candidate-bound observations for T999. Existing installations that use the optional CI and auto-merge workflows can adopt the updated templates after reviewing project-specific workflow changes.
