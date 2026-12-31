"""Unit tests for V6B1-C3: Unified user entrypoint (forge run) and control surface (M1 + M2)."""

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
from forge_lib import user_control  # noqa: E402


def _init_git_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "demo_repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return repo


def test_run_without_active_goal_or_prompt_returns_honest_nonzero(tmp_path: Path) -> None:
    # contract: V6B1-C3
    repo = _init_git_repo(tmp_path)
    res = user_control.run_user_goal(repo, dry_run=True)
    assert res["ok"] is False
    assert res["status"] == "NO_ACTIVE_GOAL"
    assert res["exit_code"] != 0

    st = user_control.get_user_status(repo)
    assert st["ok"] is False
    assert st["status"] == "NO_ACTIVE_GOAL"


def test_run_autonomously_bootstraps_from_prompt_and_input_file_with_sensitive_guard(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    res = user_control.run_user_goal(
        repo,
        prompt="Build a fast CLI calculator with unit tests",
        goal_id="G_DEMO1",
        dry_run=True,
    )
    assert res["ok"] is True
    assert res["bootstrapped"] is True
    assert res["goal_id"] == "G_DEMO1"
    assert (repo / ".agents" / ".gitattributes").is_file()
    intent = json.loads((repo / ".agents" / "goals" / "G_DEMO1" / "INTENT.json").read_text(encoding="utf-8"))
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
        goal_id="G_SEC1",
        sensitive=True,
        dry_run=True,
    )
    assert res2["ok"] is True
    intent2 = json.loads((repo2 / ".agents" / "goals" / "G_SEC1" / "INTENT.json").read_text(encoding="utf-8"))
    goal_md2 = (repo2 / ".agents" / "goals" / "G_SEC1" / "GOAL.md").read_text(encoding="utf-8")
    assert "TOP_SECRET_API_KEY_99999" not in intent2["original_intent"]
    assert "TOP_SECRET_API_KEY_99999" not in goal_md2
    assert intent2["sensitive"] is True
    assert intent2["controlled_ref"] == "input-file:secret_spec.md"


def test_foreground_honesty_rejects_wait_or_no_active_goal_as_success(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    boot = user_control.run_user_goal(repo, prompt="Test honesty", goal_id="G_HONEST", dry_run=True)
    assert boot["ok"] is True

    res = user_control.run_user_goal(
        repo,
        runner_cmd=[sys.executable, "-c", 'print(\'{"action": "WAIT"}\')'],
    )
    assert res["ok"] is False
    assert res["status"] == "WAIT_OR_NO_PROGRESS"
    assert res["exit_code"] == 2


def test_detach_pause_fencing_tree_termination_and_dead_child_detection(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    res = user_control.run_user_goal(
        repo,
        prompt="Long running detached goal",
        goal_id="G_DET1",
        detach=True,
        runner_cmd=[sys.executable, "-c", "import time; time.sleep(30)"],
    )
    assert res["ok"] is True
    assert res["status"] == "RUNNING_DETACHED"
    pid = res["pid"]
    assert isinstance(pid, int) and pid > 0

    st_live = user_control.get_user_status(repo)
    assert st_live["ok"] is True
    assert st_live["status"] == "RUNNING"
    assert st_live["detached"]["alive"] is True

    # Pause must fence leases, increment fencing_token, and terminate detached subprocess
    paused = user_control.pause_or_stop_goal(repo, mode="pause", reason="manual edit")
    assert paused["ok"] is True
    assert paused["status"] == "PAUSED"
    assert paused["fencing_token"] >= 1
    assert paused["process_termination"]["status"] in ("terminated", "already_exited")
    assert paused["native_git_takeover_ready"] is True

    time.sleep(0.1)
    assert user_control._is_pid_alive(pid) is False

    # Simulate dead detached process while state is RUNNING
    resumed = user_control.resume_goal(repo)
    assert resumed["ok"] is True
    det_meta_p = user_control.detached_meta_path(repo, "G_DET1")
    det_meta_p.parent.mkdir(parents=True, exist_ok=True)
    det_meta_p.write_text(json.dumps({"goal_id": "G_DET1", "pid": 999999, "log_file": ".tmp/dead.log"}), encoding="utf-8")
    st_dead = user_control.get_user_status(repo)
    assert st_dead["ok"] is False
    assert st_dead["status"] == "DETACHED_DEAD"
    assert st_dead["detached"]["alive"] is False


def test_pause_manual_git_takeover_resume_and_revise_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init_git_repo(tmp_path)
    rc_run = forge_cli.main([
        "--repo-root", str(repo),
        "run", "Implement feature X", "--goal-id", "G_TAKEOVER", "--dry-run", "--json",
    ])
    assert rc_run == 0
    out_run = json.loads(capsys.readouterr().out)
    assert out_run["goal_id"] == "G_TAKEOVER"

    rc_pause = forge_cli.main(["--repo-root", str(repo), "pause", "--reason", "user takeover", "--json"])
    assert rc_pause == 0
    out_pause = json.loads(capsys.readouterr().out)
    assert out_pause["status"] == "PAUSED"

    # Manual Git commit + uncommitted edit during pause
    (repo / "manual.txt").write_text("user commit\n", encoding="utf-8")
    subprocess.run(["git", "add", "manual.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "manual user fix"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo modified\n", encoding="utf-8")

    rc_resume = forge_cli.main(["--repo-root", str(repo), "resume", "--json"])
    assert rc_resume == 0
    out_resume = json.loads(capsys.readouterr().out)
    assert out_resume["status"] == "RUNNING"
    assert out_resume["manual_changes_detected"] is True
    assert out_resume["stale_evidence_flag"] is True
    assert len(out_resume["commits_since_pause"]) == 1
    assert "README.md" in out_resume["dirty_files"]

    # Revise through top-level CLI
    rc_rev = forge_cli.main([
        "--repo-root", str(repo),
        "revise", "Use JSON output by default", "--affected-task", "T101", "--json",
    ])
    assert rc_rev == 0
    out_rev = json.loads(capsys.readouterr().out)
    assert out_rev["goal_revision"] == 2
    assert out_rev["fencing_token"] >= 2

    rc_st = forge_cli.main(["--repo-root", str(repo), "status", "--json"])
    assert rc_st == 0
    out_st = json.loads(capsys.readouterr().out)
    assert out_st["goal_revision"] == 2
    assert out_st["status"] == "RUNNING"


def test_rework_p1_driver_wait_markers_and_failed_termination_honesty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path)
    user_control.run_user_goal(repo, prompt="Regression test", goal_id="G_REG1", dry_run=True)

    # Real driver STOP WAIT_FOR_WORK and JSON "decision": "WAIT" must never be reported COMPLETED
    for out_str in ('[forge:driver] STOP WAIT_FOR_WORK', '{"decision": "WAIT", "code": "WAITING_ON_DEPENDENCIES_OR_LEASES"}'):
        res = user_control.run_user_goal(
            repo,
            runner_cmd=[sys.executable, "-c", f"print({out_str!r})"],
        )
        assert res["ok"] is False
        assert res["status"] == "WAIT_OR_NO_PROGRESS"
        assert res["exit_code"] == 2

    # Failed process termination must report ok=False and native_git_takeover_ready=False
    det_p = user_control.detached_meta_path(repo, "G_REG1")
    det_p.parent.mkdir(parents=True, exist_ok=True)
    det_p.write_text(json.dumps({"goal_id": "G_REG1", "pid": 424242}), encoding="utf-8")
    monkeypatch.setattr(user_control, "_terminate_process_tree", lambda pid, pgid=None: {"status": "error", "pid": pid, "error": "EPERM"})
    monkeypatch.setattr(user_control, "_is_pid_alive", lambda pid: True)
    paused = user_control.pause_or_stop_goal(repo, mode="pause", reason="test failure")
    assert paused["ok"] is False
    assert paused["native_git_takeover_ready"] is False
    assert paused["status"] == "PAUSED_INCOMPLETE"
    assert "error" in paused
