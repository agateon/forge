# Agateon Forge

**目标驱动的自主研发协议与工程工具** · [English](README.md)

**Agateon Forge**（简称 **Forge**）是一套**项目无关**的自主软件工程协议与确定性工具集。它将概率性的 AI 编码 Agent 约束在可验证的目标契约、确定性状态机、租约互斥与自动化门禁之内，实现跨会话、异构节点协作与低人类注意力消耗的自主研发。

## 核心能力

- **Goal 驱动契约**：通过 `.agents/current/GOAL.md` 声明编号验收条款，与实际测试和运行证据绑定。
- **确定性状态机（`proto.py`）**：零第三方依赖的 Python 3.11+ CLI，统一管控任务路由（`next`）、45 分钟命名租约与单调 `fencing_token`（`lock` / `unlock`）、结构校验（`check`）与变更范围守卫（`verify-diff`）。
- **仓库卫生与契约门禁（`hygiene_check.py`）**：全仓 Markdown 断链扫描、配置化陈旧词检测、孤儿文档与契约覆盖率校验。
- **AAIF 技能入口**：`.agents/skills/autodev-protocol/SKILL.md` 作为精简的 5 步渐进披露入口，让兼容 AAIF 的 Harness 按需加载执行剧本，而不必每次把完整协议全文塞进上下文。
- **跨会话记忆与恢复**：追加式 `DECISIONS.md`（硬限 80 行）、覆写式交接快照 `HANDOFF.md`、审计账本 `PROGRESS.jsonl` 与历史归档 `archive/`。

## 在其他仓库中快速接入

1. **一键安装到目标仓库根目录**：
   ```bash
   curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- .
   ```
   *（离线可直接运行本地 `sh /path/to/forge/templates/install.sh /path/to/your-repo`。）*

2. **填写仅有的 2 个项目私有文件**：
   - `.agents/config.json`（项目名称、默认/集成分支、陈旧词表）
   - `.agents/PLAYBOOK.md`（技术栈、构建测试命令、项目红线）

3. **定义首期目标与任务并校验**：
   - 编写 `.agents/current/GOAL.md` 与 `.agents/current/TASKS.yaml`
   - 本地运行校验：
     ```bash
     python3 .agents/scripts/proto.py check
     python3 .agents/scripts/hygiene_check.py
     ```

4. **完整接入与 CI 集成指南**：[docs/ADOPTION-GUIDE.md](docs/ADOPTION-GUIDE.md)

## 仓库结构

| 路径 | 用途 |
| :--- | :--- |
| `.agents/PROTOCOL.md` | 完整自主研发协议规范（AutoDev Protocol v7.0） |
| `.agents/scripts/` | `proto.py`、`hygiene_check.py`、`init.sh`（纯 Python 3.11+ 标准库） |
| `.agents/skills/autodev-protocol/` | AAIF 规范的 `SKILL.md` 渐进披露入口 |
| `templates/` | 空白 `.agents/` 模板、CI/Auto-PR 工作流与 `install.sh` |
| `docs/` | 外部项目接入指南 |
| `tests/unit/test_autodev_protocol.py` | `proto.py` 行为级回归测试 |

## 许可证

[MIT](LICENSE)
