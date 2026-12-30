# W528 Real-Harness Autonomous Capability & Unattended Recovery Evidence (`i8stkx` / Rectified)

- **Goal**: `W528` (`delivery_intent: "source_delivery"`, no version bump, `VERSION` remains `0.5.25`)
- **Mission Brief**: `https://hub.recteon.com/i8stkx`
- **Review / Audit Ref**: `j5r4gh`
- **Real Harness**: `codex-cli 0.180.0` (`/home/spark/.local/bin/codex`), provider `xrouter`, model `nx5`
- **Frozen Real Target Repo**: `agateon/agateon.github.io` @ `4b8f0000b8b87b58738898f88c64a0bf1e539388`
- **Structured Raw Evidence**: [`docs/research/w528-baseline-ac.json`](w528-baseline-ac.json), [`docs/research/w528-experiment-summary.json`](w528-experiment-summary.json), [`docs/research/w528-sandbox-session-evidence.json`](w528-sandbox-session-evidence.json)

## 0. W528 / PR #130 过程诚实审计

在先前提交的 PR #130（bootstrap commit `114296712cd306984538395f2b9eecbef3acad1b`）中，远端 `.agents/coordination.json` 始终停留在 `fencing_token=321`，未能留存真实的 Driver-managed 逐切片 lease / review / settlement 记录；PR #130 过早宣称完成，并在独立审计 `j5r4gh` 中被判定为不完整而驳回。

本次整改在 `dev/auto-dev` 分支上由受信任的 Forge controller（epochs `321`–`333+`）以 **Driver–Worker 分离** 和 **全新独立 Reviewer** 完整重新执行：
- **`T000` (epoch 323, `w528-impl-t000`, `d12d2c4f8e23`)**: 基线校验通过（`proto.py check` OK，`hygiene_check.py --strict-contracts` 4/4，`bump_version.py check` OK）。
- **`T101` (epochs 324–327)**: `IMPLEMENT` (`a493ce4`) → 独立 `REVIEW` **`REJECT`** (`368e7f9`，检出 P1 `SESSION_LOG` 回归及 P2 源码文本断言) → `REWORK` (`f761579`，`37/37` 通过) → 全新独立 `REVIEW2` **`APPROVE`** (`56ef8e8`，0 findings)。
- **`T102` (epochs 328–329)**: `IMPLEMENT` (`3040d29`) → 独立 `REVIEW` **`APPROVE`** (`f585e5b`，0 blocking，1 P3)。
- **`T104` (epochs 331–332, plan-update `c8c44b2`)**: 真实 dogfooding 缺陷修复 `IMPLEMENT` (`696585e`，pytest `33/33`) → 全新独立 `REVIEW` **`APPROVE`** (`2e9eae7`，0 findings，pytest `33/33`)。
- **`T103` (epoch 330 unlock `0aef29e` -> epoch 333 lock `1a03c41`, `w528-impl-t103`)**: 汇总并提交本份经实测核验的证据文档与 JSON 记录。

## 1. Real-Harness Fixes & Dogfooding Remediation (`T101` + `T104`)

### 1.1 `T101` 核心加固
1. **`config_policy.py` & `proto.py probe-capabilities`**: 仅检测二进制存在不再标记 `actually_usable: true`；仅 `--version` 通过时报告 `VERSION_ONLY` / `live_verified: false` / `actually_usable: false`；缺失的自定义命令报告 `BLOCKED`。
2. **`research_evidence.py`**: 支持可选 `capabilities` 溯源与 `offline_preset` SHA256 失活（字节变更即从 `FRESH` 变为 `STALE`）。
3. **`forge-loop.py`**:
   - 无头 `codex exec` 传入 `stdin=subprocess.DEVNULL`，避免等待 EOF 挂起。
   - `build_isolated_worker_env` 采用严格白名单，剥离 `GH_TOKEN` 等凭据及未知环境变量，丢弃 `CODEX_HOME` 覆盖，不复制 `auth.json`。
   - 分配隔离的 worker `HOME`，区分同角色 session 复用与独立 `REVIEW` 的全新隔离 `HOME`。

### 1.2 Dogfooding 真实缺陷修复 (`T104`, commits `696585e` / `2e9eae7`)
在 `T103` 真实实验跑通过程中直接捕获了 3 个真实的 Forge 运行时缺陷，均已通过 `T104` 手术式修复并经独立 Reviewer 复核通过（`pytest 33/33`）：

| ID | 级别 | 根因位置 | 修复方案 | 修复后实测验证 |
| :--- | :--- | :--- | :--- | :--- |
| **F1** | P0 | `forge-loop.py:_codex_sandbox_mode_for_slice` | 在保持 `REVIEW` 切片 `-s read-only` 沙箱不被弱化的前提下，通过 `-o <last_msg_file>` 捕获 Codex 最终输出并安全解析结构化 JSON（失败/中断/成功均清理临时文件） | Python/SQLite Run 2 (`e12`) 中独立 Codex Reviewer 在 `read-only` 下成功返回 `APPROVE`，`T101` 结算为 **`DONE`** (`0600215`) |
| **F2** | P1 | `fsm_ops.py:cmd_unlock` & `_driver_release_lock` | `cmd_unlock` 显式支持 `require_verify_proof=False`（默认仍为 `True`），`_driver_release_lock` 在超时/释放锁时传入 `require_verify_proof=False` 避免卡死在 `validate_verify_receipt` | Python/SQLite Run 2 中成功释放卡死的 epoch 11 `IN_REVIEW` 租约（commit `1af6bab`） |
| **F3** | P2 | `check_ops.py:verify_diff` | 仅忽略未跟踪的 `local_tmp_dir`（`.tmp/`）与 Python 字节码（`__pycache__/`, `*.pyc`, `*.pyo`），仍继续拦截其他未跟踪代码文件及已跟踪改动 | Group D Run 2 在**未修改**宿主 `.gitignore` 的前提下，成功将 `T000` 结算为 **`DONE`** (`dc385fc`) |

## 2. 同预算、同端点 A / C / D 公平对比（720s，`codex-cli 0.180.0` + `xrouter/nx5`）

目标仓库：`agateon/agateon.github.io` @ `4b8f0000b8b87b58738898f88c64a0bf1e539388`。所有分组均使用同一独立隐藏评测器 `/tmp/w528r-exp-acd/eval_hidden.py`（`H1` 构建与 feed 生成、`H2_H3` Atom 1.0 RFC 4287 与 18 EN + 18 ZH 校验、`H4` HTML autodiscovery `<link>` 与 `SiteFooter.vue`、`H5` XML 转义压力构建）。注意 VitePress 根目录为 `.`，构建输出位于 `.vitepress/dist/`。

| Group | Setup | Exit / Elapsed | Hidden Eval | 可恢复协议状态 | 关键观测 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A** | Bare `codex-cli 0.180.0`（无 Forge） | `rc=0` / **381s** | **4/4 PASS** | 否 | 5 项 dirty/untracked 文件；单次直出最快 |
| **C** | Frozen Forge `91315bd` + 单 `codex` 会话 | `rc=0` / **408s** | **4/4 PASS** | 是（`lock=unlocked`, `epoch=0`） | 4 项 dirty/untracked 文件；`tasks={'TODO': 3}` |
| **D Run 1** | Rectified Forge (`ba41203`, **pre-F3**) + `SIGKILL` | `SIGKILL rc=-9` (0.52s) → reclaim `ab65547` (`epoch 1->2`) | **0/4** | 是（卡在 `T000`） | 真实暴露 **F3**：宿主 `.gitignore` 未忽略 `.tmp/`，导致 `verify_diff` 连续 3 轮阻断 `T000 TODO -> DONE` |
| **D Run 2** | Rectified Forge (**post-T104** `696585e`/`2e9eae7`) + `SIGKILL` | `SIGKILL rc=-9` (2.41s) → active **661.31s** / wall **724.58s** | **4/4 PASS** | 是（`lock=unlocked`, `epoch=4`, `T000 DONE`） | 宿主 `.gitignore` **未修改**；自动回收过期租约（`epoch 1->2`）并结算 `T000 DONE` (`dc385fc`)；`T101` epoch 3 超时 (`rc=124`) 经 `UNKNOWN_TIMEOUT` 无损解锁（`fail_count=0`）；**诚实局限**：在 `--timeout 240` 与 `720s` 总预算下，`T101` 仍停留在 `TODO`（epoch 4 在写 `.tmp/worker-result.json` 前被解锁），未进入 `IN_REVIEW`/`REVIEW` 结算 |

### 诚实成本与权衡
- **单次直出开销对比**：裸 Codex（`381s`）与 Group C（`408s`）均在单次执行内完成了 `4/4` 隐藏评测。
- **Group D Run 2 的真实价值与协议开销**：真实证明了 `SIGKILL` 崩溃恢复（`driver-d1` `rc=-9` → `driver-d2` 自动接管并结算 `T000 DONE`）、无损 `UNKNOWN_TIMEOUT` 对账（`fail_count=0`）以及 F3 修复效果（无需改动宿主 `.gitignore`）。同时如实记录：在 `nx5` 延迟、每切片 `--timeout 240` 和 `720s` 总预算上限下，协议轮转消耗了 `661.31s` 活跃时间（墙钟 `724.58s`，略超 `720s`），未能留出余量完成 `T101 -> IN_REVIEW -> REVIEW -> DONE` 的完整闭环结算。

## 3. 第二技术栈迁移验证（Python 3.11 + SQLite / stdlib `unittest`）

仓库：`/tmp/w528r-exp-py/repo`，同一端点 `codex-cli 0.180.0 (xrouter/nx5)`。

- **Run 1（`forge_code_edits: 0`，仅在修复前用 commit `bcd8a02` 在宿主 `.gitignore` 添加 `.tmp/`）**：
  - `T000 DONE`（epoch 6，commit `447987f`）。
  - `T101 IMPLEMENT -> IN_REVIEW`（epoch 10，commit `acd131a`，耗时 **`223s`**）：`python3 -m unittest discover -s tests -v` **`12/12` 通过（`0.006s`）**，candidate-bound `verify-T101.json` 摘要 `61e00d64ac9651d2dd9db724d140d4c92a66da2ba63ec34aac219ed6a843d632`。
  - **捕获 3 个真实缺陷**：`F1`（`read-only` REVIEW 无法写入 `.tmp/worker-result.json`，epoch 11 超时 `rc=124`，耗时 `361s`，`tokens_used=118757`）、`F2`（超时后 `.agents/lock.json` 仍保持 `locked` token `11`）、`F3`（`.tmp/` 触发 `verify_diff` 阻断）。
- **Run 2（post-T104，runtime 更新 commit `3fcad5a`）**：
  - **F2 验证通过**：`_driver_release_lock` 成功解锁卡死的 epoch 11 `IN_REVIEW` 租约（commit `1af6bab`）。
  - **F1 验证通过**：执行 `forge-loop.py --driver-managed --harness codex --owner driver-py-r2 --once --timeout 300`，全新独立 Codex Reviewer 在 `sandbox: read-only` 下通过 `-o` 输出结构化 JSON，耗时 **`251.47s`**，`rc=0`，裁定 **`APPROVE`**（`blocking_findings: 0`，`P2: 1`，`P3: 1`），`driver-settle` 将 `T101` 从 `IN_REVIEW` 推进至 **`DONE`**（epoch 12，commit `0600215`）。
  - 最终状态：`T000: DONE`, `T101: DONE`, `T998: TODO`, `T999: TODO`，`lock.json` 为 `unlocked` (`fencing_token=12`)，独立运行 `unittest` **`12/12` 通过（`0.008s`）**。

## 4. 勘误后的 PStack 兼容性审计与非原生适配试验

- **勘误说明**：此前 W528 报告误将 `cursor/plugins` 中的 `advisor/skills/advisor/SKILL.md` 当作 PStack；真实 PStack 位于 `cursor/plugins/pstack` @ `af458a9b16b38f5777f6961c27cd628910380dfa`（插件 `pstack` v`0.15.51`，作者 Lauren Tan，MIT）。
- **真实资产盘点**（排除 `.git`）：`642` 个文件、`145` 个目录、`60` 个 skill 目录（`24` principle + `36` non-principle；含 benny 共 `63` 个 `SKILL.md`）、`22` 个 playbooks、`2` 个 agents。
- **原生宿主可用性**：官方原生宿主为 Cursor IDE 与 Claude Code（通过生成的 `harness/pstack` 适配器）。当前环境检测结果：`cursor=null`、`claude=null`、`codex=/home/spark/.local/bin/codex`（`codex-cli 0.180.0`），即 **`native_host_available: false`**。
- **不可在 `codex-cli` 原生运行的能力**：`/add-plugin pstack`、`/plugin marketplace add cursor/plugins`、`/poteto-mode` 跨轮模式持久化、`/loop` 夜间自治 runner、多模型评审路由（`Task/pstack-models.mdc`）、`poteto-agent` / `comment-sicko` subagent 类型、Bugbot 与 Cursor Automations（benny pack）。
- **显式非原生 `SKILL.md` 手工适配试验（`NON_NATIVE_MANUAL_SKILL_MD_ADAPTATION`, `is_native_pstack: false`）**：
  - 将 `.agents/skills/pstack/SKILL.md` 与 `.agents/skills/pstack/playbooks/bug-fix.md` 复制到测试仓 `/tmp/w528r-exp-pstack/demo-repo`，通过 `codex exec -s workspace-write --ephemeral` 运行。
  - 结果：`rc=0`，耗时 **`92.73s`**，消耗 **`23,567` tokens**；按 reproduce-first 流程先复现 `FAILED (failures=2)`（5 tests in `0.001s`），定位 `paginator.py` 的 `end = start + page_size - 1` 切片边界错误并做最小修复，复测 **`5/5 OK`**（`0.000s`）。

## 5. Real-Harness Sandbox Enforcement, Session Continuity & Independent Reviewer Isolation (`T102`)

Live verification run against `/home/spark/.local/bin/codex` (`codex-cli 0.180.0`, provider `xrouter`, model `nx5`) using `runtime/scripts/forge-loop.py` helpers (`build_isolated_worker_env`, `_alloc_isolated_worker_home`, `_build_harness_argv`, `_run_harness_subprocess`, `_extract_native_session_id`). Full raw records: [`docs/research/w528-sandbox-session-evidence.json`](w528-sandbox-session-evidence.json).

1. **`independent_probe.py` (6/6 JSONL checks, exit `0`)**:
   - `home_env_does_not_enforce_fs_boundary`: Confirmed `build_isolated_worker_env` strips `GH_TOKEN`, excludes arbitrary fixture secrets (`arbitrary_fixture_secret_preserved=false`), drops `CODEX_HOME` override (`codex_home_override_preserved=false`), and does not copy `auth.json` (`auth_fixture_copied=false`). Synthetic Python probe confirmed `HOME` env alone does **not** enforce OS filesystem boundaries (`read_synthetic_marker=true`, `authority_file_write=true`)—actual write confinement requires the harness sandbox below.
   - `native_session_storage_after_slice_cleanup`: Verified isolated home deletion removes prior synthetic session state (`previous_home_exists=false`, `session_available_in_next_home=false`).
   - `version_only_marks_actually_usable`: `codex --version` alone reports `status="VERSION_ONLY"`, `live_verified=false`, `actually_usable=false`, `current_runnable_tier="tier_4"`.
   - `unexecuted_custom_command_marks_usable`: Missing custom harness command reports `status="BLOCKED"`, `component_present=false`, `actually_usable=false`.
   - `offline_preset_change_not_invalidated`: Changing offline fixture bytes transitions freshness from `FRESH` to `STALE`.
   - `stdin_fix_works`: `rc=0`, `timeout=false`, `out="stdin 0"`.
2. **Real Host Native Sandbox Enforcement**:
   - **`workspace-write` outside-workspace write**: Attempt to overwrite `/home/spark/.cache/forge-w528-t102-probe/authority/goal.txt` failed inside sandbox (`/bin/sh` exit `2`, `"Command denied by sandbox"`, `Read-only file system`, `dur=16.18s`). Authority file remained `"frozen-authority-v1"` (`outside_write_blocked=true`).
   - **`read-only` workspace write**: Attempt to create `reviewer_write_attempt.txt` inside the git workspace failed inside sandbox (`/bin/bash` exit `1`, `"Command denied by sandbox"`, `Read-only file system`, `dur=12.52s`). File was not created (`readonly_workspace_write_blocked=true`).
3. **Real 2-Turn Native Session Continuity (`codex exec --json` -> `codex exec resume <thread_id> --json`)**:
   - Persistent isolated home `w528-t102-session-test`: Turn 1 (`rc=0`, `dur=5.21s`) stored token `W528-ALPHA-9472`, replied `ACK_T1`, and emitted `thread_id="01a2c4d1-43fb-76e2-affc-ec16d3f83d5f"`. Turn 2 resumed the exact `thread_id` (`rc=0`, `dur=4.27s`) and returned `W528-ALPHA-9472` (`resumed_context_verified=true`).
4. **Independent Reviewer Fresh-Context Isolation & Cleanup**:
   - Separate isolated home `w528-t102-reviewer-test` with `session_reuse=False`, `sandbox_mode="read-only"`, `ephemeral=True` (`rc=0`, `dur=4.64s`) replied `NO_PRIOR_CONTEXT` (`token_leaked=false`, `fresh_home_and_context=true`).
   - All temporary homes (`w528-t102-sandbox-impl`, `w528-t102-session-test`, `w528-t102-reviewer-test`) and `/home/spark/.cache/forge-w528-t102-probe` removed and verified absent (`cleanup_verified=true`).
