# Harness Runtime Adapters (Layer 3)

Platform and runtime differences live exclusively in this directory. Every adapter is self-contained (~15–55 lines) so an agent loads **only the single file matching its active runtime** alongside [`.agents/skills/autodev-protocol/SKILL.md`](../skills/autodev-protocol/SKILL.md).

## Orthogonal Runtime Model (`runtime_resolution`)

`python3 .agents/scripts/proto.py project-decide --json` (and `probe-capabilities --json`) resolves four orthogonal dimensions so Agents never conflate environment, trigger, transport, and control authority:

| Dimension | Values | Meaning |
| :--- | :--- | :--- |
| **`control_plane`** | `external_loop` \| `host_driver` \| `connector_ci` \| `interactive_fallback` | Who owns the scheduling/lock/settle loop (`forge-loop.sh --driver-managed`, host `driver-begin`/`driver-settle`, Connector CI, or restricted fallback with explicit `degradation_reasons`) |
| **`trigger`** | `event_driven` \| `program_scheduled` \| `agent_scheduled` \| `on_demand` | What wakes a round (CI webhook, local cron/systemd, platform timer, or user session) |
| **`transport`** | `native_git` \| `connector_3d` | How Git CAS commits and pushes land |
| **`adapter`** | `local-cli` \| `dsh` \| `gemini-task-sandbox` \| `connector-3d` | Which single platform-constraint file below is loaded |

## Built-in Adapters

| Adapter ID | File | Runtime / Transport | When to Load |
| :--- | :--- | :--- | :--- |
| `gemini-task-sandbox` | [`gemini-task-sandbox.md`](gemini-task-sandbox.md) | Cloud single-command sandbox (Adapter 3A, Native Git) | Gemini Task / approval-gated cloud shell sandboxes |
| `dsh` | [`dsh.md`](dsh.md) | DSH local sandbox (Adapter 3B, Native Git) | DSH local automation or interactive sessions |
| `local-cli` | [`local-cli.md`](local-cli.md) | Local CLI / Offline LLM harness (Adapter 3C, Native Git) | OpenCode, Claude Code, Codex, local shell, or air-gapped local LLM runners |
| `connector-3d` | [`connector-3d.md`](connector-3d.md) | GitHub Connector (Adapter 3D, `connector_3d` transport) | Connector-only agents with trusted transaction CI (`propose`/`apply-cas`/`reconcile`) |

## Unified Driver Contract Across All Adapters

Regardless of which Layer 3 adapter or Git authority (`proto.py inspect-authority --json`: GitHub, Gitea/self-hosted, or bare Git) is active, all Forge control planes share the single unified `proto.py project-decide` / `proto.py driver-begin` / `proto.py driver-settle` / `proto.py dispatch` + `proto.py deliver-result` + `proto.py discover-inputs` + `proto.py execute-writeback` contract. Every `proto.py dispatch --json` output carries one canonical structured `execution_contract` (`contract_version`, `action`, `role`, `task_id`, `goal_id`, `fencing_token`, `branch`, `authority_files`, `write_scope`, `verify_cmd`, `git_protocol`, `delivery_contract`, `required_gates`), which `forge-loop.sh` forwards via `FORGE_EXECUTION_CONTRACT` / `FORGE_LOCK_MODE` / `FORGE_DRIVER_MANAGED` so adapters never re-specify protocol rules.

## Two-Stage Boundary & Adding New Adapters

- **Pre-Clone vs. In-Repo**: Cloud cron sandboxes wake up in an empty workspace before the repository is cloned. Any command/precheck constraint required *before* `git clone` must be stated concisely in the adapter's **Pre-Clone** section (and echoed in 2–3 lines inside [Template B](../TEMPLATES.md)); all post-clone rules live strictly **In-Repo**.
- **Adding a new runtime**: Create `.agents/adapters/<platform-id>.md` using the 4-element contract (`命令与工具`、`工作区`、`凭证与只读查询`、`平台特有禁令与能力边界`), add one row to the table above, and register the filename in `runtime/manifest.json`. Never hardcode platform rules into `PROTOCOL.md`, `SKILL.md`, `proto.py`, or `.agents/config.json`.
