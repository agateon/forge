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
    """Create a real Git repo with neutral main `M`, verified accepted candidate `C`, and real projection `P`."""
    import hashlib
    import proto
    from forge_lib import coordination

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

    # Create Goal branch dev/goal/<goal_id> with full Forge protocol files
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

    # Even without projection_ref, auto-resolved projection must fail closed on squash.
    res_cand = branch_ops.verify_landed_delivery(
        repo,
        goal_id=str(fx["goal_id"]),
        base_ref="main",
        candidate_ref=str(fx["candidate_sha"]),
    )
    assert res_cand["ok"] is False
    assert res_cand["code"] == "PROJECTION_NOT_ANCESTOR"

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
    fx_ok = _init_repo_with_projection(tmp_path / "ok_case", "W526O1")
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
    fx_bad = _init_repo_with_projection(tmp_path / "bad_case", "W526B1")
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


# contract: W526-C2
def test_w526_c2_real_shell_side_effect_order_counterexample(tmp_path: Path) -> None:
    from forge_lib import auto_exec  # noqa: E402

    d1 = tmp_path / "run_touch_then_test"
    d1.mkdir()
    p1 = subprocess.run("touch readiness.txt && test -f readiness.txt", shell=True, cwd=d1, check=False)
    assert p1.returncode == 0

    d2 = tmp_path / "run_test_then_touch"
    d2.mkdir()
    p2 = subprocess.run("test -f readiness.txt && touch readiness.txt", shell=True, cwd=d2, check=False)
    assert p2.returncode != 0

    assert auto_exec.verify_cmd_subsumes(
        "touch readiness.txt && test -f readiness.txt",
        "test -f readiness.txt && touch readiness.txt",
    ) is False
    assert auto_exec.verify_cmd_subsumes(
        "touch readiness.txt && test -f readiness.txt",
        "test -f readiness.txt",
    ) is False


# contract: W526-C2
def test_w526_c2_verify_cmd_subsumes_counterexamples_and_positives() -> None:
    from forge_lib import auto_exec  # noqa: E402

    # Rejected counterexamples (cwd, order, gapped, repeat, env, arbitrary script)
    assert auto_exec.verify_cmd_subsumes("cd alpha && python3 -m unittest", "python3 -m unittest") is False
    assert auto_exec.verify_cmd_subsumes("pytest a && pytest b && pytest c", "pytest a && pytest c") is False
    assert auto_exec.verify_cmd_subsumes("pytest a && pytest b", "pytest b && pytest a") is False
    assert auto_exec.verify_cmd_subsumes("pytest a && pytest a", "pytest a && pytest a && pytest a") is False
    assert auto_exec.verify_cmd_subsumes("FOO=1 && pytest", "pytest") is False
    assert auto_exec.verify_cmd_subsumes("python3 setup_fixture.py && pytest", "pytest") is False

    # Strict verbatim identity: even contiguous slices are rejected (W527-C2)
    assert auto_exec.verify_cmd_subsumes("pytest a && pytest b && pytest c", "pytest a && pytest b") is False
    assert auto_exec.verify_cmd_subsumes("pytest a && pytest b && pytest c", "pytest b") is False
    assert auto_exec.verify_cmd_subsumes("pytest a && pytest b && pytest c", "pytest a && pytest b && pytest c") is True


# contract: W526-C2, W527-C2
def test_w526_c2_deduplicate_verify_cmds_preserves_stateful_cwd_commands() -> None:
    from forge_lib import init_goal_ops  # noqa: E402

    assert not hasattr(init_goal_ops, "deduplicate_verify_cmds")


# contract: W526-C2
def test_w526_c2_release_gate_rejects_stale_task_with_non_equivalent_t998_receipt(tmp_path: Path) -> None:
    import hashlib  # noqa: E402
    import proto as proto_mod  # noqa: E402

    repo = tmp_path / "rel_gate_repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")

    goal_id = "G1"
    goal_dir = repo / ".agents" / "goals" / goal_id
    ev_dir = goal_dir / "evidence"
    ev_dir.mkdir(parents=True)

    coord = {
        "schema_version": 1,
        "fencing_token": 1,
        "active_goals": {goal_id: {"status": "ACTIVE"}},
        "leases": {},
    }
    (repo / ".agents" / "coordination.json").write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")

    # Stale task T101 expects reversed side-effect order; T998 runs touch-then-test.
    tasks_yaml = (
        f"goal_id: {goal_id}\n"
        "tasks:\n"
        "  - id: T101\n"
        "    title: Stale side-effect task\n"
        "    status: DONE\n"
        "    clauses: [G1-C1]\n"
        "    write_scope: [app.py]\n"
        "    verify_cmd: \"test -f readiness.txt && touch readiness.txt\"\n"
        "  - id: T998\n"
        "    title: Full verification\n"
        "    status: DONE\n"
        "    clauses: [G1-C1]\n"
        "    write_scope: []\n"
        "    verify_cmd: \"touch readiness.txt && test -f readiness.txt\"\n"
    )
    (goal_dir / "TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    acceptance = {
        "schema_version": 1,
        "goal_id": goal_id,
        "obligations": {
            "G1-C1": {
                "criterion": "Readiness order holds",
                "applicability": "REQUIRED",
                "environment": "TARGET",
                "independent": False,
            }
        },
    }
    (goal_dir / "ACCEPTANCE.json").write_text(json.dumps(acceptance, indent=2) + "\n", encoding="utf-8")
    (goal_dir / "GOAL.md").write_text(f"# Goal {goal_id}\n\n- **G1-C1**: Readiness order holds.\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "v1 baseline")
    stale_sha = _git(repo, "rev-parse", "HEAD")

    # Modify product file so T101's digest is STALE relative to candidate.
    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "v2 product change")
    candidate_sha = _git(repo, "rev-parse", "HEAD")

    stale_digest = proto_mod.branch_ops.compute_product_tree_digest(repo, stale_sha)
    cand_digest = proto_mod.branch_ops.compute_product_tree_digest(repo, candidate_sha)
    assert stale_digest != cand_digest

    def _write_receipt(tid: str, cmd: str, head_sha: str, digest: str) -> None:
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
        canonical = json.dumps({k: v for k, v in rec.items() if k != "receipt_sha256"}, sort_keys=True, separators=(",", ":")).encode("utf-8")
        rec["receipt_sha256"] = hashlib.sha256(canonical).hexdigest()
        (ev_dir / f"verify-{tid}.json").write_text(json.dumps(rec, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    _write_receipt("T101", "test -f readiness.txt && touch readiness.txt", stale_sha, stale_digest)
    _write_receipt("T998", "touch readiness.txt && test -f readiness.txt", candidate_sha, cand_digest)

    obs_path = ev_dir / "obs.txt"
    obs_path.write_text("observed\n", encoding="utf-8")
    rel_obj = {
        "schema_version": 1,
        "goal_id": goal_id,
        "verdict": "PASS",
        "candidate": candidate_sha,
        "results": {
            "G1-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "test",
                "observation": "checked",
                "verifier": "verifier-1",
                "artifact": f".agents/goals/{goal_id}/evidence/obs.txt",
                "sha256": hashlib.sha256(obs_path.read_bytes()).hexdigest(),
            }
        },
    }
    (goal_dir / "RELEASE.json").write_text(json.dumps(rel_obj, indent=2) + "\n", encoding="utf-8")

    errors = proto_mod.check_release(repo, goal_id, require_verify_proof=True)
    assert any("T101" in e for e in errors), f"Expected stale T101 rejection, got: {errors}"


# contract: W526-C3
def test_w526_c3_forge_install_full_and_nondestructive_upgrade(tmp_path: Path) -> None:
    import os  # noqa: E402

    host = tmp_path / "host_repo"
    host.mkdir()
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    src_dir = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_dir

    # Fresh full onboarding
    p1 = subprocess.run(
        [sys.executable, "-m", "agateon_forge", "install", "--mode", "vendored", "--repo-root", str(host), "--json"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    r1 = json.loads(p1.stdout)
    assert r1["ok"] is True
    assert r1["mode"] == "full"
    assert r1["runtime_assets_count"] == len(json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))["runtime_assets"])
    assert r1["config_initialized"] is True
    assert r1["playbook_initialized"] is True
    for rel in (
        "AGENTS.md",
        "CLAUDE.md",
        ".agents/PLAYBOOK.md",
        ".agents/config.json",
        ".agents/skills/autodev-protocol/SKILL.md",
        ".agents/controller-version.json",
        ".agents/forge-install.json",
    ):
        assert (host / rel).is_file(), f"Missing {rel}"

    # Customize user-owned files and re-run forge install (upgrade)
    agents_custom = "# My Project Rules\nKeep Foo fast.\n\n" + (host / "AGENTS.md").read_text(encoding="utf-8")
    claude_custom = "# Claude Notes\nUse strict typing.\n"
    playbook_custom = "# Custom Playbook\n- Stack: Rust\n"
    cfg_custom = {"schema_version": 1, "project_name": "custom-host", "custom_flag": True}
    (host / "AGENTS.md").write_text(agents_custom, encoding="utf-8")
    (host / "CLAUDE.md").write_text(claude_custom, encoding="utf-8")
    (host / ".agents" / "PLAYBOOK.md").write_text(playbook_custom, encoding="utf-8")
    (host / ".agents" / "config.json").write_text(json.dumps(cfg_custom, indent=2) + "\n", encoding="utf-8")

    p2 = subprocess.run(
        [sys.executable, "-m", "agateon_forge", "install", "--mode", "vendored", "--repo-root", str(host), "--json"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    r2 = json.loads(p2.stdout)
    assert r2["ok"] is True
    assert r2["mode"] == "full"
    assert r2["config_initialized"] is False
    assert r2["playbook_initialized"] is False
    assert set(r2["preserved_existing"]) >= {"AGENTS.md", "CLAUDE.md", ".agents/PLAYBOOK.md", ".agents/config.json"}
    assert "Keep Foo fast." in (host / "AGENTS.md").read_text(encoding="utf-8")
    assert "Use strict typing." in (host / "CLAUDE.md").read_text(encoding="utf-8")
    assert "<!-- FORGE:BEGIN -->" in (host / "CLAUDE.md").read_text(encoding="utf-8")
    assert (host / ".agents" / "PLAYBOOK.md").read_text(encoding="utf-8") == playbook_custom
    assert json.loads((host / ".agents" / "config.json").read_text(encoding="utf-8")) == cfg_custom


# contract: W526-C3
def test_w526_c3_forge_init_runtime_only_reports_missing_entrypoints(tmp_path: Path) -> None:
    import os  # noqa: E402

    host = tmp_path / "rt_only_repo"
    host.mkdir()
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    src_dir = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_dir

    p = subprocess.run(
        [sys.executable, "-m", "agateon_forge", "init", "runtime", "--repo-root", str(host), "--json"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    rec = json.loads(p.stdout)
    assert rec["ok"] is True
    assert rec["mode"] == "runtime_only"
    assert rec["runtime_assets_count"] == len(json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))["runtime_assets"])
    assert rec["missing_host_entrypoints"] == ["AGENTS.md", "CLAUDE.md", ".agents/PLAYBOOK.md", ".agents/config.json"]
    assert rec["next_steps"] and "forge install" in rec["next_steps"][0]
    for missing in rec["missing_host_entrypoints"]:
        assert not (host / missing).exists()


# contract: W526-C3
def test_w526_c3_docs_distinguish_v0524_from_unreleased_main_source() -> None:
    current_ver = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    for rel in ("README.md", "README.zh-CN.md", "docs/ADOPTION-GUIDE.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "git+https://github.com/agateon/forge.git" in text, f"{rel} missing source install path"
        assert "releases/download/v0.5.24/agateon_forge-0.5.24-py3-none-any.whl\n  forge install" not in text
        assert "releases/download/v0.5.24/agateon_forge-0.5.24-py3-none-any.whl\n   forge install" not in text
        assert "forge install" in text
        assert "forge init runtime" in text
        assert f"v{current_ver}" in text


