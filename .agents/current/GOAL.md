# Goal F3: Forge v0.3.2 Runtime Reliability & Engineering Convergence

## Authority Refs

- [`docs/research/v0.3-product-baseline.md`](../../docs/research/v0.3-product-baseline.md)
- [`docs/ADOPTION-GUIDE.md`](../../docs/ADOPTION-GUIDE.md)

## Acceptance Clauses

- **F3-C1**: Post-release integration sync (main -> dev/auto-dev) and verify-history support a legal, audited continuation path across release, archive, controller promotion, and integration branch sync without disabling any protocol gate (resolving CI #48517042922 failure mode).
- **F3-C2**: GitHub input discovery distinguishes real PR Reviews from PR list items, and external writeback enforces cross-interruption idempotency via embedded deterministic markers and pre-post remote/sink reconciliation.
- **F3-C3**: SubAgent silent-blocking resilience provides pre-claim anomaly awareness, bounded safe recovery, and staged remote persistence by reusing Harness-native capabilities without adding unnecessary scheduling infrastructure.
- **F3-C4**: Goal generation (init-goal) and protocol invariants (proto.py check) strictly enforce T998 -> T999 ordering so overall convergence always precedes final acceptance.
