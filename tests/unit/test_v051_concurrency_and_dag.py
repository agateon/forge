"""Unit & CLI regression tests for Forge v0.5.1 bounded same-goal concurrency,
per-work-unit leases, artifact-driven DAG early release/invalidation freeze,
controlled plan-revision transactions, and unified layout full lifecycle support.

# contract: U5-C3
# contract: U5-C4
# contract: U5-C5
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_SCRIPT = REPO_ROOT / "runtime/scripts/proto.py"
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts/forge_lib"))

import coordination  # noqa: E402
import proto  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def _run_proto(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PROTO_SCRIPT), "--repo-root", str(repo), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


def _init_legacy_git_repo(tmp_path: Path, *, epoch: int = 15, goal_id: str = "G51") -> Path:
    """Create a realistic v0.4.8 legacy Git repo on branch `dev/auto-dev`."""
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "forge@example.com")

    agents = repo / ".agents"
    cur = agents / "current"
    cur.mkdir(parents=True, exist_ok=True)

    (agents / "config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "default_branch": "main",
                "protocol": {"lease_minutes": 30, "max_fail_count": 3, "max_review_rounds": 3},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (agents / "lock.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "status": "unlocked",
                "owner": "",
                "task_id": "",
                "fencing_token": epoch,
                "acquired_at": "",
                "heartbeat_at": "",
                "expire_at": "",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (cur / "GOAL.md").write_text(
        f"# Goal {goal_id}: Unified Lifecycle Test\n\n- {goal_id}-C1: End-to-end unified lifecycle works.\n",
        encoding="utf-8",
    )
    (cur / "TASKS.yaml").write_text(
        f"""goal_id: {goal_id}
tasks:
  - id: T1
    title: Implement feature alpha
    status: TODO
    depends_on: []
    write_scope:
      - src/alpha.py
    verify_cmd: "test -f src/alpha.py"
  - id: T2
    title: Implement feature beta
    status: TODO
    depends_on: []
    write_scope:
      - src/beta.py
    verify_cmd: "python3 -c 'print(123)'"
""",
        encoding="utf-8",
    )
    (cur / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (cur / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src/alpha.py").write_text("VALUE = 1\n", encoding="utf-8")

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: seed legacy v0.4.8 repo")
    return repo


def _init_unified_repo(
    tmp_path: Path,
    *,
    goal_id: str = "G51",
    max_concurrency: int = 2,
    tasks_yaml: str | None = None,
) -> Path:
    repo = _init_legacy_git_repo(tmp_path, epoch=10, goal_id=goal_id)
    res = coordination.migrate_v048_to_v05(repo)
    assert res["migrated"] is True
    coord = coordination.load_coordination(repo)
    coord["max_concurrency"] = max_concurrency
    coordination.save_coordination(repo, coord)
    if tasks_yaml is not None:
        (repo / f".agents/goals/{goal_id}/TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: migrate to unified v0.5 state")
    return repo


# ---------------------------------------------------------------------------
# 1. Real Dogfooding Defect Regression: Unified Layout Full Lifecycle
# ---------------------------------------------------------------------------


def test_unified_layout_full_lifecycle_regression_no_dual_state(tmp_path: Path) -> None:
    """# contract: U5-C3 # contract: U5-C5
    Regression test for Stage 1 dogfooding defect (91c2213 -> 631f1e9):
    migrate-v05 -> status -> next -> dispatch -> project-decide -> lock ->
    deliver-result -> lock(review) -> record-review -> run-verify -> unlock ->
    verify-diff -> check MUST all succeed end-to-end on unified layout without
    EVER recreating `.agents/lock.json` or `.agents/current/`.
    """
    repo = _init_legacy_git_repo(tmp_path, epoch=15, goal_id="G51")

    # 1. Migrate legacy v0.4.8 -> unified v0.5
    mig = _run_proto(repo, "migrate-v05", "--json")
    assert mig.returncode == 0, mig.stdout + mig.stderr
    mig_data = json.loads(mig.stdout)
    assert mig_data["status"] == "migrated"
    assert mig_data["fencing_token"] == 15
    assert (repo / ".agents/coordination.json").is_file()
    assert not (repo / ".agents/lock.json").exists()
    assert not (repo / ".agents/current").exists()

    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: migrate to v0.5 unified state")

    # 2. status, next, dispatch, project-decide all work on unified layout
    st = _run_proto(repo, "status", "--json")
    assert st.returncode == 0, st.stdout + st.stderr
    st_data = json.loads(st.stdout)
    assert st_data["goal_id"] == "G51"
    assert st_data["lock"]["fencing_token"] == 15
    assert st_data["next"]["decision"] == "CLAIM"
    assert st_data["next"]["task_id"] == "T1"

    nxt = _run_proto(repo, "next", "--json")
    assert nxt.returncode == 0, nxt.stdout + nxt.stderr
    assert json.loads(nxt.stdout)["task_id"] == "T1"

    disp = _run_proto(repo, "dispatch", "--owner", "drv", "--json")
    assert disp.returncode == 0, disp.stdout + disp.stderr
    disp_data = json.loads(disp.stdout)
    assert disp_data["action"] == "DISPATCH"
    assert disp_data["expected_epoch"] == 15

    pd = _run_proto(repo, "project-decide", "--json")
    assert pd.returncode == 0, pd.stdout + pd.stderr
    assert json.loads(pd.stdout)["project_action"] == "EXECUTE_SLICE"

    # 3. lock updates coordination.json fencing_token & leases, NEVER recreates lock.json
    lk = _run_proto(repo, "lock", "--owner", "worker-1", "--task-id", "T1", "--expected-epoch", "15")
    assert lk.returncode == 0, lk.stdout + lk.stderr
    assert not (repo / ".agents/lock.json").exists()
    coord_after_lock = coordination.load_coordination(repo)
    assert coord_after_lock["fencing_token"] == 16
    assert "G51/T1" in coord_after_lock["leases"]
    assert coord_after_lock["leases"]["G51/T1"]["owner"] == "worker-1"

    # Commit lock state (Driver pre-worker step)
    _git(repo, "add", ".agents/coordination.json")
    _git(repo, "commit", "-m", "chore: lock worker-1 claim T1 epoch 16")

    # Worker edits product file only
    (repo / "src/alpha.py").write_text("VALUE = 2\n", encoding="utf-8")
    result_file = repo / ".tmp/worker-result.json"
    result_file.parent.mkdir(parents=True, exist_ok=True)
    result_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "delivery_type": "implement",
                "verdict": "READY_FOR_REVIEW",
                "task_id": "T1",
                "owner": "worker-1",
                "epoch": 16,
                "summary": "Updated alpha VALUE to 2",
                "handoff_note": "Ready for independent review",
            }
        ),
        encoding="utf-8",
    )

    # 4. deliver-result runs run-verify, updates TASKS.yaml + PROGRESS.jsonl + HANDOFF.md, and unlocks
    dr = _run_proto(
        repo,
        "deliver-result",
        "--result-file",
        str(result_file),
        "--owner",
        "worker-1",
        "--expected-epoch",
        "16",
        "--json",
    )
    assert dr.returncode == 0, dr.stdout + dr.stderr
    dr_data = json.loads(dr.stdout[dr.stdout.index("{"):])
    assert dr_data["ok"] is True
    assert dr_data["unlocked"] is True
    assert not (repo / ".agents/lock.json").exists()
    assert not (repo / ".agents/current").exists()
    assert (repo / ".agents/goals/G51/evidence/verify-T1.json").is_file()

    # Check TASKS.yaml transitioned T1 -> IN_REVIEW and coordination.json unlocked
    tasks_after = proto.parse_tasks_yaml((repo / ".agents/goals/G51/TASKS.yaml").read_text(encoding="utf-8"))
    t1 = next(t for t in tasks_after["tasks"] if t["id"] == "T1")
    assert t1["status"] == "IN_REVIEW"
    coord_after_unlock = coordination.load_coordination(repo)
    assert coord_after_unlock["fencing_token"] == 16
    assert "G51/T1" not in coord_after_unlock["leases"]

    # 5. verify-diff & check pass cleanly on unified layout
    vd = _run_proto(repo, "verify-diff", "--base-ref", "HEAD", "--task-id", "T1")
    assert vd.returncode == 0, vd.stdout + vd.stderr

    chk = _run_proto(repo, "check")
    assert chk.returncode == 0, chk.stdout + chk.stderr

    # 6. Independent review cycle via lock -> record-review -> run-verify -> unlock -> check
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "feat: deliver T1 for review")

    lk2 = _run_proto(repo, "lock", "--owner", "reviewer-1", "--task-id", "T1", "--expected-epoch", "16")
    assert lk2.returncode == 0, lk2.stdout + lk2.stderr
    assert not (repo / ".agents/lock.json").exists()

    head_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    rr = _run_proto(
        repo,
        "record-review",
        "--task-id",
        "T1",
        "--node",
        "reviewer-1",
        "--commit",
        head_sha[:12],
        "--summary",
        "Independent review approved",
        "--json",
    )
    assert rr.returncode == 0, rr.stdout + rr.stderr
    assert not (repo / ".agents/current").exists()
    prog_lines = (repo / ".agents/goals/G51/PROGRESS.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert any(json.loads(line)["action"] == "review_pass" for line in prog_lines)

    rv = _run_proto(repo, "run-verify", "--task-id", "T1", "--json")
    assert rv.returncode == 0, rv.stdout + rv.stderr

    ul = _run_proto(repo, "unlock")
    assert ul.returncode == 0, ul.stdout + ul.stderr
    assert not (repo / ".agents/lock.json").exists()
    assert not (repo / ".agents/current").exists()

    chk2 = _run_proto(repo, "check")
    assert chk2.returncode == 0, chk2.stdout + chk2.stderr


# ---------------------------------------------------------------------------
# 2. Bounded Same-Goal Concurrency & Per-Work-Unit Lease CLI
# ---------------------------------------------------------------------------


def test_bounded_concurrency_single_winner_mutex_renew_and_seal_cli(tmp_path: Path) -> None:
    """# contract: U5-C3 # contract: U5-C4
    Verify max_concurrency > 1 parallel claims, single-winner same-task contention,
    mutex resource isolation, renew-lease & seal-unit stale lease_epoch rejection,
    and clean resource/slot release upon seal-unit (via CLI subprocesses).
    """
    tasks_yaml = """goal_id: G51
tasks:
  - id: T1
    title: Work unit 1
    status: TODO
    depends_on: []
  - id: T2
    title: Work unit 2
    status: TODO
    depends_on: []
  - id: T3
    title: Work unit 3
    status: TODO
    depends_on: []
"""
    repo = _init_unified_repo(tmp_path, goal_id="G51", max_concurrency=2, tasks_yaml=tasks_yaml)

    # Claim T1 with mutex resource `db_migration`
    c1 = _run_proto(
        repo,
        "claim-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--ttl-minutes",
        "20",
        "--resources",
        "db_migration",
        "--expected-fencing-token",
        "10",
        "--json",
    )
    assert c1.returncode == 0, c1.stdout + c1.stderr
    c1_data = json.loads(c1.stdout)
    assert c1_data["ok"] is True
    assert c1_data["lease_epoch"] == 11
    assert c1_data["fencing_token"] == 11
    assert not (repo / ".agents/lock.json").exists()

    # Contention on SAME work unit T1 -> UNIT_ALREADY_LEASED
    c1_dup = _run_proto(
        repo, "claim-unit", "--goal", "G51", "--task-id", "T1", "--owner", "w2", "--json"
    )
    assert c1_dup.returncode == 1
    assert json.loads(c1_dup.stdout)["code"] == "UNIT_ALREADY_LEASED"

    # Mutex resource conflict on T2 requesting `db_migration` -> RESOURCE_LOCKED
    c2_res = _run_proto(
        repo,
        "claim-unit",
        "--goal",
        "G51",
        "--task-id",
        "T2",
        "--owner",
        "w2",
        "--resources",
        "db_migration",
        "--json",
    )
    assert c2_res.returncode == 1
    assert json.loads(c2_res.stdout)["code"] == "RESOURCE_LOCKED"

    # Parallel claim on T2 with disjoint resource `cache_index` -> succeeds!
    c2 = _run_proto(
        repo,
        "claim-unit",
        "--goal",
        "G51",
        "--task-id",
        "T2",
        "--owner",
        "w2",
        "--resources",
        "cache_index",
        "--json",
    )
    assert c2.returncode == 0, c2.stdout + c2.stderr
    c2_data = json.loads(c2.stdout)
    assert c2_data["lease_epoch"] == 12
    assert c2_data["fencing_token"] == 12

    # 3rd concurrent claim on T3 when max_concurrency=2 -> CONCURRENCY_LIMIT_REACHED
    c3_cap = _run_proto(
        repo, "claim-unit", "--goal", "G51", "--task-id", "T3", "--owner", "w3", "--json"
    )
    assert c3_cap.returncode == 1
    assert json.loads(c3_cap.stdout)["code"] == "CONCURRENCY_LIMIT_REACHED"

    # renew-lease rejects stale lease_epoch and wrong owner
    r_stale = _run_proto(
        repo, "renew-lease", "--goal", "G51", "--task-id", "T1", "--owner", "w1", "--lease-epoch", "99", "--json"
    )
    assert r_stale.returncode == 1
    assert json.loads(r_stale.stdout)["code"] == "STALE_LEASE_EPOCH"

    r_owner = _run_proto(
        repo, "renew-lease", "--goal", "G51", "--task-id", "T1", "--owner", "intruder", "--lease-epoch", "11", "--json"
    )
    assert r_owner.returncode == 1
    assert json.loads(r_owner.stdout)["code"] == "LEASE_OWNER_MISMATCH"

    # Valid renew-lease succeeds
    r_ok = _run_proto(
        repo,
        "renew-lease",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        "11",
        "--ttl-minutes",
        "45",
        "--json",
    )
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
    assert json.loads(r_ok.stdout)["code"] == "RENEWED"

    # seal-unit rejects stale lease_epoch
    s_stale = _run_proto(
        repo, "seal-unit", "--goal", "G51", "--task-id", "T1", "--owner", "w1", "--lease-epoch", "10", "--json"
    )
    assert s_stale.returncode == 1
    assert json.loads(s_stale.stdout)["code"] == "STALE_LEASE_EPOCH"

    # Valid seal-unit seals T1, records verification digest, and releases `db_migration` + concurrency slot
    s_ok = _run_proto(
        repo,
        "seal-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        "11",
        "--verification-digest",
        "a" * 64,
        "--json",
    )
    assert s_ok.returncode == 0, s_ok.stdout + s_ok.stderr
    s_data = json.loads(s_ok.stdout)
    assert s_data["code"] == "SEALED"
    assert s_data["lease"]["state"] == "SEALED"
    assert s_data["released_resources"] == ["db_migration"]

    # Now T3 can claim `db_migration` since T1 released both the slot and the mutex resource!
    c3_ok = _run_proto(
        repo,
        "claim-unit",
        "--goal",
        "G51",
        "--task-id",
        "T3",
        "--owner",
        "w3",
        "--resources",
        "db_migration",
        "--json",
    )
    assert c3_ok.returncode == 0, c3_ok.stdout + c3_ok.stderr
    assert json.loads(c3_ok.stdout)["lease_epoch"] == 13


# ---------------------------------------------------------------------------
# 3. Artifact-Driven DAG Early Release, Cycle Rejection & Invalidation Freeze
# ---------------------------------------------------------------------------


def test_artifact_deps_early_release_and_atomic_invalidation_freeze(tmp_path: Path) -> None:
    """# contract: U5-C3 # contract: U5-C4
    Verify:
    - Downstream task with `artifact_deps` is rejected when artifact is unverified (`ARTIFACT_NOT_VERIFIED`).
    - After `publish-artifact`, downstream task is early-released BEFORE producer task is DONE.
    - `invalidate-artifact` atomically freezes downstream + transitive units and marks active leases FROZEN,
      blocking both `seal-unit` and new `claim-unit` with `UPSTREAM_ARTIFACT_INVALIDATED`.
    - Re-publishing the artifact as VERIFIED unfreezes the downstream unit.
    """
    tasks_yaml = """goal_id: G51
tasks:
  - id: T1
    title: Producer schema task
    status: IN_PROGRESS
    depends_on: []
  - id: T2
    title: Consumer API task (early release via artifact_deps)
    status: TODO
    depends_on: []
    artifact_deps:
      - producer_task: T1
        artifact_id: api_schema_v1
  - id: T3
    title: Downstream integration task
    status: TODO
    depends_on: []
    artifact_deps:
      - T2:client_sdk
"""
    repo = _init_unified_repo(tmp_path, goal_id="G51", max_concurrency=3, tasks_yaml=tasks_yaml)

    # 1. Before artifact is verified -> ARTIFACT_NOT_VERIFIED
    c2_unverified = _run_proto(
        repo, "claim-unit", "--goal", "G51", "--task-id", "T2", "--owner", "w2", "--json"
    )
    assert c2_unverified.returncode == 1
    assert json.loads(c2_unverified.stdout)["code"] == "ARTIFACT_NOT_VERIFIED"

    # 2. Publish authoritative verified artifact from T1 (note T1 is still IN_PROGRESS, NOT DONE!)
    pub = _run_proto(
        repo,
        "publish-artifact",
        "--goal",
        "G51",
        "--producer-task",
        "T1",
        "--artifact-id",
        "api_schema_v1",
        "--artifact-digest",
        "b" * 64,
        "--verified-by",
        "ci-verifier",
        "--json",
    )
    assert pub.returncode == 0, pub.stdout + pub.stderr
    pub_data = json.loads(pub.stdout)
    assert pub_data["key"] == "G51:T1:api_schema_v1"
    assert pub_data["artifact"]["status"] == "VERIFIED"

    # 3. Early release: T2 can now be claimed even while T1 is still IN_PROGRESS!
    c2_ok = _run_proto(
        repo, "claim-unit", "--goal", "G51", "--task-id", "T2", "--owner", "w2", "--json"
    )
    assert c2_ok.returncode == 0, c2_ok.stdout + c2_ok.stderr
    t2_epoch = json.loads(c2_ok.stdout)["lease_epoch"]

    # 4. Invalidate T1:api_schema_v1 -> atomically freezes G51/T2 AND transitive G51/T3,
    #    and marks T2's active lease FROZEN.
    inv = _run_proto(
        repo,
        "invalidate-artifact",
        "--goal",
        "G51",
        "--producer-task",
        "T1",
        "--artifact-id",
        "api_schema_v1",
        "--reason",
        "breaking field rename discovered in review",
        "--json",
    )
    assert inv.returncode == 0, inv.stdout + inv.stderr
    inv_data = json.loads(inv.stdout)
    assert inv_data["status"] == "INVALIDATED"
    assert "G51/T2" in inv_data["frozen_units"]
    assert "G51/T3" in inv_data["frozen_units"]
    assert "G51/T2" in inv_data["frozen_leases"]

    coord_frozen = coordination.load_coordination(repo)
    assert coord_frozen["leases"]["G51/T2"]["state"] == "FROZEN"

    # 5. Both seal-unit on T2 and claim-unit on T3 are blocked with UPSTREAM_ARTIFACT_INVALIDATED
    s2_frozen = _run_proto(
        repo,
        "seal-unit",
        "--goal",
        "G51",
        "--task-id",
        "T2",
        "--owner",
        "w2",
        "--lease-epoch",
        str(t2_epoch),
        "--json",
    )
    assert s2_frozen.returncode == 1
    assert json.loads(s2_frozen.stdout)["code"] == "UPSTREAM_ARTIFACT_INVALIDATED"

    c3_frozen = _run_proto(
        repo, "claim-unit", "--goal", "G51", "--task-id", "T3", "--owner", "w3", "--json"
    )
    assert c3_frozen.returncode == 1
    assert json.loads(c3_frozen.stdout)["code"] == "UPSTREAM_ARTIFACT_INVALIDATED"

    # 6. Re-publishing T1:api_schema_v1 clears frozen_units for T2/T3
    repub = coordination.publish_artifact(
        repo,
        goal_id="G51",
        producer_task="T1",
        artifact_id="api_schema_v1",
        artifact_digest="c" * 64,
        verified_by="ci-verifier-v2",
    )
    assert repub["ok"] is True
    assert "G51/T2" in repub["unfrozen_units"]
    assert "G51/T3" in repub["unfrozen_units"]


def test_cross_edge_dag_cycle_detection_rejected(tmp_path: Path) -> None:
    """# contract: U5-C3 # contract: U5-C4
    Verify cycle across `depends_on` + `artifact_deps` is rejected with `DAG_CYCLE_DETECTED`
    in Python API, `claim-unit`, and `proto.py check`.
    """
    tasks_yaml = """goal_id: G51
tasks:
  - id: T1
    title: Task A
    status: TODO
    depends_on: [T2]
  - id: T2
    title: Task B
    status: TODO
    depends_on: []
    artifact_deps: ["T1:contract_v1"]
"""
    repo = _init_unified_repo(tmp_path, goal_id="G51", max_concurrency=2, tasks_yaml=tasks_yaml)

    # Python API direct check
    parsed_tasks = proto.parse_tasks_yaml(tasks_yaml)["tasks"]
    dag_res = coordination.detect_dag_cycles(parsed_tasks)
    assert dag_res["ok"] is False
    assert dag_res["has_cycle"] is True
    assert dag_res["code"] == "DAG_CYCLE_DETECTED"

    # CLI claim-unit rejects with DAG_CYCLE_DETECTED
    c_res = _run_proto(
        repo, "claim-unit", "--goal", "G51", "--task-id", "T2", "--owner", "w2", "--json"
    )
    assert c_res.returncode == 1
    assert json.loads(c_res.stdout)["code"] == "DAG_CYCLE_DETECTED"

    # CLI proto.py check rejects with DAG_CYCLE_DETECTED
    chk = _run_proto(repo, "check")
    assert chk.returncode == 1
    assert "DAG_CYCLE_DETECTED" in (chk.stdout + chk.stderr)


# ---------------------------------------------------------------------------
# 4. Controlled `plan-revision` Transaction
# ---------------------------------------------------------------------------


def test_controlled_plan_revision_invalidates_older_seals(tmp_path: Path) -> None:
    """# contract: U5-C4
    Verify `plan-revision` atomically increments `plan_revision`, records revision history,
    flags older SEALED leases as `NEEDS_REVERIFY`, and causes `seal-unit` from older
    revisions to be rejected with `STALE_PLAN_REVISION`.
    """
    tasks_yaml = """goal_id: G51
tasks:
  - id: T1
    title: Sealed early task
    status: TODO
    depends_on: []
  - id: T2
    title: In-flight task during revision
    status: TODO
    depends_on: []
  - id: T3
    title: Fresh post-revision task
    status: TODO
    depends_on: []
"""
    repo = _init_unified_repo(tmp_path, goal_id="G51", max_concurrency=3, tasks_yaml=tasks_yaml)

    # Claim T1 & T2 at plan_revision=1
    c1 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T1", owner="w1")
    c2 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T2", owner="w2")
    assert c1["ok"] and c1["plan_revision"] == 1
    assert c2["ok"] and c2["plan_revision"] == 1

    # Seal T1 at plan_revision=1
    s1 = coordination.seal_work_unit(
        repo, goal_id="G51", task_id="T1", owner="w1", lease_epoch=c1["lease_epoch"], verification_digest="1" * 64
    )
    assert s1["ok"] and s1["lease"]["state"] == "SEALED"

    # Reject plan-revision with wrong --expected-revision
    pr_bad = _run_proto(
        repo, "plan-revision", "--goal", "G51", "--reason", "wrong rev", "--expected-revision", "9", "--json"
    )
    assert pr_bad.returncode == 1
    assert json.loads(pr_bad.stdout)["code"] == "PLAN_REVISION_MISMATCH"

    # Execute controlled plan-revision 1 -> 2 via CLI
    pr_ok = _run_proto(
        repo,
        "plan-revision",
        "--goal",
        "G51",
        "--reason",
        "tighten obligation U5-C4 after design review",
        "--expected-revision",
        "1",
        "--json",
    )
    assert pr_ok.returncode == 0, pr_ok.stdout + pr_ok.stderr
    pr_data = json.loads(pr_ok.stdout)
    assert pr_data["previous_revision"] == 1
    assert pr_data["plan_revision"] == 2
    assert "G51/T1" in pr_data["flagged_leases"]

    coord = coordination.load_coordination(repo)
    assert coord["plan_revision"] == 2
    assert len(coord["plan_revisions"]) == 1
    assert coord["leases"]["G51/T1"]["state"] == "NEEDS_REVERIFY"
    assert coord["leases"]["G51/T1"]["reverify_reason"] == "STALE_PLAN_REVISION"

    # In-flight T2 (claimed at revision 1) CANNOT seal at revision 2 -> STALE_PLAN_REVISION
    s2_stale = _run_proto(
        repo,
        "seal-unit",
        "--goal",
        "G51",
        "--task-id",
        "T2",
        "--owner",
        "w2",
        "--lease-epoch",
        str(c2["lease_epoch"]),
        "--json",
    )
    assert s2_stale.returncode == 1
    assert json.loads(s2_stale.stdout)["code"] == "STALE_PLAN_REVISION"

    # Fresh claim T3 at revision 2 rejects explicit stale --plan-revision 1, then succeeds at revision 2
    c3 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T3", owner="w3")
    assert c3["ok"] and c3["plan_revision"] == 2

    s3_old_arg = coordination.seal_work_unit(
        repo, goal_id="G51", task_id="T3", owner="w3", lease_epoch=c3["lease_epoch"], plan_revision=1
    )
    assert s3_old_arg["ok"] is False
    assert s3_old_arg["code"] == "STALE_PLAN_REVISION"

    s3_ok = coordination.seal_work_unit(
        repo,
        goal_id="G51",
        task_id="T3",
        owner="w3",
        lease_epoch=c3["lease_epoch"],
        plan_revision=2,
        verification_digest="2" * 64,
    )
    assert s3_ok["ok"] is True
    assert s3_ok["plan_revision"] == 2
    assert s3_ok["lease"]["state"] == "SEALED"


# ---------------------------------------------------------------------------
# 5. T506 (U5-C4): Optimistic Prepare + verification_input_digest CAS,
#    Bounded Fair Ordering, committed_tx_ids Crash Recovery & Conflict
#    Classification / Automatic Serial Degradation
# ---------------------------------------------------------------------------


def test_integrate_unit_reuses_verification_on_coordination_churn_and_preserves_siblings(
    tmp_path: Path,
) -> None:
    """# contract: U5-C4
    Verify optimistic prepare + `integrate-unit` deterministically reuses verification
    (`verification_reused: true`) when `base_digest == current_digest` despite sibling
    lease/coordination churn, preserves sibling leases & resources intact, records `tx_id`
    in `committed_tx_ids`, and marks the unit `INTEGRATED`.
    """
    tasks_yaml = """goal_id: G51
tasks:
  - id: T1
    title: Core unit 1
    status: TODO
    depends_on: []
  - id: T2
    title: Sibling unit 2
    status: TODO
    depends_on: []
"""
    repo = _init_unified_repo(tmp_path, goal_id="G51", max_concurrency=3, tasks_yaml=tasks_yaml)

    c1 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T1", owner="w1", resources=["res_a"])
    assert c1["ok"] is True
    # Sibling claims T2 and renews lease -> unrelated coordination churn advances fencing_token
    c2 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T2", owner="w2", resources=["res_b"])
    assert c2["ok"] is True
    r2 = coordination.renew_work_unit_lease(
        repo, goal_id="G51", task_id="T2", owner="w2", lease_epoch=c2["lease_epoch"], ttl_minutes=45
    )
    assert r2["ok"] is True

    digest = "d" * 64
    s1 = coordination.seal_work_unit(
        repo,
        goal_id="G51",
        task_id="T1",
        owner="w1",
        lease_epoch=c1["lease_epoch"],
        verification_digest=digest,
    )
    assert s1["ok"] is True

    # Integrate T1 via CLI with matching base/current digest and coordination-only sibling churn
    integ = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-g51-t1-001",
        "--base-digest",
        digest,
        "--current-digest",
        digest,
        "--sibling-changed-files",
        ".agents/coordination.json",
        "--json",
    )
    assert integ.returncode == 0, integ.stdout + integ.stderr
    data = json.loads(integ.stdout)
    assert data["ok"] is True
    assert data["status"] == "INTEGRATED"
    assert data["verification_reused"] is True
    assert data["requires_reverify"] is False
    assert data["conflict_category"] == "COORDINATION_CHURN_NON_CONFLICT"

    coord = coordination.load_coordination(repo)
    assert "tx-g51-t1-001" in coord["committed_tx_ids"]
    assert coord["leases"]["G51/T1"]["state"] == "INTEGRATED"
    assert coord["leases"]["G51/T1"]["tx_id"] == "tx-g51-t1-001"
    # Sibling T2 lease & resource preserved completely intact
    assert coord["leases"]["G51/T2"]["state"] == "ACTIVE"
    assert coord["leases"]["G51/T2"]["owner"] == "w2"
    assert coord["leases"]["G51/T2"]["lease_epoch"] == c2["lease_epoch"]
    assert coord["resources"].get("res_b") == "w2"


def test_integrate_unit_rejects_drift_stale_epoch_stale_revision_and_frozen_unit(
    tmp_path: Path,
) -> None:
    """# contract: U5-C4
    Verify `integrate-unit` rejects:
    - digest mismatch (`VERIFICATION_DIGEST_DRIFT`),
    - contract/product file drift even when digests match (`VERIFICATION_DIGEST_DRIFT`),
    - stale `lease_epoch` (`STALE_LEASE_EPOCH`),
    - stale `plan_revision` (`STALE_PLAN_REVISION`),
    - frozen downstream unit (`UPSTREAM_ARTIFACT_INVALIDATED`),
    all without losing sibling state.
    """
    tasks_yaml = """goal_id: G51
tasks:
  - id: T1
    title: Producer task
    status: IN_PROGRESS
    depends_on: []
  - id: T2
    title: Sibling active task
    status: TODO
    depends_on: []
  - id: T3
    title: Downstream consumer task
    status: TODO
    depends_on: []
    artifact_deps: ["T1:schema_v1"]
"""
    repo = _init_unified_repo(tmp_path, goal_id="G51", max_concurrency=3, tasks_yaml=tasks_yaml)

    c1 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T1", owner="w1")
    c2 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T2", owner="w2", resources=["sib_lock"])
    assert c1["ok"] and c2["ok"]

    # 1. Digest mismatch -> VERIFICATION_DIGEST_DRIFT
    drift_res = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-drift-1",
        "--base-digest",
        "a" * 64,
        "--current-digest",
        "b" * 64,
        "--json",
    )
    assert drift_res.returncode == 1
    drift_data = json.loads(drift_res.stdout)
    assert drift_data["ok"] is False
    assert drift_data["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert drift_data["verification_reused"] is False
    assert drift_data["requires_reverify"] is True

    # 2. Contract file drift even with equal digests -> VERIFICATION_DIGEST_DRIFT
    contract_drift = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-drift-2",
        "--base-digest",
        "a" * 64,
        "--current-digest",
        "a" * 64,
        "--contract-changed-files",
        "docs/contracts/api.json",
        "--json",
    )
    assert contract_drift.returncode == 1
    cd_data = json.loads(contract_drift.stdout)
    assert cd_data["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert cd_data["verification_reused"] is False
    assert cd_data["requires_reverify"] is True

    # 3. Stale lease_epoch -> STALE_LEASE_EPOCH
    stale_ep = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"] - 1),
        "--tx-id",
        "tx-stale-ep",
        "--base-digest",
        "a" * 64,
        "--current-digest",
        "a" * 64,
        "--json",
    )
    assert stale_ep.returncode == 1
    assert json.loads(stale_ep.stdout)["code"] == "STALE_LEASE_EPOCH"

    # 4. Frozen downstream unit -> UPSTREAM_ARTIFACT_INVALIDATED
    pub = coordination.publish_artifact(
        repo, goal_id="G51", producer_task="T1", artifact_id="schema_v1", artifact_digest="e" * 64
    )
    assert pub["ok"] is True
    c3 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T3", owner="w3")
    assert c3["ok"] is True
    inv = coordination.invalidate_artifact(
        repo, goal_id="G51", producer_task="T1", artifact_id="schema_v1", reason="schema rolled back"
    )
    assert inv["ok"] is True
    frozen_int = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T3",
        "--owner",
        "w3",
        "--lease-epoch",
        str(c3["lease_epoch"]),
        "--tx-id",
        "tx-frozen",
        "--base-digest",
        "a" * 64,
        "--current-digest",
        "a" * 64,
        "--json",
    )
    assert frozen_int.returncode == 1
    assert json.loads(frozen_int.stdout)["code"] == "UPSTREAM_ARTIFACT_INVALIDATED"

    # 5. Stale plan_revision -> STALE_PLAN_REVISION
    pr = coordination.bump_plan_revision(repo, goal_id="G51", reason="tightened acceptance")
    assert pr["ok"] is True
    stale_rev = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-stale-rev",
        "--base-digest",
        "a" * 64,
        "--current-digest",
        "a" * 64,
        "--json",
    )
    assert stale_rev.returncode == 1
    assert json.loads(stale_rev.stdout)["code"] == "STALE_PLAN_REVISION"

    # Sibling T2 lease & resource untouched across all rejections
    coord = coordination.load_coordination(repo)
    assert coord["leases"]["G51/T2"]["state"] == "ACTIVE"
    assert coord["resources"].get("sib_lock") == "w2"
    assert coord["committed_tx_ids"] == []


def test_bounded_fair_cas_ordering_prevents_starvation_under_continuous_contention(
    tmp_path: Path,
) -> None:
    """# contract: U5-C4
    Verify bounded fair CAS ordering (`integration_queue` + `priority_after_retries`):
    when T1 hits CAS contention twice, it is promoted to head-of-line priority so
    newcomers T2 and T3 receive `FAIRNESS_YIELD` until T1 integrates, guaranteeing
    bounded completion with zero starvation.
    """
    tasks_yaml = """goal_id: G51
tasks:
  - id: T1
    title: Aged waiter
    status: TODO
    depends_on: []
  - id: T2
    title: Newcomer 1
    status: TODO
    depends_on: []
  - id: T3
    title: Newcomer 2
    status: TODO
    depends_on: []
"""
    repo = _init_unified_repo(tmp_path, goal_id="G51", max_concurrency=3, tasks_yaml=tasks_yaml)

    c1 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T1", owner="w1")
    c2 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T2", owner="w2")
    c3 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T3", owner="w3")
    assert c1["ok"] and c2["ok"] and c3["ok"]
    digest = "f" * 64

    # T1 encounters CAS contention twice (stale expected_fencing_token) -> promoted at retry 2
    cont1 = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-fair-1",
        "--base-digest",
        digest,
        "--current-digest",
        digest,
        "--expected-fencing-token",
        "1",
        "--max-cas-retries",
        "2",
        "--json",
    )
    assert cont1.returncode == 1
    d1 = json.loads(cont1.stdout)
    assert d1["code"] == "CAS_CONTENTION"
    assert d1["retries"] == 1
    assert d1["priority_promoted"] is False

    cont2 = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-fair-1",
        "--base-digest",
        digest,
        "--current-digest",
        digest,
        "--expected-fencing-token",
        "1",
        "--max-cas-retries",
        "2",
        "--json",
    )
    assert cont2.returncode == 1
    d2 = json.loads(cont2.stdout)
    assert d2["code"] == "CAS_CONTENTION"
    assert d2["retries"] == 2
    assert d2["priority_promoted"] is True

    # Newcomers T2 and T3 CANNOT starve T1 -> both get FAIRNESS_YIELD pointing to G51/T1
    for tid, owner, epoch, tx in [
        ("T2", "w2", c2["lease_epoch"], "tx-fair-2"),
        ("T3", "w3", c3["lease_epoch"], "tx-fair-3"),
    ]:
        yld = _run_proto(
            repo,
            "integrate-unit",
            "--goal",
            "G51",
            "--task-id",
            tid,
            "--owner",
            owner,
            "--lease-epoch",
            str(epoch),
            "--tx-id",
            tx,
            "--base-digest",
            digest,
            "--current-digest",
            digest,
            "--max-cas-retries",
            "2",
            "--json",
        )
        assert yld.returncode == 1
        ydata = json.loads(yld.stdout)
        assert ydata["code"] == "FAIRNESS_YIELD"
        assert ydata["priority_unit_key"] == "G51/T1"

    # Head-of-line aged waiter T1 now integrates cleanly!
    t1_ok = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-fair-1",
        "--base-digest",
        digest,
        "--current-digest",
        digest,
        "--max-cas-retries",
        "2",
        "--json",
    )
    assert t1_ok.returncode == 0, t1_ok.stdout + t1_ok.stderr
    assert json.loads(t1_ok.stdout)["status"] == "INTEGRATED"

    # Once T1 clears head-of-line, T2 and T3 complete cleanly with zero starvation
    t2_ok = coordination.integrate_work_unit(
        repo,
        goal_id="G51",
        task_id="T2",
        owner="w2",
        lease_epoch=c2["lease_epoch"],
        tx_id="tx-fair-2",
        base_digest=digest,
        current_digest=digest,
        max_cas_retries=2,
    )
    assert t2_ok["ok"] is True
    t3_ok = coordination.integrate_work_unit(
        repo,
        goal_id="G51",
        task_id="T3",
        owner="w3",
        lease_epoch=c3["lease_epoch"],
        tx_id="tx-fair-3",
        base_digest=digest,
        current_digest=digest,
        max_cas_retries=2,
    )
    assert t3_ok["ok"] is True
    coord = coordination.load_coordination(repo)
    assert coord["integration_queue"] == []
    assert coord["committed_tx_ids"] == ["tx-fair-1", "tx-fair-2", "tx-fair-3"]


def test_committed_tx_ids_crash_recovery_and_idempotent_replay_zero_duplicate_merges(
    tmp_path: Path,
) -> None:
    """# contract: U5-C4
    Verify lost-confirmation crash recovery:
    - Uncommitted tx_id -> `confirm-tx` returns `NOT_COMMITTED` / `TX_NOT_FOUND` (exit 1).
    - After commit + simulated lost-confirmation crash (lingering SEALED lease with resources),
      `confirm-tx` returns `ALREADY_COMMITTED` (`idempotent_replay: true`,
      `duplicate_merge_prevented: true`) and reconciles the lingering lease cleanly to `INTEGRATED`.
    - Replaying `integrate-unit` with the same `tx_id` also returns idempotent `ALREADY_COMMITTED`
      with zero duplicate entries in `committed_tx_ids`.
    """
    repo = _init_unified_repo(tmp_path, goal_id="G51", max_concurrency=2)
    c1 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T1", owner="w1", resources=["db_lock"])
    assert c1["ok"] is True
    digest = "9" * 64

    # 1. Before commit: confirm-tx reports NOT_COMMITTED / TX_NOT_FOUND
    uncommitted = _run_proto(
        repo, "confirm-tx", "--tx-id", "tx-crash-42", "--goal", "G51", "--task-id", "T1", "--json"
    )
    assert uncommitted.returncode == 1
    u_data = json.loads(uncommitted.stdout)
    assert u_data["ok"] is False
    assert u_data["status"] == "NOT_COMMITTED"
    assert u_data["error_code"] == "TX_NOT_FOUND"

    # 2. Commit succeeds remotely, then simulate lost confirmation leaving a lingering SEALED lease
    ok_res = coordination.integrate_work_unit(
        repo,
        goal_id="G51",
        task_id="T1",
        owner="w1",
        lease_epoch=c1["lease_epoch"],
        tx_id="tx-crash-42",
        base_digest=digest,
        current_digest=digest,
    )
    assert ok_res["ok"] is True

    # Simulate partial crash state where tx_id is in committed_tx_ids but lease remained SEALED
    coord = coordination.load_coordination(repo)
    coord["leases"]["G51/T1"]["state"] = "SEALED"
    coord["leases"]["G51/T1"]["resources"] = ["db_lock"]
    coord["resources"]["db_lock"] = "w1"
    coordination.save_coordination(repo, coord)

    # 3. confirm-tx detects committed tx, reconciles lease to INTEGRATED, prevents duplicate merge
    conf = _run_proto(
        repo, "confirm-tx", "--tx-id", "tx-crash-42", "--goal", "G51", "--task-id", "T1", "--json"
    )
    assert conf.returncode == 0, conf.stdout + conf.stderr
    c_data = json.loads(conf.stdout)
    assert c_data["ok"] is True
    assert c_data["status"] == "ALREADY_COMMITTED"
    assert c_data["idempotent_replay"] is True
    assert c_data["duplicate_merge_prevented"] is True
    assert c_data["lease_reconciled"] is True

    coord_after = coordination.load_coordination(repo)
    assert coord_after["leases"]["G51/T1"]["state"] == "INTEGRATED"
    assert "db_lock" not in coord_after["resources"]

    # 4. Replaying integrate-unit with the same tx_id is also idempotent (zero duplicate merges)
    replay = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-crash-42",
        "--base-digest",
        digest,
        "--current-digest",
        digest,
        "--json",
    )
    assert replay.returncode == 0, replay.stdout + replay.stderr
    r_data = json.loads(replay.stdout)
    assert r_data["ok"] is True
    assert r_data["status"] == "ALREADY_COMMITTED"
    assert r_data["idempotent_replay"] is True
    assert r_data["duplicate_merge_prevented"] is True

    coord_final = coordination.load_coordination(repo)
    assert coord_final["committed_tx_ids"].count("tx-crash-42") == 1


def test_conflict_classifier_shared_contract_semantic_conflict_and_auto_serial_degradation(
    tmp_path: Path,
) -> None:
    """# contract: U5-C4
    Verify:
    - `classify-conflict` classifies coordination-only churn (`COORDINATION_CHURN_NON_CONFLICT`),
      direct file overlap (`FILE_OVERLAP_CONFLICT`), and disjoint-file shared-contract semantic
      conflicts (`SHARED_CONTRACT_SEMANTIC_CONFLICT`).
    - Repeated identical-cause conflicts (`>= 2` consecutive) inside `integrate-unit`
      automatically degrade `coordination.json` `max_concurrency` to `1`
      (`degraded_to_serial: true`, `degradation_reason: "REPEATED_IDENTICAL_CONFLICT"`).
    """
    repo = _init_unified_repo(tmp_path, goal_id="G51", max_concurrency=3)

    # 1. CLI classify-conflict: benign coordination churn
    benign = _run_proto(
        repo,
        "classify-conflict",
        "--sibling-changed-files",
        ".agents/coordination.json",
        "--json",
    )
    assert benign.returncode == 0, benign.stdout + benign.stderr
    b_data = json.loads(benign.stdout)
    assert b_data["category"] == "COORDINATION_CHURN_NON_CONFLICT"
    assert b_data["is_conflict"] is False
    assert b_data["eligible_for_reuse"] is True

    # 2. CLI classify-conflict: direct file overlap
    overlap = _run_proto(
        repo,
        "classify-conflict",
        "--product-changed-files",
        "src/alpha.py,src/shared.py",
        "--sibling-changed-files",
        "src/shared.py,src/beta.py",
        "--json",
    )
    assert overlap.returncode == 1
    o_data = json.loads(overlap.stdout)
    assert o_data["category"] == "FILE_OVERLAP_CONFLICT"
    assert o_data["is_conflict"] is True
    assert o_data["overlapping_files"] == ["src/shared.py"]

    # 3. CLI classify-conflict: DISJOINT files touching overlapping shared_contracts
    sem = _run_proto(
        repo,
        "classify-conflict",
        "--product-changed-files",
        "src/api_server.py",
        "--sibling-changed-files",
        "src/web_client.py",
        "--shared-contracts",
        "order_schema_v2,auth_token_v1",
        "--sibling-shared-contracts",
        "order_schema_v2",
        "--json",
    )
    assert sem.returncode == 1
    s_data = json.loads(sem.stdout)
    assert s_data["category"] == "SHARED_CONTRACT_SEMANTIC_CONFLICT"
    assert s_data["disjoint_files"] is True
    assert s_data["overlapping_contracts"] == ["order_schema_v2"]

    # 4. Repeated identical-cause conflicts inside integrate-unit auto-degrade max_concurrency -> 1
    c1 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T1", owner="w1")
    c2 = coordination.claim_work_unit(repo, goal_id="G51", task_id="T2", owner="w2")
    assert c1["ok"] and c2["ok"]
    digest = "7" * 64

    # First occurrence of SHARED_CONTRACT_SEMANTIC_CONFLICT:order_schema_v2 -> rejected, not yet degraded
    first = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-sem-1",
        "--base-digest",
        digest,
        "--current-digest",
        digest,
        "--product-changed-files",
        "src/api_server.py",
        "--sibling-changed-files",
        "src/web_client.py",
        "--shared-contracts",
        "order_schema_v2",
        "--sibling-shared-contracts",
        "order_schema_v2",
        "--json",
    )
    assert first.returncode == 1
    f_data = json.loads(first.stdout)
    assert f_data["code"] == "SHARED_CONTRACT_SEMANTIC_CONFLICT"
    assert f_data["consecutive_identical_conflicts"] == 1
    assert f_data["degraded_to_serial"] is False
    assert f_data["max_concurrency"] == 3

    # Second consecutive identical-cause conflict -> auto-degrades max_concurrency to 1!
    second = _run_proto(
        repo,
        "integrate-unit",
        "--goal",
        "G51",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(c1["lease_epoch"]),
        "--tx-id",
        "tx-sem-2",
        "--base-digest",
        digest,
        "--current-digest",
        digest,
        "--product-changed-files",
        "src/api_server.py",
        "--sibling-changed-files",
        "src/web_client.py",
        "--shared-contracts",
        "order_schema_v2",
        "--sibling-shared-contracts",
        "order_schema_v2",
        "--json",
    )
    assert second.returncode == 1
    sec_data = json.loads(second.stdout)
    assert sec_data["code"] == "SHARED_CONTRACT_SEMANTIC_CONFLICT"
    assert sec_data["consecutive_identical_conflicts"] == 2
    assert sec_data["degraded_to_serial"] is True
    assert sec_data["degradation_reason"] == "REPEATED_IDENTICAL_CONFLICT"
    assert sec_data["max_concurrency"] == 1

    coord = coordination.load_coordination(repo)
    assert coord["max_concurrency"] == 1
    assert coord["degraded_to_serial"] is True
    assert coord["degradation_reason"] == "REPEATED_IDENTICAL_CONFLICT"
    assert len(coord["conflict_history"]) == 2
    # Sibling T2 lease preserved intact
    assert coord["leases"]["G51/T2"]["state"] == "ACTIVE"


# ---------------------------------------------------------------------------
# 6. T507 (U5-C3, U5-C4): Real Multi-Worktree Bare-Git Concurrent Stress
#    & Negative Counterexample Verification
# ---------------------------------------------------------------------------


def test_real_multi_worktree_bare_git_concurrent_stress_and_counterexamples(
    tmp_path: Path,
) -> None:
    """# contract: U5-C3 # contract: U5-C4
    Real multi-worktree bare-Git end-to-end stress & negative counterexample suite:
    - Bare remote (`git init --bare`) + main working clone migrated to unified
      `.agents/coordination.json` + `.agents/goals/G1/` with `max_concurrency = 3`
      and tasks `A`, `B` (independent), `C` (`artifact_deps: ["A:schema_v1"]`).
    - >=2 isolated git worktrees (`wt_a`, `wt_b`) genuinely overlapping in wall-clock
      time via `threading.Barrier` + `ThreadPoolExecutor`.
    - Early release of 3rd isolated worktree (`wt_c`) via `publish-artifact` BEFORE
      Worker A finishes full closeout.
    - Deterministic verification of all negative counterexamples & safety invariants:
      unverified early release (`ARTIFACT_NOT_VERIFIED`), stale `lease_epoch`
      (`STALE_LEASE_EPOCH`), coordination-churn verification reuse
      (`verification_reused == True`) vs. product/contract drift
      (`VERIFICATION_DIGEST_DRIFT`), contention fairness (`FAIRNESS_YIELD`),
      crash-recovery idempotency (`confirm-tx` / `ALREADY_COMMITTED`),
      disjoint-file shared-contract conflict (`SHARED_CONTRACT_SEMANTIC_CONFLICT`) +
      auto-serial degradation, and upstream revocation freeze
      (`UPSTREAM_ARTIFACT_INVALIDATED`).
    """
    import concurrent.futures
    import hashlib
    import threading
    import time

    # 1. Initialize real bare remote + main working clone on `dev/auto-dev`
    bare_remote = tmp_path / "origin.git"
    bare_remote.mkdir(parents=True, exist_ok=True)
    _git(bare_remote, "init", "--bare", "-b", "dev/auto-dev")

    tasks_yaml = """goal_id: G1
tasks:
  - id: A
    title: Independent producer A
    status: TODO
    depends_on: []
    write_scope:
      - src/module_a.py
      - contracts/schema_v1.json
    verify_cmd: "test -f src/module_a.py"
  - id: B
    title: Independent sibling B
    status: TODO
    depends_on: []
    write_scope:
      - src/module_b.py
    verify_cmd: "test -f src/module_b.py"
  - id: C
    title: Downstream consumer C (early release via A:schema_v1)
    status: TODO
    depends_on: []
    artifact_deps:
      - A:schema_v1
    write_scope:
      - src/module_c.py
    verify_cmd: "test -f src/module_c.py"
"""
    main_clone = _init_unified_repo(
        tmp_path / "workspace",
        goal_id="G1",
        max_concurrency=3,
        tasks_yaml=tasks_yaml,
    )
    _git(main_clone, "remote", "add", "origin", str(bare_remote))
    _git(main_clone, "push", "-u", "origin", "dev/auto-dev")
    assert (main_clone / ".agents/coordination.json").is_file()
    assert (main_clone / ".agents/goals/G1/TASKS.yaml").is_file()
    assert not (main_clone / ".agents/lock.json").exists()
    assert not (main_clone / ".agents/current").exists()

    # 2. Create 3 isolated git worktrees backed by the bare remote
    wt_a = tmp_path / "wt_a"
    wt_b = tmp_path / "wt_b"
    wt_c = tmp_path / "wt_c"
    _git(main_clone, "worktree", "add", "-b", "work/A", str(wt_a), "dev/auto-dev")
    _git(main_clone, "worktree", "add", "-b", "work/B", str(wt_b), "dev/auto-dev")
    _git(main_clone, "worktree", "add", "-b", "work/C", str(wt_c), "dev/auto-dev")

    try:
        wt_list = _git(main_clone, "worktree", "list", "--porcelain").stdout
        for wt_dir in (main_clone, wt_a, wt_b, wt_c):
            assert str(wt_dir.resolve()) in wt_list
        tops = {
            _git(wt_dir, "rev-parse", "--show-toplevel").stdout.strip()
            for wt_dir in (main_clone, wt_a, wt_b, wt_c)
        }
        assert len(tops) == 4

        # 3. Negative counterexample: unverified early release of C is hard-rejected
        c_early_fail = _run_proto(
            main_clone, "claim-unit", "--goal", "G1", "--task-id", "C", "--owner", "worker-c", "--json"
        )
        assert c_early_fail.returncode == 1
        assert json.loads(c_early_fail.stdout)["code"] == "ARTIFACT_NOT_VERIFIED"

        # Capture baseline verification digests before product mutations
        base_digest_a = json.loads(
            _run_proto(main_clone, "verification-digest", "--goal-id", "G1", "--task-id", "A", "--json").stdout
        )["verification_input_digest"]
        base_digest_b = json.loads(
            _run_proto(main_clone, "verification-digest", "--goal-id", "G1", "--task-id", "B", "--json").stdout
        )["verification_input_digest"]

        # 4. Concurrent multi-worktree execution (wt_a || wt_b) + early release of wt_c
        coord_lock = threading.Lock()
        overlap_barrier = threading.Barrier(2)
        artifact_published = threading.Event()
        c_claimed_early = threading.Event()
        timing: dict[str, tuple[float, float]] = {}
        epochs: dict[str, int] = {}
        a_state_when_c_claimed: dict[str, str] = {}

        def _worker_a() -> None:
            with coord_lock:
                res = _run_proto(
                    main_clone,
                    "claim-unit",
                    "--goal",
                    "G1",
                    "--task-id",
                    "A",
                    "--owner",
                    "worker-a",
                    "--resources",
                    "res_a",
                    "--json",
                )
                assert res.returncode == 0, res.stdout + res.stderr
                epochs["A"] = json.loads(res.stdout)["lease_epoch"]

            overlap_barrier.wait(timeout=15)
            t0 = time.monotonic()

            (wt_a / "src").mkdir(exist_ok=True)
            (wt_a / "contracts").mkdir(exist_ok=True)
            (wt_a / "src/module_a.py").write_text("SCHEMA_VERSION = 1\n", encoding="utf-8")
            schema_bytes = b'{"schema": "v1", "fields": ["id", "status"]}\n'
            (wt_a / "contracts/schema_v1.json").write_bytes(schema_bytes)
            _git(wt_a, "add", "src/module_a.py", "contracts/schema_v1.json")
            _git(wt_a, "commit", "-m", "feat(A): add module_a and schema_v1")
            _git(wt_a, "push", "-u", "origin", "work/A")
            time.sleep(0.05)

            # Publish authoritative verified artifact BEFORE Worker A seals/closes out
            schema_digest = hashlib.sha256(schema_bytes).hexdigest()
            with coord_lock:
                pub = _run_proto(
                    main_clone,
                    "publish-artifact",
                    "--goal",
                    "G1",
                    "--producer-task",
                    "A",
                    "--artifact-id",
                    "schema_v1",
                    "--artifact-digest",
                    schema_digest,
                    "--verified-by",
                    "ci-verifier",
                    "--json",
                )
                assert pub.returncode == 0, pub.stdout + pub.stderr
                assert json.loads(pub.stdout)["artifact"]["status"] == "VERIFIED"

            artifact_published.set()
            assert c_claimed_early.wait(timeout=15), "Worker C did not early-claim while A was active"
            t1 = time.monotonic()
            timing["A"] = (t0, t1)

        def _worker_b() -> None:
            with coord_lock:
                res = _run_proto(
                    main_clone,
                    "claim-unit",
                    "--goal",
                    "G1",
                    "--task-id",
                    "B",
                    "--owner",
                    "worker-b",
                    "--resources",
                    "res_b",
                    "--json",
                )
                assert res.returncode == 0, res.stdout + res.stderr
                epochs["B"] = json.loads(res.stdout)["lease_epoch"]

            overlap_barrier.wait(timeout=15)
            t0 = time.monotonic()

            (wt_b / "src").mkdir(exist_ok=True)
            (wt_b / "src/module_b.py").write_text("WORKER_B = True\n", encoding="utf-8")
            _git(wt_b, "add", "src/module_b.py")
            _git(wt_b, "commit", "-m", "feat(B): add module_b")
            _git(wt_b, "push", "-u", "origin", "work/B")
            time.sleep(0.05)

            t1 = time.monotonic()
            timing["B"] = (t0, t1)

        def _worker_c() -> None:
            assert artifact_published.wait(timeout=15), "Artifact A:schema_v1 was not published in time"
            with coord_lock:
                coord_now = coordination.load_coordination(main_clone)
                a_state_when_c_claimed["state"] = coord_now["leases"]["G1/A"]["state"]
                res = _run_proto(
                    main_clone,
                    "claim-unit",
                    "--goal",
                    "G1",
                    "--task-id",
                    "C",
                    "--owner",
                    "worker-c",
                    "--resources",
                    "res_c",
                    "--json",
                )
                assert res.returncode == 0, res.stdout + res.stderr
                epochs["C"] = json.loads(res.stdout)["lease_epoch"]
            c_claimed_early.set()

            (wt_c / "src").mkdir(exist_ok=True)
            (wt_c / "src/module_c.py").write_text("USES_SCHEMA_V1 = True\n", encoding="utf-8")
            _git(wt_c, "add", "src/module_c.py")
            _git(wt_c, "commit", "-m", "feat(C): add module_c consuming schema_v1")
            _git(wt_c, "push", "-u", "origin", "work/C")

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futs = [pool.submit(_worker_a), pool.submit(_worker_b), pool.submit(_worker_c)]
            for fut in futs:
                fut.result()

        # Prove genuine wall-clock overlap between isolated worktrees wt_a and wt_b
        assert max(timing["A"][0], timing["B"][0]) < min(timing["A"][1], timing["B"][1])
        # Prove Worker C was early-released BEFORE Worker A sealed or closed out
        assert a_state_when_c_claimed["state"] == "ACTIVE"

        # 5. Negative counterexample: stale lease_epoch is rejected across renew/seal/integrate
        stale_epoch = str(epochs["A"] - 1)
        for cmd_args in (
            ["renew-lease", "--goal", "G1", "--task-id", "A", "--owner", "worker-a", "--lease-epoch", stale_epoch, "--json"],
            ["seal-unit", "--goal", "G1", "--task-id", "A", "--owner", "worker-a", "--lease-epoch", stale_epoch, "--json"],
            [
                "integrate-unit",
                "--goal",
                "G1",
                "--task-id",
                "A",
                "--owner",
                "worker-a",
                "--lease-epoch",
                stale_epoch,
                "--tx-id",
                "tx-stale-A",
                "--base-digest",
                base_digest_a,
                "--current-digest",
                base_digest_a,
                "--json",
            ],
        ):
            r_stale = _run_proto(main_clone, *cmd_args)
            assert r_stale.returncode == 1
            assert json.loads(r_stale.stdout)["code"] == "STALE_LEASE_EPOCH"

        # 6. Unrelated coordination churn reuses deterministic verification (verification_reused == True)
        renew_b = _run_proto(
            main_clone,
            "renew-lease",
            "--goal",
            "G1",
            "--task-id",
            "B",
            "--owner",
            "worker-b",
            "--lease-epoch",
            str(epochs["B"]),
            "--ttl-minutes",
            "45",
            "--json",
        )
        assert renew_b.returncode == 0, renew_b.stdout + renew_b.stderr

        after_churn_digest_a = json.loads(
            _run_proto(main_clone, "verification-digest", "--goal-id", "G1", "--task-id", "A", "--json").stdout
        )["verification_input_digest"]
        assert after_churn_digest_a == base_digest_a

        seal_a = _run_proto(
            main_clone,
            "seal-unit",
            "--goal",
            "G1",
            "--task-id",
            "A",
            "--owner",
            "worker-a",
            "--lease-epoch",
            str(epochs["A"]),
            "--verification-digest",
            base_digest_a,
            "--json",
        )
        assert seal_a.returncode == 0, seal_a.stdout + seal_a.stderr

        integ_a = _run_proto(
            main_clone,
            "integrate-unit",
            "--goal",
            "G1",
            "--task-id",
            "A",
            "--owner",
            "worker-a",
            "--lease-epoch",
            str(epochs["A"]),
            "--tx-id",
            "tx-bare-A",
            "--base-digest",
            base_digest_a,
            "--current-digest",
            after_churn_digest_a,
            "--sibling-changed-files",
            ".agents/coordination.json",
            "--json",
        )
        assert integ_a.returncode == 0, integ_a.stdout + integ_a.stderr
        integ_a_data = json.loads(integ_a.stdout)
        assert integ_a_data["status"] == "INTEGRATED"
        assert integ_a_data["verification_reused"] is True
        assert integ_a_data["requires_reverify"] is False

        # Commit coordination state + merge work/A into dev/auto-dev and push to bare remote
        _git(main_clone, "add", ".agents/coordination.json")
        _git(main_clone, "commit", "-m", "chore: integrate unit A coordination state")
        _git(main_clone, "merge", "--no-ff", "work/A", "-m", "merge: integrate work/A into dev/auto-dev")
        _git(main_clone, "push", "origin", "dev/auto-dev")

        # 7. Product & contract drift rejects verification reuse (VERIFICATION_DIGEST_DRIFT)
        after_a_merge_digest_b = json.loads(
            _run_proto(main_clone, "verification-digest", "--goal-id", "G1", "--task-id", "B", "--json").stdout
        )["verification_input_digest"]
        assert after_a_merge_digest_b != base_digest_b

        drift_b = _run_proto(
            main_clone,
            "integrate-unit",
            "--goal",
            "G1",
            "--task-id",
            "B",
            "--owner",
            "worker-b",
            "--lease-epoch",
            str(epochs["B"]),
            "--tx-id",
            "tx-drift-B",
            "--base-digest",
            base_digest_b,
            "--current-digest",
            after_a_merge_digest_b,
            "--json",
        )
        assert drift_b.returncode == 1
        drift_b_data = json.loads(drift_b.stdout)
        assert drift_b_data["code"] == "VERIFICATION_DIGEST_DRIFT"
        assert drift_b_data["verification_reused"] is False
        assert drift_b_data["requires_reverify"] is True

        contract_drift_b = _run_proto(
            main_clone,
            "integrate-unit",
            "--goal",
            "G1",
            "--task-id",
            "B",
            "--owner",
            "worker-b",
            "--lease-epoch",
            str(epochs["B"]),
            "--tx-id",
            "tx-contract-drift-B",
            "--base-digest",
            after_a_merge_digest_b,
            "--current-digest",
            after_a_merge_digest_b,
            "--contract-changed-files",
            "contracts/schema_v1.json",
            "--json",
        )
        assert contract_drift_b.returncode == 1
        assert json.loads(contract_drift_b.stdout)["code"] == "VERIFICATION_DIGEST_DRIFT"

        # 8. Concurrent contention fairness (FAIRNESS_YIELD)
        for attempt in (1, 2):
            cont = _run_proto(
                main_clone,
                "integrate-unit",
                "--goal",
                "G1",
                "--task-id",
                "B",
                "--owner",
                "worker-b",
                "--lease-epoch",
                str(epochs["B"]),
                "--tx-id",
                "tx-bare-B",
                "--base-digest",
                after_a_merge_digest_b,
                "--current-digest",
                after_a_merge_digest_b,
                "--expected-fencing-token",
                "1",
                "--max-cas-retries",
                "2",
                "--json",
            )
            assert cont.returncode == 1
            cdata = json.loads(cont.stdout)
            assert cdata["code"] == "CAS_CONTENTION"
            assert cdata["priority_promoted"] is (attempt == 2)

        yield_c = _run_proto(
            main_clone,
            "integrate-unit",
            "--goal",
            "G1",
            "--task-id",
            "C",
            "--owner",
            "worker-c",
            "--lease-epoch",
            str(epochs["C"]),
            "--tx-id",
            "tx-bare-C-yield",
            "--base-digest",
            after_a_merge_digest_b,
            "--current-digest",
            after_a_merge_digest_b,
            "--max-cas-retries",
            "2",
            "--json",
        )
        assert yield_c.returncode == 1
        ydata = json.loads(yield_c.stdout)
        assert ydata["code"] == "FAIRNESS_YIELD"
        assert ydata["priority_unit_key"] == "G1/B"

        # Head-of-line Worker B now integrates cleanly and merges work/B -> dev/auto-dev
        integ_b = _run_proto(
            main_clone,
            "integrate-unit",
            "--goal",
            "G1",
            "--task-id",
            "B",
            "--owner",
            "worker-b",
            "--lease-epoch",
            str(epochs["B"]),
            "--tx-id",
            "tx-bare-B",
            "--base-digest",
            after_a_merge_digest_b,
            "--current-digest",
            after_a_merge_digest_b,
            "--max-cas-retries",
            "2",
            "--json",
        )
        assert integ_b.returncode == 0, integ_b.stdout + integ_b.stderr
        assert json.loads(integ_b.stdout)["status"] == "INTEGRATED"

        _git(main_clone, "add", ".agents/coordination.json")
        _git(main_clone, "commit", "-m", "chore: integrate unit B coordination state")
        _git(main_clone, "merge", "--no-ff", "work/B", "-m", "merge: integrate work/B into dev/auto-dev")
        _git(main_clone, "push", "origin", "dev/auto-dev")

        # 9. Crash-recovery idempotency (confirm-tx / ALREADY_COMMITTED)
        coord_crash = coordination.load_coordination(main_clone)
        coord_crash["leases"]["G1/B"]["state"] = "SEALED"
        coord_crash["leases"]["G1/B"]["resources"] = ["res_b"]
        coord_crash["resources"]["res_b"] = "worker-b"
        coordination.save_coordination(main_clone, coord_crash)

        conf_b = _run_proto(
            main_clone, "confirm-tx", "--tx-id", "tx-bare-B", "--goal", "G1", "--task-id", "B", "--json"
        )
        assert conf_b.returncode == 0, conf_b.stdout + conf_b.stderr
        conf_data = json.loads(conf_b.stdout)
        assert conf_data["status"] == "ALREADY_COMMITTED"
        assert conf_data["idempotent_replay"] is True
        assert conf_data["duplicate_merge_prevented"] is True
        assert conf_data["lease_reconciled"] is True

        replay_b = _run_proto(
            main_clone,
            "integrate-unit",
            "--goal",
            "G1",
            "--task-id",
            "B",
            "--owner",
            "worker-b",
            "--lease-epoch",
            str(epochs["B"]),
            "--tx-id",
            "tx-bare-B",
            "--base-digest",
            after_a_merge_digest_b,
            "--current-digest",
            after_a_merge_digest_b,
            "--json",
        )
        assert replay_b.returncode == 0, replay_b.stdout + replay_b.stderr
        assert json.loads(replay_b.stdout)["status"] == "ALREADY_COMMITTED"
        assert coordination.load_coordination(main_clone)["committed_tx_ids"].count("tx-bare-B") == 1

        # 10. Disjoint-file shared-contract conflict + automatic serial degradation
        cls_res = _run_proto(
            main_clone,
            "classify-conflict",
            "--product-changed-files",
            "src/module_c.py",
            "--sibling-changed-files",
            "src/module_b.py",
            "--shared-contracts",
            "schema_v1",
            "--sibling-shared-contracts",
            "schema_v1",
            "--json",
        )
        assert cls_res.returncode == 1
        cls_data = json.loads(cls_res.stdout)
        assert cls_data["category"] == "SHARED_CONTRACT_SEMANTIC_CONFLICT"
        assert cls_data["disjoint_files"] is True

        digest_c = json.loads(
            _run_proto(main_clone, "verification-digest", "--goal-id", "G1", "--task-id", "C", "--json").stdout
        )["verification_input_digest"]
        for idx in (1, 2):
            sem_int = _run_proto(
                main_clone,
                "integrate-unit",
                "--goal",
                "G1",
                "--task-id",
                "C",
                "--owner",
                "worker-c",
                "--lease-epoch",
                str(epochs["C"]),
                "--tx-id",
                f"tx-sem-C-{idx}",
                "--base-digest",
                digest_c,
                "--current-digest",
                digest_c,
                "--product-changed-files",
                "src/module_c.py",
                "--sibling-changed-files",
                "src/module_b.py",
                "--shared-contracts",
                "schema_v1",
                "--sibling-shared-contracts",
                "schema_v1",
                "--json",
            )
            assert sem_int.returncode == 1
            sdata = json.loads(sem_int.stdout)
            assert sdata["code"] == "SHARED_CONTRACT_SEMANTIC_CONFLICT"
            assert sdata["degraded_to_serial"] is (idx == 2)
            assert sdata["max_concurrency"] == (1 if idx == 2 else 3)
            if idx == 2:
                assert sdata["degradation_reason"] == "REPEATED_IDENTICAL_CONFLICT"

        # 11. Upstream revocation freeze (invalidate-artifact -> UPSTREAM_ARTIFACT_INVALIDATED)
        inv = _run_proto(
            main_clone,
            "invalidate-artifact",
            "--goal",
            "G1",
            "--producer-task",
            "A",
            "--artifact-id",
            "schema_v1",
            "--reason",
            "breaking schema change discovered after review",
            "--json",
        )
        assert inv.returncode == 0, inv.stdout + inv.stderr
        inv_data = json.loads(inv.stdout)
        assert "G1/C" in inv_data["frozen_units"]
        assert "G1/C" in inv_data["frozen_leases"]

        seal_c_frozen = _run_proto(
            main_clone,
            "seal-unit",
            "--goal",
            "G1",
            "--task-id",
            "C",
            "--owner",
            "worker-c",
            "--lease-epoch",
            str(epochs["C"]),
            "--json",
        )
        assert seal_c_frozen.returncode == 1
        assert json.loads(seal_c_frozen.stdout)["code"] == "UPSTREAM_ARTIFACT_INVALIDATED"

        integ_c_frozen = _run_proto(
            main_clone,
            "integrate-unit",
            "--goal",
            "G1",
            "--task-id",
            "C",
            "--owner",
            "worker-c",
            "--lease-epoch",
            str(epochs["C"]),
            "--tx-id",
            "tx-frozen-C",
            "--base-digest",
            digest_c,
            "--current-digest",
            digest_c,
            "--json",
        )
        assert integ_c_frozen.returncode == 1
        assert json.loads(integ_c_frozen.stdout)["code"] == "UPSTREAM_ARTIFACT_INVALIDATED"

        # Re-publishing A:schema_v1 unfreezes G1/C
        repub = _run_proto(
            main_clone,
            "publish-artifact",
            "--goal",
            "G1",
            "--producer-task",
            "A",
            "--artifact-id",
            "schema_v1",
            "--artifact-digest",
            "2" * 64,
            "--verified-by",
            "ci-verifier-v2",
            "--json",
        )
        assert repub.returncode == 0, repub.stdout + repub.stderr
        assert "G1/C" in json.loads(repub.stdout)["unfrozen_units"]

        # 12. Verify bare remote refs, integrated product files, and zero dual-state
        refs = _git(bare_remote, "show-ref").stdout
        for ref_name in (
            "refs/heads/dev/auto-dev",
            "refs/heads/work/A",
            "refs/heads/work/B",
            "refs/heads/work/C",
        ):
            assert ref_name in refs
        assert (main_clone / "src/module_a.py").is_file()
        assert (main_clone / "contracts/schema_v1.json").is_file()
        assert (main_clone / "src/module_b.py").is_file()
        assert not (main_clone / ".agents/lock.json").exists()
        assert not (main_clone / ".agents/current").exists()
    finally:
        for wt_dir in (wt_a, wt_b, wt_c):
            if wt_dir.exists():
                subprocess.run(
                    ["git", "worktree", "remove", "--force", str(wt_dir)],
                    cwd=main_clone,
                    capture_output=True,
                    text=True,
                    check=False,
                )


# contract: U5-C3
# contract: U5-C4
def test_wave1_forge_cli_real_git_cas_claim_publish_integrate_and_confirm_tx(tmp_path: Path) -> None:
    """Proves Forge CLI itself (zero test-script git CAS plumbing!) executes:
    1. claim-unit --remote origin --branch dev/auto-dev concurrent race with single winner;
    2. publish-artifact --artifact-path <file> computing real SHA-256 + candidate_sha + verification_input_digest;
    3. integrate-unit --worktree <wt> --remote origin --branch dev/auto-dev reusing verification on real remote
       coordination churn AND rejecting real remote product drift (VERIFICATION_DIGEST_DRIFT);
    4. confirm-tx --remote origin --branch dev/auto-dev reconciling a lost-confirmation crash with zero duplicate merges."""
    import concurrent.futures

    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-b", "dev/auto-dev", str(bare)], check=True, capture_output=True)

    seed = tmp_path / "seed"
    _git(tmp_path, "clone", str(bare), str(seed))
    _git(seed, "checkout", "-b", "dev/auto-dev")
    _git(seed, "config", "user.name", "Forge Seed")
    _git(seed, "config", "user.email", "seed@forge.local")

    (seed / "src").mkdir()
    (seed / "src" / "core.py").write_text("CORE = 1\n", encoding="utf-8")
    (seed / ".agents" / "goals" / "G1").mkdir(parents=True)
    (seed / ".agents" / "config.json").write_text(
        json.dumps({"integration_branch": "dev/auto-dev", "default_branch": "main"}, indent=2) + "\n",
        encoding="utf-8",
    )
    (seed / ".agents" / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "max_concurrency": 3,
                "fencing_token": 1,
                "plan_revision": 1,
                "active_goals": {"G1": {"status": "ACTIVE", "umbrella_ref": None, "goal_dir": ".agents/goals/G1"}},
                "leases": {},
                "resources": {},
                "artifacts": {},
                "frozen_units": {},
                "committed_tx_ids": [],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (seed / ".agents" / "goals" / "G1" / "GOAL.md").write_text("# Goal G1\n", encoding="utf-8")
    (seed / ".agents" / "goals" / "G1" / "TASKS.yaml").write_text(
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T1\n"
        "    title: Unit 1\n"
        "    status: TODO\n"
        "    depends_on: []\n"
        "  - id: T2\n"
        "    title: Unit 2\n"
        "    status: TODO\n"
        "    depends_on: []\n"
        "  - id: T3\n"
        "    title: Unit 3\n"
        "    status: TODO\n"
        "    depends_on: []\n",
        encoding="utf-8",
    )
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "bootstrap unified G1")
    _git(seed, "push", "-u", "origin", "dev/auto-dev")

    # Clone two independent worker repositories
    w1 = tmp_path / "worker1"
    w2 = tmp_path / "worker2"
    for w, name in ((w1, "w1"), (w2, "w2")):
        _git(tmp_path, "clone", "-b", "dev/auto-dev", str(bare), str(w))
        _git(w, "config", "user.name", name)
        _git(w, "config", "user.email", f"{name}@forge.local")

    # 1. Concurrent same-unit claim-unit --remote origin --branch dev/auto-dev race: exactly 1 winner!
    def _race_claim(repo_dir: Path, owner_name: str) -> dict:
        proc = _run_proto(
            repo_dir,
            "claim-unit",
            "--goal",
            "G1",
            "--task-id",
            "T1",
            "--owner",
            owner_name,
            "--remote",
            "origin",
            "--branch",
            "dev/auto-dev",
            "--json",
        )
        return json.loads(proc.stdout)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_race_claim, w1, "worker-1")
        f2 = pool.submit(_race_claim, w2, "worker-2")
        r1, r2 = f1.result(), f2.result()

    winners = [r for r in (r1, r2) if r.get("ok")]
    losers = [r for r in (r1, r2) if not r.get("ok")]
    assert len(winners) == 1, f"Expected single winner, got: {r1}, {r2}"
    assert len(losers) == 1
    assert losers[0]["code"] == "UNIT_ALREADY_LEASED"
    winner_repo = w1 if r1.get("ok") else w2
    winner_owner = winners[0]["owner"]
    winner_epoch = winners[0]["lease_epoch"]
    sibling_repo = w2 if r1.get("ok") else w1
    sibling_owner = "worker-2" if winner_owner == "worker-1" else "worker-1"

    # 2. publish-artifact --artifact-path computes real SHA-256 + candidate_sha + verification_input_digest
    art_file = winner_repo / "schema_out.json"
    art_bytes = b'{"schema": "v1", "ok": true}\n'
    art_file.write_bytes(art_bytes)
    expected_sha = hashlib.sha256(art_bytes).hexdigest()
    head_before_pub = _git(winner_repo, "rev-parse", "HEAD").stdout.strip()

    pub_ok = _run_proto(
        winner_repo,
        "publish-artifact",
        "--goal",
        "G1",
        "--producer-task",
        "T1",
        "--artifact-id",
        "schema-v1",
        "--artifact-path",
        str(art_file),
        "--verified-by",
        winner_owner,
        "--json",
    )
    assert pub_ok.returncode == 0, pub_ok.stdout + pub_ok.stderr
    pub_data = json.loads(pub_ok.stdout)
    assert pub_data["artifact"]["artifact_digest"] == expected_sha
    assert pub_data["artifact"]["candidate_sha"] == head_before_pub
    assert len(pub_data["artifact"]["verification_input_digest"]) == 64

    # Negative: explicit digest mismatch or empty file rejected
    empty_file = winner_repo / "empty.bin"
    empty_file.write_bytes(b"")
    pub_empty = _run_proto(
        winner_repo,
        "publish-artifact",
        "--goal",
        "G1",
        "--producer-task",
        "T1",
        "--artifact-id",
        "bad-empty",
        "--artifact-path",
        str(empty_file),
        "--json",
    )
    assert pub_empty.returncode == 1
    assert json.loads(pub_empty.stdout)["code"] == "EMPTY_ARTIFACT_FILE"

    pub_mismatch = _run_proto(
        winner_repo,
        "publish-artifact",
        "--goal",
        "G1",
        "--producer-task",
        "T1",
        "--artifact-id",
        "bad-mismatch",
        "--artifact-path",
        str(art_file),
        "--artifact-digest",
        "0" * 64,
        "--json",
    )
    assert pub_mismatch.returncode == 1
    assert json.loads(pub_mismatch.stdout)["code"] == "ARTIFACT_DIGEST_MISMATCH"
    # Restore winner_repo clean before product commit
    _git(winner_repo, "checkout", "--", ".agents/coordination.json")
    art_file.unlink()

    # 3. Worker commits product change on its worktree, while sibling causes REAL remote coordination churn
    (winner_repo / "src" / "feature_t1.py").write_text("FEATURE_T1 = True\n", encoding="utf-8")
    _git(winner_repo, "add", "src/feature_t1.py")
    _git(winner_repo, "commit", "-m", "implement T1 feature")
    t1_worker_commit = _git(winner_repo, "rev-parse", "HEAD").stdout.strip()

    # Sibling claims T2 via real remote CAS (causes unrelated coordination.json churn on origin/dev/auto-dev!)
    sib_claim = _run_proto(
        sibling_repo,
        "claim-unit",
        "--goal",
        "G1",
        "--task-id",
        "T2",
        "--owner",
        sibling_owner,
        "--remote",
        "origin",
        "--branch",
        "dev/auto-dev",
        "--json",
    )
    assert sib_claim.returncode == 0, sib_claim.stdout + sib_claim.stderr
    sib_epoch = json.loads(sib_claim.stdout)["lease_epoch"]

    # Forge CLI integrate-unit --worktree ... --remote origin --branch dev/auto-dev (NO caller-supplied digests!)
    integ_t1 = _run_proto(
        seed,
        "integrate-unit",
        "--goal",
        "G1",
        "--task-id",
        "T1",
        "--owner",
        winner_owner,
        "--lease-epoch",
        str(winner_epoch),
        "--tx-id",
        "tx-real-git-t1",
        "--worktree",
        str(winner_repo),
        "--remote",
        "origin",
        "--branch",
        "dev/auto-dev",
        "--worker-commit",
        t1_worker_commit,
        "--json",
    )
    assert integ_t1.returncode == 0, integ_t1.stdout + integ_t1.stderr
    integ_t1_data = json.loads(integ_t1.stdout)
    assert integ_t1_data["ok"] is True
    assert integ_t1_data["verification_reused"] is True
    assert integ_t1_data["tx_id"] == "tx-real-git-t1"

    # Verify sibling lease G1/T2 is preserved on origin AND product file src/feature_t1.py landed on origin!
    _git(seed, "fetch", "origin", "dev/auto-dev")
    remote_coord = json.loads(_git(seed, "show", "FETCH_HEAD:.agents/coordination.json").stdout)
    assert "tx-real-git-t1" in remote_coord["committed_tx_ids"]
    assert remote_coord["leases"]["G1/T1"]["state"] == "INTEGRATED"
    assert remote_coord["leases"]["G1/T2"]["state"] == "ACTIVE"
    assert "FEATURE_T1 = True" in _git(seed, "show", "FETCH_HEAD:src/feature_t1.py").stdout

    # 4. Now T2's base predates T1's product commit (src/feature_t1.py) -> REAL product drift MUST reject!
    (sibling_repo / "src" / "feature_t2.py").write_text("FEATURE_T2 = True\n", encoding="utf-8")
    _git(sibling_repo, "add", "src/feature_t2.py")
    _git(sibling_repo, "commit", "-m", "implement T2 feature")
    t2_worker_commit = _git(sibling_repo, "rev-parse", "HEAD").stdout.strip()
    remote_tip_before_drift = _git(seed, "rev-parse", "FETCH_HEAD").stdout.strip()

    integ_t2_drift = _run_proto(
        seed,
        "integrate-unit",
        "--goal",
        "G1",
        "--task-id",
        "T2",
        "--owner",
        sibling_owner,
        "--lease-epoch",
        str(sib_epoch),
        "--tx-id",
        "tx-real-git-t2-drift",
        "--worktree",
        str(sibling_repo),
        "--remote",
        "origin",
        "--branch",
        "dev/auto-dev",
        "--worker-commit",
        t2_worker_commit,
        "--json",
    )
    assert integ_t2_drift.returncode == 1
    drift_data = json.loads(integ_t2_drift.stdout)
    assert drift_data["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert drift_data["verification_reused"] is False
    # Verify remote tip was NOT pushed / mutated
    _git(seed, "fetch", "origin", "dev/auto-dev")
    assert _git(seed, "rev-parse", "FETCH_HEAD").stdout.strip() == remote_tip_before_drift

    # 5. confirm-tx --remote origin --branch dev/auto-dev reconciles lost-confirmation crash with zero duplicate merges
    # Simulate stale local clone (winner_repo still at pre-integration commit)
    commits_before_confirm = len(_git(seed, "rev-list", "FETCH_HEAD").stdout.splitlines())
    conf_ok = _run_proto(
        winner_repo,
        "confirm-tx",
        "--tx-id",
        "tx-real-git-t1",
        "--goal",
        "G1",
        "--task-id",
        "T1",
        "--remote",
        "origin",
        "--branch",
        "dev/auto-dev",
        "--json",
    )
    assert conf_ok.returncode == 0, conf_ok.stdout + conf_ok.stderr
    conf_data = json.loads(conf_ok.stdout)
    assert conf_data["status"] == "ALREADY_COMMITTED"
    assert conf_data["idempotent_replay"] is True
    assert conf_data["duplicate_merge_prevented"] is True

    # Remote commit count unchanged (zero duplicate merges)
    _git(seed, "fetch", "origin", "dev/auto-dev")
    assert len(_git(seed, "rev-list", "FETCH_HEAD").stdout.splitlines()) == commits_before_confirm

    # Unknown tx_id on remote returns TX_NOT_FOUND
    conf_miss = _run_proto(
        winner_repo,
        "confirm-tx",
        "--tx-id",
        "tx-never-pushed",
        "--remote",
        "origin",
        "--branch",
        "dev/auto-dev",
        "--json",
    )
    assert conf_miss.returncode == 1
    assert json.loads(conf_miss.stdout)["error_code"] == "TX_NOT_FOUND"
