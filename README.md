# Agateon Forge

**Goal-Driven Autonomous Engineering** · [中文文档](README.zh-CN.md) · [Changelog](CHANGELOG.md)

**Agateon Forge** (short: **Forge**) is a project-agnostic, hosting-neutral autonomous software engineering protocol and deterministic tooling suite. It turns AI coding agents into disciplined, resumable, lease-coordinated collaborators driven by verifiable goals across GitHub, self-hosted Gitea, and shared bare Git repositories—including air-gapped offline environments.

## Natural-Language Intent Commands (No Long Prompts to Memorize)

All discovery, configuration, branch switching, lock checks, trigger capability probing, authority inspection, research evidence tracking, and gate enforcement live inside the installed `.agents/skills/autodev-protocol/SKILL.md` and `.agents/scripts/proto.py`. Express your intent directly:

| User Intent | Say to Your Agent |
| :--- | :--- |
| **Install / Adopt** | `Set up https://github.com/agateon/forge (pinned release v0.5.24) and verify readiness` |
| **Enable & Configure** | `Configure Forge for continuous maintenance on <owner/repo> and probe trigger capabilities` |
| **Adjust Policy / Goal** | `Adjust Forge policy (e.g. switch mode or add requirement X) without dropping existing obligations` |
| **Check Real Status** | `Check Forge status` |
| **Start Autonomous Dev** | `Start Forge autonomous development` |
| **Run One Round** | `Advance one Forge round` |
| **Pause / Resume / Stop** | `Pause Forge` / `Resume Forge` / `Stop and revoke Forge authorization` |
| **Upgrade Forge** | `Upgrade Forge to <release-tag> while preserving current Goal and host files` |
| **Archive & Next Goal** | `Archive the completed Goal and start a new Goal: <your next goal>` |

## End-to-End Workflow

1. **Install & Configure (once per repo)**: Install the `agateon-forge` CLI (`pipx` / `uvx` / release wheel) or run `install.sh --with-ci` online—or `--offline --source-dir <bundle> --require-sha --expected-sha <sha40> --expected-manifest-sha256 <sha256>` in air-gapped environments (or ask your agent to set up Forge). Fresh installs start in a genuine `halted` + empty ready state (no fake `G1` Goal), generate `.agents/config.json` from single-source defaults, and merge a non-destructive `<!-- FORGE:BEGIN -->` ... `<!-- FORGE:END -->` pointer block into existing `AGENTS.md`/`CLAUDE.md` without overwriting project rules. Run `python3 .agents/scripts/proto.py configure`, `python3 .agents/scripts/proto.py probe-capabilities --json`, and `python3 .agents/scripts/proto.py inspect-authority --json` for a verifiable setup receipt, fill in `.agents/PLAYBOOK.md` and CI (`project-tests`), and switch to `integration_branch` (default `dev/auto-dev`).
2. **Plan & Bootstrap a Goal (once per Goal)**: Materialize a unified Goal directory `.agents/goals/<goal_id>/` (`GOAL.md`, `TASKS.yaml`, `ACCEPTANCE.json`, `PROGRESS.jsonl`, `HANDOFF.md`, `DECISIONS.md`) with numbered acceptance clauses (`<GID>-C1..Cn`) and `Authority Refs` via `proto.py init-goal --from-json <spec.json>` (automatically inserts `T001` holistic kickoff review, `T998` convergence audit, and `T999` real-environment acceptance when release-gated, or omits `T999` cleanly under `--acceptance-mode none`).
3. **Deterministic-First Autonomous Loop**: Program-executable actions (`AUTO`: preflight, archive, verified writeback, pre-claim lock recovery) execute via `proto.py run-auto` without waking an LLM. Semantic slices (`AGENT`) execute under one canonical structured `execution_contract` (`per_slice_remote_cas`) on `integration_branch`—either via Driver–Worker control inversion (`forge-loop.sh --driver-managed` + `proto.py dispatch --driver-managed` + `proto.py deliver-result` across native `codex`/`claude`/`opencode` or custom harnesses, and `.agents/connector-result.json` for Connector workers) or direct `next → lock → implement or independent review → local gates → unlock & push`. Code, test, CI, and protected-doc changes cannot skip fresh-context `IN_REVIEW`.
4. **Convergence & Release (`T998` → `T999`)**: Once functional tasks are `DONE`, `T998` audits Goal coverage and repo hygiene (appending remediation tasks if gaps exist); `T999` verifies `ACCEPTANCE.json` in the real target environment and writes `RELEASE.json`, followed by `releasing` → `GITHUB_TOKEN`-only split CI (`connector-seal` → `trusted-tx-writeback`) / Auto-PR release to `main` (or unified Gitea `proto.py integrate-gitea` / bare Git `proto.py integrate-bare` atomic `update-ref` integration) → green default-branch verification → `completed` soft halt.
5. **Archive & Roll Over**: Merge `main` back into `integration_branch`, run `proto.py archive --goal-id <goal_id>` to move `.agents/goals/<goal_id>/` read-only into `.agents/archive/<goal_id>/`, and run `init-goal` for the next milestone while keeping the repository root clean.

## Manual Install, CLI Packaging & Safe Upgrade

### Option A: `agateon-forge` CLI (`pipx` / `uvx` / GitHub Release Wheel)

Install the zero-dependency Python package from a GitHub Release wheel (`agateon_forge-<version>-py3-none-any.whl`, verified against `SHA256SUMS.txt`) or via `pipx` / `uvx`:

```bash
# Install from a pinned GitHub Release wheel (or local wheel)
pipx install https://github.com/agateon/forge/releases/download/v0.5.24/agateon_forge-0.5.24-py3-none-any.whl
# Or run ephemerally with uvx
uvx --from https://github.com/agateon/forge/releases/download/v0.5.24/agateon_forge-0.5.24-py3-none-any.whl forge status --brief
```

### Option B: Direct Repository Installer (`install.sh`, Online & Air-Gapped)

Pin a stable release tag (e.g. `v0.5.24`) with `--ref` / `FORGE_REF` (and `--require-sha` or `--expected-sha <sha40>`) for reproducible installs. Re-running the same command in an already-adopted repository safely updates runtime assets (with staged atomic rollback on partial failure) and refreshes only the delimited Forge pointer block in `AGENTS.md`/`CLAUDE.md` **without overwriting** project-private `config.json`, `PLAYBOOK.md`, existing `AGENTS.md`/`CLAUDE.md` user content, or active Goal state (`.agents/goals/`, `.agents/coordination.json`, and legacy `.agents/current/` during upgrade migration):

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/v0.5.24/templates/install.sh | FORGE_REF=v0.5.24 bash -s -- . --ref v0.5.24 --require-sha --with-ci
```

**Air-Gapped / Offline Bundle Install** (download `agateon-forge-<version>-offline.tar.gz` and `SHA256SUMS.txt` from GitHub Releases; zero public network fallback; verifies local `bundle-meta.json`, `--expected-sha`, and out-of-band `--expected-manifest-sha256`):

```bash
sh /path/to/forge-bundle/templates/install.sh . --offline --source-dir /path/to/forge-bundle --require-sha --expected-sha <sha40> --expected-manifest-sha256 <sha256> --with-ci
```

*(Pass `--with-auto-pr` to also install `auto-pr.yml`, or omit `--ref` / `FORGE_REF` for online installs from `main`.)*

### Native Windows Support

Forge runs natively on Windows 10/11 (PowerShell or `cmd.exe`) with **no Bash or WSL required** (`install.sh` via Git Bash remains optional):

- **Three dependency layers**:
  1. **Base dependencies (required)**: Python >= 3.11 and Git for Windows.
  2. **Harness dependencies (for autonomous LLM dispatch)**: `codex`, `claude`, `opencode`, or a custom `FORGE_HARNESS_CMD` available on `PATH`.
  3. **Project build/test dependencies (host repo)**: Whatever toolchain and test runner your repository's `verify_cmd` and CI require.
- **Python interpreter (`FORGE_PYTHON`)**: Forge skips Microsoft Store `WindowsApps` stub executables automatically. If multiple Python installations exist, set `$env:FORGE_PYTHON = "C:\Python311\python.exe"` (PowerShell) or `set FORGE_PYTHON=C:\Python311\python.exe` (`cmd.exe`).
- **Native onboarding (`forge install` — unreleased `main` source)**: The published `v0.5.24` release wheel predates `forge install` and does **not** ship it. For the current released `v0.5.24`, use `install.sh` pinned to `v0.5.24` (via WSL / Git Bash) or run runtime scripts from a source checkout. For native Windows pure-Python onboarding from unreleased `main` source:
  ```powershell
  $env:PYTHONIOENCODING = "utf-8"
  python -m pip install git+https://github.com/agateon/forge.git
  # Or from a local checkout: python -m pip install .
  forge install --json           # Full non-destructive host onboarding (AGENTS.md, CLAUDE.md, .agents/PLAYBOOK.md, .agents/config.json, runtime assets, controller-version.json)
  # Or runtime-only:
  forge init runtime --json      # Runtime assets only; reports missing_host_entrypoints & next_steps
  python .agents/scripts/proto.py probe-capabilities --json
  forge status --brief
  ```
  Wheel release installation (`releases/download/v<next>/...`) will apply once the next formal version is authorized and released.
- **UTF-8 & LF hygiene**: `.gitattributes` enforces `eol=lf` on source/protocol files, and runtime digest/subprocess helpers normalize CRLF/LF and use `encoding="utf-8"`. Set `$env:PYTHONIOENCODING = "utf-8"` in PowerShell CI/shells when invoking Python scripts directly.
- **No Developer Mode required**: Symlink helpers fall back to safe file/directory copy when Windows rejects symlink creation without elevated privileges.
- **Smoke verification**: Run `python -m pytest -q tests/unit/ -m windows_smoke` (executes the real `forge install` + end-to-end Goal lifecycle test on `windows-latest` in GitHub Actions CI).

### Quick Onboarding: `forge guard` & `forge status`

- **Stateless `forge guard` (zero-config, no branch switch required)**: Run `forge guard init [--with-ci] [--verify-cmd CMD] [--require-review]`, `forge guard verify` (falls back to `default_verify_cmd`), and `forge guard check` (enforces `require_independent_review`, candidate SHA binding, and explicit `UNKNOWN` rejection when reviewer independence cannot be proven). SQLite, runtime relocation, and mandatory guard-first remain explicitly deferred.
- **Read-only status dashboards (`--brief`, `--html`, `--json`)**: Run `forge status --brief` or `forge status --html` (or `python3 .agents/scripts/proto.py status --brief`) on any branch—including `main` or detached `HEAD`—with exit code `0` and an informational branch notice, while write/claim/loop commands remain strictly gated to your configured `integration_branch`.

**3-Step First-Run Checklist**:
1. Run `python3 .agents/scripts/proto.py configure --mode single_goal --json` (or `--mode continuous --github-repo <owner/repo> --enable-github --json`), `python3 .agents/scripts/proto.py probe-capabilities --json`, and `python3 .agents/scripts/proto.py inspect-authority --json` to verify policy defaults, trigger capabilities, and Git hosting authority, then update `.agents/PLAYBOOK.md` (stack, build/test commands, invariants).
2. Replace the `project-tests` placeholder in `.github/workflows/ci.yml` (or wire `proto.py setup-bare-guard` / Gitea CI hooks) with your real build and test command.
3. Switch to your integration branch (e.g. `git checkout -b dev/auto-dev`), run `python3 .agents/scripts/proto.py check` and `python3 .agents/scripts/hygiene_check.py`, and follow any actionable config hints (`hygiene.ignore_globs`, `standard_entrypoints`) for existing directories.

Full setup, `agateon-forge` packaging, air-gapped offline bundles, non-GitHub hosting, reusable workflow wiring, and multi-harness rules: [docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md).

## Execution Drivers (Priority Order) and Git Transports

1. **Continuous Self-Driving Mode with Driver–Worker Control Inversion** (external loop, preferred for unattended local/offline runs):
   Run `.agents/scripts/forge-loop.sh --driver-managed --harness-timeout 600 --harness codex` (unified across native `codex`, `claude`, `opencode`, `dsh`, or custom `FORGE_HARNESS_CMD` including offline local LLMs). Executes deterministic `AUTO` actions without waking an LLM, owns pre-claim CAS (`proto.py lock`), dispatches via `proto.py dispatch --driver-managed` with unified `FORGE_*` delivery env vars, spawns a **fresh isolated Worker** per `AGENT` slice that emits a structured delivery JSON (`FORGE_RESULT_FILE`), settles authoritative state exclusively through `proto.py deliver-result` (blocking worker tampering and restoring tampered authoritative files on release), and classifies timeouts as `UNKNOWN_TIMEOUT` for bounded non-logic recovery without incrementing logic `fail_count`.
2. **Coordinator SubAgent / Child-Process Dispatch Mode** (preferred in interactive harnesses):
   The coordinator session stays lightweight (no bulky code reads) and loops serially via `python3 .agents/scripts/proto.py dispatch --owner <SLOT_ID> --json`, consuming the canonical `execution_contract` and spawning **one fresh SubAgent per slice** with a unique `worker_owner` (or falling back to `child_process_cmd` via shell when native SubAgents are unavailable). Keeps context clean and enforces author/reviewer isolation automatically.
3. **Scheduled Unattended Mode** (timer-driven):
   Use native `cron` / `systemd` timers / GitHub Actions `schedule:` (zero idle model cost) or cloud Agent schedulers (honestly reporting platform wake cost) using Template B in [`.agents/TEMPLATES.md`](.agents/TEMPLATES.md).
4. **Single-Session Interactive Fallback**:
   Use when no verified background trigger is available; hand off `IN_REVIEW` slices to a fresh session or another node rather than self-reviewing.

Native Git (across GitHub, self-hosted Gitea, or shared bare Git) and the [Connector adapter](.agents/adapters/connector-3d.md) (`.agents/connector-result.json` structured delivery + low-privilege `connector-seal` → high-privilege `trusted-tx-writeback` `GITHUB_TOKEN`-only split CI/Auto-PR workflows with zero candidate code execution in the writeback job) are transport choices, independent of the driver. Connector-only agents use exact staging commits and non-force CAS; project adoption and real capability checks are required.

## Core Capabilities

- **Hosting Neutrality & Unified Bare Git / Gitea Lifecycle**: `forge_lib/hosting.py` and `proto.py` (`inspect-authority`, `setup-bare-guard`, `integrate-bare`, `integrate-gitea`, `discover-inputs`, `execute-writeback`) integrate GitHub, self-hosted Gitea, and shared bare Git repositories directly into the unified Forge lifecycle. `install.sh --offline --source-dir <bundle> --expected-sha <sha40> --expected-manifest-sha256 <sha256>` installs and upgrades with zero public network fallback and atomic rollback.
- **Unified Native Harness & Connector Driver–Worker Contract**: `forge-loop.sh --driver-managed`, `proto.py dispatch --driver-managed`, `proto.py deliver-result`, and Connector `.agents/connector-result.json` enforce the same untrusted-worker vs. authoritative-settlement boundary across `codex`, `claude`, `opencode`, custom harnesses, and Connector nodes; `--harness-timeout` handles hung workers as non-logic `UNKNOWN_TIMEOUT` with safe lock release and tamper restoration.
- **Split-Privilege Trusted Transaction Boundary (`connector-seal` → `trusted-tx-writeback`)**: `connector_turn.py` (`seal --output-json` / `apply-cas --sealed-payload` / `propose` / `reconcile`) and split `ci.yml` / `auto-pr.yml` workflows isolate read-only candidate validation (using trusted sibling `proto.py`/`hygiene_check.py`) from high-privilege `GITHUB_TOKEN` writeback running strictly on the pinned default-branch controller with zero candidate code, controller, or `verify_cmd` execution.
- **Natural-Language Kickoff & Unified Config**: Self-contained `.agents/skills/autodev-protocol/SKILL.md`, install-vs-init separation (`halted` empty ready state), single-source `config_policy.DEFAULT_CONFIG`, unified `AGENTS.md`/`CLAUDE.md` pointer merging, verifiable `proto.py configure`, and honest 4-tier `proto.py probe-capabilities`.
- **Fact Verification & Evidence Checks**: Verify needed facts before starting work and never treat unverified external data as fact; supports change-driven evidence freshness (`proto.py record-research`, `check-research-freshness`, honest `DEGRADED_OFFLINE` reporting), and strict evidence-vs-authorization separation (`proto.py validate-external-source`).
- **Goal-First Contracts & Single `execution_contract`**: Numbered acceptance clauses (`.agents/goals/<goal_id>/GOAL.md`) bound to language-agnostic project tests and real-environment evidence, plus one canonical `execution_contract` shared across `dispatch`, `forge-loop.sh`, `SKILL.md`, `TEMPLATES.md`, and runtime adapters.
- **Deterministic State Machine & Observable Cost Metrics (`proto.py`)**: Zero-dependency Python 3.11+ CLI (`status`, `next`, `dispatch`, `deliver-result`, `inspect-authority`, `setup-bare-guard`, `integrate-bare`, `integrate-gitea`, `discover-inputs`, `execute-writeback`, `project-decide`, `run-auto`, `run-verify`, `metrics`, `configure`, `probe-capabilities`, `lock`, `unlock`, `check`, `verify-diff`, `verify-history`, `archive`, `init-goal`) enforcing hard invariants and reporting observable `engineering_cost` metrics without fabricated savings percentages.
- **Hygiene & Contract Gates (`hygiene_check.py`)**: Repository-wide broken link detection, configurable stale-term scanning, orphan doc checks, tracked `.tmp/` blocking, oversized evidence warnings, and language-agnostic contract coverage checks.
- **Cross-Session Memory & Recovery**: Append-only `DECISIONS.md` (recommended soft cap for readability), single-snapshot `HANDOFF.md`, `PROGRESS.jsonl`, and `archive/` history.

## Engineering Method Research

[Research & design index](docs/research/README.md) · [Unified v0.5 product architecture](docs/research/v0.5-unified-product-architecture.md) · [Next-generation Forge engineering method proposal (Chinese)](docs/research/next-generation-engineering-method.md)

## Repository Layout

| Path | Purpose |
| :--- | :--- |
| `.agents/PROTOCOL.md` | Full AutoDev Protocol specification |
| `.agents/adapters/connector-3d.md` | Connector execution adapter (3D) & hosted MCP boundary |
| `.agents/RELEASE-ACCEPTANCE.md` | Release acceptance baseline & evidence record rules |
| `.agents/scripts/` | `proto.py`, `hygiene_check.py`, `connector_turn.py`, `init.sh`, `forge-loop.sh`, `forge_lib/` |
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

## Zero-Network `forge guard` Demo

Try stateless `forge guard` (same-session self-review rejection, stale-receipt detection, and independent-review pass) with zero API keys and zero network access:

```bash
python3 examples/guard-demo/run_demo.py
```

Note: native CLI `session_continuation` is marked `experimental: true` and disabled by default in `forge_lib/config_policy.py` and `forge-loop.py` until explicitly opted in (`--enable-experimental-session-continuation` or `session_continuation.enabled: true`).

## License

[MIT](LICENSE)
