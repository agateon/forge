# Agateon Forge

**目标驱动的自主研发协议与工程工具** · [English](README.md)

**Agateon Forge**（简称 **Forge**）源自 Agateon 历史研发实践中沉淀的自主研发机制（提取自 [`agateon/agateon-legacy`](https://github.com/agateon/agateon-legacy) `669ad7f1`），现作为**完全项目无关**的独立工程体系维护，可服务于任意软件工程项目。

它将概率性的 AI 编码 Agent 约束在可验证的目标契约、确定性状态机、租约互斥与自动化门禁之内，实现跨会话、异构节点协作与低人类注意力消耗的自主研发。

## 核心能力

- **Goal 驱动契约**：通过 `.agents/current/GOAL.md` 声明编号验收条款，与实际测试和运行证据绑定。
- **确定性状态机（`proto.py`）**：零第三方依赖的 Python 3.11+ CLI，统一管控任务路由（`next`）、45 分钟命名租约与单调 `fencing_token`（`lock` / `unlock`）、结构校验（`check`）与变更范围守卫（`verify-diff`）。
- **仓库卫生与契约门禁（`hygiene_check.py`）**：全仓 Markdown 断链扫描、配置化陈旧词检测、孤儿文档与契约覆盖率校验。
- **AAIF 渐进披露技能**：`.agents/skills/autodev-protocol/SKILL.md`，支持任意兼容 AAIF 的 Harness 按需加载。
- **跨会话记忆与恢复**：追加式 `DECISIONS.md`（硬限 80 行）、覆写式交接快照 `HANDOFF.md`、审计账本 `PROGRESS.jsonl` 与历史归档 `archive/`。

## 为什么沿用 `.agents/`，而不改名为 `.forge/` 或 `.agateonforge/`？

接入 Forge 的项目**继续保留 `.agents/` 作为仓内隐藏工作目录**，核心原因有三点（详见 [ADR-001](docs/ADR-001-directory-convention.md)）：
1. **AAIF 生态原生发现**：Codex、OpenCode、Gemini 等主流 Agent 工具默认自动扫描 `.agents/skills/<name>/SKILL.md`；改名会破坏开箱即用的跨平台技能发现。
2. **领域优先于品牌**：就像 `.git/` 和 `.github/` 一样，目录名代表“Agent 协作工作区”，不与单一工具品牌绑定。
3. **零破坏兼容**：现有 `proto.py`、`hygiene_check.py`、测试套件与 CI 模板均锚定 `.agents/`，无需额外适配成本。

## 在其他仓库中快速接入

1. **一键安装到目标仓库根目录**：
   ```bash
   curl -fsSL https://raw.githubusercontent.com/agateon/forge/main/templates/install.sh | bash -s -- .
   ```
   *（离线也可直接运行本地 `sh /path/to/forge/templates/install.sh /path/to/your-repo`。）*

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

## 许可证

[MIT](LICENSE)
