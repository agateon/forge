# Goal V6B1G1: Upgrade Entrypoint, Thin-Repo Agent Usability & Drift-Free Docs Governance

- **Goal Obligation Digest**: `d903a6bea13c18d43df7531957abc0433b4bd5f0cfd3a2802f5c213a70b1ad9d`

## Acceptance Clauses

- **V6B1G1-C1**: CLI `--to-thin` migration fails closed when an active Goal exists (checking `.agents/coordination.json` `active_goals` and legacy `.agents/current/`), ensures `.agents/.gitattributes` LF rules are materialized, upgrades legacy un-delimited `AGENTS.md`/`CLAUDE.md` files without losing custom user prose, and updates `_DEFAULT_THIN_HOST_ENTRYPOINT_MD` with concise progressive-disclosure control commands (`forge run/status/pause/resume/revise/doctor`) and zero hardcoded versions or counts.
- **V6B1G1-C2**: Upgrade entrypoints and docs (`README.md`, `README.zh-CN.md`, `docs/ADOPTION-GUIDE.md`, `docs/research/README.md`) eliminate stale prerelease drift (`0.6.0-alpha.2`) and hardcoded counts (`30+`, `20-line`), accurately reflect Thin-Repo default (`forge install --mode thin` vs `--mode vendored`) and `v0.5.x -> Thin-Repo` migration, index `v0.6-beta1-net-gain-and-verification.md` with 0 unindexed research files, and preserve `docs/research/v0.5-unified-product-architecture.md` and `.agents/archive/**` untouched.
