# Agateon Forge

**Goal-Driven Autonomous Engineering** · [中文文档](README.zh-CN.md)

**Agateon Forge** (short: **Forge**) is a project-agnostic autonomous software engineering protocol and deterministic tooling suite. It turns AI coding agents into disciplined, resumable, lease-coordinated collaborators driven by verifiable goals rather than ad-hoc chat prompts.

## Short Commands (No Long Prompts to Memorize)

Branch switching, lock checks, scheduled/loop startup, and gate enforcement are encoded in `.agents/skills/autodev-protocol/SKILL.md`. You only need short plain commands:

| Scenario | Say to Your Agent |
| :--- | :--- |
| **New repo setup** | `Set up https://github.com/agateon/forge and start working on: <your goal>` |
| **Check real status** | `Check Forge status` |
| **Start autonomous dev** | `Start Forge autonomous development` |
| **Run one round** | `Advance one Forge round` |

## Execution Drivers and Git Transports

1. **Continuous Self-Driving Mode** (no cron/timer needed):
   Run `.agents/scripts/forge-loop.sh --harness codex` (supports `codex`, `claude`, `opencode`, `dsh`, or custom `FORGE_HARNESS_CMD`). Each task slice runs in a **fresh isolated session** so implementation and `IN_REVIEW` never share the same context, looping immediately until the Goal completes or blocks.
2. **Scheduled Unattended Mode** (timer-driven):
   Ideal for cloud sandboxes with native cron triggers (e.g., Gemini Task) or local `crontab` / GitHub Actions `schedule:` runners using Template B in [`.agents/PROTOCOL.md`](.agents/PROTOCOL.md).

3. **Interactive Mode**: Start a bounded autonomous session or advance one round, preserving the same shared state.

Native Git and the [Connector adapter](.agents/CONNECTOR-ADAPTER.md) are transport choices, independent of the driver. Connector-only agents use exact GitHub CI staging commits and non-force CAS; project adoption and real capability checks are required.

## Core Capabilities

- **Goal-First Contracts**: Numbered acceptance clauses (`.agents/current/GOAL.md`) bound to language-agnostic project tests and real-environment evidence.
- **Deterministic State Machine (`proto.py`)**: Zero-dependency Python 3.11+ CLI enforcing hard invariants (`status`, `next`, `lock`, `unlock`, `check`, `verify-diff`) while keeping empirical thresholds configurable or advisory.
- **Hygiene & Contract Gates (`hygiene_check.py`)**: Repository-wide broken link detection, configurable stale-term scanning, orphan doc checks, and language-agnostic contract coverage checks.
- **AAIF Skill Entrypoint**: `.agents/skills/autodev-protocol/SKILL.md` provides a concise 5-step progressive-disclosure wrapper loaded on demand by compatible harnesses.
- **Cross-Session Memory & Recovery**: Append-only `DECISIONS.md` (recommended ~80-line soft cap), single-snapshot `HANDOFF.md`, `PROGRESS.jsonl`, and `archive/` history.

## Manual CLI Install (Optional)

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- . --with-ci
```

Full setup, multi-harness coordination rules, and custom `integration_branch` configuration: [docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md).

## Engineering Method Research

[Research & design index](docs/research/README.md) · [Next-generation Forge engineering method proposal (Chinese)](docs/research/next-generation-engineering-method.md)

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `.agents/PROTOCOL.md` | Full AutoDev Protocol specification |
| `.agents/CONNECTOR-ADAPTER.md` | Connector execution adapter (3D) & hosted MCP boundary |
| `.agents/RELEASE-ACCEPTANCE.md` | Release acceptance baseline & evidence record rules |
| `.agents/scripts/` | `proto.py`, `hygiene_check.py`, `connector_turn.py`, `init.sh`, `forge-loop.sh` |
| `.github/workflows/protocol-gate.yml` | Reusable GitHub Actions protocol gate (`workflow_call`) |
| `.agents/skills/autodev-protocol/` | AAIF `SKILL.md` progressive-disclosure entrypoint |
| `templates/` | Starter `.agents/` files, `AGENTS.md`, `CLAUDE.md`, CI/Auto-PR workflows, and `install.sh` |
| `docs/` | Adoption guide for external repositories |
| `VERSION` & `CHANGELOG.md` | SemVer release version & [Keep a Changelog](CHANGELOG.md) history |
| `scripts/bump_version.py` | Zero-dependency SemVer bump, consistency check & release-notes CLI |
| `tests/unit/` | Behavior-level regression & multi-harness adoption tests |

## License

[MIT](LICENSE)
