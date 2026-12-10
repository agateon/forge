# Handoff

F4 remains the active Goal. T406–T409 are complete. Independent sessions verified the T410 execution and writeback fixes and the T411 v0.4.0 packaging.

T998 passed independent review at epoch 90 (`gemini-f4-t998-reviewer`, `review_rounds: 2`, `status: DONE`): proto.py check, `hygiene_check.py --strict-contracts` (6/6 clauses, 54 MD, 0 broken links, 0 stale claims), `scripts/bump_version.py check` (v0.4.0), `sh -n` on `runtime/scripts/forge-loop.sh` and `templates/install.sh`, `pytest tests/unit` (114/114 passed), 17/17 `runtime/manifest.json` assets, and 14/14 untouched v0.3.2 `.agents/controller-version.json` SHA-256 hashes all passed. The stale unleased claim branch `forge/connector/claim/f4-chat-review-epoch90` was verified unleased and discarded without merging.

Next step: perform the clean-main-ancestry release replay preserving all F4 turns and their source SHAs (resolving the pre-F4 archive transition `d33660e` on the original integration ancestry while keeping the candidate tree identical), then execute the history gate and T999 target acceptance on the replayed candidate before release. The former T999 receipt is preliminary; T999 must bind final evidence to the replayed release candidate, verify the independent review, and retain earlier raw artifacts.
