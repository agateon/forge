# Goal F7: Forge v0.4.2 Final Closure — verify_cmd Proof Hardening, Q-C1..Q-C4 Evidence Audit & Stable Controller Promotion

## Authority Refs

- [`docs/research/v0.4.2-professional-engineering.md`](../../docs/research/v0.4.2-professional-engineering.md)
- [`.agents/archive/F6-v0.4.2-initial/RELEASE.json`](../../.agents/archive/F6-v0.4.2-initial/RELEASE.json)
- Acceptance authorization: user-request-2026-12-11-v042-final-closure

## Acceptance Clauses

- **F7-C1**: Harden verify_cmd execution proof trustworthiness, candidate-commit binding, and default-on mandatory gates across proto.py unlock, check --require-release, verify-diff, verify-history, and auto_exec.py validate_verify_receipt so omitting flags, self-reporting/forging receipts, tampering with receipts, or bypassing unlock via direct git commit cannot bypass verification, while preserving safe unlock (BLOCKED/TODO/IN_PROGRESS) and lease recovery.
- **F7-C2**: Audit and complete Q-C1..Q-C4 real target-environment acceptance evidence (reusing valid F6 Q-C1/Q-C2 results without repeating experiments or expanding design scope, re-verifying hardened verify_cmd bypass counterexamples, manifest SHA-256 integrity, v0.4.1 -> v0.4.2 upgrade/rollback, and untouched v0.4.1 root .agents/ controller) and preserve published v0.4.2 tag history.
