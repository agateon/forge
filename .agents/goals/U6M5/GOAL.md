# Goal U6M5: Forge v0.5.7: Low-Friction Execution, Trusted Transaction Closure, and Verification Economy

- **Goal Obligation Digest**: `b6a85a29f6f753d48e2c6c0b3bde83d082ba922780bcd1577cecef1b73778afd`

## Authority Refs

- [`runtime/PROTOCOL.md`](../../../runtime/PROTOCOL.md)

## Acceptance Clauses

- **U6M5-C1**: Add deterministic compound Driver CLI commands (`driver-begin` and `driver-settle`) reusing existing dispatch/lock/deliver-result/verify-diff semantics to cut per-slice mechanical round-trips and context bloat in non-shell-spawning Harness environments without restricting forge-loop.sh or other modes; fix relative `repo_root` (`Path('.')`) false-positive failure in `coordination.verify_evidence_artifact` while preserving symlink escape protection; inline concrete `result_template` in dispatch/driver-begin and improve `validate_worker_delivery` diagnostics (e.g., `role` vs `delivery_type`); align SKILL.md and gemini-task-sandbox.md by capability characteristics rather than brand lock-in.
- **U6M5-C2**: Resolve both T999 bootstrap conflicts: (a) include `{goal_rel}/RELEASE.json` in default T999 `write_scope` and allow legacy T999 without explicit `write_scope` to update only its own `RELEASE.json` in `deliver-result`, (b) validate `verify-T999.json` meta-receipt via `candidate` ancestor-of `receipt.head_sha` + matching `product_tree_digest` instead of requiring post-candidate lock commit to precede `candidate`; add protected `proto.py complete-release` CLI command transitioning legacy `lock.json` to `completed` and unified goal status to `COMPLETED` after `check --require-release` passes (eliminating manual lock edits); support `integration_branches` list in `.agents/config.json` plus local non-tracked binding (`FORGE_INTEGRATION_BRANCH` / git config `forge.integrationBranch`) without building a multi-branch scheduler.
- **U6M5-C3**: Preserve full `compute_product_tree_digest` integrity (no coarse file exclusion) while extending `_conservative_incremental_reuse_holds` so non-hygiene product receipts safely reuse across pure `doc_only_globs` changes (outside protected_docs, write_scope, static deps, shared contracts, and build/test configs), and support controlled same-candidate identical-`verify_cmd` receipt reuse in `cmd_run_verify` (recording `reused_from_task`, opt-out via `--no-reuse`); layer `templates/.github/workflows/ci.yml` so `protocol-gate` runs on every push while heavy `project-tests` skips pure `.agents/` state pushes yet runs on all product changes and formal candidates (documenting GitHub Actions as optional reference integration); record Recteon G3 7-item attribution & real verification evidence, sync `.agents/` assets, bump VERSION=0.5.7, pass full pytest against live Gitea 1.23.7 + CI green, and preserve historical tags and `.agents/archive/**`.

## Anti-Goals

- Do NOT add new schedulers, persistent daemons, parallel acceptance/state systems, or new architectural layers.
- Do NOT coarsely exclude files from `compute_product_tree_digest` or weaken candidate binding, CAS, fencing, or independent evaluation gates.
- Do NOT make GitHub Actions or Gemini Task a universal prerequisite of Forge core protocol.
- Do NOT modify `.agents/archive/**` or move historical tags (`v0.5.3`, `v0.5.4`, `v0.5.5`, `v0.5.6`).
- Do NOT access `randomgitsrc/agateon-next-s0-staging` or `randomgitsrc/agateon`.
