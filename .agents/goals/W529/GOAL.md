# Goal W529: W528 Final Closure (ld82dm): Acceptance/Parallel/Probe/T999 Fixes, Live E2E C/D & External Capability Proof

- **Goal Obligation Digest**: `dad106f1ab830e005d7cb0789a0b9138cad65cf33da27dc139bcac32b16ca310`

## Authority Refs

- [`VERSION`](../../../VERSION)
- [`RELEASE_POLICY.md`](../../../RELEASE_POLICY.md)
- [`README.md`](../../../README.md)

## Delivery & Release Intent

- **Delivery Intent**: `source_delivery`

## Acceptance Clauses

- **W529-C1**: Fix all 4 ld82dm code defects (P0 acceptance/evidence validation loophole in release_ops/verify_signals; P1 parallel read-only Codex Reviewer -o result delivery in forge-loop.py; P1 current_runnable_tier consistency when harness is BLOCKED in config_policy.py; P1 T001/T998/T999 sandbox & Driver-controlled RELEASE.json ordering in verify_signals/delivery_ops/auto_metrics) and prove via targeted counterexample unit tests.
- **W529-C2**: Live codex-cli 0.180.0 + xrouter/nx5 runtime proofs: (a) parallel read-only Codex Reviewer batch completing submission, settlement, and integration; (b) live end-to-end kickoff-to-T999 run without pre-generated RELEASE.json; (c) real non-PStack external capability discovery, acquisition, use, independent verification, crash/restart recovery, and remaining security counterexamples (pre-install, isolation, revocation invalidation, native-first, offline boundary).
- **W529-C3**: Complete Group D real complex goal on agateon/agateon.github.io @ 4b8f0000b8b87b58738898f88c64a0bf1e539388 end-to-end under unattended forge-loop.py with real SIGKILL recovery, independent Codex Reviewer APPROVE, T998, T999 (RELEASE.json -> STOP_GOAL_COMPLETED), and 4/4 hidden eval PASS, plus fair pre-frozen C vs D paired comparison and independent repetition.
- **W529-C4**: Independent final review, post-review controller sync (scripts/sync_controller.py), VERSION=0.5.25 unchanged (source_delivery, no public release), full unfiltered pytest + strict hygiene pass, clean Forge-Delivery-Projection v1 PR to main with green CI, and clean archive on dev/auto-dev.
