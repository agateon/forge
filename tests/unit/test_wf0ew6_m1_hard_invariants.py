"""M1 regression suite for wf0ew6 & pr9zyb hard state-machine, history, evidence, and Guard invariants."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

import proto  # noqa: E402
from forge_lib import check_ops, coordination, guard_ops, state_store, verify_signals  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed ({res.returncode}): {res.stderr}")
    return res.stdout.strip()


def _seed_unified_repo(root: Path, active_goals: dict, leases: dict | None = None) -> str:
    _git(root, "init", "-b", "dev/auto-dev")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / ".agents").mkdir(parents=True, exist_ok=True)
    (root / ".agents/config.json").write_text(
        json.dumps({"default_branch": "main", "integration_branch": "dev/auto-dev"}, indent=2),
        encoding="utf-8",
    )
    coord = state_store.ensure_coord_defaults({
        "fencing_token": 10,
        "active_goals": active_goals,
        "leases": leases or {},
    })
    state_store.save_coordination(root, coord)
    for gid, entry in active_goals.items():
        gdir = root / entry.get("goal_dir", f".agents/goals/{gid}")
        gdir.mkdir(parents=True, exist_ok=True)
        (gdir / "GOAL.md").write_text(f"# Goal {gid}\n", encoding="utf-8")
        (gdir / "TASKS.yaml").write_text(
            f"goal_id: {gid}\ntasks:\n  - id: T000\n    status: TODO\n",
            encoding="utf-8",
        )
        (gdir / "PROGRESS.jsonl").write_text("", encoding="utf-8")
        (gdir / "HANDOFF.md").write_text(f"# Handoff {gid}\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "seed unified repo")
    return _git(root, "rev-parse", "HEAD")


def test_m1_1_paused_goal_never_selected_or_claimed(tmp_path: Path) -> None:
    _seed_unified_repo(
        tmp_path,
        {"V518": {"goal_dir": ".agents/goals/V518", "status": "PAUSED"}},
    )
    coord = state_store.load_coordination(tmp_path)
    assert state_store.resolve_default_goal_id(coord) == ""
    assert state_store.resolve_goal_dir(tmp_path) == tmp_path / ".agents/goals"

    nxt = proto.compute_next(tmp_path, capabilities={"code"}, allow_any_branch=True)
    assert nxt["decision"] == "IDLE"
    assert nxt["paused_goals"] == ["V518"]

    clm = coordination.claim_work_unit(tmp_path, goal_id="V518", task_id="T000", owner="worker-1")
    assert not clm["ok"]
    assert clm["code"] == "GOAL_PAUSED"


def test_m1_1_single_branch_slot_uniqueness_and_pause_resume(tmp_path: Path) -> None:
    _seed_unified_repo(
        tmp_path,
        {"G1": {"goal_dir": ".agents/goals/G1", "status": "ACTIVE"}},
    )
    # Cannot register a second ACTIVE goal while G1 occupies the slot
    r2 = coordination.register_goal(tmp_path, goal_id="G2", status="ACTIVE")
    assert not r2["ok"]
    assert r2["code"] == "CURRENT_GOAL_SLOT_OCCUPIED"

    # Claim on G1 succeeds, then pause_goal revokes the lease & bumps fencing_token
    clm = coordination.claim_work_unit(tmp_path, goal_id="G1", task_id="T000", owner="w1")
    assert clm["ok"]
    p = coordination.pause_goal(tmp_path, goal_id="G1", reason="user pause")
    assert p["ok"] and p["status"] == "PAUSED"
    assert "G1/T000" in p["revoked_leases"]

    # After pause, claiming G1 is blocked
    clm2 = coordination.claim_work_unit(tmp_path, goal_id="G1", task_id="T000", owner="w2")
    assert not clm2["ok"] and clm2["code"] == "GOAL_PAUSED"

    # Explicit resume restores ACTIVE
    res = coordination.resume_goal(tmp_path, goal_id="G1")
    assert res["ok"] and res["status"] == "ACTIVE"
    clm3 = coordination.claim_work_unit(tmp_path, goal_id="G1", task_id="T000", owner="w2")
    assert clm3["ok"]


def test_m1_2_pr9zyb_all_three_history_bypasses_blocked(tmp_path: Path) -> None:
    # Seed G1 ACCEPTED (with DONE T101 + RELEASE.json) + G2 PAUSED (with active lease)
    r1 = tmp_path / "case1"
    r1.mkdir()
    base1 = _seed_unified_repo(
        r1,
        {
            "G1": {"goal_dir": ".agents/goals/G1", "status": "ACCEPTED"},
            "G2": {"goal_dir": ".agents/goals/G2", "status": "PAUSED"},
        },
        leases={
            "G2/T000": {
                "goal_id": "G2",
                "task_id": "T000",
                "owner": "worker-2",
                "state": "ACTIVE",
                "expires_at": "2099-01-01T00:00:00Z",
            }
        },
    )
    # Bypass 1: Delete non-default G2 without archiving
    shutil.rmtree(r1 / ".agents/goals/G2")
    c1 = state_store.load_coordination(r1)
    del c1["active_goals"]["G2"]
    state_store.save_coordination(r1, c1)
    _git(r1, "add", "-A")
    _git(r1, "commit", "-m", "drop G2 without archive")
    errs1 = check_ops.verify_diff(r1, base_ref=base1, target_ref=_git(r1, "rev-parse", "HEAD"))
    assert any("UNARCHIVED_GOAL_REMOVAL" in e for e in errs1), errs1

    # Bypass 2: Archive G1 while deleting G2's ACTIVE lease
    r2 = tmp_path / "case2"
    r2.mkdir()
    _seed_unified_repo(
        r2,
        {
            "G1": {"goal_dir": ".agents/goals/G1", "status": "ACCEPTED"},
            "G2": {"goal_dir": ".agents/goals/G2", "status": "PAUSED"},
        },
        leases={
            "G2/T000": {
                "goal_id": "G2",
                "task_id": "T000",
                "owner": "worker-2",
                "state": "ACTIVE",
                "expires_at": "2099-01-01T00:00:00Z",
            }
        },
    )
    (r2 / ".agents/goals/G1/TASKS.yaml").write_text("goal_id: G1\ntasks:\n  - id: T101\n    status: DONE\n", encoding="utf-8")
    (r2 / ".agents/goals/G1/RELEASE.json").write_text(json.dumps({"verdict": "PASS"}), encoding="utf-8")
    _git(r2, "add", "-A")
    _git(r2, "commit", "-m", "prep G1 done")
    base2 = _git(r2, "rev-parse", "HEAD")

    shutil.move(str(r2 / ".agents/goals/G1"), str(r2 / ".agents/archive/G1"))
    c2 = state_store.load_coordination(r2)
    del c2["active_goals"]["G1"]
    del c2["leases"]["G2/T000"]
    state_store.save_coordination(r2, c2)
    _git(r2, "add", "-A")
    _git(r2, "commit", "-m", "archive G1 and drop G2 lease")
    errs2 = check_ops.verify_diff(r2, base_ref=base2, target_ref=_git(r2, "rev-parse", "HEAD"))
    assert any("G2/T000" in e for e in errs2), errs2

    # Bypass 3: Mutate non-default PAUSED G2 T000 TODO -> DONE without review
    r3 = tmp_path / "case3"
    r3.mkdir()
    base3 = _seed_unified_repo(
        r3,
        {
            "G1": {"goal_dir": ".agents/goals/G1", "status": "ACCEPTED"},
            "G2": {"goal_dir": ".agents/goals/G2", "status": "PAUSED"},
        },
    )
    (r3 / ".agents/goals/G2/TASKS.yaml").write_text("goal_id: G2\ntasks:\n  - id: T000\n    status: DONE\n", encoding="utf-8")
    _git(r3, "add", "-A")
    _git(r3, "commit", "-m", "jump G2 T000 to DONE")
    errs3 = check_ops.verify_diff(r3, base_ref=base3, target_ref=_git(r3, "rev-parse", "HEAD"))
    assert any("PAUSED_GOAL_MUTATION_FORBIDDEN" in e or "NON_ACTIVE_GOAL_TRANSITION" in e for e in errs3), errs3


def test_m1_3_structured_evidence_rejects_nonzero_rc_and_missing_candidate(tmp_path: Path) -> None:
    proof = tmp_path / "proof.json"
    obl = {
        "id": "OBL-1",
        "required_evidence": {
            "require_structured_artifact": True,
            "min_distinct_harnesses": 2,
        },
    }
    # Case 1: Non-zero pytest_rc inside harness_runs despite status=PASS
    proof.write_text(
        json.dumps({
            "candidate_sha": "abc123",
            "status": "PASS",
            "harness_runs": [
                {"harness": "opencode", "executed": True, "status": "PASS", "pytest_rc": 0},
                {"harness": "pi", "executed": True, "status": "PASS", "pytest_rc": 1, "forge_run_verify_rc": 1},
            ],
        }),
        encoding="utf-8",
    )
    err1 = verify_signals.validate_structured_evidence_contract(
        tmp_path, obl, {"artifact": "proof.json"}, expected_candidate_sha="abc123"
    )
    assert err1 is not None and "pytest_rc=1" in err1

    # Case 2: Missing candidate_sha when required_evidence is present
    proof.write_text(
        json.dumps({
            "status": "PASS",
            "harness_runs": [
                {"harness": "opencode", "executed": True, "status": "PASS", "pytest_rc": 0},
                {"harness": "pi", "executed": True, "status": "PASS", "pytest_rc": 0},
            ],
        }),
        encoding="utf-8",
    )
    err2 = verify_signals.validate_structured_evidence_contract(
        tmp_path, obl, {"artifact": "proof.json"}, expected_candidate_sha="abc123"
    )
    assert err2 is not None and "missing required candidate_sha" in err2

    # Case 3: Genuine PASS with matching candidate_sha, rc=0, and explicit negative_test entry
    proof.write_text(
        json.dumps({
            "candidate_sha": "abc123",
            "status": "PASS",
            "harness_runs": [
                {"harness": "opencode", "executed": True, "status": "PASS", "pytest_rc": 0},
                {"harness": "pi", "executed": True, "status": "PASS", "pytest_rc": 0},
            ],
            "negative_cases": [{"negative_test": True, "exit_code": 1}],
        }),
        encoding="utf-8",
    )
    err3 = verify_signals.validate_structured_evidence_contract(
        tmp_path, obl, {"artifact": "proof.json"}, expected_candidate_sha="abc123"
    )
    assert err3 is None


def test_m1_4_guard_override_rejects_self_asserted_actor_and_fake_policy_ref(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@e.com")
    _git(tmp_path, "config", "user.name", "T")
    (tmp_path / "README.md").write_text("hi\n", encoding="utf-8")
    (tmp_path / ".forge-guard").mkdir()
    (tmp_path / ".forge-guard/config.json").write_text(
        json.dumps({
            "schema_version": 1,
            "mode": "guard",
            "required_verify_cmd": "false",
            "allow_cmd_override": True,
            "authorized_override_actors": ["release-owner"],
        }),
        encoding="utf-8",
    )
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "init")

    # Self-asserted CLI actor without trusted CI identity MUST fail
    with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "", "CI": "", "GITHUB_ACTOR": ""}, clear=False):
        r1 = guard_ops.verify_guard(
            tmp_path,
            cmd="true",
            actor="release-owner",
            allow_cmd_override=True,
            override_reason="self-asserted",
        )
        assert not r1["ok"] and r1["error"] == "UNAUTHORIZED_VERIFY_CMD_OVERRIDE"

    # Nonexistent override_policy_ref MUST fail
    (tmp_path / ".forge-guard/config.json").write_text(
        json.dumps({
            "schema_version": 1,
            "mode": "guard",
            "required_verify_cmd": "false",
            "allow_cmd_override": True,
            "override_policy_ref": "docs/nonexistent-policy.md",
        }),
        encoding="utf-8",
    )
    r2 = guard_ops.verify_guard(
        tmp_path,
        cmd="true",
        allow_cmd_override=True,
        override_reason="fake policy",
    )
    assert not r2["ok"] and r2["error"] == "UNAUTHORIZED_VERIFY_CMD_OVERRIDE"

    # Valid Git-tracked policy ref + trusted CI actor MUST succeed
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/override-policy.json").write_text(
        json.dumps({"allow_cmd_override": True, "reason": "approved"}),
        encoding="utf-8",
    )
    (tmp_path / ".forge-guard/config.json").write_text(
        json.dumps({
            "schema_version": 1,
            "mode": "guard",
            "required_verify_cmd": "false",
            "allow_cmd_override": True,
            "authorized_override_actors": ["release-owner"],
            "override_policy_ref": "docs/override-policy.json",
        }),
        encoding="utf-8",
    )
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "track policy")
    with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "GITHUB_ACTOR": "release-owner"}, clear=False):
        r3 = guard_ops.verify_guard(
            tmp_path,
            cmd="true",
            actor="release-owner",
            allow_cmd_override=True,
            override_reason="ci-approved",
        )
        assert r3["ok"], r3
