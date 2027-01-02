# Agateon Forge

**目标驱动的自主研发协议与工程工具** · [English](README.md) · [接入指南](docs/ADOPTION-GUIDE.md) · [更新日志](CHANGELOG.md)

**Agateon Forge**（简称 **Forge**）是一套**项目无关、托管中立**的自主软件工程协议与确定性工具集。它将 AI 编码 Agent 约束在可验证的目标契约、确定性状态机、租约互斥与自动化门禁之内，支持 GitHub、自托管 Gitea 与共享 bare Git 仓库（含完全离线气隙环境）。

## 按场景选择你的上手路径

| 你想做什么 | 推荐路径 | 预计耗时 |
| :--- | :--- | :--- |
| **先零成本体验，不改现有分支与工作流** | [路径 A：2 分钟体验 `forge guard`](#路径-a2-分钟体验-forge-guard无需切分支)（或运行零网络演示） | ~2 分钟 |
| **在项目中完整接入 Forge** | [路径 B：完整接入项目仓库](#路径-b完整接入项目仓库)（自然语言让 Agent 接入 / 纯 Python `forge install` / `install.sh --with-ci`） | ~5 分钟 |
| **离线气隙环境，或 Gitea / GitLab / 共享 bare Git** | [离线包与非 GitHub 托管指南](docs/ADOPTION-GUIDE.md#4-ci-integration--non-github-hosting) | ~10 分钟 |
| **升级存量（`v0.5.x` / `v0.4.x`）Forge 仓库** | [存量项目升级指南](docs/ADOPTION-GUIDE.md#upgrading-an-existing-or-legacy-v04x-repository)（`forge upgrade --to-thin`、`forge upgrade --to <version>` 或 `migrate-v05`） | ~3 分钟 |
| **新 AI Agent 冷启动接手 Forge 仓库** | 阅读 `AGENTS.md` / `CLAUDE.md` → 运行 `forge project-decide --json`（vendored 仓库运行 `python3 .agents/scripts/proto.py project-decide --json`）→ 按 `forge skill` 执行 | ~1 分钟 |

## 快速开始

### 路径 A：2 分钟体验 `forge guard`（无需切分支）

在任意分支直接体验 Forge 的候选绑定验证回执与独立评审门禁，无需切分支，也无需立项完整 Goal：

```bash
# 从固定版本 v0.6.0-beta.2 GitHub Release wheel 安装零依赖 CLI（配合 SHA256SUMS.txt 校验）
pipx install https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl
# 或通过 uvx 免安装直接运行：
uvx --from https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl forge status --brief

# 在任意仓库初始化、验证并检查
forge guard init --verify-cmd "<你的测试命令>" --require-review
forge guard verify
forge guard check
```

也可以直接运行零网络反例演示（无需 API Key、无需联网）：

```bash
python3 examples/guard-demo/run_demo.py
```

### 路径 B：完整接入项目仓库

全新安装默认进入干净的 `halted` 就绪态（`.agents/coordination.json` + `.agents/goals/`，不预写伪造的 `G1` Goal），从单一真源生成 `.agents/config.json`，并以非破坏式 `<!-- FORGE:BEGIN -->` ... `<!-- FORGE:END -->` 区块合并 `AGENTS.md`/`CLAUDE.md`。

**方式 1 —— 直接让 AI Agent 接入（最省心）**

在你的 AI 编程工具中打开目标仓库，直接发一句话：

```text
用 https://github.com/agateon/forge（稳定版 v0.6.0-beta.2）接入本项目并验证可用性
```

**方式 2 —— 跨平台 CLI 安装（`forge install`，macOS / Linux / Windows 通用，无需 Bash/WSL）**

正式发布的 wheel 原生包含纯 Python `forge install`（默认采用 Thin-Repo `--mode thin`；如需将脚本嵌入仓库可传 `--mode vendored`）：

```bash
pipx install https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl
# 或从源码安装：python3 -m pip install git+https://github.com/agateon/forge.git

forge install --json           # 非破坏式 Thin-Repo 宿主接入（AGENTS.md、CLAUDE.md、.agents/PLAYBOOK.md、.agents/config.json；传 --mode vendored 可嵌入脚本）
# 或仅安装运行时（会显式提示 missing_host_entrypoints 与 next_steps）：
forge init runtime --json
```

**方式 3 —— 仓库脚本安装 + GitHub CI 模板（`install.sh`，支持在线与气隙离线包）**

如果希望一步装好 `.github/workflows/ci.yml`（`--with-ci`）或 `auto-pr.yml`（`--with-auto-pr`），使用 `install.sh`。在已接入的存量仓库重复执行同一命令即可安全升级运行时资产（失败自动回滚），**不会覆盖** `config.json`、`PLAYBOOK.md`、既有 `AGENTS.md`/`CLAUDE.md` 自定义内容、`.agents/goals/`、`.agents/coordination.json` 以及存量升级迁移期的旧版 `.agents/current/`：

```bash
# 在线安装（锁定版本标签）
curl -fsSL https://raw.githubusercontent.com/agateon/forge/v0.6.0-beta.2/templates/install.sh | FORGE_REF=v0.6.0-beta.2 bash -s -- . --ref v0.6.0-beta.2 --require-sha --with-ci

# 气隙 / 离线包安装（从 GitHub Releases 下载 agateon-forge-<version>-offline.tar.gz 与 SHA256SUMS.txt）
sh /path/to/forge-bundle/templates/install.sh . --offline --source-dir /path/to/forge-bundle --require-sha --expected-sha <sha40> --expected-manifest-sha256 <sha256> --with-ci
```

### 安装后的首次运行 4 步清单

1. **一次性配置与探测**：运行 `python3 .agents/scripts/proto.py configure --mode single_goal --json`（或 `--mode continuous --github-repo <owner/repo> --enable-github --json`）、`python3 .agents/scripts/proto.py probe-capabilities --json` 与 `python3 .agents/scripts/proto.py inspect-authority --json`，随后补齐 `.agents/PLAYBOOK.md`（技术栈、构建/测试命令与项目硬不变量）。
2. **接入真实 CI 测试**：把 `.github/workflows/ci.yml` 中的 `project-tests` 占位符替换为你的真实测试命令（非 GitHub 仓库可配置 `proto.py setup-bare-guard` 或 Gitea CI 钩子）。
3. **提交并切出集成分支**：提交安装生成的文件，创建集成分支（`git checkout -b dev/auto-dev && git push -u origin dev/auto-dev`），运行 `python3 .agents/scripts/proto.py check`、`python3 .agents/scripts/hygiene_check.py` 与只读状态视图（`forge status --brief` 或 `forge status --html`——在 `main` 等任意分支均可安全运行）。
4. **启动第一个 Goal**：直接告诉 AI Agent 你要完成的目标（或运行 `python3 .agents/scripts/proto.py init-goal --from-json <spec.json>`），再由 Agent 或 `.agents/scripts/forge-loop.py --driver-managed` 推进切片。

完整接入规范、`agateon-forge` 打包分发、离线包部署、非 GitHub 托管、可复用协议门禁与多端混用细则见：[docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)。

### Thin-Repo 程序/数据分离与无摩擦升级（v0.6+）

从 v0.6 起，`forge install` 默认采用 **Thin-Repo** 模式（`--mode thin`）：Forge 程序逻辑由本地或 CI 安装的 `agateon-forge` 统一 CLI 提供（`forge proto` / `forge hygiene` / `forge loop` / `forge connector` / `forge skill` / `forge protocol`），业务仓库中只保留项目数据（`.agents/config.json`、`.agents/coordination.json`、`.agents/PLAYBOOK.md`、`.agents/goals/`、`.agents/archive/`），不向仓库拷贝运行时脚本。

- **本机全局 Skill 注册**：运行一次 `forge setup-host` 将协议 Skill 注册到 `~/.claude/skills/` 与 `~/.codex/skills/`。
- **Thin-Repo 升级**：运行 `forge upgrade --to <version>`（版本见 `VERSION` / GitHub Releases），仅更新 `.agents/config.json` 的 `forge_version` 与 CI 工作流 tag（`.agents/archive/` 历史归档严格免触碰）。
- **旧版 Vendored 仓库无损迁移**：先确保无活跃 Goal（完成并归档后再迁移），运行 `forge upgrade --to-thin --dry-run` 预览，再运行 `forge upgrade --to-thin`，仅清理 `manifest.json` 归属核验通过的托管脚本，同步更新 `AGENTS.md`/`CLAUDE.md` 入口指针与 `.agents/.gitattributes`，完整保留所有 Goal、归档、配置与 Playbook。
- **气隙/纯裸沙箱兜底**：如需仓库内自带脚本，可使用 `forge install --mode vendored` 或 `forge vendor`。
- **诊断与 Thin CI**：运行 `forge doctor` 检查安装模式、CLI 版本兼容性与漂移；CI 可直接采用 `templates/.github/workflows/ci-thin.yml`。

## 日常自然语言指令

安装完成后，自发现、切分支、查锁、能力探测与门禁校验均已自包含在 `.agents/skills/autodev-protocol/SKILL.md` 与 `.agents/scripts/proto.py` 中，直接按意图对 Agent 说话即可：

| 用户意图 | 直接对 Agent 说 |
| :--- | :--- |
| **新项目接入** | `用 https://github.com/agateon/forge（稳定版 v0.6.0-beta.2）接入本项目并验证可用性` |
| **启用与配置** | `按 Forge 为 <owner/repo> 配置持续维护并探测实际触发能力` |
| **调整策略 / 目标** | `调整 Forge 运行策略（如切换模式或补充需求 X），保留既有验收义务` |
| **看真实进度** | `按 Forge 看下当前进度` |
| **开启自动开发** | `按 Forge 开启自动开发` |
| **手动推一轮** | `按 Forge 推进一轮` |
| **暂停 / 恢复 / 停止撤权** | `暂停 Forge` / `恢复 Forge` / `停止并撤销 Forge 授权` |
| **升级 Forge** | `将 Forge 升级到 <版本标签> 并保留当前 Goal 与宿主配置` |
| **归档并开新 Goal** | `按 Forge 归档上期并立项新目标：<你的新目标>` |

## 完整生命周期

1. **接入与配置（每项目一次）**：通过 `forge install` 或 `install.sh` 安装，探测触发能力与托管权威，接入 `project-tests`，切到 `integration_branch`（默认 `dev/auto-dev`）。
2. **立项与规划（每 Goal 一次）**：通过 `proto.py init-goal --from-json <spec.json>` 在 `.agents/goals/<goal_id>/` 下生成 `GOAL.md`、`TASKS.yaml`、`ACCEPTANCE.json`、`PROGRESS.jsonl`、`HANDOFF.md` 与 `DECISIONS.md`（默认自动带入 `T001` 立项评审、`T998` 收敛审计与 `T999` 真实环境验收；轻量维护目标可传 `--acceptance-mode none` 省略 `T999`）。
3. **确定性优先切片循环**：程序可执行动作（`AUTO`）由 `proto.py run-auto` 直接完成，不唤醒 LLM；语义切片（`AGENT`）基于统一 `execution_contract`（`per_slice_remote_cas`）推进——支持 Driver–Worker 控制反转（`forge-loop.sh --driver-managed` / `forge-loop.py --driver-managed` + `proto.py deliver-result`）或主控派发 SubAgent；代码、测试、CI 与受保护文档强制经过全新上下文独立评审（`IN_REVIEW`）。
4. **收敛审计与发布合流（`T998` → `T999`）**：`T998` 审计目标覆盖与仓库卫生；`T999` 在真实环境逐条核验 `ACCEPTANCE.json` 并落盘 `RELEASE.json`，通过后经仅依赖 `GITHUB_TOKEN` 的权限拆分 CI（`connector-seal` → `trusted-tx-writeback`）/ Auto-PR 合入 `main`（或 `proto.py integrate-gitea` / `proto.py integrate-bare`），主干验绿后优雅停机为 `completed`。
5. **归档开新期**：把 `main` 合回集成分支，运行 `proto.py archive --goal-id <goal_id>` 将 `.agents/goals/<goal_id>/` 只读归档到 `.agents/archive/<goal_id>/`，再开启下一期 Goal。

## 原生 Windows 支持

Forge 支持在 Windows 10/11（PowerShell 或 `cmd.exe`）上原生运行，**无需 Bash 或 WSL**（通过 Git Bash 运行 `install.sh` 仅作可选）：

- **三层依赖划分**：
  1. **基础依赖（必需）**：Python >= 3.11 与 Git for Windows。
  2. **Harness 依赖（仅自主派发 LLM 切片时）**：`PATH` 中可用的 `codex`、`claude`、`opencode` 或自定义 `FORGE_HARNESS_CMD`。
  3. **项目构建/测试依赖（宿主仓库）**：宿主项目 `verify_cmd` 与 CI 所需的工具链及测试框架。
- **Python 解释器（`FORGE_PYTHON`）**：Forge 会自动跳过 Microsoft Store 的 `WindowsApps` 占位符可执行文件。如本机存在多个 Python，可设置 `$env:FORGE_PYTHON = "C:\Python311\python.exe"`（PowerShell）或 `set FORGE_PYTHON=C:\Python311\python.exe`（`cmd.exe`）。
- **PowerShell 快速接入**：
  ```powershell
  $env:PYTHONIOENCODING = "utf-8"
  python -m pip install https://github.com/agateon/forge/releases/download/v0.6.0-beta.2/agateon_forge-0.6.0b2-py3-none-any.whl
  forge install --json
  python .agents/scripts/proto.py probe-capabilities --json
  forge status --brief
  ```
- **UTF-8、LF 与免开发者模式**：`.gitattributes` 对源码与协议文件强制 `eol=lf`，运行时辅助函数统一做 CRLF/LF 归一化与 `encoding="utf-8"`；无符号链接权限时自动回退为安全文件/目录复制。
- **冒烟验证**：运行 `python -m pytest -q tests/unit/ -m windows_smoke`（GitHub Actions CI 在原生 `windows-latest` 上同步执行真实的 `forge install` 与端到端 Goal 生命周期测试）。

## 自主运行驱动（按优先级）与 Git 传输方式

1. **连续自驱模式与 Driver–Worker 控制反转（外部循环，本地/离线无人值守首选）**：
   运行 `.agents/scripts/forge-loop.sh --driver-managed --harness-timeout 600 --harness codex`（Windows 下使用 `python .agents/scripts/forge-loop.py --driver-managed ...`，支持 `codex`、`claude`、`opencode`、`dsh` 或自定义 `FORGE_HARNESS_CMD`）。先直接执行确定性 `AUTO` 动作（不唤醒模型），由 Driver 独占抢锁（`proto.py lock`），为每个 `AGENT` 切片拉起**全新独立 Worker** 并输出 `FORGE_RESULT_FILE`，再由 Driver 统一调用 `proto.py deliver-result` 结算权威状态；超时挂起归类为非逻辑故障 `UNKNOWN_TIMEOUT`。
2. **主控派发模式（SubAgent / 子进程串行编排，交互式 Harness 首选）**：
   主会话保持极轻上下文，循环调用 `python3 .agents/scripts/proto.py dispatch --owner <SLOT_ID> --json`，按 `execution_contract.session_policy` 为每个切片派发独立 SubAgent（无原生 SubAgent 时回退执行 `child_process_cmd`）。
3. **定时无人值守模式（定时器驱动）**：
   优先采用本机 `crontab` / `systemd` timer / GitHub Actions `schedule:`（无工作时零模型成本），或云端 Agent 定时唤醒（见 [`.agents/TEMPLATES.md`](.agents/TEMPLATES.md) 模板 B）。
4. **单会话交互接续模式（兜底）**：
   仅在无已验证后台触发能力时使用；遇代码 `IN_REVIEW` 必须交接给新会话/其他节点，严禁自审。

Native Git（GitHub、自托管 Gitea 或共享 bare Git）与 [Connector 适配](.agents/adapters/connector-3d.md)（`.agents/connector-result.json` + 拆分式 `connector-seal` → `trusted-tx-writeback` `GITHUB_TOKEN` CI）是独立于运行驱动的传输方式。

## 核心能力

- **托管中立与离线生命周期**：`forge_lib/hosting.py` 与 `proto.py`（`inspect-authority` / `setup-bare-guard` / `integrate-bare` / `integrate-gitea` / `discover-inputs` / `execute-writeback`）支持 GitHub、Gitea 与共享 bare Git；`install.sh --offline` 支持零公网回退离线安装/升级与自动回滚。
- **统一 Driver–Worker 边界**：`forge-loop.py --driver-managed`、`proto.py dispatch --driver-managed`、`proto.py deliver-result` 与 Connector `.agents/connector-result.json` 在原生 CLI、自定义 Harness 与 Connector 节点间统一执行防篡改交付结算。
- **严格拆分权限的可信事务边界（`connector-seal` → `trusted-tx-writeback`）**：低权限只读候选校验与高权限 `GITHUB_TOKEN` 写回彻底隔离，写回作业仅在固定主干可信控制器上运行，零候选代码执行。
- **开工前核实事实与证据校验**：支持基于变更触发的调研失效判定（`proto.py record-research` / `check-research-freshness` 与诚实 `DEGRADED_OFFLINE` 降级）及严格的证据与授权分离校验（`proto.py validate-external-source`）。
- **确定性状态机与卫生门禁**：零第三方依赖的 Python 3.11+ `proto.py` 与 `hygiene_check.py` 强制校验协议不变量、候选绑定验证回执、Markdown 断链/孤儿文档与可观测 `engineering_cost` 指标。
- **跨会话记忆与恢复**：追加式 `DECISIONS.md`、覆写式交接快照 `HANDOFF.md`、审计账本 `PROGRESS.jsonl` 与只读 `archive/` 历史。

## 工程方法研究

[研究与设计文档索引](docs/research/README.md) · [统一 v0.5 产品架构基线](docs/research/v0.5-unified-product-architecture.md) · [Forge 下一代软件工程方法与架构提案](docs/research/next-generation-engineering-method.md)

## 仓库结构

| 路径 | 用途 |
| :--- | :--- |
| `.agents/PROTOCOL.md` | 完整自主研发协议规范（AutoDev Protocol） |
| `.agents/adapters/connector-3d.md` | Connector 执行适配规范（3D）与托管 MCP 能力边界 |
| `.agents/RELEASE-ACCEPTANCE.md` | 发布验收基线与证据记录规范 |
| `.agents/scripts/` | `proto.py`、`hygiene_check.py`、`connector_turn.py`、`init.sh`、`forge-loop.py`、`forge-loop.sh`、`forge_lib/` |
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

说明：未经过真实宿主 CLI 全量验证的原生 CLI `session_continuation` 在 `forge_lib/config_policy.py` 与 `forge-loop.py` 中已标记为 `experimental: true` 并默认禁用，仅在显式开启（`--enable-experimental-session-continuation` 或 `session_continuation.enabled: true`）后启用。

## 许可证

[MIT](LICENSE)

## 统一用户入口与控制面

使用统一的 `forge` 命令启动、查看、纠偏、暂停或原生 Git 接管任意 Goal：

```bash
forge run "实现功能 X 并补充单元测试"              # 无 ACTIVE Goal 时自动初始化并运行（支持 --input / --detach）
forge status                                      # 查看活跃 Goal、修订版本、fencing、后台 PID 存活与手动 Git 改动
forge revise "改为默认输出 JSON"                   # 原子递增 goal_revision 与 fencing_token 并定向失效受影响证据
forge pause --reason "手动修改"                    # 失效租约、终止后台进程树，随时原生 Git 接管
forge resume                                      # 恢复时自动检测手动提交/未提交改动并标记陈旧证据
forge stop                                        # 停止当前 Goal
```
