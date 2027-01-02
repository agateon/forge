# Forge Research & Design Index

Design proposals, method closures, and empirical evidence behind Agateon Forge (AutoDev Protocol). Code and runtime specs (`runtime/PROTOCOL.md`, `runtime/RELEASE-ACCEPTANCE.md`, `runtime/scripts/`, and `VERSION`) are the live source of truth. This directory retains approved design baselines and empirical evidence; superseded version baselines are kept read-only under **Historical Version Archives**.

## Current Authoritative Baseline

These documents define the active `v0.5.x` architecture and core engineering method:

| Document | Scope | Status |
| :--- | :--- | :--- |
| [v0.5-unified-product-architecture.md](v0.5-unified-product-architecture.md) | Unified v0.5 target baseline (`U5-C1`–`U5-C6`), consolidating P v3, D v2 and empirical research | **Sole forward product design** (approved design v3, immutable); converged on `main` (see `CHANGELOG.md` and `VERSION` for current release) |
| [next-generation-engineering-method.md](next-generation-engineering-method.md) | Next-generation Goal-driven engineering method & architecture proposal | Implemented baseline |
| [engineering-method-closure.md](engineering-method-closure.md) | Method closure: preconditions, observation axes, cross-turn orchestration, three independent verdicts | Implemented in `proto.py` & `RELEASE-ACCEPTANCE.md` |
| [goal-scaffold-and-archive-design.md](goal-scaffold-and-archive-design.md) | Converged v3 design for `init-goal`, `archive`, Skill-layer Spec Kit reuse, and `T998`/`T999` autonomous remediation loops | Implemented on `main` |

## Historical Version Archives & Superseded Proposals

Retained read-only for provenance and architectural traceability (not active runtime instructions):

| Document | Scope | Status |
| :--- | :--- | :--- |
| [v0.4.5-unified-runtime-architecture.md](v0.4.5-unified-runtime-architecture.md) | Unified hosting neutrality, deterministic control inversion, heterogeneous execution, native capability preservation, intent-native entry and continuity; inherits I-C1–C4 | Historical baseline: released `v0.4.5` (`Goal F8` archived, tag `b82dc46`, controller `d5d8ea3`); maintenance closures `v0.4.6` (`Goal F9`) and `v0.4.7`–`v0.4.8` (`Goal F10`); superseded by unified `v0.5` baseline |
| [v0.4.2-professional-engineering.md](v0.4.2-professional-engineering.md) | Professional engineering judgment, capability ownership, minimal sufficient instructions, §4.4 negative counterexamples, Agateon S3 (G4) candidate-bound `verify_cmd` proof, and §6.1 observable proxy metrics | Historical baseline: released `v0.4.2`; `F6`/`F7` archived; maintenance `v0.4.3`–`v0.4.4` |
| [v0.4x-engineering-cognition.md](v0.4x-engineering-cognition.md) | Evidence-aware research, freshness, authoritative asset convergence, minimal installation, and `v0.4.0` post-release defect fixes | Historical baseline: released `v0.4.1` (`Goal F5` archived, `88cd5c3`) |
| [v0.4.0-post-release-verification.md](v0.4.0-post-release-verification.md) | Post-release C6 audit, G50 supplementary experiment closure (limitations & protocol gaps), and C5 driver-log baseline comparison | Historical verification archive |
| [v0.4-product-architecture.md](v0.4-product-architecture.md) | Intent-native use, deterministic-first runtime, trigger/discovery, engineering economics, architecture tradeoffs | Historical baseline: released `v0.4.0` |
| [v0.3-product-baseline.md](v0.3-product-baseline.md) | Bounded continuous autonomous software engineering, self-hosting and distribution boundary | Historical baseline: released `v0.3.0`–`v0.3.2` |
| [v0.5-collaborative-engineering.md](v0.5-collaborative-engineering.md) | Dynamic dependency graph, bounded multi-goal/task parallelism, leases, conflict management and integration | Historical reviewed candidate v3; consolidated into unified `v0.5` baseline, standalone roadmap canceled |
| [domain-adaptive-engineering.md](domain-adaptive-engineering.md) | Quality attributes, professional capability composition, real observation and multimodal evidence | Historical reviewed candidate v2; consolidated into unified `v0.5` baseline, standalone `v0.6` roadmap canceled |
| [portable-offline-engineering.md](portable-offline-engineering.md) | Git-host neutrality, LAN/air-gapped install, execution, verification and release | Historical reviewed candidate v2; inherited by v0.4.5 final design v6, no separate implementation |
| [engineering-method-evidence.md](engineering-method-evidence.md) | Historical case studies, failure modes, and empirical evidence | Reference archive |
| [consolidation-provenance.md](consolidation-provenance.md) | Content-only v0.4.8 consolidation provenance and exact commit anchors | Reference provenance record |

## v0.4.x–v0.5.x Baseline and Evidence Map

| Version | Design / evidence | Status |
| --- | --- | --- |
| v0.4.0 | [V4-C1–C6](v0.4-product-architecture.md); [post-release evidence and remaining C3/C5 debt](v0.4.0-post-release-verification.md) | Released; historical evidence limitations retained |
| v0.4.1 | [K-C1–C4](v0.4x-engineering-cognition.md); [F5 archive](../../.agents/archive/F5/GOAL.md) | Released |
| v0.4.2 | [Q-C1–C4](v0.4.2-professional-engineering.md); [F6](../../.agents/archive/F6-v0.4.2-initial/GOAL.md), [F7 closure](../../.agents/archive/F7-v0.4.2-final-closure/GOAL.md) | Released; actual capability/economics observations retained |
| v0.4.3–v0.4.4 | [Changelog](../../CHANGELOG.md) | Released maintenance; trust-boundary/tag alignment and CI efficiency |
| v0.4.5 | [Unified final design v6](v0.4.5-unified-runtime-architecture.md), inheriting [I v2](portable-offline-engineering.md); [F8 archive](../../.agents/archive/F8/GOAL.md) | Released (`Goal F8` archived; tag `v0.4.5` -> `b82dc46`, controller promoted at `d5d8ea3`) |
| v0.4.6 | Maintenance engineering closure (`Goal F9`) against [v6 baseline](v0.4.5-unified-runtime-architecture.md); [Changelog](../../CHANGELOG.md) | Maintenance engineering closure: closes v6 trust-boundary, native Harness/Connector Driver–Worker contract, Bare Git/Gitea lifecycle integration, and honest I-C1–C4 evidence gaps while explicitly retaining remaining limitations (such as unobservable cloud approval UIs) |
| v0.4.7–v0.4.8 | Final delivery closure (`Goal F10` archived, `v0.4.7` -> `c72c9ce`, `v0.4.8` -> `018bebc` immutable `integrate-bare` SHA & CI timeout patch, controller `af8dbda`) against [v6 baseline](v0.4.5-unified-runtime-architecture.md); [Changelog](../../CHANGELOG.md) | Released & live GitHub Connector trusted-tx verified (GitHub Actions Run `48972221201`, staging `79bf86d3` -> `Forge Trusted Executor` CAS writeback `cf00a761` on `dev/auto-dev`, `ci.trusted` receipt `77d06f999eaa` archived in `F11`): tightens Bare Git & Gitea candidate content binding (immutable verified `source_sha`, `product_tree_digest`, release-seal allowlist, `RELEASE.json` match) and fixes live GitHub Connector CI/CAS gaps (`--repo-root .`, `connector-seal` pytest setup, `http.*.extraheader` propagation). Gemini cloud approval UI remains honestly unobserved; further engineering-effect observations move to Agateon & Recteon practice |
| v0.5.x | [Unified v0.5 design v3](v0.5-unified-product-architecture.md); [consolidation provenance](consolidation-provenance.md) | `v0.5.0` unified foundation, `v0.5.1` bounded concurrency/artifact DAG/optimistic CAS, `v0.5.2` multi-goal/umbrella acceptance/anti-piggyback release gate (`U5-C1`–`U5-C6`), `v0.5.3` (`U6`/`U6M1`) scoped verification reuse & real parallel worktrees, `v0.5.4` (`U6M2`) parallel Driver–Worker contract hardening, `v0.5.5` (`U6M3`) engineering fulfillment, verification-scope anti-substitution, and session-policy hardening (whose Agateon G11 validation is calibrated as a **hint-free directed review replay**, not an end-to-end engineering loop or controlled A/B experiment), `v0.5.6` (`U6M4`) maintenance closure (clause-bound evidence–obligation association, `SKILL.md` / `session_policy` alignment, and 4-grade evidence calibration), `v0.5.7` (`U6M5`) low-friction execution, trusted transaction closure, and verification economy, `v0.5.8` (`U6M6`) closure hardening (`complete-release` delivery-fact verification, fail-closed `run-verify` reuse with provenance, and narrow CI skip scope), `v0.5.9` (`U6M7`) protocol reliability, `forge-loop.py` orchestration & harness preflight, Driver-validated `plan_updates`, and engineering economics, `v0.5.10` (`U6M8`) targeted closure (`T001` baseline/single-pass consistency, `T998` re-convergence closed loop, and native CLI session continuation contracts with honest live-binary boundaries), and `v0.5.13` (deterministic startup entrypoint, orthogonal `runtime_resolution`, `init-goal --schema`, `forge-loop.py` auto-harness detection, Claude skill auto-discovery, and CI fail-fast optimization) converged; external Agateon/Recteon visual host runs and Gemini cloud approval UI remain honestly unobserved in local sandbox |

The historical design texts and review decisions remain intact. The unified v0.5 design v3 is the sole forward product design; incremental releases and hardening closures are tracked in [`CHANGELOG.md`](../../CHANGELOG.md) and [`VERSION`](../../VERSION). Unverified native CLI `session_continuation` remains marked `experimental: true` and disabled by default pending live-binary verification.

## Archived On-Demand Engineering Research

See [consolidation provenance](consolidation-provenance.md) and [experiment archive](experiments/README.md). These are research references, not runtime instructions. Exact provenance commits are recorded in [consolidation-provenance.md](consolidation-provenance.md); experimental workflows are intentionally excluded from active `.github/workflows/`.
- [`v0.5.17-harness-and-adoption-evidence.md`](v0.5.17-harness-and-adoption-evidence.md) — Real `esbuild` bundler E2E, factual Harness compatibility matrix, and `v0.5.17` vs `v0.5.16` adoption cost benchmark (`V517-C4`).
- [`v0.5.17-dual-harness-closure-evidence.md`](v0.5.17-dual-harness-closure-evidence.md) — Real dual-Harness (`opencode@1.19.6` & `pi@0.73.1`), live GitHub C3 autonomy E2E, structured evidence contract, and Guard override closure evidence (`i1genn` remediation).
- [`w528-autonomous-capability-evidence.md`](w528-autonomous-capability-evidence.md) — Rectified W528 evidence: PR #130 / `j5r4gh` process audit, fair 720s A/C/D (`codex-cli 0.180.0` + `xrouter/nx5`) & `SIGKILL` recovery (`T104` F1/F2/F3 fixes), Python 3.11 + SQLite transfer Run 1/Run 2, corrected PStack (`cursor/plugins/pstack`) audit & manual `SKILL.md` trial, and `T102` live sandbox/session evidence (`W528` / `i8stkx`).
  - Raw structured records: [`w528-baseline-ac.json`](w528-baseline-ac.json), [`w528-experiment-summary.json`](w528-experiment-summary.json), [`w528-sandbox-session-evidence.json`](w528-sandbox-session-evidence.json).
- [`v0.5.17-dual-harness-proof.json`](v0.5.17-dual-harness-proof.json) & [`v0.5.17-c3-github-e2e-proof.json`](v0.5.17-c3-github-e2e-proof.json) — Machine-readable proofs backing the `v0.5.17` dual-harness and live GitHub C3 autonomy closures.
- [`w529-complex-e2e-and-paired-benchmark.md`](w529-complex-e2e-and-paired-benchmark.md) — Complex multi-task E2E & paired benchmark evidence (`W529`).
- [`w529-live-mechanics-and-capability-evidence.md`](w529-live-mechanics-and-capability-evidence.md) — Live mechanics & capability verification evidence (`W529`).
- [`v0.6-beta1-net-gain-and-verification.md`](v0.6-beta1-net-gain-and-verification.md) — `v0.6.0-beta.1` net-gain engineering audit and independent real-host verification evidence (`V6B1` / `V6B1R2`).
- [`v0.6-beta2-self-bootstrap-acceptance.md`](v0.6-beta2-self-bootstrap-acceptance.md) — `v0.6.0-beta.2` real Thin-Repo and vendored/offline self-bootstrap acceptance, tracked quality targets, and release-policy ordering evidence (`V6B2` / `V6B2-C5`).
  - Raw quality-target tracking baseline: [`v0.6-beta2-quality-targets.json`](v0.6-beta2-quality-targets.json) (emitted by `scripts/quality_targets.py --write-baseline` and drift-checked by `--check-baseline`).
