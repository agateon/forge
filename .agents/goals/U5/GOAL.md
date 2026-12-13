# Goal U5: Forge v0.5 Unified Autonomous Software Engineering System (v0.5.0 -> v0.5.1 -> v0.5.2 Full Convergence)

## Authority Refs

- [`docs/research/v0.5-unified-product-architecture.md`](../../../docs/research/v0.5-unified-product-architecture.md)
- [`docs/research/consolidation-provenance.md`](../../../docs/research/consolidation-provenance.md)
- [`.agents/archive/F12/evidence/f12-abort-findings.md`](../../../.agents/archive/F12/evidence/f12-abort-findings.md)

## Acceptance Clauses

- **U5-C1**: 意图质量与多方能力组合：从普通意图推导复合质量契约；经实时探针支持多智能节点、专业工具与执行设施共同满足准入，缺失诚实阻断/降级。验收标准：在真实交互/视觉与性能/并发或模型服务场景中，不预告工具/Profile 形成适用验收；至少 1 例跨节点能力组合准入通过、1 例缺必需能力或断交接被拒绝；简单 CLI 不被强加无关仪式；明确归因 Forge 组合准入与探针贡献而非仅工具本身可用（并支持立项直接继承权威义务与 `goal_obligation_digest`，防止转述弱化）。
- **U5-C2**: 真实观察改进、统一可信证据与离线来源锚点：专业能力贯穿全周期；基于原始观察自主发现并改进收敛；统一本地/外部大制品双期校验；离线发行具带外可信来源。验收标准：真实宿主（Agateon/Recteon）完成未预告缺陷的“观察→自主发现→修改→可比重验→独立复核”闭环（交互/视觉 + 动态/性能或模型行为各 ≥1 例）；验收期外部制品篡改/过期/不可读/错环境拒绝放行，归档期不因临时制品过期误报；`install.sh --expected-sha` / 带外摘要拒绝脏源与篡改元数据（含修复 `.tmp/` 下父 `.git` 穿透）并保持区分性回归。
- **U5-C3**: 统一状态、动态依赖与有界多目标协同：统一状态模型零双重状态；支持单 Goal 多工作包并行、多独立 Goal 与共享上层目标接续；成果依赖合法早释/失效冻结，受限时自然串行。验收标准：从 `v0.4.8` 一次性平滑迁移无双态；单 Goal 内 ≥2 真实隔离 Worker 时间重叠执行，第 3 个依赖其核实成果；未确认/失效成果拒绝早释；同任务并发认领仅 1 成功；单 Harness/高耦合自然降级串行；多独立 Goal 与共享上层目标（`umbrella_ref`）自动接续与顶层验收。
- **U5-C4**: 权威事务活性、冲突处置与防夹带发布：每工作单元 Lease + `verification_input_digest` 等价核验 + 自适应熔断；确定性与语义冲突分级处置；严禁夹带未验收 Goal 发布。验收标准：注入验证期无关协调提交、相关产品/契约漂移、连续竞争、旧 `lease_epoch`、确认丢失崩溃与撤权：证明有限公平推进、无状态丢失/重复合流、漂移拒绝复用；捕获“不相交文件但共享契约冲突”；共享分支夹带未验收 Goal 发布被拒绝（`UNACCEPTED_GOAL_PIGGYBACK`）；验证自适应熔断放行真实多轮进展并快速拦截重复同因失败。
- **U5-C5**: 确定性资产沉淀与持续演进：将高智能发现的真实反例与对照判据沉淀为宿主原生低成本回归资产，按四层阶梯验证采纳并隔离宿主数据域。验收标准：至少 1 项独立智能发现的真实反例经合法流程沉淀为宿主原生具区分性确定性测试，后续 CI 零模型成本复测；采纳/精简不引入全局回归；未核实日志不直接晋升为规则或训练标签。
- **U5-C6**: 真实宿主归因经济性、平滑升级与自举收敛：保持最小安装与平台中立兼容（含精简清晰的自然入口与交付契约自说明）；对照实测记录 Forge 机制净收益；完成 Forge 自身受控自举与最终控制器晋升。验收标准：在真实宿主可比任务中对照单 Worker 串行及纯原生路径，诚实记录总时长、关键路径、人工触碰、模型/CI 消耗与质量归因（缺数据标 `UNKNOWN`）；`v0.4.8` 升级/回滚与离线/Bare Git/Gitea/GitHub 零退化；Forge 自身经稳定版控制候选完成 `v0.5.0 -> v0.5.1 -> v0.5.2` 最终晋升。
