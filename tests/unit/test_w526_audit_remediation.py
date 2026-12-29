"""Unit tests for Forge Goal W526 independent audit remediation (avkqm2).

# contract: W526-C1
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import branch_ops  # noqa: E402


def _git(repo: Path, *args: str, input_text: str | None = None) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input_text,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo_with_projection(tmp_path: Path, goal_id: str = "G1") -> dict[str, object]:
    """Create a real Git repo with neutral main `M`, goal branch candidate `C`, and projection `P`."""
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")

    # Neutral base commit M on main
    neutral_coord = branch_ops.build_neutral_coordination_payload(fencing_token=1, max_concurrency=1)
    coord_path = repo / ".agents" / "coordination.json"
    coord_path.parent.mkdir(parents=True)
    coord_path.write_text(json.dumps(neutral_coord, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init neutral main")
    main_sha = _git(repo, "rev-parse", "HEAD")

    # Create Goal branch dev/goal/<goal_id> with candidate C
    branch = f"dev/goal/{goal_id}"
    _git(repo, "checkout", "-b", branch)
    (repo / "src" / "app.txt").write_text("v2\n", encoding="utf-8")
    goal_dir = repo / ".agents" / "goals" / goal_id
    goal_dir.mkdir(parents=True)
    release_obj = {
        "schema_version": 1,
        "goal_id": goal_id,
        "verdict": "PASS",
    }
    (goal_dir / "RELEASE.json").write_text(json.dumps(release_obj, indent=2) + "\n", encoding="utf-8")
    branch_coord = branch_ops.build_neutral_coordination_payload(fencing_token=2, max_concurrency=1)
    branch_coord["active_goals"][goal_id] = {"status": "ACCEPTED"}
    coord_path.write_text(json.dumps(branch_coord, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", f"forge(implement): {goal_id} candidate")
    candidate_sha = _git(repo, "rev-parse", "HEAD")

    # Build a true Forge-Delivery-Projection: v1 commit P with parents [M, C]
    _git(repo, "checkout", "main")
    proj_branch = f"forge/deliver/{goal_id}"
    _git(repo, "checkout", "-b", proj_branch, main_sha)
    (repo / "src" / "app.txt").write_text("v2\n", encoding="utf-8")
    arch_dir = repo / ".agents" / "archive" / goal_id
    arch_dir.mkdir(parents=True)
    (arch_dir / "RELEASE.json").write_text(json.dumps(release_obj, indent=2) + "\n", encoding="utf-8")
    coord_path.write_text(json.dumps(neutral_coord, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _git(repo, "add", ".")
    proj_tree = _git(repo, "write-tree")
    proj_msg = (
        f"forge: deliver goal {goal_id} via trusted projection\n\n"
        f"Forge-Delivery-Projection: v1\n"
        f"Forge-Goal-Id: {goal_id}\n"
        f"Forge-Source-Branch: {branch}\n"
        f"Forge-Base-Sha: {main_sha}\n"
        f"Forge-Candidate-Sha: {candidate_sha}\n"
        f"Forge-Projection-Tree: {proj_tree}\n"
    )
    proj_sha = _git(repo, "commit-tree", proj_tree, "-p", main_sha, "-p", candidate_sha, input_text=proj_msg)
    _git(repo, "reset", "--hard", proj_sha)

    # Return main to clean M
    _git(repo, "checkout", "main")
    return {
        "repo": repo,
        "goal_id": goal_id,
        "branch": branch,
        "proj_branch": proj_branch,
        "main_sha": main_sha,
        "candidate_sha": candidate_sha,
        "proj_sha": proj_sha,
        "proj_tree": proj_tree,
    }


def _run_proto_cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proto_py = RUNTIME_SCRIPTS / "proto.py"
    return subprocess.run(
        [sys.executable, str(proto_py), "--repo-root", str(repo), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


# contract: W526-C1
def test_verify_landed_delivery_accepts_no_ff_merge_and_allows_cleanup(tmp_path: Path) -> None:
    fx = _init_repo_with_projection(tmp_path, "W526G1")
    repo = fx["repo"]
    assert isinstance(repo, Path)

    # Real merge commit (--no-ff) preserving both projection and candidate ancestry.
    _git(repo, "merge", "--no-ff", "--no-edit", str(fx["proj_sha"]))

    res = branch_ops.verify_landed_delivery(
        repo,
        goal_id=str(fx["goal_id"]),
        base_ref="main",
        projection_ref=str(fx["proj_sha"]),
    )
    assert res["ok"] is True
    assert res["code"] == "LANDED_VERIFIED"
    assert res["projection_sha"] == fx["proj_sha"]
    assert res["candidate_sha"] == fx["candidate_sha"]
    assert res["tree_sha"] == fx["proj_tree"]

    cleanup = branch_ops.cleanup_goal_branch(
        repo,
        str(fx["goal_id"]),
        base_branch="main",
        remote="",
    )
    assert cleanup["ok"] is True
    assert cleanup["deleted_local"] is True


# contract: W526-C1
def test_verify_landed_delivery_rejects_squash_merge_even_with_identical_tree(tmp_path: Path) -> None:
    fx = _init_repo_with_projection(tmp_path, "W526G2")
    repo = fx["repo"]
    assert isinstance(repo, Path)

    # Simulate GitHub squash merge: single-parent commit on main with byte-for-byte identical tree to P.
    squash_sha = _git(
        repo,
        "commit-tree",
        str(fx["proj_tree"]),
        "-p",
        str(fx["main_sha"]),
        input_text="forge: deliver goal W526G2 (#999)\n",
    )
    _git(repo, "update-ref", "refs/heads/main", squash_sha)
    _git(repo, "reset", "--hard", squash_sha)

    # Confirm the tree is byte-for-byte identical to the projection.
    assert _git(repo, "rev-parse", "main^{tree}") == fx["proj_tree"]

    res = branch_ops.verify_landed_delivery(
        repo,
        goal_id=str(fx["goal_id"]),
        base_ref="main",
        projection_ref=str(fx["proj_sha"]),
    )
    assert res["ok"] is False
    assert res["code"] == "PROJECTION_NOT_ANCESTOR"
    assert "squash" in res["message"].lower()

    # Even without projection_ref, explicit candidate_ref must fail.
    res_cand = branch_ops.verify_landed_delivery(
        repo,
        goal_id=str(fx["goal_id"]),
        base_ref="main",
        candidate_ref=str(fx["candidate_sha"]),
    )
    assert res_cand["ok"] is False
    assert res_cand["code"] == "CANDIDATE_NOT_ANCESTOR"

    cleanup = branch_ops.cleanup_goal_branch(
        repo,
        str(fx["goal_id"]),
        base_branch="main",
        remote="",
    )
    assert cleanup["ok"] is False
    assert cleanup["code"] == "GOAL_UNDELIVERED"


# contract: W526-C1
def test_verify_landed_delivery_rejects_rebase_merge(tmp_path: Path) -> None:
    fx = _init_repo_with_projection(tmp_path, "W526G3")
    repo = fx["repo"]
    assert isinstance(repo, Path)

    # Simulate rebase merge: re-parented single-parent commit on main with the same tree & trailers but new SHA.
    rebased_msg = (
        f"forge: deliver goal {fx['goal_id']} via trusted projection\n\n"
        f"Forge-Delivery-Projection: v1\n"
        f"Forge-Goal-Id: {fx['goal_id']}\n"
        f"Forge-Base-Sha: {fx['main_sha']}\n"
        f"Forge-Candidate-Sha: {fx['candidate_sha']}\n"
    )
    rebased_sha = _git(
        repo,
        "commit-tree",
        str(fx["proj_tree"]),
        "-p",
        str(fx["main_sha"]),
        input_text=rebased_msg,
    )
    _git(repo, "update-ref", "refs/heads/main", rebased_sha)
    _git(repo, "reset", "--hard", rebased_sha)

    assert rebased_sha != fx["proj_sha"]
    res = branch_ops.verify_landed_delivery(
        repo,
        goal_id=str(fx["goal_id"]),
        base_ref="main",
        projection_ref=str(fx["proj_sha"]),
    )
    assert res["ok"] is False
    assert res["code"] in {"PROJECTION_NOT_ANCESTOR", "CANDIDATE_NOT_ANCESTOR"}


# contract: W526-C1
def test_proto_cli_verify_landed_delivery_json_exit_codes(tmp_path: Path) -> None:
    # Case A: real --no-ff merge -> exit 0
    fx_ok = _init_repo_with_projection(tmp_path / "ok_case", "W526OK")
    repo_ok = fx_ok["repo"]
    assert isinstance(repo_ok, Path)
    _git(repo_ok, "merge", "--no-ff", "--no-edit", str(fx_ok["proj_sha"]))

    proc_ok = _run_proto_cli(
        repo_ok,
        "verify-landed-delivery",
        "--goal",
        str(fx_ok["goal_id"]),
        "--base-ref",
        "main",
        "--projection-ref",
        str(fx_ok["proj_sha"]),
        "--json",
    )
    assert proc_ok.returncode == 0, proc_ok.stderr + proc_ok.stdout
    payload_ok = json.loads(proc_ok.stdout)
    assert payload_ok["ok"] is True
    assert payload_ok["code"] == "LANDED_VERIFIED"

    # Case B: squash merge -> exit 1
    fx_bad = _init_repo_with_projection(tmp_path / "bad_case", "W526BAD")
    repo_bad = fx_bad["repo"]
    assert isinstance(repo_bad, Path)
    squash_sha = _git(
        repo_bad,
        "commit-tree",
        str(fx_bad["proj_tree"]),
        "-p",
        str(fx_bad["main_sha"]),
        input_text="squash merge\n",
    )
    _git(repo_bad, "update-ref", "refs/heads/main", squash_sha)
    _git(repo_bad, "reset", "--hard", squash_sha)

    proc_bad = _run_proto_cli(
        repo_bad,
        "verify-landed-delivery",
        "--goal",
        str(fx_bad["goal_id"]),
        "--base-ref",
        "main",
        "--projection-ref",
        str(fx_bad["proj_sha"]),
        "--json",
    )
    assert proc_bad.returncode == 1
    payload_bad = json.loads(proc_bad.stdout)
    assert payload_bad["ok"] is False
    assert payload_bad["code"] == "PROJECTION_NOT_ANCESTOR"
