# Adapter 3A：云端单命令沙盒（`platform="gemini-task-sandbox"`）

适用于 Gemini Task 的交互、定时、连续与子代理执行。以安全、合规的零不必要审批弹窗为目标；平台实际要求的审批必须遵守，不通过拆分、代理或脚本隐藏受审操作，不承诺平台一定不弹窗。以下规则仅约束本 Adapter，不改变 Forge 全局协议、租约、CAS、Fencing、验收或授权边界（`proto.py` 核心不含任何针对本 Adapter 的硬编码分支）。

## Pre-Clone（定时空沙箱克隆前）

- 锁预检：公开库用无鉴权公开 `GET`；私有库用独立的 `git clone --depth 1 --filter=blob:none --no-checkout --branch <BRANCH> --single-branch <REPO_URL> <PRECHECK_DIR>` 与 `git show HEAD:.agents/coordination.json`（兼容未迁移的旧版 v0.4.8 布局；交由原生 Git 静默认证）。若为 `bounded_continuous` 模式且状态为 `completed`/`halted`，须同时核对 `.agents/config.json` 与 `.agents/state/control.json` 中的 `project_policy`（`explicit_stop`/`authorization_revoked` 永远停机）并在进仓后运行 `proto.py project-decide --json`。
- 放行后单条独立执行 `git clone --branch <BRANCH> --single-branch <REPO_URL> <WORK_ROOT>/repo`；通过工具的 `Cwd` 参数指定工作目录。

## In-Repo：Gemini Task 沙箱与 Git 执行铁律

1. **单条独立命令**：每次 bash/Git 工具调用只执行一条独立命令，严禁使用 `&&`、`;`、`||`、管道 `|`、命令替换 `$(...)` / 反引号、heredoc `<<` 或 `cd ... &&`。统一通过工具的 `Cwd` 指定工作目录。复合 `verify_cmd` 按原有验收语义分别顺序执行，不省略任何检查；不得为了减少弹窗降低门禁。
2. **Driver–Worker 控制反转与低摩擦复合命令**：在主会话直调子代理（Shell 不可拉起子代理且子代理不可嵌套）环境下，优先使用两条确定性复合命令驱动每切片生命周期：`python3 .agents/scripts/proto.py driver-begin --owner <SLOT_ID> --json`（单次完成 sync → dispatch → lock → 仅提交锁文件 → 非强推，并返回精简 `worker_prompt`、`result_template` 与 `session_policy`）→ 拉起或续用同角色子代理执行产品修改并按 `result_template` 写入 `$FORGE_RESULT_FILE` → `python3 .agents/scripts/proto.py driver-settle --json`（单次完成 `deliver-result` + `verify_cmd` + `verify-diff` + 解锁 + 提交 + 非强推）。Worker 仅修改授权 `write_scope` 内的产品代码/测试（`T999` 仅允许 `RELEASE.json`），不直接手改权威状态文件；发布完成后使用 `python3 .agents/scripts/proto.py complete-release` 替代手工修改锁文件。手动分步提交时严禁使用 `git commit -m`，提交说明统一写入仓内 `.tmp/commit_msg.txt`，严禁未 commit 直接 push，并将 `git add`、`git commit -F <msg_file>`、`git push` 严格拆为独立工具轮次。
3. **文件读写与工作区**：读改文件优先使用原生文件工具，不用 `cat`/`sed`/Shell heredoc 代替原生编辑。临时文件统一放在仓内 gitignored `.tmp/`，保持工作区隔离、不跟踪临时文件。
4. **干净 Git 通道与授权 API 通道隔离**：
   - 常规拉取、开发、提交、推送使用干净 Git 通道，由原生 Git credential helper 静默认证；禁止读取 `~/.git-credentials`、`.netrc`、环境变量 token，禁止 `git credential fill`、更改全局 credential helper 或暴露明文 PAT。日常操作不调用远端托管 API；批量 Git 流程优先交给具备相应授权的独立子代理串行完成，仍须遵循同等权限与 Forge 单锁规则。
   - 仅在私有库 CI 日志、PR 或项目已授权的 Issue/Review 发现与回写真正需要托管 API 时，优先用原生授权连接器或受控认证工具；已接触 API 的会话不紧接着执行 `git commit`，后续 Git 写操作交回干净子代理。
5. **发布优先走仓库自带 CI/PR 工作流**：向受保护默认分支（如 `main`）合流时，优先推送特性/发布分支触发仓库自带 CI 或 Auto-PR（或显式 `workflow_dispatch`），避免在沙箱侧自行调用 API 建/合 PR。
6. **禁止高危与受保护命令**：除 [PROTOCOL.md](../PROTOCOL.md) §2.4 的全局 `<universal_denylist>` 外，严禁直推默认分支（如 `git push origin main`）、`git push --force` / `-f`、`git branch -D`、`git clean -fd`、`git reset --hard` 及对受控目录执行 `rm -rf`。合法快进合并使用 `git merge --ff-only`，删除已合入本地分支使用 `git branch -d`；禁止为清理而丢弃未交付工作。无本地特需能力时遇仅剩 `node_requirement: local_*` 直接 `SKIP`。
7. **按 `session_policy` 路由子代理、静默阻塞恢复与分段持久化**：遵循 `execution_contract.session_policy`——当 `session_reuse_allowed=true`（常规 `IMPLEMENT`/`REWORK` 切片）时，在单切片完成锁/验证/结算后优先通过 Harness 原生续聊消息复用活跃同角色实施子代理，避免逐切片重复创建子代理耗尽配额，并在触及平台上限前依托 Git/`HANDOFF.md` 优雅交接；当 `requires_fresh_independent_session=true`（`T001`/`REVIEW`/`T998`/`T999`）时，严格新建新鲜独立子代理并使用不同 `worker_owner`（严禁复用实施者会话）。如遇子代理静默阻塞或未完成抢锁退出，直接核查 Harness 子代理状态与 `proto.py status` 的 `pre_claim_anomaly`；仅 `.agents/coordination.json` 脏时执行 `python3 .agents/scripts/proto.py recover-preclaim`（存在未提交产品文件时拒绝覆盖），最多执行 **1 次有界重试**，仍异常即升级汇报。每个切片的 `lock` 与 `unlock` 均须完成逐切片远端 CAS/Fencing 持久化；发布后执行 `main` → `dev/auto-dev` 同步合并时，须在合并提交本身将 `.agents/goals/<gid>/` 与 `.agents/coordination.json` 对齐至 `origin/main` 的归档 `halted` 态，并始终维持 `T998` → `T999` 顺序。
