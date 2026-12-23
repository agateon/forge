# Adapter 3B：DSH 本地沙盒（`platform="dsh"`，`target: "new"`）

1. **命令与工具**：允许 `&&`/`|`/`workdir` 与 `timeout 300s`；文本读写优先用原生工具；代码改动须跨轮 `IN_REVIEW`。持续自主推进优先使用 DSH 原生自动化/定时任务；若经 `forge-loop.py`（或薄封装 `forge-loop.sh`）驱动，必须显式设置 `FORGE_HARNESS_CMD`——否则前置探测在认领任何租约前直接以 exit `2` 干净退出（绝不留下 `WAIT_ACTIVE_LEASE`）。
2. **工作区与分支**：进入仓库后第一步先校验并切至 `.agents/config.json` 指定的 `integration_branch`（运行 `python3 .agents/scripts/proto.py project-decide --json` 与 `status`，`explicit_stop`/`authorization_revoked` 永远优先停机），严禁在默认分支上查看或认领任务；可复用 `<WORKSPACE>/<local_tmp_dir>/autodev-repo`（拉取前与解锁后与远端集成分支对齐），单 Goal 置 `completed` 后清理缓存目录。
3. **凭证与只读查询**：保留原 `HOME`，按需传 `GIT_TERMINAL_PROMPT=0 GH_PROMPT_DISABLED=1 TMPDIR=/tmp/work-tmp`；只读 `gh api -H "Accept: application/vnd.github.raw"` 查锁与 CI。
4. **平台特有禁令与隔离**：除全局 `<universal_denylist>`（见 [PROTOCOL.md](../PROTOCOL.md) §2.4）外，严禁 `rm -rf`、`sandbox_permissions` 及触碰宿主机敏感配置目录或系统 Python。
