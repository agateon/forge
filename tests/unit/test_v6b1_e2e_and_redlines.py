"""End-to-end integration and hard-redline tests for Forge v0.6.0-beta.1 (V6B1-C5: M5 + M7)."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "src"))

from agateon_forge import cli as forge_cli  # noqa: E402
from forge_lib import intent_control, session_telemetry, user_control  # noqa: E402


def test_hard_redlines_line_budget_skill_size_and_zero_runtime_deps() -> None:
    # contract: V6B1-C5
    # Redline 1: Every runtime/scripts/**/*.py <= 2,000 lines
    scripts_dir = REPO_ROOT / "runtime" / "scripts"
    py_files = sorted(scripts_dir.rglob("*.py"))
    assert len(py_files) > 10
    over_budget = []
    for pf in py_files:
        line_count = len(pf.read_text(encoding="utf-8").splitlines())
        if line_count > 2000:
            over_budget.append((pf.relative_to(REPO_ROOT).as_posix(), line_count))
    assert not over_budget, f"Scripts over 2000-line redline: {over_budget}"

    # Redline 2: SKILL.md <= 12,004 bytes
    skill_path = REPO_ROOT / "runtime" / "skills" / "autodev-protocol" / "SKILL.md"
    assert skill_path.stat().st_size <= 12004

    # Redline 3: Zero third-party runtime dependencies in pyproject.toml
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = pyproject.get("project", {}).get("dependencies", [])
    assert deps == [], f"Unexpected runtime dependencies: {deps}"


def test_manifest_and_release_version_consistency() -> None:
    version_text = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert version_text == "0.6.0-beta.2"

    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    srcs = {item["src"] for item in manifest["runtime_assets"]}
    for required in (
        "runtime/scripts/forge_lib/loop_helpers.py",
        "runtime/scripts/forge_lib/intent_control.py",
        "runtime/scripts/forge_lib/user_control.py",
        "runtime/scripts/forge_lib/session_telemetry.py",
    ):
        assert required in srcs
        assert (REPO_ROOT / required).is_file()

    ci_thin = (REPO_ROOT / "templates" / ".github" / "workflows" / "ci-thin.yml").read_text(encoding="utf-8")
    assert "v0.6.0-beta.2" in ci_thin


def test_e2e_beta1_control_plane_lifecycle(tmp_path: Path) -> None:
    # contract: V6B1R1-C4
    repo = tmp_path / "e2e_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "e2e@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "E2E"], cwd=repo, check=True)
    (repo / "README.md").write_text("# E2E\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)

    # 1. Thin install creates .agents/.gitattributes
    assert forge_cli.main(["--repo-root", str(repo), "install", "--json"]) == 0
    assert (repo / ".agents" / ".gitattributes").is_file()

    # 2. Autonomous forge run bootstrap + telemetry + revise + stale check + pause/resume
    r1 = user_control.run_user_goal(repo, prompt="Build module A", goal_id="GE2E1", dry_run=True)
    assert r1["ok"] is True and r1["bootstrapped"] is True

    session_telemetry.record_session_telemetry(
        repo,
        goal_id="GE2E1",
        task_id="T101",
        harness="opencode",
        elapsed_ms=250,
        settle_status="DONE",
        session_kind="child",
    )
    summary = session_telemetry.summarize_goal_telemetry(repo, "GE2E1")
    assert summary["total_sessions"] == 1
    assert summary["unknown_token_sessions"] == 1

    rev = user_control.revise_user_goal(repo, correction="Add JSON flag", affected_tasks=["T101"])
    assert rev["goal_revision"] == 2
    ok_stale, msg_stale, _ = intent_control.check_revision_currency(repo, "GE2E1", claimed_revision=1)
    assert ok_stale is False and "STALE_GOAL_REVISION" in msg_stale

    paused = user_control.pause_or_stop_goal(repo, mode="pause", reason="takeover")
    assert paused["ok"] is True and paused["native_git_takeover_ready"] is True
    (repo / "manual.py").write_text("x = 1\n", encoding="utf-8")
    resumed = user_control.resume_goal(repo)
    assert resumed["ok"] is True and resumed["manual_changes_detected"] is True


def test_v6b1r2_multigoal_t001_write_scope_allows_explicit_goal_and_acceptance():
    # contract: V6B1R2-C2
    from forge_lib import fsm_ops

    scope = [".agents/goals/GFINAL1/GOAL.md", ".agents/goals/GFINAL1/ACCEPTANCE.json"]
    protected = [".agents/goals/GFINAL1/GOAL.md", ".agents/goals/GFINAL1/ACCEPTANCE.json"]
    assert fsm_ops._path_in_scope(".agents/goals/GFINAL1/GOAL.md", scope, ".agents/goals/GFINAL1/", protected)
    assert fsm_ops._path_in_scope(".agents/goals/GFINAL1/ACCEPTANCE.json", scope, ".agents/goals/GFINAL1/", protected)
    # Without explicit write_scope listing, protected GOAL.md/ACCEPTANCE.json remain blocked.
    assert not fsm_ops._path_in_scope(".agents/goals/GFINAL1/GOAL.md", ["src/app.py"], ".agents/goals/GFINAL1/", protected)
    assert not fsm_ops._path_in_scope(".agents/goals/GFINAL1/ACCEPTANCE.json", ["src/app.py"], ".agents/goals/GFINAL1/", protected)


def test_v6b1r2_thin_mode_t999_is_meta_release_verify_cmd():
    from forge_lib import auto_exec

    assert auto_exec.is_meta_release_verify_cmd("T999", "forge proto check --require-release")
    assert auto_exec.is_meta_release_verify_cmd("T999", "forge --repo-root . proto check --require-release")
    assert auto_exec.is_meta_release_verify_cmd("T999", "python3 .agents/scripts/proto.py check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T998", "forge proto check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "pytest -q")
    assert not auto_exec.is_meta_release_verify_cmd("T999", 'echo "forge proto check --require-release"')
    assert not auto_exec.is_meta_release_verify_cmd("T999", "pytest -q && forge proto check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "pytest -q # forge proto check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto check --require-release $(evil)")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto check --require-release `evil`")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto check --require-release <(evil)")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto check --require-release;")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto check --require-release &&")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "python3 -c 'proto.py' check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "python3 -m proto.py check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "python3 /tmp/evil/proto.py check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "./evil/forge proto check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge --help proto check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto project-decide --json check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto --help check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "python3 --help .agents/scripts/proto.py check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "evil/bin/forge proto check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "python3 proto.py check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto --evil check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto check --require-release --evil")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto check --require-release extra")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "PATH=evil/bin forge proto check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "PYTHONPATH=/tmp/evil python3 .agents/scripts/proto.py check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge --repo-root --help proto check --require-release")
    assert not auto_exec.is_meta_release_verify_cmd("T999", "forge proto --goal-id --evil check --require-release")


def test_v6b1r2_empty_release_obligations_does_not_clobber_release_json():
    """Verify delivery_ops.py guards RELEASE.json overwrite against empty {} from result_template."""
    src_text = (Path(__file__).resolve().parents[2] / "runtime" / "scripts" / "forge_lib" / "delivery_ops.py").read_text(encoding="utf-8")
    guard = 'isinstance(norm.get("release_obligations"), dict) and bool(norm.get("release_obligations"))'
    assert src_text.count(guard) >= 2
