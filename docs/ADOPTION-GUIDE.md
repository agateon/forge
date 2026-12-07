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

*(Pass `--with-auto-pr` to also install `auto-pr.yml`, or run `sh /path/to/forge/templates/install.sh /path/to/your-repo --with-ci` offline.)*

This initializes `.agents/` (`PROTOCOL.md`, `skills/autodev-protocol/SKILL.md`, `scripts/`, `config.json`, `PLAYBOOK.md`, `lock.json`, `current/`), `AGENTS.md`, `CLAUDE.md` (if absent), `.github/workflows/ci.yml` (with `--with-ci`), and adds `.tmp/` to `.gitignore`.

## 2. Configure Project-Specific Rules (Only 2 Files)

1. **`.agents/config.json`**:
   - `project_name`: Your project name.
   - `default_branch`: Usually `main`.
   - `integration_branch`: Configurable per project (default `dev/auto-dev`, or any branch such as `dev/forge` / `dev/next`). Ensure `.github/workflows/ci.yml` includes the same branch pattern.
   - `hygiene.stale_patterns`: Optional deprecated terms to flag across docs.
2. **`.agents/PLAYBOOK.md`**: Document your tech stack, build/test commands, and hard engineering invariants (keep under 200 lines).

## 3. Author Your First Goal & Validate

1. Write numbered acceptance clauses (`G1-C1..Cn`) in `.agents/current/GOAL.md`.
2. Define dependency-ordered tasks in `.agents/current/TASKS.yaml` (starting with `T000` bootstrap and ending with `T998` hygiene/audit and optional `T999` end-to-end verification).
3. Validate locally:

```bash
python3 .agents/scripts/proto.py check
python3 .agents/scripts/hygiene_check.py
```

*(Note: `--strict-contracts` in `hygiene_check.py` scans for `@pytest.mark.contract("G*-Cn")` annotations and is intended for Python/pytest projects; non-Python projects should run `hygiene_check.py` without `--strict-contracts`.)*

## 4. Execution Modes & Multi-Harness Matrix

| Mode | Best For | How to Run |
| :--- | :--- | :--- |
| **Continuous Self-Driving (`forge-loop.sh`)** | Local CLI runners (`codex`, `claude`, `opencode`, `dsh`) without timers | `sh .agents/scripts/forge-loop.sh --harness codex --owner local-codex` |
| **Scheduled Unattended (Template B)** | Cloud sandboxes with native timers (Gemini Task) or `crontab` / CI `schedule:` | Use Template B in `.agents/PROTOCOL.md` with platform adapter 3A/3B/3C |
| **Interactive Session (e.g. ChatGPT Work)** | Human-in-the-loop planning, review, or feature PRs | Work on `feat/*` branches via PRs; do not push uncoordinated commits to `integration_branch` |

**Multi-Harness Rules**:
- Only nodes with persistent `git push` access executing `proto.py next` → `proto.py lock` → `git push` → work → `proto.py unlock` may push to `integration_branch`.
- `forge-loop.sh` spawns a **fresh isolated process** per task slice so `IMPLEMENT` and `IN_REVIEW` never share the same context window.
