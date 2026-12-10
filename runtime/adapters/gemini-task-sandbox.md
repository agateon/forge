# Adapter 3A：云端单命令沙盒（`platform="gemini-task-sandbox"`）

所有经评估的安全命令须以**零权限审批弹窗**方式静默执行，严禁因命令写法不规范频繁触发人类弹窗审批。

## Pre-Clone（定时空沙箱克隆前）

- 锁预检：公开库用无鉴权公开 `GET`；私有库用独立的 `git clone --depth 1 --filter=blob:none --no-checkout --branch <BRANCH> --single-branch <REPO_URL> <PRECHECK_DIR>` 与 `git show HEAD:.agents/lock.json`（交由原生 `git` 静默认证）。若为 `bounded_continuous` 模式且锁为 `completed`/`halted`，须同时核对 `.agents/config.json` `project_policy`（`explicit_stop`/`authorization_revoked` 永远停机）并在进仓后运行 `proto.py project-decide --json`。
- 放行后单条独立执行 `git clone --branch <BRANCH> --single-branch <REPO_URL> "$WORK_ROOT/repo"`，严禁串联 `&&` 或 `cd && git`。

## In-Repo（进仓后全流程四要素）

1. **命令与工具（单条独立 + 分轮执行）**：
   - 每条 `git` 命令（`status`、`fetch`、`checkout`、`add`、`commit`、`merge --ff-only`、`pull`、`push`、`branch -d`、`log`、`rev-parse`、`tag` 等）必须作为**唯一一条独立命令**执行；严禁串联（`&&`、`;`、`||`）、管道（`|`）、命令替换（`$(...)` / 反引号）、Here-Doc（`<<`）以及 `cd <dir> && git ...`（必须通过工具的工作目录参数如 `Cwd` 切换目录）。
   - **文件式提交与分轮节流**：提交/标签说明一律先写入 `$TMPDIR/commit_msg.txt`（或 `proto.py lock/unlock/archive --write-commit-msg "$TMPDIR/commit_msg.txt"`），严禁使用 `git commit -m "..."` 传入多行或含括号/引号/冒号的长文本；`verify_cmd`、`proto.py check`、`proto.py verify-diff` 全部返回 `0` 后，再将 `git add <paths>`、`git commit -F "$TMPDIR/commit_msg.txt"`、`git push` 拆分为**独立轮次**依次执行，严禁与前置修改/加锁/解锁脚本同批排队。
2. **工作区**：预检放行后创建 `WORK_ROOT` 与仓外 `TMPDIR="$WORK_ROOT/.tmp"`（仓内仅允许回退到被 `.gitignore` 忽略的 `.tmp/`，严禁硬编码全局 `/tmp` 固定文件名或自造其他临时目录）。
3. **凭证与只读查询（凭据零触碰）**：交由原生 `git` 命令静默调用内置 credential helper；**严禁**在 bash/Python 中读取 `~/.git-credentials`、`.netrc`、凭据环境变量，或调用 `git credential fill`、`git config --global credential.helper`、`chmod ~/.git-credentials`；**严禁**在脚本中携带 `Authorization: Bearer <token>` 向 `api.github.com` 发起任何请求（包括私有库 `GET`）。公开库 CI 查询用无鉴权公开 `GET`；已克隆仓内检查远端状态优先用独立的 `git fetch origin`、`git branch -r`、`git log origin/<branch>`。
4. **平台特有禁令与能力边界**：除全局 `<universal_denylist>`（见 [PROTOCOL.md](../PROTOCOL.md) §2.4）外，严禁明文 PAT、`git clean -fd`、`git reset --hard`、`rm -rf`；删除已合入分支用 `git branch -d`，快进合并用 `git merge --ff-only`，分支推送仅推非 `<DEFAULT_BRANCH>` 分支；无本地特需能力时遇仅剩 `node_requirement: local_*` 直接 `SKIP`。
