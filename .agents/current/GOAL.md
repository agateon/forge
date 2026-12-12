# Goal F10: Forge v0.4.6 Final Delivery Closure (v0.4.7 Maintenance Fix)

## Scope
Complete focused delivery closure for Forge v0.4.6 without expanding architecture or repeating full self-bootstrapping experiments:
1. Enforce strict content binding (`product_tree_digest`, release-seal metadata allowlist, and `RELEASE.json` match) in `proto.py integrate-bare` and `proto.py integrate-gitea` so unverified post-candidate changes cannot pass via Git ancestry alone.
2. Execute a real live GitHub Connector trusted transaction end-to-end on `agateon/forge`, verifying low-privilege verification/sealing, high-privilege `trusted-tx-writeback` atomic CAS writeback, and candidate workspace security boundaries.
3. Fix `dev/auto-dev` `protocol-gate`, release maintenance version `v0.4.7`, promote the trusted controller, and synchronize `main`, `dev/auto-dev`, and delivery status with honest recording of unobserved capabilities.

## Acceptance Criteria
- **F10-C1**: `proto.py integrate-bare` and `proto.py integrate-gitea` strictly verify that the actual integrated commit matches the accepted `RELEASE.json` candidate's `product_tree_digest` and contains no unverified post-candidate product or protected-config changes, backed by negative tests on both Bare Git and live Gitea 1.23.7.
- **F10-C2**: Real live GitHub Connector trusted transaction completes on `agateon/forge` (`protocol-gate` + `unit-tests` + `connector-seal` -> `trusted-tx-writeback` advancing `origin/dev/auto-dev` via `GITHUB_TOKEN`), `dev/auto-dev` `protocol-gate` is green, and `main`/`dev/auto-dev`/delivery index are synchronized.
