# Agateon G11 / v0.1.3 真实研发失败与 Forge v0.5.4 机制归因报告

- **调查基线**：Forge `v0.5.4`（`f15a70b6a8ff406b0360c2b3dfccff993e751f6d`）
- **真实宿主样本**：`agateon/agateon` 分支 `dev/forge`
  - 首次全绿候选（后被外部独立验收驳回）：`a8617a6`（`2026-12-14`，`T601`–`T610`、`T998`、`T999` 全部 `DONE`/`PASS`）
  - 独立验收驳回重开提交：`2069275`（重开 `T606`–`T610`、`T998`、`T999` 共 7 项任务）
  - 整改后候选：`e6ccb9a`（`2026-12-15`）

## 1. 观测到的真实宿主失败事实（全部来自一线源码与提交记录）

1. **生产伪智能替代真实模型认知**：
   - `a8617a6:web/components/conversation-understanding-panel.js:8` 通过前端正则/启发式函数 `deriveUnderstandingLayers(snapshot, overturnedIds)` 在前端拼装 5 层共同理解，而非真实持久化与 Harness 结构化输出。
2. **浏览器 E2E 通过后端 API 写入绕过真实 UI 交互**：
   - `a8617a6:scripts/probes/t609-real-browser-e2e.mjs` 第 209、244、263、273、280 行直接 `fetch()` 调用 `/api/v1/inbox/decisions`、`/api/v1/tasks`、`/api/v1/tasks/:id/artifacts`、`/api/v1/changesets/:id/apply`、`/api/v1/receipts/:id/undo` 完成核心写入，未通过真实浏览器界面交互驱动。
3. **非真实独立安装与硬编码验收结论**：
   - `a8617a6:scripts/probes/t610-v013-acceptance.mjs:25` 使用 `symlink(join(REPO_ROOT, 'node_modules'), join(extractDir, 'node_modules'), 'dir')` 软链宿主依赖目录替代真实独立安装；第 110–114 行直接硬编码 `p0ContractAuthorityAndAssurance: true` 等 5 项验收布尔值。
4. **整改后实验仍存在提示词预填认知路径与对照归因偏差**：
   - `e6ccb9a:docs/engineering/design/verification/real_harness_vertical_slice.mjs` 虽运行了真实 `llama-server` 工具调用循环，但在 Stage 1–3 提示词中明确指定具体工具名（如 `Use list_dir and read_file to inspect service-config.json and migration-notes.md`、`suggest 2 diagnostic questions in plain text without calling tools`），且将自建 3 工具循环（`BASELINE_TOOLS`）作为成熟原生 Harness 对照，导致实验结论边界超出实际证据。
5. **纯卫生检查回执替代多个产品义务验收制品**：
   - `a8617a6:.agents/current/evidence/verify-T998.json`（及 `e6ccb9a`）的 `verify_cmd` 仅为 `python3 .agents/scripts/hygiene_check.py --strict-contracts`。
   - `a8617a6:.agents/current/RELEASE.json` 中 `G11-C1`–`G11-C5` 的 `entrypoint` 声称 `sh scripts/verify.sh (...)`，但 `artifact` 全部指向 `verify-T998.json`（仅执行了卫生检查，未运行 `scripts/verify.sh`），却通过了 `proto.py check --require-release`。

## 2. Forge v0.5.4 运行时机制根因归因

| 失败现象 | Forge v0.5.4 对应机制缺陷（源码定位） | 根因分析 |
| :--- | :--- | :--- |
| 卫生检查回执放行多个产品义务、旧任务回执不再校验候选摘要 | `runtime/scripts/proto.py:1359-1366`（`enforce_digest = (tid == "T998") or (not has_t998_receipt)`）、`proto.py:3394`（`T998` 默认 `verify_cmd` 仅为 `hygiene_check.py --strict-contracts`）、`_release_artifact` 未校验回执命令类型 | 只要存在 `verify-T998.json`，即无条件放宽所有其他任务回执的 `product_tree_digest` 校验；且不区分卫生/协议元检查与真实产品验证，允许以卫生回执充当 `REQUIRED TARGET` 产品验证制品。 |
| 实施与评审退化为浅层测试通过与形式打勾 | `runtime/scripts/proto.py:4462-4466`（`q.split(":", 1)[0]` 将 `ROLE_QUALITY_OBLIGATIONS` 截断为标题并指向不存在于 CLI prompt 中的 `execution_contract.quality_obligations`）；`runtime/scripts/forge-loop.sh:892-900` 仅向 `codex`/`claude`/`opencode` 传递 `$PROMPT` | 原生 CLI Harness 与仅接收 `worker_prompt` 的子代理根本看不到完整专业质量义务正文、`verify_cmd`、Goal 原始意图/反目标情境及 `T001`/`IMPLEMENT`/`REVIEW`/`T998`/`T999` 的差异化职责；“最小充分上下文”退化为极简指令壳。 |
| 评审未能独立发现伪智能、API 绕过与硬编码结论 | `runtime/scripts/forge_lib/auto_exec.py:976-995` 仅分 3 类通用角色，未区分真实执行、证据完整性、候选一致性、验证有效性与结论充分性，未要求按风险采用独立评价方法与探索式反例 | 独立评审只保障了不同身份/轮次，未引导评审者围绕核心风险构造反例、核查验证脚本真实性与结论充分性，退化为复读既有测试退出码。 |
| 每切片强制新建子代理耗尽平台回合额度、破坏跨切片认知连续性 | `runtime/skills/autodev-protocol/SKILL.md` 强制每切片新建 SubAgent 且 `proto.py:4545` 一律声明 `Do NOT claim a second task` | 将“工程切片/租约/角色”与“原生 Agent 会话生命周期”硬绑定，导致连续同角色实施切片频繁丢失上下文、耗尽平台单回合会话配额并迫使用户反复输入“继续”。 |

## 3. Forge v0.5.5 最小充分整改原则

1. **验证范围与义务真实对齐（`U6M3-C1`）**：移除盲目的 `has_t998_receipt` 放宽逻辑，区分卫生/元检查与真实产品验证，阻断纯卫生回执替代 `REQUIRED TARGET` 产品义务，保留保守增量复用。
2. **完整专业契约与真实产品情境直达执行链路（`U6M3-C2`）**：修复 `worker_prompt` 标题截断，完整送达专业义务、Goal 意图与反目标、`verify_cmd` 与阶段专属职责（`T001`/`IMPLEMENT`/`REVIEW`/`T998`/`T999`），确保所有运行模式原生送达。
3. **会话生命周期解耦与独立评价边界并存（`U6M3-C3`）**：通过 `execution_contract.session_policy` 允许同角色连续实施切片在单会话内受控续跑（仍按切片独立租约/验证/结算），同时在 `T001`/`REVIEW`/`T998`/`T999` 评价边界强制独立会话与独立身份。
4. **真实缺陷盲测回放验证（`U6M3-C4`）**：区分确定性回归与真实智能盲测，不预先告知答案验证改进后契约的自主发现能力。
