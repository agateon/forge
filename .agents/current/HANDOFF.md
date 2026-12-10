# Handoff

Goal F4 (v0.3.2 -> v0.4.0) is on clean main ancestry (`origin/main` + 88 replayed F4 turns preserving original provenance on `dev/auto-dev`).

T000-T411 and T998 (epoch 90 independent review) are DONE. T999 target-environment validation (epoch 91) bound all 6/6 obligations (F4-C1..F4-C6) as OBSERVED/PASS/TARGET to candidate `fcb7770c71f96aaf37eb01ba99ab7d7d86bf0e58` in `.agents/current/RELEASE.json` while retaining earlier raw evidence artifacts.

Next step: independent T999 review (epoch 92) to verify `RELEASE.json`, all 14 evidence digests, `proto.py check --require-release`, and `proto.py verify-history --base-ref origin/main --head-ref HEAD`, then transition to `releasing` and deliver `v0.4.0`.
