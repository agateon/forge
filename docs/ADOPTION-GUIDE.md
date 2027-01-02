# Forge Adoption Guide

This guide explains how to adopt **Forge (AutoDev Protocol)** in any Git repository—online or air-gapped, on GitHub, self-hosted Gitea, or a shared bare Git remote—with clean separation between **installation** and **Goal initialization**.

## 0. Choose Your Onboarding Path

| Scenario | Recommended Route | Start Here |
| :--- | :--- | :--- |
| **Try lightweight verification & review guard only** (no branch switch) | `agateon-forge` CLI + `forge guard` | [Section 1 (Option A)](#option-a-install-agateon-forge-cli--forge-install-macos--linux--windows) → [Section 3](#3-initialize-your-first-real-goal-or-try-stateless-forge-guard) |
| **Standard full repo adoption** (macOS, Linux, or Windows, zero Bash/WSL) | `agateon-forge` CLI + `forge install` | [Section 1 (Option A)](#option-a-install-agateon-forge-cli--forge-install-macos--linux--windows) → [Section 2](#2-configure-your-repository) → [Section 3](#3-initialize-your-first-real-goal-or-try-stateless-forge-guard) |
| **Full adoption + starter GitHub Actions CI / Auto-PR templates** | `install.sh --with-ci [--with-auto-pr]` | [Section 1 (Option B)](#option-b-direct-repository-installer-installsh--ci-templates) → [Section 2](#2-configure-your-repository) → [Section 4](#4-ci-integration--non-github-hosting) |
| **Air-gapped / offline or Gitea / shared bare Git** | Offline tarball + `install.sh --offline` | [Air-Gapped Install](#air-gapped--offline-bundle-installation---offline) → [Non-GitHub Hosting](#non-github-hosting-self-hosted-gitea--shared-bare-git) |
| **Upgrade an existing Forge repository (`v0.5.x` / `v0.4.x`)** | `forge upgrade --to-thin`, `forge upgrade --to <version>`, or `migrate-v05` | [Upgrading an Existing or Legacy Repository](#upgrading-an-existing-or-legacy-v04x-repository) |

## 1. Install Into Your Repository (Install -> Ready State)

### Option A: Install `agateon-forge` CLI + `forge install` (macOS / Linux / Windows)

Every tagged GitHub Release publishes a zero-dependency wheel (`agateon_forge-<version>-py3-none-any.whl`), source archive (`sdist`), offline bundle (`agateon-forge-<version>-offline.tar.gz`), and `SHA256SUMS.txt`. The published wheel ships pure-Python `forge install` natively:

```bash
# 1. Install CLI from a pinned release wheel (or from source: python3 -m pip install git+https://github.com/agateon/forge.git)
pipx install https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl
# Or run status ephemerally without global installation:
uvx --from https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl forge status --brief

# 2. Onboard your repository (defaults to Thin-Repo --mode thin; pass --mode vendored to copy runtime scripts)
forge install --repo-root . --json

# Or install runtime assets only (reports missing_host_entrypoints & next_steps):
forge init runtime --repo-root . --json
```

`forge install` defaults to **Thin-Repo** mode (`--mode thin`, zero scripts vendored): it creates or merges delimited `<!-- FORGE:BEGIN -->` ... `<!-- FORGE:END -->` pointer blocks in `AGENTS.md`/`CLAUDE.md`, writes `.agents/.gitattributes` for LF consistency, and initializes `.agents/PLAYBOOK.md`, `.agents/config.json` (`install_mode: "thin"`, `forge_version`), and empty unified `.agents/coordination.json` only when absent (never overwriting user edits). Passing `--mode vendored` (or `forge vendor`) copies all `runtime_assets` listed in `runtime/manifest.json` into `.agents/` and records `.agents/controller-version.json` and `.agents/forge-install.json`.

### Option B: Direct Repository Installer (`install.sh` + CI Templates)

Use `install.sh` when you also want starter GitHub Actions workflows (`--with-ci`, `--with-auto-pr`) installed against a pinned release tag or commit SHA (replace `<FORGE_TAG>` with the released tag, e.g. `v0.6.0-beta.2`):

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/<FORGE_TAG>/templates/install.sh | FORGE_REF=<FORGE_TAG> sh -s -- . --ref <FORGE_TAG> --require-sha --with-auto-pr
```

Or from a local Forge checkout:

```bash
sh /path/to/forge/templates/install.sh /path/to/your-repo --with-auto-pr
```

### Air-Gapped / Offline Bundle Installation (`--offline`)

In network-isolated environments, download `agateon-forge-<version>-offline.tar.gz` and `SHA256SUMS.txt` from GitHub Releases, verify the tarball checksum, extract it, and pass `--offline --source-dir <local-bundle> --require-sha --expected-sha <sha40> --expected-manifest-sha256 <sha256>` (or set `FORGE_OFFLINE=1`). Public network fallback is strictly disabled; `install.sh` verifies Git sources byte-for-byte against `git show <expected_sha>` and verifies offline bundles against the out-of-band `--expected-manifest-sha256` + `bundle-meta.json` `asset_sha256` before staged atomic replacement with automatic rollback on any failure:

```bash
sh /path/to/forge-bundle/templates/install.sh /path/to/your-repo \
  --offline \
  --source-dir /path/to/forge-bundle \
  --require-sha \
  --expected-sha <40-char-commit-sha> \
  --expected-manifest-sha256 <64-char-manifest-sha256> \
  --with-ci
```

### What Installation Does (and Safe Upgrade)

- Installs versioned runtime assets strictly from `runtime/manifest.json` (single source of truth) into `.agents/` (including `proto.py`, `hygiene_check.py`, `forge-loop.py`, `forge-loop.sh`, `connector_turn.py`, split `forge_lib/*.py` submodules, `skills/autodev-protocol/SKILL.md`, `PROTOCOL.md`, `RELEASE-ACCEPTANCE.md`, `TEMPLATES.md`, and `adapters/`).
- Generates `.agents/config.json` from the single authoritative `forge_lib/config_policy.py` `DEFAULT_CONFIG` (with unified `state_files_prefix: ".agents/goals/"` and `protected_docs` covering `.agents/goals/*/GOAL.md` and `.agents/goals/*/ACCEPTANCE.json`).
- Initializes a **genuine ready state** (`status: "halted"`, empty `.agents/coordination.json` / `.agents/goals/`, no fake `G1` Goal, no fake `ACCEPTANCE.json`) that passes `python3 .agents/scripts/proto.py check` immediately.
- Non-destructively merges delimited `<!-- FORGE:BEGIN -->`...`<!-- FORGE:END -->` pointers into `AGENTS.md` and `CLAUDE.md`.
- On **upgrade** (e.g. `v0.4.8` -> `v0.6.0-beta.2`), atomically updates runtime assets with automatic rollback on failure while preserving your active Goal, `.agents/goals/*`, `.agents/coordination.json`, `.agents/archive/*`, `.agents/config.json`, `.agents/PLAYBOOK.md`, and legacy `.agents/current/*` / `.agents/lock.json` during migration.

### Upgrading an Existing or Legacy (`v0.4.x`) Repository

Choose the track matching your current repository layout:

1. **`v0.5.x` Vendored → Thin-Repo (Recommended)**:
   - Ensure no active Goal is in progress (complete and archive it first; `forge upgrade --to-thin` fails closed if `.agents/coordination.json` `active_goals` or legacy `.agents/current/` is active).
   - Install the target `agateon-forge` wheel from [GitHub Releases](https://github.com/agateon/forge/releases) (check `forge --version`) and run `forge setup-host` once per machine.
   - Preview and migrate losslessly:
     ```bash
     forge upgrade --to-thin --dry-run
     forge upgrade --to-thin
     forge doctor
     forge proto check
     ```
     Only manifest-verified managed runtime files are removed; all Goals, `.agents/archive/`, `.agents/config.json`, and `.agents/PLAYBOOK.md` are preserved, `.agents/.gitattributes` is ensured, and `AGENTS.md`/`CLAUDE.md` pointers are upgraded without dropping custom sections. If local edits exist in managed script paths, `--to-thin` fails closed—review them first and pass `--force-remove-modified` only if intended (a recoverable backup snapshot is still written).
2. **Thin-Repo → Newer Thin-Repo**:
   - Upgrade the `agateon-forge` CLI and run `forge upgrade --to <version>` (updates `.agents/config.json` `forge_version` and CI workflow refs; `.agents/archive/` is never touched), then verify with `forge doctor`.
3. **Vendored → Vendored or Legacy `v0.4.x` Layout**:
   - Refresh vendored runtime assets via `forge install --mode vendored --repo-root . --json` or `install.sh --ref <FORGE_TAG> --require-sha` (adds atomic staged rollback, `--with-ci`/`--with-auto-pr` refresh, and `--offline --expected-manifest-sha256` verification).
   - If legacy `.agents/lock.json` or `.agents/current/` exists, migrate idempotently into unified `.agents/coordination.json` + `.agents/goals/<goal_id>/`:
     ```bash
     python3 .agents/scripts/proto.py migrate-v05 --dry-run
     python3 .agents/scripts/proto.py migrate-v05
     ```
   - Verify post-upgrade health with `python3 .agents/scripts/proto.py check` and `python3 .agents/scripts/hygiene_check.py --strict-contracts`.

> **`forge install` vs `install.sh` summary**: `forge install` defaults to Thin-Repo (`--mode thin`, zero vendored scripts) and supports `--mode vendored` to copy all `runtime/manifest.json` assets on macOS/Linux/Windows without Bash; `install.sh` always installs vendored `runtime/manifest.json` assets and adds starter GitHub Actions workflows (`--with-ci` / `--with-auto-pr`), atomic staged rollback on upgrade, and out-of-band `--offline --expected-manifest-sha256` verification.

### Thin-Repo Mode & Lossless Migration (`v0.6+`)

`forge install` now defaults to **Thin-Repo** mode (`--mode thin`), keeping 0 Forge scripts inside your repository while recording `install_mode: "thin"` and `forge_version` in `.agents/config.json`.

```bash
# New Thin-Repo onboarding
forge install
forge setup-host      # optional one-time global skill setup (~/.claude/skills, ~/.codex/skills)
forge doctor          # inspect install mode & version compatibility

# Lossless migration from a v0.5 vendored repository
forge upgrade --to-thin --dry-run
forge upgrade --to-thin

# Air-gapped / bare sandbox fallback (vendors scripts into .agents/scripts/)
forge install --mode vendored
# or convert an existing repo to vendored:
forge vendor
```

In GitHub Actions, Thin-Repo hosts can use `templates/.github/workflows/ci-thin.yml`, which calls `agateon/forge/.github/workflows/protocol-gate.yml@v0.6.0-beta.2` with `use_packaged_cli: true` so CI runs the pinned trusted `agateon-forge` CLI directly without executing untrusted PR gate scripts.

### Native Windows Specifics

Forge supports native Windows 10/11 (PowerShell or `cmd.exe`) with **no Bash or WSL required** (`sh templates/install.sh ...` via Git Bash remains optional):

- **Three Dependency Layers (Supported Scope & Prerequisites)**:
  1. **Base dependencies (required)**: Python >= 3.11 and Git for Windows (no WSL, no Developer Mode required).
  2. **Harness dependencies (for autonomous LLM dispatch)**: `codex`, `claude`, `opencode`, or a custom `FORGE_HARNESS_CMD` available on `PATH`.
  3. **Project build/test dependencies (host repo)**: Whatever toolchain and test runner the host repository's `verify_cmd` and CI execute.

1. **PowerShell quick start (`v0.6.0-beta.2` release wheel or source)** — avoids Microsoft Store `WindowsApps` Python stubs automatically:
     ```powershell
     $env:PYTHONIOENCODING = "utf-8"
     # Optional if multiple Python interpreters are installed:
     $env:FORGE_PYTHON = "C:\Python311\python.exe"
     python -m pip install https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl
     # Or from source: python -m pip install git+https://github.com/agateon/forge.git
     forge install --repo-root . --json
     python .agents/scripts/proto.py probe-capabilities --json
     forge status --brief
     ```
   When running inside a repository that already has `.agents/` installed, invoke `python .agents/scripts/proto.py ...` directly.
2. **LF & UTF-8 hygiene**: Both `.gitattributes` and `templates/.gitattributes` enforce `eol=lf` on `*.sh`, `*.py`, `*.yaml`, `*.yml`, `*.jsonl`, `.gitattributes`, and `.gitignore`. All text-mode subprocess calls explicitly pass `encoding="utf-8"`, and digest helpers normalize CRLF/LF before hashing.
3. **Cross-platform execution**: `verify_signals.run_shell_command` uses `%COMSPEC%` / `cmd.exe /d /c` on Windows with `taskkill /T /F /PID` timeout cleanup, skips Microsoft Store `WindowsApps` stubs during Python probing, and falls back from symlinks to file/directory copy when Developer Mode is disabled. `probe-capabilities` selects `.agents/scripts/forge-loop.py` and never emits `sh .agents/scripts/forge-loop.sh` on Windows.
4. **Native Windows CI smoke & E2E check**: Run `python -m pytest -q tests/unit/ -m windows_smoke` locally or enable the `windows-smoke` (`runs-on: windows-latest`) job shown in `templates/.github/workflows/ci.yml` (which installs the `agateon-forge` package and runs the full `forge install` -> Goal lifecycle -> delivery projection E2E test).

## 2. Configure Your Repository

1. **Customize `.agents/PLAYBOOK.md`**: Document your stack's test/lint/build commands, coding conventions, and domain constraints.
2. **Customize `.agents/config.json`** (only where needed): Adjust `project_name`, `default_branch`, `integration_branch` (default `dev/auto-dev`), optional multi-line `integration_branches` (e.g. `["dev/auto-dev", "design/auto-dev"]`; individual clones may bind a local non-tracked workline via `FORGE_INTEGRATION_BRANCH` or `git config --local forge.integrationBranch <branch>`), and optional `project_policy` settings via `python3 .agents/scripts/proto.py configure`. Inspect your Git authority via `python3 .agents/scripts/proto.py inspect-authority --json`. Existing legacy `.agents/lock.json` repos can migrate idempotently to unified `.agents/coordination.json` + `.agents/goals/<goal_id>/` state via `python3 .agents/scripts/proto.py migrate-v05`.
3. **Create the integration branch**:
   ```bash
   git add .agents AGENTS.md CLAUDE.md .gitignore .github
   git commit -m "chore: install Forge autonomous engineering protocol"
   git checkout -b dev/auto-dev
   git push -u origin dev/auto-dev
   ```

## 3. Initialize Your First Real Goal (or Try Stateless `forge guard`)

- **Stateless `forge guard` onboarding (optional zero-branch-switch start)**: Run `forge guard init [--with-ci] [--verify-cmd CMD] [--require-review]`, `forge guard verify` (uses `default_verify_cmd` when `--cmd` is omitted), and `forge guard check` (honors `require_independent_review`, candidate SHA binding, and explicit `UNKNOWN` failure when independence cannot be proven; standalone workflow template at `templates/.github/workflows/forge-guard.yml`). Continuous loop stall protection uses `forge-loop.py --max-stall-rounds N` (default `3`). SQLite, runtime relocation, and mandatory guard-first remain explicitly deferred.
- **Full unified Goal initialization (`.agents/goals/<goal_id>/`)**: Never author fake placeholder tasks during installation. Start a real Goal via `proto.py init-goal` (or ask your AI agent to initialize one from your natural-language request), which creates `.agents/goals/<goal_id>/` (`GOAL.md`, `TASKS.yaml`, `ACCEPTANCE.json`, `PROGRESS.jsonl`, `HANDOFF.md`, `DECISIONS.md`):

```bash
python3 .agents/scripts/proto.py init-goal --from-json goal_spec.json --acceptance-mode task --scaffold-acceptance --check-release-ancestor
python3 .agents/scripts/proto.py check
```

For lightweight non-release-gated maintenance Goals, pass `--acceptance-mode none` (omits release-gated `T999` so `proto.py check` remains green throughout completion and archive).

## 4. CI Integration & Non-GitHub Hosting

### GitHub Actions (Split-Privilege `connector-seal` → `trusted-tx-writeback`)

`--with-ci` / `--with-auto-pr` installs `.github/workflows/ci.yml` and `auto-pr.yml` using a strict `GITHUB_TOKEN`-only split-privilege boundary (no long-lived PATs required in worker jobs): low-privilege `connector-seal` (`contents: read`) validates candidate refs using trusted sibling `proto.py`/`hygiene_check.py` and emits a sealed JSON artifact (`connector_turn.py seal --output-json`), while high-privilege `trusted-tx-writeback` (`contents: write`) runs exclusively on the pinned default-branch trusted controller (`connector_turn.py apply-cas --sealed-payload`) with expected-head CAS and zero candidate code, candidate controller, or candidate `verify_cmd` execution. `ci.yml` calls Forge's Reusable Workflow pinned to an immutable release tag or commit SHA:

> **Host-Level Merge Protection Note**: `auto-pr.yml` intentionally excludes raw `dev/goal/**` push triggers (blocking direct unprojected merges and preventing premature `--delete-branch`); Goal branches deliver strictly via verified `Forge-Delivery-Projection: v1` commits and guarded `cleanup-goal-branch`. Non-Goal branches (`feat/**`, `fix/**`, etc.) remain compatible. CI `protocol-gate` enforce Forge invariants whenever PRs or workflows run, but blocking direct pushes to `main` requires enabling **GitHub Branch Protection / Rulesets** on `main` (requiring `protocol-gate` and `unit-tests` status checks) in your repository's host settings.

```yaml
jobs:
  protocol-gate:
    uses: agateon/forge/.github/workflows/protocol-gate.yml@<FORGE_TAG_OR_SHA>
    with:
      ref: ${{ inputs.candidate_sha || github.sha }}
      run_verify_history: ${{ inputs.candidate_sha != '' || github.event_name == 'pull_request' }}
      allow_pending_review: ${{ inputs.candidate_sha == '' && github.event_name == 'pull_request' && github.base_ref != github.event.repository.default_branch }}
      require_release: ${{ inputs.candidate_sha != '' || (github.event_name == 'pull_request' && github.base_ref == github.event.repository.default_branch) }}
```

Keep your project's own test job (`project-tests`) separate from `protocol-gate` so Auto-PR enforces both protocol integrity and project tests on the exact merged commit SHA. `ci.yml` enforces a single-layer, fail-closed skip policy:
- **No workflow-level `paths-ignore`**: intentionally omitted so `protocol-gate` ALWAYS validates every PR and push—including changes touching `.agents/coordination.json` or `.agents/archive/**`.
- **Job-level `project-tests` skip (`classify-changes`)**: skips `project-tests` ONLY when every changed file in a push matches the explicit coordination/administrative state allowlist (`.agents/coordination.json`, `.agents/lock.json`, `.agents/archive/**`, `.agents/state/**`, `.agents/research/run-handles/**`, and `.agents/goals/*/{TASKS.yaml,PROGRESS.jsonl,HANDOFF.md,DECISIONS.md,evidence/**}`—plus legacy `.agents/current/` during migration). Any change to product/test code or `.agents/scripts/**`, `.agents/config.json`, `.agents/controller-version.json`, `.agents/PROTOCOL.md`, `.agents/PLAYBOOK.md`, `.agents/skills/**`, `.agents/adapters/**`, `GOAL.md`, `ACCEPTANCE.json`, or `RELEASE.json` sets `product_changed=true` and runs `project-tests`.

### Non-GitHub Hosting (Self-Hosted Gitea & Shared Bare Git)

Forge does not require GitHub. Run `python3 .agents/scripts/proto.py inspect-authority --json` to detect the active Git hosting authority (`github`, `gitea`, or `bare_git`):

- **Self-Hosted Gitea**: Configure your Gitea remote as `origin` and use the unified lifecycle commands `proto.py discover-inputs`, `proto.py integrate-gitea` (RELEASE/policy-gated PR, status, review, and merge), and idempotent `proto.py execute-writeback` backed by `forge_lib/hosting.py` (`GiteaClient`).
- **Shared Bare Git Repositories**: Run `proto.py setup-bare-guard` to install the non-force CAS / protocol receive-hook guard on the bare remote and `proto.py integrate-bare` for RELEASE/policy-gated atomic `git update-ref` integration without any hosted web forge.
- **GitLab / Bitbucket / Other Git Hosts**: Use standard Git transport with `Forge-Delivery-Projection: v1` (`proto.py build-delivery-projection` → push projection branch → merge with **merge commit only**, never squash/rebase → `proto.py verify-landed-delivery`). Automated PR API integration is built in for GitHub and Gitea; other Git hosts operate via standard Git + host PR UI.

## 5. Autonomous Execution

- **Capability-Based Driver Selection (Platform-Neutral Core)**:
  - *Shell can spawn Worker subprocesses*: Run `sh .agents/scripts/forge-loop.sh --driver-managed --harness-timeout 600 --once --owner <node-name>` (thin POSIX wrapper exec-ing `forge-loop.py`, unified across native `codex`/`claude`/`opencode`, Gemini CLI or any custom agent via `FORGE_HARNESS_CMD`, or external native automation like DSH; multi-signal liveness monitoring in `forge_lib/liveness_ops.py` supports `FORGE_STALL_TIMEOUT` and `FORGE_REPEAT_STALL_THRESHOLD` with argument-aware repeat detection and recoverable-timeout session preservation). Pre-claim capability preflight exits `2` cleanly before acquiring any lease when a harness is unavailable. The Driver owns `driver-begin` / `driver-settle` with scoped staging (never blind `git add -A`), optional **experimental (disabled by default)** same-role native CLI session continuation (opt-in via `--enable-experimental-session-continuation`, `FORGE_EXPERIMENTAL_SESSION_CONTINUATION=1`, or `.agents/config.json` `session_continuation.enabled: true`; cleared on resume failure and never passed at `T001`/`REVIEW`/`T998`/`T999` evaluation boundaries), process-group `--harness-timeout` classified as non-logic `unknown_timeout`, `T001` baseline validation (`IN_REVIEW` when `ACCEPTANCE.json`/`GOAL.md` changes, single-pass `DONE` only when pre-existing and unchanged), and `T998` closed-loop re-convergence (`plan_updates` always wire remediation tasks into `T998.depends_on` and keep `T998` in `TODO` until re-convergence passes). `probe-capabilities` honestly reports `experimental: true`, `enabled: false` (by default), and `live_binary_verified: false` (and `native_cli_resume: false` for DSH); stub contract tests do not replace live host CLI verification.
  - *Main session orchestrates SubAgents directly (shell cannot spawn SubAgents / no nested SubAgents)*: Use the 2-call compound commands `python3 .agents/scripts/proto.py driver-begin --owner <node-name> --json` (sync -> dispatch -> lock -> commit -> push, returning compact `worker_prompt`, post-lock `Base SHA`, non-prefilled `result_template`, and `session_policy`) -> run/reuse SubAgent -> `python3 .agents/scripts/proto.py driver-settle --json` (atomic protocol rollback on hook/commit failure, scoped staging, `verify-diff`, readable commit, push).
  - *No local shell*: Use Connector Adapter 3D (`connector_turn.py` + `.agents/connector-result.json`).
- **Scheduled Agent Platforms**: Use the thin wake pointer in `.agents/TEMPLATES.md` and the platform adapter in `.agents/adapters/`.
- **Verification, Release Closure, Status, Authority & Metrics**:
  - `forge status --brief` / `forge status --html` / `python3 .agents/scripts/proto.py status [--brief|--html|--json]` (read-only status views exit `0` even on `main` or detached `HEAD` with a non-error branch notice; write/claim/loop commands remain branch-gated)
  - `forge guard init` / `forge guard verify` / `forge guard check` (stateless verification & independent review guard)
  - `python3 .agents/scripts/proto.py run-verify --task-id <ID> [--no-reuse]` (records candidate-bound `verify_cmd` proof under `.agents/goals/<gid>/evidence/verify-<ID>.json`; fails closed by default and only reuses same-candidate receipts when `verify_deterministic: true` is declared with no disqualifiers, preserving original provenance unless `--no-reuse` is passed)
  - `python3 .agents/scripts/proto.py check --require-release [--allow-pending-release-task]` (use `--allow-pending-release-task` for intra-`T999` checks before `T999` itself flips to `DONE`; strict mode remains unchanged)
  - `python3 .agents/scripts/proto.py plan-update --goal-id <GID> --from-json <FILE> [--in-lease --owner <OWNER> --expected-epoch <N>]` (Driver-validated dynamic plan amendment with cycle/duplicate checks and `plan_revision` bump)
  - `python3 .agents/scripts/proto.py activate-goal [--goal-id <GID>] [--authorization-ref <REF>]` (audited unlock for halted legacy hosts / unified activation)
  - `python3 .agents/scripts/proto.py complete-release [--goal-id <GID>] [--merge-sha <SHA>] [--no-fetch]` (protected transition to `completed`/`COMPLETED` after `check --require-release` passes AND actual delivery onto the authoritative `default_branch` is verified, prior to `proto.py archive`)
  - `python3 .agents/scripts/proto.py inspect-authority --json`
  - `python3 .agents/scripts/proto.py check [--stale-receipts] [--json]`
  - `python3 .agents/scripts/hygiene_check.py`
  - `python3 .agents/scripts/proto.py metrics --progress-file .agents/archive/<Goal>/PROGRESS.jsonl --json`
  - Fresh installs initialize unified v0.5 state directly (`.agents/coordination.json` + `.agents/goals/`) and report `forge_protocol_ready` separately from `project_ci_configured` (placeholder `ci.yml` is flagged explicitly).

### Deterministic Verification Signals & Invariant Commands (v0.5.15+)

Host repositories can opt into deterministic warning gates and automatic blast-radius invariant checks in `.agents/config.json` under `protocol` without adding prompt bloat or mandatory agent form fields:

```json
{
  "protocol": {
    "fail_on_warning_patterns": ["(?i)Some chunks are larger than"],
    "high_blast_radius_globs": [
      "**/pyproject.toml",
      "**/package.json",
      "**/vite.config.*",
      ".github/workflows/**"
    ],
    "invariant_cmds": ["npm run build", "pytest -q tests/smoke/"],
    "invariant_timeout_seconds": 300
  }
}
```

- **`fail_on_warning_patterns`** (default `[]`): regex patterns checked against ANSI/CR-stripped `verify_cmd` output; matching lines mark `warning_gate_failed: true` and fail closed (`exit_code: 1`). Warnings matching `verify_warning_patterns` are always captured in `verify-<ID>.json` (`warnings_detected`) and surfaced factually to workers only when non-empty.
- **`high_blast_radius_globs`** (Monorepo-safe `**/` defaults): when touched files match any glob—or during `T998`/`T999`—`proto.py run-verify` automatically executes `invariant_cmds` (enforcing `invariant_timeout_seconds`, recording `exit_code: 124` on timeout and `127` on missing binaries) without altering the main `verify_cmd` `output_sha256`.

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
