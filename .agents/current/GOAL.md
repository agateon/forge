# Goal F2: Forge v0.3.1 Independent Production Acceptance & Autonomous Convergence

## Authority Refs

- [`docs/research/v0.3-product-baseline.md`](../../docs/research/v0.3-product-baseline.md)
- [`runtime/PROTOCOL.md`](../../runtime/PROTOCOL.md)
- [`runtime/RELEASE-ACCEPTANCE.md`](../../runtime/RELEASE-ACCEPTANCE.md)

## Acceptance Clauses

- **F2-C1** [P1]: Multi-source input discovery (in-repo design/roadmap docs + external Issue/PR Review feeds/API) detects unseen or updated revisions while dormant (halted) to wake TRIAGE_AND_INIT_GOAL without busy-polling unchanged revisions, and supports real external writeback execution with idempotent retry.
- **F2-C2** [P1]: Project-level decision (compute_project_decision) is unified across continuous (forge-loop.sh), Coordinator SubAgent dispatch (proto.py dispatch), scheduled wake, and interactive driver paths, enforcing cross-Goal rollover, authorization, explicit_stop/revocation precedence, and clean recovery.
- **F2-C3** [P1]: Deterministic mechanism tests are explicitly distinguished from real-Agent product acceptance, and candidate runtime/manifest.json + templates/install.sh stay aligned under the pinned v0.3.0 controller trust boundary.
- **F2-C4** [P1]: Using a real Harness (independent fresh SubAgent sessions, zero simulated state-writing workers) in an isolated host installed from candidate runtime/ via templates/install.sh, complete at least two related Goals (G1 -> delivery -> archive -> dormant wake on real external feedback -> G2 -> review -> delivery -> real writeback) verifying holistic cognition, 4D quality checks, and zero-manual-ferrying feedback closure.
