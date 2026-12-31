"""Unit tests for V6B1-C3 & V6B1R1-C1/C2: Unified user entrypoint (forge run) and authoritative control surface."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "src"))

from agateon_forge import cli as forge_cli  # noqa: E402
from forge_lib import coordination, user_control  # noqa: E402


def _init_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "demo_repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "dev/auto-dev"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return repo


def test_run_without_active_goal_or_prompt_returns_honest_nonzero(tmp_path: Path) -> None:
    # contract: V6B1-C3
    # contract: V6B1R1-C1
    repo = _init_git_repo(tmp_path)
    res = user_control.run_user_goal(repo, dry_run=True)
    assert res["ok"] is False
    assert res["status"] == "NO_ACTIVE_GOAL"
    assert res["exit_code"] != 0

    st = user_control.get_user_status(repo)
    assert st["ok"] is False
    assert st["status"] == "NO_ACTIVE_GOAL"


def test_run_uses_continuous_driver_managed_target_repo_loop_and_init_goal(tmp_path: Path) -> None:
    # contract: V6B1R1-C1
    repo = _init_git_repo(tmp_path)
    res = user_control.run_user_goal(
        repo,
        prompt="Build a fast CLI calculator with unit tests",
        goal_id="GDEMO1",
        dry_run=True,
    )
    assert res["ok"] is True
    assert res["bootstrapped"] is True
    assert res["goal_id"] == "GDEMO1"
    cmd = res["command"]
    assert "--once" not in cmd
    assert "--driver-managed" in cmd
    assert "--repo-root" in cmd
    assert str(repo) in cmd
    assert (repo / ".agents" / ".gitattributes").is_file()
    assert (repo / ".agents" / "goals" / "GDEMO1" / "ACCEPTANCE.json").is_file()
    intent = json.loads((repo / ".agents" / "goals" / "GDEMO1" / "INTENT.json").read_text(encoding="utf-8"))
    assert "CLI calculator" in intent["original_intent"]
    assert intent["goal_revision"] == 1

    # Second repo: --input file + --sensitive must never leak raw secret into Git
    repo2 = _init_git_repo(tmp_path / "r2")
    spec = repo2 / ".tmp" / "secret_spec.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("TOP_SECRET_API_KEY_99999 build internal tool", encoding="utf-8")
    res2 = user_control.run_user_goal(
        repo2,
        input_file=str(spec),
        goal_id="GSEC1",
        sensitive=True,
        dry_run=True,
    )
    assert res2["ok"] is True
    intent2 = json.loads((repo2 / ".agents" / "goals" / "GSEC1" / "INTENT.json").read_text(encoding="utf-8"))
    goal_md2 = (repo2 / ".agents" / "goals" / "GSEC1" / "GOAL.md").read_text(encoding="utf-8")
    assert "TOP_SECRET_API_KEY_99999" not in intent2["original_intent"]
    assert "TOP_SECRET_API_KEY_99999" not in goal_md2
    assert intent2["sensitive"] is True
    assert intent2["controlled_ref"] == "input-file:secret_spec.md"


def test_p0_1_exit_zero_without_goal_completion_never_reports_completed_or_running_detached(tmp_path: Path) -> None:
    """Reproduces tbs6v3 P0-1: no-op exit 0 runner must NOT report COMPLETED or RUNNING_DETACHED."""
    repo = _init_git_repo(tmp_path)
    boot = user_control.run_user_goal(repo, prompt="Test honest completion", goal_id="GHONEST1", dry_run=True)
    assert boot["ok"] is True

    # Foreground no-op exit 0 while Goal is still ACTIVE -> INCOMPLETE (exit 2), NEVER COMPLETED
    fg_noop = user_control.run_user_goal(
        repo,
        runner_cmd=[sys.executable, "-c", "print('noop done')"],
    )
    assert fg_noop["ok"] is False
    assert fg_noop["status"] == "INCOMPLETE"
    assert fg_noop["exit_code"] == 2
    assert fg_noop["authoritative_goal_status"] == "ACTIVE"

    # Detached no-op exit 0 while Goal is still ACTIVE -> DETACHED_EXITED_INCOMPLETE, NEVER RUNNING_DETACHED
    bg_noop = user_control.run_user_goal(
        repo,
        detach=True,
        runner_cmd=[sys.executable, "-c", "pass"],
    )
    assert bg_noop["ok"] is False
    assert bg_noop["status"] == "DETACHED_EXITED_INCOMPLETE"
    assert bg_noop["exit_code"] == 2

    # Foreground WAIT output -> WAIT_OR_NO_PROGRESS (exit 2)
    fg_wait = user_control.run_user_goal(
        repo,
        runner_cmd=[sys.executable, "-c", 'print(\'{"action": "WAIT"}\')'],
    )
    assert fg_wait["ok"] is False
    assert fg_wait["status"] == "WAIT_OR_NO_PROGRESS"
    assert fg_wait["exit_code"] == 2


def test_p0_2_pause_blocks_project_decide_resume_is_ready_and_conflict_goal_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reproduces all 4 probes from tbs6v3 P0-2."""
    # contract: V6B1R1-C2
    repo = _init_git_repo(tmp_path)
    rc_run = forge_cli.main([
        "--repo-root", str(repo),
        "run", "Primary goal probe", "--goal-id", "GPROBE1", "--dry-run", "--json",
    ])
    assert rc_run == 0
    _ = json.loads(capsys.readouterr().out)

    # Probe 4: Conflicting ACTIVE Goal on same branch MUST be rejected even under --dry-run
    rc_conflict = forge_cli.main([
        "--repo-root", str(repo),
        "run", "Second conflicting goal", "--goal-id", "GOTHER1", "--dry-run", "--json",
    ])
    assert rc_conflict == 2
    out_conflict = json.loads(capsys.readouterr().out)
    assert out_conflict["ok"] is False
    assert out_conflict["status"] == "ACTIVE_GOAL_CONFLICT"
    coord_after_conflict = coordination.load_coordination(repo)
    assert "GOTHER1" not in coord_after_conflict["active_goals"]
    assert list(coord_after_conflict["active_goals"].keys()) == ["GPROBE1"]

    # Probe 1 + 2: Pause updates authoritative coordination.json -> PAUSED, so project-decide MUST NOT claim T001
    rc_pause = forge_cli.main(["--repo-root", str(repo), "pause", "--reason", "user takeover", "--json"])
    assert rc_pause == 0
    out_pause = json.loads(capsys.readouterr().out)
    assert out_pause["status"] == "PAUSED"
    assert out_pause["authoritative_goal_status"] == "PAUSED"
    assert out_pause["native_git_takeover_ready"] is True

    coord_paused = coordination.load_coordination(repo)
    assert coord_paused["active_goals"]["GPROBE1"]["status"] == "PAUSED"

    rc_pd = forge_cli.main(["--repo-root", str(repo), "proto", "project-decide", "--json"])
    assert rc_pd == 0
    pd_out = json.loads(capsys.readouterr().out)
    assert pd_out.get("decision") != "CLAIM"
    assert pd_out.get("project_action") != "EXECUTE_SLICE"

    # Clean pause -> resume with zero manual user edits must NOT report manual_changes_detected
    rc_clean_res = forge_cli.main(["--repo-root", str(repo), "resume", "--json"])
    assert rc_clean_res == 0
    out_clean_res = json.loads(capsys.readouterr().out)
    assert out_clean_res["status"] == "READY"
    assert out_clean_res["manual_changes_detected"] is False
    assert out_clean_res["dirty_files"] == []
    assert forge_cli.main(["--repo-root", str(repo), "pause", "--reason", "second pause", "--json"]) == 0
    _ = capsys.readouterr()

    # Manual Git commit + uncommitted edit during pause
    (repo / "manual.txt").write_text("user commit\n", encoding="utf-8")
    subprocess.run(["git", "add", "manual.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "manual user fix"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo modified\n", encoding="utf-8")

    # Probe 3: Resume returns READY (never fake RUNNING without an active process/lease)
    rc_resume = forge_cli.main(["--repo-root", str(repo), "resume", "--json"])
    assert rc_resume == 0
    out_resume = json.loads(capsys.readouterr().out)
    assert out_resume["status"] == "READY"
    assert out_resume["authoritative_goal_status"] == "ACTIVE"
    assert out_resume["manual_changes_detected"] is True
    assert out_resume["stale_evidence_flag"] is True
    assert len(out_resume["commits_since_pause"]) == 1
    assert "README.md" in out_resume["dirty_files"]

    # Status when idle with no active lease/detached PID MUST report READY, not RUNNING
    rc_st = forge_cli.main(["--repo-root", str(repo), "status", "--json"])
    assert rc_st == 0
    out_st = json.loads(capsys.readouterr().out)
    assert out_st["status"] == "READY"
    assert out_st["authoritative_goal_status"] == "ACTIVE"


def test_detach_pause_fencing_tree_termination_and_dead_child_detection(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    res = user_control.run_user_goal(
        repo,
        prompt="Long running detached goal",
        goal_id="GDET1",
        detach=True,
        runner_cmd=[sys.executable, "-c", "import time; time.sleep(30)"],
    )
    assert res["ok"] is True
    assert res["status"] == "RUNNING_DETACHED"
    pid = res["pid"]
    assert isinstance(pid, int) and pid > 0

    st_live = user_control.get_user_status(repo)
    assert st_live["ok"] is True
    assert st_live["status"] == "RUNNING_DETACHED"
    assert st_live["detached"]["alive"] is True

    # Duplicate launch while detached runner is live must be rejected
    dup = user_control.run_user_goal(
        repo,
        detach=True,
        runner_cmd=[sys.executable, "-c", "import time; time.sleep(5)"],
    )
    assert dup["ok"] is False
    assert dup["status"] == "DETACHED_ALREADY_RUNNING"

    # Pause must fence leases, increment fencing_token, and terminate detached subprocess
    paused = user_control.pause_or_stop_goal(repo, mode="pause", reason="manual edit")
    assert paused["ok"] is True
    assert paused["status"] == "PAUSED"
    assert paused["fencing_token"] >= 1
    assert paused["process_termination"]["status"] in ("terminated", "already_exited")
    assert paused["native_git_takeover_ready"] is True

    time.sleep(0.1)
    assert user_control._is_pid_alive(pid) is False

    # Simulate dead detached process while Goal is ACTIVE
    resumed = user_control.resume_goal(repo)
    assert resumed["ok"] is True
    assert resumed["status"] == "READY"
    det_meta_p = user_control.detached_meta_path(repo, "GDET1")
    det_meta_p.parent.mkdir(parents=True, exist_ok=True)
    det_meta_p.write_text(json.dumps({"goal_id": "GDET1", "pid": 999999, "log_file": ".tmp/dead.log"}), encoding="utf-8")
    st_dead = user_control.get_user_status(repo)
    assert st_dead["ok"] is False
    assert st_dead["status"] == "DETACHED_DEAD"
    assert st_dead["detached"]["alive"] is False


def test_rework_p1_driver_wait_markers_and_failed_termination_honesty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path)
    user_control.run_user_goal(repo, prompt="Regression test", goal_id="GREG1", dry_run=True)

    for out_str in ('[forge:driver] STOP WAIT_FOR_WORK', '{"decision": "WAIT", "code": "WAITING_ON_DEPENDENCIES_OR_LEASES"}'):
        res = user_control.run_user_goal(
            repo,
            runner_cmd=[sys.executable, "-c", f"print({out_str!r})"],
        )
        assert res["ok"] is False
        assert res["status"] == "WAIT_OR_NO_PROGRESS"
        assert res["exit_code"] == 2

    det_p = user_control.detached_meta_path(repo, "GREG1")
    det_p.parent.mkdir(parents=True, exist_ok=True)
    det_p.write_text(json.dumps({"goal_id": "GREG1", "pid": 424242}), encoding="utf-8")
    monkeypatch.setattr(user_control, "_terminate_process_tree", lambda pid, pgid=None: {"status": "error", "pid": pid, "error": "EPERM"})
    monkeypatch.setattr(user_control, "_is_pid_alive", lambda pid: True)
    paused = user_control.pause_or_stop_goal(repo, mode="pause", reason="test failure")
    assert paused["ok"] is False
    assert paused["native_git_takeover_ready"] is False
    assert paused["status"] == "PAUSED_INCOMPLETE"
    assert "error" in paused


def _init_bare_and_two_nodes(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create a bare origin remote and two clones (node_a, node_b) on dev/auto-dev."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    seed_wrap = tmp_path / "seed_wrap"
    seed_wrap.mkdir()
    seed = _init_git_repo(seed_wrap)
    subprocess.run(["git", "checkout", "-B", "dev/auto-dev"], cwd=seed, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=seed, check=True, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", "dev/auto-dev"], cwd=seed, check=True, capture_output=True)

    node_a = tmp_path / "node_a"
    node_b = tmp_path / "node_b"
    for node in (node_a, node_b):
        subprocess.run(
            ["git", "clone", "-b", "dev/auto-dev", str(bare), str(node)],
            check=True,
            capture_output=True,
        )
        subprocess.run(["git", "config", "user.email", "forge@test.local"], cwd=node, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Forge Test"], cwd=node, check=True, capture_output=True)
    return bare, node_a, node_b


def test_v6b1r2_remote_bootstrap_pushes_and_unblocks_loop_sync(tmp_path: Path) -> None:
    # contract: V6B1R2-C1
    """One-click forge run bootstrap pushes via Git CAS so loop_helpers.sync_integration succeeds and node_b sees the Goal."""
    from forge_lib import loop_helpers

    bare, node_a, node_b = _init_bare_and_two_nodes(tmp_path)

    res = user_control.run_user_goal(
        node_a,
        prompt="Build a CLI calculator with add and divide",
        goal_id="GREM1",
        dry_run=True,
    )
    assert res["ok"] is True
    assert res["bootstrapped"] is True
    assert res["remote_synced"] is True
    assert res["bootstrap_commit_sha"]

    # Remote origin/dev/auto-dev matches local HEAD and forge-loop sync_integration passes!
    remote_head = subprocess.run(
        ["git", "rev-parse", "refs/heads/dev/auto-dev"],
        cwd=bare,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert remote_head == res["bootstrap_commit_sha"]
    assert loop_helpers.sync_integration(node_a) is True

    # Node B immediately sees GREM1 on origin and blocks conflicting second Goal
    conflict = user_control.run_user_goal(
        node_b,
        prompt="Conflicting second goal on same branch",
        goal_id="GREM2",
        dry_run=True,
    )
    assert conflict["ok"] is False
    assert conflict["status"] == "ACTIVE_GOAL_CONFLICT"
    assert conflict["goal_id"] == "GREM1"


def test_v6b1r2_remote_bootstrap_rolls_back_on_cas_rejection(tmp_path: Path) -> None:
    """If origin advances concurrently before bootstrap push, _bootstrap_autonomous_goal fails closed and rolls back."""
    _, node_a, node_b = _init_bare_and_two_nodes(tmp_path)

    # Node B advances origin/dev/auto-dev
    (node_b / "other.txt").write_text("concurrent change\n", encoding="utf-8")
    subprocess.run(["git", "add", "other.txt"], cwd=node_b, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "chore: concurrent commit"], cwd=node_b, check=True, capture_output=True)
    subprocess.run(["git", "push", "origin", "dev/auto-dev"], cwd=node_b, check=True, capture_output=True)

    # Uncommitted user edit on node_a must NEVER be clobbered when remote CAS bootstrap is rejected
    (node_a / "README.md").write_text("LOCAL UNCOMMITTED USER EDIT\n", encoding="utf-8")
    pre_head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=node_a, capture_output=True, text=True, check=True
    ).stdout.strip()

    with pytest.raises(RuntimeError, match="Failed to push initialized Goal"):
        user_control._bootstrap_autonomous_goal(
            node_a,
            raw_intent="Stale node bootstrap should fail closed",
            goal_id="GSTALE1",
        )

    post_head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=node_a, capture_output=True, text=True, check=True
    ).stdout.strip()
    assert post_head == pre_head
    assert (node_a / "README.md").read_text(encoding="utf-8") == "LOCAL UNCOMMITTED USER EDIT\n"
    assert not (node_a / ".agents" / "goals" / "GSTALE1").exists()


def test_v6b1r2_cross_node_pause_revise_resume_and_stale_interception(tmp_path: Path) -> None:
    """Cross-node pause, revise, and resume push via Git CAS and deterministically constrain node_a."""
    from forge_lib import coordination_integration, coordination_leases, intent_control

    _, node_a, node_b = _init_bare_and_two_nodes(tmp_path)

    # 1. Node A initializes Goal GREM3 and pushes via Git CAS
    boot = user_control.run_user_goal(
        node_a,
        prompt="Build calculator module",
        goal_id="GREM3",
        dry_run=True,
    )
    assert boot["ok"] is True and boot["remote_synced"] is True

    # 2. Node A claims T000 against origin
    claim_a = coordination_leases.claim_work_unit(
        node_a,
        goal_id="GREM3",
        task_id="T000",
        owner="worker-a",
        remote="origin",
        branch="dev/auto-dev",
    )
    assert claim_a["ok"] is True
    lease_epoch = int(claim_a["lease_epoch"])

    # 3. Node B (without manual git pull) pauses GREM3 via Git CAS -> revokes node_a lease on origin
    p_res = user_control.pause_or_stop_goal(node_b, mode="pause", reason="cross-node hold")
    assert p_res["ok"] is True
    assert p_res["status"] == "PAUSED"
    assert p_res["remote_synced"] is True
    assert "GREM3/T000" in p_res["released_leases"]

    # 4. Node A sees PAUSED via get_user_status, cannot claim, and cannot integrate its revoked lease
    st_a = user_control.get_user_status(node_a)
    assert st_a["status"] == "PAUSED"
    assert st_a["authoritative_goal_status"] == "PAUSED"

    claim_blocked = coordination_leases.claim_work_unit(
        node_a,
        goal_id="GREM3",
        task_id="T000",
        owner="worker-a2",
        remote="origin",
        branch="dev/auto-dev",
    )
    assert claim_blocked["ok"] is False
    assert claim_blocked["code"] == "GOAL_PAUSED"

    integ_blocked = coordination_integration.integrate_work_unit(
        node_a,
        goal_id="GREM3",
        task_id="T000",
        owner="worker-a",
        lease_epoch=lease_epoch,
        tx_id="tx-stale-pause",
        remote="origin",
        branch="dev/auto-dev",
    )
    assert integ_blocked["ok"] is False
    assert integ_blocked["code"] == "LEASE_NOT_INTEGRATABLE"

    # 5. Node B revises GREM3 via Git CAS -> bumps goal_revision to 2 on origin
    rev_res = user_control.revise_user_goal(
        node_b,
        correction="Require division-by-zero ValueError handling in T101",
        affected_tasks=["T101"],
    )
    assert rev_res["ok"] is True
    assert rev_res["remote_synced"] is True
    assert rev_res["goal_revision"] == 2

    # Node A syncs and rejects stale revision 1
    st_a2 = user_control.get_user_status(node_a)
    assert st_a2["goal_revision"] == 2
    rev_ok, _, rev_meta = intent_control.check_revision_currency(
        node_a, "GREM3", claimed_revision=1, require_explicit=True
    )
    assert rev_ok is False
    assert rev_meta["error_code"] == "STALE_GOAL_REVISION"

    # 6. Node B resumes GREM3 via Git CAS -> Node A can claim again cleanly
    res_b = user_control.resume_goal(node_b)
    assert res_b["ok"] is True
    assert res_b["remote_synced"] is True
    assert res_b["status"] == "READY"
    assert res_b["authoritative_goal_status"] == "ACTIVE"
    # Forge's own pause/revise control commits must NOT be misclassified as manual user changes
    assert res_b["manual_changes_detected"] is False
    assert res_b["commits_since_pause"] == []

    claim_after = coordination_leases.claim_work_unit(
        node_a,
        goal_id="GREM3",
        task_id="T000",
        owner="worker-a-resumed",
        remote="origin",
        branch="dev/auto-dev",
    )
    assert claim_after["ok"] is True
    assert (claim_after.get("lease") or {}).get("claimed_goal_revision") == 2


def test_v6b1r2_remote_manual_commit_during_pause_detected_by_stale_node_resume(tmp_path: Path) -> None:
    """Manual commit pushed to origin on node_a during pause is detected by resume_goal on stale node_b."""
    _, node_a, node_b = _init_bare_and_two_nodes(tmp_path)
    boot = user_control.run_user_goal(node_a, prompt="Test remote resume detection", goal_id="GREM4", dry_run=True)
    assert boot["ok"] is True and boot["remote_synced"] is True

    p_res = user_control.pause_or_stop_goal(node_b, mode="pause", reason="takeover")
    assert p_res["ok"] is True and p_res["remote_synced"] is True

    # Node A pulls pause commit and pushes a manual user commit to origin
    subprocess.run(["git", "pull", "--ff-only", "origin", "dev/auto-dev"], cwd=node_a, check=True, capture_output=True)
    (node_a / "hotfix.txt").write_text("manual hotfix\n", encoding="utf-8")
    subprocess.run(["git", "add", "hotfix.txt"], cwd=node_a, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "fix: manual hotfix during pause"], cwd=node_a, check=True, capture_output=True)
    subprocess.run(["git", "push", "origin", "dev/auto-dev"], cwd=node_a, check=True, capture_output=True)

    # Node B (WITHOUT manual git pull) calls resume_goal -> must detect manual commit at origin tip
    res_b = user_control.resume_goal(node_b)
    assert res_b["ok"] is True and res_b["remote_synced"] is True
    assert res_b["manual_changes_detected"] is True
    assert res_b["stale_evidence_flag"] is True
    assert any("manual hotfix" in line for line in res_b["commits_since_pause"])


def test_v6b1r2_dedicated_goal_branch_blocks_foreign_goal_bootstrap(tmp_path: Path) -> None:
    """Remote bootstrap on dev/goal/G1 must fail closed when attempting to bootstrap foreign Goal G2."""
    bare = tmp_path / "origin_ded.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    seed_wrap = tmp_path / "seed_ded"
    seed_wrap.mkdir()
    seed = _init_git_repo(seed_wrap)
    subprocess.run(["git", "checkout", "-B", "dev/goal/G1"], cwd=seed, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=seed, check=True, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", "dev/goal/G1"], cwd=seed, check=True, capture_output=True)

    clone = tmp_path / "node_ded"
    subprocess.run(["git", "clone", "-b", "dev/goal/G1", str(bare), str(clone)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "forge@test.local"], cwd=clone, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Forge Test"], cwd=clone, check=True, capture_output=True)

    res = user_control.run_user_goal(clone, prompt="Wrong goal on dedicated branch", goal_id="G2", dry_run=True)
    assert res["ok"] is False
    assert res["status"] == "INIT_GOAL_FAILED"
    assert "bound to 'G1'" in res["error"]
