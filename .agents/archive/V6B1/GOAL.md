# Goal V6B1: Forge v0.6.0-beta.1: Autonomous User Entry, Control Surface, Intent Revision, and Net-Gain Proof

- **Goal Obligation Digest**: `e6f2fd0aea66ff6827610b178a8a65d79399d1561f3cb029ad9d5298ce81d067`

## Authority Refs

- [`RELEASE_POLICY.md`](../../../RELEASE_POLICY.md)
- [`runtime/PROTOCOL.md`](../../../runtime/PROTOCOL.md)
- [`runtime/manifest.json`](../../../runtime/manifest.json)

## Acceptance Clauses

- **V6B1-C1**: Modularize forge-loop.py so every runtime/scripts/**/*.py stays <= 2,000 lines, enforce project-local .agents/.gitattributes LF evidence fidelity, harden Windows verify_cmd escaping & stale proof refresh, add first-class dsh/deepseek-harness discovery, and align RELEASE_POLICY.md §2.3 with SemVer pre-release tooling.
- **V6B1-C2**: Implement original user intent preservation (raw input or controlled ref bound to Goal and passed on demand to Workers and independent Reviewers) and deterministic user correction concurrency guard (atomic goal_revision increment, stale-revision interception at deliver-result/settle, targeted evidence invalidation preserving unaffected work).
- **V6B1-C3**: Implement unified user CLI entrypoint and control surface (forge run, status, pause, stop, resume, revise) supporting natural language or --input file, optional --detach background run, honest status semantics, lease/fencing + subprocess cancellation on stop/pause, and manual Git change detection on resume.
- **V6B1-C4**: Implement automatic main/child session telemetry recording (run_id, goal_id, harness, model/provider, failure_type, elapsed_ms, settle_status, tokens/cost with UNKNOWN fallback) and low-friction compact dispatch output reducing unnecessary .agents/ source reads.
- **V6B1-C5**: Run real isolated-workspace verification of the v0.6.0-beta.1 candidate with Linux opencode CLI, publish concise user run/control docs and traceable net-gain/limitations summary, pass all hard redlines (<=2,000 LOC, SKILL.md <=12,004 bytes, zero third-party deps) and full unit test + CI gates for v0.6.0-beta.1.
