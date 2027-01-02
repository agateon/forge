# Agateon Forge

**Goal-Driven Autonomous Engineering** · [中文文档](README.zh-CN.md) · [Adoption Guide](docs/ADOPTION-GUIDE.md) · [Changelog](CHANGELOG.md)

**Agateon Forge** (short: **Forge**) is a project-agnostic, hosting-neutral autonomous software engineering protocol and deterministic tooling suite. It constrains AI coding agents with verifiable Goal contracts, a deterministic state machine, lease coordination, and automated gates across GitHub, self-hosted Gitea, and shared bare Git repositories—including air-gapped offline environments.

## Choose Your Starting Path

| What You Want to Do | Recommended Path | Time |
| :--- | :--- | :--- |
| **Try Forge without changing your workflow** | [Path A: Lightweight `forge guard`](#path-a-try-in-2-minutes-forge-guard-zero-branch-switch) (or run the zero-network demo) | ~2 min |
| **Adopt full Forge in a repository** | [Path B: Full Repo Adoption](#path-b-adopt-full-forge-in-your-repository) (AI Agent, pure-Python `forge install`, or `install.sh --with-ci`) | ~5 min |
| **Air-gapped / offline or Gitea / GitLab / bare Git** | [Air-Gapped & Non-GitHub Hosting](docs/ADOPTION-GUIDE.md#4-ci-integration--non-github-hosting) | ~10 min |
| **Upgrade an existing (`v0.5.x` / `v0.4.x`) Forge repo** | [Upgrade Playbook](docs/ADOPTION-GUIDE.md#upgrading-an-existing-or-legacy-v04x-repository) (`forge upgrade --to-thin`, `forge upgrade --to <version>`, or `migrate-v05`) | ~3 min |
| **New AI Agent cold-start in a Forge repo** | Read `AGENTS.md` / `CLAUDE.md` → run `forge project-decide --json` (or `python3 .agents/scripts/proto.py project-decide --json` in vendored repos) → follow `forge skill` | ~1 min |

## Quick Start

### Path A: Try in 2 Minutes (`forge guard`, Zero Branch Switch)

Try Forge's candidate-bound verification receipts and independent-review gate immediately on any branch—no branch switch or full Goal setup required:

```bash
# Install the zero-dependency CLI from the pinned v0.6.0-beta.2 GitHub Release wheel (verified via SHA256SUMS.txt)
pipx install https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl
# Or run ephemerally with uvx:
uvx --from https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl forge status --brief

# Initialize, verify, and check in any repo
forge guard init --verify-cmd "<your test command>" --require-review
forge guard verify
forge guard check
```

Or run the zero-network counterexample demo locally (no API keys, no network):

```bash
python3 examples/guard-demo/run_demo.py
```

### Path B: Adopt Full Forge in Your Repository

Fresh installs start in a clean `halted` ready state (`.agents/coordination.json` + `.agents/goals/`, no fake `G1` Goal), generate `.agents/config.json` from single-source defaults, and non-destructively merge a `<!-- FORGE:BEGIN -->` ... `<!-- FORGE:END -->` pointer block into `AGENTS.md`/`CLAUDE.md`.

**Option 1 — Ask Your AI Agent (Fastest)**

Open your repository in your AI coding agent and say:

```text
Set up https://github.com/agateon/forge (pinned release v0.6.0-beta.2) and verify readiness
```

**Option 2 — Cross-Platform CLI (`forge install`, macOS / Linux / Windows — No Bash/WSL Required)**

The published wheel ships pure-Python `forge install` natively (defaults to Thin-Repo `--mode thin`; pass `--mode vendored` when in-repo scripts are required):

```bash
pipx install https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl
# Or from source: python3 -m pip install git+https://github.com/agateon/forge.git

forge install --json           # Non-destructive Thin-Repo onboarding (AGENTS.md, CLAUDE.md, .agents/PLAYBOOK.md, .agents/config.json; pass --mode vendored for in-repo scripts)
# Or runtime-only (reports missing_host_entrypoints & next_steps):
forge init runtime --json
```

**Option 3 — Shell Installer + GitHub CI Templates (`install.sh`, Online & Air-Gapped)**

Use `install.sh` when you also want starter `.github/workflows/ci.yml` (`--with-ci`) or `auto-pr.yml` (`--with-auto-pr`) installed in one step. Re-running the same command safely upgrades runtime assets with atomic rollback while preserving `config.json`, `PLAYBOOK.md`, existing `AGENTS.md`/`CLAUDE.md` content, `.agents/goals/`, `.agents/coordination.json`, and legacy `.agents/current/` during upgrade migration:

```bash
# Online (pinned release tag)
curl -fsSL https://raw.githubusercontent.com/agateon/forge/v0.6.0-beta.2/templates/install.sh | FORGE_REF=v0.6.0-beta.2 bash -s -- . --ref v0.6.0-beta.2 --require-sha --with-ci

# Air-gapped / offline bundle (download agateon-forge-<version>-offline.tar.gz + SHA256SUMS.txt from GitHub Releases)
sh /path/to/forge-bundle/templates/install.sh . --offline --source-dir /path/to/forge-bundle --require-sha --expected-sha <sha40> --expected-manifest-sha256 <sha256> --with-ci
```

### First-Run 4-Step Checklist (After Install)

1. **Configure & probe once**: Run `python3 .agents/scripts/proto.py configure --mode single_goal --json` (or `--mode continuous --github-repo <owner/repo> --enable-github --json`), `python3 .agents/scripts/proto.py probe-capabilities --json`, and `python3 .agents/scripts/proto.py inspect-authority --json`, then fill in `.agents/PLAYBOOK.md` (stack, build/test commands, invariants).
2. **Wire your project tests in CI**: Replace the `project-tests` placeholder in `.github/workflows/ci.yml` (or set up `proto.py setup-bare-guard` / Gitea CI hooks) with your real test command.
3. **Commit & switch to your integration branch**: Commit the installed files, create your integration branch (`git checkout -b dev/auto-dev && git push -u origin dev/auto-dev`), and verify baseline health with `python3 .agents/scripts/proto.py check`, `python3 .agents/scripts/hygiene_check.py`, and read-only status views (`forge status --brief` or `forge status --html`—safe on any branch, including `main`).
4. **Start your first Goal**: Describe your Goal to your AI agent (or run `python3 .agents/scripts/proto.py init-goal --from-json <spec.json>`), then drive slices via your agent or `.agents/scripts/forge-loop.py --driver-managed`.

Full setup, `agateon-forge` packaging, air-gapped bundles, non-GitHub hosting, reusable workflow wiring, and multi-harness rules: [docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md).

### Thin-Repo Mode & Zero-Friction Upgrades (v0.6+)

By default, `forge install` initializes your repository in **Thin-Repo** mode (`--mode thin`): the Forge program stays in the installed `agateon-forge` CLI (`forge proto`, `forge hygiene`, `forge loop`, `forge connector`, `forge skill`, `forge protocol`), while your repo only stores project data (`.agents/config.json`, `.agents/coordination.json`, `.agents/PLAYBOOK.md`, `.agents/goals/`, `.agents/archive/`).

- **One-time host skill registration**: `forge setup-host` installs global agent skills into `~/.claude/skills/` and `~/.codex/skills/`.
- **Upgrade a Thin-Repo project**: `forge upgrade --to <version>` (see `VERSION` / GitHub Releases; updates `.agents/config.json` and CI workflow refs while leaving `.agents/archive/` untouched).
- **Migrate an existing vendored repo losslessly**: complete/archive any active Goal first, preview with `forge upgrade --to-thin --dry-run`, then run `forge upgrade --to-thin` (removes only manifest-verified runtime scripts, upgrades `AGENTS.md`/`CLAUDE.md` pointers, ensures `.agents/.gitattributes`, and preserves all Goals, archives, config, and playbook).
- **Air-gapped / bare sandbox fallback**: `forge install --mode vendored` or `forge vendor` embeds runtime scripts into `.agents/scripts/` when needed.
- **Health check & version guard**: `forge doctor` inspects install mode, version compatibility, and vendored drift. Use `templates/.github/workflows/ci-thin.yml` for a minimal Thin-Repo GitHub Actions gate.

## Operating Modes & Scenario Matrix

| Mode | When to Use | Entry Command |
| :--- | :--- | :--- |
| **Standalone Guard** | Lightweight verification & independent review on any branch (zero Goal state) | `forge guard init --verify-cmd "<cmd>" --require-review` |
| **Single-Goal (`dev/auto-dev`)** | Standard sequential autonomous development on one integration branch | `python3 .agents/scripts/proto.py init-goal --from-json <spec.json>` |
| **Multi-Goal (`dev/goal/<id>`)** | Concurrent isolated Goals delivered via `Forge-Delivery-Projection: v1` | `python3 .agents/scripts/proto.py start-goal-branch --goal-id <GID>` |
| **Parallel Work Units** | Concurrent non-overlapping slices in isolated Git worktrees | `python3 .agents/scripts/forge-loop.py --driver-managed --parallel --max-workers 2` |
| **External Driver Loop** | Unattended local/offline runs (`codex`, `claude`, `opencode`, or Gemini/custom via `FORGE_HARNESS_CMD`) | `python3 .agents/scripts/forge-loop.py --driver-managed --harness-timeout 600` |
| **Connector Turn (No Local Shell)** | Hosted / sandboxed agents submitting signed `.agents/connector-result.json` via split CI | `python3 .agents/scripts/connector_turn.py prepare --json` |

## Natural-Language Intent Commands

Once installed, `.agents/skills/autodev-protocol/SKILL.md` and `.agents/scripts/proto.py` handle discovery, branch checks, lock coordination, capability probing, and gates automatically. Express your intent directly:

| User Intent | Say to Your Agent |
| :--- | :--- |
| **Install / Adopt** | `Set up https://github.com/agateon/forge (pinned release v0.6.0-beta.2) and verify readiness` |
| **Enable & Configure** | `Configure Forge for continuous maintenance on <owner/repo> and probe trigger capabilities` |
| **Adjust Policy / Goal** | `Adjust Forge policy (e.g. switch mode or add requirement X) without dropping existing obligations` |
| **Check Real Status** | `Check Forge status` |
| **Start Autonomous Dev** | `Start Forge autonomous development` |
| **Run One Round** | `Advance one Forge round` |
| **Pause / Resume / Stop** | `Pause Forge` / `Resume Forge` / `Stop and revoke Forge authorization` |
| **Upgrade Forge** | `Upgrade Forge to <release-tag> while preserving current Goal and host files` |
| **Archive & Next Goal** | `Archive the completed Goal and start a new Goal: <your next goal>` |

## How the Full Lifecycle Works

1. **Install & Configure (once per repo)**: Install via `forge install` or `install.sh`, probe capabilities/authority, wire `project-tests`, and switch to `integration_branch` (default `dev/auto-dev`).
2. **Plan & Bootstrap a Goal (once per Goal)**: Materialize `.agents/goals/<goal_id>/` (`GOAL.md`, `TASKS.yaml`, `ACCEPTANCE.json`, `PROGRESS.jsonl`, `HANDOFF.md`, `DECISIONS.md`) with numbered clauses (`<GID>-C1..Cn`) via `proto.py init-goal --from-json <spec.json>` (automatically adds `T001` kickoff review, `T998` convergence audit, and `T999` release acceptance when release-gated, or omits `T999` with `--acceptance-mode none`).
3. **Deterministic-First Slice Loop**: Program-executable actions (`AUTO`) run via `proto.py run-auto` without waking an LLM. Semantic slices (`AGENT`) execute under one canonical `execution_contract` (`per_slice_remote_cas`)—via Driver–Worker control inversion (`forge-loop.sh --driver-managed` / `forge-loop.py --driver-managed` + `proto.py deliver-result`) or SubAgent dispatch—and code, test, CI, and protected-doc edits cannot skip fresh-context `IN_REVIEW`.
4. **Convergence & Release (`T998` → `T999`)**: `T998` audits Goal coverage and repo hygiene; `T999` verifies `ACCEPTANCE.json` in the target environment and writes `RELEASE.json`, followed by `GITHUB_TOKEN`-only split CI (`connector-seal` → `trusted-tx-writeback`) / Auto-PR release to `main` (or `proto.py integrate-gitea` / `proto.py integrate-bare`), default-branch verification, and `completed` soft halt.
5. **Archive & Roll Over**: Sync `main` back into `integration_branch`, run `proto.py archive --goal-id <goal_id>` to move `.agents/goals/<goal_id>/` read-only into `.agents/archive/<goal_id>/`, and initialize the next Goal.

## Native Windows Support

Forge runs natively on Windows 10/11 (PowerShell or `cmd.exe`) with **no Bash or WSL required** (`install.sh` via Git Bash remains optional):

- **Three dependency layers**:
  1. **Base dependencies (required)**: Python >= 3.11 and Git for Windows.
  2. **Harness dependencies (for autonomous LLM dispatch)**: `codex`, `claude`, `opencode`, or a custom `FORGE_HARNESS_CMD` on `PATH`.
  3. **Project build/test dependencies (host repo)**: Whatever toolchain and test runner your repository's `verify_cmd` and CI require.
- **Python interpreter (`FORGE_PYTHON`)**: Forge skips Microsoft Store `WindowsApps` stub executables automatically. If multiple Python installations exist, set `$env:FORGE_PYTHON = "C:\Python311\python.exe"` (PowerShell) or `set FORGE_PYTHON=C:\Python311\python.exe` (`cmd.exe`).
- **PowerShell quick start**:
  ```powershell
  $env:PYTHONIOENCODING = "utf-8"
  python -m pip install https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl
  forge install --json
  python .agents/scripts/proto.py probe-capabilities --json
  forge status --brief
  ```
- **UTF-8, LF & no Developer Mode required**: `.gitattributes` enforces `eol=lf` on source/protocol files, runtime helpers normalize CRLF/LF with `encoding="utf-8"`, and symlink helpers fall back to safe file/directory copy without elevated privileges.
- **Smoke verification**: Run `python -m pytest -q tests/unit/ -m windows_smoke` (runs the real `forge install` + end-to-end Goal lifecycle test on `windows-latest` in GitHub Actions CI).

## Execution Drivers (Priority Order) and Git Transports

1. **Continuous Self-Driving Mode with Driver–Worker Control Inversion** (external loop, preferred for unattended local/offline runs):
   Run `.agents/scripts/forge-loop.sh --driver-managed --harness-timeout 600 --harness codex` (or `python .agents/scripts/forge-loop.py --driver-managed ...` on Windows; supports `codex`, `claude`, `opencode`, `dsh`, or custom `FORGE_HARNESS_CMD`). Executes `AUTO` actions without waking an LLM, owns pre-claim CAS (`proto.py lock`), spawns a **fresh isolated Worker** per `AGENT` slice emitting `FORGE_RESULT_FILE`, settles state strictly via `proto.py deliver-result`, and classifies hung workers as non-logic `UNKNOWN_TIMEOUT`.
2. **Coordinator SubAgent / Child-Process Dispatch Mode** (preferred in interactive harnesses):
   The coordinator stays lightweight and loops via `python3 .agents/scripts/proto.py dispatch --owner <SLOT_ID> --json`, spawning **one fresh SubAgent per slice** with a unique `worker_owner` (or falling back to `child_process_cmd`).
3. **Scheduled Unattended Mode** (timer-driven):
   Use native `cron` / `systemd` timers / GitHub Actions `schedule:` (zero idle model cost) or cloud Agent schedulers using Template B in [`.agents/TEMPLATES.md`](.agents/TEMPLATES.md).
4. **Single-Session Interactive Fallback**:
   Use when no verified background trigger is available; hand off `IN_REVIEW` slices to a fresh session or another node rather than self-reviewing.

Native Git (GitHub, self-hosted Gitea, or shared bare Git) and the [Connector adapter](.agents/adapters/connector-3d.md) (`.agents/connector-result.json` + split `connector-seal` → `trusted-tx-writeback` `GITHUB_TOKEN`-only CI) are transport choices independent of the driver.

## Core Capabilities

- **Hosting Neutrality & Offline Lifecycle**: `forge_lib/hosting.py` and `proto.py` (`inspect-authority`, `setup-bare-guard`, `integrate-bare`, `integrate-gitea`, `discover-inputs`, `execute-writeback`) support GitHub, Gitea, and bare Git; `install.sh --offline` supports air-gapped installs with atomic rollback.
- **Unified Driver–Worker Boundary**: `forge-loop.py --driver-managed`, `proto.py dispatch --driver-managed`, `proto.py deliver-result`, and Connector `.agents/connector-result.json` enforce tamper-resistant settlement across native CLIs, custom harnesses, and Connector nodes.
- **Split-Privilege Trusted Transaction Boundary (`connector-seal` → `trusted-tx-writeback`)**: Read-only candidate validation runs separately from high-privilege `GITHUB_TOKEN` writeback on the pinned default-branch controller with zero candidate code execution.
- **Fact Verification & Evidence Checks**: Verify needed facts before starting work; supports change-driven freshness (`proto.py record-research`, `check-research-freshness`, honest `DEGRADED_OFFLINE` reporting) and strict evidence-vs-authorization separation (`proto.py validate-external-source`).
- **Deterministic State Machine & Hygiene Gates**: Zero-dependency Python 3.11+ `proto.py` and `hygiene_check.py` enforce protocol invariants, candidate-bound `verify_cmd` receipts, broken-link/orphan-doc checks, and observable `engineering_cost` metrics.
- **Cross-Session Memory & Recovery**: Append-only `DECISIONS.md`, single-snapshot `HANDOFF.md`, `PROGRESS.jsonl`, and read-only `archive/` history.

## Engineering Method Research

[Research & design index](docs/research/README.md) · [Unified v0.5 product architecture](docs/research/v0.5-unified-product-architecture.md) · [Next-generation Forge engineering method proposal (Chinese)](docs/research/next-generation-engineering-method.md)

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `.agents/PROTOCOL.md` | Full AutoDev Protocol specification |
| `.agents/adapters/connector-3d.md` | Connector execution adapter (3D) & hosted MCP boundary |
| `.agents/RELEASE-ACCEPTANCE.md` | Release acceptance baseline & evidence record rules |
| `.agents/scripts/` | `proto.py`, `hygiene_check.py`, `connector_turn.py`, `init.sh`, `forge-loop.py`, `forge-loop.sh`, `forge_lib/` |
| `src/agateon_forge/` | Packaged `agateon-forge` Python CLI (`forge` entrypoint) |
| `.github/workflows/protocol-gate.yml` | Reusable GitHub Actions protocol gate (`workflow_call`) |
| `.agents/skills/autodev-protocol/` | AAIF `SKILL.md` self-contained progressive-disclosure entrypoint |
| `templates/` | Starter `.agents/` files, `AGENTS.md`, `CLAUDE.md`, CI/Auto-PR workflows, and `install.sh` |
| `docs/` | Adoption guide and engineering method research |
| [`examples/guard-demo/`](examples/guard-demo/README.md) | Zero-network runnable `forge guard` counterexample demo |
| `VERSION` & `CHANGELOG.md` | SemVer release version & [Keep a Changelog](CHANGELOG.md) history |
| `scripts/bump_version.py` | Zero-dependency SemVer bump, consistency check & release-notes CLI |
| `scripts/build_release_artifacts.py` | Zero-dependency wheel smoke check & air-gapped offline bundle builder |
| `tests/unit/` | Behavior-level protocol, Connector, hosting-neutrality, offline/recovery & versioning tests |

Note: native CLI `session_continuation` is marked `experimental: true` and disabled by default in `forge_lib/config_policy.py` and `forge-loop.py` until explicitly opted in (`--enable-experimental-session-continuation` or `session_continuation.enabled: true`).

## License

[MIT](LICENSE)

## User Entrypoint & Control Surface

Run, inspect, steer, pause, or take over any Forge Goal from one consistent CLI:

```bash
forge run "Implement feature X with unit tests"   # Auto-init Goal & run (or --input spec.md, --detach)
forge status                                      # Active Goal, revision, fencing, detached PID, Git diff
forge revise "Switch output to JSON"              # Atomic goal_revision + fencing_token bump
forge pause --reason "manual edit"                # Fence leases, stop detached tree, ready for native Git
forge resume                                      # Detect manual Git commits/edits & flag stale evidence
forge stop                                        # Stop Goal cleanly
```
