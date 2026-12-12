# 受限智能节点与按需专业工程执行：实证研究

日期：2026-12-12。研究基线 v0.4.6（正式 tag e5c44e34a1c134b7e803843da16aa299fea37198，main 7ecaf1f），F10/v0.4.7 正在 dev/auto-dev 维护。本文不是新版本基线、研发授权或运行时规范；不介入 F10，不要求 Agent 加载研究历史。

## 1. 实证与结论

Agateon v0.0.5（61f05d9）独立审计分支 chore/independent-audit-v005：c18ee72 新增三个产品反例，035897a 新增真实模型验收，96f3d69 修正运行依赖。独立读取实际 [Run 48957901029](https://github.com/agateon/agateon/actions/runs/48957901029) / project-tests job 150580110045 日志：Studio 无真实 Harness 仍 PASS 并发布；Dream 不存在的任务仍报告 replayExecuted/claimAllowed/adopted=true；Trigger 无目标仍 triggered=true/modelCalls=1。[Run 48960072137](https://github.com/agateon/agateon/actions/runs/48960072137) / job 150586981021 真实 Qwen3-0.6B GGUF 服务、Agateon cold_start 成功，工作区任务、跨任务复用及重启计划任务被 managed_pi not_probed / MODEL_AUTH_UNVERIFIED 阻断；不能据此判模型执行失败或产品通过。独立审计分支 protocol-gate 同时失败，说明正常研发 gate 不应是隔离实验的成功判据。chore/** 可能匹配宿主 Auto-PR，禁止将其作为通用实验命名约定。

本轮直接实验：[research/runner-evidence-probe](https://github.com/agateon/forge/tree/research/runner-evidence-probe)，commit 14ce2129f0196c7495ac7972a228ec57d7f308f4；仅该分支新增专用 read-only workflow、Python 探针及说明，非合流候选。GitHub Connector 原生 create_tree/create_commit/create_branch/update_ref 完成提交，push 自动触发 [Run 48961941456](https://github.com/agateon/forge/actions/runs/48961941456)，job 150592934476，attempt 1；无需额外长期密钥、无用户中继、未取得或使用研发租约。Runner 真实 Linux/Azure Python 3.14.4；超时上限 5min，临时本地目录，未实际测试网络隔离。没有调用 Auto-PR 或写入权威状态。运行日志中的结构化结果与下载 ZIP 内容一致；Artifact ID 16611322352，848 bytes，7 日保留至 2026-12-19，实际下载后独立 SHA256 核实 ac1d1b77b9bcc79227b790801933f1654365a778f7f003b56fde38cfa7c498b3（与平台元数据及上传日志一致）。证据摘要见下表；产物过期后不应冒充仍可读取，保留不可变实验提交及摘要。

| 条件 | Git HEAD | install exit | source/installed SHA256 |
| --- | --- | --- | --- |
| 干净正式 release checkout | e5c44e3 | 0 | 1b77c7e457f2a6df16b18a65e3739afa019591b5475b8c27e79aefdbea3f5daf |
| runtime/TEMPLATES.md 追加无害实验注释 | e5c44e3 | 0 | 286f299991ae1bb7cc0c84ce12a323e354d587206cd89349d498e42a9277208e |

两个安装均报告 version=0.4.6, sha=e5c44e3, offline=True, assets=19。DIRTY_SOURCE_ACCEPTED：--expected-sha 绑定 HEAD，不绑定实际安装字节；后者确实改变了宿主安装文件。非攻击演示、未改真实项目安装、未验证恶意宿主威胁。建议另记安装来源一致性缺口，修复时复用可信发行树/实际内容校验，不新建签名基础设施；不擅自扩大 F10。

实验 Run SUCCESS 只代表实验执行完毕，工程观察是缺陷；Agateon Run FAIL 中有有效反例和环境阻断。不能将 CI 状态机械等同于工程裁决。两案例证明原生设施已能为受限节点提供实际专业工程能力；尚未测出 Forge 封装收益。

## 2. 架构裁决：不是新远程执行系统

v6 已确立 Forge 工程控制、Harness 智能、宿主真实执行与可信事务边界。专业工程执行环境（Shell、浏览器、编译、实验、实际模型）属于宿主能力，不是新增 Harness 或必须有身份/租约的节点。可与 Harness 同处环境，或按需合法委托已有 Runner。智能设计实验、分析及专业裁决；原生设施负责执行、资源、隔离及实际结果；Forge 只在工程相关性、授权、身份绑定、证据归集、接续及权威晋升确有缺口时补齐。

区分三类工程语义，而非三套任务系统：
- 隔离探索：有明确项目/问题/基线/执行授权与资源上限，可在 Goal 内外发生；不修改权威状态，不占研发写租约，不进入 Auto-PR/发布。可并行观察，不等于并行研发。
- 权威候选：复用现有 Goal/Task/Lease/CAS/Fencing、Driver–Worker 交付及实际门禁。隔离实验成果仅作为输入/证据，改变产品或状态需现有合法流程。
- 可信事务：仅适用明确授权的权威控制动作，复用现有 Connector 3D 与低权限验证/高权限应用；不运行不可信实验脚本，不将日志/产物解释为指令。

默认本机原生工具优先；缺实际能力才选现有远端 Runner。不同环境的调用方向、使用许可及信任域必须真实探测；不得把受限平台审批移交他处绕过，不把 Runner 变成通用远程 Shell/云计算平台。不引入第二 FSM、独立实验任务系统、默认队列/常驻服务或通用适配器框架。

## 3. 最小执行闭环与证据

```mermaid
flowchart TD
 A[工程问题与基线] --> B[Agent 设计实验]
 B --> C[最小合法交接]
 C --> D[原生执行设施]
 D --> E[实际观察与产物]
 E --> F[专业评价与接续]
 F -->|仅研究| G[研究证据]
 F -->|需要正式变更| H[既有 Goal 与可信门禁]
```

复用 Git 不可变实验提交、原生事件/运行 ID/attempt、Logs/Artifacts/Checks 及现有证据引用。最小足够身份：项目/实例、被测 baseline/candidate、实验材料 commit、实际命令/环境、授权范围、run/job/attempt、结果定位及摘要、时间/资源边界；工程观察与裁决区分。Runner 完成不等于测试通过，测试通过不等于正式验收；未执行、排队、权限/环境阻断、超时/结果未知、实际失败分开记，复用现有 OBSERVED/BLOCKED/NOT_RUN、PASS/FAIL/UNKNOWN 等语义，不新设 FSM。研究证据可存在普通研究记录，Goal 内正式证据才由权威事务纳入。Artifact digest 证明传输一致性，不证明执行真实性、独立性或授权；可信来源须结合实际 workflow/ref、run/attempt、候选和运行权限；日志和输出不自动授予写权。

跨会话接续的最小验证已完成“不可变提交→原生 Run→日志→下载文件→本地重算 hash”，不需要原会话保留 Runner。仍未跨真实独立会话实测；后续可由另一个 Agent 仅根据研究记录及链接恢复，过期/丢失时明确 UNKNOWN，不虚构产物。提交确认不明先查 ref/run，不盲目重复触发；仅在有合法能力时取消/重试，限制次数和资源。提交前无合法交接通道时不能恢复未持久化内容。

## 4. 现有能力与最小差距

| 环节 | 已有 | 真实差距/取舍 |
| --- | --- | --- |
| 隔离提交与触发 | Git Connector 原生，已实测 | 采用明确非自动合流、非权威 staging 的合法实验入口；不强制改生产 CI |
| Runner | Actions 原生，已实测 | 可复用现有项目工作流；若必须新增，优先受控专用模板及实际能力探测 |
| 回收证据 | Connector 原生 job logs/artifact list/download 已实测 | 最小持久化绑定和跨会话恢复，避免用户搬运；不自建 artifact store |
| 智能裁决 | Harness 原生 | 分清实验完成与产品裁决，保留真实失败/未知 |
| 权威晋升 | v6/F9/F10 既有机制 | 只在正式采用时复用，不把实验产物直接交给高权限写回 |
| 安全与资源 | 原生 permissions/timeout/隔离/额度 | 核实真实权限、事件和环境；不共享低信任缓存/秘密给高权限流程 |

本轮原生路径：一次原子 Git 提交（create_tree + create_commit + create_branch + update_ref 四个连接器动作，包含安全初始分支建立），自动触发，一次运行，查运行/Job、读日志、列出及下载 artifact，重算 SHA256，无人工中继。数字是本次观察，不是一般最优指标。Forge 辅助对照尚未实现；不得宣称节省百分比。下一次只需选一个真实项目独立审计，比较直接原生路径与最薄 Forge 辅助：提交/触发/回收操作数、等待和计算时间、人工触碰、错误归类、独立接续及证据质量。若原生路径已足够，优先只保留 Skill 指引/现有证据引用，不新增运行代码；若确有重复问题，先收敛现有入口和工具，必要时才开发小增量。

## 5. 平台、资源与安全

GitHub Actions 合法用途为项目软件开发测试等，不能作为无关计算平台；托管 Job 上限 6h，但专项实验应给更小实际预算/超时，按套餐与仓库实际额度/并发/存储计费，不能推断免费。默认低权限、无额外长期密钥、checkout 不持久化凭据、无发布/部署秘密；实验 workflow 应由明确授权的受控入口定义，不允许普通产物触发高权限代码执行。原生 GITHUB_TOKEN 事件递归有限，不能假设 push 一定触发；真实探测。共享缓存不是证据存储，低信任可写缓存不得流入高权限执行。现有实验 workflow 仅用于本研究分支，未做生产模板安全审计。

GitLab CI 有 pipeline trigger/runner/job artifacts；Gitea Actions/act_runner 有原生执行与制品，但具体版本事件、权限、离线镜像/外联规则须实测；本机/LAN 可直接复用现有进程/容器及文件证据。统一身份/授权/观察语义，不统一各平台功能交集，不强制每个环境远程执行。本轮仅实际 GitHub Runner，未实测其他 CI Runner、真实浏览器、独立会话接管、配额耗尽、取消或审批挂起。

参考官方资料：[GitHub Actions 使用条款](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features)、[限制](https://docs.github.com/en/actions/reference/limits)、[GITHUB_TOKEN](https://docs.github.com/en/actions/concepts/security/github_token)、[安全使用](https://docs.github.com/en/actions/reference/security/secure-use)、[制品](https://docs.github.com/en/actions/tutorials/store-and-share-data)、[缓存](https://docs.github.com/en/actions/concepts/workflows-and-actions/dependency-caching)、[GitLab triggers](https://docs.gitlab.com/ci/triggers/)、[GitLab artifacts](https://docs.gitlab.com/ci/jobs/job_artifacts/)、[Gitea act_runner](https://docs.gitea.com/1.26/usage/actions/act-runner/)。

## 6. 演进安排（研究建议，不是立项）

不预设版本。先保持 F10 收口，独立研究不干扰其分支/事务；将安装身份实证交维护队列按优先级裁决。优先把已可用原生方式、证据边界与隔离入口沉淀为轻量使用实践；真实使用证明重复操作/接续成本后，才考虑收敛进入 Forge 运行路径。v0.5 协同并行可以利用隔离实验但不得将其变成并行权威写入；v0.6 专业能力组合可以利用真实外部执行而不必自建 Runner。既有 v6/P/D 基线不修改，无新义务或正式 Goal。
