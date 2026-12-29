# Agateon Forge

**目标驱动的自主研发协议与工程工具** · [English](README.md) · [更新日志](CHANGELOG.md)

**Agateon Forge**（简称 **Forge**）是一套**项目无关、托管中立**的自主软件工程协议与确定性工具集。它将概率性的 AI 编码 Agent 约束在可验证的目标契约、确定性状态机、租约互斥与自动化门禁之内，支持 GitHub、自托管 Gitea 与共享 bare Git 仓库（含完全离线气隙环境），实现跨会话、异构节点协作与低人类注意力消耗的自主研发。

## 意图即入口（自然语言极简指令）

所有自发现、配置校验、切分支、查锁、触发能力探测、托管权威检测、调研证据管理与门禁细节都已自包含在已安装的 `.agents/skills/autodev-protocol/SKILL.md` 与 `.agents/scripts/proto.py` 中，你只需用自然语言表达意图：

| 用户意图 | 直接对 Agent 说 |
| :--- | :--- |
| **新项目接入** | `用 https://github.com/agateon/forge（稳定版 v0.5.24）接入本项目并验证可用性` |
| **启用与配置** | `按 Forge 为 <owner/repo> 配置持续维护并探测实际触发能力` |
| **调整策略 / 目标** | `调整 Forge 运行策略（如切换模式或补充需求 X），保留既有验收义务` |
| **看真实进度** | `按 Forge 看下当前进度` |
| **开启自动开发** | `按 Forge 开启自动开发` |
| **手动推一轮** | `按 Forge 推进一轮` |
| **暂停 / 恢复 / 停止撤权** | `暂停 Forge` / `恢复 Forge` / `停止并撤销 Forge 授权` |
| **升级 Forge** | `将 Forge 升级到 <版本标签> 并保留当前 Goal 与宿主配置` |
| **归档并开新 Goal** | `按 Forge 归档上期并立项新目标：<你的新目标>` |

## 完整使用工作流程

1. **接入与配置（每项目一次）**：通过 `agateon-forge` CLI（`pipx` / `uvx` / Release wheel）或在线运行 `install.sh --with-ci` 安装，或在离线气隙环境通过 `--offline --source-dir <本地包> --require-sha --expected-sha <sha40> --expected-manifest-sha256 <sha256>` 安装（也可直接让 Agent 接入）。全新安装默认进入干净的 `halted` + 空任务就绪态（不预写伪造的 `G1` Goal），由单一真源 `config_policy.DEFAULT_CONFIG` 生成 `.agents/config.json`，并以非破坏式 `<!-- FORGE:BEGIN -->` ... `<!-- FORGE:END -->` 区块合并 `AGENTS.md`/`CLAUDE.md` 指针（**不覆盖**项目原有规则）。随后运行 `python3 .agents/scripts/proto.py configure`、`python3 .agents/scripts/proto.py probe-capabilities --json` 与 `python3 .agents/scripts/proto.py inspect-authority --json` 生成可验证回执，补齐 `.agents/PLAYBOOK.md` 与 CI（`project-tests`），切出集成分支（默认 `dev/auto-dev`）并通过基线检查。
2. **立项与规划（每 Goal 一次）**：通过 `proto.py init-goal --from-json <spec.json>` 在统一目录 `.agents/goals/<goal_id>/` 下生成 `GOAL.md`、`TASKS.yaml`、`ACCEPTANCE.json`、`PROGRESS.jsonl`、`HANDOFF.md` 与 `DECISIONS.md`，写清编号验收条款（`<GID>-C1..Cn`）与 `Authority Refs`（默认自动带入 `T001` 立项独立审查、`T998` 收敛审计与 `T999` 真实环境验收；指定 `--acceptance-mode none` 时自动省略 `T999` 并通过全部不变量检查）。
3. **确定性优先切片迭代（循环推进）**：程序可执行动作（`AUTO`：预检、归档、幂等回写、认领前脏锁恢复）由 `proto.py run-auto` 直接完成，不唤醒 LLM；需要智能判断的切片（`AGENT`）基于统一结构化 `execution_contract`（`per_slice_remote_cas`）在集成分支上推进——支持 **Driver–Worker 控制反转模式**（`forge-loop.sh --driver-managed` + `proto.py dispatch --driver-managed` + `proto.py deliver-result`，统一覆盖原生 `codex`/`claude`/`opencode` 与自定义 Harness，Connector 节点采用 `.agents/connector-result.json` 结构化交付）或直接执行 `next → lock → 实施/独立评审 → 本地门禁 → unlock & push`；业务代码、测试、CI 或受保护文档强制经由全新上下文独立评审后方可置 `DONE`。
4. **收敛审计与发布合流（`T998` → `T999`）**：全部功能任务 `DONE` 后，`T998` 做目标缺口与文档卫生审计（有缺口自动追加回补任务）；`T999` 在真实目标环境逐条核验 `ACCEPTANCE.json` 并落盘 `RELEASE.json`，通过后走 `releasing` → 仅依赖 `GITHUB_TOKEN` 的严格权限拆分 CI（低权限 `connector-seal` → 高权限 `trusted-tx-writeback`）/ Auto-PR 合入 `main`（或统一生命周期命令 `proto.py integrate-gitea` / `proto.py integrate-bare` 原子 `update-ref` 合流）→ 主干验绿 → 置 `completed` 优雅停机。
5. **归档开新期（滚动演进）**：新目标启动前先把 `main` 合回集成分支，运行 `proto.py archive --goal-id <goal_id>` 将 `.agents/goals/<goal_id>/` 整盒只读归档至 `.agents/archive/<goal_id>/`，再 `init-goal` 开启下一期，保持宿主仓库长期整洁。

## 手动安装、CLI 分发与存量升级

### 方式 A：`agateon-forge` CLI（`pipx` / `uvx` / GitHub Release Wheel）

可直接从 GitHub Release 下载零第三方依赖的 wheel 包（`agateon_forge-<version>-py3-none-any.whl`，配合 `SHA256SUMS.txt` 校验）或通过 `pipx` / `uvx` 安装运行：

```bash
# 从固定版本 GitHub Release wheel（或本地 wheel）安装
pipx install https://github.com/agateon/forge/releases/download/v0.5.24/agateon_forge-0.5.24-py3-none-any.whl
# 或通过 uvx 免安装直接运行
uvx --from https://github.com/agateon/forge/releases/download/v0.5.24/agateon_forge-0.5.24-py3-none-any.whl forge status --brief
```

### 方式 B：仓库内脚本安装（`install.sh`，支持在线与气隙离线包）

推荐使用最新稳定版本标签（如 `v0.5.24`）配合 `--ref` / `FORGE_REF` 与 `--require-sha` / `--expected-sha <sha40>` 锁定安装；对已接入的存量项目重复执行同一命令即可安全升级协议与脚本（分阶段原子替换，部分失败时自动回滚），并幂等更新 `AGENTS.md`/`CLAUDE.md` 中的 Forge 指针区块，**不会覆盖**项目私有的 `config.json`、`PLAYBOOK.md`、既有 `AGENTS.md`/`CLAUDE.md` 自定义内容或活动 Goal 状态（`.agents/goals/`、`.agents/coordination.json`，以及存量升级迁移期的旧版 `.agents/current/`）：

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/v0.5.24/templates/install.sh | FORGE_REF=v0.5.24 bash -s -- . --ref v0.5.24 --require-sha --with-ci
```

**气隙 / 离线包安装**（从 GitHub Releases 获取 `agateon-forge-<version>-offline.tar.gz` 与 `SHA256SUMS.txt`；禁用任何公网回退，强制校验本地 `bundle-meta.json`、`--expected-sha` 与带外 `--expected-manifest-sha256`）：

```bash
sh /path/to/forge-bundle/templates/install.sh . --offline --source-dir /path/to/forge-bundle --require-sha --expected-sha <sha40> --expected-manifest-sha256 <sha256> --with-ci
```

*(如需同时安装自动 PR 合流模板，追加 `--with-auto-pr`；在线安装默认使用 `main` 时可省略 `--ref` 与 `FORGE_REF`。)*

### 原生 Windows 支持

Forge 支持在 Windows 10/11（PowerShell 或 `cmd.exe`）上原生运行，**无需 Bash 或 WSL**（通过 Git Bash 运行 `install.sh` 仅作为可选项）：

- **三层依赖划分**：
  1. **基础依赖（必需）**：Python >= 3.11 与 Git for Windows。
  2. **Harness 依赖（仅自主派发 LLM 切片时）**：`PATH` 中可用的 `codex`、`claude`、`opencode` 或自定义 `FORGE_HARNESS_CMD`。
  3. **项目构建/测试依赖（宿主仓库）**：宿主项目 `verify_cmd` 与 CI 所需的工具链及测试框架。
- **Python 解释器（`FORGE_PYTHON`）**：Forge 会自动跳过 Microsoft Store 的 `WindowsApps` 占位符可执行文件。如本机存在多个 Python，可设置 `$env:FORGE_PYTHON = "C:\Python311\python.exe"`（PowerShell）或 `set FORGE_PYTHON=C:\Python311\python.exe`（`cmd.exe`）。
- **原生接入（`forge install` —— 未发布的 `main` 源码）**：已发布的 `v0.5.24` wheel 早于 `forge install` 功能，**不包含** `forge install`。使用已发布 `v0.5.24` 时请通过 WSL / Git Bash 运行固定在 `v0.5.24` 的 `install.sh`（或从源码检出运行脚本）。原生 Windows 纯 Python 接入请从当前未发布的 `main` 源码安装：
  ```powershell
  $env:PYTHONIOENCODING = "utf-8"
  python -m pip install git+https://github.com/agateon/forge.git
  # 或本地检出：python -m pip install .
  forge install --json           # 完整非破坏式宿主接入（AGENTS.md、CLAUDE.md、.agents/PLAYBOOK.md、.agents/config.json、运行时资产与 controller-version.json）
  # 或仅安装运行时：
  forge init runtime --json      # 仅安装运行时资产；显式报告 missing_host_entrypoints 与 next_steps
  python .agents/scripts/proto.py probe-capabilities --json
  forge status --brief
  ```
  待下一正式版本获授权发布后，即可改用 `releases/download/v<next>/...` wheel 安装。
- **UTF-8 与 LF 规范**：`.gitattributes` 对源码与协议文件强制 `eol=lf`，运行时摘要与子进程辅助函数统一执行 CRLF/LF 归一化与 `encoding="utf-8"`；在 PowerShell/CI 中建议设置 `$env:PYTHONIOENCODING = "utf-8"`。
- **无需开发者模式**：在无符号链接权限的 Windows 环境下，自动回退为安全的文件/目录复制。
- **冒烟验证**：运行 `python -m pytest -q tests/unit/ -m windows_smoke`（GitHub Actions CI 会在原生 `windows-latest` 上同步执行真实的 `forge install` 与端到端 Goal 生命周期测试）。

### 快速上手：`forge guard` 与 `forge status`

- **无状态 `forge guard`（零配置、无需切分支）**：使用 `forge guard init [--with-ci] [--verify-cmd CMD] [--require-review]`、`forge guard verify`（支持自动读取配置中的 `default_verify_cmd`）与 `forge guard check`（强制执行配置中的 `require_independent_review`、候选 SHA 绑定及独立性无法证明时的显式 `UNKNOWN` 拒绝）。SQLite、运行时目录迁移与强制 guard-first 仍明确延后。
- **只读状态视图（`--brief` / `--html` / `--json`）**：在任意分支（包括 `main` 或 detached `HEAD`）运行 `forge status --brief` 或 `forge status --html`（或 `python3 .agents/scripts/proto.py status --brief`）均返回退出码 `0` 并附带非错误分支提示，而写入、认领与自动循环操作仍严格锁定在已配置的 `integration_branch` 上。

**首次接入 3 步检查清单**：
1. 运行 `python3 .agents/scripts/proto.py configure --mode single_goal --json`（或 `--mode continuous --github-repo <owner/repo> --enable-github --json`）、`python3 .agents/scripts/proto.py probe-capabilities --json` 与 `python3 .agents/scripts/proto.py inspect-authority --json` 校验配置默认值、诚实探测触发能力并识别 Git 托管权威，随后补齐 `.agents/PLAYBOOK.md`（技术栈与本地构建/测试命令）。
2. 在 `.github/workflows/ci.yml`（或通过 `proto.py setup-bare-guard` / Gitea CI 钩子）的 `project-tests` 中填入项目真实构建与测试命令（避免仅靠协议门禁放行合流）。
3. 切出集成分支（如 `git checkout -b dev/auto-dev`），运行 `python3 .agents/scripts/proto.py check` 与 `python3 .agents/scripts/hygiene_check.py`；若存量项目有特定目录需免检，按脚本提示配置 `.agents/config.json` 的 `hygiene.ignore_globs` 或 `standard_entrypoints`。

完整接入规范、`agateon-forge` 打包分发、离线包部署、非 GitHub 托管、可复用协议门禁工作流与多端混用细则见：[docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)。

## 自主运行驱动（按优先级）与 Git 传输方式

1. **连续自驱模式与 Driver–Worker 控制反转（外部循环，本地/离线无人值守首选）**：
   运行 `.agents/scripts/forge-loop.sh --driver-managed --harness-timeout 600 --harness codex`（统一支持原生 `codex`、`claude`、`opencode`、`dsh` 或自定义 `FORGE_HARNESS_CMD`，包括本地离线 LLM）。先直接执行确定性 `AUTO` 动作（不唤醒模型），由 Driver 独占抢锁（`proto.py lock`），通过 `proto.py dispatch --driver-managed` 注入统一 `FORGE_*` 交付环境变量，仅在 `AGENT` 切片时拉起**全新独立 Worker** 并限制其仅编辑产品/测试文件、输出结构化交付 JSON（`FORGE_RESULT_FILE`），再由 Driver 统一调用 `proto.py deliver-result` 校验防篡改与纪元后结算权威状态（释放锁时自动恢复被篡改的权威文件）；超时挂起归类为非逻辑故障 `UNKNOWN_TIMEOUT` 并执行有限边界恢复（不递增逻辑 `fail_count`）。
2. **主控派发模式（SubAgent / 子进程串行编排，交互式 Harness 首选）**：
   主会话保持极轻上下文，不读大段业务代码，只循环调用 `python3 .agents/scripts/proto.py dispatch --owner <SLOT_ID> --json` 获取确定性切片指令、统一 `execution_contract` 与 `worker_owner`。按 `execution_contract.session_policy` 路由会话：常规 `IMPLEMENT`/`REWORK` 可复用同角色活跃会话；`T001`/`REVIEW`/`T998`/`T999` 评审/审计/验收必须派发新鲜独立的 SubAgent（无原生 SubAgent 时执行返回的 `child_process_cmd` 委派子进程）。既防主会话上下文膨胀，又确保实施者与独立评审者隔离。
3. **定时无人值守模式（定时器驱动）**：
   优先采用本机 `crontab` / `systemd` timer / GitHub Actions `schedule:`（无工作时零模型成本），或云端 Agent 定时唤醒（如实披露平台唤醒成本，见 [`.agents/TEMPLATES.md`](.agents/TEMPLATES.md) 模板 B）。
4. **单会话交互接续模式（兜底）**：
   仅在无已验证后台触发能力时使用；遇代码 `IN_REVIEW` 必须交接给新会话/其他节点，严禁自审。

Native Git（支持 GitHub、自托管 Gitea 或共享 bare Git）与 [Connector 适配](.agents/adapters/connector-3d.md)（`.agents/connector-result.json` 结构化交付 + 低权限 `connector-seal` → 高权限 `trusted-tx-writeback` 仅使用 `GITHUB_TOKEN` 的拆分式 CI/Auto-PR 工作流，写回作业零候选代码执行）是独立于运行驱动的传输方式，共用同一工程协议。仅 Connector 的节点通过真实 CI 候选及非强制 CAS 参与协作，须先完成项目接入与能力验证。

## 核心能力

- **托管中立与 Bare Git / Gitea 统一生命周期集成**：`forge_lib/hosting.py` 与 `proto.py`（`inspect-authority` / `setup-bare-guard` / `integrate-bare` / `integrate-gitea` / `discover-inputs` / `execute-writeback`）将 GitHub、自托管 Gitea 与共享 bare Git 直接纳入统一 Forge 生命周期；`install.sh --offline --source-dir <bundle> --expected-sha <sha40> --expected-manifest-sha256 <sha256>` 支持零公网回退离线安装/升级与自动回滚。
- **统一原生 Harness 与 Connector 的 Driver–Worker 契约**：`forge-loop.sh --driver-managed`、`proto.py dispatch --driver-managed`、`proto.py deliver-result` 与 Connector `.agents/connector-result.json` 在 `codex`/`claude`/`opencode`、自定义 Harness 与 Connector 间统一实施防篡改交付边界；`--harness-timeout` 将挂起归类为非逻辑 `UNKNOWN_TIMEOUT` 并安全释放锁。
- **严格拆分权限的可信事务边界（`connector-seal` → `trusted-tx-writeback`）**：`connector_turn.py`（`seal --output-json` / `apply-cas --sealed-payload` / `propose` / `reconcile`）与拆分式 `ci.yml` / `auto-pr.yml` 将低权限只读候选校验（使用可信同级 `proto.py`/`hygiene_check.py`）与高权限 `GITHUB_TOKEN` 写回隔离，写回作业仅在固定主干可信控制器上运行，零候选代码、零候选控制器与零候选 `verify_cmd` 执行。
- **自然语言启动与统一配置入口**：自包含的 `.agents/skills/autodev-protocol/SKILL.md`、安装与立项分离（`halted` 空任务就绪态）、单一真源 `config_policy.DEFAULT_CONFIG`、统一 `AGENTS.md`/`CLAUDE.md` 指针合并、可验证的 `proto.py configure` 与诚实 4 级 `proto.py probe-capabilities`。
- **开工前核实事实与证据校验**：开工前核实需要的事实，不把未经证实的信息当作事实；支持基于变更触发的失效判定（`proto.py record-research` / `check-research-freshness` 与诚实 `DEGRADED_OFFLINE` 降级）及严格的证据与授权分离校验（`proto.py validate-external-source`）。
- **Goal 驱动契约与统一 `execution_contract`**：通过 `.agents/goals/<goal_id>/GOAL.md` 声明编号验收条款，复用项目原生测试体系与语言无关契约标记绑定真实证据，并在 `dispatch`、`forge-loop.sh`、`SKILL.md`、`TEMPLATES.md` 与各 Adapter 间共享单一结构化 `execution_contract`。
- **确定性状态机与可观测成本指标（`proto.py`）**：零第三方依赖的 Python 3.11+ CLI（`status` / `next` / `dispatch` / `deliver-result` / `inspect-authority` / `setup-bare-guard` / `integrate-bare` / `integrate-gitea` / `discover-inputs` / `execute-writeback` / `project-decide` / `run-auto` / `run-verify` / `metrics` / `configure` / `probe-capabilities` / `lock` / `unlock` / `check` / `verify-diff` / `verify-history` / `archive` / `init-goal`），强制校验硬不变量，并输出可观测的 `engineering_cost` 指标（不编造节省百分比）。
- **仓库卫生与契约门禁（`hygiene_check.py`）**：全仓 Markdown 断链扫描、配置化陈旧词检测、孤儿文档、`.tmp/` 误提交阻断、大体积证据提醒与语言无关契约覆盖率校验。
- **跨会话记忆与恢复**：追加式 `DECISIONS.md`（建议保持精简软上限以利阅读）、覆写式交接快照 `HANDOFF.md`、审计账本 `PROGRESS.jsonl` 与历史归档 `archive/`。

## 工程方法研究

[研究与设计文档索引](docs/research/README.md) · [统一 v0.5 产品架构基线](docs/research/v0.5-unified-product-architecture.md) · [Forge 下一代软件工程方法与架构提案](docs/research/next-generation-engineering-method.md)

## 仓库结构

| 路径 | 用途 |
| :--- | :--- |
| `.agents/PROTOCOL.md` | 完整自主研发协议规范（AutoDev Protocol） |
| `.agents/adapters/connector-3d.md` | Connector 执行适配规范（3D）与托管 MCP 能力边界 |
| `.agents/RELEASE-ACCEPTANCE.md` | 发布验收基线与证据记录规范 |
| `.agents/scripts/` | `proto.py`、`hygiene_check.py`、`connector_turn.py`、`init.sh`、`forge-loop.sh`、`forge_lib/` |
| `src/agateon_forge/` | 打包分发的 `agateon-forge` Python CLI（`forge` 命令入口） |
| `.github/workflows/protocol-gate.yml` | 可复用 GitHub Actions 协议门禁工作流（`workflow_call`） |
| `.agents/skills/autodev-protocol/` | AAIF 规范的自包含 `SKILL.md` 渐进披露入口 |
| `templates/` | 空白 `.agents/` 模板、`AGENTS.md`、`CLAUDE.md`、CI/Auto-PR 工作流与 `install.sh` |
| `docs/` | 外部项目接入指南与工程方法研究 |
| [`examples/guard-demo/`](examples/guard-demo/README.md) | 零网络可运行的 `forge guard` 反例演示脚本 |
| `VERSION` 与 `CHANGELOG.md` | 语义化版本号与 [Keep a Changelog](CHANGELOG.md) 变更记录 |
| `scripts/bump_version.py` | 零依赖版本 bump、校验与 Release Notes 提取脚本 |
| `scripts/build_release_artifacts.py` | 零依赖 wheel 冒烟校验与离线气隙包构建脚本 |
| `tests/unit/` | 协议状态机、Connector、托管中立、离线恢复与版本管理回归测试 |

## 零网络 `forge guard` 演示

无需 API Key、无需联网，直接体验无状态 `forge guard`（拒绝同会话自审、拒绝过期回执、通过独立评审）：

```bash
python3 examples/guard-demo/run_demo.py
```

说明：未经过真实宿主 CLI 全量验证的原生 CLI `session_continuation` 在 `forge_lib/config_policy.py` 与 `forge-loop.py` 中已标记为 `experimental: true` 并默认禁用，仅在显式开启（`--enable-experimental-session-continuation` 或 `session_continuation.enabled: true`）后启用。

## 许可证

[MIT](LICENSE)
