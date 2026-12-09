# Agateon Forge

**目标驱动的自主研发协议与工程工具** · [English](README.md) · [更新日志](CHANGELOG.md)

**Agateon Forge**（简称 **Forge**）是一套**项目无关**的自主软件工程协议与确定性工具集。它将概率性的 AI 编码 Agent 约束在可验证的目标契约、确定性状态机、租约互斥与自动化门禁之内，实现跨会话、异构节点协作与低人类注意力消耗的自主研发。

## 极简口令（不用记长提示词）

所有切分支、查锁、配定时任务和跑门禁的细节都已写进 `.agents/skills/autodev-protocol/SKILL.md`，你平时只需说最简短的一句：

| 场景 | 直接对 Agent 说 |
| :--- | :--- |
| **新项目接入** | `用 https://github.com/agateon/forge 接入并开工，目标：<你的目标>` |
| **看真实进度** | `按 Forge 看下当前进度` |
| **开启自动开发** | `按 Forge 开启自动开发` |
| **手动推一轮** | `按 Forge 推进一轮` |
| **归档并开新 Goal** | `按 Forge 归档上期并立项新目标：<你的新目标>` |

## 完整使用工作流程

1. **接入与初始化（每项目一次）**：运行安装脚本或用一句话让 Agent 接入，配置 `.agents/config.json`、`.agents/PLAYBOOK.md` 与 `.github/workflows/ci.yml` 中的真实业务测试命令（`project-tests`），切出集成分支（默认 `dev/auto-dev`）并通过基线检查。
2. **立项与规划（每 Goal 一次）**：在 `.agents/current/GOAL.md` 写清编号验收条款（`G1-C1..Cn`）与 `Authority Refs`，通过 `proto.py init-goal --from-json <spec.json>` 生成 `TASKS.yaml`（自动带入 `T001` 立项独立审查、`T998` 收敛审计与 `T999` 真实环境验收）。
3. **切片自主迭代（循环推进）**：在集成分支上按 `next → lock → 实施/独立评审 → 本地门禁 → unlock & push` 循环推进；业务代码、测试、CI 或受保护文档强制经由全新上下文独立评审后方可置 `DONE`。
4. **收敛审计与发布合流（`T998` → `T999`）**：全部功能任务 `DONE` 后，`T998` 做目标缺口与文档卫生审计（有缺口自动追加回补任务）；`T999` 在真实目标环境逐条核验 `ACCEPTANCE.json` 并落盘 `RELEASE.json`，通过后走 `releasing` → 释放 PR 合入 `main` → 主干 CI 绿灯 → 置 `completed` 优雅停机。
5. **归档开新期（滚动演进）**：新目标启动前先把 `main` 合回集成分支，运行 `proto.py archive` 将 `.agents/current/` 整盒只读归档至 `.agents/archive/<goal-id>/`，再 `init-goal` 开启下一期，保持宿主仓库长期整洁。

## 手动安装与存量升级

推荐使用最新稳定版本标签（如 `v0.2.1`）锁定安装；对已接入的存量项目重复执行同一命令即可安全升级协议与脚本，**不会覆盖**项目私有的 `config.json`、`PLAYBOOK.md`、`AGENTS.md` 或既有目录结构：

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/v0.2.1/templates/install.sh | FORGE_REF=v0.2.1 bash -s -- . --with-ci
```

*(如需同时安装自动 PR 合流模板，追加 `--with-auto-pr`；默认使用 `main` 可省略 `FORGE_REF`。)*

**首次接入 3 步检查清单**：
1. 补齐 `.agents/config.json`（项目名、集成分支）与 `.agents/PLAYBOOK.md`（技术栈与本地构建/测试命令）。
2. 在 `.github/workflows/ci.yml` 的 `project-tests` 中填入项目真实构建与测试命令（避免仅靠协议门禁放行合流）。
3. 切出集成分支（如 `git checkout -b dev/auto-dev`），运行 `python3 .agents/scripts/proto.py check` 与 `python3 .agents/scripts/hygiene_check.py`；若存量项目有特定目录需免检，按脚本提示配置 `.agents/config.json` 的 `hygiene.ignore_globs` 或 `standard_entrypoints`。

完整接入规范、可复用协议门禁工作流与多端混用细则见：[docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)。

## 自主运行驱动（按优先级）与 Git 传输方式

1. **连续自驱模式（外部循环，本地无人值守首选）**：
   运行 `.agents/scripts/forge-loop.sh --harness codex`（支持 `codex`、`claude`、`opencode`、`dsh` 或自定义 `FORGE_HARNESS_CMD`）。每完成一个任务切片立刻解锁推送，自动拉起**全新独立进程**接力下一环，直到整个 Goal 完工或遇阻停机。
2. **主控派发模式（SubAgent / 子进程串行编排，交互式 Harness 首选）**：
   主会话保持极轻上下文，不读大段业务代码，只循环调用 `python3 .agents/scripts/proto.py dispatch --owner <SLOT_ID> --json` 获取确定性切片指令与独立 `worker_owner`，**每次串行派发 1 个全新 SubAgent**（无原生 SubAgent 时执行返回的 `child_process_cmd` 委派子进程），完成后再派下一个。既防主会话上下文膨胀，又天然隔离实施者与独立评审者。
3. **定时无人值守模式（定时器驱动）**：
   适合原生支持定时唤醒的云端沙箱（如 Gemini Task），或通过本机 `crontab` / GitHub Actions `schedule:` 定期唤醒 CLI 执行一轮切片（见 [`.agents/TEMPLATES.md`](.agents/TEMPLATES.md) 模板 B）。
4. **单会话交互接续模式（兜底）**：
   仅在既无外部循环、又不支持 SubAgent/子进程委派的受限对话环境使用；遇代码 `IN_REVIEW` 必须交接给新会话/其他节点，严禁自审。

Native Git 与 [Connector 适配](.agents/adapters/connector-3d.md) 是独立于运行驱动的传输方式，共用同一工程协议。仅 Connector 的节点通过真实 CI 候选及非强制 CAS 参与协作，须先完成项目接入与能力验证。

## 核心能力

- **Goal 驱动契约**：通过 `.agents/current/GOAL.md` 声明编号验收条款，复用项目原生测试体系与语言无关契约标记绑定真实证据。
- **确定性状态机（`proto.py`）**：零第三方依赖的 Python 3.11+ CLI，强制校验硬不变量（`status` / `next` / `dispatch` / `lock` / `unlock` / `check` / `verify-diff` / `verify-history` / `archive` / `init-goal`），同时将经验阈值保持为可配置默认项或非阻断提醒。
- **仓库卫生与契约门禁（`hygiene_check.py`）**：全仓 Markdown 断链扫描、配置化陈旧词检测、孤儿文档、`.tmp/` 误提交阻断、大体积证据提醒与语言无关契约覆盖率校验。
- **AAIF 技能入口**：`.agents/skills/autodev-protocol/SKILL.md` 作为精简的 5 步渐进披露入口，让兼容 AAIF 的 Harness 按需加载执行剧本。
- **跨会话记忆与恢复**：追加式 `DECISIONS.md`（建议约 80 行软上限）、覆写式交接快照 `HANDOFF.md`、审计账本 `PROGRESS.jsonl` 与历史归档 `archive/`。

## 工程方法研究

[研究与设计文档索引](docs/research/README.md) · [Forge 下一代软件工程方法与架构提案](docs/research/next-generation-engineering-method.md)

## 仓库结构

| 路径 | 用途 |
| :--- | :--- |
| `.agents/PROTOCOL.md` | 完整自主研发协议规范（AutoDev Protocol） |
| `.agents/adapters/connector-3d.md` | Connector 执行适配规范（3D）与托管 MCP 能力边界 |
| `.agents/RELEASE-ACCEPTANCE.md` | 发布验收基线与证据记录规范 |
| `.agents/scripts/` | `proto.py`、`hygiene_check.py`、`connector_turn.py`、`init.sh`、`forge-loop.sh` |
| `.github/workflows/protocol-gate.yml` | 可复用 GitHub Actions 协议门禁工作流（`workflow_call`） |
| `.agents/skills/autodev-protocol/` | AAIF 规范的 `SKILL.md` 渐进披露入口 |
| `templates/` | 空白 `.agents/` 模板、`AGENTS.md`、`CLAUDE.md`、CI/Auto-PR 工作流与 `install.sh` |
| `docs/` | 外部项目接入指南与工程方法研究 |
| `VERSION` 与 `CHANGELOG.md` | 语义化版本号与 [Keep a Changelog](CHANGELOG.md) 变更记录 |
| `scripts/bump_version.py` | 零依赖版本 bump、校验与 Release Notes 提取脚本 |
| `tests/unit/` | 协议状态机、Connector、多端接入与版本管理回归测试 |

## 许可证

[MIT](LICENSE)
