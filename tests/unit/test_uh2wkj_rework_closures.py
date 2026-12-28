"""Regression suite covering every P0 and P1 finding from Recteon uh2wkj independent review."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "tests" / "unit"))

import importlib.util  # noqa: E402
import proto  # noqa: E402
from forge_lib import branch_ops, coordination, hosting, writeback_ops  # noqa: E402
import test_wf0ew6_m2_dual_branch_e2e as m2  # noqa: E402


def _load_forge_loop():
    spec = importlib.util.spec_from_file_location("forge_loop_test", REPO_ROOT / "runtime" / "scripts" / "forge-loop.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_uh2wkj_p0_1_projection_rejects_fail_obligation_and_nonzero_rc(tmp_path: Path) -> None:
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    m2._seed_goal_in_worktree(wt_a, "A", product_file="src/unverified.py", product_content="BAD = True\n")
    c_a = m2._accept_goal_in_worktree(wt_a, "A")

    # Tamper RELEASE.json: keep top-level verdict=PASS, but A-C1=FAIL and pytest_rc=1 / forge_run_verify_rc=1
    rel_path = wt_a / ".agents/goals/A/RELEASE.json"
    rel_obj = json.loads(rel_path.read_text(encoding="utf-8"))
    rel_obj["results"]["A1-C1"]["verdict"] = "FAIL"
    rel_obj["pytest_rc"] = 1
    rel_obj["forge_run_verify_rc"] = 1
    rel_path.write_text(json.dumps(rel_obj, indent=2) + "\n", encoding="utf-8")
    m2._git(wt_a, "add", ".agents/goals/A/RELEASE.json")
    m2._git(wt_a, "commit", "-m", "forge(A): tamper RELEASE.json with FAIL obligation and nonzero rc")
    bad_c = m2._git(wt_a, "rev-parse", "HEAD").stdout.strip()

    # 1. build_delivery_projection MUST reject
    bdp = branch_ops.build_delivery_projection(wt_a, "A", base_ref="origin/main", source_ref=bad_c)
    assert bdp["ok"] is False

    # 2. Even if someone manually forges a projection commit P with matching trailer/digest,
    #    verify_delivery_projection, verify_diff, and conditional_land_projection MUST ALL reject!
    import hashlib, tempfile
    rel_raw = rel_path.read_bytes()
    c_digest = branch_ops.compute_product_tree_digest(wt_a, bad_c)
    neutral_blob = branch_ops._hash_object_blob(
        wt_a, (json.dumps(branch_ops.build_neutral_coordination_payload(), indent=2, sort_keys=True) + "\n").encode("utf-8")
    )
    with tempfile.TemporaryDirectory() as td:
        env = {"GIT_INDEX_FILE": str(Path(td) / "idx")}
        branch_ops._git(wt_a, "read-tree", bad_c, env=env)
        to_rm = [p for p in branch_ops._list_tree_entries(wt_a, bad_c) if branch_ops.is_branch_mutable_path(p)]
        branch_ops._git(wt_a, "update-index", "--force-remove", "--stdin", env=env, input_bytes=("\n".join(to_rm) + "\n").encode())
        branch_ops._git(wt_a, "update-index", "--index-info", env=env, input_bytes=f"100644 {neutral_blob}\t.agents/coordination.json\n".encode())
        fake_tree = branch_ops._git(wt_a, "write-tree", env=env).stdout.decode().strip()
    fake_msg = (
        "forge: forged projection\n\n"
        f"Forge-Delivery-Projection: v1\n"
        f"Forge-Goal-Id: A\n"
        f"Forge-Base-Sha: {m0}\n"
        f"Forge-Candidate-Sha: {bad_c}\n"
        f"Forge-Product-Tree-Digest: {c_digest}\n"
        f"Forge-Evidence-Digest: {hashlib.sha256(rel_raw).hexdigest()}\n"
        f"Forge-Projection-Tree: {fake_tree}\n"
    )
    fake_p = branch_ops._git(wt_a, "commit-tree", fake_tree, "-p", m0, "-p", bad_c, input_bytes=fake_msg.encode()).stdout.decode().strip()

    assert branch_ops.verify_delivery_projection(wt_a, fake_p, expected_base_ref=m0, expected_goal_id="A")["ok"] is False
    assert proto.verify_diff(wt_a, base_ref=m0, target_ref=fake_p) != []
    assert branch_ops.conditional_land_projection(wt_a, fake_p, target_branch="main", expected_base_sha=m0, remote="origin")["ok"] is False


def test_uh2wkj_p0_2_archive_only_blocks_deletion_overwrite_and_unverified_source(tmp_path: Path) -> None:
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    m2._seed_goal_in_worktree(wt_a, "A", product_file="src/a.py", product_content="A = 1\n")
    c_a = m2._accept_goal_in_worktree(wt_a, "A")
    proj_a = branch_ops.build_delivery_projection(wt_a, "A", base_ref="origin/main", source_ref=c_a)
    assert proj_a["ok"] is True
    assert branch_ops.conditional_land_projection(wt_a, proj_a["projection_sha"], target_branch="main", expected_base_sha=m0, remote="origin")["ok"] is True

    m2._git(repo, "fetch", "origin", "main")
    m2._git(repo, "merge", "--ff-only", "origin/main")
    m1 = m2._git(repo, "rev-parse", "HEAD").stdout.strip()

    # 1. Forged archive-only deleting .agents/archive/A MUST be blocked by verify_diff
    shutil.rmtree(repo / ".agents/archive/A")
    m2._git(repo, "add", "-A")
    m2._git(repo, "commit", "-m", "forge: fake delete archive\n\nForge-Archive-Only: v1\nForge-Goal-Id: A\n")
    del_sha = m2._git(repo, "rev-parse", "HEAD").stdout.strip()
    errs_del = proto.verify_diff(repo, base_ref=m1, target_ref=del_sha)
    assert any("ARCHIVE_ONLY_DELETED_EXISTING_ARCHIVE" in e for e in errs_del), errs_del

    # 2. Forged archive-only modifying existing archive file MUST be blocked
    m2._git(repo, "reset", "--hard", m1)
    (repo / ".agents/archive/A/HANDOFF.md").write_text("tampered\n", encoding="utf-8")
    m2._git(repo, "add", ".agents/archive/A/HANDOFF.md")
    m2._git(repo, "commit", "-m", "forge: fake modify archive\n\nForge-Archive-Only: v1\nForge-Goal-Id: A\n")
    mod_sha = m2._git(repo, "rev-parse", "HEAD").stdout.strip()
    errs_mod = proto.verify_diff(repo, base_ref=m1, target_ref=mod_sha)
    assert any("ARCHIVE_ONLY_MODIFIED_EXISTING_ARCHIVE" in e for e in errs_mod), errs_mod

    # 3. archive_goal_to_main refuses unverified source
    m2._git(repo, "reset", "--hard", m1)
    wt_u = tmp_path / "wt-U"
    assert branch_ops.start_goal_branch(repo, "U", base_branch="main", remote="origin", worktree_path=wt_u)["ok"] is True
    m2._seed_goal_in_worktree(wt_u, "U", product_file="src/u.py", product_content="U = 1\n")
    res_u = branch_ops.archive_goal_to_main(wt_u, "U", source_ref="HEAD", target_branch="main", remote="origin")
    assert res_u["ok"] is False


def test_uh2wkj_p0_3_empty_branch_and_cross_branch_remote_cas_claim_blocked(tmp_path: Path) -> None:
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)
    wt_a = tmp_path / "wt-A"
    wt_b = tmp_path / "wt-B"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    assert branch_ops.start_goal_branch(repo, "B", base_branch="main", remote="origin", worktree_path=wt_b)["ok"] is True

    # 1. Half-initialized branch (no registered Goal) MUST reject claim_work_unit
    early = coordination.claim_work_unit(wt_a, goal_id="A", task_id="T1", owner="early")
    assert early["ok"] is False and early["code"] == "GOAL_NOT_REGISTERED"

    # Seed A on wt_a and B on wt_b (push B to origin)
    m2._seed_goal_in_worktree(wt_a, "A", product_file="src/a.py", product_content="A = 1\n")
    m2._seed_goal_in_worktree(wt_b, "B", product_file="src/b.py", product_content="B = 1\n")
    m2._git(wt_b, "push", "origin", "dev/goal/B")
    b_tip_before = m2._git(wt_b, "rev-parse", "HEAD").stdout.strip()

    # 2. Cross-branch remote CAS claim from wt_A targeting dev/goal/B MUST be blocked!
    cross = coordination.claim_work_unit(
        wt_a,
        goal_id="B",
        task_id="T1",
        owner="from-A",
        remote="origin",
        branch="dev/goal/B",
    )
    assert cross["ok"] is False and cross["code"] == "CROSS_BRANCH_CLAIM_FORBIDDEN"
    # Confirm remote dev/goal/B was NOT modified
    b_remote_after = branch_ops._ls_remote_head(repo, "origin", "dev/goal/B")
    assert b_remote_after == b_tip_before


def test_uh2wkj_p0_4_and_p1_neutral_main_workflow_integration(tmp_path: Path) -> None:
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)

    # 1. project-decide on neutral main returns IDLE (NOT WRONG_BRANCH -> dev/auto-dev)
    pd = writeback_ops.compute_project_decision(repo)
    assert pd["project_action"] in {"IDLE", "STOP_GOAL_COMPLETED"} and pd.get("next", {}).get("decision") == "IDLE", pd

    # 2. forge-loop._integration_branch & hosting resolve concrete dev/goal/A in wt_a
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    fl = _load_forge_loop()
    assert fl._integration_branch(wt_a) == "dev/goal/A"
    assert hosting.detect_git_authority(wt_a)["integration_branch"] == "dev/goal/A"

    # 3. Verify default branch (`main` / `origin/main`) is neutral (V518 stays on dev/goal/V518, not polluting main)
    neutral_ref = None
    for candidate_ref in ("main", "origin/main"):
        res = branch_ops.check_default_branch_neutral(REPO_ROOT, candidate_ref)
        if res.get("code") == "OK":
            neutral_ref = candidate_ref
            assert res["ok"] is True, res
            break
    assert neutral_ref is not None, "Expected local `main` or `origin/main` ref to be neutral"
    if branch_ops._current_branch_name(REPO_ROOT) == "main":
        root_coord = json.loads((REPO_ROOT / ".agents/coordination.json").read_text(encoding="utf-8"))
        assert root_coord["active_goals"] == {}
        assert not (REPO_ROOT / ".agents/goals/V518").exists()
