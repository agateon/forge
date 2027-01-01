# Goal V6B2: Forge v0.6.0-beta.2 任务书（修订定稿，Recteon: or9owg）

- **Goal Obligation Digest**: `11bd4cfb120d1a9bf354b3d87286ff385efcf5797e60e0b48d6920eda1c77b22`

## Authority Refs

- [`RELEASE_POLICY.md`](../../../RELEASE_POLICY.md)
- [`.agents/PROTOCOL.md`](../../PROTOCOL.md)
- [`.agents/RELEASE-ACCEPTANCE.md`](../../RELEASE-ACCEPTANCE.md)
- [`README.md`](../../../README.md)

## Delivery & Release Intent

- **Delivery Intent**: `pre_release`
- **Planned Target Version**: `0.6.0-beta.2`
- **Release Authorization**: `user-goal:V6B2-rev1` (original user taskbook explicitly authorizes delivering and publishing v0.6.0-beta.2 after M1-M5 acceptance under `RELEASE_POLICY.md`)
- Acceptance authorization: user-goal:V6B2-rev1

## Original User Intent (Verbatim)

Source: `input-file:v6b2-taskbook.md` (`goal_revision: 1`).

```text
# Forge v0.6.0-beta.2 任务书（修订定稿，Recteon: or9owg）

目标：在单一 Goal `V6B2` 内，按 M1–M5 渐进完成 Forge 软件化架构重构并通过整体真实自举验收后发布 `v0.6.0-beta.2`。

核心原则与约束：
1. 唯一源码主体归口 `src/agateon_forge/`（6 层单向依赖：`domain/`、`store/`、`gitops/`、`runners/`、`engine/`、`cli/`），同时确保 Thin-Repo、Vendored、离线部署及现有 CI 的实际兼容性。
2. 基于现有 `driver-settle` 统一结算入口，不另建状态变更路径，不削弱租约、纪元防重入（fencing）、独立审查、目标修订号（`claimed_goal_revision`）及 Git CAS 安全机制。
3. 修正纪元校验设计：验证状态变更的合法来源与因果一致性（拦截 `commit=pending`、重复 `bootstrap`、无合法来源的纪元跳变/停滞），而非简单比较最大纪元号是否相等；保留真实历史归档异常记录（如 `V6B1R2`），不以人工补账掩盖问题。
4. 校验凭证复用完整继承 W531 及现有验证输入绑定机制（校验命令、输入与范围摘要、候选绑定、目标修订未失效），禁止退化为仅依据产品文件树哈希。
5. 单文件 300–600 行与独立审查中位耗时 <= 35 秒作为优化目标，避免机械拆分与牺牲审查质量。
6. 借鉴 `agateon-legacy` 的 4 个实用设计：全命令统一 `--json` 输出与报错（`{"ok": true/false, ...}`）、薄 CLI + `cli/composition.py` 集中装配、轻量显式注册表、显式结算命令；不引入 SQLite。
7. 修补 `--to-thin` 活跃任务检查 3 处 fail-open（损坏 `coordination.json` 阻断迁移、YAML 状态兼容引号与大小写、`.gitattributes` 核对完整 LF 规则）；新增 `review-packet` 定向审查包；挂载 15 秒静默轻量阶段心跳钩子（无常驻后台进程）。
8. 零第三方运行依赖（`dependencies = []`，仅 Python 3.11+ 标准库），不扩大重构范围。

渐进任务切片（同一 Goal `V6B2` 内实施）：
- M1：搭建 `src/agateon_forge/` 六层骨架与 `cli/composition.py`，拆分原 1,800 行 `cli.py`，更新 `pyproject.toml` 并保证 Thin-Repo/Vendored/离线/CI 全兼容。
- M2：落地 `store/` 原子账本、基于 `driver-settle` 统一结算入口、全命令 `--json`/`--schema` 与错误键名提示、幂等 `bootstrap`，并将 `SKILL.md` 静态范例迁入 `--schema`。
- M3：落地 `engine/gates/` 规则注册表、因果一致纪元校验（含 `V6B1R2` 特征反例测试）、W531 完整验证输入绑定复用、修补 `--to-thin` 3 处 fail-open 与 `review-packet` 定向审查包。
- M4：迁移 `runners/` 执行器插件注册表（含 15s 轻量心跳钩子）与 `gitops/` 同步层，薄化旧 `runtime/scripts/` 脚本入口并清除 Thin-Repo 硬编码 `.agents/scripts/`。
- M5：完成整体真实自举验收（0 次手工改账本、0 次命令参数试错、0 次审查轮冗余重跑校验，覆盖 Thin-Repo 与 Vendored/离线路径）、全量单测与 CI 绿灯后，更新版本至 `0.6.0-beta.2` 并合流预发布。
```

## Acceptance Clauses

- **V6B2-C1**: Deliver the M1 architecture baseline: make `src/agateon_forge/` the sole source authority with six unidirectional layers (`domain/`, `store/`, `gitops/`, `runners/`, `engine/`, `cli/`), split the ~1,800-line `cli.py` into a thin CLI plus `cli/composition.py` centralized assembly and lightweight explicit registries, update `pyproject.toml`, and preserve Thin-Repo, Vendored, offline install/upgrade, existing CI, and Windows compatibility with zero third-party runtime dependencies (`dependencies = []`, Python 3.11+ standard library only) and no SQLite.
- **V6B2-C2**: Deliver the M2 contract and ledger baseline: implement the `store/` atomic ledger, idempotent `bootstrap`, and unified `--json` output/error envelopes (`{"ok": true/false, ...}`) with `--schema` and error-key hints across all commands; route every authoritative state mutation through the existing `driver-settle` unified settlement entrypoint without creating an alternate state path or weakening leases, fencing, independent review, `claimed_goal_revision`, or Git CAS; migrate `SKILL.md` static examples into `--schema` and keep CLI composition thin with lightweight explicit registration and no SQLite.
- **V6B2-C3**: Deliver the M3 governance hardenings: implement the `engine/gates/` rule registry and causal-consistency epoch validation that verifies the legal source and causality of state changes (rejecting `commit=pending`, duplicate `bootstrap`, and epoch jumps/stalls without a legal source) instead of only comparing maximum epoch equality, with `V6B1R2` characteristic counterexample tests and preservation of real historical archive anomaly records without manual ledger compensation; reuse the complete W531 and existing verification input-binding mechanism (verify command, input and scope digests, candidate binding, and non-stale `claimed_goal_revision`) without degrading to a product-file-tree hash alone; fix all three `--to-thin` active-task fail-open defects (corrupt `coordination.json` must block migration, YAML status handling must tolerate quotes and case, and `.gitattributes` must verify the full LF rule), and add the `review-packet` targeted review package.
- **V6B2-C4**: Deliver the M4 execution and Git synchronization layer: implement the `runners/` executor plugin registry including a 15-second silent lightweight stage heartbeat hook with no persistent background process, and the `gitops/` sync layer; thin legacy `runtime/scripts/` entrypoints and remove Thin-Repo hardcoded `.agents/scripts/` assumptions while preserving Thin-Repo, Vendored, offline, and existing CI compatibility.
- **V6B2-C5**: Deliver the M5 release acceptance: complete holistic real self-bootstrap acceptance covering both Thin-Repo and Vendored/offline paths with zero manual ledger edits, zero command-argument trial-and-error loops, and zero redundant verification reruns during review rounds, while keeping full unit tests and CI green; treat single-file 300-600 lines and independent-review median latency <= 35 seconds as optimization targets without mechanical splitting or sacrificing review quality, keep zero third-party runtime dependencies and no scope expansion, then bump the version to `0.6.0-beta.2` and complete the authorized pre-release delivery under `RELEASE_POLICY.md` closure ordering.

## Anti-Goals

- Never add an alternate authoritative state-mutation path or weaken leases, fencing epochs, independent review, `claimed_goal_revision`, or Git CAS.
- Never hide or artificially rewrite historical archive anomalies (such as `V6B1R2`) or claim sandbox/environment exemptions without full failure-stack proof.
- Never introduce third-party runtime dependencies, SQLite, or out-of-scope refactors, and never mechanically split files or sacrifice review quality to hit optimization targets.
