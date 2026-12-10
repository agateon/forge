# Adapter 3A：云端单命令沙盒（`platform="gemini-task-sandbox"`）

适用于 Gemini Task 的交互、定时、连续与子代理执行。以安全、合规的零不必要审批弹窗为目标；平台实际要求的审批必须遵守，不通过拆分、代理或脚本隐藏受审操作，不承诺平台一定不弹窗。以下规则仅约束本 Adapter，不改变 Forge 全局协议、租约、CAS、Fencing、验收或授权边界。

## Pre-Clone（定时空沙箱克隆前）

- 锁预检：公开库用无鉴权公开 `GET`；私有库用独立的 `git clone --depth 1 --filter=blob:none --no-checkout --branch <BRANCH> --single-branch <REPO_URL> <PRECHECK_DIR>` 与 `git show HEAD:.agents/lock.json`（交由原生 Git 静默认证）。若为 `bounded_continuous` 模式且锁为 `completed`/`halted`，须同时核对 `.agents/config.json` 中的 `project_policy`（`explicit_stop`/`authorization_revoked` 永远停机）并在进仓后运行 `proto.py project-decide --json`。
- 放行后单条独立执行 `git clone --branch <BRANCH> --single-branch <REPO_URL> <WORK_ROOT>/repo`；通过工具的 `Cwd` 参数指定工作目录。

## In-Repo：Gemini Task 沙箱与 Git 执行铁律

1. **单条独立命令**：每次 bash/Git 工具调用只执行一条独立命令，严禁使用 `&&`、`;`、`||`、管道 `|`、命令替换 `$(...)` / 反引号、heredoc `<<` 或 `cd ... &&`。统一通过工具的 `Cwd` 指定工作目录。复合 `verify_cmd` 按原有验收语义分别顺序执行，不省略任何检查；不得为了减少弹窗降低门禁。
2. **工作区内固定提交文件路径与分轮执行**：严禁使用 `git commit -m`。初始化时在私有工作区确定仓外 `TMPDIR`（位于 `WORK_ROOT`），提交说明统一使用 `$TMPDIR/commit_msg.txt`，同一工作区内保持路径及文件名稳定，禁止随意使用变体文件名。若工具对变量形式不适用，直接使用初始化时确定的实际绝对路径，不使用全局共享 `/tmp/commit_msg.txt`。使用原生文件工具，或由 Forge 支持该参数的命令（如 `proto.py lock/unlock/archive/init-goal --write-commit-msg <实际绝对路径>`）生成。各执行节点使用隔离工作区；同一工作区串行写入和提交，确认说明属于本轮，禁止覆盖其他节点尚未提交的说明。`proto.py lock` 与 `proto.py unlock` 均仅修改本地状态；按当前跃迁要求完成适用校验后，将 `git add <paths>`、`git commit -F <实际绝对路径>`、`git push`（非强制）严格拆为独立工具轮次，顺序执行、不并行、不拼接，严禁未 commit 直接 push；每个切片的锁认领与解锁提交各自完成远端 CAS/Fencing 确认与适用门禁。
3. **文件读写与工作区**：读改文件优先使用原生文件工具，不用 `cat`/`sed`/Shell heredoc 代替原生编辑。所有临时文件（含提交说明）使用仓外私有 `TMPDIR`，必要时仅回退到 gitignored `.tmp/`，保持工作区隔离；不跟踪临时文件，不使用全局共享固定文件路径。
4. **干净 Git 通道与授权 API 通道隔离**：
   - 常规拉取、开发、提交、推送使用干净 Git 通道，由原生 Git credential helper 静默认证；禁止读取 `~/.git-credentials`、`.netrc`、环境变量 token，禁止 `git credential fill`、更改全局 credential helper 或暴露明文 PAT。日常操作不调用远端托管 API；批量 Git 流程优先交给具备相应授权的独立子代理串行完成，仍须遵循同等权限与 Forge 单锁规则。
   - 仅在私有库 CI 日志、PR 或项目已授权的 Issue/Review 发现与回写真正需要托管 API 时，优先用原生授权连接器或受控认证工具；若必须调用脚本，经过平台授权后将相关 API 操作合并为一次范围明确的独立调用（目标减少重复审批，不规避平台要求的审批）。不得手工读取或拼装凭据，不得隐藏额外操作；API 写入须符合全局协议及已授权的操作范围。已接触 API 的会话不紧接着执行 `git commit`，后续 Git 写操作交回干净子代理，先重新同步并核对 head、owner、token 与授权。授权不足则安全交接或阻断。
5. **发布优先走仓库自带 CI/PR 工作流**：向受保护默认分支（如 `main`）合流时，优先推送特性/发布分支触发仓库自带 CI 或 Auto-PR，避免在沙箱侧自行调用 API 建/合 PR。切新发布分支时如确有必要，使用真实、合法的发布变更触发 push 事件，不制造虚假提交或绕过候选绑定及验收门禁。仅在既有流程无法完成且具备合法授权时，移交合适的发布节点。
6. **禁止高危与受保护命令**：除 [PROTOCOL.md](../PROTOCOL.md) §2.4 的全局 `<universal_denylist>` 外，严禁直推默认分支（如 `git push origin main`）、`git push --force` / `-f`、`git branch -D`、`git clean -fd`、`git reset --hard` 及对受控目录执行 `rm -rf`。合法快进合并使用 `git merge --ff-only`，删除已合入本地分支使用 `git branch -d`；禁止为清理而丢弃未交付工作。无本地特需能力时遇仅剩 `node_requirement: local_*` 直接 `SKIP`。
7. **子代理静默阻塞恢复、分段持久化与合规同步**：在 Gemini Task 协调器派发原生 SubAgent 时，如遇子代理静默阻塞或未完成抢锁退出，直接核查 Harness 子代理状态与 `proto.py status` 的 `pre_claim_anomaly`（不另建调度守护进程）；仅 `.agents/lock.json` 脏时执行 `python3 .agents/scripts/proto.py recover-preclaim`（存在未提交产品文件时拒绝覆盖），最多执行 **1 次有界重试**，仍异常即升级汇报。每个切片的 `lock` 与 `unlock` 均须通过「本地修改 → `git add` → `git commit -F <实际绝对路径>` → 非强制 `git push`」完成逐切片远端 CAS/Fencing 持久化（严禁引入 `local_only` 或跳过中间远端 CAS 推送的 `per_milestone` 开关）；发布后执行 `main` → `dev/auto-dev` 同步合并时，须在合并提交本身将 `.agents/current/` 与 `.agents/lock.json` 对齐至 `origin/main` 的归档 `halted` 态，并始终维持 `T998` → `T999` 顺序。
