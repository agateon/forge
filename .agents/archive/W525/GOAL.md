# Goal W525: Windows full usability and V518 dogfood mechanism de-friction

- **Goal Obligation Digest**: `7ed51974094abe18ae149d20199ab74074afe051a68d69aa81ada9a17e3dbb6f`

## Authority Refs

- [`RELEASE_POLICY.md`](../../../RELEASE_POLICY.md)
- [`README.md`](../../../README.md)
- [`docs/ADOPTION-GUIDE.md`](../../../docs/ADOPTION-GUIDE.md)
- Acceptance authorization: RELEASE_POLICY.md

## Delivery & Release Intent

- **Delivery Intent**: `{'kind': 'source_delivery', 'target_version': 'unreleased', 'authorization_state': 'source-delivery-only-per-zmwdok-and-release-policy'}`

## Acceptance Clauses

- **W525-C1**: Windows capability probe, dispatch, SKILL.md, default_python_cmd, and forge-loop.py custom harness invocation are unified, quote spaces/nested quotes safely, prefer Python forge-loop.py on Windows without false sh claims, and preserve exit codes and timeout cleanup.
- **W525-C2**: RELEASE.json top-level verdict contract is unified across generation guidance, release_ops.py, and branch_ops.py so T999 acceptance and delivery projection admission never disagree (replaying the V518 583d507 ACCEPTED-vs-PASS counterexample without modifying V518 history).
- **W525-C3**: Candidate verify-proof convergence deduplicates safe &&-segments in verify_cmd_subsumes without weakening security or candidate binding, and release closure ordering (acceptance -> main integration via --no-archive -> release verification -> final archive vs source_delivery) is documented and tested.
- **W525-C4**: Real native Windows onboarding (wheel/CLI runtime + config install without WSL) and a complete end-to-end engineering Goal lifecycle (probe, install, branch/worktree, kickoff, claim, implement, verify, independent review, settle, verify-history, trusted delivery projection) pass on real windows-latest CI with clear prerequisite docs.
