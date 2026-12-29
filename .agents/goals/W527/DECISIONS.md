# Decisions (W527)

- **Baseline (T000, epoch 305)**: Goal W527 initialized as `source_delivery` on `dev/goal/W527` (`base_sha=9adea63fb16735c9550b3d5409611c326f72f650`) branched from `origin/main`=`13e870b0` (`13e870b0f6a89575a1fae6f22723dd176552d1fd`, PR #119). Baseline notes incorporate `rebvaz` & `usq0ek`.
- **Health Checks**: `VERSION=0.5.24` (`scripts/bump_version.py check` OK) and `python3 .agents/scripts/proto.py check` exited 0 (`lock.json`, `TASKS.yaml`, and `PROGRESS.jsonl` hard invariants valid). Note: `.agents/scripts/init.sh` is absent in the baseline checkout.

