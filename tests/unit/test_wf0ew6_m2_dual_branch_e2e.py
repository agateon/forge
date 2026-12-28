"""Real bare-remote + multi-worktree E2E & negative verification for Forge wf0ew6 Milestone M2."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

import proto  # noqa: E402
from forge_lib import branch_ops, coordination, fsm_ops  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
    assert p.returncode == 0, f"git {args} failed in {cwd}:\nSTDOUT: {p.stdout}\nSTDERR: {p.stderr}"
    return p


def _init_main_only_repo_with_bare_remote(tmp_path: Path) -> tuple[Path, Path, str]:
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")

    repo = tmp_path / "main-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Forge E2E")
    _git(repo, "config", "user.email", "forge-e2e@example.com")
    _git(repo, "remote", "add", "origin", str(bare))

    (repo / ".agents").mkdir(parents=True)
    cfg = {
        "schema_version": 1,
        "project_name": "DualBranchE2E",
        "default_branch": "main",
        "integration_branch": "dev/auto-dev",
        "integration_branch_patterns": ["dev/goal/*"],
    }
    (repo / ".agents/config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    neutral = branch_ops.build_neutral_coordination_payload(fencing_token=1, max_concurrency=2)
    (repo / ".agents/coordination.json").write_text(json.dumps(neutral, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src/shared.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "README.md").write_text("# Main Only Repo\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: initial main-only repo")
    _git(repo, "push", "-u", "origin", "main")
    m0 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    return bare, repo, m0


def _seed_goal_in_worktree(wt: Path, goal_id: str, *, product_file: str, product_content: str) -> str:
    res = coordination.register_goal(
        wt,
        goal_id=goal_id,
        status="ACTIVE",
        obligations_required=[f"{goal_id}-C1"],
    )
    assert res["ok"], res
    gdir = wt / ".agents/goals" / goal_id
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / "GOAL.md").write_text(f"# Goal {goal_id}\n\n- `{goal_id}-C1`: Deliver {product_file}\n", encoding="utf-8")
    (gdir / "TASKS.yaml").write_text(
        f"goal_id: {goal_id}\ntasks:\n  - id: T1\n    title: Build {product_file}\n    status: TODO\n    depends_on: []\n    verify_cmd: \"true\"\n",
        encoding="utf-8",
    )
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": goal_id, "obligations": [{"id": f"{goal_id}-C1", "required": True}]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (gdir / "PROGRESS.jsonl").write_text(
        json.dumps({"ts": "2026-12-28T00:00:00Z", "node": "wt", "epoch": 1, "task_id": "T000", "action": "bootstrap", "commit": "none", "verify_exit": 0, "summary": f"init {goal_id}"}) + "\n",
        encoding="utf-8",
    )
    (gdir / "HANDOFF.md").write_text(f"# Handoff {goal_id}\n", encoding="utf-8")
    pf = wt / product_file
    pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text(product_content, encoding="utf-8")
    _git(wt, "add", ".")
    _git(wt, "commit", "-m", f"feat({goal_id}): implement {product_file}")
    return _git(wt, "rev-parse", "HEAD").stdout.strip()


def _accept_goal_in_worktree(wt: Path, goal_id: str) -> str:
    # First mark goal ACCEPTED and commit, then stamp RELEASE.json with candidate_sha
    res = coordination.register_goal(
        wt,
        goal_id=goal_id,
        status="ACCEPTED",
        obligations_required=[f"{goal_id}-C1"],
        obligations_accepted=[f"{goal_id}-C1"],
    )
    assert res["ok"], res
    _git(wt, "add", ".agents/coordination.json")
    if subprocess.run(["git", "-C", str(wt), "diff", "--cached", "--quiet"]).returncode != 0:
        _git(wt, "commit", "-m", f"chore({goal_id}): mark ACCEPTED")
    pre_sha = _git(wt, "rev-parse", "HEAD").stdout.strip()

    rel_path = wt / ".agents/goals" / goal_id / "RELEASE.json"
    rel_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": goal_id,
                "candidate_sha": pre_sha,
                "verdict": "PASS",
                "obligations": {f"{goal_id}-C1": {"status": "PASS"}},
            },
            indent=2,
            sort_keys=True,
        ) + "\n",
        encoding="utf-8",
    )
    _git(wt, "add", str(rel_path.relative_to(wt)))
    _git(wt, "commit", "-m", f"chore({goal_id}): record verified RELEASE.json")
    return _git(wt, "rev-parse", "HEAD").stdout.strip()


def test_wf0ew6_m2_full_dual_branch_lifecycle_from_main_only_repo(tmp_path: Path) -> None:
    bare, repo, m0 = _init_main_only_repo_with_bare_remote(tmp_path)

    # Confirm no permanent dev/auto-dev branch exists
    branches = _git(repo, "branch", "-a").stdout
    assert "dev/auto-dev" not in branches

    wt_a = tmp_path / "wt-A"
    wt_b = tmp_path / "wt-B"

    # 1. Start A & B concurrently from main-only repo
    st_a = branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)
    assert st_a["ok"] is True and st_a["branch"] == "dev/goal/A" and st_a["created"] is True
    # Idempotent recovery on duplicate start
    st_a_dup = branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)
    assert st_a_dup["ok"] is True and st_a_dup["recovered"] is True and st_a_dup["head_sha"] == st_a["head_sha"]

    st_b = branch_ops.start_goal_branch(repo, "B", base_branch="main", remote="origin", worktree_path=wt_b)
    assert st_b["ok"] is True and st_b["branch"] == "dev/goal/B" and st_b["created"] is True

    # Branch pattern validation in both worktrees (no git config --local dependency)
    assert fsm_ops.check_integration_branch(wt_a) == (True, "dev/goal/A", "dev/goal/A")
    assert fsm_ops.check_integration_branch(wt_b) == (True, "dev/goal/B", "dev/goal/B")

    # 2. Seed A and B concurrently in their isolated worktrees
    _seed_goal_in_worktree(wt_a, "A", product_file="src/feature_a.py", product_content="A = 'ok'\n")
    _seed_goal_in_worktree(wt_b, "B", product_file="src/feature_b.py", product_content="B = 'ok'\n")

    # Single-branch invariant & cross-branch isolation
    reg_x = coordination.register_goal(wt_a, goal_id="X", status="ACTIVE")
    assert reg_x["ok"] is False and reg_x["code"] in {"BRANCH_GOAL_MISMATCH", "CURRENT_GOAL_SLOT_OCCUPIED"}
    cross_claim = coordination.claim_work_unit(wt_a, goal_id="B", task_id="T1", owner="attacker")
    assert cross_claim["ok"] is False and cross_claim["code"] in {"NON_CURRENT_GOAL", "CROSS_BRANCH_CLAIM_FORBIDDEN"}

    # Pause/resume & lease fencing on B
    cl_b = coordination.claim_work_unit(wt_b, goal_id="B", task_id="T1", owner="worker-b")
    assert cl_b["ok"] is True
    p_res = coordination.pause_goal(wt_b, goal_id="B", reason="waiting on A")
    assert p_res["ok"] is True and len(p_res["revoked_leases"]) >= 1
    _git(wt_b, "add", ".agents/coordination.json")
    _git(wt_b, "commit", "-m", "chore(B): pause goal B")
    _git(wt_b, "push", "origin", "dev/goal/B")
    # Claim while PAUSED rejected; cleanup while PAUSED refused
    assert coordination.claim_work_unit(wt_b, goal_id="B", task_id="T1", owner="worker-b")["code"] == "GOAL_PAUSED"
    clean_paused = branch_ops.cleanup_goal_branch(repo, "B", base_branch="main", remote="origin", worktree_path=wt_b)
    assert clean_paused["ok"] is False and clean_paused["code"] == "GOAL_PAUSED"
    # Resume B cleanly
    assert coordination.resume_goal(wt_b, goal_id="B")["ok"] is True
    _git(wt_b, "add", ".agents/coordination.json")
    _git(wt_b, "commit", "-m", "chore(B): resume goal B")

    # 3. Goal A accepts, builds trusted projection P_A, passes verify-delivery-projection & verify-diff, and lands M0 -> M1
    c_a = _accept_goal_in_worktree(wt_a, "A")
    _git(wt_a, "push", "origin", "dev/goal/A")

    proj_a = branch_ops.build_delivery_projection(wt_a, "A", base_ref="origin/main", source_ref=c_a, source_branch="dev/goal/A")
    assert proj_a["ok"] is True, proj_a
    p_a = proj_a["projection_sha"]

    ver_a = branch_ops.verify_delivery_projection(wt_a, p_a, expected_base_ref=m0, expected_goal_id="A")
    assert ver_a["ok"] is True, ver_a
    assert proto.verify_diff(wt_a, base_ref=m0, target_ref=p_a) == []

    land_a = branch_ops.conditional_land_projection(wt_a, p_a, target_branch="main", expected_base_sha=m0, remote="origin")
    assert land_a["ok"] is True, land_a
    m1 = land_a["new_main_sha"]

    # Verify M1 on main: has feature_a.py, archive/A, neutral coordination, zero live goals
    assert branch_ops._read_blob_at_ref(repo, m1, "src/feature_a.py") == b"A = 'ok'\n"
    assert branch_ops._read_blob_at_ref(repo, m1, ".agents/archive/A/RELEASE.json") is not None
    assert branch_ops._list_tree_entries(repo, m1, ".agents/goals") == {}
    m1_coord = branch_ops._read_json_at_ref(repo, m1, ".agents/coordination.json")
    assert m1_coord is not None and m1_coord["active_goals"] == {} and m1_coord["leases"] == {}

    # Archive-only follow-up for A is idempotent no-op
    arch_a = branch_ops.archive_goal_to_main(wt_a, "A", source_ref=c_a, target_branch="main", remote="origin")
    assert arch_a["ok"] is True and arch_a["idempotent_noop"] is True

    # 4. Goal B accepts on M0, cannot project onto M1 without syncing first
    c_b0 = _accept_goal_in_worktree(wt_b, "B")
    proj_b_stale = branch_ops.build_delivery_projection(wt_b, "B", base_ref="origin/main", source_ref=c_b0)
    assert proj_b_stale["ok"] is False and proj_b_stale["code"] == "BASE_NOT_ANCESTOR_OF_CANDIDATE"

    # B syncs with M1 -> product changed -> stale RELEASE.json automatically invalidated
    sync_b1 = branch_ops.sync_goal_branch_with_main(wt_b, "B", main_ref="origin/main", remote="origin")
    assert sync_b1["ok"] is True and sync_b1["product_changed"] is True
    assert sync_b1["revalidation_required"] is True and sync_b1["invalidated_release"] is True

    # Attempting to project before revalidation is blocked!
    proj_b_unreval = branch_ops.build_delivery_projection(wt_b, "B", base_ref="origin/main", source_ref="HEAD")
    assert proj_b_unreval["ok"] is False and proj_b_unreval["code"] == "CANDIDATE_NOT_PASSED"

    # B revalidates and builds P_B1 on M1
    c_b1 = _accept_goal_in_worktree(wt_b, "B")
    proj_b1 = branch_ops.build_delivery_projection(wt_b, "B", base_ref="origin/main", source_ref=c_b1, source_branch="dev/goal/B")
    assert proj_b1["ok"] is True, proj_b1
    p_b1 = proj_b1["projection_sha"]

    # 5. Concurrent external advance on main (M1 -> M2) must reject stale P_B1 via CAS!
    _git(repo, "fetch", "origin", "main")
    _git(repo, "merge", "--ff-only", "origin/main")
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs/external_note.md").write_text("External main update\n", encoding="utf-8")
    _git(repo, "add", "docs/external_note.md")
    _git(repo, "commit", "-m", "docs: external main advance M2")
    _git(repo, "push", "origin", "main")
    m2 = _git(repo, "rev-parse", "HEAD").stdout.strip()

    stale_land = branch_ops.conditional_land_projection(wt_b, p_b1, target_branch="main", expected_base_sha=m1, remote="origin")
    assert stale_land["ok"] is False and stale_land["code"] == "STALE_MAIN_BASE"

    # B re-syncs with M2, revalidates, builds P_B2, and lands cleanly (M2 -> M3)
    sync_b2 = branch_ops.sync_goal_branch_with_main(wt_b, "B", main_ref="origin/main", remote="origin")
    assert sync_b2["ok"] is True and sync_b2["product_changed"] is True
    c_b2 = _accept_goal_in_worktree(wt_b, "B")
    _git(wt_b, "push", "origin", "dev/goal/B")

    proj_b2 = branch_ops.build_delivery_projection(wt_b, "B", base_ref="origin/main", source_ref=c_b2, source_branch="dev/goal/B")
    assert proj_b2["ok"] is True, proj_b2
    land_b2 = branch_ops.conditional_land_projection(wt_b, proj_b2["projection_sha"], target_branch="main", expected_base_sha=m2, remote="origin")
    assert land_b2["ok"] is True, land_b2
    m3 = land_b2["new_main_sha"]

    # Verify M3 has A + B + external_note + BOTH archives A & B + neutral main state
    assert branch_ops._read_blob_at_ref(repo, m3, "src/feature_a.py") == b"A = 'ok'\n"
    assert branch_ops._read_blob_at_ref(repo, m3, "src/feature_b.py") == b"B = 'ok'\n"
    assert branch_ops._read_blob_at_ref(repo, m3, "docs/external_note.md") == b"External main update\n"
    assert branch_ops._read_blob_at_ref(repo, m3, ".agents/archive/A/RELEASE.json") is not None
    assert branch_ops._read_blob_at_ref(repo, m3, ".agents/archive/B/RELEASE.json") is not None
    assert branch_ops._list_tree_entries(repo, m3, ".agents/goals") == {}

    # 6. Guarded cleanup negative checks (dirty worktree & remote ref drift) then clean teardown back to idle main
    (wt_a / "dirty.tmp").write_text("uncommitted\n", encoding="utf-8")
    assert branch_ops.cleanup_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["code"] == "WORKTREE_DIRTY"
    (wt_a / "dirty.tmp").unlink()

    assert branch_ops.cleanup_goal_branch(repo, "A", base_branch="main", remote="origin", expected_remote_sha="0" * 40, worktree_path=wt_a)["code"] == "REMOTE_REF_DRIFTED"

    cl_a = branch_ops.cleanup_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)
    assert cl_a["ok"] is True and cl_a["deleted_local"] is True and cl_a["deleted_remote"] is True and cl_a["worktree_removed"] is True
    cl_b = branch_ops.cleanup_goal_branch(repo, "B", base_branch="main", remote="origin", worktree_path=wt_b)
    assert cl_b["ok"] is True and cl_b["deleted_local"] is True and cl_b["deleted_remote"] is True and cl_b["worktree_removed"] is True

    # Verify remote is back to pure idle `main` only
    remote_heads = _git(repo, "ls-remote", "--heads", "origin").stdout.strip().splitlines()
    assert len(remote_heads) == 1 and remote_heads[0].endswith("refs/heads/main")

    # 7. Start Goal C from latest idle main (M3)
    wt_c = tmp_path / "wt-C"
    st_c = branch_ops.start_goal_branch(repo, "C", base_branch="main", remote="origin", worktree_path=wt_c)
    assert st_c["ok"] is True and st_c["base_sha"] == m3
    assert (wt_c / "src/feature_a.py").is_file() and (wt_c / "src/feature_b.py").is_file()


def test_wf0ew6_m2_sync_real_conflict_and_archive_only_equivalence(tmp_path: Path) -> None:
    bare, repo, m0 = _init_main_only_repo_with_bare_remote(tmp_path)
    wt_b = tmp_path / "wt-B"
    assert branch_ops.start_goal_branch(repo, "B", base_branch="main", remote="origin", worktree_path=wt_b)["ok"] is True
    _seed_goal_in_worktree(wt_b, "B", product_file="src/shared.py", product_content="VALUE = 200  # branch B\n")
    _accept_goal_in_worktree(wt_b, "B")

    # 1. Archive-only commit on main must NOT invalidate B's product digest
    (repo / ".agents/archive/OLD").mkdir(parents=True, exist_ok=True)
    (repo / ".agents/archive/OLD/RELEASE.json").write_text('{"verdict": "PASS"}\n', encoding="utf-8")
    _git(repo, "add", ".agents/archive/OLD/RELEASE.json")
    _git(repo, "commit", "-m", "forge: archive OLD\n\nForge-Archive-Only: v1\n")
    _git(repo, "push", "origin", "main")

    sync_arch = branch_ops.sync_goal_branch_with_main(wt_b, "B", main_ref="origin/main", remote="origin")
    assert sync_arch["ok"] is True
    assert sync_arch["product_changed"] is False
    assert sync_arch["revalidation_required"] is False
    assert sync_arch["invalidated_release"] is False

    # 2. Real product conflict on src/shared.py must fail closed with SYNC_CONFLICT
    (repo / "src/shared.py").write_text("VALUE = 999  # main conflict\n", encoding="utf-8")
    _git(repo, "add", "src/shared.py")
    _git(repo, "commit", "-m", "feat: conflicting change on main")
    _git(repo, "push", "origin", "main")

    sync_conf = branch_ops.sync_goal_branch_with_main(wt_b, "B", main_ref="origin/main", remote="origin")
    assert sync_conf["ok"] is False and sync_conf["code"] == "SYNC_CONFLICT"
    assert "src/shared.py" in sync_conf["conflicted_files"]
    # Cleanly aborted (no leftover MERGE_HEAD)
    assert _git(wt_b, "status", "--porcelain").stdout.strip() == ""


def test_wf0ew6_m2_projection_tampering_and_piggyback_rejection(tmp_path: Path) -> None:
    bare, repo, m0 = _init_main_only_repo_with_bare_remote(tmp_path)
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    _seed_goal_in_worktree(wt_a, "A", product_file="src/feature_a.py", product_content="A = 1\n")
    c_a = _accept_goal_in_worktree(wt_a, "A")

    # Tamper: build valid projection P_A, then craft a fake projection commit with a modified product blob
    proj_a = branch_ops.build_delivery_projection(wt_a, "A", base_ref="origin/main", source_ref=c_a)
    assert proj_a["ok"] is True
    p_a = proj_a["projection_sha"]

    # Inject a tampered product file into P_A's tree while keeping P_A's commit message & parents [m0, c_a]
    bad_blob = branch_ops._hash_object_blob(wt_a, b"A = 999  # TAMPERED\n")
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        env = {"GIT_INDEX_FILE": str(Path(td) / "idx")}
        branch_ops._git(wt_a, "read-tree", p_a, env=env)
        branch_ops._git(wt_a, "update-index", "--index-info", env=env, input_bytes=f"100644 {bad_blob}\tsrc/feature_a.py\n".encode())
        bad_tree = branch_ops._git(wt_a, "write-tree", env=env).stdout.decode().strip()
    orig_msg = _git(wt_a, "show", "-s", "--format=%B", p_a).stdout
    bad_p = branch_ops._git(wt_a, "commit-tree", bad_tree, "-p", m0, "-p", c_a, input_bytes=orig_msg.encode()).stdout.decode().strip()

    ver_bad = branch_ops.verify_delivery_projection(wt_a, bad_p, expected_base_ref=m0, expected_goal_id="A")
    assert ver_bad["ok"] is False
    assert any("PROJECTION_PRODUCT_TREE_MISMATCH" in e for e in ver_bad["errors"])
    assert proto.verify_diff(wt_a, base_ref=m0, target_ref=bad_p) != []
