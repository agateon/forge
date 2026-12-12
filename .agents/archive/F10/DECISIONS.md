# Decisions (Goal F10)

- **D1001**: Enforce strict `product_tree_digest` + release-seal metadata allowlist + `RELEASE.json` byte-equality content binding in `cmd_integrate_bare` and `cmd_integrate_gitea` via a shared helper in `runtime/scripts/proto.py` (zero new architecture layers).
- **D1002**: Execute `T1001` via a real live GitHub Connector trusted transaction (`forge/connector/work/**` on `agateon/forge`) using the promoted `v0.4.6` controller on `main`.
