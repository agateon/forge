# Adapter 3C：本地 CLI Harness 节点（`platform="local-cli"`，如 OpenCode / Claude Code / Codex）

1. **命令与工具**：允许标准 bash 与 `timeout 300s`；结构化批处理使用对应 Harness 的 JSON 输出模式；代码改动遵守跨轮 `IN_REVIEW`。
2. **工作区与分支（`AUTO` 优先与 §5.6 触发探测）**：运行 `proto.py` 或 `forge-loop.sh` 前必须先切至 `.agents/config.json` 指定的 `integration_branch` 并 `git pull --ff-only`；启用定时/无人值守前先以 `proto.py project-decide --json` 核对 `project_policy`（`explicit_stop`/`authorization_revoked` 永远优先停机），并运行 `proto.py probe-capabilities --json` 诚实核验 §5.6 载体（`AVAILABLE` vs `BLOCKED`）。`forge-loop.sh` 对 `execution_mode=AUTO` 直接执行 `proto.py run-auto --apply` 不唤醒模型，对 `AGENT` 切片通过 `verify-progress` 拦截 `NO_PROGRESS_EXIT_ZERO` 并按 `classify-failure` 分类处置；跨节点接管须使用独立工作区与远端 CAS（Git fencing 不自动保护外部 API 副作用，外部回写须走 `execute-writeback`）。
3. **凭证与只读查询**：复用只读 `gh api` 或无鉴权 `curl` 查锁与 CI；具备本地真实目标环境时，**优先承担 `node_requirement: local_*` 的 L3 端到端验收任务**并回写 `.agents/current/L3-EVIDENCE.md`。
4. **平台特有禁令与隔离**：除全局 `<universal_denylist>`（见 [PROTOCOL.md](../PROTOCOL.md) §2.4）外，严禁触碰宿主机 `~/.ssh`、`~/.aws` 及用户全局应用配置。
