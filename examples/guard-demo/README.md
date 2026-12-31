# Forge Guard 5-Minute Zero-Network Demo

Run this self-contained counterexample with **zero API keys**, **zero network calls**, and **zero changes to this repository**:

```bash
python3 examples/guard-demo/run_demo.py
```

For machine-readable output:

```bash
python3 examples/guard-demo/run_demo.py --json
```

## What It Proves

1. **Stateless initialization**: `forge guard init` does not create `coordination.json`, `GOAL.md`, or `TASKS.yaml`, and keeps the current Git branch (`main`) unchanged.
2. **Candidate-bound receipt**: `forge guard verify --cmd ... --session-id session-impl-01` executes the command and records a tree-digest-bound receipt.
3. **Counterexample A (self-review rejected)**: `forge guard check --review-file self-review.json` exits non-zero when `reviewer_session_id == implement_session_id`.
4. **Happy path (independent review passed)**: `forge guard check --review-file indep-review.json` exits `0` when the receipt is fresh and reviewed by a distinct session (`session-review-02`).
5. **Counterexample B (stale receipt rejected)**: Modifying `app.py` invalidates the working tree digest, causing `forge guard check` to exit non-zero until re-verified.

## Next steps

- Try Guard in your own repository (zero protocol state, 2 minutes): `forge guard init && forge guard verify && forge guard check`
- Graduate to full Goal-driven orchestration with independent review & CI gates: `forge install` (see [`docs/ADOPTION-GUIDE.md`](../../docs/ADOPTION-GUIDE.md)).
