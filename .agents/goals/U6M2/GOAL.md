# Goal U6M2: Forge v0.5.4 正式发布收口与并行 Driver 契约加固

- **Goal Obligation Digest**: `0b58244e09a7ca0a7cd7cb875d07e7796825a4d8ba66a6b8f11ff7eef574d865`

## Acceptance Clauses

- **U6M2-C1**: 并行 Driver 路径与既有 Driver–Worker 执行契约、真实验证、独立评审及可信结算义务完全一致，禁止并行 Worker 通过直接修改 TASKS.yaml/PROGRESS.jsonl/状态文件、直接提交代码或空返退出码 0 绕过正式验收
- **U6M2-C2**: 并行路径补齐无进展退出（NO_PROGRESS_EXIT_ZERO）、原生 Harness 统一超时、中断子进程终止与 worktree 清理、失败/超时/中断后的单元租约释放恢复（release-unit）及失败分类处理，保持验证复用保守边界不扩张
- **U6M2-C3**: 完成 VERSION（0.5.4）、CHANGELOG.md、发行引用收敛、控制器晋升与 TRUSTED_CONTROLLER_SHA 固定、live Gitea 零活跃跳过全量回归与在线 CI 全绿，保持历史验收记录真实且不移动既有 v0.5.3 标签
