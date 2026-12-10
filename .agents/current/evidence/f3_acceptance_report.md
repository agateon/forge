# Goal F3 Target-Environment Acceptance Report

- **Goal**: `F3` — Forge v0.3.2 Runtime Reliability & Engineering Convergence
- **Release Candidate**: `d8efe8c8ed93a09a00b9b80404f30fe7690d19fe`
- **Verifier**: `forge-coord-e51-implement-T999`
- **Scope Note**: Goal F2's real-Harness LedgerLite two-Goal acceptance baseline is preserved intact in `.agents/archive/F2/` without repetition. This F3 acceptance focuses on the four runtime reliability and engineering convergence closures (`F3-C1`–`F3-C4`) against an isolated host installed from candidate `d8efe8c8ed93a09a00b9b80404f30fe7690d19fe` via `templates/install.sh --require-sha`.

## Observed Verification Results

1. **Full Unit & Contract Regression (`f3_unit_regression.txt`)**
   - Command: `pytest -v tests/unit`
   - Result: **85 passed** (0 failed), including all `# contract: F3-C1`, `# contract: F3-C2`, `# contract: F3-C3`, and `# contract: F3-C4` tests.

2. **Isolated Host Installation (`f3_isolated_host_verification.json`)**
   - Installed candidate `runtime/` from exact commit `d8efe8c8ed93a09a00b9b80404f30fe7690d19fe` using `sh templates/install.sh ... --ref d8efe8c8ed93a09a00b9b80404f30fe7690d19fe --require-sha` (exit `0`, installed `proto.py` SHA-256 `8c00cc7a724da8f97aea701f5a4b5e1a4defd6408d2916ac79d995abcfe50191`).

3. **Clause-by-Clause Target Evidence**
   - **F3-C1 (PASS)**: Installed `proto.py archive` archived `G1` cleanly (exit `0`). Installed `proto.py verify-history` accepted a clean post-release archive sync merge (`main` -> `dev/auto-dev`) with exit `0` (`Proposed history passed its turn-level guardrails.`), and rejected a half-synced merge leaving `.agents/current/RELEASE.json` behind with exit `1` (`history: resolve divergent Goal state in a separate audited turn`).
   - **F3-C2 (PASS)**: Installed `_fetch_github_inputs` skipped PR entries returned by `/issues` and emitted only the real issue (`issue:acme/forge#10`) plus real submitted PR reviews from `pulls/21/reviews` (`pr_review:acme/forge#21:9001`, `pr_review:acme/forge#21:9004`), skipping `PENDING` and empty `APPROVED` reviews. Installed `_write_github_comment` reconciled an existing remote `<!-- forge-writeback-id: wb-gh-retry-1 -->` comment (`remote_comment_id: 5001`) without posting a duplicate. Installed `cmd_execute_writeback` reconciled a pre-existing JSONL sink entry (`wb-sink-retry-1`) across simulated crash-retry with `1` total line written.
   - **F3-C3 (PASS)**: Installed `proto.py status --json` and `proto.py dispatch --json` both surfaced `pre_claim_anomaly.has_anomaly: true` (`safe_auto_recoverable: true`) when `.agents/lock.json` was dirty. Installed `proto.py recover-preclaim --json` safely restored `.agents/lock.json` when product files were clean (`exit 0`, `recovered: true`), and refused recovery (`exit 1`) while preserving an uncommitted product edit in `README.md` untouched.
   - **F3-C4 (PASS)**: Installed `proto.py init-goal` rejected a reversed `T998 -> T999` spec (`exit 1`: `Task T998 must not depend on T999`), auto-wired `T998` into `T999.depends_on` (`["T010", "T998"]`) when omitted (`exit 0`, `proto.py check` exit `0`), and installed `proto.py check` rejected a tampered `TASKS.yaml` where `T998` was removed from `T999.depends_on` (`exit 1`).
