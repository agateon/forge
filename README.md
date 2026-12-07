# Agateon Forge

**Goal-Driven Autonomous Engineering** · [中文文档](README.zh-CN.md)

**Agateon Forge** (short: **Forge**) is a project-agnostic autonomous software engineering protocol and deterministic tooling suite. It turns AI coding agents into disciplined, resumable, lease-coordinated collaborators driven by verifiable goals rather than ad-hoc chat prompts.

## One-Sentence Agent Bootstrap

You do not need to configure files manually. Open any terminal-capable coding agent (Codex, Claude Code, OpenCode, DSH) inside your repository and send **one sentence**:

> **Set up `https://github.com/agateon/forge` in this repository (`install.sh --with-ci`, integration branch `dev/auto-dev`) and start working on: `<your goal in one sentence>`**

The agent will install `.agents/`, configure `.agents/config.json` and `.agents/PLAYBOOK.md` for your tech stack, initialize `.agents/current/{GOAL.md,TASKS.yaml}`, verify gates, and begin execution.

To continue work later, simply say: **"Advance one round following the Forge protocol."**

## Two Execution Modes

1. **Continuous Self-Driving Mode** (no cron/timer needed):
   Run `.agents/scripts/forge-loop.sh --harness codex` (supports `codex`, `claude`, `opencode`, `dsh`, or custom `FORGE_HARNESS_CMD`). Each task slice runs in a **fresh isolated session** so implementation and `IN_REVIEW` never share the same context, looping immediately until the Goal completes or blocks.
2. **Scheduled Unattended Mode** (timer-driven):
   Ideal for cloud sandboxes with native cron triggers (e.g., Gemini Task) or local `crontab` / GitHub Actions `schedule:` runners using Template B in [`.agents/PROTOCOL.md`](.agents/PROTOCOL.md).

## Core Capabilities

- **Goal-First Contracts**: Numbered acceptance clauses (`.agents/current/GOAL.md`) bound to objective tests and evidence.
- **Deterministic State Machine (`proto.py`)**: Zero-dependency Python 3.11+ CLI governing task selection (`next`), named 45-minute leases and monotonic `fencing_token` (`lock` / `unlock`), invariant validation (`check`), and transition diff guardrails (`verify-diff`).
- **Hygiene & Contract Gates (`hygiene_check.py`)**: Repository-wide broken link detection, configurable stale-term scanning, orphan doc checks, and contract coverage checks.
- **AAIF Skill Entrypoint**: `.agents/skills/autodev-protocol/SKILL.md` provides a concise 5-step progressive-disclosure wrapper loaded on demand by compatible harnesses.
- **Cross-Session Memory & Recovery**: Append-only `DECISIONS.md` (capped at 80 lines), single-snapshot `HANDOFF.md`, `PROGRESS.jsonl`, and `archive/` history.

## Manual CLI Install (Optional)

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- . --with-ci
```

Full setup, multi-harness coordination rules, and custom `integration_branch` configuration: [docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md).

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `.agents/PROTOCOL.md` | Full AutoDev Protocol v7.0 specification |
| `.agents/scripts/` | `proto.py`, `hygiene_check.py`, `init.sh`, `forge-loop.sh` |
| `.agents/skills/autodev-protocol/` | AAIF `SKILL.md` progressive-disclosure entrypoint |
| `templates/` | Starter `.agents/` files, `AGENTS.md`, `CLAUDE.md`, CI/Auto-PR workflows, and `install.sh` |
| `docs/` | Adoption guide for external repositories |
| `tests/unit/` | Behavior-level regression & multi-harness adoption tests |

## License

[MIT](LICENSE)
