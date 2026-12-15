# Goal U6M3: Forge v0.5.5：专业工程履约与持续智能协作加固

- **Goal Obligation Digest**: `3b70bbe090d0cf6a744fef3412b70430edd0cdc7a46fb8ece30706e132edc5ff`

## Acceptance Clauses

- **U6M3-C1**: 修复 proto.py 发布校验中存在 verify-T998.json 即盲目放宽其他任务候选摘要校验的漏洞，区分卫生/元检查与真实产品验证命令，阻断 RELEASE.json 以纯卫生检查回执替代 REQUIRED TARGET 产品义务，保留保守增量复用而不要求无差别全量重跑，并修正 init-goal 的 T998 默认验证引导。
- **U6M3-C2**: 修复 proto.py worker_prompt 将 ROLE_QUALITY_OBLIGATIONS 截断为标题及原生 Harness 收不到完整 execution_contract 的问题，送达完整专业义务、Goal 原始意图情境、verify_cmd 与阶段专属职责，并在代码与协议文档中深化 T001/IMPLEMENT/REVIEW/T998/T999 真实专业工程履约与独立评价方法要求。
- **U6M3-C3**: 解耦工程切片、租约、角色与原生 Agent 会话生命周期：在 execution_contract 引入 session_policy，支持同角色连续实施切片的会话复用与平台回合/额度边界优雅接续，同时在 T001/REVIEW/T998/T999 评价边界强制独立会话与独立身份，不降低独立评审与可信事务义务。
- **U6M3-C4**: 完成基于 Agateon G11 真实提交与回执的失败机制归因报告、确定性机制回归测试与无答案提示的真实智能缺陷盲测回放验证，并完成 VERSION（0.5.5）、CHANGELOG.md、控制器晋升、live Gitea 零活跃跳过全量回归、独立裁决与在线 CI 全绿正式发布 v0.5.5（保持 v0.5.3/v0.5.4 标签、历史归档与不可变架构规范零改动）。

## Anti-Goals

- NEVER modify docs/research/v0.5-unified-product-architecture.md
- NEVER create a new evaluation engine, cognitive system, complex scheduler, or parallel acceptance system
- NEVER add Agateon-specific ban clauses instead of fixing general Forge engineering mechanisms
- NEVER move historical tags v0.5.3 or v0.5.4 or modify .agents/archive/**
- NEVER use scripted answers to simulate independent intelligent discovery
