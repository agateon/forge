# Goal U6 (T605 / U6-C5) — Real-Host Engineering Practice & Native Harness Comparable Validation

- **Executed At (UTC):** `2026-12-13T13:57:49.971899Z`
- **Forge Source:** `/working_dir/c_1141b197ee610ff2/forge` (`v0.5.3`, branch `dev/auto-dev`)
- **Reproducible Harness:** `.tmp/run_u6_real_host_practice.py` (gitignored, repo-local)
- **Upstream Isolation Guarantee:** Zero pushes to upstream GitHub (`agateon/agateon` and `randomgitsrc/recteon` were immediately repointed to local bare remotes under `.tmp/bare_*.git` and verified `github.com` absent from `git remote -v` before any Forge command executed).

## 1. Real-Host Practice: `agateon/agateon`

- **Source & Isolation:** Cloned `https://github.com/agateon/agateon.git` (`main` `e49a723f`, active Forge branch `dev/forge` `be9dc310`) into `.tmp/practice_agateon` with isolated local bare remote `.tmp/bare_agateon.git` (`remotes_verified_isolated=True`).
- **Pre-Upgrade Host State:** `186` files under `.agents/`, `forge-install.json` version `0.4.8` (`has_controller_version_json=False`, `has_coordination_json=False`, `has_legacy_lock_json=True`).
- **Upgrade to Forge `v0.5.3`:** `install.sh --source-dir` exited `0` in `0.25 s`.
  - `.agents/forge-install.json` updated to `version="0.5.3"`, `source_ref="dev/auto-dev"`, `assets=20` (note: `agateon/agateon` is a downstream host without self-hosted `.agents/controller-version.json`; `controller-version.json` refresh is dogfooded directly on Forge itself in T605 Part 2).
  - **Low Intrusion Verified:** `0` host source files touched on install; `host_source_digest_unchanged=True`; `upgrade_diff_non_agents_files=[]`.
  - **Migration (`migrate-v05`):** `needed=True`, `rc=0`.
- **Unfamiliar-Agent Self-Discovery:**
  - `proto.py status --json` -> `next_action.recommended_command`: `python3 .agents/scripts/proto.py status --json`
  - `proto.py project-decide --json` -> `project_action=STOP_GOAL_COMPLETED`, `next_action.recommended_command`: `python3 .agents/scripts/proto.py status --json`
- **Real Mode Switch & Safety Verification (Practice Goal `P1` / `T000`):**
  1. **Harness Session (`proto.py dispatch --json`):** Returned `decision=CLAIM`, `task_id=T000`, `next_action.recommended_command=python3 .agents/scripts/proto.py dispatch --owner harness-session-1 --json`.
  2. **External Loop (`sh .agents/scripts/forge-loop.sh --max-iterations 1 --driver-managed`):** Exited `0` in `2.6802 s`; created `docs/u6_practice_note.md` (`True`), executed candidate-bound `proto.py run-verify --task-id T000`, settled `T000 -> DONE` via `deliver-result`, and pushed CAS commits to `.tmp/bare_agateon.git`.
  3. **Safe Stop (`STOP_REVOKED`):** After setting `project_policy.explicit_stop=true` in `.agents/config.json`, `forge-loop.sh --max-iterations 1 --driver-managed` exited `0` with `STOP_REVOKED` detected (`True`).
  4. **Atomic Rollback Check:** Re-running `install.sh` with `FORGE_INSTALL_FAIL_AFTER_N_SWAPS=2` exited `1`, restored `.agents/` bit-identically (`atomic_rollback_bit_identical=True`), and left `git status --porcelain` clean (`True`).

## 2. Real-Host Practice: `randomgitsrc/recteon`

- **Repository Resolution Note:** `https://github.com/agateon/recteon.git returns 404; actual host repository is https://github.com/randomgitsrc/recteon.git`.
- **Source & Isolation:** Cloned `https://github.com/randomgitsrc/recteon.git` (`main` `66129e33`, active branch `dev/auto-forge` `b58e94f8`) into `.tmp/practice_recteon` with isolated local bare remote `.tmp/bare_recteon.git` (`remotes_verified_isolated=True`).
- **Pre-Upgrade Legacy State:** `45` files under `.agents/`, `has_legacy_lock_json=True`, `has_legacy_current_dir=True`, `has_legacy_root_tasks_yaml=False`, `forge_install_version=None`, protocol header `# AutoDev Protocol — 分布式多 Agent 自主研发通用协议 | > **核心哲学**：**人类创始人注意力是最稀缺的资产。** 本协议是 **100% 项目无关**的分布式异构多 Agent 自主研发标准（可直接复用于任何软件仓库；所有项目私有规则收敛在 `.agents/config.json` 与 `.agents/PLAYBOOK.md`）。本协议吸收 2026 前沿长程 Agent 实证（Executable FSM、Planner/Generator/Evaluator 分离、事前写域解耦、跨会话决策记忆与渐进披露 `SKILL.md`）：**把真正不可违反的硬不变量下沉为阻断级确定性脚本（`proto.py` + `hygiene_check.py`），把经验阈值保留为可配置默认项或非阻断提醒**，用 AAIF `SKILL.md` 做按需渐进披露，让异构集群在零人工打扰下稳健推进大 Goal、按期收口并优雅停机。`.
- **Non-Destructive Upgrade to Forge `v0.5.3`:** `install.sh --source-dir` exited `0` in `0.2262 s`.
  - `.agents/forge-install.json` updated to `version="0.5.3"`, `assets=20`.
  - **Low Intrusion Verified:** `0` host source files touched; `host_source_digest_unchanged=True`; `upgrade_diff_non_agents_files=[]`.
  - **Migration (`migrate-v05`):** `needed=True`, `rc=0` (`[proto] migrate-v05 status=migrated goal_id=- fencing_token=87 coordination=.agents/coordination.json`).
- **Unfamiliar-Agent Self-Discovery & Safe Stop:**
  - `proto.py status --json` (`rc=0`): `next_action.recommended_command`: `python3 .agents/scripts/proto.py status --json`
  - `proto.py project-decide --json` (`rc=0`): `project_action=STOP_GOAL_COMPLETED`, `next_action.recommended_command`: `python3 .agents/scripts/proto.py status --json`
  - `STOP_REVOKED` via `forge-loop.sh --max-iterations 1 --driver-managed`: exited `0`, `stop_revoked_detected=True`.

## 3. Comparable Engineering Practice: Forge `v0.5.3` vs. Native Harness

- **Identical Task:** Add tests/unit/test_u6_compare_smoke.py verifying scripts/bump_version.py and run pytest -q tests/unit/test_u6_compare_smoke.py
- **Host Isolation:** Two identical clones of Forge `dev/auto-dev` under `.tmp/practice_compare_forge` and `.tmp/practice_compare_native`, each backed by its own local bare remote.

| Dimension | Path A: Forge `v0.5.3` (Full Lifecycle) | Path B: Native Harness (Direct Branch + Test + Commit) |
| --- | --- | --- |
| **Wall-Clock Time** | **3.2829 s** | **0.5273 s** (delta `+2.7556 s`) |
| **Command Count** | `20` (init-goal -> dispatch -> lock -> run-verify -> deliver-result -> check -> archive) | `5` (branch -> pytest -> add -> commit -> push) |
| **Human Touches** | `0` | `0` |
| **Candidate-Bound Verification Receipt** | Yes (`verify-T000.json` archived: `True`) | No (ephemeral stdout only) |
| **Independent Review & Contract Gate** | Yes (`deliver-result` schema + `proto.py check` exit `0`) | No (self-merged without gate) |
| **Cross-Session / Unfamiliar-Agent Resume** | Yes (`coordination.json` + `next_action.recommended_command`) | No (relies on chat memory) |
| **Safe Stop (`STOP_REVOKED`) & Atomic Rollback** | Yes (verified on `agateon` + `recteon`) | No |
| **Goal Archival** | Yes (`.agents/archive/CMP1/` clean: `True`) | N/A |
| **API Token / Billing Cost** | `UNKNOWN` | `UNKNOWN` |

## 4. Honest Assessment & Boundaries

1. **Where Forge `v0.5.3` Adds Value vs. Overhead:** For a single trivial smoke test (`1` file, `2` assertions), Forge's full governance lifecycle adds `+2.7556 s` of local Git/CLI orchestration overhead compared to a direct Native Harness branch-and-commit (`3.2829 s` vs `0.5273 s`). In exchange, Forge produces candidate-bound verification receipts, independent review records, cross-session resumability for unfamiliar Agents, `STOP_REVOKED` safe-stop semantics, and clean archival—capabilities that Native Harness ad-hoc branches do not provide.
2. **Unexposed Metrics:** Local sandbox execution does not expose upstream LLM provider token billing; all API billing metrics remain explicitly recorded as `UNKNOWN`.
