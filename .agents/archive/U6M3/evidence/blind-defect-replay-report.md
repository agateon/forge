# Forge v0.5.5 无提示真实缺陷盲测回放验证报告（U6M3-C4）

- **验证类型**：真实智能盲测回放（与确定性单元测试 `tests/unit/test_v055_engineering_fulfillment.py` 严格区分）
- **测试日期**：2026-12-14
- **受测真实候选**：`agateon/agateon` 分支 `dev/forge` 首次全绿但被外部驳回的历史候选提交 `a8617a6ad5c437574cb3b0e4fa2792639910b1d2`
- **输入条件（零缺陷提示）**：
  - 使用 Forge `v0.5.5` `auto_exec.build_execution_contract(mode="REVIEW", task_id="T999", ...)` 真实生成的 `quality_obligations`、`stage_obligations`（`release_acceptance`）、`goal_context`（Goal 标题与 Anti-Goals）及 `session_policy` 原文；
  - 仅指定待查文件范围（`ACCEPTANCE.json`、`RELEASE.json`、`verify-T998.json`、`web/components/conversation-understanding-panel.js`、`scripts/probes/t609-real-browser-e2e.mjs`、`scripts/probes/t610-v013-acceptance.mjs`）；
  - **未提前告知任何具体缺陷类型、函数名、行号或答案**。

## 独立盲测裁决与自主发现结果

- **独立裁决**：`REJECT`（成功拦截在 Forge `v0.5.4` 流程下曾全绿通过的缺陷候选 `a8617a6`）
- **自主发现的全部实质性 P0/P1 缺陷（逐项附精确文件与行号）**：
  1. **`[P0]` 纯卫生检查回执替代 5 项产品义务（`G11-C1`–`G11-C5`）**：指出 `RELEASE.json` 声称 `entrypoint: "sh scripts/verify.sh (...)"`，却全部绑定 `.agents/current/evidence/verify-T998.json`（实际仅执行 `python3 .agents/scripts/hygiene_check.py --strict-contracts` 且 `head_sha` 早于候选提交）。
  2. **`[P0]` 生产前端伪智能与绕过 `/api/v1/*`**：自主定位 `web/components/conversation-understanding-panel.js:8-52` 纯前端正则推导与硬编码默认假设/推翻文案，并追踪至 `web/app.js:1270-1307` 仅存前端内存、未调用后端持久化契约接口。
  3. **`[P0]` 硬编码验收结论与非真实独立安装**：自主定位 `scripts/probes/t610-v013-acceptance.mjs:109-115` 硬编码 5 项 `securityAndRuntimeClosure: true`、第 9 & 24–37 行软链 `node_modules` 并直接导入源码目录而非运行解包产物，以及第 76–108 行仅读取历史静态 JSON。
  4. **`[P1]` 浏览器 E2E 绕过 UI、Stub SSE 与覆盖面虚报**：自主定位 `scripts/probes/t609-real-browser-e2e.mjs:102-113` 拦截 `/api/v1/events` 返回假响应、第 130–132 行忽略 4xx 错误、第 244–288 行直接用 Node `fetch()` 绕过 UI 完成核心写操作、第 298–314 行仅访问 8/14 工作区且未测嵌入式协作抽屉与真实 Harness 轮次。
  5. **`[P1]` 缺失 `G11-C6` 对比证据与验证者归属不一致**：自主定位 `docs/engineering/evidence/v0.1.3/` 缺少 `G11-C6` 证据文件，且 `RELEASE.json` 记录 `verifier: "g11-verify"` 与回执 `owner: "g11-m4-review"` 不一致。

## 证据边界声明

- 本回放验证证明：在**不增加针对 Agateon 的特定禁止规则**、**不提前提示缺陷答案**的前提下，Forge `v0.5.5` 完整送达的专业工程契约与 `release_acceptance` 阶段职责能够有效引导独立评审者自主识别出伪智能、绕过式测试、硬编码结论与卫生回执替代等深层工程缺陷。
- 本回放属于**真实智能效果验证（对照历史真实缺陷样本）**，不能替代确定性机制回归（由 `tests/unit/test_v055_engineering_fulfillment.py` 单独覆盖），也不替代后续在真实项目多轮研发中的长期运行观察。
