# Adapter 3B：DSH 本地沙盒（`platform="dsh"`，`target: "new"`）

1. **命令与工具**：允许 `&&`/`|`/`workdir` 与 `timeout 300s`；文本读写优先用原生工具；代码改动须跨轮 `IN_REVIEW`。持续自主推进优先使用 DSH 原生自动化/定时任务；若经 `forge-loop.py`（或薄封装 `forge-loop.sh`）驱动，必须显式设置 `FORGE_HARNESS_CMD`——否则前置探测在认领任何租约前直接以 exit `2` 干净退出（绝不留下 `WAIT_ACTIVE_LEASE`）。
2. **工作区与分支**：进入仓库后第一步先校验并切至 `.agents/config.json` 指定的 `integration_branch`（运行 `python3 .agents/scripts/proto.py project-decide --json` 与 `status`，`explicit_stop`/`authorization_revoked` 永远优先停机），严禁在默认分支上查看或认领任务；可复用 `<WORKSPACE>/<local_tmp_dir>/autodev-repo`（拉取前与解锁后与远端集成分支对齐），单 Goal 置 `completed` 后清理缓存目录。
3. **凭证与只读查询**：保留原 `HOME`，按需传 `GIT_TERMINAL_PROMPT=0 GH_PROMPT_DISABLED=1 TMPDIR=/tmp/work-tmp`；只读 `gh api -H "Accept: application/vnd.github.raw"` 查锁与 CI。
4. **平台特有禁令与隔离**：除全局 `<universal_denylist>`（见 [PROTOCOL.md](../PROTOCOL.md) §2.4）外，严禁 `rm -rf`、`sandbox_permissions` 及触碰宿主机敏感配置目录或系统 Python。
5. **会话续聊边界（v0.5.10 / `U6M8-C3`）**：DSH 无标准化无头 CLI 续聊参数契约，`probe-capabilities` 如实报告 `native_cli_resume: false` 与 `live_binary_verified: false`；请使用 DSH 平台原生会话续接，或在自定义 `FORGE_HARNESS_CMD` 中读取 `FORGE_NATIVE_SESSION_ID`（评估边界自动清空）。

- Multi-signal liveness fallback (`forge_lib/liveness_ops.py`) monitors process-tree/CPU/workspace activity for `FORGE_HARNESS_CMD` (`FORGE_STALL_TIMEOUT`, `FORGE_REPEAT_STALL_THRESHOLD`).
