# Goal U6M1: Forge v0.5.3 交付复核针对性收口与真实项目实践

- **Goal Obligation Digest**: `b74117d8650efbefe5c1a426d0a1c9739760a4424c834bbea06d40a223fe7cad`

## Acceptance Clauses

- **U6M1-C1**: forge-loop.sh 与 proto.py 区分调度建议与真实执行，完成有界并发 worktree、DAG artifact_deps、多 Goal 真实驱动闭环与可靠串行降级
- **U6M1-C2**: scoped verification_input_digest 检测跨模块静态导入与共享夹具语义依赖，写域不重叠但存在行为依赖时硬阻断 VERIFICATION_DIGEST_DRIFT
- **U6M1-C3**: 收敛 runtime/TEMPLATES.md 等旧状态路径并同步自托管控制器，按四层证据分类完成真实宿主实践与原生 Harness 诚实对照，通过独立复核与在线 CI
