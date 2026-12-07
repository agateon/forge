# Adopting Agateon Forge in Another Repository

This guide explains how to equip any software repository with **Agateon Forge** (*Goal-Driven Autonomous Engineering*).

## 1. Install Into Your Repository

From the root of your target repository, copy `.agents/` and starter templates, or run the installer from a local checkout of `agateon/forge`:

```bash
sh /path/to/agateon-forge/templates/install.sh /path/to/your-repo
```

Or install directly via `curl` from `main`:

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- .
```

This adds:
- `.agents/PROTOCOL.md` — Generic AutoDev Protocol v7.0 specification
- `.agents/skills/autodev-protocol/SKILL.md` — AAIF progressive-disclosure skill
- `.agents/scripts/{proto.py,hygiene_check.py,init.sh}` — Zero-dependency Python 3.11+ deterministic FSM and hygiene gates
- `.agents/config.json`, `.agents/PLAYBOOK.md`, `.agents/lock.json`, `.agents/current/*` — Starter project config and Goal box
- `AGENTS.md` (created only if absent)

## 2. Configure Project-Specific Rules (Only 2 Files)

1. **`.agents/config.json`**: Set `project_name`, `default_branch` (e.g. `main`), `integration_branch` (e.g. `dev/auto-dev`), and optional `hygiene.stale_patterns`.
2. **`.agents/PLAYBOOK.md`**: Document your tech stack, build/test commands, and hard engineering invariants (keep under 200 lines).

## 3. Author Your First Goal

1. Write numbered acceptance clauses (`G1-C1..Cn`) in `.agents/current/GOAL.md`.
2. Define dependency-ordered tasks in `.agents/current/TASKS.yaml` (starting with `T000` bootstrap and ending with `T998` hygiene/audit and optional `T999` L3 verification).
3. Validate locally:

```bash
python3 .agents/scripts/proto.py check
python3 .agents/scripts/hygiene_check.py
```

## 4. Wire CI & Optional Auto-PR

Copy `templates/.github/workflows/ci.yml` (and optionally `auto-pr.yml`) into your repository's `.github/workflows/`. Make sure `dev/auto-dev` exists and branch protection is configured on `main` if using Auto-PR.

## 5. Run Autonomous Agents

Point any compatible agent (Claude Code, Codex, OpenCode, Gemini Task Sandbox, etc.) to `AGENTS.md` and `.agents/skills/autodev-protocol/SKILL.md`. Agents will:
1. Pre-check `.agents/lock.json` before cloning.
2. Acquire a 45-minute named lease via `proto.py lock --owner <SLOT_ID>`.
3. Execute one task slice per turn, pass `verify_cmd` + `proto.py check` + `proto.py verify-diff`, and release the lease via `proto.py unlock`.
