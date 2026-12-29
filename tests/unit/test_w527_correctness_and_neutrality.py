"""Unit tests for Forge Goal W527: correctness hardening, tech-stack neutrality, and CI efficiency.

# contract: W527-C1
"""

from __future__ import annotations

import hashlib
import json
import os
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


def _write_receipt_for_test(
    ev_dir: Path,
    *,
    goal_id: str,
    tid: str,
    cmd: str,
    head_sha: str,
    digest: str,
) -> None:
    out_sha = hashlib.sha256(b"ok\n").hexdigest()
    rec = {
        "schema_version": 1,
        "goal_id": goal_id,
        "task_id": tid,
        "verify_cmd": cmd,
        "exit_code": 0,
        "execution_source": "proto.run-verify",
        "head_sha": head_sha,
        "product_tree_digest": digest,
        "output_sha256": out_sha,
        "output_truncated": False,
        "fencing_token": 1,
        "owner": "worker-1",
    }
    canonical = json.dumps(
        {k: v for k, v in rec.items() if k != "receipt_sha256"},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    rec["receipt_sha256"] = hashlib.sha256(canonical).hexdigest()
    (ev_dir / f"verify-{tid}.json").write_text(
        json.dumps(rec, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


# contract: W527-C2
def test_w527_c2_unittest_side_effect_not_subsumed_and_rejected_by_check_release(tmp_path: Path) -> None:
    from forge_lib import auto_exec, release_ops  # noqa: E402

    cover = "python3 -m unittest test_create && test -f readiness.txt"
    target = "test -f readiness.txt"

    # Real shell execution proof in fresh empty directories: cover passes, target fails.
    d_cover = tmp_path / "run_cover"
    d_cover.mkdir()
    (d_cover / "test_create.py").write_text(
        "import unittest\nfrom pathlib import Path\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_make(self):\n"
        "        Path('readiness.txt').write_text('ok\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    p_cover = subprocess.run(cover, shell=True, cwd=d_cover, capture_output=True, text=True, check=False)
    assert p_cover.returncode == 0, p_cover.stderr + p_cover.stdout

    d_target = tmp_path / "run_target"
    d_target.mkdir()
    (d_target / "test_create.py").write_text(
        (d_cover / "test_create.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    p_target = subprocess.run(target, shell=True, cwd=d_target, capture_output=True, text=True, check=False)
    assert p_target.returncode != 0

    assert auto_exec.verify_cmd_subsumes(cover, target) is False
    assert not hasattr(auto_exec, "_READONLY_RUNNER_PREFIXES")
    assert not hasattr(auto_exec, "_is_readonly_runner_segment")
    assert not hasattr(auto_exec, "_split_and_only_segments")
    assert not hasattr(release_ops, "_conservative_incremental_reuse_holds")

    # Real release_ops.check_release rejects stale T101 receipt even with fresh T998 cover receipt.
    repo = tmp_path / "repo_unittest"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")

    goal_id = "G2"
    gdir = repo / ".agents" / "goals" / goal_id
    ev_dir = gdir / "evidence"
    ev_dir.mkdir(parents=True)
    (repo / ".agents" / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "fencing_token": 1,
                "active_goals": {goal_id: {"status": "ACTIVE"}},
                "leases": {},
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "test_create.py").write_text(
        (d_cover / "test_create.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (gdir / "GOAL.md").write_text(f"# Goal {goal_id}\n\n- **G2-C1**: Side effect check.\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": goal_id,
                "obligations": {
                    "G2-C1": {
                        "criterion": "Side effect check",
                        "applicability": "REQUIRED",
                        "environment": "TARGET",
                        "independent": True,
                    }
                },
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    (gdir / "TASKS.yaml").write_text(
        f"goal_id: {goal_id}\n"
        f"tasks:\n"
        f"  - id: T101\n"
        f"    title: Readiness check\n"
        f"    status: DONE\n"
        f"    clauses: [G2-C1]\n"
        f"    write_scope: [app.py]\n"
        f"    verify_cmd: {json.dumps(target)}\n"
        f"  - id: T998\n"
        f"    title: Cover check\n"
        f"    status: DONE\n"
        f"    depends_on: [T101]\n"
        f"    clauses: [G2-C1]\n"
        f"    verify_cmd: {json.dumps(cover)}\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "v1 baseline")
    stale_sha = _git(repo, "rev-parse", "HEAD")

    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "v2 change")
    candidate_sha = _git(repo, "rev-parse", "HEAD")

    stale_digest = branch_ops.compute_product_tree_digest(repo, stale_sha)
    cand_digest = branch_ops.compute_product_tree_digest(repo, candidate_sha)
    assert stale_digest != cand_digest

    _write_receipt_for_test(ev_dir, goal_id=goal_id, tid="T101", cmd=target, head_sha=stale_sha, digest=stale_digest)
    _write_receipt_for_test(ev_dir, goal_id=goal_id, tid="T998", cmd=cover, head_sha=candidate_sha, digest=cand_digest)

    obs_path = ev_dir / "obs.txt"
    obs_path.write_text("observed\n", encoding="utf-8")
    (gdir / "RELEASE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": goal_id,
                "verdict": "PASS",
                "candidate": candidate_sha,
                "results": {
                    "G2-C1": {
                        "execution": "OBSERVED",
                        "verdict": "PASS",
                        "environment": "TARGET",
                        "entrypoint": target,
                        "observation": "checked",
                        "verifier": "verifier-1",
                        "artifact": f".agents/goals/{goal_id}/evidence/obs.txt",
                        "sha256": hashlib.sha256(obs_path.read_bytes()).hexdigest(),
                    }
                },
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )

    errors = release_ops.check_release(repo, goal_id, require_verify_proof=True)
    assert any("T101" in e for e in errors), f"Expected stale T101 rejection, got: {errors}"


# contract: W527-C2
def test_w527_c2_quoted_whitespace_not_normalized_as_equivalent() -> None:
    from forge_lib import auto_exec  # noqa: E402

    cover = "test 'a  b' = 'a  b'"
    target = "test 'a  b' = 'a b'"

    p_cover = subprocess.run(cover, shell=True, check=False)
    p_target = subprocess.run(target, shell=True, check=False)
    assert p_cover.returncode == 0
    assert p_target.returncode != 0

    assert auto_exec.verify_cmd_subsumes(cover, target) is False
    assert auto_exec.verify_cmd_subsumes(cover, cover) is True
    assert auto_exec.verify_cmd_subsumes(f"  {cover}  ", cover) is True


# contract: W527-C2
def test_w527_c2_c_language_undeclared_dependency_rejects_stale_receipt(tmp_path: Path) -> None:
    import shutil
    import pytest
    from forge_lib import release_ops  # noqa: E402

    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        pytest.skip("No C compiler (cc/gcc) available in environment")

    repo = tmp_path / "repo_c"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")

    goal_id = "GC1"
    gdir = repo / ".agents" / "goals" / goal_id
    ev_dir = gdir / "evidence"
    ev_dir.mkdir(parents=True)
    (repo / ".agents" / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "fencing_token": 1,
                "active_goals": {goal_id: {"status": "ACTIVE"}},
                "leases": {},
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )

    # Pure non-Python C project with undeclared dependency: main.c calls value() from lib.c.
    (repo / "lib.c").write_text("int value(void) { return 1; }\n", encoding="utf-8")
    (repo / "main.c").write_text(
        "int value(void);\nint main(void) { return value() == 1 ? 0 : 1; }\n",
        encoding="utf-8",
    )
    c_verify_cmd = "cc main.c lib.c -o app_bin && ./app_bin"
    (gdir / "GOAL.md").write_text(f"# Goal {goal_id}\n\n- **GC1-C1**: C binary exits 0.\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": goal_id,
                "obligations": {
                    "GC1-C1": {
                        "criterion": "C binary exits 0",
                        "applicability": "REQUIRED",
                        "environment": "TARGET",
                        "independent": True,
                    }
                },
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    (gdir / "TASKS.yaml").write_text(
        f"goal_id: {goal_id}\n"
        f"tasks:\n"
        f"  - id: T101\n"
        f"    title: Build and run C app\n"
        f"    status: DONE\n"
        f"    clauses: [GC1-C1]\n"
        f"    write_scope: [main.c]\n"
        f"    verify_cmd: {json.dumps(c_verify_cmd)}\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "v1 C project")
    stale_sha = _git(repo, "rev-parse", "HEAD")

    # Confirm initial candidate passes real C compile & run.
    p_v1 = subprocess.run(c_verify_cmd, shell=True, cwd=repo, capture_output=True, text=True, check=False)
    assert p_v1.returncode == 0, p_v1.stderr + p_v1.stdout
    (repo / "app_bin").unlink(missing_ok=True)

    # Record T101 receipt at v1 (stale_sha).
    stale_digest = branch_ops.compute_product_tree_digest(repo, stale_sha)
    _write_receipt_for_test(ev_dir, goal_id=goal_id, tid="T101", cmd=c_verify_cmd, head_sha=stale_sha, digest=stale_digest)

    # Modify ONLY lib.c (outside T101.write_scope=['main.c']) -> real C binary now FAILS!
    (repo / "lib.c").write_text("int value(void) { return 2; }\n", encoding="utf-8")
    _git(repo, "add", "lib.c")
    _git(repo, "commit", "-m", "v2 break lib.c")
    candidate_sha = _git(repo, "rev-parse", "HEAD")

    p_v2 = subprocess.run(c_verify_cmd, shell=True, cwd=repo, capture_output=True, text=True, check=False)
    assert p_v2.returncode != 0
    (repo / "app_bin").unlink(missing_ok=True)

    obs_path = ev_dir / "obs.txt"
    obs_path.write_text("observed\n", encoding="utf-8")
    (gdir / "RELEASE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": goal_id,
                "verdict": "PASS",
                "candidate": candidate_sha,
                "results": {
                    "GC1-C1": {
                        "execution": "OBSERVED",
                        "verdict": "PASS",
                        "environment": "TARGET",
                        "entrypoint": c_verify_cmd,
                        "observation": "checked",
                        "verifier": "verifier-1",
                        "artifact": f".agents/goals/{goal_id}/evidence/obs.txt",
                        "sha256": hashlib.sha256(obs_path.read_bytes()).hexdigest(),
                    }
                },
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )

    errors = release_ops.check_release(repo, goal_id, require_verify_proof=True)
    assert any("T101" in e for e in errors), f"Expected stale C T101 receipt rejection, got: {errors}"


# contract: W527-C3
def test_w527_c3_init_sh_is_stack_neutral_and_never_runs_pytest() -> None:
    init_sh = (REPO_ROOT / "runtime" / "scripts" / "init.sh").read_text(encoding="utf-8")
    assert "FORGE_TEST_CMD" not in init_sh
    assert "pytest" not in init_sh
    assert "proto.py" in init_sh
    assert "hygiene_check.py" in init_sh


# contract: W527-C3
def test_w527_c3_init_goal_schema_is_stack_neutral() -> None:
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "runtime" / "scripts" / "proto.py"), "init-goal", "--schema"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    schema = json.loads(proc.stdout)
    tasks = schema.get("tasks") or []
    assert tasks and tasks[0].get("verify_cmd") == "<project-native-targeted-verify-cmd>"
    assert tasks[0].get("write_scope") == ["src/<module>", "tests/<module_test>"]
    examples = schema.get("verify_cmd_examples") or {}
    for lang in ("c", "go", "rust", "js", "python"):
        assert lang in examples and examples[lang], f"Missing verify_cmd_examples[{lang!r}]"


# contract: W527-C3
def test_w527_c3_skill_md_streamlines_host_driver_within_budget() -> None:
    skill_path = REPO_ROOT / "runtime" / "skills" / "autodev-protocol" / "SKILL.md"
    raw = skill_path.read_bytes()
    assert len(raw) <= 12089, f"SKILL.md exceeded budget: {len(raw)} bytes > 12089"
    text = raw.decode("utf-8")
    assert "driver-begin" in text
    assert "driver-settle" in text
    assert "host_driver" in text
    assert "cleanup-goal-branch" in text
    assert "verify-landed-delivery" in text


# contract: W527-C3
def test_w527_c3_sync_controller_deterministic_sync_and_pin(tmp_path: Path) -> None:
    import os

    repo = tmp_path / "sync_repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")

    # Initial controller commit v1
    rt_dir = repo / "runtime" / "scripts"
    rt_dir.mkdir(parents=True)
    (repo / "VERSION").write_text("0.5.24\n", encoding="utf-8")
    (rt_dir / "tool.sh").write_bytes(b"#!/bin/sh\necho v1\n")
    (rt_dir / "helper.txt").write_bytes(b"helper-v1\n")
    manifest = {
        "schema_version": 1,
        "runtime_assets": [
            {"src": "runtime/scripts/tool.sh", "dst": ".agents/scripts/tool.sh", "overwrite": True, "executable": True},
            {"src": "runtime/scripts/helper.txt", "dst": ".agents/scripts/helper.txt", "overwrite": True, "executable": False},
        ],
    }
    (repo / "runtime" / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    wf_dir = repo / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    old_sha = "0" * 40
    ci_path = wf_dir / "ci.yml"
    ci_path.write_text(f'env:\n  TRUSTED_CONTROLLER_SHA: "{old_sha}"\n', encoding="utf-8")

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "runtime v1")
    sha_v1 = _git(repo, "rev-parse", "HEAD")

    sync_script = REPO_ROOT / "scripts" / "sync_controller.py"

    # 1. Default sync mode extracts runtime_assets, updates controller-version.json and ci.yml
    p_sync = subprocess.run(
        [sys.executable, str(sync_script), "--repo-root", str(repo), "--from-ref", sha_v1, "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_sync.returncode == 0, p_sync.stderr + p_sync.stdout
    res_sync = json.loads(p_sync.stdout)
    assert res_sync["ok"] is True
    assert res_sync["code"] == "SYNCED"
    assert res_sync["controller_sha"] == sha_v1
    assert res_sync["asset_count"] == 2
    assert (repo / ".agents" / "scripts" / "tool.sh").read_bytes() == b"#!/bin/sh\necho v1\n"
    assert (repo / ".agents" / "scripts" / "helper.txt").read_bytes() == b"helper-v1\n"
    assert os.access(repo / ".agents" / "scripts" / "tool.sh", os.X_OK)
    assert not os.access(repo / ".agents" / "scripts" / "helper.txt", os.X_OK)
    cv = json.loads((repo / ".agents" / "controller-version.json").read_text(encoding="utf-8"))
    assert cv["controller_sha"] == sha_v1
    assert cv["controller_version"] == "0.5.24"
    assert sha_v1 in ci_path.read_text(encoding="utf-8")

    # 2. --check passes when everything matches
    p_chk = subprocess.run(
        [sys.executable, str(sync_script), "--repo-root", str(repo), "--check", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_chk.returncode == 0, p_chk.stderr + p_chk.stdout
    res_chk = json.loads(p_chk.stdout)
    assert res_chk["ok"] is True
    assert res_chk["code"] == "OK"

    # 3. --pin-only fails when .agents/ drifts from target commit
    (rt_dir / "helper.txt").write_bytes(b"helper-v2\n")
    _git(repo, "add", "runtime/scripts/helper.txt")
    _git(repo, "commit", "-m", "runtime v2")
    sha_v2 = _git(repo, "rev-parse", "HEAD")

    p_pin_fail = subprocess.run(
        [sys.executable, str(sync_script), "--repo-root", str(repo), "--from-ref", sha_v2, "--pin-only", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_pin_fail.returncode == 1
    assert json.loads(p_pin_fail.stdout)["code"] == "PARITY_FAILED"

    # 4. After .agents/ matches v2 bytes, --pin-only succeeds and updates pins
    (repo / ".agents" / "scripts" / "helper.txt").write_bytes(b"helper-v2\n")
    p_pin_ok = subprocess.run(
        [sys.executable, str(sync_script), "--repo-root", str(repo), "--from-ref", sha_v2, "--pin-only", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_pin_ok.returncode == 0, p_pin_ok.stderr + p_pin_ok.stdout
    res_pin = json.loads(p_pin_ok.stdout)
    assert res_pin["ok"] is True
    assert res_pin["code"] == "PINNED"
    assert res_pin["controller_sha"] == sha_v2
    assert sha_v2 in ci_path.read_text(encoding="utf-8")

    # 5. Tampering with .agents/ causes --check to fail
    (repo / ".agents" / "scripts" / "helper.txt").write_bytes(b"tampered\n")
    p_chk_fail = subprocess.run(
        [sys.executable, str(sync_script), "--repo-root", str(repo), "--check", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_chk_fail.returncode == 1
    assert json.loads(p_chk_fail.stdout)["code"] == "PARITY_FAILED"


# contract: W527-C4
def test_w527_c4_auto_exec_line_budget_centralized() -> None:
    line_count = len(
        (REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "auto_exec.py")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert line_count <= 2000, f"auto_exec.py exceeded 2000-line redline: {line_count}"

    w525_text = (REPO_ROOT / "tests" / "unit" / "test_w525_windows_and_dogfood.py").read_text(encoding="utf-8")
    w526_text = (REPO_ROOT / "tests" / "unit" / "test_w526_audit_remediation.py").read_text(encoding="utf-8")
    assert "def test_w525_c3_auto_exec_line_budget(" not in w525_text
    assert "def test_w526_c2_auto_exec_line_budget(" not in w526_text


# contract: W527-C4
def test_w527_c4_controller_sync_marker_declared() -> None:
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "controller_sync:" in pyproject


# contract: W527-C4
def test_w527_c4_ci_skips_duplicate_dev_auto_dev_push_matching_main() -> None:
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "duplicate_main_sha" in ci_text
    assert "refs/heads/dev/auto-dev" in ci_text
    assert "origin/main" in ci_text
    assert ci_text.count("needs.protocol-gate.outputs.duplicate_main_sha != 'true'") >= 2


# contract: W527-C1
def test_w527_c1_parallel_c_cross_file_drift_rejects_verification_reuse(tmp_path: Path) -> None:
    """Reproduce xzz6ai §3: C cross-file change in src/lib.c must reject stale T1 reuse on src/main.c."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True, text=True)

    repo = tmp_path / "controller"
    repo.mkdir()
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Controller")
    _git(repo, "config", "user.email", "controller@example.com")
    _git(repo, "remote", "add", "origin", str(bare))

    (repo / "src").mkdir()
    (repo / "src" / "lib.c").write_text("int value(void) { return 1; }\n", encoding="utf-8")
    (repo / "src" / "main.c").write_text(
        "int value(void);\n"
        "int main(void) { return value() == 1 ? 0 : 1; }\n",
        encoding="utf-8",
    )
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Verify C integration\n", encoding="utf-8")
    (gdir / "TASKS.yaml").write_text(
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T1\n"
        "    title: Touch main.c\n"
        "    status: TODO\n"
        "    write_scope: [src/main.c]\n"
        "    verify_cmd: \"cc src/main.c src/lib.c -o app && ./app\"\n"
        "  - id: T2\n"
        "    title: Change lib.c return value\n"
        "    status: TODO\n"
        "    write_scope: [src/lib.c]\n"
        "    verify_cmd: \"true\"\n",
        encoding="utf-8",
    )
    (gdir / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    coord_doc = branch_ops.build_neutral_coordination_payload(fencing_token=1, max_concurrency=2)
    coord_doc["active_goals"] = {"G1": {"goal_dir": ".agents/goals/G1", "status": "ACTIVE", "umbrella_ref": None}}
    (repo / ".agents" / "coordination.json").write_text(
        json.dumps(coord_doc, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init C repo")
    _git(repo, "push", "-u", "origin", "dev/auto-dev")

    c1 = coordination.claim_work_unit(repo, goal_id="G1", task_id="T1", owner="w1", remote="origin", branch="dev/auto-dev")
    c2 = coordination.claim_work_unit(repo, goal_id="G1", task_id="T2", owner="w2", remote="origin", branch="dev/auto-dev")
    assert c1["ok"] and c2["ok"]

    # Worker 1 clones old base, touches src/main.c, verifies with cc (exits 0 on old lib.c)
    wt1 = tmp_path / "wt1"
    subprocess.run(["git", "clone", "-q", "--branch", "dev/auto-dev", str(bare), str(wt1)], check=True)
    _git(wt1, "checkout", "-q", c1["base_sha"])
    _git(wt1, "config", "user.name", "W1")
    _git(wt1, "config", "user.email", "w1@example.com")
    (wt1 / "src" / "main.c").write_text(
        "/* touched by T1 */\n"
        "int value(void);\n"
        "int main(void) { return value() == 1 ? 0 : 1; }\n",
        encoding="utf-8",
    )
    verify_w1 = subprocess.run(
        "cc src/main.c src/lib.c -o app && ./app",
        cwd=wt1,
        shell=True,
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_w1.returncode == 0, verify_w1.stderr
    (wt1 / "app").unlink()
    _git(wt1, "add", "src/main.c")
    _git(wt1, "commit", "-m", "w1 touch main.c")
    w1_sha = _git(wt1, "rev-parse", "HEAD")

    # Worker 2 changes src/lib.c return 1 -> return 2 and integrates first
    wt2 = tmp_path / "wt2"
    subprocess.run(["git", "clone", "-q", "--branch", "dev/auto-dev", str(bare), str(wt2)], check=True)
    _git(wt2, "config", "user.name", "W2")
    _git(wt2, "config", "user.email", "w2@example.com")
    (wt2 / "src" / "lib.c").write_text("int value(void) { return 2; }\n", encoding="utf-8")
    _git(wt2, "add", "src/lib.c")
    _git(wt2, "commit", "-m", "w2 change lib.c to return 2")
    w2_sha = _git(wt2, "rev-parse", "HEAD")

    res_w2 = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T2",
        owner="w2",
        lease_epoch=c2["lease_epoch"],
        tx_id="tx-w2-c",
        worktree=wt2,
        worker_commit=w2_sha,
        remote="origin",
        branch="dev/auto-dev",
        scope_paths=["src/lib.c"],
    )
    assert res_w2["ok"] is True, res_w2

    # Worker 1 attempts to integrate from old base with disjoint scope src/main.c -> MUST reject
    res_w1 = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T1",
        owner="w1",
        lease_epoch=c1["lease_epoch"],
        tx_id="tx-w1-c",
        worktree=wt1,
        worker_commit=w1_sha,
        remote="origin",
        branch="dev/auto-dev",
        scope_paths=["src/main.c"],
    )
    assert res_w1["ok"] is False
    assert res_w1["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert res_w1["verification_reused"] is False
    assert res_w1["verification_reuse"] == "rejected"
    assert res_w1["requires_reverify"] is True


def _seed_parallel_loop_repo(tmp_path: Path, *, name: str, files: dict[str, str], tasks_yaml: str) -> tuple[Path, Path]:
    import shutil
    bare = tmp_path / f"{name}_origin.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Controller")
    _git(repo, "config", "user.email", "controller@example.com")
    _git(repo, "remote", "add", "origin", str(bare))

    shutil.copytree(REPO_ROOT / "runtime" / "scripts", repo / ".agents" / "scripts")
    for rel, content in files.items():
        fp = repo / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")

    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Verify parallel preservation\n", encoding="utf-8")
    (gdir / "TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    (gdir / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (gdir / "HANDOFF.md").write_text("# Handoff G1\n", encoding="utf-8")

    coord_doc = {
        "schema_version": 1,
        "fencing_token": 1,
        "max_concurrency": 2,
        "active_goals": {"G1": {"goal_dir": ".agents/goals/G1", "status": "ACTIVE", "umbrella_ref": None}},
        "leases": {},
        "resources": {},
        "integration_queue": [],
        "committed_tx_ids": [],
        "committed_tx_meta": {},
        "artifacts": {},
        "frozen_units": [],
        "conflict_streaks": {},
        "degradation": {"degraded_to_serial": False, "reason": "", "at": ""},
    }
    (repo / ".agents" / "coordination.json").write_text(
        json.dumps(coord_doc, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "config.yaml").write_text(
        "schema_version: 1\n"
        "integration_branch: dev/auto-dev\n"
        "parallel:\n"
        "  enabled: true\n"
        "  max_workers: 2\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init parallel preservation test repo")
    _git(repo, "push", "-u", "origin", "dev/auto-dev")
    return repo, bare


# contract: W527-C1
def test_w527_c1_parallel_loop_c_cross_file_reverify_failure_preserves_work(tmp_path: Path) -> None:
    """When C cross-file drift breaks T2 on T1's new base, re-verify fails cleanly, preserves T2 commit, and does not re-call worker."""
    import shutil
    import pytest

    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        pytest.skip("No C compiler (cc/gcc) available in environment")

    tasks_yaml = (
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T1\n"
        "    title: Change lib.c to return 2\n"
        "    status: TODO\n"
        "    write_scope: [src/lib.c]\n"
        "    verify_cmd: \"cc -c src/lib.c -o .tmp/lib.o && rm -f .tmp/lib.o\"\n"
        "  - id: T2\n"
        "    title: Update main.c expecting value() == 1\n"
        "    status: TODO\n"
        "    write_scope: [src/main.c]\n"
        "    verify_cmd: \"cc src/main.c src/lib.c -o .tmp/app && ./.tmp/app && rm -f .tmp/app\"\n"
    )
    repo, _ = _seed_parallel_loop_repo(
        tmp_path,
        name="c_reverify_fail",
        files={
            "src/lib.c": "int value(void) { return 1; }\n",
            "src/main.c": "int value(void);\nint main(void) { return value() == 1 ? 0 : 1; }\n",
        },
        tasks_yaml=tasks_yaml,
    )
    calls_log = tmp_path / "c_calls.jsonl"
    worker = tmp_path / "c_worker.py"
    worker.write_text(
        r"""#!/usr/bin/env python3
import json, os
from pathlib import Path

tid = os.environ["FORGE_TASK_ID"]
owner = os.environ["FORGE_OWNER"]
epoch = int(os.environ["FORGE_CLAIMED_EPOCH"])
base_sha = os.environ["FORGE_EXPECTED_BASE"]
wt = Path(os.environ["FORGE_WORKTREE_DIR"])
rf = Path(os.environ["FORGE_RESULT_FILE"])
with Path(os.environ["TEST_CALLS_LOG"]).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"tid": tid, "owner": owner}) + "\n")

if tid == "T1":
    (wt / "src/lib.c").write_text("int value(void) { return 2; }\n", encoding="utf-8")
else:
    (wt / "src/main.c").write_text("/* T2 update */\nint value(void);\nint main(void) { return value() == 1 ? 0 : 1; }\n", encoding="utf-8")

rf.parent.mkdir(parents=True, exist_ok=True)
rf.write_text(json.dumps({
    "delivery_type": "implement",
    "task_id": tid,
    "owner": owner,
    "epoch": epoch,
    "base_sha": base_sha,
    "verdict": "READY_FOR_REVIEW",
    "summary": f"implemented {tid}",
}, indent=2) + "\n", encoding="utf-8")
""",
        encoding="utf-8",
    )
    worker.chmod(0o755)
    env = dict(os.environ)
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {worker}"
    env["TEST_CALLS_LOG"] = str(calls_log)

    p = subprocess.run(
        ["sh", str(repo / ".agents/scripts/forge-loop.sh"), "--parallel", "--max-workers", "2", "--max-rounds", "1", "--sleep", "0", "--owner", "c-driver"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == 0, f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
    assert "PARALLEL_BATCH_DONE ok=1 fail=1" in p.stdout, p.stdout
    assert "PARALLEL_UNIT_PRESERVED unit=G1/T2" in p.stdout and "reason=reverify_failed" in p.stdout, p.stdout
    assert "return 2;" in (repo / "src/lib.c").read_text(encoding="utf-8")
    assert "/* T2 update */" not in (repo / "src/main.c").read_text(encoding="utf-8")

    # T2 commit must be preserved on a durable Git ref and contain T2's actual edit
    refs = _git(repo, "for-each-ref", "--format=%(refname)", "refs/forge/preserved/G1/").splitlines()
    assert any("T2-e" in r for r in refs), f"Expected preserved ref for G1/T2, got {refs}"
    t2_ref = next(r for r in refs if "T2-e" in r)
    preserved_main = _git(repo, "show", f"{t2_ref}:src/main.c")
    assert "/* T2 update */" in preserved_main

    # Exactly 2 worker calls (no silent re-run of T2), 0 active leases, 0 leftover worktrees
    calls = [json.loads(ln) for ln in calls_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(calls) == 2
    coord_after = json.loads(_git(repo, "show", "origin/dev/auto-dev:.agents/coordination.json"))
    active_leases = {k: v for k, v in (coord_after.get("leases") or {}).items() if v.get("state") == "ACTIVE"}
    assert active_leases == {}, active_leases
    assert list((repo / ".tmp").glob("wt-worker-*")) == []


# contract: W527-C1
def test_w527_c1_parallel_loop_real_git_conflict_preserves_work(tmp_path: Path) -> None:
    """Real product file conflict aborts cleanly, preserves the blocked worker's commit, and keeps landed work intact."""
    tasks_yaml = (
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T1\n"
        "    title: Edit shared.py v1\n"
        "    status: TODO\n"
        "    write_scope: [src/a_flag.txt, src/shared.py]\n"
        "    verify_cmd: python3 -c \"import os; assert os.path.exists('src/shared.py')\"\n"
        "  - id: T2\n"
        "    title: Edit shared.py v2\n"
        "    status: TODO\n"
        "    write_scope: [src/b_flag.txt]\n"
        "    verify_cmd: python3 -c \"import os; assert os.path.exists('src/shared.py')\"\n"
    )
    repo, _ = _seed_parallel_loop_repo(
        tmp_path,
        name="git_conflict_preserve",
        files={"src/shared.py": "VALUE = 0\n"},
        tasks_yaml=tasks_yaml,
    )
    # Put T2's conflict on the same tracked file by allowing T2 to modify tracked src/shared.py
    # while scopes stay disjoint so scheduler dispatches both in parallel
    worker = tmp_path / "conflict_worker.py"
    worker.write_text(
        r"""#!/usr/bin/env python3
import json, os, subprocess
from pathlib import Path

tid = os.environ["FORGE_TASK_ID"]
owner = os.environ["FORGE_OWNER"]
epoch = int(os.environ["FORGE_CLAIMED_EPOCH"])
base_sha = os.environ["FORGE_EXPECTED_BASE"]
wt = Path(os.environ["FORGE_WORKTREE_DIR"])
rf = Path(os.environ["FORGE_RESULT_FILE"])

if tid == "T1":
    (wt / "src/a_flag.txt").write_text("a\n", encoding="utf-8")
    (wt / "src/shared.py").write_text("VALUE = 111\n", encoding="utf-8")
else:
    (wt / "src/b_flag.txt").write_text("b\n", encoding="utf-8")
    (wt / "src/shared.py").write_text("VALUE = 222\n", encoding="utf-8")
    # Stage tracked src/shared.py directly so worker commit carries a real merge conflict against T1
    subprocess.run(["git", "-C", str(wt), "add", "src/shared.py"], check=True)

rf.parent.mkdir(parents=True, exist_ok=True)
rf.write_text(json.dumps({
    "delivery_type": "implement",
    "task_id": tid,
    "owner": owner,
    "epoch": epoch,
    "base_sha": base_sha,
    "verdict": "READY_FOR_REVIEW",
    "summary": f"implemented {tid}",
}, indent=2) + "\n", encoding="utf-8")
""",
        encoding="utf-8",
    )
    worker.chmod(0o755)
    env = dict(os.environ)
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {worker}"

    p = subprocess.run(
        ["sh", str(repo / ".agents/scripts/forge-loop.sh"), "--parallel", "--max-workers", "2", "--max-rounds", "1", "--sleep", "0", "--owner", "conf-driver"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == 0, f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
    assert "PARALLEL_BATCH_DONE ok=1 fail=1" in p.stdout, p.stdout
    assert "PARALLEL_UNIT_PRESERVED unit=G1/T2" in p.stdout and "reason=reverify_git_conflict" in p.stdout, p.stdout
    assert (repo / "src/shared.py").read_text(encoding="utf-8").strip() == "VALUE = 111"

    refs = _git(repo, "for-each-ref", "--format=%(refname)", "refs/forge/preserved/G1/").splitlines()
    assert any("T2-e" in r for r in refs), f"Expected preserved ref for G1/T2, got {refs}"
    t2_ref = next(r for r in refs if "T2-e" in r)
    assert "VALUE = 222" in _git(repo, "show", f"{t2_ref}:src/shared.py")

    coord_after = json.loads(_git(repo, "show", "origin/dev/auto-dev:.agents/coordination.json"))
    active_leases = {k: v for k, v in (coord_after.get("leases") or {}).items() if v.get("state") == "ACTIVE"}
    assert active_leases == {}, active_leases
    assert list((repo / ".tmp").glob("wt-worker-*")) == []


# contract: W527-C1
def test_w527_c1_integrate_unit_rejects_forged_verified_base_sha_and_stale_receipt(tmp_path: Path) -> None:
    """integrate_work_unit rejects forged verified_base_sha and rebased commits carrying stale receipts."""
    from forge_lib import coordination, fsm_ops  # noqa: E402

    tasks_yaml = (
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T1\n"
        "    title: Edit a.py\n"
        "    status: TODO\n"
        "    write_scope: [src/a.py]\n"
        "    verify_cmd: python3 -c \"import os; assert os.path.exists('src/a.py')\"\n"
        "  - id: T2\n"
        "    title: Edit b.py\n"
        "    status: TODO\n"
        "    write_scope: [src/b.py]\n"
        "    verify_cmd: python3 -c \"import os; assert os.path.exists('src/b.py')\"\n"
    )
    repo, bare = _seed_parallel_loop_repo(
        tmp_path,
        name="anti_forge",
        files={"src/a.py": "A = 0\n", "src/b.py": "B = 0\n"},
        tasks_yaml=tasks_yaml,
    )
    c1 = coordination.claim_work_unit(repo, goal_id="G1", task_id="T1", owner="w1", remote="origin", branch="dev/auto-dev")
    c2 = coordination.claim_work_unit(repo, goal_id="G1", task_id="T2", owner="w2", remote="origin", branch="dev/auto-dev")
    assert c1["ok"] and c2["ok"]

    # T1 lands a product change on origin/dev/auto-dev
    wt1 = tmp_path / "wt1_af"
    subprocess.run(["git", "clone", "-q", "--branch", "dev/auto-dev", str(bare), str(wt1)], check=True)
    _git(wt1, "config", "user.name", "W1")
    _git(wt1, "config", "user.email", "w1@example.com")
    (wt1 / "src/a.py").write_text("A = 1\n", encoding="utf-8")
    _git(wt1, "add", "src/a.py")
    _git(wt1, "commit", "-m", "w1 a.py")
    res1 = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T1",
        owner="w1",
        lease_epoch=c1["lease_epoch"],
        tx_id="tx-af-1",
        worktree=wt1,
        worker_commit=_git(wt1, "rev-parse", "HEAD"),
        remote="origin",
        branch="dev/auto-dev",
        scope_paths=["src/a.py"],
    )
    assert res1["ok"] is True, res1
    new_remote_tip = res1["commit_sha"]

    # T2 runs on old base, gets real receipt bound to old base
    wt2 = tmp_path / "wt2_af"
    subprocess.run(["git", "clone", "-q", "--branch", "dev/auto-dev", str(bare), str(wt2)], check=True)
    _git(wt2, "checkout", "-q", c2["base_sha"])
    _git(wt2, "config", "user.name", "W2")
    _git(wt2, "config", "user.email", "w2@example.com")
    (wt2 / "src/b.py").write_text("B = 2\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(wt2, task_id="T2", goal_id="G1", owner="w2", fencing_token=c2["lease_epoch"]) == 0
    _git(wt2, "add", "src/b.py", ".agents/goals/G1/evidence/verify-T2.json")
    _git(wt2, "commit", "-m", "w2 b.py on old base")
    old_w2_sha = _git(wt2, "rev-parse", "HEAD")

    # Attack 1: Forge verified_base_sha=new_remote_tip without rebasing -> MUST reject with INVALID_VERIFIED_BASE_SHA
    res_forged = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T2",
        owner="w2",
        lease_epoch=c2["lease_epoch"],
        tx_id="tx-af-2-forged",
        worktree=wt2,
        worker_commit=old_w2_sha,
        verified_base_sha=new_remote_tip,
        remote="origin",
        branch="dev/auto-dev",
        scope_paths=["src/b.py"],
    )
    assert res_forged["ok"] is False
    assert res_forged["code"] == "INVALID_VERIFIED_BASE_SHA"
    assert res_forged["requires_reverify"] is True

    # Attack 2: Rebase commit onto new_remote_tip WITHOUT re-running run-verify (carries stale receipt) -> MUST reject with REVERIFY_RECEIPT_INVALID
    _git(wt2, "fetch", "origin", "dev/auto-dev")
    _git(wt2, "checkout", "--detach", new_remote_tip)
    _git(wt2, "cherry-pick", old_w2_sha)
    stale_rebased_sha = _git(wt2, "rev-parse", "HEAD")
    res_stale = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T2",
        owner="w2",
        lease_epoch=c2["lease_epoch"],
        tx_id="tx-af-2-stale",
        worktree=wt2,
        worker_commit=stale_rebased_sha,
        verified_base_sha=new_remote_tip,
        remote="origin",
        branch="dev/auto-dev",
        scope_paths=["src/b.py"],
    )
    assert res_stale["ok"] is False
    assert res_stale["code"] == "REVERIFY_RECEIPT_INVALID"
    assert res_stale["requires_reverify"] is True


# contract: W527-C1
def test_w527_c1_parallel_reverify_preserves_published_artifacts_and_unblocks_t3(tmp_path: Path) -> None:
    """Reproduce kscmpc P1 #1: re-verified T2 must preserve published_artifacts so T3 artifact_deps unblock."""
    tasks_yaml = (
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T1\n"
        "    title: Write a.py and publish art-a\n"
        "    status: TODO\n"
        "    write_scope: [src/a.py]\n"
        '    verify_cmd: python3 -c "from pathlib import Path; assert Path(\'src/a.py\').read_text().strip()"\n'
        "  - id: T2\n"
        "    title: Write b.py and publish art-b\n"
        "    status: TODO\n"
        "    write_scope: [src/b.py]\n"
        '    verify_cmd: python3 -c "from pathlib import Path; assert Path(\'src/b.py\').read_text().strip()"\n'
        "  - id: T3\n"
        "    title: Consume art-b\n"
        "    status: TODO\n"
        "    write_scope: [src/c.py]\n"
        "    artifact_deps:\n"
        "      - producer_task: T2\n"
        "        artifact_id: art-b\n"
        "    verify_cmd: \"true\"\n"
    )
    repo, _ = _seed_parallel_loop_repo(
        tmp_path,
        name="reverify_artifacts",
        files={"src/a.py": "A=0\n", "src/b.py": "B=0\n"},
        tasks_yaml=tasks_yaml,
    )
    worker = tmp_path / "art_worker.py"
    worker.write_text(
        r"""#!/usr/bin/env python3
import json, os
from pathlib import Path

tid = os.environ["FORGE_TASK_ID"]
owner = os.environ["FORGE_OWNER"]
epoch = int(os.environ["FORGE_CLAIMED_EPOCH"])
base_sha = os.environ["FORGE_EXPECTED_BASE"]
wt = Path(os.environ["FORGE_WORKTREE_DIR"])
rf = Path(os.environ["FORGE_RESULT_FILE"])

if tid == "T1":
    (wt / "src/a.py").write_text("A=1\n", encoding="utf-8")
    pub = [{"artifact_id": "art-a", "artifact_path": "src/a.py"}]
else:
    (wt / "src/b.py").write_text("B=1\n", encoding="utf-8")
    pub = [{"artifact_id": "art-b", "artifact_path": "src/b.py"}]

rf.parent.mkdir(parents=True, exist_ok=True)
rf.write_text(json.dumps({
    "delivery_type": "implement",
    "task_id": tid,
    "owner": owner,
    "epoch": epoch,
    "base_sha": base_sha,
    "verdict": "READY_FOR_REVIEW",
    "summary": f"implemented {tid}",
    "published_artifacts": pub,
}, indent=2) + "\n", encoding="utf-8")
""",
        encoding="utf-8",
    )
    worker.chmod(0o755)
    env = dict(os.environ)
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {worker}"

    proc = subprocess.run(
        ["sh", str(repo / ".agents/scripts/forge-loop.sh"), "--parallel", "--max-workers", "2", "--max-rounds", "1", "--sleep", "0", "--owner", "art-driver"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "PARALLEL_REVERIFY_INTEGRATED unit=G1/T2" in proc.stdout, proc.stdout
    assert "PARALLEL_BATCH_DONE ok=2 fail=0" in proc.stdout, proc.stdout

    remote_coord = json.loads(_git(repo, "show", "origin/dev/auto-dev:.agents/coordination.json"))
    artifacts = remote_coord.get("artifacts") or {}
    assert "G1:T1:art-a" in artifacts, artifacts
    assert "G1:T2:art-b" in artifacts, artifacts
    assert artifacts["G1:T1:art-a"]["status"] == "VERIFIED"
    assert artifacts["G1:T2:art-b"]["status"] == "VERIFIED"
    assert artifacts["G1:T2:art-b"]["artifact_path"] == "src/b.py"

    t3_task = {"id": "T3", "artifact_deps": [{"producer_task": "T2", "artifact_id": "art-b"}]}
    ready, code, missing = coordination.check_artifact_deps_ready(remote_coord, "G1", t3_task)
    assert ready is True and code == "OK" and missing == [], (ready, code, missing)


# contract: W527-C1
def test_w527_c1_parallel_reverify_rejects_verify_cmd_out_of_scope_side_effect(tmp_path: Path) -> None:
    """Reproduce kscmpc P1 #2: verify_cmd creating unignored out-of-scope file during reverify must not commit or push it."""
    tasks_yaml = (
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T1\n"
        "    title: Update a.py\n"
        "    status: TODO\n"
        "    write_scope: [src/a.py]\n"
        '    verify_cmd: python3 -c "from pathlib import Path; assert Path(\'src/a.py\').exists()"\n'
        "  - id: T2\n"
        "    title: Update b.py with dirty verify side effect on new base\n"
        "    status: TODO\n"
        "    write_scope: [src/b.py]\n"
        '    verify_cmd: python3 -c "from pathlib import Path; assert Path(\'src/b.py\').exists(); Path(\'build-output.log\').write_text(\'build output\') if \'A=1\' in Path(\'src/a.py\').read_text() else None"\n'
    )
    repo, _ = _seed_parallel_loop_repo(
        tmp_path,
        name="reverify_side_effect",
        files={"src/a.py": "A=0\n", "src/b.py": "B=0\n"},
        tasks_yaml=tasks_yaml,
    )
    worker = tmp_path / "dirty_worker.py"
    worker.write_text(
        r"""#!/usr/bin/env python3
import json, os
from pathlib import Path

tid = os.environ["FORGE_TASK_ID"]
owner = os.environ["FORGE_OWNER"]
epoch = int(os.environ["FORGE_CLAIMED_EPOCH"])
base_sha = os.environ["FORGE_EXPECTED_BASE"]
wt = Path(os.environ["FORGE_WORKTREE_DIR"])
rf = Path(os.environ["FORGE_RESULT_FILE"])

if tid == "T1":
    (wt / "src/a.py").write_text("A=1\n", encoding="utf-8")
else:
    (wt / "src/b.py").write_text("B=1\n", encoding="utf-8")

rf.parent.mkdir(parents=True, exist_ok=True)
rf.write_text(json.dumps({
    "delivery_type": "implement",
    "task_id": tid,
    "owner": owner,
    "epoch": epoch,
    "base_sha": base_sha,
    "verdict": "READY_FOR_REVIEW",
    "summary": f"implemented {tid}",
}, indent=2) + "\n", encoding="utf-8")
""",
        encoding="utf-8",
    )
    worker.chmod(0o755)
    env = dict(os.environ)
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {worker}"

    proc = subprocess.run(
        ["sh", str(repo / ".agents/scripts/forge-loop.sh"), "--parallel", "--max-workers", "2", "--max-rounds", "1", "--sleep", "0", "--owner", "dirty-driver"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "PARALLEL_BATCH_DONE ok=1 fail=1" in proc.stdout, proc.stdout
    assert "PARALLEL_UNIT_PRESERVED unit=G1/T2" in proc.stdout and "reason=reverify_dirty_worktree" in proc.stdout, proc.stdout

    remote_tree = _git(repo, "ls-tree", "-r", "--name-only", "origin/dev/auto-dev").splitlines()
    assert "build-output.log" not in remote_tree, remote_tree
    assert "A=1" in _git(repo, "show", "origin/dev/auto-dev:src/a.py")

    refs = _git(repo, "for-each-ref", "--format=%(refname)", "refs/forge/preserved/G1/").splitlines()
    assert any("T2-e" in r for r in refs), refs
    remote_coord = json.loads(_git(repo, "show", "origin/dev/auto-dev:.agents/coordination.json"))
    active_leases = {k: v for k, v in (remote_coord.get("leases") or {}).items() if v.get("state") == "ACTIVE"}
    assert active_leases == {}, active_leases
    assert list((repo / ".tmp").glob("wt-worker-*")) == []
