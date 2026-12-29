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
