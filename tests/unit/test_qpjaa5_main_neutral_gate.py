"""Regression suite for Recteon qpjaa5: default-branch neutrality & delivery projection gate in CI protocol-gate."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "tests" / "unit"))

from forge_lib import branch_ops  # noqa: E402
import test_wf0ew6_m2_dual_branch_e2e as m2  # noqa: E402


def _run_proto_check_neutral(repo: Path, ref: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "runtime" / "scripts" / "proto.py"), "--repo-root", str(repo), "check-neutral", "--ref", ref, "--json"],
        capture_output=True,
        text=True,
        check=False,
    )


def test_qpjaa5_rejects_unprojected_accepted_goal_merged_to_main(tmp_path: Path) -> None:
    """Reproduces qpjaa5 counterexample: formally accepted Goal branch C merged directly
    onto main via `git merge --no-ff C` -> H without projection leaves `.agents/goals/A`
    and `active_goals.A.status=ACCEPTED` in main's tree. Both `check_default_branch_neutral`
    and CLI `proto.py check-neutral` MUST reject H.
    """
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    m2._seed_goal_in_worktree(wt_a, "A", product_file="src/a.py", product_content="A = 1\n")
    c_sha = m2._accept_goal_in_worktree(wt_a, "A")

    # Simulate ordinary PR merge of unprojected branch C into main -> H
    m2._git(repo, "checkout", "main")
    m2._git(repo, "merge", "--no-ff", c_sha, "-m", "PR: merge unprojected Goal A")
    h_sha = m2._git(repo, "rev-parse", "HEAD").stdout.strip()

    res = branch_ops.check_default_branch_neutral(repo, h_sha)
    assert res["ok"] is False
    joined = "\n".join(res["errors"])
    assert "MAIN_CONTAINS_LIVE_GOALS" in joined
    assert "MAIN_NON_NEUTRAL_COORDINATION_GOALS" in joined

    cli = _run_proto_check_neutral(repo, h_sha)
    assert cli.returncode != 0
    payload = json.loads(cli.stdout)
    assert payload["ok"] is False
    assert payload["code"] == "MAIN_CONTAINS_LIVE_GOALS"


def test_qpjaa5_allows_ordinary_non_goal_pr_and_verified_projection_merge(tmp_path: Path) -> None:
    """Ordinary non-Goal PR merges (`src/`, `docs/`) and legitimate verified delivery
    projection merges (`Forge-Delivery-Projection: v1` preserving `.agents/archive/**`)
    MUST both pass `check_default_branch_neutral`.
    """
    bare, repo, m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)

    # 1. Ordinary non-Goal PR merge touching docs/src only
    m2._git(repo, "checkout", "-b", "fix/readme-typo", "main")
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "note.md").write_text("hello world\n", encoding="utf-8")
    m2._git(repo, "add", "docs/note.md")
    m2._git(repo, "commit", "-m", "docs: add note")
    feat_sha = m2._git(repo, "rev-parse", "HEAD").stdout.strip()

    m2._git(repo, "checkout", "main")
    m2._git(repo, "merge", "--no-ff", feat_sha, "-m", "Merge pull request: docs note")
    h_non_goal = m2._git(repo, "rev-parse", "HEAD").stdout.strip()
    m2._git(repo, "push", "origin", "main")
    assert branch_ops.check_default_branch_neutral(repo, h_non_goal)["ok"] is True
    assert _run_proto_check_neutral(repo, h_non_goal).returncode == 0

    # 2. Valid delivery projection merge from accepted Goal A
    wt_a = tmp_path / "wt-A"
    assert branch_ops.start_goal_branch(repo, "A", base_branch="main", remote="origin", worktree_path=wt_a)["ok"] is True
    m2._seed_goal_in_worktree(wt_a, "A", product_file="src/a.py", product_content="A = 1\n")
    c_sha = m2._accept_goal_in_worktree(wt_a, "A")

    proj = branch_ops.build_delivery_projection(repo, "A", base_ref=h_non_goal, source_ref=c_sha)
    assert proj["ok"] is True
    p_sha = proj["projection_sha"]

    ver = branch_ops.verify_delivery_projection(repo, p_sha, expected_base_ref=h_non_goal, expected_goal_id="A")
    assert ver["ok"] is True

    m2._git(repo, "checkout", "main")
    m2._git(repo, "merge", "--no-ff", p_sha, "-m", "Merge pull request: deliver Goal A projection")
    h_proj = m2._git(repo, "rev-parse", "HEAD").stdout.strip()

    assert branch_ops.check_default_branch_neutral(repo, h_proj)["ok"] is True
    assert _run_proto_check_neutral(repo, h_proj).returncode == 0


def test_qpjaa5_rejects_paused_goal_legacy_current_and_active_leases(tmp_path: Path) -> None:
    """Default branch neutrality gate must reject legacy `.agents/current/`, PAUSED goals, and active leases."""
    _bare, repo, _m0 = m2._init_main_only_repo_with_bare_remote(tmp_path)

    # Legacy .agents/current/
    (repo / ".agents" / "current").mkdir(parents=True, exist_ok=True)
    (repo / ".agents" / "current" / "GOAL.md").write_text("# legacy\n", encoding="utf-8")
    m2._git(repo, "add", ".agents/current/GOAL.md")
    m2._git(repo, "commit", "-m", "chore: add legacy current")
    res_legacy = branch_ops.check_default_branch_neutral(repo, "HEAD")
    assert res_legacy["ok"] is False
    assert any("MAIN_CONTAINS_LEGACY_CURRENT" in e for e in res_legacy["errors"])

    # Reset and check PAUSED goal + ACTIVE lease in coordination.json
    m2._git(repo, "reset", "--hard", "HEAD~1")
    coord = branch_ops.build_neutral_coordination_payload()
    coord["active_goals"]["V518"] = {"status": "PAUSED"}
    coord["leases"]["L1"] = {"state": "ACTIVE", "goal_id": "V518"}
    (repo / ".agents" / "coordination.json").write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    m2._git(repo, "add", ".agents/coordination.json")
    m2._git(repo, "commit", "-m", "chore: non-neutral coord")
    res_coord = branch_ops.check_default_branch_neutral(repo, "HEAD")
    assert res_coord["ok"] is False
    joined = "\n".join(res_coord["errors"])
    assert "MAIN_NON_NEUTRAL_COORDINATION_GOALS" in joined
    assert "MAIN_NON_NEUTRAL_LEASES" in joined


def test_qpjaa5_ci_workflows_enforce_check_neutral_without_legacy_bypass() -> None:
    """Both root and template ci.yml must run `check-neutral --ref HEAD` inside protocol-gate."""
    for rel in (".github/workflows/ci.yml", "templates/.github/workflows/ci.yml"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "check-neutral --ref HEAD" in text, f"{rel} missing check-neutral --ref HEAD"
        assert "verify-delivery-projection --projection-ref HEAD^2 --expected-base-ref HEAD^1" in text
        assert "ACTIVE','ACCEPTED','COMPLETED" not in text, f"{rel} still contains permissive raw-Goal merge bypass"
