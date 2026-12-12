# Connector execution adapter (3D)

An execution driver (scheduled, continuous, interactive) is independent of Git transport. All drivers share the same Goal, task ledger, FSM, engineering activities and acceptance rules. Connector transport supports ordinary implementation and independent review turns even when the agent has no networked shell. It uses actual Git objects, CI on exact commits, and an **independent trusted transaction executor** (`connector_turn.py propose` / `apply-cas` / `reconcile`) with `GITHUB_TOKEN`-only split low-privilege verify -> high-privilege trusted seal/writeback, not invented local commit IDs or a second FSM.

## Adoption and boundary

Install the generic assets, then adapt the project CI from the current template: enable push checks for `forge/connector/claim/**` and `forge/connector/work/**`, retain the named protocol and real project test jobs, add the prepare/verify/seal steps and the `GITHUB_TOKEN`-only `trusted-tx-writeback` job (`needs: [protocol-gate, ...]`), and use full Git history. Claim project tests run on the request's parent; work tests run on the exact candidate. Keep the staging prefix out of Auto-PR, and trigger Auto-PR explicitly via `workflow_dispatch` (`head_branch`) when a `GITHUB_TOKEN`-pushed release branch needs PR automation. For an existing project, validate this wiring on an isolated fixture before permitting coordinated writes. Workflow and gate updates themselves go through an authorized maintenance PR, never an ordinary Connector turn.

The connector must support reading immutable Git commits/trees/blobs, creating trees and commits, creating a new staging ref, and a non-force ref update with an explicit expected old SHA (or delegating CAS ref publication to the trusted transaction job via `connector_turn.py apply-cas`). A generic file-update API or a connector that only offers PR creation is insufficient. Verify the actual branch head and read back commit parent/tree and generated blob SHAs. Use the connector's managed credentials; do not extract tokens. A timeout or ambiguous error is not success: run `connector_turn.py reconcile` to re-read the ref, accept only the exact proposed commit and matching lease, otherwise stop. Never reparent a stale candidate onto a new head.

### Capability self-check & hosted MCP compatibility

Before enabling Adapter 3D on any connector, verify that the connector exposes **all** required primitives below:

| Required 3D capability | Standard hosted GitHub MCP Server (e.g. `https://api.githubcopilot.com/mcp/`) | Required for 3D? |
| :--- | :--- | :--- |
| Read immutable Git commits / trees / blobs by SHA | Partial (file/commit reads; no raw Git object tree/blob write graph) | Yes |
| Create Git tree & commit objects with explicit `parents` | Not available (high-level file/push APIs only) | Yes |
| Create isolated staging refs (`forge/connector/{claim,work}/*`) | Supported (`create_branch`) | Yes |
| Non-force ref update with explicit `expected_old_sha` CAS | **Not available** (unless delegated to trusted CI `apply-cas`) | Yes |
| Atomic batch file deletion while preserving modes & binary blobs | **Not available** (single-file delete only) | Yes |
| `.github/workflows/*.yml` maintenance updates | **Unavailable by default** (OAuth token normally lacks `workflow` scope) | Maintenance PR only |

Standard hosted GitHub MCP Servers only satisfy ordinary file, branch, issue, and PR operations; they do **not** satisfy Adapter 3D's atomic `expected_old_sha` CAS and raw Git-object contract. Do **not** enable Adapter 3D against a standard hosted MCP server—use Native Git transport (or a custom Git-object-capable connector that passes every row above) instead.

CI must run the same project-owned checks as Native Git. Check the exact run head SHA, event, workflow, and every required job. A successful prepare or verify log alone is not a successful CI run. Claims and work must not change their own validation workflow or Forge scripts/configuration. This is a cooperative engineering control, not a security sandbox for hostile holders of repository write access. Low-privilege verification jobs run with read-only permissions and must not expose deployment secrets to unmerged code; only the downstream `trusted-tx-writeback` job receives `contents: write` (`GITHUB_TOKEN` only, zero long-lived PAT).

## 1. Read and prepare a claim

Read the configured integration ref and its lock at the same immutable SHA. Apply the normal completed/halted/active-lease precheck. Declare only capabilities that can actually be exercised (CI building a project is not proof of a local browser, subscription login or production target).

Create one request commit, parent = the observed integration SHA, whose only change is the new file `.agents/connector-request.json`:

```json
{"base_sha":"<observed full SHA>","owner":"<unique actual node/session ID>","capabilities":[]}
```

Create a fresh staging ref `forge/connector/claim/<unique-id>` at the request commit. Never land the request itself. The CI runner executes `connector_turn.py prepare --candidate <request SHA>`: it checks out the real parent on its configured integration branch in a temporary local clone and invokes `proto.py check/next/lock`. It emits a single `FORGE_CONNECTOR_RESULT=` JSON record with the exact base, request, plan, and generated lock/TASKS file contents and Git blob hashes. Required CI jobs must pass; project tests on the parent supply the baseline test result.

If the decision is CLAIM, construct a commit with the exact returned files and the original base as sole parent (or emit a proposal via `connector_turn.py propose`). Verify its tree, file hashes, lock owner/task/token and that the lease is not expired. Non-force CAS the configured integration ref from the original base to this commit (`connector_turn.py apply-cas`). Read back the exact head and lock; only then own the lease. An EXPIRED_RELEASE result is the FSM's exit-2 cleanup, not a claim; publish just its generated files and exit. Other results (including SKIP_INDEPENDENCE, an adapter-only refusal to self-review or review without known authorship) do not write integration state.

## 2. Execute and stage a turn

After a successful claim, use the normal engineering activities and read the actual product and context from the held commit. Work with the connector's immutable source and tree APIs; preserve unmodified blobs, file modes, and binary data. Do not copy a partial snapshot into a fictitious Git repository. The candidate must be a single commit whose sole parent is the exact held claim commit, with the lock unchanged. Preserve Goal obligations, task scope and append-only progress; identify the actual node, epoch, task and action. Independent REVIEW requires a fresh session and a distinct actual node identity, not merely a different string.

Stage the candidate at a fresh `forge/connector/work/<unique-id>` ref. CI invokes `connector_turn.py verify --candidate <candidate SHA>` to check lease/base, progress, the original `proto.py check`, strict `verify-diff` against the real lease base, and hygiene. The real project test job then runs its configured build/tests and `connector_turn.py seal --candidate <candidate SHA>`, which executes the claimed task's original verify_cmd, repeats deterministic checks, and calls the existing `proto.py unlock`. The seal record contains the exact generated unlocked lock blob, candidate/held SHA, owner, token and expiry.

## 3. Publish and reconcile

Only after all required CI jobs on the exact staged candidate pass, publish the unlock commit via `connector_turn.py apply-cas` (with pre-seal idempotent replay check: if the exact `candidate_sha` is already landed, return `ALREADY_COMMITTED` without creating a duplicate commit). Immediately confirm the post-CAS readback; on any timeout or ambiguous network error, call `connector_turn.py reconcile` to classify `COMMITTED`, `STALE_MOVED`, or `PENDING_UNAPPLIED`.

On a failed gate, correct the candidate under the same valid lease and use a new staging ref; do not land a failed candidate or falsify a gate. On interruption or lease expiry, stop writing and let the existing takeover FSM recover. Do not force-push, silently renew or recreate a lease. Retain staging refs until their outcome is known; project maintenance may remove them later. No automatic PR or merge is permitted from the reserved staging prefix.

This adapter handles ordinary engineering turns and trusted CAS publication; all L3 and final delivery obligations remain unchanged.
