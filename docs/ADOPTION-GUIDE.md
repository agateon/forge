# Adopting Agateon Forge in Another Repository

This guide explains how to equip any software repository with **Agateon Forge** (*Goal-Driven Autonomous Engineering*).

## Prerequisites

- **Python 3.11+** on the runner/machine (used only to execute `.agents/scripts/*.py`, with zero third-party Python packages required). Your target project can be written in any language (TypeScript, Go, Rust, Python, etc.).

## 1. Install Into Your Repository

From the root of your target repository:

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- .
```

Or install offline from a local checkout of `agateon/forge`:

```bash
sh /path/to/forge/templates/install.sh /path/to/your-repo
```

This initializes `.agents/` (`PROTOCOL.md`, `skills/autodev-protocol/SKILL.md`, `scripts/`, `config.json`, `PLAYBOOK.md`, `lock.json`, `current/`) and `AGENTS.md` (if absent). Add `.tmp/` to your `.gitignore`.

## 2. Configure Project-Specific Rules (Only 2 Files)

1. **`.agents/config.json`**: Set `project_name`, `default_branch` (e.g. `main`), `integration_branch` (e.g. `dev/auto-dev`), and optional `hygiene.stale_patterns`.
2. **`.agents/PLAYBOOK.md`**: Document your tech stack, build/test commands, and hard engineering invariants (keep under 200 lines).

## 3. Author Your First Goal

1. Write numbered acceptance clauses (`G1-C1..Cn`) in `.agents/current/GOAL.md`.
2. Define dependency-ordered tasks in `.agents/current/TASKS.yaml` (starting with `T000` bootstrap and ending with `T998` hygiene/audit and optional `T999` end-to-end verification).
3. Validate locally:

```bash
python3 .agents/scripts/proto.py check
python3 .agents/scripts/hygiene_check.py
```

*(Note: `--strict-contracts` in `hygiene_check.py` scans for `@pytest.mark.contract("G*-Cn")` annotations and is intended for Python/pytest projects; non-Python projects should run `hygiene_check.py` without `--strict-contracts`.)*

## 4. Wire CI & Optional Auto-PR

Copy `templates/.github/workflows/ci.yml` (and optionally `auto-pr.yml`) into your repository's `.github/workflows/`. If using `auto-pr.yml`, ensure `dev/auto-dev` exists and branch protection is configured on `main`.

## 5. Run Autonomous Agents

Point any compatible agent (Claude Code, Codex, OpenCode, Gemini Task Sandbox, etc.) to `AGENTS.md` and `.agents/skills/autodev-protocol/SKILL.md`. Agents will:
1. Pre-check `.agents/lock.json` before cloning.
2. Acquire a 45-minute named lease via `proto.py lock --owner <SLOT_ID>`.
3. Execute one task slice per turn, pass `verify_cmd` + `proto.py check` + `proto.py verify-diff`, and release the lease via `proto.py unlock`.
