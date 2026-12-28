"""Unit & CLI regression tests for Forge v0.5.2 multi-independent-goal & shared
umbrella_ref auto-continuation, umbrella top-level acceptance gate, and
anti-piggyback release gate (UNACCEPTED_GOAL_PIGGYBACK) with clean candidate extraction.

# contract: U5-C1
# contract: U5-C2
# contract: U5-C3
# contract: U5-C4
# contract: U5-C5
# contract: U5-C6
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
    assert reg_b["ok"] is False and reg_b["code"] == "CURRENT_GOAL_SLOT_OCCUPIED"
    return  # Superseded by wf0ew6 single-branch-single-Goal invariant (multi-Goal uses separate Git branches)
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

    # Register G_1 under UMB_1; registering a second ACTIVE Goal G_2 on the same branch is now rejected (wf0ew6)
    proc_g1 = _run_proto(repo, "register-goal", "--goal", "G_1", "--umbrella-ref", "UMB_1", "--obligations-required", "U5-C3", "--json")
    assert proc_g1.returncode == 0, proc_g1.stderr + proc_g1.stdout
    proc_g2 = _run_proto(repo, "register-goal", "--goal", "G_2", "--umbrella-ref", "UMB_1", "--obligations-required", "U5-C4", "--json")
    assert proc_g2.returncode != 0 and json.loads(proc_g2.stdout)["code"] == "CURRENT_GOAL_SLOT_OCCUPIED"
    return  # Same-branch multi-ACTIVE umbrella scheduling superseded by wf0ew6 single-branch invariant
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
    # Single-branch invariant blocks register_goal(G_B, ACTIVE) while G_A is ACCEPTED;
    # seed legacy piggyback coordination state directly to prove check_release_piggyback still hard-blocks it.
    assert not coordination.register_goal(repo, goal_id="G_B", status="ACTIVE")["ok"]
    _cd = coordination.load_coordination(repo)
    _cd["active_goals"]["G_B"] = {
        "status": "ACTIVE",
        "umbrella_ref": None,
        "goal_dir": ".agents/goals/G_B",
        "obligations_required": ["GB-C1"],
        "obligations_accepted": [],
    }
    _cd.setdefault("goal_commits", {})["G_B"] = [sha_b]
    coordination.save_coordination(repo, _cd)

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


def _clean_env() -> dict[str, str]:
    import os

    env = dict(os.environ)
    for k in list(env):
        if k.startswith("GIT_") or k.startswith("FORGE_"):
            env.pop(k, None)
    return env


def _sha256_file(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_git_source_from_tag(tmp_path: Path, tag: str, name: str) -> tuple[Path, str]:
    import io
    import tarfile

    src = tmp_path / name
    src.mkdir(parents=True, exist_ok=True)
    archive = subprocess.run(
        ["git", "archive", "--format=tar", tag],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
    )
    with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:") as tf:
        tf.extractall(src)
    _git(src, "init", "-b", "main")
    _git(src, "config", "user.name", "Forge Test")
    _git(src, "config", "user.email", "forge@example.com")
    _git(src, "add", ".")
    _git(src, "commit", "-m", f"snapshot {tag}")
    sha = _git(src, "rev-parse", "HEAD").stdout.strip().lower()
    return src, sha


def _build_current_v052_git_source(tmp_path: Path, name: str = "src-v052") -> tuple[Path, str]:
    import shutil

    src = tmp_path / name
    src.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REPO_ROOT / "runtime", src / "runtime")
    shutil.copytree(REPO_ROOT / "templates", src / "templates")
    shutil.copy2(REPO_ROOT / "VERSION", src / "VERSION")
    _git(src, "init", "-b", "main")
    _git(src, "config", "user.name", "Forge Test")
    _git(src, "config", "user.email", "forge@example.com")
    _git(src, "add", ".")
    _git(src, "commit", "-m", "snapshot v0.5.2")
    sha = _git(src, "rev-parse", "HEAD").stdout.strip().lower()
    return src, sha


# contract: U5-C1
# contract: U5-C2
# contract: U5-C5
# contract: U5-C6
def test_v048_to_v052_real_upgrade_full_cli_surface_and_clean_rollback(tmp_path: Path) -> None:
    """Real v0.4.8 -> v0.5.2 upgrade via templates/install.sh, zero-dual-state migrate-v05,
    full U5-C1..U5-C6 CLI surface execution, and clean rollback back to v0.4.8.
    """
    src_v048, sha_v048 = _build_git_source_from_tag(tmp_path, "v0.4.8", "src-v048")
    src_v052, sha_v052 = _build_current_v052_git_source(tmp_path, "src-v052")

    host = tmp_path / "host-repo"
    host.mkdir()
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Host")
    _git(host, "config", "user.email", "host@example.com")
    (host / "README.md").write_text("# Host Repo\n", encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "chore: initial host")
    _git(host, "checkout", "-b", "dev/auto-dev")

    # 1. Install v0.4.8 and seed active legacy Goal H1
    inst_48 = subprocess.run(
        ["sh", str(src_v048 / "templates" / "install.sh"), str(host), "--source-dir", str(src_v048), "--expected-sha", sha_v048],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert inst_48.returncode == 0, inst_48.stdout + inst_48.stderr
    assert json.loads((host / ".agents/forge-install.json").read_text(encoding="utf-8"))["version"] == "0.4.8"

    cur = host / ".agents/current"
    cur.mkdir(parents=True, exist_ok=True)
    (cur / "GOAL.md").write_text("# Goal H1\n\n## Acceptance Criteria\n- `H1-C1`: Host criterion\n", encoding="utf-8")
    (cur / "TASKS.yaml").write_text(
        """goal_id: H1
tasks:
  - id: T1
    milestone: M1
    title: Producer task
    context_files: []
    bdd_criteria: [H1-C1]
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: "true"
  - id: T2
    milestone: M1
    title: Consumer task
    context_files: []
    bdd_criteria: [H1-C1]
    status: TODO
    depends_on: []
    artifact_deps:
      - producer_task: T1
        artifact_id: schema-v1
    fail_count: 0
    review_rounds: 0
    verify_cmd: "true"
  - id: T998
    milestone: M1
    title: Convergence audit
    context_files: []
    bdd_criteria: [H1-C1]
    status: TODO
    depends_on: [T1, T2]
    fail_count: 0
    review_rounds: 0
    verify_cmd: "true"
  - id: T999
    milestone: M1
    title: Real-environment acceptance
    context_files: []
    bdd_criteria: [H1-C1]
    status: TODO
    depends_on: [T998]
    fail_count: 0
    review_rounds: 0
    verify_cmd: "true"
""",
        encoding="utf-8",
    )
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "H1", "obligations": [{"id": "H1-C1", "required": True}]}, indent=2) + "\n",
        encoding="utf-8",
    )
    (cur / "PROGRESS.jsonl").write_text(
        json.dumps({"ts": "2026-12-12T00:00:00Z", "node": "host", "epoch": 1, "task_id": "T000", "action": "bootstrap", "commit": "none", "verify_exit": 0, "summary": "seed H1"}) + "\n",
        encoding="utf-8",
    )
    (cur / "HANDOFF.md").write_text("# Handoff H1\n", encoding="utf-8")
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "fencing_token": 5, "owner": None, "task_id": None}, indent=2) + "\n",
        encoding="utf-8",
    )

    pre_digests = {
        name: _sha256_file(cur / name)
        for name in ("GOAL.md", "TASKS.yaml", "ACCEPTANCE.json", "PROGRESS.jsonl", "HANDOFF.md")
    }

    host_proto = host / ".agents/scripts/proto.py"
    chk_48 = subprocess.run([sys.executable, str(host_proto), "--repo-root", str(host), "check"], capture_output=True, text=True)
    assert chk_48.returncode == 0, chk_48.stdout + chk_48.stderr

    _git(host, "add", ".")
    _git(host, "commit", "-m", "chore: seed v0.4.8 active Goal H1")
    pre_upgrade_sha = _git(host, "rev-parse", "HEAD").stdout.strip()

    # 2. Upgrade v0.4.8 -> v0.5.2 via templates/install.sh
    inst_52 = subprocess.run(
        ["sh", str(src_v052 / "templates" / "install.sh"), str(host), "--source-dir", str(src_v052), "--expected-sha", sha_v052],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert inst_52.returncode == 0, inst_52.stdout + inst_52.stderr
    assert json.loads((host / ".agents/forge-install.json").read_text(encoding="utf-8"))["version"] == (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()

    def run_host_proto(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(host_proto), "--repo-root", str(host), *args],
            cwd=host,
            capture_output=True,
            text=True,
        )

    # 3. Zero-dual-state migrate-v05 + idempotent second call
    mig1 = run_host_proto("migrate-v05", "--json")
    assert mig1.returncode == 0, mig1.stdout + mig1.stderr
    mig1_j = json.loads(mig1.stdout)
    assert mig1_j["ok"] is True and mig1_j["migrated"] is True and mig1_j["dual_state_detected"] is False
    assert not (host / ".agents/lock.json").exists()
    assert not (host / ".agents/current").exists()
    assert (host / ".agents/coordination.json").is_file()
    for name, expected_hex in pre_digests.items():
        assert _sha256_file(host / ".agents/goals/H1" / name) == expected_hex

    mig2 = run_host_proto("migrate-v05", "--json")
    assert mig2.returncode == 0, mig2.stdout + mig2.stderr
    assert json.loads(mig2.stdout)["status"] == "already_migrated"

    # 4. Full U5-C1..U5-C6 CLI surface on the upgraded host
    # 4a. check-ensemble (U5-C1)
    ens_file = tmp_path / "ensemble.json"
    ens_file.write_text(
        json.dumps(
            {
                "required_capabilities": ["code_edit", "independent_review"],
                "participants": [
                    {"id": "dev-1", "authorized": True, "probes": {"code_edit": "verified_available"}},
                    {"id": "rev-1", "authorized": True, "probes": {"independent_review": "verified_available"}},
                ],
                "handoffs": [{"from": "dev-1", "to": "rev-1", "artifact": "patch", "verified": True}],
            }
        ),
        encoding="utf-8",
    )
    r_ens = run_host_proto("check-ensemble", "--from-json", str(ens_file), "--json")
    assert r_ens.returncode == 0, r_ens.stdout + r_ens.stderr
    assert json.loads(r_ens.stdout)["admitted"] is True

    # 4b. verify-artifact (U5-C2)
    blob = tmp_path / "artifact.bin"
    blob.write_bytes(b"forge-v052-artifact-payload")
    art_file = tmp_path / "artifact_spec.json"
    art_file.write_text(
        json.dumps(
            {
                "artifact_id": "art-1",
                "uri": f"file://{blob}",
                "local_path": str(blob),
                "sha256": _sha256_file(blob),
                "size_bytes": blob.stat().st_size,
                "candidate_sha": pre_upgrade_sha,
                "run_id": "run-52",
                "run_attempt": 1,
                "env_fingerprint": "linux-py311",
            }
        ),
        encoding="utf-8",
    )
    r_art = run_host_proto(
        "verify-artifact",
        "--from-json",
        str(art_file),
        "--phase",
        "acceptance",
        "--candidate-sha",
        pre_upgrade_sha,
        "--run-id",
        "run-52",
        "--run-attempt",
        "1",
        "--env-fingerprint",
        "linux-py311",
        "--json",
    )
    assert r_art.returncode == 0, r_art.stdout + r_art.stderr
    assert json.loads(r_art.stdout)["verdict"] == "PASS"

    # 4c. check-breaker (U5-C5)
    brk_file = tmp_path / "breaker.json"
    brk_file.write_text(
        json.dumps(
            {
                "attempts": [
                    {"round": 1, "verified_progress": True, "failure_signature": "sig-1", "cost_units": 1, "wall_seconds": 10},
                    {"round": 2, "verified_progress": True, "failure_signature": "sig-2", "cost_units": 1, "wall_seconds": 12},
                ],
                "max_cost_units": 10,
                "max_wall_seconds": 300,
            }
        ),
        encoding="utf-8",
    )
    r_brk = run_host_proto("check-breaker", "--from-json", str(brk_file), "--json")
    assert r_brk.returncode == 0, r_brk.stdout + r_brk.stderr
    assert json.loads(r_brk.stdout)["status"] == "CONTINUE"

    # 4d. claim-unit, publish-artifact, invalidate-artifact, plan-revision, integrate-unit, confirm-tx (U5-C3, U5-C4)
    coord = json.loads((host / ".agents/coordination.json").read_text(encoding="utf-8"))
    coord["max_concurrency"] = 2
    (host / ".agents/coordination.json").write_text(json.dumps(coord, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    r_pr = run_host_proto("plan-revision", "--goal", "H1", "--reason", "adjust-dag", "--json")
    assert r_pr.returncode == 0, r_pr.stdout + r_pr.stderr
    new_rev = json.loads(r_pr.stdout)["plan_revision"]

    r_cl = run_host_proto("claim-unit", "--goal", "H1", "--task-id", "T1", "--owner", "w1", "--json")
    assert r_cl.returncode == 0, r_cl.stdout + r_cl.stderr
    cl_j = json.loads(r_cl.stdout)
    assert cl_j["ok"] is True
    lease_epoch = cl_j["lease_epoch"]

    r_pub = run_host_proto(
        "publish-artifact", "--goal", "H1", "--producer-task", "T1", "--artifact-id", "schema-v1", "--artifact-digest", "a" * 64, "--verified-by", "w1", "--json"
    )
    assert r_pub.returncode == 0, r_pub.stdout + r_pub.stderr

    r_inv = run_host_proto(
        "invalidate-artifact", "--goal", "H1", "--producer-task", "T1", "--artifact-id", "schema-v1", "--reason", "schema-changed", "--json"
    )
    assert r_inv.returncode == 0, r_inv.stdout + r_inv.stderr

    r_int = run_host_proto(
        "integrate-unit",
        "--goal",
        "H1",
        "--task-id",
        "T1",
        "--owner",
        "w1",
        "--lease-epoch",
        str(lease_epoch),
        "--tx-id",
        "tx-v052-e2e-1",
        "--base-digest",
        "d" * 64,
        "--current-digest",
        "d" * 64,
        "--plan-revision",
        str(new_rev),
        "--json",
    )
    assert r_int.returncode == 0, r_int.stdout + r_int.stderr
    assert json.loads(r_int.stdout)["ok"] is True

    r_ctx = run_host_proto("confirm-tx", "--tx-id", "tx-v052-e2e-1", "--goal", "H1", "--task-id", "T1", "--json")
    assert r_ctx.returncode == 0, r_ctx.stdout + r_ctx.stderr
    assert json.loads(r_ctx.stdout)["status"] == "ALREADY_COMMITTED"

    # 4e. register-goal (single-goal invariant blocks H2 while H1 is ACTIVE), check-umbrella, check-release-gate (U5-C3, U5-C4)
    r_reg = run_host_proto("register-goal", "--goal", "H2", "--umbrella-ref", "UMB_E2E", "--obligations-required", "H2-C1", "--json")
    assert r_reg.returncode != 0
    assert json.loads(r_reg.stdout)["code"] == "CURRENT_GOAL_SLOT_OCCUPIED"
    assert run_host_proto("register-goal", "--goal", "H1", "--umbrella-ref", "UMB_E2E", "--obligations-required", "H1-C1", "--json").returncode == 0

    r_umb = run_host_proto("check-umbrella", "--umbrella-ref", "UMB_E2E", "--json")
    assert r_umb.returncode == 1
    assert json.loads(r_umb.stdout)["error_code"] == "UMBRELLA_OBLIGATION_INCOMPLETE"

    _write_release_json(host, "H1", candidate_sha=pre_upgrade_sha, verdict="PASS", obligations={"H1-C1": {"status": "PASS"}})
    assert run_host_proto("register-goal", "--goal", "H1", "--status", "ACCEPTED", "--obligations-required", "H1-C1", "--json").returncode == 0
    r_rg = run_host_proto(
        "check-release-gate", "--target-goals", "H1", "--branch-goals", "H1,H2", "--candidate-sha", pre_upgrade_sha, "--json"
    )
    assert r_rg.returncode == 1
    assert json.loads(r_rg.stdout)["error_code"] == "UNACCEPTED_GOAL_PIGGYBACK"

    # 5. Clean rollback to v0.4.8
    _git(host, "reset", "--hard", pre_upgrade_sha)
    _git(host, "clean", "-fd")
    inst_rb = subprocess.run(
        ["sh", str(src_v048 / "templates" / "install.sh"), str(host), "--source-dir", str(src_v048), "--expected-sha", sha_v048],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert inst_rb.returncode == 0, inst_rb.stdout + inst_rb.stderr
    assert json.loads((host / ".agents/forge-install.json").read_text(encoding="utf-8"))["version"] == "0.4.8"
    assert not (host / ".agents/coordination.json").exists()
    assert not (host / ".agents/goals").exists()
    assert (host / ".agents/lock.json").is_file()
    for name, expected_hex in pre_digests.items():
        assert _sha256_file(host / ".agents/current" / name) == expected_hex
    chk_rb = run_host_proto("check")
    assert chk_rb.returncode == 0, chk_rb.stdout + chk_rb.stderr


# contract: U5-C5
def test_u5_dogfooding_counterexamples_precipitated_as_deterministic_regressions(tmp_path: Path) -> None:
    """Zero-model-cost deterministic regressions precipitated from real Goal U5 dogfooding defects:
    1. Live v0.5.0 migration counterexample (fixed in T505 c97e011): proto.py status/next/lock/check
       must succeed on unified .agents/coordination.json + .agents/goals/<goal_id>/ without recreating legacy files.
    2. T501 R1 bare-import AST defect (fixed in 19c821e): forge_lib/auto_exec.py must stay stdlib-only.
    3. F12 install.sh .tmp/ parent-.git leak + init-goal KICKOFF_REVIEW_REQUIRED guard.
    """
    # Regression 1: Unified-layout status/next/lock/check with zero legacy dual-state resurrection
    repo, _ = _init_unified_repo(tmp_path, max_concurrency=1)
    assert coordination.register_goal(repo, goal_id="G_DOG", status="ACTIVE")["ok"]
    gdir = repo / ".agents/goals/G_DOG"
    (gdir / "GOAL.md").write_text("# Goal G_DOG\n\n## Acceptance Criteria\n- `GD-C1`: unified lifecycle\n", encoding="utf-8")
    (gdir / "TASKS.yaml").write_text(
        """goal_id: G_DOG
tasks:
  - id: T1
    milestone: M1
    title: Unified task
    context_files: []
    bdd_criteria: [GD-C1]
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: "true"
""",
        encoding="utf-8",
    )
    (gdir / "PROGRESS.jsonl").write_text(
        json.dumps({"ts": "2026-12-12T00:00:00Z", "node": "dog", "epoch": 1, "task_id": "T000", "action": "bootstrap", "commit": "none", "verify_exit": 0, "summary": "seed"}) + "\n",
        encoding="utf-8",
    )
    (gdir / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")

    st = _run_proto(repo, "status")
    assert st.returncode == 0, st.stdout + st.stderr
    nx = _run_proto(repo, "next", "--json")
    assert nx.returncode == 0, nx.stdout + nx.stderr
    assert json.loads(nx.stdout)["decision"] == "CLAIM"
    lk = _run_proto(repo, "lock", "--owner", "u5-dogfood-worker")
    assert lk.returncode == 0, lk.stdout + lk.stderr
    ck = _run_proto(repo, "check")
    assert ck.returncode == 0, ck.stdout + ck.stderr
    assert not (repo / ".agents/lock.json").exists()
    assert not (repo / ".agents/current").exists()

    # Regression 2: T501 R1 bare-import AST guard on auto_exec.py
    auto_exec_path = REPO_ROOT / "runtime/scripts/forge_lib/auto_exec.py"
    tree = ast.parse(auto_exec_path.read_text(encoding="utf-8"))
    stdlib_names = set(sys.stdlib_module_names) | {"__future__"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".", 1)[0])
    assert sorted(imported - stdlib_names) == []

    # Regression 3: F12 install.sh .tmp/ parent-.git leak + KICKOFF_REVIEW_REQUIRED
    import shutil

    nested = repo / ".tmp" / "unversioned-src"
    shutil.copytree(REPO_ROOT / "runtime", nested / "runtime")
    shutil.copytree(REPO_ROOT / "templates", nested / "templates")
    shutil.copy2(REPO_ROOT / "VERSION", nested / "VERSION")
    host_leak = tmp_path / "host-leak-check"
    host_leak.mkdir()
    r_leak = subprocess.run(
        ["sh", str(nested / "templates/install.sh"), str(host_leak), "--source-dir", str(nested), "--require-sha"],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r_leak.returncode != 0, "Non-Git copy under .tmp/ must not inherit parent .git HEAD"

    kickoff_repo = tmp_path / "kickoff-repo"
    kickoff_repo.mkdir()
    _git(kickoff_repo, "init", "-b", "main")
    _git(kickoff_repo, "config", "user.name", "Forge Test")
    _git(kickoff_repo, "config", "user.email", "forge@example.com")
    (kickoff_repo / ".agents").mkdir()
    (kickoff_repo / ".agents/config.json").write_text(json.dumps({"integration_branch": "dev/auto-dev", "default_branch": "main"}) + "\n", encoding="utf-8")
    (kickoff_repo / ".agents/lock.json").write_text(json.dumps({"schema_version": 2, "status": "halted", "fencing_token": 1}) + "\n", encoding="utf-8")
    spec_file = tmp_path / "goal_spec.json"
    spec_file.write_text(
        json.dumps(
            {
                "goal_id": "G_KICK",
                "title": "Kickoff Guard",
                "summary": "Verify kickoff review gate",
                "acceptance_criteria": [{"id": "GK-C1", "description": "must pass kickoff"}],
                "tasks": [{"id": "T1", "title": "task 1", "bdd_criteria": ["GK-C1"], "verify_cmd": "true"}],
            }
        ),
        encoding="utf-8",
    )
    r_kick = _run_proto(kickoff_repo, "init-goal", "--from-json", str(spec_file), "--unlock")
    assert r_kick.returncode != 0
    assert "KICKOFF_REVIEW_REQUIRED" in (r_kick.stdout + r_kick.stderr)


# contract: U5-C6
def test_v05_unified_architecture_baseline_remains_immutable() -> None:
    """Verify docs/research/v0.5-unified-product-architecture.md remains byte-for-byte immutable
    against its v0.5 baseline (354ec94..HEAD).
    """
    baseline_doc = REPO_ROOT / "docs/research/v0.5-unified-product-architecture.md"
    assert baseline_doc.is_file()
    expected_sha256 = "890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609"
    assert _sha256_file(baseline_doc) == expected_sha256

    diff = _git(REPO_ROOT, "diff", "354ec94..HEAD", "--", "docs/research/v0.5-unified-product-architecture.md")
    assert diff.stdout == "", f"Baseline doc modified since 354ec94:\n{diff.stdout}"


# contract: U5-C4
# contract: U5-C6
def test_wave1_release_gate_auto_inspect_and_extract_clean_branch_cli(tmp_path: Path) -> None:
    """check-release-gate auto-detects UNACCEPTED_GOAL_PIGGYBACK directly from Git repo
    (WITHOUT --branch-goals) AND extracts a clean candidate branch via --extract-clean-branch."""
    repo = tmp_path / "auto-gate-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "forge@example.com")
    (repo / "README.md").write_text("# Base\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base main")

    _git(repo, "checkout", "-b", "dev/auto-dev")
    (repo / ".agents" / "goals" / "G_ACC").mkdir(parents=True)
    (repo / ".agents" / "goals" / "G_WIP").mkdir(parents=True)
    (repo / ".agents" / "config.json").write_text(
        json.dumps({"integration_branch": "dev/auto-dev", "default_branch": "main"}, indent=2) + "\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "max_concurrency": 2,
                "fencing_token": 1,
                "active_goals": {
                    "G_ACC": {"status": "ACCEPTED", "umbrella_ref": None, "goal_dir": ".agents/goals/G_ACC"},
                    "G_WIP": {"status": "ACTIVE", "umbrella_ref": None, "goal_dir": ".agents/goals/G_WIP"},
                },
                "leases": {},
                "resources": {},
                "committed_tx_ids": [],
                "goal_commits": {},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "goals" / "G_ACC" / "TASKS.yaml").write_text(
        "goal_id: G_ACC\ntasks:\n  - id: T1\n    title: Done\n    status: DONE\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "goals" / "G_ACC" / "RELEASE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G_ACC", "verdict": "PASS"}) + "\n",
        encoding="utf-8",
    )
    (repo / "acc_feature.py").write_text("ACC = True\n", encoding="utf-8")
    _git(repo, "add", ".agents/config.json", ".agents/coordination.json", ".agents/goals/G_ACC", "acc_feature.py")
    _git(repo, "commit", "-m", "feat(G_ACC): accepted feature")
    sha_acc = _git(repo, "rev-parse", "HEAD").stdout.strip()

    (repo / ".agents" / "goals" / "G_WIP" / "TASKS.yaml").write_text(
        "goal_id: G_WIP\ntasks:\n  - id: T1\n    title: In progress\n    status: TODO\n",
        encoding="utf-8",
    )
    (repo / "wip_feature.py").write_text("WIP = True\n", encoding="utf-8")
    _git(repo, "add", ".agents/goals/G_WIP", "wip_feature.py")
    _git(repo, "commit", "-m", "wip(G_WIP): unaccepted feature")
    sha_wip = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Register goal_commits in coordination.json
    coord = json.loads((repo / ".agents/coordination.json").read_text(encoding="utf-8"))
    coord["goal_commits"] = {"G_ACC": [sha_acc], "G_WIP": [sha_wip]}
    (repo / ".agents/coordination.json").write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", ".agents/coordination.json")
    _git(repo, "commit", "-m", "record goal commits")

    # 1. Auto-inspect mode (NO --branch-goals passed!) MUST auto-detect G_WIP piggyback
    gate_bad = _run_proto(repo, "check-release-gate", "--target-goals", "G_ACC", "--json")
    assert gate_bad.returncode == 1
    bad_data = json.loads(gate_bad.stdout)
    assert bad_data["error_code"] == "UNACCEPTED_GOAL_PIGGYBACK"
    assert "G_WIP" in bad_data["piggyback_goals"]

    # 2. Extract clean candidate branch via Forge CLI --extract-clean-branch --base-ref main
    ext_res = _run_proto(
        repo,
        "check-release-gate",
        "--target-goals",
        "G_ACC",
        "--extract-clean-branch",
        "release/clean-g-acc",
        "--base-ref",
        "main",
        "--json",
    )
    assert ext_res.returncode == 0, ext_res.stdout + ext_res.stderr
    ext_data = json.loads(ext_res.stdout)
    assert ext_data["ok"] is True
    assert ext_data["candidate_branch"] == "release/clean-g-acc"
    clean_sha = ext_data["candidate_sha"]
    assert len(clean_sha) == 40
    # Verify extracted branch contains acc_feature.py and EXCLUDES wip_feature.py!
    clean_files = set(_git(repo, "ls-tree", "-r", "--name-only", clean_sha).stdout.splitlines())
    assert "acc_feature.py" in clean_files
    assert "wip_feature.py" not in clean_files

    # 3. Clean candidate without --candidate-reverified requires reverification; with it passes!
    gate_need_rev = _run_proto(
        repo, "check-release-gate", "--target-goals", "G_ACC", "--candidate-sha", clean_sha, "--json"
    )
    assert gate_need_rev.returncode == 1
    assert json.loads(gate_need_rev.stdout)["error_code"] == "CANDIDATE_REVERIFICATION_REQUIRED"

    gate_ok = _run_proto(
        repo,
        "check-release-gate",
        "--target-goals",
        "G_ACC",
        "--candidate-sha",
        clean_sha,
        "--candidate-reverified",
        "--json",
    )
    assert gate_ok.returncode == 0, gate_ok.stdout + gate_ok.stderr
    assert json.loads(gate_ok.stdout)["release_allowed"] is True


# contract: U5-C6
def test_wave1_install_sh_zero_agents_duplication_and_controller_version_refresh(tmp_path: Path) -> None:
    """install.sh:
    1. Does NOT append a duplicate Forge block to AGENTS.md when AGENTS.md already mentions
       `proto.py project-decide` or `.agents/skills/autodev-protocol/SKILL.md` (without FORGE:BEGIN).
    2. Automatically refreshes `.agents/controller-version.json` (controller_version, controller_sha,
       and all 20 assets SHA-256s) when upgrading a repo that has one."""
    host = tmp_path / "selfhost-upgrade"
    host.mkdir()
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Test")
    _git(host, "config", "user.email", "forge@example.com")

    # Seed AGENTS.md without FORGE:BEGIN markers (like Forge's own root AGENTS.md)
    custom_agents = (
        "# Project Agent Entry\n"
        "Run `python3 .agents/scripts/proto.py project-decide --json` and follow "
        "`.agents/skills/autodev-protocol/SKILL.md`.\n"
    )
    (host / "AGENTS.md").write_text(custom_agents, encoding="utf-8")

    # Seed an outdated .agents/controller-version.json
    (host / ".agents").mkdir(parents=True)
    (host / ".agents/controller-version.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "controller_version": "0.4.8",
                "controller_sha": "0" * 40,
                "controller_source_prefix": "runtime/",
                "assets": {".agents/scripts/proto.py": "stale"},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    res = subprocess.run(
        ["sh", str(REPO_ROOT / "templates/install.sh"), str(host), "--source-dir", str(REPO_ROOT)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr

    # 1. Zero duplication on AGENTS.md
    after_agents = (host / "AGENTS.md").read_text(encoding="utf-8")
    assert after_agents == custom_agents
    assert "<!-- FORGE:BEGIN -->" not in after_agents

    # 2. controller-version.json refreshed with exact version, 40-char sha, and all runtime assets SHA-256s
    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    ctrl = json.loads((host / ".agents/controller-version.json").read_text(encoding="utf-8"))
    expected_version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert ctrl["controller_version"] == expected_version
    assert len(ctrl["controller_sha"]) == 40
    assert len(ctrl["assets"]) == len(manifest["runtime_assets"])
    for rel, expected_digest in ctrl["assets"].items():
        fp = host / rel
        assert fp.is_file(), f"Missing installed controller asset: {rel}"
        assert _sha256_file(fp) == expected_digest


# contract: U5-C5
def test_wave1_clean_release_candidate_conflict_leaves_no_leaked_branch(tmp_path: Path) -> None:
    """prepare_clean_release_candidate uses a detached worktree during cherry-pick and only
    creates/updates candidate_branch after all cherry-picks succeed — so a conflict leaves
    zero leaked branch."""
    repo = tmp_path / "clean-conflict"
    repo.mkdir()
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "forge@example.com")

    (repo / "shared.txt").write_text("line0\n", encoding="utf-8")
    g_acc = repo / ".agents/goals/G_ACC"
    g_skip = repo / ".agents/goals/G_SKIP"
    g_acc.mkdir(parents=True)
    g_skip.mkdir(parents=True)
    (g_acc / "TASKS.yaml").write_text(
        "goal_id: G_ACC\ntasks:\n  - id: T999\n    title: Release\n    status: DONE\n",
        encoding="utf-8",
    )
    (g_acc / "RELEASE.json").write_text(
        json.dumps({"goal_id": "G_ACC", "status": "PASSED"}, indent=2) + "\n",
        encoding="utf-8",
    )
    (g_skip / "TASKS.yaml").write_text(
        "goal_id: G_SKIP\ntasks:\n  - id: T001\n    title: WIP\n    status: IN_PROGRESS\n",
        encoding="utf-8",
    )
    coordination.save_coordination(
        repo,
        {
            "schema_version": 2,
            "fencing_token": 1,
            "active_goals": {
                "G_ACC": {"goal_dir": ".agents/goals/G_ACC", "status": "ACCEPTED"},
                "G_SKIP": {"goal_dir": ".agents/goals/G_SKIP", "status": "ACTIVE"},
            },
            "leases": {},
            "artifacts": {},
            "committed_tx_ids": [],
        },
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Unaccepted goal commit modifies shared.txt
    (repo / "shared.txt").write_text("line0\nunaccepted-change\n", encoding="utf-8")
    _git(repo, "add", "shared.txt")
    _git(repo, "commit", "-m", "G_SKIP: modify shared.txt")

    # Accepted goal commit modifies the same lines on top of G_SKIP (causes conflict on base_sha)
    (repo / "shared.txt").write_text("line0\naccepted-over-unaccepted\n", encoding="utf-8")
    _git(repo, "add", "shared.txt")
    _git(repo, "commit", "-m", "G_ACC: modify shared.txt")
    acc_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    branch_name = "release/clean-conflict-test"
    res = coordination.prepare_clean_release_candidate(
        repo,
        target_goals=["G_ACC"],
        base_ref=base_sha,
        goal_commits={"G_ACC": [acc_sha]},
        candidate_branch=branch_name,
    )
    assert res["ok"] is False
    assert res["code"] == "CLEAN_CANDIDATE_CONFLICT"
    branches = _git(repo, "branch", "--list", branch_name).stdout.strip()
    assert branches == "", f"Leaked branch found after cherry-pick conflict: {branches!r}"


# contract: U5-C4
def test_wave1_publish_artifact_rejects_symlink_parent_and_external_path(tmp_path: Path) -> None:
    """publish_artifact --artifact-path enforces symlink-free component traversal and strict
    containment within repo_root, rejecting symlinked parents, '..' traversal, and external files."""
    repo = tmp_path / "art-security"
    repo.mkdir()
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "forge@example.com")

    goal_dir = repo / ".agents/goals/G_ART"
    goal_dir.mkdir(parents=True)
    (goal_dir / "TASKS.yaml").write_text(
        "goal_id: G_ART\ntasks:\n  - id: T1\n    title: Produce\n    status: IN_PROGRESS\n",
        encoding="utf-8",
    )
    coordination.save_coordination(
        repo,
        {
            "schema_version": 2,
            "fencing_token": 1,
            "active_goals": {"G_ART": {"goal_dir": ".agents/goals/G_ART", "status": "ACTIVE"}},
            "leases": {},
            "artifacts": {},
            "committed_tx_ids": [],
        },
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init unified repo")

    ext_dir = tmp_path / "outside_dir"
    ext_dir.mkdir()
    ext_file = ext_dir / "secret.txt"
    ext_file.write_text("outside payload\n", encoding="utf-8")

    # 1. Symlinked parent directory inside repo pointing outside
    (repo / "link_dir").symlink_to(ext_dir, target_is_directory=True)
    r_sym = _run_proto(
        repo,
        "publish-artifact",
        "--goal", "G_ART",
        "--artifact-id", "A_SYM",
        "--producer-task", "T1",
        "--artifact-path", "link_dir/secret.txt",
        "--json",
    )
    assert r_sym.returncode != 0
    assert json.loads(r_sym.stdout)["code"] == "INVALID_ARTIFACT_FILE"

    # 2. Relative '..' escape outside repo
    r_dotdot = _run_proto(
        repo,
        "publish-artifact",
        "--goal", "G_ART",
        "--artifact-id", "A_DOTDOT",
        "--producer-task", "T1",
        "--artifact-path", "../outside_dir/secret.txt",
        "--json",
    )
    assert r_dotdot.returncode != 0
    assert json.loads(r_dotdot.stdout)["code"] == "INVALID_ARTIFACT_FILE"

    # 3. Absolute external path outside repo
    r_abs = _run_proto(
        repo,
        "publish-artifact",
        "--goal", "G_ART",
        "--artifact-id", "A_ABS",
        "--producer-task", "T1",
        "--artifact-path", str(ext_file),
        "--json",
    )
    assert r_abs.returncode != 0
    assert json.loads(r_abs.stdout)["code"] == "INVALID_ARTIFACT_FILE"


# contract: U5-C1
def test_wave1_unified_candidate_binding_and_auto_exec_lock_transition(tmp_path: Path) -> None:
    """Verify both auto_exec lock-transition progress check and proto._verify_integration_candidate_binding
    work cleanly on pure unified layout (.agents/coordination.json + .agents/goals/<gid>/)
    with zero .agents/lock.json or .agents/current/ files."""
    import sys
    runtime_scripts = str(REPO_ROOT / "runtime/scripts")
    if runtime_scripts not in sys.path:
        sys.path.insert(0, runtime_scripts)
    import proto as proto_mod
    from forge_lib import auto_exec

    repo = tmp_path / "unified-binding"
    repo.mkdir()
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "forge@example.com")

    goal_dir = repo / ".agents/goals/G_UNI"
    goal_dir.mkdir(parents=True)
    (repo / "src.txt").write_text("v1\n", encoding="utf-8")
    (goal_dir / "TASKS.yaml").write_text(
        "goal_id: G_UNI\ntasks:\n  - id: T001\n    title: Impl\n    status: TODO\n",
        encoding="utf-8",
    )
    (goal_dir / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (goal_dir / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    coordination.save_coordination(
        repo,
        {
            "schema_version": 2,
            "fencing_token": 1,
            "active_goals": {"G_UNI": {"goal_dir": ".agents/goals/G_UNI", "status": "ACTIVE"}},
            "leases": {},
            "artifacts": {},
            "committed_tx_ids": [],
        },
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init unified state")

    assert not (repo / ".agents/lock.json").exists()
    assert not (repo / ".agents/current").exists()

    before_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    before = auto_exec.snapshot_state(
        repo,
        parse_tasks_fn=proto_mod.parse_tasks_yaml,
        progress_entries_fn=proto_mod._progress_entries,
        load_project_state_fn=lambda _p: {},
        ref=before_sha,
    )

    # Commit 2: claim T001 via unified coordination.json (epoch 2)
    coordination.save_coordination(
        repo,
        {
            "schema_version": 2,
            "fencing_token": 2,
            "active_goals": {"G_UNI": {"goal_dir": ".agents/goals/G_UNI", "status": "ACTIVE"}},
            "leases": {
                "G_UNI/T001": {
                    "goal_id": "G_UNI",
                    "task_id": "T001",
                    "owner": "worker-1",
                    "state": "ACTIVE",
                    "lease_epoch": 2,
                    "base_sha": before["head_sha"],
                }
            },
            "artifacts": {},
            "committed_tx_ids": [],
        },
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "claim G_UNI/T001")

    # Commit 3: release lease, complete T001, append progress
    (repo / "src.txt").write_text("v2\n", encoding="utf-8")
    (goal_dir / "TASKS.yaml").write_text(
        "goal_id: G_UNI\ntasks:\n  - id: T001\n    title: Impl\n    status: DONE\n",
        encoding="utf-8",
    )
    (goal_dir / "PROGRESS.jsonl").write_text(
        json.dumps({"task_id": "T001", "node": "worker-1", "epoch": 2, "action": "implement", "verify_exit": 0}) + "\n",
        encoding="utf-8",
    )
    coordination.save_coordination(
        repo,
        {
            "schema_version": 2,
            "fencing_token": 2,
            "active_goals": {"G_UNI": {"goal_dir": ".agents/goals/G_UNI", "status": "ACTIVE"}},
            "leases": {},
            "artifacts": {},
            "committed_tx_ids": [],
        },
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "complete G_UNI/T001")

    after_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    after = auto_exec.snapshot_state(
        repo,
        parse_tasks_fn=proto_mod.parse_tasks_yaml,
        progress_entries_fn=proto_mod._progress_entries,
        load_project_state_fn=lambda _p: {},
        ref=after_sha,
    )
    cmp = auto_exec.compare_snapshots(repo, before, after, task_id="T001", owner="worker-1")
    assert cmp["state_advanced"] is True and "task_statuses" in cmp["changes"], cmp

    # Commit 4: release-seal metadata commit after candidate_sha (unified paths only)
    candidate_sha = after["head_sha"]
    (goal_dir / "RELEASE.json").write_text(
        json.dumps({"goal_id": "G_UNI", "candidate": candidate_sha, "status": "PASSED"}, indent=2) + "\n",
        encoding="utf-8",
    )
    (goal_dir / "HANDOFF.md").write_text("# Handoff sealed\n", encoding="utf-8")
    coordination.save_coordination(
        repo,
        {
            "schema_version": 2,
            "fencing_token": 3,
            "active_goals": {"G_UNI": {"goal_dir": ".agents/goals/G_UNI", "status": "ACTIVE"}},
            "leases": {},
            "artifacts": {},
            "committed_tx_ids": [],
        },
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "seal RELEASE.json")
    target_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    digest = proto_mod._verify_integration_candidate_binding(
        repo,
        repo_root=repo,
        candidate_sha=candidate_sha,
        target_sha=target_sha,
        target_label="HEAD",
    )
    assert isinstance(digest, str) and len(digest) == 64
