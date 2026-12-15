# U6M2 (Forge v0.5.4) T998 独立集成复核与全量回归证据

- **复核时间**：2026-12-14
- **目标版本**：`0.5.4`
- **受检基线提交**：`955a27ae1ac2a24994484f0ed852bee618c544c7`（`dev/auto-dev`）
- **控制器晋升 SHA**：`cf2b557614192c9d8c0e596f22497979e6e08086`（`.agents/controller-version.json` 与 `.github/workflows/ci.yml` `TRUSTED_CONTROLLER_SHA` 精确一致）

## 1. Live Gitea 1.23.7 全量测试回归（零活跃跳过）

- **执行命令**：`FORGE_GITEA_CREDS_PATH=/working_dir/c_ffdbb8588e7088de/forge_env/gitea_creds.json python3 -m pytest -q -W ignore -rs -n auto --dist worksteal tests`
- **Gitea 服务状态**：`http://127.0.0.1:3000/api/v1/version` HTTP `200`
- **测试结果**：`exit_code=0`，`238 passed, 12 skipped, 0 failed`
- **跳过项核实（0 活跃跳过）**：
  - `SKIPPED [6] tests/unit/test_u5_contract_baseline.py:55`（已归档目标 `U5` 跳过活跃检查）
  - `SKIPPED [6] tests/unit/test_u6_contract_baseline.py:51`（已归档目标 `U6` 跳过活跃检查）
  - `tests/unit/test_v054_parallel_driver_hardening.py` 与 `tests/unit/test_v053_maintenance_closure.py` 全部通过；3-phase 并行 Driver 批处理（`cf2b557`）在 `-n auto` 并发压测下连续 3/3 零抖动通过。

## 2. 并行 Driver 契约加固与保守边界核实（U6M2-C1 / U6M2-C2）

- **反绕过受管结算（`U6M2-C1`）**：
  - `runtime/scripts/proto.py` 与 `runtime/scripts/forge_lib/auto_exec.py` 扩展 `deliver-result --unit-mode --goal-id --task-id`，校验 `.agents/coordination.json` 中的有效单元租约，针对未提交与相对 `base_sha` 已提交变更执行 `WORKER_STATE_TAMPERED` 阻断，执行真实 `cmd_run_verify`，严格维持 `IMPLEMENT -> IN_REVIEW` 与独立 `REVIEW -> DONE`。
  - `runtime/scripts/forge-loop.sh` 采用无竞态三阶段并行批处理（Phase 1 顺序建 worktree 与 `claim-unit` → Phase 2 并发执行 Harness 与 `deliver-result --unit-mode --no-unlock` → Phase 3 顺序 `integrate-unit --max-cas-retries 5` 或失败 `release-unit`）。
- **可靠性与失败恢复（`U6M2-C2`）**：
  - 统一原生 Harness 超时（`FORGE_HARNESS_CMD`、`codex`、`claude`、`opencode`，含 `--timeout` 别名），补齐无进展退出（`NO_PROGRESS_EXIT_ZERO`，退出码 `4`）、`INT`/`TERM` 子进程终止与 worktree 清理、以及幂等 `proto.py release-unit` 租约释放。
  - 验证复用保守边界核实：`git diff origin/main -- runtime/scripts/forge_lib/coordination.py` 中 `extract_static_import_dependencies` 变更行数为 `0`。

## 3. 版本、发行引用、归档完整性与静态门禁（U6M2-C3）

- **版本与更新日志校验**：`VERSION=0.5.4`，`scripts/bump_version.py` `validate_repo` 返回 `[]`（0 错误）。
- **不可变基线规范**：`docs/research/v0.5-unified-product-architecture.md` 相对 `354ec94` 差异为 `0` 行，SHA-256 为 `890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609`。
- **历史标签与归档不可变**：
  - `git rev-parse v0.5.3^{commit}` = `fd150b67a8affe2473de02b3ad2bddeb56413dc0`（未移动）。
  - `.agents/archive/U5/` 与 `.agents/archive/U6/` 相对 `origin/main` 差异均为 `0` 行；`.agents/archive/U6M1/` 保持真实归档。
- **协议与卫生门禁**：
  - `python3 .agents/scripts/proto.py check` -> `OK`（`exit_code=0`）。
  - `python3 .agents/scripts/hygiene_check.py --repo-root . --strict-contracts` -> `3/3 mapped to contract tests`、`122 Markdown files checked, 0 broken links, 0 stale claims`（`exit_code=0`）。
