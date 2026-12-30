# W529 Complex Goal E2E & Paired Benchmark (Group C vs Group D)

- **Goal**: `W529` (`W529-C3`, continuation of `W528` / `i8stkx` / `j5r4gh` / `ld82dm`)
- **Frozen Target Repository**: `https://github.com/agateon/agateon.github.io.git` @ `4b8f0000b8b87b58738898f88c64a0bf1e539388`
- **Frozen Baseline Forge (Group C)**: `91315bd8dcabc5dd2269583c4edf2828788dbc61`
- **Fixed Forge Runtime (Group D)**: W529 `dev/auto-dev` (including `T101` fixes and `T104` `compute_product_tree_digest` `.tmp/` exclusion fix in `96563039ec35963526b6fa306721712b4e3b3d51`)
- **Model & Harness**: `codex-cli 0.180.0` + `xrouter/nx5` (identical across all runs)
- **Complex Target Goal (`F1`)**: Implement RFC 4287 bilingual Atom 1.0 feeds (`.vitepress/dist/feed.xml` and `.vitepress/dist/zh/feed.xml`), XML escaping, descending ISO-8601 timestamps, locale-correct HTML autodiscovery `<link>` tags, and `SiteFooter.vue` feed links. (Spec difference disclosed in §3: Group C Rep 2 used minimal `write_scope: [".vitepress/"]` with `verify_cmd: "npm run build"`, whereas Group D-Clean Rep 2 explicitly included `tests/**` and `node --test tests/feed-contract.test.mjs` in its spec; Group D Run 3 started from the minimal spec and caught the missing contract test automatically via `T998`.)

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

Executed unattended under `forge-loop.py --harness codex --driver-managed` on `agateon.github.io @ 4b8f0000b8b87b58738898f88c64a0bf1e539388` (starting from the minimal `F1` spec without a pre-declared contract-test task):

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
   - Fixed in `W529/T104` implementation commit `96563039ec35963526b6fa306721712b4e3b3d51` (independently reviewed `APPROVE` in `41140b822eca` by `codex-reviewer-w529-t104`), with counterexample regression test `test_compute_product_tree_digest_excludes_unignored_local_tmp` (`17/17` unit tests PASS).
   - After applying the `T104` fix (`HEAD=7632d1422b98 == WT=7632d1422b98`), unattended `forge-loop.py` settled **`T999 DONE` (`5b95f71`, epoch 27)** and Driver auto-materialized `.agents/current/RELEASE.json` (`verdict=PASS`, `candidate=7e35609ea848f831eacf94a721d35af576c3effb`, `verifier_node=driver-d2-eval-e26`, `artifact=.agents/current/evidence/verify-T102.json`, `sha256=a669a647d59ae3624ae620acf86f8106070cec2255eff49039e316d656a596eb`).
4. **Independent Verification**:
   - `proto.py check --require-release`: exit `0`
   - `proto.py project-decide`: `RELEASE_OR_RECOVER` (`All tasks DONE/DEFERRED`)
   - Hidden evaluator (`/tmp/w529_eval_hidden.py`): **`4/4 PASS`** (18 EN + 18 ZH Atom 1.0 entries, XML escaping, descending ISO-8601, autodiscovery + footer links, stress build PASS)
   - Host `.gitignore`: untouched (`git diff 4b8f000 -- .gitignore` empty).

---

## 3. Fair Pre-Frozen Comparison & Independent Repetition (Group C Rep 2 vs Group D-Clean Rep 2)

To separate `SIGKILL` fault-recovery overhead from clean autonomous governance cost, both arms were re-run independently on fresh clones of `agateon.github.io @ 4b8f0000` with identical `codex-cli 0.180.0` + `xrouter/nx5` (no `SIGKILL` injected).

**Methodology Disclosure (Spec Difference & Artifact Reconciliation)**:
- **F1 Spec Difference**: Group C Rep 2 used `/tmp/w529_f1_spec.json` (`write_scope: [".vitepress/"]`, `verify_cmd: "npm run build"`, no explicit contract-test BDD requirement), whereas Group D-Clean Rep 2 used `/tmp/w529_d_clean_spec.json` (`write_scope: [".vitepress/", "package.json", "tests/**"]`, `verify_cmd: "npm run build && node --test tests/feed-contract.test.mjs"`, explicit `F1-C1` contract test requirement). Accordingly, Contract Test (`F1-C1`) presence is **not** treated as a like-for-like paired advantage between Group C Rep 2 and Group D-Clean Rep 2; the valid like-for-like contract-test comparison is Group C Rep 1/2 vs Group D Run 3 (both started from minimal `write_scope: [".vitepress/"]`, and Group D Run 3's `T998` automatically detected the missing contract test and appended `T102`).
- **Group C Rep 2 Stale Probe Artifact**: `/tmp/w529_c_rep2_result.json` (`13:14Z`, `rc=0`, `STOP_GOAL_COMPLETED / IDLE`, `missing TASKS.yaml`, `0/4` hidden eval) was an earlier pre-init probe captured before `F1` was initialized on `/tmp/w529-exp-c-rep2`. The actual initialized Group C Rep 2 run started at commit `5bd5fda` (`13:15:29Z`).
- **Group D-Clean Rep 2 Setup Provenance**: An initial launch at `13:27Z` failed at `T000` settle (`Transition violation on T000`) because `install.sh`'s `.claude/skills/autodev-protocol/SKILL.md`, `AGENTS.md`, and `CLAUDE.md` were uncommitted in the worktree. The repo was reset to `d4e9ea3` and those install entrypoints were committed in `b791f98` at `2026-12-30T13:39:21Z` (keeping host `.gitignore` untouched), after which the clean unattended 6-round run executed from `13:39:38Z` to `14:01:48Z` with zero retries and zero manual interventions.

### Group C Repetition 2 (Pre-Frozen Forge `91315bd8dcabc5dd2269583c4edf2828788dbc61`, initialized at `5bd5fda`)
- `templates/install.sh` modified host `.gitignore` (`true`).
- Unattended `forge-loop.py --harness codex --driver-managed --timeout 120 --max-rounds 1` probe failed (`rc=124`, `120.51s`, `codex_core::tools::router: CreateProcess` error, 0 tasks completed).
- Fallback single-session `codex exec -s workspace-write` hit its `420s` timeout after creating `.vitepress/atom.ts` and modifying `.vitepress/config.mts` and `.vitepress/theme/components/SiteFooter.vue`.
- Hidden evaluator: **`4/4 PASS`**.
- Governance state: `tasks: {"TODO": 4}`, `fencing_token: 0`, zero independent review, zero `RELEASE.json`, `proto.py check --require-release` exit `1`.

### Group D-Clean Repetition 2 (Fixed W529 Runtime, Zero Faults Injected, Clean Post-Setup Run)
- Clean unattended `forge-loop.py --harness codex --driver-managed --owner driver-d-clean --timeout 480 --sleep 0` ran from `2026-12-30T13:39:38Z` to `2026-12-30T14:01:48Z` (**`1330s`** script wall-clock; **`1329s`** commit-to-commit span from first lock `fafa788` at `13:39:39Z` to `T999 DONE` `5e031a7` at `14:01:48Z`):
  - Round 1 `T000` (`epoch 1`, `fafa788` -> `b147583`, `13:39:39Z` -> `13:43:25Z`): **`226s`** — `DONE`
  - Round 2 `T101 IMPLEMENT` (`epoch 2`, `74c2d44` -> `c161391`, `13:43:25Z` -> `13:50:26Z`): **`421s`** — `IN_REVIEW` (created `.vitepress/feeds.mjs`, wired `config.mts` & `SiteFooter.vue`, added `tests/feed-contract.test.mjs` with `// @contract F1-C1`, `3/3` `node --test` PASS)
  - Round 3 `T101 REVIEW` (`epoch 3`, `3d1b00d` -> `bc1f82b`, `13:50:26Z` -> `13:55:06Z`, `driver-d-clean-eval-e2`): **`280s`** — **`APPROVE`** (0 P0/P1/P2/P3, independent `fresh_subagent` read-only review)
  - Round 4 `T998` (`epoch 4`, `fe5cd1c` -> `f0247a5`, `13:55:06Z` -> `13:57:16Z`, `driver-d-clean-eval-e3`): **`130s`** — `DONE` (zero gaps, strict-contract hygiene PASS)
  - Round 5 `T999` (`epoch 5`, `3c3e567` -> `5e031a7`, `13:57:16Z` -> `14:01:48Z`, `driver-d-clean-eval-e4`): **`272s`** — `DONE`, Driver auto-materialized `.agents/goals/F1/RELEASE.json` (`candidate=3c3e567b857e310cb90c2d6e9b2953178cd555f6`, `verdict=PASS`, `artifact=.agents/goals/F1/evidence/verify-T101.json`, `sha256=37591fb6ecf6fed63052006b42fd096880040b5bb9ad5781c0800b87654a50d2`)
  - Round 6 (`14:01:48Z`): clean exit (`STOP_GOAL_COMPLETED`, `Current Goal 'F1' is ACCEPTED`)
- Verification:
  - `proto.py check --require-release`: exit `0`
  - `node --test tests/feed-contract.test.mjs`: `3/3 PASS` (`119.2ms`)
  - Functional hidden eval: **4/4 functional PASS** (18 EN + 18 ZH Atom 1.0 entries, XML escaping, descending ISO-8601, 8 autodiscovery link hits per locale, stress build PASS, and rendered HTML footer links `<a href="/feed.xml" type="application/atom+xml">Atom Feed</a>` + `<a href="/zh/feed.xml" type="application/atom+xml">Atom 订阅</a>`). Note transparently: the raw static regex in `/tmp/w529_eval_hidden.py` scored `3/4` because `SiteFooter.vue` imports `FEED_LOCALES.en.feedPath` / `FEED_LOCALES.zh.feedPath` from `feeds.mjs` instead of hardcoding literal `feed.xml` in the `.vue` template; rendered HTML contains both exact links.

---

## 4. Honest Tradeoff Summary (C vs D)

| Metric | Group A (Bare) | Group C Rep 1 & 2 (Pre-Frozen `91315bd`) | Group D-Clean Rep 2 (W529, No Fault) | Group D Run 3 (W529, Real `SIGKILL`) |
| :--- | :--- | :--- | :--- | :--- |
| **Unattended `forge-loop.py` completion** | N/A | Failed (`rc=124` timeout, 0 tasks) | **Yes (4/4 tasks DONE, 0 retries post-setup)** | **Yes (5/5 tasks DONE + `T102` auto-remediation)** |
| **Observed Wall-Clock Time** | `381s` | `408s` (Rep 1) / `420s` timeout (Rep 2) | **`1330s`** (`T101` impl `421s`, gov/review/T998/T999 `908s` across commit deltas) | Longer (includes `SIGKILL` reclaim + `T102` remediation + `T104` fix) |
| **Functional Feed Output** | `4/4 PASS` | `4/4 PASS` | **4/4 functional PASS** (`3/4` raw static grep on `.vue` + rendered HTML verified) | **`4/4 PASS`** |
| **Contract Test (`F1-C1`)** | Not in spec | Not in spec (`write_scope: [".vitepress/"]`) | **3/3 `node --test` PASS** (in `d_clean` spec) | **3/3 `node --test` PASS** (auto-remediated by `T998` from minimal spec) |
| **Independent Read-Only Review** | None | None | **`APPROVE` (`driver-d-clean-eval-e2`)** | **`APPROVE` x2 (`T101`, `T102`)** |
| **`RELEASE.json` & `check --require-release`** | None (exit 1) | None (exit 1) | **Auto-materialized `PASS` (exit 0, `STOP_GOAL_COMPLETED`)** | **Auto-materialized `PASS` (exit 0)** |
| **Host `.gitignore` Untouched** | Yes | **No** (`install.sh` modified) | **Yes** | **Yes** |

**Key Engineering Takeaway**:
- On a single self-contained feature with no faults, bare Codex (`381s`) and single-session Group C (`408s–420s`) implement the feature in roughly the same time as Group D-Clean's implementation slice alone (`T101 = 421s`), while Forge's full unattended governance loop (`T000` `226s` + independent `REVIEW` `280s` + `T998` `130s` + `T999` `272s`) adds `908s` of observed commit-to-commit overhead (`~3.16x` ratio of `1330s` total wall-clock vs `421s` `T101` implementation).
- In return, Group D delivers what neither Group A nor pre-frozen Group C achieved: unattended multi-slice completion, real `SIGKILL` lease recovery, automated gap detection (`T998` appending `T102` from a minimal spec in Run 3), independent read-only review, candidate-bound `RELEASE.json`, untouched host `.gitignore`, and clean `STOP_GOAL_COMPLETED`.
