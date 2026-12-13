# Goal U6 — Forge v0.5.3 使用体验、运行完整性与工程效能稳定化

- **Goal ID**: `U6`
- **Target Version**: `v0.5.3`
- **Baseline**: 已合入 `main` 的 Forge `v0.5.2`（`da288354` / [PR #85](https://github.com/agateon/forge/pull/85)）
- **Authority Refs**:
  - [v0.5 统一产品架构基线](../../../docs/research/v0.5-unified-product-architecture.md)（保持不可变）
  - [Goal U5 正式发布验收记录](../../archive/U5/RELEASE.json)
  - [Goal U5 真实并发与可比工程经济性基线](../../archive/U5/evidence/wave2-comparable-economics.md)

## 目标与核心义务

以 `v0.5.2` 为基线，不重新开展 U5、不做大规模架构重写，系统完成以下 6 项稳定化义务：

1. **U6-C1 — 基线收口与统一生命周期闭环**：修复 `proto.py archive`、`proto.py init-goal`、`verify-history`/`verify_diff` 跨布局回放、`T999` `deliver-result` 自锁死循环及 `install.sh` 控制器元数据刷新，补齐 `main`/`dev/auto-dev` 同步与 `U5` 完整归档。
2. **U6-C2 — 多运行模式统一收敛与协同**：将 `forge-loop.sh` 收敛至统一状态（`.agents/coordination.json` + `.agents/goals/<gid>/`），打通外部循环、Harness 会话、定时/事件触发、Agent 唤醒、受限交接与跨模式接续，并将有界并发、动态 DAG 与多 Goal 能力纳入 `dispatch`/`run-auto` 主运行路径。
3. **U6-C3 — 产品入口、使用体验与低采用成本**：收敛 `SKILL.md`、`adapters/*.md`、定时模板与自然语言/自发现入口，消除 Agent 绕过 Forge、人工催促搬运与宿主路径耦合等真实摩擦根因，保持宿主低侵入与原生资产独立。
4. **U6-C4 — 专业工程与并发运行效能优化**：实现作用域感知 `verification_input_digest`（不相关切片免全量重验、共享契约/重叠路径仍硬拦截）与智能执行模式选择（`recommend_execution_mode`），降低 Git CAS 事务开销，并在同负载零 sleep 基准下对比 `v0.5.2` 给出可验证的效能改善。
5. **U6-C5 — 真实宿主研发实践与原生 Harness 可比验证**：在真实宿主（Forge 自举、`agateon/agateon`、`agateon/recteon`）开展正常工程实践，验证陌生 Agent 自发现接续、模式切换、专业工程闭环与异常恢复，并与先进 Harness 原生路径形成诚实可比评估（未暴露计费指标记 `UNKNOWN`）。
6. **U6-C6 — 独立裁决、正式发布与控制面晋升**：完成四轴集成复核（`T998`）、零 `UNOBSERVED` 发布封版（`T999`）、在线 GitHub Actions CI 全绿合入 `main`、正式 `v0.5.3` 发布与控制器晋升，并通过修复后的 `proto.py archive` 完整归档 `U6`。
