"""Unit & CLI regression tests for Forge v0.5.2 multi-independent-goal & shared
umbrella_ref auto-continuation, umbrella top-level acceptance gate, and
anti-piggyback release gate (UNACCEPTED_GOAL_PIGGYBACK) with clean candidate extraction.

# contract: U5-C3
# contract: U5-C4
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_SCRIPT = REPO_ROOT / "runtime/scripts/proto.py"
COORD_SCRIPT = REPO_ROOT / "runtime/scripts/forge_lib/coordination.py"
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts/forge_lib"))

import coordination  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def _run_proto(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PROTO_SCRIPT), "--repo-root", str(repo), *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


def _init_unified_repo(
    tmp_path: Path,
    *,
    max_concurrency: int = 2,
    with_bare_remote: bool = False,
) -> tuple[Path, Path | None]:
    """Initialize a Git repo on unified v0.5 state (.agents/coordination.json) with zero legacy state."""
    bare: Path | None = None
    if with_bare_remote:
        bare = tmp_path / "remote.git"
        bare.mkdir(parents=True, exist_ok=True)
        _git(bare, "init", "--bare", "-b", "main")

    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "forge@example.com")

    (repo / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    agents = repo / ".agents"
    agents.mkdir(parents=True, exist_ok=True)
    (agents / "config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "default_branch": "main",
                "protocol": {"lease_minutes": 30, "max_fail_count": 3, "max_review_rounds": 3},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (agents / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "max_concurrency": max_concurrency,
                "fencing_token": 10,
                "plan_revision": 1,
                "plan_revisions": [],
                "active_goals": {},
                "leases": {},
                "resources": {},
                "artifacts": {},
                "frozen_units": {},
                "committed_tx_ids": [],
                "committed_tx_meta": {},
                "integration_queue": [],
                "conflict_history": [],
                "umbrellas": {},
                "goal_commits": {},
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: seed unified v0.5 repo on main")
    if bare is not None:
        _git(repo, "remote", "add", "origin", str(bare))
        _git(repo, "push", "-u", "origin", "main")

    _git(repo, "checkout", "-b", "dev/auto-dev")
    if bare is not None:
        _git(repo, "push", "-u", "origin", "dev/auto-dev")

    return repo, bare


def _write_tasks_yaml(repo: Path, goal_id: str, tasks_yaml: str) -> Path:
    goal_dir = repo / ".agents" / "goals" / goal_id
    goal_dir.mkdir(parents=True, exist_ok=True)
    p = goal_dir / "TASKS.yaml"
    p.write_text(tasks_yaml, encoding="utf-8")
    return p


def _write_release_json(
    repo: Path,
    goal_id: str,
    *,
    candidate_sha: str,
    verdict: str = "PASS",
    obligations: dict[str, dict[str, str]] | None = None,
) -> Path:
    goal_dir = repo / ".agents" / "goals" / goal_id
    goal_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {
        "schema_version": 1,
        "goal_id": goal_id,
        "candidate_sha": candidate_sha,
        "verdict": verdict,
        "accepted": verdict.upper() in {"PASS", "ACCEPTED"},
        "obligations": obligations or {},
    }
    p = goal_dir / "RELEASE.json"
    p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return p


def test_coordination_module_remains_stdlib_only() -> None:
    """Guardrail: runtime/scripts/forge_lib/coordination.py must stay 100% stdlib-only."""
    tree = ast.parse(COORD_SCRIPT.read_text(encoding="utf-8"))
    stdlib_names = set(sys.stdlib_module_names) | {"__future__"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".", 1)[0])
    non_stdlib = sorted(imported - stdlib_names)
    assert non_stdlib == [], f"Unexpected third-party imports in coordination.py: {non_stdlib}"


def test_multi_independent_goals_auto_continuation_api_and_cli(tmp_path: Path) -> None:
    """U5-C3: Multiple independent Goals (G_A, G_B) auto-continue on unified coordination.json
    with zero state migration, respecting max_concurrency, leases, artifact_deps, and frozen_units.
    """
    repo, _ = _init_unified_repo(tmp_path, max_concurrency=2)

    # Register G_A via CLI and G_B via Python API — zero legacy files created
    reg_a = _run_proto(
        repo,
        "register-goal",
        "--goal",
        "G_A",
        "--obligations-required",
        "GA-C1,GA-C2",
        "--json",
    )
    assert reg_a.returncode == 0, reg_a.stderr + reg_a.stdout
    reg_a_json = json.loads(reg_a.stdout)
    assert reg_a_json["ok"] is True
    assert reg_a_json["goal_id"] == "G_A"
    assert reg_a_json["obligations_required"] == ["GA-C1", "GA-C2"]

    reg_b = coordination.register_goal(
        repo,
        goal_id="G_B",
        obligations_required=["GB-C1"],
    )
    assert reg_b["ok"] is True
    assert reg_b["active_goals_count"] == 2
    assert not (repo / ".agents/current").exists()
    assert not (repo / ".agents/lock.json").exists()

    _write_tasks_yaml(
        repo,
        "G_A",
        """goal_id: G_A
tasks:
  - id: T1
    title: Goal A first task
    status: TODO
    depends_on: []
  - id: T2
    title: Goal A artifact-dependent task
    status: TODO
    depends_on: []
    artifact_deps:
      - producer_task: T1
        artifact_id: schema-v1
""",
    )
    _write_tasks_yaml(
        repo,
        "G_B",
        """goal_id: G_B
tasks:
  - id: T1
    title: Goal B independent task
    status: TODO
    depends_on: []
""",
    )

    # Initial decision picks G_A/T1 (G_A/T2 waits on unverified artifact_deps)
    dec1 = coordination.decide_next_multigoal(repo)
    assert dec1["ok"] is True
    assert dec1["decision"] == "CLAIM"
    assert dec1["goal_id"] == "G_A"
    assert dec1["task_id"] == "T1"
    assert dec1["mode"] == "IMPLEMENT"
    assert sorted(dec1["evaluated_goals"]) == ["G_A", "G_B"]

    # Claim G_A/T1 -> with max_concurrency=2, next-multigoal auto-continues to G_B/T1!
    claim_a = coordination.claim_work_unit(
        repo,
        goal_id="G_A",
        task_id="T1",
        owner="worker-a",
    )
    assert claim_a["ok"] is True

    cli_dec2 = _run_proto(repo, "next-multigoal", "--json")
    assert cli_dec2.returncode == 0, cli_dec2.stderr + cli_dec2.stdout
    dec2 = json.loads(cli_dec2.stdout)
    assert dec2["decision"] == "CLAIM"
    assert dec2["goal_id"] == "G_B"
    assert dec2["task_id"] == "T1"
    assert dec2["active_lease_count"] == 1
    assert dec2["available_slots"] == 1

    # Claim G_B/T1 -> max_concurrency=2 reached -> SKIP
    claim_b = coordination.claim_work_unit(
        repo,
        goal_id="G_B",
        task_id="T1",
        owner="worker-b",
    )
    assert claim_b["ok"] is True
    dec3 = coordination.decide_next_multigoal(repo)
    assert dec3["decision"] == "SKIP"
    assert dec3["code"] == "MAX_CONCURRENCY_REACHED"

    # Seal both leases, mark G_A tasks DONE, and verify auto-continuation to G_B when G_B still has TODO
    assert coordination.seal_work_unit(
        repo, goal_id="G_A", task_id="T1", owner="worker-a", lease_epoch=claim_a["lease_epoch"]
    )["ok"]
    assert coordination.seal_work_unit(
        repo, goal_id="G_B", task_id="T1", owner="worker-b", lease_epoch=claim_b["lease_epoch"]
    )["ok"]
    _write_tasks_yaml(
        repo,
        "G_A",
        """goal_id: G_A
tasks:
  - id: T1
    title: Goal A first task
    status: DONE
    depends_on: []
  - id: T2
    title: Goal A artifact-dependent task
    status: DONE
    depends_on: []
""",
    )
    dec4 = coordination.decide_next_multigoal(repo)
    assert dec4["decision"] == "CLAIM"
    assert dec4["goal_id"] == "G_B"
    assert dec4["task_id"] == "T1"
    assert dec4["ready_to_release_goals"] == ["G_A"]

    # Freeze G_B/T1 via frozen_units -> next-multigoal respects frozen_units and waits
    coord = coordination.load_coordination(repo)
    coord["frozen_units"]["G_B/T1"] = {"reason": "upstream invalidated"}
    coordination.save_coordination(repo, coord)
    dec5 = coordination.decide_next_multigoal(repo)
    assert dec5["decision"] == "WAIT"
    assert "G_B" in dec5["waiting_goals"]

    # Unfreeze and complete G_B -> all active goals READY_TO_RELEASE
    coord = coordination.load_coordination(repo)
    coord["frozen_units"].clear()
    coordination.save_coordination(repo, coord)
    _write_tasks_yaml(
        repo,
        "G_B",
        """goal_id: G_B
tasks:
  - id: T1
    title: Goal B independent task
    status: DONE
    depends_on: []
""",
    )
    dec6 = coordination.decide_next_multigoal(repo)
    assert dec6["decision"] == "READY_TO_RELEASE"
    assert sorted(dec6["ready_to_release_goals"]) == ["G_A", "G_B"]


def test_shared_umbrella_ref_continuation_and_top_level_acceptance_gate(tmp_path: Path) -> None:
    """U5-C3: Shared umbrella_ref (UMB_1 with G_1, G_2) auto-continues across member goals,
    rejects incomplete obligations (UMBRELLA_OBLIGATION_INCOMPLETE) and missing integrated
    candidate (UMBRELLA_INTEGRATED_CANDIDATE_MISSING), then passes when fully verified.
    """
    repo, _ = _init_unified_repo(tmp_path, max_concurrency=2)
    head_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Register G_1 and G_2 under UMB_1, plus an unrelated independent goal G_OTHER
    for gid, req in [("G_1", "U5-C3"), ("G_2", "U5-C4")]:
        proc = _run_proto(
            repo,
            "register-goal",
            "--goal",
            gid,
            "--umbrella-ref",
            "UMB_1",
            "--obligations-required",
            req,
            "--json",
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
    assert coordination.register_goal(repo, goal_id="G_OTHER", obligations_required=["OTH-C1"])["ok"]

    _write_tasks_yaml(
        repo,
        "G_1",
        """goal_id: G_1
tasks:
  - id: T1
    title: Umbrella member 1 task
    status: DONE
    depends_on: []
""",
    )
    _write_tasks_yaml(
        repo,
        "G_2",
        """goal_id: G_2
tasks:
  - id: T1
    title: Umbrella member 2 task
    status: TODO
    depends_on: []
""",
    )
    _write_tasks_yaml(
        repo,
        "G_OTHER",
        """goal_id: G_OTHER
tasks:
  - id: T1
    title: Unrelated goal task
    status: IN_REVIEW
    depends_on: []
""",
    )

    # Filtered next-multigoal --umbrella-ref UMB_1 skips completed G_1, ignores G_OTHER, and picks G_2/T1
    nm_proc = _run_proto(repo, "next-multigoal", "--umbrella-ref", "UMB_1", "--json")
    assert nm_proc.returncode == 0, nm_proc.stderr + nm_proc.stdout
    nm_res = json.loads(nm_proc.stdout)
    assert nm_res["decision"] == "CLAIM"
    assert nm_res["goal_id"] == "G_2"
    assert nm_res["umbrella_ref"] == "UMB_1"
    assert nm_res["evaluated_goals"] == ["G_1", "G_2"]
    assert nm_res["ready_to_release_goals"] == ["G_1"]

    # Accept G_1 completely, leave G_2 still ACTIVE -> check-umbrella rejects UMBRELLA_OBLIGATION_INCOMPLETE
    _write_release_json(
        repo,
        "G_1",
        candidate_sha=head_sha,
        verdict="PASS",
        obligations={"U5-C3": {"status": "PASS"}},
    )
    assert coordination.register_goal(repo, goal_id="G_1", status="ACCEPTED")["ok"]

    chk1_proc = _run_proto(repo, "check-umbrella", "--umbrella-ref", "UMB_1", "--json")
    assert chk1_proc.returncode == 1
    chk1 = json.loads(chk1_proc.stdout)
    assert chk1["ok"] is False
    assert chk1["error_code"] == "UMBRELLA_OBLIGATION_INCOMPLETE"
    assert chk1["umbrella_accepted"] is False
    assert chk1["incomplete_goals"] == ["G_2"]
    assert {"goal_id": "G_2", "obligation_id": "U5-C4"} in chk1["missing_obligations"]

    # Mark G_2 ACCEPTED with RELEASE.json missing U5-C4 -> still UMBRELLA_OBLIGATION_INCOMPLETE
    _write_release_json(
        repo,
        "G_2",
        candidate_sha=head_sha,
        verdict="PASS",
        obligations={"U5-C4": {"status": "FAIL"}},
    )
    assert coordination.register_goal(repo, goal_id="G_2", status="ACCEPTED")["ok"]
    chk2 = coordination.evaluate_umbrella_acceptance(repo, umbrella_ref="UMB_1")
    assert chk2["ok"] is False
    assert chk2["error_code"] == "UMBRELLA_OBLIGATION_INCOMPLETE"
    assert chk2["incomplete_goals"] == ["G_2"]

    # Now accept G_2's required obligation U5-C4 -> missing integrated candidate acceptance!
    _write_release_json(
        repo,
        "G_2",
        candidate_sha=head_sha,
        verdict="PASS",
        obligations={"U5-C4": {"status": "PASS"}},
    )
    chk3_proc = _run_proto(
        repo,
        "check-umbrella",
        "--umbrella-ref",
        "UMB_1",
        "--candidate-sha",
        head_sha,
        "--json",
    )
    assert chk3_proc.returncode == 1
    chk3 = json.loads(chk3_proc.stdout)
    assert chk3["ok"] is False
    assert chk3["error_code"] == "UMBRELLA_INTEGRATED_CANDIDATE_MISSING"
    assert chk3["integrated_candidate_accepted"] is False
    assert chk3["incomplete_goals"] == []

    # Record verified integrated candidate acceptance via CLI
    rec_proc = _run_proto(
        repo,
        "record-umbrella-acceptance",
        "--umbrella-ref",
        "UMB_1",
        "--candidate-sha",
        head_sha,
        "--verified-by",
        "independent-reviewer",
        "--json",
    )
    assert rec_proc.returncode == 0, rec_proc.stderr + rec_proc.stdout

    # Wrong candidate_sha still rejected
    chk_wrong = coordination.evaluate_umbrella_acceptance(
        repo,
        umbrella_ref="UMB_1",
        candidate_sha="deadbeef1234",
    )
    assert chk_wrong["ok"] is False
    assert chk_wrong["error_code"] == "UMBRELLA_INTEGRATED_CANDIDATE_MISSING"

    # Exact integrated candidate passes top-level umbrella acceptance!
    chk4_proc = _run_proto(
        repo,
        "check-umbrella",
        "--umbrella-ref",
        "UMB_1",
        "--candidate-sha",
        head_sha,
        "--json",
    )
    assert chk4_proc.returncode == 0, chk4_proc.stderr + chk4_proc.stdout
    chk4 = json.loads(chk4_proc.stdout)
    assert chk4["ok"] is True
    assert chk4["umbrella_accepted"] is True
    assert chk4["integrated_candidate_accepted"] is True
    assert chk4["candidate_sha"] == head_sha
    assert chk4["member_goals"] == ["G_1", "G_2"]


def test_real_bare_git_anti_piggyback_and_clean_candidate_extraction(tmp_path: Path) -> None:
    """U5-C4: Real bare-Git multi-goal branch scenario:
    - Shared integration branch dev/auto-dev carries accepted Goal G_A + unaccepted Goal G_B
      -> hard-rejected with UNACCEPTED_GOAL_PIGGYBACK (both explicit & inferred branch_goals).
    - Independent clean release candidate branch excludes G_B via real Git cherry-pick
      -> requires candidate_reverified=True, then passes release gate cleanly.
    """
    repo, bare = _init_unified_repo(tmp_path, max_concurrency=2, with_bare_remote=True)
    assert bare is not None

    # Commit Goal G_A work on shared integration branch dev/auto-dev
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src/goal_a.py").write_text("GOAL_A_READY = True\n", encoding="utf-8")
    _git(repo, "add", "src/goal_a.py")
    _git(repo, "commit", "-m", "feat(G_A): implement accepted goal A")
    sha_a = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Commit unaccepted Goal G_B work on the SAME shared integration branch dev/auto-dev
    (repo / "src/goal_b_wip.py").write_text("GOAL_B_WIP = True\n", encoding="utf-8")
    _git(repo, "add", "src/goal_b_wip.py")
    _git(repo, "commit", "-m", "wip(G_B): unaccepted goal B work on shared branch")
    sha_b = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "push", "origin", "dev/auto-dev")

    # Register G_A (ACCEPTED + valid RELEASE.json) and G_B (ACTIVE, no RELEASE.json)
    _write_release_json(
        repo,
        "G_A",
        candidate_sha=sha_a,
        verdict="PASS",
        obligations={"GA-C1": {"status": "PASS"}},
    )
    assert coordination.register_goal(
        repo,
        goal_id="G_A",
        status="ACCEPTED",
        obligations_required=["GA-C1"],
        goal_commits=[sha_a],
    )["ok"]
    assert coordination.register_goal(
        repo,
        goal_id="G_B",
        status="ACTIVE",
        obligations_required=["GB-C1"],
        goal_commits=[sha_b],
    )["ok"]

    # 1. Shared integration branch release attempt with explicit --branch-goals G_A,G_B -> HARD REJECT
    gate_cli = _run_proto(
        repo,
        "check-release-gate",
        "--target-goals",
        "G_A",
        "--branch-goals",
        "G_A,G_B",
        "--candidate-sha",
        sha_b,
        "--json",
    )
    assert gate_cli.returncode == 1
    gate_res = json.loads(gate_cli.stdout)
    assert gate_res["ok"] is False
    assert gate_res["error_code"] == "UNACCEPTED_GOAL_PIGGYBACK"
    assert gate_res["piggyback_detected"] is True
    assert gate_res["release_allowed"] is False
    assert gate_res["unaccepted_goals"] == ["G_B"]

    # 2. Inferred branch_goals from real Git ancestry (sha_b is descendant of both sha_a and sha_b) -> HARD REJECT
    inferred_res = coordination.check_release_piggyback(
        repo,
        target_goals=["G_A"],
        candidate_sha=sha_b,
    )
    assert inferred_res["ok"] is False
    assert inferred_res["error_code"] == "UNACCEPTED_GOAL_PIGGYBACK"
    assert inferred_res["piggyback_detected"] is True
    assert inferred_res["unaccepted_goals"] == ["G_B"]

    # 3. Extract independent clean release candidate excluding G_B in real Git repo
    prep = coordination.prepare_clean_release_candidate(
        repo,
        target_goals=["G_A"],
        base_ref="main",
        candidate_branch="release/clean-G_A",
    )
    assert prep["ok"] is True, prep
    clean_sha = prep["candidate_sha"]
    assert prep["included_goals"] == ["G_A"]
    assert prep["excluded_goals"] == ["G_B"]
    assert prep["requires_reverification"] is True

    # Verify clean Git tree truly contains goal_a.py and excludes goal_b_wip.py
    tree_files = _git(repo, "ls-tree", "-r", "--name-only", clean_sha).stdout.splitlines()
    assert "src/goal_a.py" in tree_files
    assert "src/goal_b_wip.py" not in tree_files

    # 4. Clean candidate WITHOUT --candidate-reverified is rejected (must re-verify after extraction)
    unverified_cli = _run_proto(
        repo,
        "check-release-gate",
        "--target-goals",
        "G_A",
        "--branch-goals",
        "G_A",
        "--candidate-sha",
        clean_sha,
        "--json",
    )
    assert unverified_cli.returncode == 1
    unverified_res = json.loads(unverified_cli.stdout)
    assert unverified_res["ok"] is False
    assert unverified_res["error_code"] == "CANDIDATE_REVERIFICATION_REQUIRED"
    assert unverified_res["piggyback_detected"] is False
    assert unverified_res["release_allowed"] is False

    # 5. Clean candidate WITH --candidate-reverified PASSES release gate cleanly (both explicit & Git-inferred!)
    passed_cli = _run_proto(
        repo,
        "check-release-gate",
        "--target-goals",
        "G_A",
        "--branch-goals",
        "G_A",
        "--candidate-sha",
        clean_sha,
        "--candidate-reverified",
        "--json",
    )
    assert passed_cli.returncode == 0, passed_cli.stderr + passed_cli.stdout
    passed_res = json.loads(passed_cli.stdout)
    assert passed_res["ok"] is True
    assert passed_res["piggyback_detected"] is False
    assert passed_res["release_allowed"] is True
    assert passed_res["unaccepted_goals"] == []
    assert passed_res["candidate_reverified"] is True

    # Also verify Git ancestry inference on clean_sha (only G_A commit, not G_B commit, is ancestor!)
    # Note: cherry-picked commit has new SHA, so updating goal_commits or passing branch_goals works;
    # here test that sha_b is NOT an ancestor of clean_sha.
    inferred_clean = coordination.check_release_piggyback(
        repo,
        target_goals=["G_A"],
        candidate_sha=clean_sha,
        candidate_reverified=True,
    )
    assert inferred_clean["ok"] is True
    assert inferred_clean["piggyback_detected"] is False
    assert inferred_clean["release_allowed"] is True
    assert inferred_clean["branch_goals"] == ["G_A"]
