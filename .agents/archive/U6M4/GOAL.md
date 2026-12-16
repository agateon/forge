# Goal U6M4: Forge v0.5.6：证据义务真实关联收口、会话复用实证与证据等级校准

- **Goal Obligation Digest**: `68329fcdda4a68be1c3526253e0152cd8f8dd3df6a1a5808bf9263e8404f8992`

## Acceptance Clauses

- **U6M4-C1**: 收口证据与义务真实关联：修复 proto.py _has_non_hygiene_supporting_verify_receipt 使其严格核验支持回执对应任务与当前义务（TASKS.yaml clauses / ACCEPTANCE.json refines）的真实关联，阻断无关产品回执替代当前义务；移除基于自然语言关键词表判断验收义务性质的逻辑，优先依赖现有任务-义务结构化关联与独立评审专业判断。
- **U6M4-C2**: 收口会话生命周期与 Harness 原生复用/接续：消除 SKILL.md Priority 2 强制每切片新建 fresh SubAgent 与 session_policy 允许同角色实施复用的矛盾，对齐 gemini-task-sandbox.md 与 PROTOCOL.md，并在真实 Harness 中实际验证同角色 IMPLEMENT 会话复用接续与 T001/REVIEW/T998/T999 独立新会话边界，同时补充 forge-loop.sh 多切片有界续跑回归测试。
- **U6M4-C3**: 准确校准证据等级与真实宿主观察边界并完成 v0.5.6 最小维护发布：在 RELEASE-ACCEPTANCE.md 与 docs/research/README.md 区分定向复审回放、无提示自主发现、完整研发闭环与对照实验，完成 VERSION=0.5.6、CHANGELOG.md、活跃文档、控制器同步、TRUSTED_CONTROLLER_SHA、live Gitea 零活跃跳过全量回归、独立裁决与在线 CI 全绿发布（保留 v0.5.3/v0.5.4/v0.5.5 标签与 .agents/archive/** 零改动）。

## Anti-Goals

- 不重新开展 U6M3，不修改 v0.5.5 正式标签或 .agents/archive/** 历史证据
- 不新增语义分类器、平行验收体系或复杂调度器
- 不修改 runtime/scripts/forge_lib/coordination.py 或 docs/research/v0.5-unified-product-architecture.md
- 不把强化专业提示词等同于实际智能能力提升，不扩大人工评测负担
