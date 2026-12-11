# Decisions (F6)

## D-F6-001: §1.1 Incremental Go/No-Go Ruling (GO — Forge v0.4.2)
- **Baseline**: Released Forge `v0.4.1` (`88cd5c3`), untouched stable v0.4.1 root `.agents/` controller, `T000` baseline verified (`proto.py check`, `bump_version.py check`, `hygiene_check.py`, 139 unit tests passing).
- **Ruling**: **GO** (user-authorized Goal F6 kickoff). Confirmed substantive deltas beyond F5/v0.4.1 without rebuilding T503 or adding a KB/scoring engine/second FSM:
  - `F6-C1 (Q-C1)`: Generic software engineering quality obligations in `execution_contract`, dispatch packets, and structured `record-review` (no aesthetic hard-blockers).
  - `F6-C2 (Q-C2)`: Fix verified v0.4.1 `research_evidence.py` semantic hardcoding (`validate_external_source` unverified-data semantics; `evaluate_research_need` non-exclusive `UNKNOWN` advisory) and converge real Harness/host capabilities without regression.
  - `F6-C3 (Q-C3)`: Minimal-sufficient `authority_files` + `context_expansion_triggers`, slimmed `worker_prompt`/`SKILL`/`PROTOCOL`, deterministic hard-rejection of all 6 §4.4 negative counterexamples across Native Git & Connector 3D, plus Agateon S3 (G4) `verify_cmd` execution proof.
  - `F6-C4 (Q-C4)`: Extend existing `proto.py metrics --json` with §6.1 observable proxy metrics across real runs + low-risk simple-edit control; preserve v0.4.1->v0.4.2 upgrade/rollback, manifest SHA-256 integrity, and untouched root `.agents/`.
- **Boundaries (§7 / §7.1)**: Respect Q/D hard split (no v0.5 parallel scheduler or v0.6 domain-adaptive platform). Inherited v0.4 C3/C5 full-chain evidence debt remains tracked separately and is not packaged as new Q capability.

## D-F6-002: Locked Q-C1 Mechanism-Attribution Protocol (`F6-C1`)
- **Design**: Controlled same-model, same-Harness before/after comparison on isolated host workspaces comparing released `v0.4.1` (`88cd5c3`) vs. candidate `v0.4.2`.
- **Task**: Identical real engineering task containing genuine, unhinted design, complexity, and boundary defects (defect locations and fixes never hinted).
- **Preserved Evidence**: Initial candidate, dispatch packets, observed instruction bytes, worker reasoning/revisions, independent review findings, final diffs, and regression results.
- **Attribution Rule**: Explicitly separate Forge mechanism contribution (specific v0.4.2 contract/review path triggered) from raw model baseline; state uncertainties honestly. Model-only discovery without a triggered Forge mechanism does not pass `F6-C1`.

## D-F6-003: Agateon S3 (G4) `verify_cmd` Counterexample Inclusion (`F6-C3`)
- **Observed Failure**: In Agateon S3 (G4), a worker skipped full `TASKS.yaml` `verify_cmd` execution (or ran only a subset), verbally cited unverified "sandbox/environment limits", and still completed `unlock`.
- **Decision**: Reuse existing `execution_contract`, `.agents/current/evidence/`, `RELEASE.json`, and trusted CI (no new subsystem or FSM) to require candidate-bound real execution proof for full `TASKS.yaml` `verify_cmd`.
- **Gate & Safe-Unlock Semantics**: Hard-block completion `unlock` transitions and `check --require-release` when proof is missing, failed, stale (candidate SHA mismatch), or subset-only; preserve safe `unlock` for `BLOCKED`, `review_reject`, and `TODO` recovery transitions.
- **Instruction Rule**: Explicitly prohibit unverified verbal "sandbox/environment limit" exemptions in `SKILL.md` and `worker_prompt`.
