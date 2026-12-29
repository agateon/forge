"""Unit tests for Forge Goal W527: correctness hardening, tech-stack neutrality, and CI efficiency.

# contract: W527-C1
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

import proto  # noqa: E402
from forge_lib import branch_ops, coordination  # noqa: E402


def _git(repo: Path, *args: str, input_text: str | None = None) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input_text,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo_with_valid_projection(
    tmp_path: Path,
    goal_id: str,
    *,
    with_remote: bool = False,
) -> dict[str, object]:
    """Create a real Git repo with neutral main `M`, accepted candidate `C`, and verified projection `P`."""
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")

    bare: Path | None = None
    if with_remote:
        bare = tmp_path / "origin.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True, text=True)
        _git(repo, "remote", "add", "origin", str(bare))

    neutral_coord = branch_ops.build_neutral_coordination_payload(fencing_token=1, max_concurrency=1)
    coord_path = repo / ".agents" / "coordination.json"
    coord_path.parent.mkdir(parents=True)
    coord_path.write_text(json.dumps(neutral_coord, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init neutral main")
    main_sha = _git(repo, "rev-parse", "HEAD")
    if with_remote:
        _git(repo, "push", "-u", "origin", "main")

    branch = f"dev/goal/{goal_id}"
    cid = f"{goal_id}-C1"
    _git(repo, "checkout", "-b", branch)
    reg = coordination.register_goal(repo, goal_id=goal_id, status="ACTIVE", obligations_required=[cid])
    assert reg["ok"], reg

    gdir = repo / ".agents" / "goals" / goal_id
    gdir.mkdir(parents=True, exist_ok=True)
    (repo / "check_app.py").write_text("assert open('src/app.txt').read().strip() == 'v2'\n", encoding="utf-8")
    verify_cmd = "python3 check_app.py"
    (gdir / "GOAL.md").write_text(
        f"# Goal {goal_id}\n\n## Acceptance Clauses\n\n- **{cid}**: Update src/app.txt to v2.\n",
        encoding="utf-8",
    )
    (gdir / "TASKS.yaml").write_text(
        f"goal_id: {goal_id}\n"
        f"tasks:\n"
        f"  - id: T1\n"
        f"    title: Update app\n"
        f"    status: TODO\n"
        f"    clauses: [{cid}]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n"
        f"  - id: T998\n"
        f"    title: Audit\n"
        f"    status: TODO\n"
        f"    depends_on: [T1]\n"
        f"    clauses: [{cid}]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n"
        f"  - id: T999\n"
        f"    title: Release gate\n"
        f"    status: TODO\n"
        f"    depends_on: [T998]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": goal_id,
                "obligations": {
                    cid: {
                        "criterion": "Update src/app.txt to v2",
                        "applicability": "REQUIRED",
                        "environment": "TARGET",
                        "independent": True,
                    }
                },
            },
            indent=2,
            sort_keys=True,
        ) + "\n",
        encoding="utf-8",
    )
    (gdir / "PROGRESS.jsonl").write_text(
        json.dumps(
            {
                "ts": "2026-12-28T00:00:00Z",
                "node": "test",
                "epoch": 1,
                "task_id": "T000",
                "action": "bootstrap",
                "commit": "none",
                "verify_exit": 0,
                "summary": f"init {goal_id}",
            }
        ) + "\n",
        encoding="utf-8",
    )
    (gdir / "HANDOFF.md").write_text(f"# Handoff {goal_id}\n", encoding="utf-8")
    (repo / "src" / "app.txt").write_text("v2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", f"feat({goal_id}): implement v2")

    def _mark_done(tid: str) -> None:
        tasks_p = gdir / "TASKS.yaml"
        lines = tasks_p.read_text(encoding="utf-8").splitlines()
        out: list[str] = []
        in_target = False
        for ln in lines:
            if ln.strip().startswith("- id:"):
                in_target = ln.split(":", 1)[1].strip() == tid
            if in_target and ln.strip().startswith("status:"):
                out.append(f"{ln[:len(ln) - len(ln.lstrip())]}status: DONE")
                in_target = False
            else:
                out.append(ln)
        tasks_p.write_text("\n".join(out) + "\n", encoding="utf-8")

    assert proto.cmd_run_verify(repo, task_id="T1") == 0
    _mark_done("T1")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", f"chore({goal_id}): T1 DONE")

    assert proto.cmd_run_verify(repo, task_id="T998") == 0
    t998_path = gdir / "evidence" / "verify-T998.json"
    t998_rel = str(t998_path.relative_to(repo)).replace("\\", "/")
    t998_sha256 = hashlib.sha256(t998_path.read_bytes()).hexdigest()
    _mark_done("T998")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", f"chore({goal_id}): T998 DONE")
    pre_release_sha = _git(repo, "rev-parse", "HEAD")

    _mark_done("T999")
    assert proto.cmd_run_verify(repo, task_id="T999") == 0
    reg_acc = coordination.register_goal(
        repo,
        goal_id=goal_id,
        status="ACCEPTED",
        obligations_required=[cid],
        obligations_accepted=[cid],
    )
    assert reg_acc["ok"], reg_acc
    (gdir / "RELEASE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": goal_id,
                "candidate": pre_release_sha,
                "verdict": "PASS",
                "results": {
                    cid: {
                        "execution": "OBSERVED",
                        "verdict": "PASS",
                        "environment": "TARGET",
                        "entrypoint": verify_cmd,
                        "observation": "Verified v2",
                        "producer": "worker-impl",
                        "verifier": "independent-qa",
                        "artifact": t998_rel,
                        "sha256": t998_sha256,
                    }
                },
            },
            indent=2,
            sort_keys=True,
        ) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", f"chore({goal_id}): T999 DONE and ACCEPTED")
    candidate_sha = _git(repo, "rev-parse", "HEAD")
    if with_remote:
        _git(repo, "push", "-u", "origin", branch)

    proj_branch = f"forge/deliver/{goal_id}"
    proj = branch_ops.build_delivery_projection(
        repo,
        goal_id,
        base_ref="main",
        source_ref=candidate_sha,
        source_branch=branch,
        projection_branch=proj_branch,
    )
    assert proj["ok"] is True, proj
    proj_sha = str(proj["projection_sha"])
    proj_tree = _git(repo, "rev-parse", f"{proj_sha}^{{tree}}")
    if with_remote:
        _git(repo, "push", "-u", "origin", proj_branch)

    _git(repo, "checkout", "main")
    return {
        "repo": repo,
        "bare": bare,
        "goal_id": goal_id,
        "branch": branch,
        "proj_branch": proj_branch,
        "main_sha": main_sha,
        "candidate_sha": candidate_sha,
        "proj_sha": proj_sha,
        "proj_tree": proj_tree,
    }


# contract: W527-C1
def test_w527_c1_verify_landed_delivery_fails_closed_on_missing_ref_and_squash(tmp_path: Path) -> None:
    fx = _init_repo_with_valid_projection(tmp_path, "W527S1")
    repo = fx["repo"]
    assert isinstance(repo, Path)

    # Simulate squash merge commit (237a600-style) with identical tree to P.
    squash_sha = _git(
        repo,
        "commit-tree",
        str(fx["proj_tree"]),
        "-p",
        str(fx["main_sha"]),
        input_text="forge: squash deliver W527S1\n",
    )
    _git(repo, "update-ref", "refs/heads/main", squash_sha)
    _git(repo, "reset", "--hard", squash_sha)

    # Case A: projection branch deleted, projection_ref omitted -> MUST fail closed (MISSING_PROJECTION_REF).
    _git(repo, "branch", "-D", str(fx["proj_branch"]))
    res_missing = branch_ops.verify_landed_delivery(
        repo,
        goal_id=str(fx["goal_id"]),
        base_ref="main",
    )
    assert res_missing["ok"] is False
    assert res_missing["code"] == "MISSING_PROJECTION_REF"

    # Case B: explicit projection_ref against squash commit -> MUST fail closed (PROJECTION_NOT_ANCESTOR).
    res_squash = branch_ops.verify_landed_delivery(
        repo,
        goal_id=str(fx["goal_id"]),
        base_ref="main",
        projection_ref=str(fx["proj_sha"]),
    )
    assert res_squash["ok"] is False
    assert res_squash["code"] == "PROJECTION_NOT_ANCESTOR"


# contract: W527-C1
def test_w527_c1_verify_landed_delivery_rejects_mismatched_candidate_ref(tmp_path: Path) -> None:
    fx = _init_repo_with_valid_projection(tmp_path, "W527C1")
    repo = fx["repo"]
    assert isinstance(repo, Path)

    _git(repo, "merge", "--no-ff", "--no-edit", str(fx["proj_sha"]))

    # Passing main_sha (a valid commit, different from projection's candidate_sha) MUST fail with CANDIDATE_MISMATCH.
    res = branch_ops.verify_landed_delivery(
        repo,
        goal_id=str(fx["goal_id"]),
        base_ref="main",
        projection_ref=str(fx["proj_sha"]),
        candidate_ref=str(fx["main_sha"]),
    )
    assert res["ok"] is False
    assert res["code"] == "CANDIDATE_MISMATCH"


# contract: W527-C1
def test_w527_c1_cleanup_goal_branch_blocks_alternate_merge_without_projection(tmp_path: Path) -> None:
    fx = _init_repo_with_valid_projection(tmp_path, "W527A1", with_remote=True)
    repo = fx["repo"]
    assert isinstance(repo, Path)

    # Alternate merge commit: parents [main, candidate] with identical tree to P, NO projection ancestor!
    alt_merge_sha = _git(
        repo,
        "commit-tree",
        str(fx["proj_tree"]),
        "-p",
        str(fx["main_sha"]),
        "-p",
        str(fx["candidate_sha"]),
        input_text="forge: alternate merge bypassing projection\n",
    )
    _git(repo, "update-ref", "refs/heads/main", alt_merge_sha)
    _git(repo, "reset", "--hard", alt_merge_sha)
    _git(repo, "push", "origin", "main")

    cleanup = branch_ops.cleanup_goal_branch(
        repo,
        str(fx["goal_id"]),
        base_branch="main",
        remote="origin",
        projection_ref=str(fx["proj_sha"]),
    )
    assert cleanup["ok"] is False
    assert cleanup["code"] == "PROJECTION_NOT_ANCESTOR"

    # Both local and remote goal branches MUST remain completely intact!
    local_branches = _git(repo, "branch", "--list", str(fx["branch"]))
    assert str(fx["branch"]) in local_branches
    remote_head = _git(repo, "ls-remote", "--heads", "origin", str(fx["branch"]))
    assert str(fx["branch"]) in remote_head


# contract: W527-C1
def test_w527_c1_cleanup_goal_branch_allows_valid_projection_merge(tmp_path: Path) -> None:
    fx = _init_repo_with_valid_projection(tmp_path, "W527L1", with_remote=True)
    repo = fx["repo"]
    assert isinstance(repo, Path)

    _git(repo, "merge", "--no-ff", "--no-edit", str(fx["proj_sha"]))
    _git(repo, "push", "origin", "main")

    landed = branch_ops.verify_landed_delivery(
        repo,
        goal_id=str(fx["goal_id"]),
        base_ref="origin/main",
        projection_ref=str(fx["proj_sha"]),
    )
    assert landed["ok"] is True
    assert landed["code"] == "LANDED_VERIFIED"

    cleanup = branch_ops.cleanup_goal_branch(
        repo,
        str(fx["goal_id"]),
        base_branch="main",
        remote="origin",
        projection_ref=str(fx["proj_sha"]),
    )
    assert cleanup["ok"] is True
    assert cleanup["deleted_local"] is True
    assert cleanup["deleted_remote"] is True
