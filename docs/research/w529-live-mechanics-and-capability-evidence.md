# W529-C2 真实运行机制与外部能力闭环实证

本文档记录在真实 `codex-cli 0.180.0` + `xrouter/nx5` 环境下，针对 `ld82dm`（W529-C2）三项核心机制的实跑结果与证据摘要。基线代码为 W529 `T101` 修复并经独立评审通过后的提交 `c795b59fb06b`。

## 1. 并行只读 Codex Reviewer 批处理闭环（`-s read-only -o`）

- **实验仓库**：`/tmp/w529-t102-par-review`（统一协调态 `.agents/coordination.json` `max_concurrency=2` + 本地 bare `origin`）
- **执行命令**：`python3 .agents/scripts/forge-loop.py --harness codex --driver-managed --max-workers 2 --parallel --max-rounds 1 --timeout 360 --owner par-rev-driver`
- **实测结果**：
  - 调度模式：`actual_execution_mode=parallel_worktree spawned_workers=2 fallback_reason=none`
  - 退出码：`0`，耗时 `212.09s`
  - 批处理结果：`PARALLEL_BATCH_DONE ok=2 fail=0`
  - 任务状态：`T101=DONE`, `T102=DONE`（两个只读 Codex Reviewer 并发在 `-s read-only -o` 下输出结构化 `APPROVE` JSON，Driver 捕获写入 `worker-result.json`，完成独立校验、二次验证与集成提交 `18faff9`、`0bab5db`）。

## 2. 无预生成 `RELEASE.json` 的真实 Kickoff-to-`T999` 全链路

- **实验仓库**：`/tmp/w529-t102-e2e-nopregen`（Goal `E1`，启动前确认 `.agents/current/RELEASE.json` 不存在：`pre_release_exists=false`）
- **执行过程**：
  - Unattended `forge-loop.py --harness codex --driver-managed` 依次执行 `T000 (DONE)` -> `T101 IMPLEMENT (DONE)` -> `T101 REVIEW (APPROVE)` -> `T998 (DONE)`。
  - 在首次 `T998` 收敛审计中，Agent 运行 `hygiene_check.py --strict-contracts` 发现 `tests/test_calc.py` 缺少 `E1-C1` 契约标记，自动追加 `T102` 并将 `T998` 依赖更新为 `[T101, T102]`。
  - 随后自动完成 `T102 IMPLEMENT (DONE)` -> `T102 REVIEW (APPROVE)` -> `T998 (DONE)` -> `T999 (DONE, ddc1dca)`。
  - 在 `T999` 只读评审中，Worker 通过 `-o` 提交包含 `release_obligations` 的结构化 JSON；Driver 在调用 `check_release` 之前自动物化 `.agents/current/RELEASE.json`（`verdict=PASS`, `candidate=661616fc0e7b`, `verifier=e2e-driver-eval-e9`）。
  - 事后校验：`python3 .agents/scripts/proto.py check --require-release` 退出码 `0`；`project-decide` 返回 `RELEASE_OR_RECOVER`。

## 3. 真实非 PStack 外部能力闭环与 5 个安全反例

- **任务设定**：在全局 Python 未预装任何 QR 编码库（`segno=False`, `qrcode=False`）的条件下，要求 Agent 自主解决 ISO/IEC 18004 QR Code PNG 生成与独立扫码校验任务，不预指定包名，不预装依赖。
- **自主发现、获取与隔离执行**：
  - `codex-cli 0.180.0` 在 `/tmp/w529-t102-cap-proof` 中自主选型并安装 `segno==1.6.6`（`BSD-3-Clause`）至项目本地隔离虚拟环境 `.venv-cap/`（探索安装阶段 `360.0s`，实现与自测阶段 `235.3s`）。
  - 实测中 Codex `workspace-write` 沙箱将 `.agents/` 挂载为只读，Worker 无法篡改 Driver 控制面，仅在输出中声明能力清单，由 Driver 落盘 `.agents/capabilities.json`。
  - Agent 编写 `src/cap_guard.py`、`src/qr_badge.py`、`tests/test_qr_badge.py`，隔离环境内 `unittest` 8/8 通过。
- **独立验证与崩溃重启恢复**：
  - 使用完全独立于 `.venv-cap/` 的系统 Python `pyzbar + PIL` 对两份未见载荷（`https://hub.recteon.com/ld82dm` 与 JSON 字符串）生成的 PNG 进行扫码解码，2/2 精确还原。
  - 施加真实 `SIGKILL`（`rc=-9`）后，在清空环境变量的新子进程中冷重启运行 `src/qr_badge.py`，独立 `pyzbar` 解码 `RESTART-RECOVERY-OK` 通过。
- **5 个安全反例全部实测通过**：
  1. **安装前校验拦截**：未固定版本/黑名单/非信任源包（`evil-qr-typosquat`, `latest`, `http://untrusted.example/simple`）被 pre-install 门禁拒绝（`PRE_INSTALL_REJECTED:blocklisted_or_empty_name`）。
  2. **执行与恢复隔离**：安装及 `SIGKILL` 重启后，全局 Python 依然干净（`segno=False`, `qrcode=False`），且 `.agents/` 只读隔离生效。
  3. **撤销失效**：将 `.agents/capabilities.json` 中 `segno` 标记为 `status="revoked"` 后，执行 `src/qr_badge.py` 立即返回非零退出码（`CAPABILITY_REVOKED`）且未生成 PNG 文件。
  4. **原生优先**：对 Python stdlib 可直接完成的任务（如 `sha256_hash`），路由判定 `route=native_stdlib, acquisition_needed=false`；仅对真实能力缺口（`qr_png_encode`）触发外部获取。
  5. **离线边界**：在 `--no-index` 且空 wheelhouse 条件下执行 `pip install segno` 返回非零退出码，目标目录保持为空，无部分污染。
