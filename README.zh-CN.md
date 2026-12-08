# Agateon Forge

**目标驱动的自主研发协议与工程工具** · [English](README.md)

**Agateon Forge**（简称 **Forge**）是一套**项目无关**的自主软件工程协议与确定性工具集。它将概率性的 AI 编码 Agent 约束在可验证的目标契约、确定性状态机、租约互斥与自动化门禁之内，实现跨会话、异构节点协作与低人类注意力消耗的自主研发。

## 极简口令（不用记长提示词）

所有切分支、查锁、配定时任务和跑门禁的细节都已写进 `.agents/skills/autodev-protocol/SKILL.md`，你平时只需说最简短的一句：

| 场景 | 直接对 Agent 说 |
| :--- | :--- |
| **新项目接入** | `用 https://github.com/agateon/forge 接入并开工，目标：<你的目标>` |
| **看真实进度** | `按 Forge 看下当前进度` |
| **开启自动开发** | `按 Forge 开启自动开发` |
| **手动推一轮** | `按 Forge 推进一轮` |

## 自主运行驱动与 Git 传输方式

1. **连续自驱模式（无需定时器，本地/长会话首选）**：
   运行 `.agents/scripts/forge-loop.sh --harness codex`（支持 `codex`、`claude`、`opencode`、`dsh` 或自定义 `FORGE_HARNESS_CMD`）。每完成一个任务切片立刻解锁推送，自动拉起**全新独立上下文**接力下一环（天然隔离“实施者”与“独立评审者”），直到整个 Goal 完工或遇阻停机。
2. **定时无人值守模式（定时器驱动）**：
   适合原生支持定时唤醒的云端沙箱（如 Gemini Task），或通过本机 `crontab` / GitHub Actions `schedule:` 定期唤醒 CLI 执行一轮切片（见 [`.agents/PROTOCOL.md`](.agents/PROTOCOL.md) 模板 B）。

3. **交互接续模式**：在用户启动的有限会话内自主推进可执行任务，结束前保留交接。

Native Git 与 [Connector 适配](.agents/CONNECTOR-ADAPTER.md) 是独立于运行驱动的传输方式，共用同一工程协议。仅 Connector 的节点通过真实 CI 候选及非强制 CAS 参与协作，须先完成项目接入与能力验证。

## 核心能力

- **Goal 驱动契约**：通过 `.agents/current/GOAL.md` 声明编号验收条款，复用项目原生测试体系与语言无关契约标记绑定真实证据。
- **确定性状态机（`proto.py`）**：零第三方依赖的 Python 3.11+ CLI，强制校验硬不变量（`status` / `next` / `lock` / `unlock` / `check` / `verify-diff`），同时将经验阈值保持为可配置默认项或非阻断提醒。
- **仓库卫生与契约门禁（`hygiene_check.py`）**：全仓 Markdown 断链扫描、配置化陈旧词检测、孤儿文档与语言无关契约覆盖率校验。
- **AAIF 技能入口**：`.agents/skills/autodev-protocol/SKILL.md` 作为精简的 5 步渐进披露入口，让兼容 AAIF 的 Harness 按需加载执行剧本。
- **跨会话记忆与恢复**：追加式 `DECISIONS.md`（建议约 80 行软上限）、覆写式交接快照 `HANDOFF.md`、审计账本 `PROGRESS.jsonl` 与历史归档 `archive/`。

## 手动一键安装（可选）

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- . --with-ci
```

完整接入步骤、自定义集成分支与多端混用规范请见：[docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)。

## 工程方法研究

[研究与设计文档索引](docs/research/README.md) · [Forge 下一代软件工程方法与架构提案](docs/research/next-generation-engineering-method.md)

## 仓库结构

| 路径 | 用途 |
| :--- | :--- |
| `.agents/PROTOCOL.md` | 完整自主研发协议规范（AutoDev Protocol） |
| `.agents/CONNECTOR-ADAPTER.md` | Connector 执行适配规范（3D）与托管 MCP 能力边界 |
| `.agents/RELEASE-ACCEPTANCE.md` | 发布验收基线与证据记录规范 |
| `.agents/scripts/` | `proto.py`、`hygiene_check.py`、`connector_turn.py`、`init.sh`、`forge-loop.sh` |
| `.github/workflows/protocol-gate.yml` | 可复用 GitHub Actions 协议门禁工作流（`workflow_call`） |
| `.agents/skills/autodev-protocol/` | AAIF 规范的 `SKILL.md` 渐进披露入口 |
| `templates/` | 空白 `.agents/` 模板、`AGENTS.md`、`CLAUDE.md`、CI/Auto-PR 工作流与 `install.sh` |
| `docs/` | 外部项目接入指南 |
| `VERSION` 与 `CHANGELOG.md` | 语义化版本号与 [Keep a Changelog](CHANGELOG.md) 变更记录 |
| `scripts/bump_version.py` | 零依赖版本 bump、校验与 Release Notes 提取脚本 |
| `tests/unit/` | 协议状态机与多端接入回归测试 |

## 许可证

[MIT](LICENSE)
