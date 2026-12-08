# Forge 下一代工程方法研究依据

2026-12-08 · [设计提案](next-generation-engineering-method.md)

## 1. 范围与取证

| 对象 | 固定基线与材料 | 可证明的范围 |
| --- | --- | --- |
| Forge | [ee809a8](https://github.com/agateon/forge/tree/ee809a854361a71f9c04529994eb6838f9f54951) 的协议、剧本、运行脚本、两份回归测试以及 CI 模板 | 当前实现约束与测试边界。文件中的过程要求仍需结合采纳仓库的实际证据 |
| 旧 Agateon | [v0.90.0](https://github.com/agateon/agateon-legacy/tree/v0.90.0)，提交 9e33fbedaa983d4a438229fad8a14b8dc7e08519，含阶段规则、卡片、角色、运行时、工程档案与实测报告 | tag 当时的实现和历史记录。历史案例发生在更早版本，不能反推 v0.90.0 仍含全部缺陷 |
| 新 Agateon | [S1 PR #10](https://github.com/agateon/agateon/pull/10) merge ff1108a2aece0ac487d43b8a62f4220d14058c29，[独立验收 PR #11](https://github.com/agateon/agateon/pull/11) head ac5fb16116a048b1fff86b29a428465793d8a14a | 同一产品的首次交付主张与后续真实验收。两者包含不同代码及环境，补验中修复的问题不能全部当作 #10 同一环境下的失败 |
| 外部证据 | 标准公开页、项目文档、厂商案例和实证研究，详见 §5 | 工程活动的专业依据与候选机制的可行性线索。外部样本不能直接给出 Forge 的成本收益 |

强度依次以可复算源码与提交、可定位的实跑与产物、历史复盘、受限外部样本和待检验假设记录。历史未存原始会话或记录脱敏导致缺口时保留原范围。

## 2. 能力对照

| 工程活动 | 旧 Agateon 的制度与实现 | 既有 Forge 的制度与实现 | 对下一代的意义 |
| --- | --- | --- | --- |
| P0 立项、意图和可行性 | 主 Agent 写 Brief，核实现状、范围、调试环境和风险，明确外部依赖 | Goal 与编号条款、计划、写域、执行环境标签及引导步骤 | 保存意图、限制、现状与环境预检结果。分开表达产品义务和某一节点具备的能力 |
| P1 需求工程 | Analyst 产出 BDD 并由需求角色复核，记录裁剪与范围 | Goal 有契约条款，测试标记连接条款，计划可滚动细化 | 当前通用机制没有独立的需求派生基线和条款改写的影响传播。对有歧义或有跨方义务的需求提供独立校准 |
| P2 架构与设计 | Architect 和领域审查，方案候选、包与领域、UI 影响、可运行门禁与最小探针 | 设计可写入 Goal、任务及 DECISIONS，通用独立评审及可选 L2-Phase 可以检查 | 保留有风险的设计取舍、影响面和可证伪假设。对浏览器、安全、数据迁移等结论要求及早用实际环境证实 |
| P3 验证设计 | Test Designer 从条款衍生用例和红灯，合法裁剪路径受规则约束 | L1 与项目原生测试，契约标记作覆盖信号 | 独立定义预期、失败分支、运行环境与替身边界。只在能鉴别核心回归时追加红灯 |
| P4 实施和同行评审 | Implementer 与按文件、领域映射的评审角色，缺陷回流 | 写域、切片、fail/review 计数，代码、CI 与受保护内容走 fresh IN_REVIEW | 复用当前执行约束。评审按关切和证据组织，按风险决定领域角色、深度及次数 |
| P5 技术验证 | Verifier 执行计划中的命令，记录技术结果和失败 | L1、CI、协议检查。项目也可扩大验证范围 | 固定受测候选、命令、断言及失败摘要。CI 是技术证据的一种来源 |
| P6 使用验收 | Verifier 逐项核实用户条款，接受等价的 P5 证据，保留来源 | T999 L3 要求在真实环境进行最终验收，供 Agent 交付 | 保留语义与环境等价性。关键真实场景缺凭据时仍属未满足 |
| P6.5 独立裁决 | 在 P6→P7 内对验收证据作只读裁决，并在规则中定义条件化跳过 | fresh 评审、L2-Final 与 L3 可形成补充，机械检查看不到身份独立性和真正的验收语义 | 对重大风险单独读取原义务和可信产物。裁决与实施上下文隔离，避免只复述实施结论 |
| P7 全局一致性 | Consistency Reviewer 检查跨阶段偏差、设计缺口与阻断项 | T998 L2-Final、卫生门禁、软硬约束 | 按受影响边界做横向检查与纵向追溯，多轮工作沿途维护，从候选回查最终一致性 |
| P8 发布与演进 | 发布、版本及变更记录、执行限制、部署与债务规则 | PR/CI、归档与 Goal rollover。具体项目可加入发布要求 | 将合入、发布授权、发布后验证及新增债务分别记录，维护可回滚性 |
| 跨会话工程上下文 | 阶段卡和角色包、纳入范围与权威输入、上下游链接、事件账本、退回链路 | GOAL、TASKS、HANDOFF、DECISIONS、PROGRESS、归档与技能渐进披露 | 组合两者，单次派发取相关修订的上下文，长期事实进入权威记录 |
| 跨会话执行与保护 | 阶段工作流和后期 SQLite WAL 单机控制面并存。后者有 Profile、intent 派发、Worktree、独立判定接口与 UNKNOWN 恢复 | 非强推 Git CAS、共享 lease、围栏 token、节点能力要求、定时与连续模式 | 两套运行时均有实用机制。旧版限制文档说明语义复核无默认外部 LLM 后端，Worktree 非 OS 沙箱。Forge 的 Git 围栏只覆盖受控 Git 写入 |

直接查阅 [旧阶段定义](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate/rules/phases.yaml)、[卡片](https://github.com/agateon/agateon-legacy/tree/v0.90.0/agate/phase-cards)、[角色表](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate/rules/roles.yaml)、[派发协议](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate/dispatch-protocol.md)、[领域复核](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate/rules/review-mapping.md)、[运行时限制](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate/LIMITATIONS.md)、[Forge 协议](https://github.com/agateon/forge/blob/ee809a854361a71f9c04529994eb6838f9f54951/.agents/PROTOCOL.md)、[运行器](https://github.com/agateon/forge/blob/ee809a854361a71f9c04529994eb6838f9f54951/.agents/scripts/forge-loop.sh)、[状态机](https://github.com/agateon/forge/blob/ee809a854361a71f9c04529994eb6838f9f54951/.agents/scripts/proto.py)、[卫生检查](https://github.com/agateon/forge/blob/ee809a854361a71f9c04529994eb6838f9f54951/.agents/scripts/hygiene_check.py)、[原有测试](https://github.com/agateon/forge/tree/ee809a854361a71f9c04529994eb6838f9f54951/tests/unit)。

Forge 本身已有最终真实验收和独立评审。结构检测主要覆盖状态、许可变更、条款标记、归档和并发，测试涵盖六节点争抢、围栏、受保护范围、归档记忆与接入。启动器按 CLI 返回码和状态输出继续或退出。这里缺的是软件工程上的语义闭环，尤其是环境阻断与完成状态之间的强约束、条款和候选的版本绑定、以及明确的设计与验证义务。Forge 的宿主项目可以在目前的文档内补足这些活动，通用内核没有为其提供等价保障。

旧版已有前向、回退和暂停，不同活动可裁剪，P1/P2/P4/P5/P6 是不可裁剪的核心。阶段表同时声明代码、仅文档和发布的不同门禁集合。历史效率复核可观测到实际的阶段裁剪，未观察到运行脚本消费这些提交类型配置。派发采用路径与简短回执，配套校验虚假完成、空返回恢复和超时降级。Judge 单独使用白名单和原始证据，限制引入前一位执行者结论。T016 早于这些规则的部分演进，不能用早期违规证明后续规则无效。

## 3. 项目案例和根因

### Agateon S1

| 证据 | 观察 | 解释与边界 |
| --- | --- | --- |
| [#10 的 L3 记录](https://github.com/agateon/agateon/blob/ff1108a2aece0ac487d43b8a62f4220d14058c29/.agents/current/L3-EVIDENCE.md) 与 [合入 PR](https://github.com/agateon/agateon/pull/10) | 21 条在实施台账被接受，G1 已关闭。L3 仍记录 Managed Pi 缺可用真实认证、Codex 执行文件缺失。CI 和替身验收能覆盖已声明路径 | 目标完成与验收证据出现直接冲突。缺前提是已知事实，继续收口属于完成判定失效。即使把评审次数翻倍，只要审的是任务状态或覆盖标记，结果仍可能相同 |
| [#11 的独立验收与 21 项证据](https://github.com/agateon/agateon/blob/ac5fb16116a048b1fff86b29a428465793d8a14a/docs/engineering/evidence/s1/independent/README.md) | 真实安装启动、生产 UI 三尺寸、真实 Pi 与 ChatGPT 登录态 Codex 多轮。补验中修复了独立启动入口、Pi 终态、Codex 登录态识别和后续轮次实际派发四个问题。21 项标记被纠正为 integrated，原 G1 归档，退出门槛继续在 G2 生效 | 证实真实环境提供了原有验证未覆盖的信息。须区分同进程续聊、服务重启后消息持久化与原生会话复用。原生工具、停止、跨 Harness 连续性等仍按 #11 证据的具体限定解释 |
| [Design 0.18 产品设计](https://github.com/agateon/agateon/tree/ff1108a2aece0ac487d43b8a62f4220d14058c29/docs/design-0.18) | 产品安装、原型和双 Harness 目标有既定基线 | 相同候选必须用生产入口和正确环境验证预先声明的义务。现有记录不支持判定所有 21 条均由真实环境证明，也无法隔离某一道阶段评审的反事实效果。#11 作出 S1 未通过且不进 S2 的裁决 |

机制上的最早阻断点是发布资格判定。更早预防点是 P0/P2 验证环境、P3 确定替身边界与真实业务断言。责任归因仍有三个分支：可运行节点调度失配、产品实施缺陷、验收状态规则失配。#10/#11 分别提供证据，不能归结为模型水平或既有协议单一缺陷。

### 旧版对照案例

| 案例与证据 | 已观察 | 取舍 |
| --- | --- | --- |
| [T001 结构化任务](https://github.com/agateon/agateon-legacy/tree/v0.90.0/agate-workspace/archived/tasks/T001-v2.0-structured) | P2 派发单含客观查证、上游、范围、相关输入、角色卡和门禁。P4 有按流独立实施、修复重审和协议对齐评审。P6 存逐条证据与回退快照 | 保留输入导航、输出契约和回退时可定位的历史。在 revision 固定时，可用索引带少量目的相关摘录，减少每次复制完整阶段卡。文件是派发记录代理量，无法还原每次模型调用 |
| [T016 PlantUML](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate-workspace/archived/reviews/agate-postmortem-T016-2026-06-20.md) | P3 三次空返回，主 Agent 接手而未记录重试与降级。P2 初审退回后通过，P7 发现 CSS 阻断并回流。P3 失败派发读七个约 1,917 行的输入并写三类产物 | 保留独立设计及全局评审的价值证据。对空回执做确定性识别与降级记录。输入组织与工作负载均是候选原因，缺子 Agent 内部日志，不能把字数当成因果 |
| [T019 浏览器渲染](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate-workspace/archived/reviews/agate-postmortem-T019-2026-06-23.md) | 57 项测试通过后真实浏览器才反证 CSP 假设。复盘报告 4 次停滞累计 13 小时以上、P5 状态无对应产物、视觉能力缺失仍推进、误写生产数据库 | 最小真实环境实验、等待超时、证据约束和执行环境保护分别解决不同问题。阶段产物齐全与测试全绿都无法覆盖未经验证的浏览器或环境假设 |
| [TPV0104 复盘](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate-workspace/reviews/TPV0104-Agateon-current-state-assessment.md) 及 [独立审查](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate-workspace/reviews/TPV0104-assessment-review.md) | 需求义务没有在设计承载者处执行，P2 有削弱 P1 判据的路径。用字面匹配逐条核对 Then 的尝试有 19/19 误报。独立审查进一步区分白名单设计、退出码归因和发布义务的 WARNING 效力 | 义务由来源和可测试语义确定，关键词代理不足。应让工具验证引用和实跑事实，由有能力的评审判断实际义务是否保持 |
| [TAG0046 度量复核](https://github.com/agateon/agateon-legacy/blob/v0.90.0/agate-workspace/reviews/self-gate-tag0046-efficiency-measurement-20260929.md) 和 [11 月效率报告](https://github.com/agateon/agateon-legacy/blob/v0.90.0/docs/research/agateon-efficiency-measurements-20261112.md) | DSH 样本中，报告定义的 step 时间中模型推理占比中位约 97%，缓存读取量与每步耗时近零相关。不同改动规模组的派发文件均值约 7→20。账本 gate_run 以提交为口径，漏掉上游重试和部分失败。四条降级通道中只有阶段裁剪有机械消费证据 | 推理、工具、等待、重派、返工需分账。比例是样本观察，不能证明阶段或长上下文有害，也不能用低红率抵扣独立评审。三条无消费通道无运行收益证据，暂不移植同样抽象 |

有实物价值的优先项包括可证伪的早期设计实验、独立的需求与设计判断、真实环境验收和全局偏差复核。已经有同效实物时，重复抄录、重复运行完全等价命令或只转述前结论的复审没有新增信息。对于专职多角色、固定派发与每一轮门禁，现有数据支持逐项测量边际收益，保留按风险加深的能力。

## 4. 案例对照推演

以下在已知结局上进行规则推演，用于检查候选方案可表达的约束。下一轮的盲回放才测漏报、误报与时间。

| 时点与当时已知资料 | 既有 Forge 路径 | P0–P8 完整串联 | 本提案预期判定 |
| --- | --- | --- | --- |
| S1 #10 合入前，环境文件已报告 Pi/Codex 阻断 | L3 要求真实验收，实际仍完成 | P6/P6.5 可识别问题，能否阻断取决于门禁与证据绑定 | 两条真实模型义务为 BLOCKED。保留 CI 证据，允许其他可验证工作继续，发布资格不成立 |
| T019 P2 写完前，CSP 假设将决定设计 | 可在切片中安排真实实验，当前依赖执行者识别 | P2 有最小验证活动，当时执行缺失 | 先在隔离浏览器验证影响设计的假设。若未知，保留实验路径和时限 |
| T016 P3 连续空返回 | 有 fail_count，空返回但 exit 0 仍需业务结果判断 | 可重试和暂停，历史未执行 | 空产物没有满足该工程活动，按同原因次数进入诊断或合法切换，实施所有权变更写入历史 |
| TPV0104 的 P2 改写原验收 | 契约覆盖标记本身可继续存在 | 既有义务规则曾执行点错位 | 生成原条款与新译义的差异，原条款保持权威，变更接受后才能使下游证据重新生效 |
| 已验证的低风险文案修订 | 任务和 CI 即可覆盖 | 可裁剪部分阶段，仍需明确多个活动 | 现有需求、设计、预期结果沿用，由合并产物证明影响范围和最小回归 |

## 5. 外部研究与反证

| 来源 | 对设计的支持 | 外推限制 |
| --- | --- | --- |
| [ISO/IEC/IEEE 12207:2026](https://www.iso.org/standard/90219.html)、[29148:2018](https://www.iso.org/standard/72089.html)、[NASA Systems Engineering Handbook](https://www.nasa.gov/reference/2-0-fundamentals-of-systems-engineering/) | 生命周期过程可并行、迭代与递归。需求来源、追溯及技术验证和预期用途验收是不同工程责任 | 依据标准公开说明和 NASA 指南。Forge 采用活动思想，不据此宣称符合完整标准或需要一套航天式交付包 |
| [敏捷宣言原则](https://agilemanifesto.org/principles.html) | 交付可工作的软件、以反馈修订需求、持续关注技术和设计质量 | 原则不提供可直接运行的 Agent 证据协议 |
| [GitHub Spec Kit](https://github.github.com/spec-kit/) | 规范、计划、任务及交叉分析可复用，提供制品驱动的实际方案 | 工具和工作流展示不足以证明生产目标达成，也没有给出 Forge 人工成本的对照 |
| [OpenAI Harness Engineering](https://openai.com/index/harness-engineering/) | 内部应用案例表明可读仓库、有界架构、可执行 UI 与可观测性会提升 Agent 输入和反馈质量 | 单团队内部叙述和估计，缺等价对照，不能把速度或规模移植到 Forge |
| [Anthropic 长程 Agent](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)、[上下文工程](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)、[长程应用 Harness 实验](https://www.anthropic.com/research/harness-design-long-running-apps) | 环境初始化、留下可回到的 Git 状态、全面功能清单、实际浏览器复核能改善长程工作。在其应用中加入 evaluator 取得改善，随模型变化又能精简部分交互 | 厂商应用和特定模型，部分质量判断仍来自定义好的评估口径。支持检验是否合并活动，尚无依据移除产品验收与高风险独立裁决 |
| [METR 开源开发者 RCT](https://metr.org/blog/2025-07-10-early-2025-ai-experienced-os-dev-study/)、[后续实验说明](https://metr.org/blog/2026-02-24-uplift-update/)、[任务时长研究](https://arxiv.org/abs/2503.14499) | 较早样本熟悉代码库的开发者使用 AI 实际慢约 19%。后续报告指出招募偏差。任务时长曲线能为试点任务规模提供参考 | 指标是部分任务的成功概率或开发者耗时，研究没有验证同一模型完成长程产品目标、可接替独立评审或节省总人工注意力 |

有限证据支持模型承担多种工程角色，也支持清晰可见的工程工件帮助模型。尚无对 Forge 的直接证据支持跨风险普遍取消某个活动、将一次自审当作独立复核、或断言固定阶段一定较贵。设计的关键假设和裁决条件见 [提案 §7](next-generation-engineering-method.md#7-实证路线与决策门槛)。
