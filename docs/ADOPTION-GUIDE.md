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

This initializes `.agents/` (`PROTOCOL.md`, `skills/autodev-protocol/SKILL.md`, `scripts/`, `config.json`, `PLAYBOOK.md`, `lock.json`, `current/`), `AGENTS.md`, and `CLAUDE.md` (if absent). Add `.tmp/` to your `.gitignore`.

## 2. Configure Project-Specific Rules (Only 2 Files)

1. **`.agents/config.json`**:
   - `project_name`: Your project name.
   - `default_branch`: Usually `main`.
   - `integration_branch`: Configurable per project (default `dev/auto-dev`, or any branch such as `dev/forge` / `dev/next`). Ensure `.github/workflows/ci.yml` includes the same branch pattern.
   - `hygiene.stale_patterns`: Optional deprecated terms to flag across docs.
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

Copy `templates/.github/workflows/ci.yml` (and optionally `auto-pr.yml`) into your repository's `.github/workflows/`. If using `auto-pr.yml`, ensure your configured `integration_branch` exists and branch protection is configured on `main`.

## 5. Multi-Harness Collaboration Rules

Multiple harnesses (Codex, OpenCode, Claude Code, DSH, Gemini Task Sandbox) can share the same repository concurrently if they follow two rules:

1. **Lease Discipline for Integration Branch Writes**: Only nodes with persistent `git push` access that execute `proto.py next` → `proto.py lock` → `git push` → work → `proto.py unlock` may push to `integration_branch`. The non-force `git push` acts as a deterministic CAS lock so only one agent holds the lease at a time.
2. **Interactive / Credential-Less Sessions**: Sessions without direct `git push` credentials (or ad-hoc human interactive sessions) should work on feature branches (`feat/*`) via Pull Requests or act in read-only review/planning mode rather than pushing uncoordinated commits to `integration_branch`.
