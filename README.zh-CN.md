# Agateon Forge

**目标驱动的自主研发协议与工程工具** · [English](README.md)

**Agateon Forge**（简称 **Forge**）是一套**项目无关**的自主软件工程协议与确定性工具集。它将概率性的 AI 编码 Agent 约束在可验证的目标契约、确定性状态机、租约互斥与自动化门禁之内，实现跨会话、异构节点协作与低人类注意力消耗的自主研发。

## 一句话接入（无需手动配置）

在任意项目的终端 Agent（Codex、Claude Code、OpenCode、DSH 等）里，直接发这一句话即可完成初始化并开干：

> **参考 `https://github.com/agateon/forge` 为当前项目接入 Agateon Forge（执行 `install.sh --with-ci` 并初始化集成分支），然后按协议启动开发，本期目标是：<用一句话说清你要做什么>**

Agent 会自动安装 `.agents/`、根据项目技术栈写好 `.agents/config.json` 与 `.agents/PLAYBOOK.md`、生成 `.agents/current/{GOAL.md,TASKS.yaml}`、跑通自检并启动研发。

之后每次让它继续推进，只需一句：**“按 Forge 协议继续推进一轮。”**

## 两种自主运行模式

1. **连续自驱模式（无需定时器，本地/长会话首选）**：
   运行 `.agents/scripts/forge-loop.sh --harness codex`（支持 `codex`、`claude`、`opencode`、`dsh` 或自定义 `FORGE_HARNESS_CMD`）。每完成一个任务切片立刻解锁推送，1 秒后自动拉起**全新独立上下文**接力下一环（天然隔离“实施者”与“独立评审者”），直到整个 Goal 完工或遇阻停机。
2. **定时无人值守模式（定时器驱动）**：
   适合原生支持定时唤醒的云端沙箱（如 Gemini Task），或通过本机 `crontab` / GitHub Actions `schedule:` 定期唤醒 CLI 执行一轮切片（见 [`.agents/PROTOCOL.md`](.agents/PROTOCOL.md) 模板 B）。

## 核心能力

- **Goal 驱动契约**：通过 `.agents/current/GOAL.md` 声明编号验收条款，与实际测试和运行证据绑定。
- **确定性状态机（`proto.py`）**：零第三方依赖的 Python 3.11+ CLI，统一管控任务路由（`next`）、45 分钟命名租约与单调 `fencing_token`（`lock` / `unlock`）、结构校验（`check`）与变更范围守卫（`verify-diff`）。
- **仓库卫生与契约门禁（`hygiene_check.py`）**：全仓 Markdown 断链扫描、配置化陈旧词检测、孤儿文档与契约覆盖率校验。
- **AAIF 技能入口**：`.agents/skills/autodev-protocol/SKILL.md` 作为精简的 5 步渐进披露入口，让兼容 AAIF 的 Harness 按需加载执行剧本。
- **跨会话记忆与恢复**：追加式 `DECISIONS.md`（硬限 80 行）、覆写式交接快照 `HANDOFF.md`、审计账本 `PROGRESS.jsonl` 与历史归档 `archive/`。

## 手动一键安装（可选）

```bash
curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- . --with-ci
```

完整接入步骤、自定义集成分支与多端混用规范请见：[docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)。

## 仓库结构

| 路径 | 用途 |
| :--- | :--- |
| `.agents/PROTOCOL.md` | 完整自主研发协议规范（AutoDev Protocol v7.0） |
| `.agents/scripts/` | `proto.py`、`hygiene_check.py`、`init.sh`、`forge-loop.sh` |
| `.agents/skills/autodev-protocol/` | AAIF 规范的 `SKILL.md` 渐进披露入口 |
| `templates/` | 空白 `.agents/` 模板、`AGENTS.md`、`CLAUDE.md`、CI/Auto-PR 工作流与 `install.sh` |
| `docs/` | 外部项目接入指南 |
| `tests/unit/` | 协议状态机与多端接入回归测试 |

## 许可证

[MIT](LICENSE)
