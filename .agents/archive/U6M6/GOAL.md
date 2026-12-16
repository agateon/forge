# Goal U6M6: Forge v0.5.8: Delivery-Fact Release Closure, Strict Deterministic Verify Reuse, and Narrow CI Scope

- **Goal Obligation Digest**: `476147b29b5cad7ec61988981f02215f5d3f2d052ef6754a5498762150dbda37`

## Authority Refs

- [`runtime/PROTOCOL.md`](../../../runtime/PROTOCOL.md)

## Acceptance Clauses

- **U6M6-C1**: Harden `proto.py complete-release` to verify actual delivery facts in the corresponding hosting environment (reusing `hosting.detect_git_authority`, remote/default-branch delivery ref resolution, commit ancestry or exact `product_tree_digest` + accepted `RELEASE.json` verification on `default_branch`, and strict `--merge-sha` validation on `default_branch`); reject marking accepted-but-undelivered releases as `completed`/`COMPLETED` solely because `check --require-release` passed or an unverified `--merge-sha` was supplied.
- **U6M6-C2**: Tighten `proto.py run-verify` default receipt reuse to fail closed unless the task explicitly declares deterministic reuse eligibility (`verify_deterministic: true` / `deterministic: true`) and has no disqualifying attributes (never reuse `T001`/`T998`/`T999`, `independent: true`, real/live/target environment, `node_requirement`, or `EXPERIENTIAL_OBLIGATION_KINDS` in task or mapped `ACCEPTANCE.json` clauses; never chain-reuse an already-reused receipt); accurately preserve original executor (`owner`), original execution time (`executed_at`), and full evidence provenance (`reused_from_task`, `reused_from_receipt`, `reused_from_receipt_sha256`, `reused_at`, `reused_by`, `original_head_sha`, `original_execution_source`).
- **U6M6-C3**: Narrow `templates/.github/workflows/ci.yml` `project-tests` skipping strictly to explicit coordination and administrative state paths (never treating the entire `.agents/` directory as zero-business-impact so changes to `.agents/scripts/**`, `.agents/config.json`, `.agents/controller-version.json`, `.agents/PROTOCOL.md`, `.agents/PLAYBOOK.md`, `GOAL.md`, `ACCEPTANCE.json`, and `RELEASE.json` still trigger `project-tests`), align `paths-ignore` and documentation (`templates/.github/workflows/ci.yml`, `runtime/PROTOCOL.md`, `docs/ADOPTION-GUIDE.md`) with actual trigger behavior, add negative regression tests, sync `.agents/` assets, bump `VERSION=0.5.8`, pass full pytest on live Gitea 1.23.7 + CI green, and preserve historical tags and `.agents/archive/**`.

## Anti-Goals

- Do NOT expand scope beyond the 3 explicit closure items or add new subsystems.
- Do NOT continue exploring uncertain Gemini Task adapter mechanics.
- Do NOT modify `.agents/archive/**` or move historical tags (`v0.5.3`–`v0.5.7`).
- Do NOT access `randomgitsrc/agateon-next-s0-staging` or `randomgitsrc/agateon`.
