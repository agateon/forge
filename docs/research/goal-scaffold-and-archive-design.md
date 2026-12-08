# 收敛定稿：Goal 驱动立项、Skill 层 Spec Kit 复用、自主回补闭环与 `proto.py archive`

- **状态**：Final Converged Design（v3）· 进入实施与真实项目验证
- **基线**：`agateon/forge` `main` @ `1e540ba`（AutoDev Protocol v7.0）
- **关联文档**：[下一代软件工程方法提案](next-generation-engineering-method.md) · [工程方法设计收口](engineering-method-closure.md) · [交付验收记录](../../.agents/RELEASE-ACCEPTANCE.md)

---

## 1. 核心收敛结论

1. **立项质量由独立语义审查保障，而非条款关联率**：将现有 `T001` 独立基线复核扩展为**立项整体质量审查**，由独立会话核实用户意图、规格、产品与技术设计、工程计划及 `ACCEPTANCE.json` 真实验收标准的语义完整性；任务上的 `clauses` 仅作轻量追溯导航，不作为替代质量判断的机械指标。
2. **Skill 层原生复用 Spec Kit，Forge 保持唯一任务状态源**：暂缓专用 `tasks.md` / `.specify` 解析器。宿主仓装有 Spec Kit 时，Agent 在 Skill 层直接调用 `/speckit.specify`、`/speckit.clarify`、`/speckit.plan`、`/speckit.analyze`、`/speckit.converge`，通过 `GOAL.md` 的 `Authority Refs` 按路径引用既有文档或 `spec.md`/`plan.md`（不拷贝双份文档），而 `.agents/current/TASKS.yaml` 始终是唯一的研发任务状态真源。
3. **打通三层自主回补闭环（可自主解决的问题不得转为人工阻塞）**：
   - **持续统筹**：每轮持锁先核对当前候选与 `GOAL.md` 差距，发现遗漏边界或假设证伪时通过 `plan_update` 动态追加回补任务；
   - **`T998` 追加式收敛**：对照 `GOAL.md`、`Authority Refs` 与真实集成候选查缺口（可选复用 `/speckit.converge`）；发现缺口只向 `TASKS.yaml` 追加回补任务并更新 `T998.depends_on`，保持 `T998` 为 `TODO`，零缺口收敛后才进入 `T999`；
   - **`T999` 验收失败自主回补**：区分**产品缺陷（`OBSERVED/FAIL`）**与**外部不可自解阻断（`BLOCKED/UNKNOWN`，如缺失生产凭据）**——凡可自主修复的产品失败，严禁标 `BLOCKED` 升级人工，必须留存反例观测、追加定向修复任务、将 `T999` 退回 `TODO` 自动修复并独立评审，产品变更后在新候选 SHA 上重新验证受影响义务（`proto.py check_release` 自动校验候选一致性，旧证据不会误复用）。
4. **明确“全部任务 `DONE` ≠ Goal 达成”**：`proto.py next` 在任务全 `DONE` 但验收未满足时返回 `BLOCKED_ALL` 并显式声明 `All tasks DONE, but Goal is NOT achieved: <reason>`。
5. **归档与初始化的 6 项硬安全要求全部代码级落盘**：
   - **完整历史保护**：`proto.py archive` 整目录迁移 `.agents/current/` 至 `.agents/archive/<name>/`，严禁覆盖已有归档目录；
   - **正式交付完成判据**：默认归档要求全部任务 `DONE`/`DEFERRED` 且通过完整发布验收（含 `T999` / `ACCEPTANCE.json` / `RELEASE.json`）；强制中止未完工 Goal 须显式 `--force-incomplete --reason` 留痕；
   - **禁止覆盖未归档 Goal**：`proto.py init-goal` 在当前 `.agents/current/` 仍有任何任务或未归档 `ACCEPTANCE.json`/`RELEASE.json` 时一律拒绝覆盖；
   - **CAS 与单调 fencing**：活跃未过期租约下拒绝 `archive` 与 `init-goal`，全程严格保留单调 `fencing_token` 不归零；
   - **合法跨期/归档跃迁**：`verify_diff()` 仅在满足 5 条件时放行完工归档提交（旧任务全完成、新状态 `halted` + `tasks: []`、`fencing_token` 单调、旧 `ACCEPTANCE.json` 字节原样保留于 `.agents/archive/<name>/`、无非 `.agents/` 业务代码夹带），并支持从休眠 `halted` 态合法启动新 Goal；
   - **正常 CI 路径**：归档提交与新 Goal 立项提交均原生通过 `ci.yml` 与 `protocol-gate.yml`，零绕过。

---

## 2. CLI 最小接口定稿（Python 3.11+ stdlib only）

### 2.1 `proto.py archive`
```bash
python3 .agents/scripts/proto.py archive \
  [--archive-name <dir-name>] \
  [--force-incomplete --reason "<why>"] \
  [--write-commit-msg <path>] \
  [--dry-run]
```

### 2.2 `proto.py init-goal`
```bash
python3 .agents/scripts/proto.py init-goal \
  --from-json <goal-spec.json> \
  [--acceptance-mode {task,bootstrap,none}] \
  [--strict-disjoint] \
  [--unlock] \
  [--write-commit-msg <path>] \
  [--dry-run]
```
- 默认 `--acceptance-mode task`：自动插入 `T001`（`write_scope` 覆盖 `.agents/current/GOAL.md`、`.agents/current/TASKS.yaml`、`.agents/current/ACCEPTANCE.json`），将立项整体质量审查纳入独立复核闭环。
- 默认保持 `lock.json` 为 `halted`（防止立项 PR 未审即被云端定时槽位抢跑），显式传 `--unlock` 才切为 `unlocked`。
- 校验 `authority_refs` 本地存在、DAG 无环、并发任务 `write_scope` 重叠告警（`--strict-disjoint` 阻断）以及可选 `clauses` 引用合法性。
