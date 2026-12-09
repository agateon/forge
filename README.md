# Agateon Forge

**Goal-Driven Autonomous Engineering** · [中文文档](README.zh-CN.md) · [Changelog](CHANGELOG.md)

**Agateon Forge** (short: **Forge**) is a project-agnostic autonomous software engineering protocol and deterministic tooling suite. It turns AI coding agents into disciplined, resumable, lease-coordinated collaborators driven by verifiable goals rather than ad-hoc chat prompts.

## Short Commands (No Long Prompts to Memorize)

Branch switching, lock checks, scheduled/loop startup, and gate enforcement are encoded in `.agents/skills/autodev-protocol/SKILL.md`. You only need short plain commands:

| Scenario | Say to Your Agent |
| :--- | :--- |
| **New repo setup** | `Set up https://github.com/agateon/forge and start working on: <your goal>` |
| **Check real status** | `Check Forge status` |
| **Start autonomous dev** | `Start Forge autonomous development` |
| **Run one round** | `Advance one Forge round` |
| **Archive & start next Goal** | `Archive the completed Goal and start a new Goal: <your next goal>` |

## End-to-End Workflow

1. **Install & Configure (once per repo)**: Run `install.sh --with-ci` (or ask your agent to set up Forge), fill in `.agents/config.json`, `.agents/PLAYBOOK.md`, and real build/test commands in `.github/workflows/ci.yml` (`project-tests`), switch to your `integration_branch` (default `dev/auto-dev`), and verify baseline gates.
2. **Plan & Bootstrap a Goal (once per Goal)**: Author numbered acceptance clauses (`G1-C1..Cn`) and `Authority Refs` in `.agents/current/GOAL.md`, then materialize `TASKS.yaml` via `proto.py init-goal --from-json <spec.json>` (automatically inserts `T001` holistic kickoff review, `T998` convergence audit, and `T999` real-environment acceptance).
3. **Autonomous Slice Loop**: Iterate on `integration_branch` via `next → lock → implement or independent review → local gates → unlock & push`. Code, test, CI, and protected-doc changes cannot skip fresh-context `IN_REVIEW`.
4. **Convergence & Release (`T998` → `T999`)**: Once functional tasks are `DONE`, `T998` audits Goal coverage and repo hygiene (appending remediation tasks if gaps exist); `T999` verifies `ACCEPTANCE.json` in the real target environment and writes `RELEASE.json`, followed by `releasing` → release PR to `main` → green `main` CI → `completed` soft halt.
5. **Archive & Roll Over**: Merge `main` back into `integration_branch`, run `proto.py archive` to move `.agents/current/` read-only into `.agents/archive/<goal-id>/`, and run `init-goal` for the next milestone while keeping the repository root clean.

## Manual Install & Safe Upgrade

Pin a stable release tag (e.g. `v0.2.1`) for reproducible installs. Re-running the same command in an already-adopted repository safely updates generic protocol docs and scripts **without overwriting** project-private `config.json`, `PLAYBOOK.md`, `AGENTS.md`, or existing directories:

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/v0.2.1/templates/install.sh | FORGE_REF=v0.2.1 bash -s -- . --with-ci
```

*(Pass `--with-auto-pr` to also install `auto-pr.yml`, or omit `FORGE_REF` to install from `main`.)*

**3-Step First-Run Checklist**:
1. Fill in `.agents/config.json` (`project_name`, `integration_branch`) and `.agents/PLAYBOOK.md` (stack, build/test commands, invariants).
2. Replace the `project-tests` placeholder in `.github/workflows/ci.yml` with your real build and test command.
3. Switch to your integration branch (e.g. `git checkout -b dev/auto-dev`), run `python3 .agents/scripts/proto.py check` and `python3 .agents/scripts/hygiene_check.py`, and follow any actionable config hints (`hygiene.ignore_globs`, `standard_entrypoints`) for existing directories.

Full setup, reusable workflow wiring, and multi-harness rules: [docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md).

## Execution Drivers (Priority Order) and Git Transports

1. **Continuous Self-Driving Mode** (external loop, preferred for unattended local runs):
   Run `.agents/scripts/forge-loop.sh --harness codex` (supports `codex`, `claude`, `opencode`, `dsh`, or custom `FORGE_HARNESS_CMD`). Each task slice runs in a **fresh isolated process** until the Goal completes or blocks.
2. **Coordinator SubAgent / Child-Process Dispatch Mode** (preferred in interactive harnesses):
   The coordinator session stays lightweight (no bulky code reads) and loops serially via `python3 .agents/scripts/proto.py dispatch --owner <SLOT_ID> --json`, spawning **one fresh SubAgent per slice** with a unique `worker_owner` (or falling back to `child_process_cmd` via shell when native SubAgents are unavailable). Keeps context clean and enforces author/reviewer isolation automatically.
3. **Scheduled Unattended Mode** (timer-driven):
   Ideal for cloud sandboxes with native cron triggers (e.g., Gemini Task) or local `crontab` / GitHub Actions `schedule:` runners using Template B in [`.agents/TEMPLATES.md`](.agents/TEMPLATES.md).
4. **Single-Session Interactive Fallback**:
   Use only when neither external loop nor SubAgent/child-process delegation is available; hand off `IN_REVIEW` slices to a fresh session or another node rather than self-reviewing.

Native Git and the [Connector adapter](.agents/adapters/connector-3d.md) are transport choices, independent of the driver. Connector-only agents use exact GitHub CI staging commits and non-force CAS; project adoption and real capability checks are required.

## Core Capabilities

- **Goal-First Contracts**: Numbered acceptance clauses (`.agents/current/GOAL.md`) bound to language-agnostic project tests and real-environment evidence.
- **Deterministic State Machine (`proto.py`)**: Zero-dependency Python 3.11+ CLI enforcing hard invariants (`status`, `next`, `dispatch`, `lock`, `unlock`, `check`, `verify-diff`, `verify-history`, `archive`, `init-goal`) while keeping empirical thresholds configurable or advisory.
- **Hygiene & Contract Gates (`hygiene_check.py`)**: Repository-wide broken link detection, configurable stale-term scanning, orphan doc checks, tracked `.tmp/` blocking, oversized evidence warnings, and language-agnostic contract coverage checks.
- **AAIF Skill Entrypoint**: `.agents/skills/autodev-protocol/SKILL.md` provides a concise 5-step progressive-disclosure wrapper loaded on demand by compatible harnesses.
- **Cross-Session Memory & Recovery**: Append-only `DECISIONS.md` (recommended ~80-line soft cap), single-snapshot `HANDOFF.md`, `PROGRESS.jsonl`, and `archive/` history.

## Engineering Method Research

[Research & design index](docs/research/README.md) · [Next-generation Forge engineering method proposal (Chinese)](docs/research/next-generation-engineering-method.md)

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `.agents/PROTOCOL.md` | Full AutoDev Protocol specification |
| `.agents/adapters/connector-3d.md` | Connector execution adapter (3D) & hosted MCP boundary |
| `.agents/RELEASE-ACCEPTANCE.md` | Release acceptance baseline & evidence record rules |
| `.agents/scripts/` | `proto.py`, `hygiene_check.py`, `connector_turn.py`, `init.sh`, `forge-loop.sh` |
| `.github/workflows/protocol-gate.yml` | Reusable GitHub Actions protocol gate (`workflow_call`) |
| `.agents/skills/autodev-protocol/` | AAIF `SKILL.md` progressive-disclosure entrypoint |
| `templates/` | Starter `.agents/` files, `AGENTS.md`, `CLAUDE.md`, CI/Auto-PR workflows, and `install.sh` |
| `docs/` | Adoption guide and engineering method research |
| `VERSION` & `CHANGELOG.md` | SemVer release version & [Keep a Changelog](CHANGELOG.md) history |
| `scripts/bump_version.py` | Zero-dependency SemVer bump, consistency check & release-notes CLI |
| `tests/unit/` | Behavior-level protocol, Connector, multi-harness adoption & versioning tests |

## License

[MIT](LICENSE)
