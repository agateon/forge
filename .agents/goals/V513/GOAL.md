# Goal V513: Agateon Forge v0.5.13: Kernel Modularization, Elastic Multi-Harness Closure, Dual-Layer CLI, forge guard & Standard Packaging

- **Goal Obligation Digest**: `27191693574b8ff57dae1a8471fea269d9459fca5511ab34a622742db6fb5a47`

## Authority Refs

- [`runtime/manifest.json`](../../../runtime/manifest.json)
- [`pyproject.toml`](../../../pyproject.toml)

## Acceptance Clauses

- **V513-C1**: Extract unified storage adapter runtime/scripts/forge_lib/state_store.py, decompose runtime/scripts/proto.py into a thin facade (<=800 lines, re-exporting all public symbols) plus 7-9 domain submodules in runtime/scripts/forge_lib/ (each <=2000 lines, 0 non-stdlib imports), split coordination.py by lease/DAG vs integration/release gates, register all new assets in runtime/manifest.json, clean stale .agents/current/ references in runtime/manifest.json and runtime/PROTOCOL.md, and fix .agents/config.json drift at T999.
- **V513-C2**: Preserve zero-config single-harness default while adding optional config.json harness_routing (implement/review/meta_audit primary/fallback queues) and automatic failover on rate-limit/quota/unavailable/repeated timeout in forge-loop.py with PROGRESS.jsonl routing audit fields; bring deterministic RELEASE_OR_RECOVER (integrate-bare, integrate-gitea, complete-release) and ROLLOVER pre-archive steps under run-auto --apply.
- **V513-C3**: Refactor runtime/skills/autodev-protocol/SKILL.md to <=15 KB progressive-disclosure entrypoint (passing startup/routing/contract tests) and establish a dual-layer CLI where default --help shows <=8 primary commands (init, guard, goal, run, status, verify, release, archive), low-level primitives live under internal <subcommand>, and all legacy top-level subcommands remain silently supported with identical schema.
- **V513-C4**: Deliver stateless lightweight forge guard (init [--with-ci], verify --cmd, check [--review-file]) without creating/mutating coordination.json/GOAL.md/TASKS.yaml or forcing dev/auto-dev branch switch, rejecting stale receipts and same-session self-review; and deliver read-only forge status --brief and self-contained zero-CDN forge status --html --out <path>.
- **V513-C5**: Complete pyproject.toml [build-system] and [project] metadata (0 runtime deps) with thin src/agateon_forge/ wrapper bundling runtime/ as package data and exposing forge = agateon_forge.cli:main without polluting global site-packages top-level proto/forge_lib; update templates/install.sh for all split runtime/manifest.json submodules with air-gapped dual-anchor SHA/manifest verification and atomic rollback.
- **V513-C6**: Mark unverified native CLI session_continuation in config_policy.py as experimental: true and off by default unless explicitly enabled; deliver 5-min zero-network examples/guard-demo/ runnable counterexample script; trim README.md, README.zh-CN.md, and docs/ADOPTION-GUIDE.md under single-source-of-truth discipline; and complete v0.5.13 VERSION, CHANGELOG.md, .agents/ controller sync, .agents/config.json drift fix, TRUSTED_CONTROLLER_SHA promotion, and full unfiltered pytest/CI green.

## Anti-Goals

- Zero third-party runtime dependencies under runtime/ (AST scan must report 0 non-stdlib imports).
- 100% backward compatibility across all 39 existing tests/unit/test_*.py files, import proto public symbols, legacy top-level CLI subcommands, and .agents/coordination.json schema.
- Development slices T101-T205 must NEVER modify .agents/ or .github/workflows/ci.yml TRUSTED_CONTROLLER_SHA; controller sync and .agents/config.json drift cleanup are strictly reserved for T999.
- No external database/daemon services and no public-network credential actions (e.g. twine upload) inside the autonomous Goal.
- Standard wheel packaging must use src/agateon_forge/ thin wrapper and must NOT pollute global site-packages top-level proto or forge_lib namespaces.
