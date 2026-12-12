# Forge Research & Design Index

Design proposals, method closures, and empirical evidence behind Agateon Forge (AutoDev Protocol):

| Document | Scope | Status |
| :--- | :--- | :--- |
| [next-generation-engineering-method.md](next-generation-engineering-method.md) | Next-generation Goal-driven engineering method & architecture proposal | Implemented baseline |
| [engineering-method-closure.md](engineering-method-closure.md) | Method closure: preconditions, observation axes, cross-turn orchestration, three independent verdicts | Implemented in `proto.py` & `RELEASE-ACCEPTANCE.md` |
| [goal-scaffold-and-archive-design.md](goal-scaffold-and-archive-design.md) | Converged v3 design for `init-goal`, `archive`, Skill-layer Spec Kit reuse, and `T998`/`T999` autonomous remediation loops | Implemented on `main` |
| [engineering-method-evidence.md](engineering-method-evidence.md) | Historical case studies, failure modes, and empirical evidence | Reference archive |
| [v0.3-product-baseline.md](v0.3-product-baseline.md) | Bounded continuous autonomous software engineering, self-hosting and distribution boundary | Approved v0.3.0 baseline; v0.3.2 released |
| [v0.4-product-architecture.md](v0.4-product-architecture.md) | Intent-native use, deterministic-first runtime, trigger/discovery, engineering economics, architecture tradeoffs | Approved v0.4.0 baseline; v0.4.0 released |
| [v0.4.0-post-release-verification.md](v0.4.0-post-release-verification.md) | Post-release C6 audit, G50 supplementary experiment closure (limitations & protocol gaps), and C5 driver-log baseline comparison | Supplementary verification archive |
| [v0.4x-engineering-cognition.md](v0.4x-engineering-cognition.md) | Evidence-aware research, freshness, authoritative asset convergence, minimal installation, and `v0.4.0` post-release defect fixes | Released `v0.4.1` (`Goal F5` archived, `88cd5c3`) |
| [v0.4.2-professional-engineering.md](v0.4.2-professional-engineering.md) | Professional engineering judgment, capability ownership, minimal sufficient instructions, §4.4 negative counterexamples, Agateon S3 (G4) candidate-bound `verify_cmd` proof, and §6.1 observable proxy metrics | Released v0.4.2; F6/F7 archived; maintenance v0.4.3–v0.4.4; remaining empirical observations retained |
| [v0.5-collaborative-engineering.md](v0.5-collaborative-engineering.md) | Dynamic dependency graph, bounded multi-goal/task parallelism, leases, conflict management and integration | Converged design candidate v3; prototype pending, implementation not authorized |
| [portable-offline-engineering.md](portable-offline-engineering.md) | Git-host neutrality, LAN/air-gapped install, execution, verification and release | Historical reviewed candidate v2; inherited by v0.4.5 final design v6, no separate implementation |
| [v0.4.5-unified-runtime-architecture.md](v0.4.5-unified-runtime-architecture.md) | Unified hosting neutrality, deterministic control inversion, heterogeneous execution, native capability preservation, intent-native entry and continuity; inherits I-C1–C4 | Released `v0.4.5` (`Goal F8` archived, tag `b82dc46`, controller `d5d8ea3`); maintenance closures `v0.4.6` (`Goal F9`) and `v0.4.7` (`Goal F10`); Gemini cloud approval UI remains unobserved; further engineering-effect observations move to Agateon & Recteon practice |
| [domain-adaptive-engineering.md](domain-adaptive-engineering.md) | Quality attributes, professional capability composition, real observation and multimodal evidence | Converged design candidate v2; proposed v0.6.0, earlier capability use; implementation not authorized |

## v0.4.x baseline and evidence map

| Version | Design / evidence | Status |
| --- | --- | --- |
| v0.4.0 | [V4-C1–C6](v0.4-product-architecture.md); [post-release evidence and remaining C3/C5 debt](v0.4.0-post-release-verification.md) | Released; historical evidence limitations retained |
| v0.4.1 | [K-C1–C4](v0.4x-engineering-cognition.md); [F5 archive](../../.agents/archive/F5/GOAL.md) | Released |
| v0.4.2 | [Q-C1–C4](v0.4.2-professional-engineering.md); [F6](../../.agents/archive/F6-v0.4.2-initial/GOAL.md), [F7 closure](../../.agents/archive/F7-v0.4.2-final-closure/GOAL.md) | Released; actual capability/economics observations retained |
| v0.4.3–v0.4.4 | [Changelog](../../CHANGELOG.md) | Released maintenance; trust-boundary/tag alignment and CI efficiency |
| v0.4.5 | [Unified final design v6](v0.4.5-unified-runtime-architecture.md), inheriting [I v2](portable-offline-engineering.md); [F8 archive](../../.agents/archive/F8/GOAL.md) | Released (`Goal F8` archived; tag `v0.4.5` -> `b82dc46`, controller promoted at `d5d8ea3`) |
| v0.4.6 | Maintenance engineering closure (`Goal F9`) against [v6 baseline](v0.4.5-unified-runtime-architecture.md); [Changelog](../../CHANGELOG.md) | Maintenance engineering closure: closes v6 trust-boundary, native Harness/Connector Driver–Worker contract, Bare Git/Gitea lifecycle integration, and honest I-C1–C4 evidence gaps while explicitly retaining remaining limitations (such as unobservable cloud approval UIs) |
| v0.4.7 | Final delivery closure (`Goal F10` archived, tag `v0.4.7` -> `c72c9ce`, controller `aa94674`) against [v6 baseline](v0.4.5-unified-runtime-architecture.md); [Changelog](../../CHANGELOG.md) | Released & live GitHub Connector trusted-tx verified (GitHub Actions Run `48972221201`, staging `79bf86d3` -> `Forge Trusted Executor` CAS writeback `cf00a761` on `dev/auto-dev`, `ci.trusted` receipt `77d06f999eaa` archived in `F11`): tightens Bare Git & Gitea candidate content binding (immutable verified `source_sha`, `product_tree_digest`, release-seal allowlist, `RELEASE.json` match) and fixes live GitHub Connector CI/CAS gaps (`--repo-root .`, `connector-seal` pytest setup, `http.*.extraheader` propagation). Gemini cloud approval UI remains honestly unobserved; further engineering-effect observations move to Agateon & Recteon practice |
| v0.5.x | [P v3](v0.5-collaborative-engineering.md) | Retained candidate; parallel/multi-Goal research after foundational runtime boundaries |
| v0.6.x | [D v2](domain-adaptive-engineering.md) | Retained candidate; existing professional tools may be used now |

The historical design texts and review decisions remain intact. The `v0.4.5` v6 final design is the single forward design entry for platform/runtime neutrality (with `I v2` preserved as its historical source, not a competing baseline), implemented in `v0.4.5` (`Goal F8`), closed in `v0.4.6` (`Goal F9`), and finalized in `v0.4.7` (`Goal F10`). Existing released obligations and valid evidence carry forward; historical evidence gaps and unobservable external platform limitations (including Gemini cloud approval UI) remain explicit and unobserved, and further engineering-effect observations move to Agateon & Recteon practice. Future `v0.5.x` (`P v3`) and `v0.6.x` (`D v2`) proposals remain retained candidates pending independent review and explicit implementation authorization.
