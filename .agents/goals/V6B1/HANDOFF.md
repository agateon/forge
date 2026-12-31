# Handoff

- Goal: `V6B1` — Forge v0.6.0-beta.1: Autonomous User Entry, Control Surface, Intent Revision, and Net-Gain Proof
- Verified clauses: none yet
- Unverified clauses: V6B1-C1, V6B1-C2, V6B1-C3, V6B1-C4, V6B1-C5
- Next step: run `T000` baseline check then `T001` holistic kickoff quality review.
- [T000 | epoch 416 | implement | v6b1-driver] Verified v0.6.0-alpha.2 (5d90855) baseline: active_goals clean, agateon-forge 0.6.0a2 CLI installed, Linux opencode 1.19.6 + xrouter/nx5 verified live, codex present, SKILL.md=12004B, forge-loop.py=1996L, auto_exec.py=1972L.
- [T001 | epoch 417 | implement | v6b1-driver] Kickoff audit PASS: V6B1-C1..V6B1-C5 cover all v0.6.0-beta.1 milestones M1-M7 (C1 spans modularization/LF+Windows hardening/dsh discovery/RELEASE_POLICY §2.3, C2 intent+revision guard, C3 unified CLI control surface, C4 telemetry+compact dispatch, C5 real isolated verification/docs/net-gain/redlines/release gates). Tasks T101-T105 each bind a concrete, falsifiable pytest verify_cmd to a dedicated test file present in its write_scope; T998/T999 close convergence and release acceptance.
- [T001 | epoch 418 | review | v6b1-opencode-reviewer] Independent opencode 1.19.6 session (ses_d3461c06cffeJtXQldiPIT88JT) verified GOAL.md, ACCEPTANCE.json digest e6f2fd0aea66..., and TASKS.yaml T101..T105 falsifiable verify_cmd bindings.
- [T101 | epoch 419 | implement | v6b1-impl] C1 implemented: extracted loop_helpers.py (forge-loop.py 1997->1797L), registered in manifest.json, added .agents/.gitattributes LF guard, normalize_verify_cmd_for_match, opencode.jsonc/auth.json isolated HOME propagation, Windows opencode & dsh discovery, and RELEASE_POLICY.md §2.3 alignment. 7/7 tests passed.
- [T101 | epoch 420 | review | v6b1-reviewer-c1] Verified T101 commit 23ec52b0a74c: forge-loop.py=1797L (<=2000L), manifest registers loop_helpers.py, .agents/.gitattributes LF guard wired, verify_cmd normalization & opencode.jsonc/auth.json + Windows opencode/dsh discovery verified, RELEASE_POLICY.md §2.3 aligned; 7/7 tests green.
