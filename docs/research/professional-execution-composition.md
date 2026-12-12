# 专业工程能力组合：跨执行环境研究与演进裁决

2026-12-12；基于 v0.4.6 / v6、P v3、D v2 与 [真实 Runner 实证](on-demand-engineering-execution.md)。F10 正在维护，本文不授权实施、不预占版本、不修改正式基线。不是新增运行时必读规范。

## 1. 核心发现：从执行位置转向成果可观察性

前轮真实 GitHub Runner 证明受限智能节点能完成合法实验并回收结果；Agateon 审计证明可独立设计反例、启动真实模型服务。真正增量不是远程 shell，而是让工程活动能够访问满足实际成果质量的执行、观察、评价能力。即便完整本机 Harness，也可能缺目标 OS、浏览器、GPU、负载、设备、真实部署环境。不能以品牌或工具名推断能力。

D v2 §3 已明确需求→发现→配置→实际验证可用、执行/观察/评价分离、专业能力贯穿工程全过程；P v3 §3/4 已包含只读并行、环境前置和成果依赖；v6 已包含异构环境和可信事务。因此不另立产品方向或新增义务，而将 Runner 实证作为既有架构的具体载体，研究三者如何以最小代价形成统一闭环。

## 2. 外部技术的机制对照与边界

| 技术/原理 | 可复用或借鉴 | Forge 不承担 |
| --- | --- | --- |
| Dagger functions、typed artifacts、sandbox/cache/remote engine | 已有 Dagger 项目可直接调用专业函数，返回容器、文件、测试报告等；本地/远端一致入口 | 容器引擎、全局执行 DAG、SDK 和函数市场 |
| Bazel REAPI Action/Command/InputRoot digest、ActionResult | 实际输入身份与执行结果绑定，区分确定性可复用工作与真实新观测 | 通用 CAS 存储/远程构建集群 |
| MCP Tasks extension | 能力协商后返回长操作句柄，恢复状态/获取结果；优先 Harness 已支持的原生工具 | 新 RPC/task server、强制 MCP；不能假设所有客户端支持 |
| GitHub Actions reusable workflows/Artifacts | 宿主已有工作流、受控事件及原生运行标识；按需独立实验 | 通用云计算、第二调度器 |
| SLSA provenance | 内容摘要不同于来源可信性；绑定实际 builder、输入、制品 | 自建签名和供应链基础设施 |

参考官方：[Dagger introduction](https://docs.dagger.io/getting-started/introduction/)、[remote execution](https://dagger.io/changelog/remote-execution/)、[Bazel REAPI](https://github.com/bazelbuild/remote-apis/blob/main/build/bazel/remote/execution/v2/remote_execution.proto)、[MCP Tasks](https://modelcontextprotocol.github.io/ext-tasks/)、[GitHub reusable workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)、[GitHub secure use](https://docs.github.com/en/actions/reference/security/secure-use)、[SLSA build provenance](https://github.com/slsa-framework/slsa/blob/main/spec/build-provenance.md)。本轮为文档机制比较，不宣称实际部署或性能对照。Dagger 官方当前资料含 1.0 beta，选用前核实版本、许可证、部署/认证成本。MCP Tasks 需实际客户端及服务端协商，不是 ChatGPT Connector 已支持的承诺。

## 3. 从能力组合到专业工程闭环

```mermaid
flowchart TD
 A[用户真实目标与质量属性] --> B[Agent 判断需要观察的事实]
 B --> C{本机原生能力足够?}
 C -->|是| D[原生工具直接执行]
 C -->|否| E[获授权的已有执行环境]
 E --> D
 D --> F[实际成果及原始观察]
 F --> G[专业评价和确定性判断]
 G -->|发现实质缺口| B
 G -->|足够| H[现有证据与候选交付]
```

优先以项目已有工程命令、工具或专业函数为能力入口，而非为每次实验创建全新 CI 工作流。Agent 表达所需专业活动及目标条件，程序/宿主承担可确定的提交、触发、查询、下载、身份校验；Agent 负责实验设计、解释和裁决。能力选择基于实际可用授权、目标环境、资源、数据位置、结果可读取性及成本；未知先探针，不要求用户配置完整能力矩阵。多个能力可以协同但不默认分布式：本地开发、远端目标环境运行、独立上下文评价只是可能组合。

新启发 A：工程观察是第一类交付输入，而不是 CI 日志附件。实际浏览器 trace、截图、负载测量、运行结果能进入下一轮设计诊断，不必等待 T999。具体证据引用沿 D v2，不将每次观察写入权威 TASKS 或新建台账。

新启发 B：区分计算复用与工程证据复用。构建、依赖等确定性工作可以使用原生缓存；针对特定环境、时间、随机输入、用户体验或模型行为的真实观测不得仅凭缓存命中宣布已重新观察。候选内容、验证程序、目标环境、实际义务和独立性均须仍适用，未知则重新验证。沿 P §5.2 既有证据等价语义，不发明全局缓存。

新启发 C：运行句柄可以让认知连续性更自然。保存已合法触发的 provider/repo/commit/run/attempt 及所需结果位置，之后的 Agent 从工程事实继续，而不是依赖原 Agent 等待或用户转贴日志。原生异步工具可用就直接利用；GitHub Run ID 已够，不为统一而包一层新任务服务。原生运行身份是外部事实，不是 Forge 任务状态或租约。

## 4. 成果价值与演进决策

| 真实场景 | 应证明的成果 | 适用原有设计 |
| --- | --- | --- |
| 独立审计 | 新鲜上下文设计真实反例；实际观察区分产品缺陷与环境阻断；回收原始证据 | v6 / Q |
| Web 交互/视觉 | 实际启动产品、操作/截图/trace、自主发现并修复实质体验问题、可比重验 | D-C2–C4 |
| 构建/兼容性 | 真实目标环境运行，区分缓存/新观察，精确候选绑定 | I / D |
| 多节点探索 | 不占权威写租约的独立实验，成果可接续而不误释放正式依赖 | P-C3/C4 |
| 受限智能节点 | 减少合法交接与结果回收的人工负担，不要求学多套接口 | I-C4 / D-C5 |

最小下一实验建议：选择 Recteon 或 Agateon 实际交互缺口，复用项目现有浏览器工具或原生 CI；不预告缺陷/修法，Agent 实际观察后形成改进建议或隔离候选，真实重新观察，同一目标条件下独立复核。对照直接使用 Connector 与最薄辅助（可先由现有 Skill/已有工具完成），记录实际人工触碰、调用数、运行时间、失败诊断和是否有效完成。无需额外模型订阅、无需几十任务 benchmark。若无图像读取能力、无真实产品环境或授权，记录阻断，不将 DOM/测试绿替代视觉裁决。此为建议，不是已运行实验。

不把前轮实证升级为 Forge 自动能力：已证实原生 Runner 可行、证据可获取，尚未测得 Forge 自动路由或编排收益。优先使用已有宿主能力，只有反复出现的实际缺口才收敛到现有 Driver、Skill、Evidence；禁止通用远程 Shell、新执行队列/第二 FSM、中央能力注册、强制 Dagger/MCP 或新义务编号。v0.5 仍聚焦并行权威研发；v0.6 仍聚焦专业能力及真实成果闭环。隔离实验可现在使用，不是后续版本的发布前置。最终是否形成独立小版本由真实使用证据决定。
