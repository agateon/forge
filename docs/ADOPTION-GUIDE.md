# Forge Adoption Guide

This guide explains how to adopt **Forge (AutoDev Protocol)** in any Git repository with clean separation between **installation** and **Goal initialization**.

## 1. Quick Start (Install -> Ready State -> Init Goal)

Run the official installer against your repository using a pinned release tag or commit SHA (replace `<FORGE_TAG>` with the released tag, e.g. `v0.4.4`):

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/<FORGE_TAG>/templates/install.sh | sh -s -- . --ref <FORGE_TAG> --require-sha --with-auto-pr
```

Or from a local Forge checkout:

```bash
sh /path/to/forge/templates/install.sh /path/to/your-repo --with-auto-pr
```

### What `install.sh` Does (and Does Not Do)

- Installs versioned runtime assets from `runtime/manifest.json` into `.agents/` (including `proto.py`, `hygiene_check.py`, `forge-loop.sh`, `connector_turn.py`, `forge_lib/`, `skills/autodev-protocol/SKILL.md`, `PROTOCOL.md`, `RELEASE-ACCEPTANCE.md`, `TEMPLATES.md`, and `adapters/`).
- Generates `.agents/config.json` from the single authoritative `forge_lib/config_policy.py` `DEFAULT_CONFIG`.
- Initializes a **genuine ready state** (`status: "halted"`, empty `TASKS.yaml`, no fake `G1` Goal, no fake `ACCEPTANCE.json`) that passes `python3 .agents/scripts/proto.py check` immediately.
- Non-destructively merges delimited `<!-- FORGE:BEGIN -->`...`<!-- FORGE:END -->` pointers into `AGENTS.md` and `CLAUDE.md`.
- On **upgrade** (e.g. `v0.4.3` -> `v0.4.4`), atomically updates runtime assets with automatic rollback on failure while preserving your active Goal, `.agents/current/*`, `.agents/archive/*`, `.agents/config.json`, `.agents/PLAYBOOK.md`, and `.agents/lock.json`.

## 2. Configure Your Repository

1. **Customize `.agents/PLAYBOOK.md`**: Document your stack's test/lint/build commands, coding conventions, and domain constraints.
2. **Customize `.agents/config.json`** (only where needed): Adjust `project_name`, `default_branch`, `integration_branch` (default `dev/auto-dev`), and optional `project_policy` settings via `python3 .agents/scripts/proto.py configure`.
3. **Create the integration branch**:
   ```bash
   git add .agents AGENTS.md CLAUDE.md .gitignore .github
   git commit -m "chore: install Forge autonomous engineering protocol"
   git checkout -b dev/auto-dev
   git push -u origin dev/auto-dev
   ```

## 3. Initialize Your First Real Goal

Never author fake placeholder tasks during installation. Start a real Goal via `proto.py init-goal` (or ask your AI agent to initialize one from your natural-language request):

```bash
python3 .agents/scripts/proto.py init-goal --from-json goal_spec.json --acceptance-mode task
python3 .agents/scripts/proto.py check
```

For lightweight non-release-gated maintenance Goals, pass `--acceptance-mode none` (omits release-gated `T999` so `proto.py check` remains green throughout completion and archive).

## 4. CI Integration (Recommended)

`--with-ci` / `--with-auto-pr` installs `.github/workflows/ci.yml` calling Forge's Reusable Workflow pinned to an immutable release tag or commit SHA:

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

Keep your project's own test job (`project-tests`) separate from `protocol-gate` so Auto-PR enforces both protocol integrity and project tests on the exact merged commit SHA.

## 5. Autonomous Execution

- **Local / OS Timer Driver (Preferred)**: Run `sh .agents/scripts/forge-loop.sh --once --owner <node-name>` (or set `FORGE_HARNESS_CMD` for your CLI harness: Claude Code, Codex, OpenCode, or Gemini CLI).
- **Scheduled Agent Platforms**: Use the thin wake pointer in `.agents/TEMPLATES.md` and the platform adapter in `.agents/adapters/`.
- **Verification, Status & Metrics**:
  - `python3 .agents/scripts/proto.py run-verify --task-id <ID>` (records candidate-bound `verify_cmd` proof under `.agents/current/evidence/verify-<ID>.json`)
  - `python3 .agents/scripts/proto.py status`
  - `python3 .agents/scripts/proto.py check`
  - `python3 .agents/scripts/hygiene_check.py`
  - `python3 .agents/scripts/proto.py metrics --progress-file .agents/archive/<Goal>/PROGRESS.jsonl --json`
