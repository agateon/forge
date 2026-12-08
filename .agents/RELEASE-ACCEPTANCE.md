# Release acceptance records

The release check derives readiness from the current Goal, its baseline, the candidate and the required observations. Keep the two JSON records under .agents/current. Archive them with the Goal.

## Establish the baseline

Put each numbered GOAL.md clause into ACCEPTANCE.json. Add sub-obligations where one clause spans different environments, results or independence requirements. Set TARGET for a product obligation requiring the actual target environment. CONTROLLED suits a test environment when the original obligation permits it. Establish applicability and requirements before implementing the dependent slice. A non-applicable entry has a criterion, reason and authority_ref, and carries no result. Only the original authority can change applicability.

```json
{
  "schema_version": 1,
  "goal_id": "G1",
  "obligations": {
    "G1-C1": {
      "criterion": "The installed product completes its first authenticated operation",
      "applicability": "REQUIRED",
      "environment": "TARGET",
      "independent": true
    }
  }
}
```

## Verify a committed candidate

Commit the candidate product and baseline before observing it. Record its full Git commit ID under candidate. Save the observed environment, entrypoint, identity of the verifier, product observation and artifact digest. When independence is required, identify the candidate producer as well. Store artifacts below .agents/current/evidence and commit the receipt and artifacts. The content digest is SHA-256, available from sha256sum or an equivalent tool.

```json
{
  "schema_version": 1,
  "goal_id": "G1",
  "candidate": "<full Git commit ID>",
  "results": {
    "G1-C1": {
      "execution": "OBSERVED",
      "verdict": "PASS",
      "environment": "TARGET",
      "entrypoint": "Installed application through the production command",
      "observation": "Authenticated operation completed and its result was persisted",
      "producer": "implementation-session",
      "verifier": "verification-session",
      "artifact": ".agents/current/evidence/first-operation.txt",
      "sha256": "<SHA-256 of the observed artifact>"
    }
  }
}
```

A known execution blocker may be recorded as BLOCKED/UNKNOWN with the missing prerequisite. An observed counterexample belongs under OBSERVED/FAIL. A pending check is NOT_RUN/UNKNOWN. Replace or supplement preliminary results when execution resumes and keep material failures in the Goal history.

Run `python3 .agents/scripts/proto.py check --require-release` before moving to releasing. A T999 marked DONE must already pass the record checks. Rebase or integration changes affecting tracked product files, design, baseline or other non-administrative paths invalidate the recorded candidate. Re-evaluate changed obligations and document any justified evidence reuse for the new candidate. Candidate comparison permits only the lease, queue, handoff, progress, acceptance receipt and accompanying evidence files to change. The evidence directory is reserved for verification data and stays outside runtime inputs. A checkout used by CI must contain the recorded candidate commit.

The gate checks the declared environment, result, digest, candidate and required distinct identities. The verifier confirms the provenance of those identities and whether the observation actually proves the criterion. The receiving project is responsible for required branch checks and any publication controls. The bundled template checks the proposed merge and binds the automated merge to the checked PR head. Strict repository branch enforcement is needed if the server must block merges following a concurrent base change.

Upgrade active Goals by creating the baseline and recording existing trustworthy observations. If T999 currently says DONE without a valid receipt, resume verification under that Goal. Leave already archived Goals intact. To activate the template release gate in an existing project, update its CI and auto-merge workflow as well as the protocol scripts.
