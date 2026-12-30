# W529 Complex Goal E2E & Paired Benchmark (Group C vs Group D)

- **Goal**: `W529` (`W529-C3`, continuation of `W528` / `i8stkx` / `j5r4gh` / `ld82dm`)
- **Frozen Target Repository**: `https://github.com/agateon/agateon.github.io.git` @ `4b8f0000b8b87b58738898f88c64a0bf1e539388`
- **Frozen Baseline Forge (Group C)**: `91315bd8dcabc5dd2269583c4edf2828788dbc61`
- **Fixed Forge Runtime (Group D)**: W529 `dev/auto-dev` (including `T101` fixes and `T104` `compute_product_tree_digest` `.tmp/` exclusion fix)
- **Model & Harness**: `codex-cli 0.180.0` + `xrouter/nx5` (identical across all runs)
- **Complex Target Goal (`F1`)**: Implement RFC 4287 bilingual Atom 1.0 feeds (`.vitepress/dist/feed.xml` and `.vitepress/dist/zh/feed.xml`), XML escaping, descending ISO-8601 timestamps, locale-correct HTML autodiscovery `<link>` tags, `SiteFooter.vue` feed links, and contract test `tests/feed-contract.test.mjs` (`// @contract F1-C1`).

---

## 1. Historical W528 Runs (Preserved Verbatim)

No historical W528 failure is rewritten or omitted:

| Run | Forge / Harness | Fault Injected | Wall / Active Time | Hidden Eval (`H1..H5`) | Governance & Release State |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Group A (W528)** | Bare `codex-cli 0.180.0` | None | `381s` | `4/4 PASS` | Zero governance, zero independent review, zero contract test, zero `RELEASE.json` |
| **Group C Rep 1 (W528)** | Pre-frozen `91315bd` + single `codex` | None | `408s` | `4/4 PASS` | `TODO: 3`, no independent review, no `RELEASE.json`, host `.gitignore` modified by `install.sh` |
| **Group D Run 1 (W528 pre-F3)** | W528 pre-fix | None | Blocked | `0/4` | Blocked by untracked `.tmp/` in worktree |
| **Group D Run 2 (W528 post-T104)** | W528 (`720s` cap, `--timeout 240`) | Real `SIGKILL` (`rc=-9`) | `724.58s` wall / `661.31s` active | `4/4 PASS` | Lease reclaimed (`epoch 1->2`), `T000 DONE` (`dc385fc`), `T101` stayed `TODO`, independent Reviewer did not run |

---

## 2. W529 Group D Run 3: Full E2E with Real `SIGKILL` Recovery + 5th Real Bug Caught (`T104`)

Executed unattended under `forge-loop.py --harness codex --driver-managed` on `agateon.github.io @ 4b8f0000b8b87b58738898f88c64a0bf1e539388`:

1. **Real Fault Injection & Recovery**:
   - `driver-d1` (`epoch 1`) received real `SIGKILL` (`rc=-9`).
   - `driver-d2` reclaimed the expired lease cleanly (`epoch 1 -> 2`) and continued without manual repair.
2. **Full Lifecycle Convergence**:
   - `T000`: `DONE` (`7ffda40`)
   - `T101`: `IMPLEMENT` (`72a2e6e`) -> independent read-only Codex Reviewer `APPROVE` (`03634a2`, `521.58s`, 0 P0/P1)
   - `T998` (Round 1): Caught missing `F1-C1` contract test and auto-appended remediation task `T102` (`93b0af5`)
   - `T102`: `IMPLEMENT` (`ac29295`, `tests/feed-contract.test.mjs`, 3/3 `node --test` PASS) -> independent read-only Codex Reviewer `APPROVE` (`b271b65`)
   - `T998` (Round 2): Re-converged and settled `DONE` (`37dd06a`)
3. **Real Production Defect Caught at `T999` (`T104`)**:
   - First `T999` settlement (`0c7f85b`) failed with a real `product_tree_digest` mismatch because `compute_product_tree_digest` in `runtime/scripts/forge_lib/auto_exec.py` did not exclude untracked `.tmp/` / `local_tmp_dir` when the host repository's `.gitignore` remained untouched.
   - Fixed in `W529/T104` (`41140b822eca`, independently reviewed `APPROVE` by `codex-reviewer-w529-t104`), with counterexample regression test `test_compute_product_tree_digest_excludes_unignored_local_tmp` (`17/17` unit tests PASS).
   - After applying the `T104` fix (`HEAD=7632d1422b98 == WT=7632d1422b98`), unattended `forge-loop.py` settled **`T999 DONE` (`5b95f71`, epoch 27)** and Driver auto-materialized `.agents/current/RELEASE.json` (`verdict=PASS`, `candidate=7e35609ea848f831eacf94a721d35af576c3effb`, `verifier_node=driver-d2-eval-e26`, `artifact=.agents/current/evidence/verify-T102.json`, `sha256=a669a647d59ae3624ae620acf86f8106070cec2255eff49039e316d656a596eb`).
4. **Independent Verification**:
   - `proto.py check --require-release`: exit `0`
   - `proto.py project-decide`: `RELEASE_OR_RECOVER` (`All tasks DONE/DEFERRED`)
   - Hidden evaluator (`/tmp/w529_eval_hidden.py`): **`4/4 PASS`** (18 EN + 18 ZH Atom 1.0 entries, XML escaping, descending ISO-8601, autodiscovery + footer links, stress build PASS)
   - Host `.gitignore`: untouched (`git diff 4b8f000 -- .gitignore` empty).

---

## 3. Fair Pre-Frozen Paired Comparison & Independent Repetition (Group C Rep 2 vs Group D-Clean Rep 2)

To separate `SIGKILL` fault-recovery overhead from clean autonomous governance cost, both arms were re-run independently on fresh clones of `agateon.github.io @ 4b8f0000` with identical `codex-cli 0.180.0` + `xrouter/nx5` and identical `F1` goal specification (no `SIGKILL` injected):

### Group C Repetition 2 (Pre-Frozen Forge `91315bd8dcabc5dd2269583c4edf2828788dbc61`)
- `templates/install.sh` modified host `.gitignore` (`true`).
- Unattended `forge-loop.py --harness codex --driver-managed --timeout 120 --max-rounds 1` probe failed (`rc=124`, `120.51s`, `codex_core::tools::router: CreateProcess` error, 0 tasks completed).
- Fallback single-session `codex exec -s workspace-write` hit its `420s` timeout after creating `.vitepress/atom.ts` and updating `.vitepress/config.mts` and `SiteFooter.vue`.
- Hidden evaluator: **`4/4 PASS`**.
- Governance state: `tasks: {"TODO": 4}`, `fencing_token: 0`, zero independent review, zero contract test, zero `RELEASE.json`, `proto.py check --require-release` exit `1`.

### Group D-Clean Repetition 2 (Fixed W529 Runtime, Zero Faults Injected, Zero Intervention)
- Installed fixed W529 runtime, committed `.claude/`/`AGENTS.md`/`CLAUDE.md`, kept host `.gitignore` untouched (`git diff 4b8f000 -- .gitignore` empty).
- Ran `forge-loop.py --harness codex --driver-managed --owner driver-d-clean --timeout 480 --max-rounds 10 --sleep 0` unattended from `2026-12-30T13:39:38Z` to `2026-12-30T14:01:48Z` (**`1330s`** wall-clock, ~22.2 min):
  - Round 1 `T000` (`epoch 1`, `b147583`): `226s` — `DONE`
  - Round 2 `T101 IMPLEMENT` (`epoch 2`, `c161391`): `403s` — `IN_REVIEW` (created `.vitepress/feeds.mjs`, wired `config.mts` & `SiteFooter.vue`, added `tests/feed-contract.test.mjs` with `// @contract F1-C1`, `3/3` `node --test` PASS)
  - Round 3 `T101 REVIEW` (`epoch 3`, `driver-d-clean-eval-e2`, `bc1f82b`): `282s` — **`APPROVE`** (0 P0/P1/P2/P3, independent `fresh_subagent` read-only review)
  - Round 4 `T998` (`epoch 4`, `driver-d-clean-eval-e3`, `f0247a5`): `133s` — `DONE` (zero gaps, strict-contract hygiene PASS)
  - Round 5 `T999` (`epoch 5`, `driver-d-clean-eval-e4`, `5e031a7`): `285s` — `DONE`, Driver auto-materialized `.agents/goals/F1/RELEASE.json` (`candidate=3c3e567b857e310cb90c2d6e9b2953178cd555f6`, `verdict=PASS`, `artifact=.agents/goals/F1/evidence/verify-T101.json`, `sha256=37591fb6ecf6fed63052006b42fd096880040b5bb9ad5781c0800b87654a50d2`)
  - Round 6 (`14:01:48Z`): `1s` — clean exit (`STOP_GOAL_COMPLETED`, `Current Goal 'F1' is ACCEPTED`)
- Verification:
  - `proto.py check --require-release`: exit `0`
  - `node --test tests/feed-contract.test.mjs`: `3/3 PASS` (`119.2ms`)
  - Functional hidden eval: **4/4 functional PASS** (18 EN + 18 ZH Atom 1.0 entries, XML escaping, descending ISO-8601, 8 autodiscovery link hits per locale, stress build PASS, and rendered HTML footer links `<a href="/feed.xml" type="application/atom+xml">Atom Feed</a>` + `<a href="/zh/feed.xml" type="application/atom+xml">Atom 订阅</a>`). Note transparently: the raw static regex in `/tmp/w529_eval_hidden.py` scored `3/4` because `SiteFooter.vue` imports `FEED_LOCALES.en.feedPath` / `FEED_LOCALES.zh.feedPath` from `feeds.mjs` (single source of truth) instead of hardcoding literal `feed.xml` in the `.vue` template; rendered HTML contains both exact links.

---

## 4. Honest Tradeoff Summary (Paired C vs D)

| Metric | Group A (Bare) | Group C Rep 1 & 2 (Pre-Frozen `91315bd`) | Group D-Clean Rep 2 (W529, No Fault) | Group D Run 3 (W529, Real `SIGKILL`) |
| :--- | :--- | :--- | :--- | :--- |
| **Unattended `forge-loop.py` completion** | N/A | Failed (`rc=124` timeout, 0 tasks) | **Yes (4/4 tasks DONE, 0 retries)** | **Yes (5/5 tasks DONE + `T102` auto-remediation)** |
| **Clean Wall-Clock Time** | `381s` | `408s` (Rep 1) / `420s` timeout (Rep 2) | **`1330s`** (`T101` impl `403s`, gov/review/T998/T999 `927s`) | Longer (includes `SIGKILL` reclaim + `T102` remediation + `T104` fix) |
| **Functional Feed Output** | `4/4 PASS` | `4/4 PASS` | **4/4 functional PASS** (`3/4` raw static grep on `.vue` + rendered HTML verified) | **`4/4 PASS`** |
| **Contract Test (`F1-C1`)** | None | None | **3/3 `node --test` PASS** | **3/3 `node --test` PASS** |
| **Independent Read-Only Review** | None | None | **`APPROVE` (`driver-d-clean-eval-e2`)** | **`APPROVE` x2 (`T101`, `T102`)** |
| **`RELEASE.json` & `check --require-release`** | None (exit 1) | None (exit 1) | **Auto-materialized `PASS` (exit 0, `STOP_GOAL_COMPLETED`)** | **Auto-materialized `PASS` (exit 0)** |
| **Host `.gitignore` Untouched** | Yes | **No** (`install.sh` modified) | **Yes** | **Yes** |

**Key Engineering Takeaway**:
- On a single self-contained feature where no fault occurs, bare Codex (`381s`) and single-session Group C (`408s–420s`) implement the feature in roughly the same time as Group D's implementation slice alone (`T101 = 403s`), while Forge's full unattended governance loop (`T000` + independent `REVIEW` + `T998` + `T999`) adds ~`927s` of wall-clock overhead (`3.3x` total wall-clock vs `T101` alone).
- In return, Group D delivers what neither Group A nor pre-frozen Group C achieved: unattended multi-slice completion, real `SIGKILL` lease recovery, automated gap detection (`T998` appending `T102` in Run 3), independent read-only review, contract tests, candidate-bound `RELEASE.json`, untouched host `.gitignore`, and clean `STOP_GOAL_COMPLETED`.
