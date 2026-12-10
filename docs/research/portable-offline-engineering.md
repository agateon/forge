# Forge — 托管平台中立与内网/离线自主工程（v0.4.x 后续候选 v1）

- 版本安排：建议在 v0.4.0 收敛之后、v0.5 大规模并行架构之前建立基础能力；可与 v0.4.x 认知/资产收敛共享成果，但是否同一发行由实际规模决定，不预占版本。
- 基于正式 v0.4 产品基线和 F4 候选 fdf5092（2026-12-10），继承 [工程认知与资产收敛](v0.4x-engineering-cognition.md)；不改变活动 F4，不宣称已交付。
- 状态：研究候选，待独立评审、真实环境验证及实施授权。

## 1. 产品原理

**Git-first 不等于 GitHub-first；互联网不是软件工程必需前置，实际智能与运行能力才是。** Forge 应能在具有合法 Git 工作区、足够 Harness 与验证环境时完成专业研发。Git 是权威工程事实载体；托管、输入协作、CI、制品存储、模型服务、触发和发行来源是可组合基础设施。保持默认使用简单，不要求用户为离线或换托管厂商部署 Forge 专用服务器。

当前源码事实：Native Git 的状态/历史校验原则上与厂商无关；templates/install.sh 已支持 --source-dir 和 repo URL 等选项，但默认从 github.com/raw.githubusercontent.com 获取；--repo-url 不证明任意托管 raw URL 可用。proto.py _parse_github_origin_slug、_github_api_get_page、_fetch_github_inputs、_write_github_comment 依赖 GitHub slug/API/gh；config_policy.py 有 github_enabled/github_repo，输入类型含 github_issue/pr_review；CI/Auto-PR 依赖 .github workflows、GitHub Actions、refs/pull/*/merge、gh、GitHub token；Connector 3D 依赖 GitHub 特定能力。现有本地安装路径和文件 feed/sink 是可复用基础，不代表真实无公网交付已经完成。

## 2. 使用场景与诚实能力分层

| 场景 | 基础设施 | 可实现边界 |
| --- | --- | --- |
| 公网 GitHub | 现有托管/CI/Harness | 保留完整现有能力及用户体验 |
| 公网其他 Git 托管 | Gitee、GitLab 等；已授权 Harness | Native Git 通用；Issue/Review/CI/合流取决于实测适配 |
| 内网托管 | Gitea、Forgejo、GitLab Self-Managed、企业 Gitee 或任意内部 Git 服务 | 内网 Git、Runner、模型/工具及制品可用时完成真实闭环；不能依赖公网 fallback |
| 无托管 Git 服务 | 本地或 LAN 文件/SSH bare repo，宿主本地验证/交付 | 不需要 PR/Issue 站点；必须有等价可信验收与受控 refs 更新 |
| 完全断网的单机 | 本地 Git、可离线 Harness/模型、依赖、工具与真实目标环境 | 可在单机完成授权范围内工程；不承诺公网情报或云模型可用 |

私有仓库不等于内网，内网 Git 不等于离线模型。云端模型/Harness 如不能访问内网工作区或离线认证，不能强行使用；本地或内网模型须真实支持任务的工具、上下文、专业观测和独立验证，性能及质量不足如实受阻。内网项目不默认向公网模型或工具发送源码。网络边界由用户/组织权限及实际隔离决定，不因 Forge 配置自动授予外联。

## 3. 薄能力边界，不再造 Git 托管平台

```mermaid
flowchart TD
 U[用户意图 / 授权 / 网络约束] --> F[Forge 统一工程核心]
 F --> G[Git 原生读写与权威 CAS]
 F --> S[可选协作来源/反馈适配]
 F --> C[可信验证/集成/发布能力]
 F --> H[Harness / 模型 / 专业工具]
 G --> R[公网 Git / 内网 Git / 本地权威 repo]
 S --> P[GitHub / Gitee / GitLab / Gitea / 文件输入]
 C --> V[宿主 CI / 本地受信任 Runner / 原生保护]
 H --> M[获授权云端或内网/本地执行]
```

以上是职责边界，不要求五套插件或接口类。优先从当前模块提取实际 GitHub 耦合点，按需形成薄 adapter。运行 driver、Harness、Git transport、托管 provider、验证/发布 backend、安装来源、网络策略相互独立，不能因 adapter=local-cli 就推断 GitHub 或公网可用。Git remote 的主机/仓库身份来自实际配置/探针，不仅从 owner/repo 推断；多 remote 时明确权威 remote，禁止发现失败后向另一厂商或公网错误回写。默认自然发现已有宿主设施；有歧义仅在涉及实际写入目标时核实，不要求普通用户填大量字段。现有 GitHub 配置/命令兼容或有明确迁移。

### 3.1 原生 Git 权威与本地交付

Native Git 优先支持 HTTPS/SSH/file 等 Git 已支持的运输，兼容非 GitHub 地址、内部证书/原生凭据，不读取或拼装私有 token，不禁用 TLS/SSH 校验。远端 Git 仍须真实原子 ref 更新、非强推 expected-head 竞争、Fencing 及权威状态确认。不同 provider 的分支保护和候选 CI 语义须实测，不把名称相同的 API 当等价。

无托管 PR 的本地/bare repo 场景：验证受控候选及历史、由独立受信任会话/Runner 使用固定控制器与项目原生真实测试，绑定候选/基线/证据；通过受控集成事务更新权威目标 ref，回读确认。可复用 bare receive hooks、原生 Git expected-old update-ref、宿主已有保护；禁止无保护任意直推 default、force、仅本地文件写入即宣称交付。现有“禁止直接推默认分支”仍适用于普通 Worker；无 PR 的等价正式合流机制需明确设计、独立审核和负例验收，不能用普通 push 偷换。若目标环境不能隔离可信验证者或保护权威 ref，仅能输出候选，明确不具备自动正式发布资格。无需部署数据库或专用服务。本地唯一工作区也须验证真实独占及恢复；不将 local-only 配置当并发保障，沿用 K-C4 有界协调器原则。

### 3.2 协作与交付适配

统一输入/回写的最小语义：provider+实例+仓库+稳定对象 ID、实际修订、原件引用、候选身份、授权及处置/待回写；复用既有去重、游标、内容修订、真实结果、幂等对账及反劫持。GitHub 作为既有实现，不要求一开始覆盖所有厂商 API；支持没有 Issue/Review 服务的自然目标、设计/路线图、授权本地文件 feed/sink。缺少 PR 不代表无需独立评审；缺少云 CI 不代表无需真实测试。

托管 provider 仅声明真实可用能力（读取、事件、候选 PR/MR、CI、保护/合流、回写等）；选择最小所需能力，不把缺失可选特性当整个项目不可研发。候选验证/集成适配输出精确 head/base/tree、必要检查及来源、真实合流/发布状态；不同 PR preview 语义必须核实。GitHub 专属 refs/pull/*/merge 与 GitHub Connector 不得泄入通用决策；Gitea Actions 类似但非完全等价。已有项目 CI 优先复用；内网 Runner 可执行项目原生验证和可信 Forge 门禁。禁止在无公网场景自动安装远端 action、下载包或调用 github.com。

### 3.3 安装、更新和离线发行

复用现有 manifest、installer、稳定版控制器和原子替换/回滚。正式发行应可作为完整可验证本地源码 checkout/Git bundle 或发行包导入，也可来自内网镜像；安装只读取该选定可信版本的完整资产，不请求公网。记录版本、不可变 Git 身份、manifest 和资产摘要，预先通过可信渠道取得期望摘要或签名/可信发布引用；包内自报 hash 只证明一致性，不证明来源可信。缺资产、错误版本或不可信来源失败停止；不得自动改为 main/公网获取。Git bundle 传输版本对象，不包含模型、依赖、LFS 外部对象、工具或证书；离线准备清单必须明确实际所需。

离线环境中的项目 SDK、模型权重、Harness、包依赖、浏览器/GPU 工具、CI actions、LFS/制品、许可证和目标服务由宿主预装或使用经批准的内网镜像/缓存。Forge 负责识别并探测真实缺口，不打包所有工具链、不建设全套制品仓/模型平台、不默认自动联网补齐。研究采用本地源码/版本资料/内网知识与实验，记录时效和未核实事实；禁止为了“最新”自动突破网络边界。实际外联限制由宿主网络/沙箱保障，Forge 不宣称自身配置能阻断任意工具外联。

### 3.4 断网、恢复与人工边界

完全断网与暂时网络故障区分。已授权内网/本地模式可继续真实工程；公网模式失联不可把本地完成当远端交付或无工作。候选隔离保留，恢复后重核授权/head/lease/证据；不自动双向同步两个权威 repo、不盲 rebase/force。离线导入/导出需明确用户或组织批准及目标，禁止自动向公网回传内部成果。证据存储应在可访问的授权边界，验证者有真实读能力；不依赖公网 artifact URL。

## 4. 候选产品义务与最小验收

| ID | 产品结果 | 真环境验收 |
| --- | --- | --- |
| I-C1 平台中立内核 | 非 GitHub Native Git 可完成目标、研发、评审、验收、交付、归档 | 实际本地 bare 或内网 SSH/HTTPS Git；并发/旧租约、保护 ref、候选与历史门禁负例；保留 GitHub 回归 |
| I-C2 可选协作与可信发布 | 统一来源/回写及候选验证契约；PR/CI 厂商能力不强制 | 至少一个真实非 GitHub 托管实例（首选可自部署 Gitea/Forgejo 或现有 GitLab/Gitee）完整 Issue/Review/真实候选检查/受控合流与回写；无 PR 本地交付独立验证；未验证其他厂商不宣称正式支持 |
| I-C3 内网/离线安装与执行 | 不需要公网即可从可信本地发行或内部镜像安装/升级/恢复，完成实际研发 | 实际拒绝公网出站（隔离网络/审计），预置授权离线/内网 Harness 和依赖，完成真实宿主小目标及独立评价；实际新装/升级/回滚、缺依赖、错误身份、断网恢复；检查无意外公网调用 |
| I-C4 简洁适配及安全 | 保持自然入口、最小资产、能力真实、网络与授权边界 | 新 Agent 仅普通意图及宿主入口；识别实际 Git/CI/Harness/网络能力，缺项诚实降级，不把云能力假装离线；配置迁移/默认 GitHub 路径不退化 |

真实非 GitHub 参考实例及离线 Harness 在立项早期探针确定；没有则明确受阻，不以模拟验收或纯 Git push 冒充完整协作。优先复用项目现有环境或轻量自托管实例，Gitee/GitLab/Forgejo 后续按真实需求增加适配，不为支持列表而全部开发。一个完整 Goal 统一授权及验收，内部里程碑自动接续；可与 K 基线同版或独立后续小版本，由评审决定，不以版本号削弱目标。此基础设施边界应先于 v0.5 多节点并行正式实现，避免扩大 GitHub 专属耦合。

## 5. 参考与限制

- [Git bundle](https://git-scm.com/docs/git-bundle)：无活动服务端时传输 Git 对象与 refs；不包含工作区和全部外部依赖。
- [Gitea Actions design](https://docs.gitea.com/1.26/usage/actions/design/) 与 [FAQ](https://docs.gitea.com/usage/actions/faq/)：可将 action 来源指向内部实例；PR ref 等语义与 GitHub 不完全一致。
- [Gitea Runner](https://docs.gitea.com/runner/1/)：复用已有自托管 runner，不另建 Forge CI。
- Gitee/GitLab 等实际 API、权限、部署版本及许可需在适配前核实；不宣称已实现。
- 作者自检：Git 与 GitHub 解耦、模型可达性与 Git 可达性分离、无 PR 不降低验收、离线包可信身份、无公网 fallback、现有 GitHub 回归。未实跑非 GitHub、离线 Harness 或独立评审。
