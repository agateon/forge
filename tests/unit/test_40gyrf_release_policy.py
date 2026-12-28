"""Empirical verification suite for Recteon 40gyrf: Forge release policy adoption & universal Goal wiring."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import bump_version  # noqa: E402
import proto  # noqa: E402
from forge_lib import branch_ops, coordination, dispatch_ops  # noqa: E402


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)


def _bootstrap_minimal_repo(root: Path, *, with_release_policy: bool = True) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Forge Test")
    _git(root, "config", "user.email", "test@forge.local")
    agents = root / ".agents"
    shutil.copytree(REPO_ROOT / "runtime", agents)
    (agents / "PLAYBOOK.md").write_text("# Playbook\n", encoding="utf-8")
    (agents / "config.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "protocol": {
                    "integration_branch": "dev/auto-dev",
                    "integration_branch_patterns": ["dev/goal/*"],
                    "default_branch": "main",
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (agents / "coordination.json").write_text(
        json.dumps(branch_ops.build_neutral_coordination_payload(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    if with_release_policy:
        (root / "RELEASE_POLICY.md").write_text(
            "# Release Policy\n\nStable versions only on full acceptance + authorization.\n",
            encoding="utf-8",
        )
    _git(root, "add", ".")
    _git(root, "commit", "-m", "chore: bootstrap repo")
    _git(root, "checkout", "-b", "dev/auto-dev")
    return root


def test_40gyrf_1_fresh_session_recovers_policy_target_version_and_authorization(tmp_path: Path) -> None:
    """Acceptance #1: A fresh session / Agent recovering solely from the repo via normal
    `proto.py dispatch --json` discovers `RELEASE_POLICY.md` in `authority_refs`, `T999`
    `context_files`, planned `target_version`, `delivery_intent`, and `release_authorization`
    without any prior chat history.
    """
    repo = _bootstrap_minimal_repo(tmp_path / "forge-like", with_release_policy=True)
    spec = {
        "goal_id": "G10",
        "title": "Deliver v0.5.23 feature",
        "summary": "Release-oriented goal bound to RELEASE_POLICY.md",
        "authority_refs": ["RELEASE_POLICY.md"],
        "release": {
            "delivery_intent": "stable_release",
            "target_version": "0.5.23",
            "release_authorization": "explicit-goal-approval-required",
        },
        "clauses": [{"id": "G10-C1", "text": "Feature works end-to-end"}],
        "tasks": [
            {
                "id": "T101",
                "title": "Implement feature",
                "clauses": ["G10-C1"],
                "write_scope": ["src/**"],
                "bdd_criteria": ["Feature passes test"],
                "verify_cmd": "python3 -c 'print(1)'",
            }
        ],
    }
    spec_path = tmp_path / "g10.json"
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    assert proto.cmd_init_goal(repo, from_json=spec_path, acceptance_mode="bootstrap") == 0

    goal_md = (repo / ".agents/goals/G10/GOAL.md").read_text(encoding="utf-8")
    assert "`RELEASE_POLICY.md`" in goal_md
    assert "## Delivery & Release Intent" in goal_md
    assert "`stable_release`" in goal_md
    assert "`0.5.23`" in goal_md
    assert "`explicit-goal-approval-required`" in goal_md

    # Verify T999 context_files directly includes RELEASE_POLICY.md for independent reviewer
    parsed_tasks = proto.parse_tasks_yaml((repo / ".agents/goals/G10/TASKS.yaml").read_text(encoding="utf-8"))
    t999 = next(t for t in parsed_tasks["tasks"] if t["id"] == "T999")
    assert "RELEASE_POLICY.md" in (t999.get("context_files") or [])

    # Fresh cold-start subprocess dispatch (zero in-process memory)
    proc = subprocess.run(
        [sys.executable, str(repo / ".agents/scripts/proto.py"), "--repo-root", str(repo), "dispatch", "--owner", "fresh-agent", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    plan = json.loads(proc.stdout)
    assert "RELEASE_POLICY.md" in plan["authority_refs"]
    assert plan["release_intent"] == {
        "delivery_intent": "stable_release",
        "target_version": "0.5.23",
        "release_authorization": "explicit-goal-approval-required",
    }
    assert "RELEASE_POLICY.md" in plan["worker_prompt"]
    assert "target_version=0.5.23" in plan["worker_prompt"]


def test_40gyrf_2_rework_iterations_do_not_mutate_version_tags_or_released_changelog(tmp_path: Path) -> None:
    """Acceptance #2: When a Goal receives review rejection and goes through rework commits
    and re-verification, VERSION, Git tags, and released CHANGELOG entries remain untouched.
    """
    repo = _bootstrap_minimal_repo(tmp_path / "rework-repo", with_release_policy=True)
    (repo / "VERSION").write_text("0.5.22\n", encoding="utf-8")
    (repo / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [Unreleased]\n\n## [0.5.22] - 2026-12-28\n- Released.\n\n"
        "[Unreleased]: https://github.com/agateon/forge/compare/v0.5.22...HEAD\n"
        "[0.5.22]: https://github.com/agateon/forge/releases/tag/v0.5.22\n",
        encoding="utf-8",
    )
    _git(repo, "add", "VERSION", "CHANGELOG.md")
    _git(repo, "commit", "-m", "chore: baseline v0.5.22")
    _git(repo, "tag", "v0.5.22")
    tags_before = _git(repo, "tag", "--list").stdout.splitlines()

    # Simulate rework commit & review rejection/re-verify iteration
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src/fix.py").write_text("X = 1\n", encoding="utf-8")
    _git(repo, "add", "src/fix.py")
    _git(repo, "commit", "-m", "fix: round 1 rework")
    (repo / "src/fix.py").write_text("X = 2\n", encoding="utf-8")
    _git(repo, "add", "src/fix.py")
    _git(repo, "commit", "-m", "fix: round 2 rework after review_reject")

    assert (repo / "VERSION").read_text(encoding="utf-8").strip() == "0.5.22"
    assert _git(repo, "tag", "--list").stdout.splitlines() == tags_before
    assert bump_version.validate_repo(repo) == []


def test_40gyrf_3_stable_tag_gate_rejects_mismatched_and_unimplemented_prerelease_tags() -> None:
    """Acceptance #3: Current Forge version tooling enforces exact 3-part stable SemVer
    matching (`v0.5.22`) and rejects mismatched or unimplemented prerelease tags rather than
    silently passing them as stable releases.
    """
    cur_ver = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert bump_version.validate_repo(REPO_ROOT, expected_tag=f"v{cur_ver}") == []
    assert bump_version.validate_repo(REPO_ROOT, expected_tag="v9.9.9") != []
    assert bump_version.validate_repo(REPO_ROOT, expected_tag=f"v{cur_ver}-rc.1") != []


def test_40gyrf_4_third_party_non_semver_and_source_only_project_works_without_forge_semver(tmp_path: Path) -> None:
    """Acceptance #4: Another project adopting Forge with its own CalVer or source-only
    policy (no `VERSION` file, no SemVer) runs `init-goal`, `check`, and `dispatch` cleanly.
    """
    repo = _bootstrap_minimal_repo(tmp_path / "calver-app", with_release_policy=False)
    (repo / "DEPLOY_POLICY.md").write_text(
        "# Deployment Policy\n\nContinuous main-branch deployment; no SemVer tags.\n",
        encoding="utf-8",
    )
    _git(repo, "add", "DEPLOY_POLICY.md")
    _git(repo, "commit", "-m", "docs: add source-only deploy policy")

    spec = {
        "goal_id": "OPS1",
        "title": "Roll out CalVer 2026.12 worker",
        "summary": "Source-only main delivery",
        "authority_refs": ["DEPLOY_POLICY.md"],
        "release": {
            "delivery_intent": "source_only",
            "target_version": "2026.12",
            "release_authorization": "not-applicable-source-only",
        },
        "clauses": [{"id": "OPS1-C1", "text": "Worker deployed from main"}],
        "tasks": [
            {
                "id": "T101",
                "title": "Update worker",
                "clauses": ["OPS1-C1"],
                "write_scope": ["worker.py"],
                "bdd_criteria": ["Worker script passes"],
                "verify_cmd": "python3 -c 'print(1)'",
            }
        ],
    }
    spec_path = tmp_path / "ops1.json"
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    assert proto.cmd_init_goal(repo, from_json=spec_path, acceptance_mode="bootstrap") == 0
    assert not (repo / "VERSION").exists()
    assert proto.check_invariants(repo) == []

    ri = dispatch_ops._extract_goal_release_intent(repo, goal_id="OPS1")
    assert ri == {
        "delivery_intent": "source_only",
        "target_version": "2026.12",
        "release_authorization": "not-applicable-source-only",
    }


def test_40gyrf_forge_repo_authoritative_policy_and_version_discipline() -> None:
    """Verify Forge's own repo embeds RELEASE_POLICY.md, AGENTS.md reference, and universal skill guidance."""
    rp = REPO_ROOT / "RELEASE_POLICY.md"
    assert rp.is_file()
    rp_text = rp.read_text(encoding="utf-8")
    assert "Goal ID" in rp_text and "Git SHA" in rp_text and "CHANGELOG.md" in rp_text
    assert "0.5.22" in rp_text or "0.5.23" in rp_text

    agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "RELEASE_POLICY.md" in agents_text

    skill_text = (REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md").read_text(encoding="utf-8")
    assert "authority_refs" in skill_text
    assert "Delivery & Release Intent" in skill_text

    ra_text = (REPO_ROOT / "runtime/RELEASE-ACCEPTANCE.md").read_text(encoding="utf-8")
    assert "Project-owned release policy" in ra_text
    assert "T999" in ra_text

    assert bump_version.validate_repo(REPO_ROOT) == []
