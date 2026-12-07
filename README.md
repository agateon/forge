# Agateon Forge

**Goal-Driven Autonomous Engineering** · [中文文档](README.zh-CN.md)

**Agateon Forge** (short: **Forge**) is a project-agnostic autonomous software engineering protocol and deterministic tooling suite distilled from Agateon's engineering research ([`agateon/agateon-legacy`](https://github.com/agateon/agateon-legacy)). It turns probabilistic AI coding agents into disciplined, resumable, lease-coordinated collaborators driven by verifiable goals rather than chat prompts.

## Core Capabilities

- **Goal-First Contracts**: Numbered acceptance clauses (`.agents/current/GOAL.md`) bound to tests and objective evidence.
- **Deterministic State Machine (`proto.py`)**: Zero-dependency Python 3.11+ CLI governing task selection (`next`), named 45-minute leases & monotonic `fencing_token` (`lock` / `unlock`), invariant validation (`check`), and transition diff guardrails (`verify-diff`).
- **Hygiene & Contract Gates (`hygiene_check.py`)**: Repository-wide broken link detection, configurable stale-term scanning, orphan doc checks, and contract coverage checks.
- **AAIF Progressive-Disclosure Skill**: `.agents/skills/autodev-protocol/SKILL.md` for on-demand loading by any AAIF-compatible harness.
- **Cross-Session Memory & Recovery**: Append-only `DECISIONS.md` (capped at 80 lines), single-snapshot `HANDOFF.md`, `PROGRESS.jsonl`, and `archive/` history.

## Why `.agents/` (and Not `.forge/` or `.agateonforge/`)?

Adopting repositories keep `.agents/` as their hidden workspace directory. Two reasons:
1. **Native AAIF Skill Discovery**: External harnesses (Codex, OpenCode, Gemini agents, etc.) automatically discover `.agents/skills/<name>/SKILL.md` without symlinks or vendor lock-in.
2. **Domain-First Convention**: Like `.git/` or `.github/`, `.agents/` represents the workspace domain rather than a single tool brand. See [docs/ADR-001-directory-convention.md](docs/ADR-001-directory-convention.md).

## Quick Start in Another Repository

1. **Install Forge into your project root**:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- .
   ```
   *(Or run `sh /path/to/forge/templates/install.sh /path/to/your-repo` offline.)*

2. **Customize the two project-private files**:
   - `.agents/config.json` (project name, branches, stale-pattern rules)
   - `.agents/PLAYBOOK.md` (stack, test command, invariants)

3. **Define your Goal & Tasks**:
   - Edit `.agents/current/GOAL.md` and `.agents/current/TASKS.yaml`.
   - Verify locally:
     ```bash
     python3 .agents/scripts/proto.py check
     python3 .agents/scripts/hygiene_check.py
     ```

4. **Read the full guide**: [docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `.agents/PROTOCOL.md` | AutoDev Protocol v7.0 specification |
| `.agents/scripts/` | `proto.py`, `hygiene_check.py`, `init.sh` (Python 3.11+ stdlib only) |
| `.agents/skills/autodev-protocol/` | AAIF `SKILL.md` entrypoint |
| `templates/` | Starter `.agents/` files, CI/Auto-PR workflows, and `install.sh` |
| `docs/` | Architecture decisions and adoption guide |
| `tests/unit/test_autodev_protocol.py` | Behavior-level regression suite for `proto.py` |

## License

[MIT](LICENSE)
