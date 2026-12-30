# Goal W531: General-purpose autonomous engineering efficiency improvements

- **Goal Obligation Digest**: `bd1e04a09c67b735ab51dbf000ebd09e4703a8ae46f85f78bf5a39d661862024`

## Authority Refs

- [`README.md`](../../../README.md)
- [`RELEASE_POLICY.md`](../../../RELEASE_POLICY.md)
- [`.agents/PROTOCOL.md`](../../../.agents/PROTOCOL.md)

## Acceptance Clauses

- **W531-C1**: Deterministic control-plane offload: execute T000 baseline checks in-driver with 0 LLM invocations, automate ACCEPTANCE.json scaffold and origin/main ancestor precheck in init-goal, support safe in-lease plan-update, and eliminate redundant zero-gap T998/T999 overhead without weakening independent review.
- **W531-C2**: Conservative stack-neutral verification reuse and product-tree evidence binding: reuse verified run-verify receipts in driver-settle when (product_tree_digest, verify_cmd, env_fingerprint) match with an explicit --force-verify escape hatch, decouple evidence validity from volatile governance lock HEAD moves, and preserve W530-C1/C2 negative-case rejections.
- **W531-C3**: Multi-signal stall detection and recoverable execution: add layered liveness monitoring in forge_lib/liveness_ops.py combining structured JSONL event/repeat-loop tracking (adapter capability-detected) with cross-platform process-tree/CPU/workspace activity fallback for FORGE_HARNESS_CMD, avoiding false kills on silent active builds while cleanly terminating real hangs/loops and preserving workspace state.
