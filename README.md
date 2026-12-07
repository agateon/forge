# Agateon Forge

**Goal-Driven Autonomous Engineering** · [中文文档](README.zh-CN.md)

**Agateon Forge** (short: **Forge**) is a project-agnostic autonomous software engineering protocol and deterministic tooling suite. It turns probabilistic AI coding agents into disciplined, resumable, lease-coordinated collaborators driven by verifiable goals rather than ad-hoc chat prompts.

## Core Capabilities

- **Goal-First Contracts**: Numbered acceptance clauses (`.agents/current/GOAL.md`) bound to objective tests and evidence.
- **Deterministic State Machine (`proto.py`)**: Zero-dependency Python 3.11+ CLI governing task selection (`next`), named 45-minute leases and monotonic `fencing_token` (`lock` / `unlock`), invariant validation (`check`), and transition diff guardrails (`verify-diff`).
- **Hygiene & Contract Gates (`hygiene_check.py`)**: Repository-wide broken link detection, configurable stale-term scanning, orphan doc checks, and contract coverage checks.
- **AAIF Skill Entrypoint**: `.agents/skills/autodev-protocol/SKILL.md` provides a concise 5-step progressive-disclosure wrapper so compatible harnesses can load and execute the protocol on demand without loading the full specification up front.
- **Cross-Session Memory & Recovery**: Append-only `DECISIONS.md` (capped at 80 lines), single-snapshot `HANDOFF.md`, `PROGRESS.jsonl`, and `archive/` history.

## Quick Start in Another Repository

1. **Install Forge into your project root**:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- .
   ```
   *(Or offline from a local checkout: `sh /path/to/forge/templates/install.sh /path/to/your-repo`.)*

2. **Customize the two project-specific files**:
   - `.agents/config.json` — project name, default/integration branches, stale-pattern rules
   - `.agents/PLAYBOOK.md` — tech stack, build/test commands, project invariants

3. **Define your Goal & Tasks**:
   - Edit `.agents/current/GOAL.md` and `.agents/current/TASKS.yaml`.
   - Validate locally:
     ```bash
     python3 .agents/scripts/proto.py check
     python3 .agents/scripts/hygiene_check.py
     ```

4. **Full setup & CI integration**: [docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `.agents/PROTOCOL.md` | Full AutoDev Protocol v7.0 specification |
| `.agents/scripts/` | `proto.py`, `hygiene_check.py`, `init.sh` (Python 3.11+ stdlib only) |
| `.agents/skills/autodev-protocol/` | AAIF `SKILL.md` progressive-disclosure entrypoint |
| `templates/` | Starter `.agents/` files, CI/Auto-PR workflows, and `install.sh` |
| `docs/` | Adoption guide for external repositories |
| `tests/unit/test_autodev_protocol.py` | Behavior-level regression suite for `proto.py` |

## License

[MIT](LICENSE)
