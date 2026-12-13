"""Unit & CLI regression tests for Forge v0.5.1 bounded same-goal concurrency,
per-work-unit leases, artifact-driven DAG early release/invalidation freeze,
controlled plan-revision transactions, and unified layout full lifecycle support.

# contract: U5-C3
# contract: U5-C4
# contract: U5-C5
"""

from __future__ import annotations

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
