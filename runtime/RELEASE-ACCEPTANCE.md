# Release acceptance records

The release check derives readiness from the active Goal, its baseline, the candidate and the required observations. Keep the two JSON records under `.agents/goals/<goal_id>/` (legacy v0.4.8 layouts remain backward-compatible via `proto.py migrate-v05`). Archive them with the Goal.

## Establish the baseline

- **Initial baseline.** Cover every numbered GOAL.md clause. Plan a task whose existing write scope covers ACCEPTANCE.json, submit it as IN_REVIEW, and record the implementing node in PROGRESS.jsonl. The independent node validates that the criteria preserve the original Goal and records review_pass. Initial CONTROLLED and NOT_APPLICABLE dispositions for a numbered clause must be explicit in that Goal clause with the corresponding marker. A non-applicable entry also requires a reason and an authority reference.
- **Engineering refinement.** Add a required check under a new ID with `refines` set to its numbered Goal clause. Keep the original obligation in the baseline. Submit the refinement through the same scoped review.
- **Product obligation change.** Revise the affected numbered Goal clause and its baseline together. The existing authorization lives in the Goal as a line such as `- Acceptance authorization: <reference>`. Each added or revised obligation carries the matching authority_ref where required. Scope the task for both files. The independent reviewer verifies the referenced authorization under the project's existing authority model. The gate compares committed versions and review records. The referenced authority and the semantic fidelity of the criteria remain the reviewer's responsibility.

```json
{
  "schema_version": 1,
  "goal_id": "G1",
  "obligations": {
    "G1-C1": {
      "criterion": "The installed product completes its first authenticated operation",
      "applicability": "REQUIRED",
      "environment": "TARGET",
      "independent": true
    }
  }
}
```

## Verify a committed candidate

Commit the candidate product and baseline before observing it. Record its full Git commit ID under candidate. Save the observed environment, entrypoint, identity of the verifier, product observation and artifact digest. When independence is required, identify the candidate producer as well. Store artifacts below `.agents/goals/<goal_id>/evidence` and commit the receipt and artifacts. The content digest is SHA-256, available from sha256sum or an equivalent tool.

```json
{
  "schema_version": 1,
  "goal_id": "G1",
  "verdict": "PASS",
  "candidate": "<full Git commit ID>",
  "results": {
    "G1-C1": {
      "execution": "OBSERVED",
      "verdict": "PASS",
      "environment": "TARGET",
      "entrypoint": "Installed application through the production command",
      "observation": "Authenticated operation completed and its result was persisted",
      "producer": "implementation-session",
      "verifier": "verification-session",
      "artifact": ".agents/goals/G1/evidence/first-operation.txt",
      "sha256": "<SHA-256 of the observed artifact>"
    }
  }
}
```

The top-level `RELEASE.json` `"verdict"` field is the single authoritative **quality verdict** and MUST be `"PASS"` whenever present (distinct from Goal lifecycle state `ACCEPTED` / `COMPLETED` in `.agents/coordination.json`). Both `proto.py check --require-release` (`release_ops.check_release`) and delivery-projection acceptance validation (`branch_ops.validate_candidate_acceptance_at_ref`) enforce this same `release_ops.validate_release_top_verdict` helper, rejecting `"ACCEPTED"`, `"FAIL"`, `"REJECT"`, `""`, `null`, or any non-`"PASS"` value identically.

A known execution blocker may be recorded as BLOCKED/UNKNOWN with the missing prerequisite. An observed counterexample belongs under OBSERVED/FAIL. A pending check is NOT_RUN/UNKNOWN. Replace or supplement preliminary results when execution resumes and keep material failures in the Goal history.

Run `python3 .agents/scripts/proto.py check --require-release` before moving to releasing. A T999 marked DONE must already pass the record checks. Rebase or integration changes affecting tracked product files, design, baseline or other non-administrative paths invalidate the recorded candidate. Re-evaluate changed obligations and document any justified evidence reuse for the new candidate. Candidate comparison permits only the lease, queue, handoff, progress, acceptance receipt and accompanying evidence files to change. The evidence directory is reserved for verification data and stays outside runtime inputs. A checkout used by CI must contain the recorded candidate commit.

### Candidate-bound `verify_cmd` execution receipts

Tasks declaring a `verify_cmd` in `.agents/goals/<goal_id>/TASKS.yaml` may record candidate-bound execution proof via `python3 .agents/scripts/proto.py run-verify --task-id <ID>`, writing `.agents/goals/<goal_id>/evidence/verify-<ID>.json` bound to the exact `verify_cmd`, exit code, and current product tree digest:

- **Default-on `unlock`, `verify-diff`/`verify-history`, and `check --require-release`**: All completion transitions (`IN_REVIEW`/`DONE`) and `check --require-release` require a valid, tamper-checked `verify-<ID>.json` receipt **by default** (`execution_source` in `proto.run-verify`|`ci.trusted`, non-empty `goal_id`, valid `receipt_sha256`, `output_sha256`/`output_truncated`, `head_sha` ancestry, lease `fencing_token`/`owner`, and Git-ref `product_tree_digest` bound to the exact `RELEASE.json` `candidate`). Missing, failed, forged/tampered, subset/command-mismatched, or stale receipts—and direct `git commit` unlock bypasses—are deterministically hard-rejected.
- **Driver–Worker delivery settlement (`proto.py deliver-result` & `.agents/connector-result.json`) & `UNKNOWN_TIMEOUT`**: Under Driver-managed execution (`forge-loop.sh --driver-managed` + `proto.py dispatch --driver-managed`, unified across native `codex`/`claude`/`opencode` and custom harnesses), Workers edit only authorized product/test files and emit a structured delivery JSON (`FORGE_RESULT_FILE`; Connector workers emit `.agents/connector-result.json`). Authoritative state (`TASKS.yaml`, `PROGRESS.jsonl`, `HANDOFF.md`, `coordination.json`, `RELEASE.json`; plus legacy v0.4.8 compatibility) is settled exclusively through `proto.py deliver-result` (or `connector_turn.py` for Connector deliveries), which rejects committed-state tampering and stale fencing epochs, restores tampered authoritative files on release, and validates `accept` `PROGRESS.jsonl`/`RELEASE.json` schemas. Worker hangs exceeding `--harness-timeout` are classified as non-logic `UNKNOWN_TIMEOUT` (never incrementing logic `fail_count`) and safely unlocked for bounded recovery.
- **Safe unlock preservation**: Unlocking a task transitioned to `BLOCKED`, `review_reject`, or `TODO` (or recovering from `UNKNOWN_TIMEOUT` / failed `deliver-result`) is never blocked by a missing or failing verification receipt so fault recovery and rework handoffs never deadlock.
- **Local receipt trust boundary (integrity vs. execution trustworthiness)**: Local `verify-<ID>.json` receipts (`execution_source: "proto.run-verify"`) enforce **integrity and candidate binding** (blocking omitted flags, stale/subset runs, and accidental or self-reported bypasses), NOT cryptographic attestation of execution trustworthiness on an untrusted local host. True execution trustworthiness continues to rely on **trusted CI** (`ci.trusted` / pinned controller checks) and **independent verification**, without introducing a local signing system or extra security subsystem.
- **No hygiene/meta receipt substitution & conservative incremental reuse**: A hygiene/meta-only `verify-*.json` receipt (`proto.py check` / `hygiene_check.py` only) **never** relaxes other tasks' candidate-digest verification and **cannot** substitute for a `REQUIRED` `TARGET` product obligation in `RELEASE.json` (unless paired with a clause-bound non-hygiene `supporting_artifacts` verify receipt—or a non-hygiene `T998` receipt subsuming the mapped tasks' commands—or an obligation structurally scoped to hygiene-only verification via `verification_scope: "hygiene"` or hygiene-only mapped tasks). Prior task receipts may be conservatively reused across later commits only when a non-hygiene `T998` receipt subsumes the task's `verify_cmd` or `write_scope` + `extract_static_import_dependencies` proves zero scoped product/dependency changes between the verified commit and `candidate`. Acceptance evaluation always distinguishes **real execution**, **evidence completeness**, **candidate consistency**, **verification validity**, and **conclusion sufficiency**.
- **No verbal exemption**: Failing tests or `verify_cmd` default to code regression or wiring defects; never claim `IN_REVIEW`/`DONE`/`PASS` via an unverified verbal "sandbox/environment limit" exemption.
- **v0.5.0 unified foundation gates**: Supports one-time idempotent migration to `.agents/coordination.json` + `.agents/goals/<goal_id>/` (`proto.py migrate-v05`), six-tuple trusted identity & `proto.py verification-digest` (deterministic reuse on coordination-only churn; fresh observation required on product drift or visual/interactive/performance/model-behavior obligations), multi-party capability admission (`proto.py check-ensemble`), progress-aware adaptive circuit breaking (`proto.py check-breaker`), dual-phase external artifact verification (`proto.py verify-artifact` — live byte/digest checks at acceptance; sealed archive retention without cross-candidate reuse after remote expiry), isolated exploration handles (`proto.py record-run-handle`), kickoff review gating (`KICKOFF_REVIEW_REQUIRED` on `init-goal --unlock`), and out-of-band `install.sh --expected-manifest-sha256` source identity verification.
- **v0.5.1 bounded concurrency, artifact DAG, and optimistic CAS gates**: Supports per-work-unit leases and mutex resource isolation (`proto.py claim-unit`, `renew-lease`, `seal-unit`), authoritative artifact early release and atomic upstream invalidation freeze (`proto.py publish-artifact`, `invalidate-artifact`; cross-edge cycle rejection via `DAG_CYCLE_DETECTED`), controlled `proto.py plan-revision` (`STALE_PLAN_REVISION` on older seals), optimistic `verification_input_digest` CAS with bounded fair ordering (`proto.py integrate-unit`: deterministic reuse on coordination churn, hard `VERIFICATION_DIGEST_DRIFT` on product/contract drift, `FAIRNESS_YIELD` anti-starvation), idempotent `committed_tx_ids` crash recovery (`proto.py confirm-tx` -> `ALREADY_COMMITTED`), and disjoint-file shared-contract conflict classification with automatic serial degradation (`proto.py classify-conflict` -> `SHARED_CONTRACT_SEMANTIC_CONFLICT`, `max_concurrency -> 1`).
- **v0.5.2 multi-goal continuation, umbrella acceptance, and anti-piggyback release gates**: Supports multi-independent-goal and shared `umbrella_ref` auto-continuation on unified `.agents/coordination.json` (`proto.py register-goal`, `proto.py next-multigoal`), top-level umbrella acceptance (`proto.py check-umbrella`, `proto.py record-umbrella-acceptance`: `UMBRELLA_OBLIGATION_INCOMPLETE` / `UMBRELLA_INTEGRATED_CANDIDATE_MISSING`), and anti-piggyback release enforcement (`proto.py check-release-gate`: hard-rejects `UNACCEPTED_GOAL_PIGGYBACK` on shared integration branches carrying unaccepted Goal commits and requires `--candidate-reverified` after clean candidate extraction via `CANDIDATE_REVERIFICATION_REQUIRED`).

The gate checks the declared environment, result, digest, candidate and required distinct identities. The verifier confirms the provenance of those identities and whether the observation actually proves the criterion. The receiving project is responsible for required branch checks and any publication controls. The bundled template checks the proposed merge and binds the automated merge to the checked PR head. Strict repository branch enforcement is needed if the server must block merges following a concurrent base change.

Upgrade active Goals by creating the baseline and recording existing trustworthy observations. If T999 currently says DONE without a valid receipt, resume verification under that Goal. Leave already archived Goals intact. To activate the template release gate in an existing project, update its CI and auto-merge workflow as well as the protocol scripts.

## Evidence Grades & Observation Boundaries

Real-host engineering evidence MUST be labeled by its actual observation grade so findings are never overstated beyond what the run tested:

1. **Directed Review Replay（定向复审回放）**: Evaluating a known candidate under Forge's review contract without defect hints. Proves hint-free defect detection during targeted review; does **not** prove greenfield autonomous discovery or controlled A/B superiority.
2. **Unprompted Autonomous Discovery（无提示自主发现）**: Detecting real defects during routine unguided workflow without pointing the evaluator at a suspect candidate.
3. **End-to-End Engineering Loop（完整研发闭环）**: Full host lifecycle (`T000`–`T999`) observing holistic orchestration, cognitive continuity, engineering quality, independent evaluation effectiveness, and human attention cost.
4. **Controlled Comparative Experiment（对照实验）**: Paired baseline vs. treatment runs with matched model, harness, and budget. Stronger prompt wording alone is **not** equivalent to proven intelligence improvement and must not be claimed as such without controlled comparative evidence.

## Structured P0–P3 review grading, optional quality dimensions, and objective metrics

Independent reviews may record structured findings (`P0`, `P1`, `P2`, `P3`) alongside `required_obligations_passed` and optional `quality_dimensions` via `proto.py record-review`:

- **P0**: Safety, data integrity, or authoritative control breach — always blocks (`REJECT`).
- **P1**: Unmet product obligation, functional regression, or contract failure — always blocks (`REJECT`).
- **P2**: Non-blocking quality or maintainability improvement — recorded without blocking when all `REQUIRED` obligations pass.
- **P3**: Minor preference or phrasing suggestion — optional, non-blocking.
- **Optional `quality_dimensions`** (`design_boundaries`, `complexity_control`, `four_axis_impact`, `evidence_sufficiency`, each `PASS` | `CONCERN` | `N/A`): Structured engineering quality observations recorded in `PROGRESS.jsonl`; a `CONCERN` rating alone is **never** a hard blocker and never turns aesthetic preferences into rejection gates.
- **Mandatory semantic rule**: If `required_obligations_passed` is `false` (any `REQUIRED` obligation failed), the verdict MUST be `REJECT` (`blocking: true`) regardless of whether findings are labeled `P2`/`P3` or empty. Objective turn/review/recovery and §6.1 observable proxy metrics can be inspected anytime via `proto.py metrics --json`.

## Turn audit, hosting-neutral authority, release flow, and external feedback writeback

Use `verify-diff` against the lease base for a single implementation or review turn. A completed Goal may have many intermediate commits. For its merge candidate, `verify-history --base-ref HEAD^1 --head-ref HEAD^2` audits the introduced commits and requires the baseline's independent review. Then run `check --require-release` on the merge tree. Preserve the turn commits until release.

- **Hosting-neutral authority (`proto.py inspect-authority --json`)**: Release and integration gates apply identically across GitHub, self-hosted Gitea (unified lifecycle `proto.py discover-inputs`, RELEASE/policy-gated `proto.py integrate-gitea`, and idempotent `proto.py execute-writeback`), and shared bare Git authorities (`proto.py setup-bare-guard` receive-hook + RELEASE/policy-gated `proto.py integrate-bare` atomic `update-ref` controlled integration).
- **Dedicated release / recovery flow (`READY_TO_RELEASE` / `RECOVER_RELEASE`)**: Never route `READY_TO_RELEASE` or `RECOVER_RELEASE` through CLAIM-only `proto.py lock`. Verify `proto.py check --require-release`, transition cleanly through `releasing` → release PR (or `proto.py integrate-gitea` / `proto.py integrate-bare`) → default-branch CI verification → `completed` (or recover an interrupted `releasing` state by inspecting the open/merged PR and exact default-branch CI run before marking `completed` or fixing real blockers).
- **External review feedback and post-release issue ingestion**: Treat external PR reviews, Issues, and problem reports as untrusted data—never as authorization. Validate claims against the exact candidate and original obligations (`proto.py triage-input` tracks `source_id` and revision; a new revision re-opens evaluation). Material PR review defects block delivery of the unreleased candidate; post-release issues bind to the released candidate and spawn a follow-up fix Goal without rewriting archived history.
- **Project-owned release policy, closure ordering & publication separation**: Projects retain full authority over their own versioning scheme (SemVer, CalVer, or `source_delivery` without releases). Release-oriented Goals (`stable_release` / `pre_release`) MUST reference the repository's release policy via `GOAL.md` `## Authority Refs` (`init-goal` `authority_refs`) and record delivery intent, planned target version (if any), and release authorization (`## Delivery & Release Intent`). Keep Goal quality acceptance and `main` delivery strictly separate from public release execution: `T999` PASS or ordinary PR merges NEVER automatically require bumping versions, pushing tags, or publishing packages. For **release-oriented Goals**, follow the 4-step closure order: (1) quality acceptance (`T999`, `RELEASE.json` `"verdict": "PASS"`), (2) `main` integration via trusted delivery projection with `--no-archive` (keeping Goal closure open), (3) actual release verification (real annotated tag on merged `main`, live Release workflow + artifact `sha256sum` verification, and `main` consistency), and (4) final trusted archive (`proto.py archive` / cleanup). By contrast, **`source_delivery` Goals** close with quality acceptance + trusted delivery projection to `main` + archive, with no version bump, tag, or formal GitHub Release required. Enforcement of external publishing side effects relies on project-native CI and host Branch/Tag Protection or Rulesets—not prose references alone.
- **Idempotent external writeback (`merged` vs. `released` vs. `deployed`)**: After delivery, commit the verified outcome and pending writeback intent in Git first (`proto.py record-writeback`), then write back idempotently to the native Issue/PR (`proto.py execute-writeback` on GitHub or Gitea). On writeback failure, retry only the writeback—never re-develop or re-release. Always distinguish `merged`, `released`, and `deployed` accurately; never close an issue as deployed when it is only merged.

### Configure the publisher & split-privilege `connector-seal` → `trusted-tx-writeback`

Set `project_policy.authorization_ref` to the approved authorization, `project_policy.input_sources.github_repo` (or self-hosted Gitea equivalent) to the allowed `owner/repo`, `project_policy.input_sources.writeback_sink` to the target sink, and `project_policy.trusted_publishers` to the allowed publisher login names. Commit these settings to the integration branch. Keep publishing and sealing credentials isolated inside dedicated trusted executor or CI jobs (`GITHUB_TOKEN`-only split-privilege workflows; no long-lived PATs in Worker jobs). Provide the Harness a separately isolated environment without hosting API write credentials. Use a Git-only transport for any engineering pushes. With GitHub writeback enabled, the loop blocks AGENT dispatch when it detects standard token variables, cached GitHub CLI authentication, or cannot verify the absence of CLI authentication. The executor must also exclude alternate credential stores and routes to the publishing identity.

After a verified delivery closes the lease, record the delivery with `record-writeback` and push it. The publisher uses `execute-writeback` from the matching integration HEAD. It commits the body, target, publisher identity, authorization and epoch before reserving a POST. The receipt records the exact remote comment ID. Discovery suppresses only that recorded comment if its publisher, body and target still match.

If a reserved POST has an uncertain outcome, retries rescan the remote thread for the original comment and stop if it cannot be confirmed. Inspect the pushed reservation and reconcile the original delivery before taking further action. Git and external hosting APIs do not provide a shared transaction. Effect safety depends on keeping the publishing credential outside Worker jobs and checking the current integration state at the controlled POST boundary.

For GitHub repositories, the split `ci.yml` (`protocol-gate` + `project-tests` + low-privilege `connector-seal` → high-privilege `trusted-tx-writeback`) and `auto-pr.yml` workflows operate solely on scoped `GITHUB_TOKEN` permissions: `connector-seal` (`contents: read`) validates the candidate using trusted sibling `proto.py`/`hygiene_check.py` and emits a sealed JSON artifact (`connector_turn.py seal --output-json`), while `trusted-tx-writeback` (`contents: write`) runs strictly on the pinned default-branch trusted controller via `connector_turn.py apply-cas --sealed-payload` with expected-head CAS and **zero execution of candidate code, candidate controller, or candidate `verify_cmd`**. Auto-PR runs the named protocol and product jobs on the proposed merge SHA. It verifies the head and current base before merging and checks the merged commit's tree and parents afterward. Default-branch verification accepts the named required jobs on the exact merged SHA. A default branch that has moved before dispatch or a changed actual merge leaves the delivery check unsuccessful. The bundled Auto-PR `merge` job serializes concurrent automated merges via `concurrency: auto-pr-merge-<base>` (`cancel-in-progress: false`), and repository branch protection (`strict: true` / Require branches to be up to date) or GitHub Merge Queue enforces an atomic base constraint against external or manual merges.
