# Goal F4: Forge v0.4.0 Intent-Native, Deterministic-First Autonomous Engineering

## Authority Refs

- [`docs/research/v0.4-product-architecture.md`](../../docs/research/v0.4-product-architecture.md)
- [`docs/research/v0.3-product-baseline.md`](../../docs/research/v0.3-product-baseline.md)
- [`docs/ADOPTION-GUIDE.md`](../../docs/ADOPTION-GUIDE.md)
- Acceptance authorization: docs/research/v0.4-product-architecture.md

## Acceptance Clauses

- **F4-C1**: Intent-native usage & self-discovery (v0.4 §9 C1): Host Agent naturally discovers, configures, enables, adjusts, stops, and upgrades Forge from installed runtime assets alone (updated README.md/README.zh-CN.md, self-contained SKILL.md routing + 4-tier capability & honest degradation receipt, proto.py config validation/defaults/probe, and non-destructive AGENTS.md/CLAUDE.md pointer merge in templates/install.sh).
- **F4-C2**: Deterministic-first execution (v0.4 §9 C2): Program-executable actions (AUTO: preflight, archive, verified writeback, deterministic gates, lease/commit/push sealing) execute without waking the LLM; unified decision + structured work package (AGENT) enforces real state-advancement verification so exit-0 without progress is never counted as success.
- **F4-C3**: Bounded continuous discovery & non-interactive trigger (v0.4 §9 C3): GitHub discovery cleanly separates Issue, PR, Review (bound to commit_id), and comments using semantic revision rather than raw updated_at, enforces full pagination/safe cursor, excludes own writebacks via trusted-publisher + recorded identity, treats source-read error as distinct from EMPTY, and probes at least one real non-interactive trigger path early with honest environment reporting.
- **F4-C4**: Reliable recovery & side-effect safety (v0.4 §9 C4): Failure classification with bounded retry/escalation distinguishes same-workspace vs. cross-node CAS/fencing recovery; external writeback enforces intent-first recording, full remote comment pagination scan, and hard stop on pre-check query failure or unknown state.
- **F4-C5**: Engineering effectiveness & economics (v0.4 §9 C5): Structured P0/P1/P2/P3 review grading (where REQUIRED obligation failure always blocks regardless of label) and frozen §6.2 objective effectiveness metrics collector/report demonstrating reduced idle model wakes without quality regression.
- **F4-C6**: Reusable self-hosting & modularization (v0.4 §9 C6): Incremental internal modularization of runtime/scripts/proto.py preserving stdlib-only CLI compatibility, full runtime/manifest.json + SHA-256 provenance coverage, templates/install.sh fresh-install and v0.3.2 -> v0.4.0 upgrade/rollback verification, and stable v0.3.2 controller integrity throughout Goal F4.
