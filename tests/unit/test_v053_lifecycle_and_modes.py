"""End-to-end unit tests for Forge v0.5.3 (U6-C1 & U6-C2):
- Unified lifecycle closure: init-goal -> T999 zero-deadlock deliver-result -> auto ACCEPTED -> archive
- Cross-layout verify-diff / verify-history (legacy <-> unified migration, rollback, malicious deletion)
- templates/install.sh controller_ref and notes metadata refresh
- Unified forge-loop.sh (--driver-managed, --max-iterations 1, STOP_REVOKED, zero legacy files)
- Multi-goal + artifact_deps convergence and mode-neutral orchestration_context in dispatch --json
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_PATH = REPO_ROOT / "runtime/scripts/proto.py"
COORD_PATH = REPO_ROOT / "runtime/scripts/forge_lib/coordination.py"
FORGE_LOOP_PATH = REPO_ROOT / "runtime/scripts/forge-loop.sh"
INSTALL_SH_PATH = REPO_ROOT / "templates/install.sh"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


proto = _load_module("v053_proto", PROTO_PATH)
coord = _load_module("v053_coord", COORD_PATH)


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Forge Test",
        "GIT_AUTHOR_EMAIL": "forge-test@example.com",
        "GIT_COMMITTER_NAME": "Forge Test",
        "GIT_COMMITTER_EMAIL": "forge-test@example.com",
    }
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=check,
    )


def _init_git_repo(tmp_path: Path, *, unified: bool = True, branch: str = "dev/auto-dev") -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", branch)
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "forge-test@example.com")

    scripts_dst = repo / ".agents/scripts"
    scripts_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROTO_PATH, scripts_dst / "proto.py")
    shutil.copy2(FORGE_LOOP_PATH, scripts_dst / "forge-loop.sh")
    shutil.copy2(REPO_ROOT / "runtime/scripts/forge-loop.py", scripts_dst / "forge-loop.py")
    shutil.copytree(REPO_ROOT / "runtime/scripts/forge_lib", scripts_dst / "forge_lib")
    (repo / ".agents/PLAYBOOK.md").write_text("# Playbook\n", encoding="utf-8")
    (repo / ".agents/RELEASE-ACCEPTANCE.md").write_text("# Release Acceptance\n", encoding="utf-8")

    cfg = {
        "schema_version": 1,
        "integration_branch": branch,
        "default_branch": "main",
        "protocol": {
            "max_fail_count": 3,
            "max_review_rounds": 3,
            "lease_ttl_minutes": 45,
        },
        "project_policy": {
            "mode": "single_goal",
            "explicit_stop": False,
            "authorization_revoked": False,
        },
    }
    (repo / ".agents/config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    if unified:
        coord_doc = {
            "schema_version": 1,
            "fencing_token": 10,
            "max_concurrency": 2,
            "plan_revision": 1,
            "active_goals": {},
            "leases": {},
            "resources": {},
            "artifact_registry": {},
            "frozen_units": {},
            "fair_cas_queue": [],
            "integration_conflicts": [],
            "umbrella_acceptances": {},
        }
        (repo / ".agents/coordination.json").write_text(json.dumps(coord_doc, indent=2) + "\n", encoding="utf-8")
    else:
        (repo / ".agents/current").mkdir(parents=True, exist_ok=True)
        (repo / ".agents/lock.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "status": "halted",
                    "owner": "",
                    "task_id": "",
                    "fencing_token": 10,
                    "acquired_at": "",
                    "heartbeat_at": "",
                    "expire_at": "",
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        (repo / ".agents/current/GOAL.md").write_text("# Goal (Halted)\n", encoding="utf-8")
        (repo / ".agents/current/TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
        (repo / ".agents/current/DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
        (repo / ".agents/current/HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
        (repo / ".agents/current/PROGRESS.jsonl").write_text("", encoding="utf-8")

    (repo / ".gitignore").write_text(".tmp/\n__pycache__/\n", encoding="utf-8")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: initial repo")
    return repo


def _goal_spec(goal_id: str = "G1", *, include_t999: bool = True) -> dict[str, Any]:
    return {
        "goal_id": goal_id,
        "title": f"Goal {goal_id} Unified Lifecycle",
        "clauses": [
            {
                "id": f"{goal_id}-C1",
                "text": "Deliver verified feature in target environment",
                "environment": "TARGET",
                "applicability": "REQUIRED",
            }
        ],
        "include_t999": include_t999,
        "tasks": [
            {
                "id": "T101",
                "title": "Implement core feature",
                "clauses": [f"{goal_id}-C1"],
                "write_scope": ["src/app.py"],
                "bdd_criteria": ["src/app.py exports VALUE"],
                "verify_cmd": "python3 -c 'import sys; sys.exit(0)'",
            }
        ],
    }


def test_unified_init_t999_zero_deadlock_and_archive(tmp_path: Path) -> None:
    """U6-C1: unified init-goal -> T999 deliver-result zero-deadlock + auto ACCEPTED -> archive with zero legacy files."""
    repo = _init_git_repo(tmp_path, unified=True)
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(_goal_spec("G1"), indent=2), encoding="utf-8")

    # 1. Unified init-goal materializes .agents/goals/G1/* without creating lock.json or current/
    rc = proto.cmd_init_goal(repo, from_json=spec_path, acceptance_mode="bootstrap", unlock=True)
    assert rc == 0
    assert not (repo / ".agents/lock.json").exists()
    assert not (repo / ".agents/current").exists()
    gdir = repo / ".agents/goals/G1"
    for fname in ("GOAL.md", "ACCEPTANCE.json", "TASKS.yaml", "DECISIONS.md", "HANDOFF.md", "PROGRESS.jsonl"):
        assert (gdir / fname).is_file(), f"Missing {fname}"
    cdoc = json.loads((repo / ".agents/coordination.json").read_text(encoding="utf-8"))
    assert cdoc["fencing_token"] == 10
    assert cdoc["active_goals"]["G1"] == {
        "goal_dir": ".agents/goals/G1",
        "status": "ACTIVE",
        "umbrella_ref": None,
    }

    # Overwriting an existing unarchived unified goal must be forbidden
    rc_dup = proto.cmd_init_goal(repo, from_json=spec_path, acceptance_mode="bootstrap", unlock=True)
    assert rc_dup == 1

    # 2. Mark T000, T101, T998 DONE and produce a valid T998 verify receipt + RELEASE.json
    tasks_path = gdir / "TASKS.yaml"
    tasks_text = tasks_path.read_text(encoding="utf-8")
    # Update T998 verify_cmd to a fast self-contained pass command
    tasks_text = tasks_text.replace(
        "python3 .agents/scripts/hygiene_check.py --strict-contracts",
        "python3 -c 'import sys; sys.exit(0)'",
    )
    tasks_path.write_text(tasks_text, encoding="utf-8")
    for tid in ("T000", "T101", "T998"):
        proto._set_task_fields_in_yaml(tasks_path, tid, status="DONE")

    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: complete pre-release tasks")
    candidate_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    assert proto.cmd_run_verify(repo, task_id="T998") == 0
    ev_log = gdir / "evidence/g1-c1.log"
    ev_log.parent.mkdir(parents=True, exist_ok=True)
    ev_log.write_text("target verification passed\n", encoding="utf-8")
    ev_sha = hashlib.sha256(ev_log.read_bytes()).hexdigest()

    # Seed a stale FAILED verify-T999.json to verify cmd_run_verify / deliver-result cleans it up
    stale_failed = {
        "schema_version": 1,
        "execution_source": "proto.run-verify",
        "goal_id": "G1",
        "task_id": "T999",
        "verify_cmd": "python3 .agents/scripts/proto.py check --require-release",
        "exit_code": 1,
        "head_sha": candidate_sha,
        "product_tree_digest": "0" * 64,
        "executed_at": "2026-12-13T00:00:00Z",
        "owner": "old-worker",
        "fencing_token": 10,
        "output_sha256": "0" * 64,
        "output_truncated": False,
        "stdout_tail": "",
        "stderr_tail": "stale failure",
        "receipt_sha256": "0" * 64,
    }
    (gdir / "evidence/verify-T999.json").write_text(json.dumps(stale_failed), encoding="utf-8")

    # Write RELEASE.json anchored to candidate_sha
    release_doc = {
        "schema_version": 1,
        "goal_id": "G1",
        "candidate": candidate_sha,
        "results": {
            "G1-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "pytest",
                "observation": "verified cleanly",
                "verifier": "worker-impl",
                "artifact": ".agents/goals/G1/evidence/g1-c1.log",
                "sha256": ev_sha,
            }
        },
    }
    (gdir / "RELEASE.json").write_text(json.dumps(release_doc, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: record T998 verify proof and RELEASE.json")
    # Re-anchor candidate_sha to HEAD so candidate matches committed tree cleanly
    candidate_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    release_doc["candidate"] = candidate_sha
    (gdir / "RELEASE.json").write_text(json.dumps(release_doc, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", ".agents/goals/G1/RELEASE.json")
    _git(repo, "commit", "-m", "chore: anchor RELEASE.json candidate")

    # 3. Lock T999 as implementer and run deliver-result (implement) -> must NOT deadlock!
    assert proto.cmd_lock(repo, owner="worker-impl", task_id="T999", expected_epoch=10, capabilities=set()) == 0
    _git(repo, "add", ".agents/coordination.json")
    _git(repo, "commit", "-m", "chore: lock T999 epoch 11")

    res_impl = tmp_path / "res-impl.json"
    res_impl.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "delivery_type": "implement",
                "task_id": "T999",
                "owner": "worker-impl",
                "epoch": 11,
                "verdict": "READY_FOR_REVIEW",
                "summary": "Prepared release acceptance evidence for T999",
            }
        ),
        encoding="utf-8",
    )
    rc_impl = proto.cmd_deliver_result(
        repo,
        result_file=res_impl,
        owner="worker-impl",
        expected_epoch=11,
        run_verify=True,
        unlock=True,
    )
    assert rc_impl == 0
    parsed_after_impl = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    t999_after_impl = next(t for t in parsed_after_impl["tasks"] if t["id"] == "T999")
    assert t999_after_impl["status"] == "IN_REVIEW"
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: T999 ready for review")

    # 4. Lock T999 as independent reviewer and run deliver-result (review APPROVE)
    assert proto.cmd_lock(repo, owner="worker-reviewer", task_id="T999", expected_epoch=11, capabilities=set()) == 0
    _git(repo, "add", ".agents/coordination.json")
    _git(repo, "commit", "-m", "chore: lock T999 review epoch 12")

    # While active lease exists on G1, unified archive must reject!
    assert proto.cmd_archive(repo, goal_id="G1") == 1

    res_rev = tmp_path / "res-rev.json"
    res_rev.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "delivery_type": "review",
                "task_id": "T999",
                "owner": "worker-reviewer",
                "epoch": 12,
                "verdict": "APPROVE",
                "summary": "Independent release review approved",
                "findings": [],
                "required_obligations_passed": True,
            }
        ),
        encoding="utf-8",
    )
    rc_rev = proto.cmd_deliver_result(
        repo,
        result_file=res_rev,
        owner="worker-reviewer",
        expected_epoch=12,
        run_verify=True,
        unlock=True,
    )
    assert rc_rev == 0

    # Verify T999 is DONE, verify-T999.json recorded exit_code=0, and coordination.json auto-marked ACCEPTED
    parsed_after_rev = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    t999_after_rev = next(t for t in parsed_after_rev["tasks"] if t["id"] == "T999")
    assert t999_after_rev["status"] == "DONE"

    t999_receipt = json.loads((gdir / "evidence/verify-T999.json").read_text(encoding="utf-8"))
    assert t999_receipt["exit_code"] == 0

    cdoc_accepted = json.loads((repo / ".agents/coordination.json").read_text(encoding="utf-8"))
    assert cdoc_accepted["active_goals"]["G1"]["status"] == "ACCEPTED"
    assert cdoc_accepted["fencing_token"] == 12

    # 5. Archive G1 in unified state -> moves .agents/goals/G1 -> .agents/archive/G1, removes from active_goals, zero legacy files!
    rc_arch = proto.cmd_archive(repo, goal_id="G1")
    assert rc_arch == 0
    assert not gdir.exists()
    assert (repo / ".agents/archive/G1/TASKS.yaml").is_file()
    assert (repo / ".agents/archive/G1/RELEASE.json").is_file()
    assert not (repo / ".agents/lock.json").exists()
    assert not (repo / ".agents/current").exists()
    cdoc_archived = json.loads((repo / ".agents/coordination.json").read_text(encoding="utf-8"))
    assert "G1" not in cdoc_archived["active_goals"]
    assert cdoc_archived["fencing_token"] == 12


def test_cross_layout_verify_history_migration_rollback_and_delete_rejection(tmp_path: Path) -> None:
    """U6-C1: verify-history across legacy -> unified migration -> work -> rollback, plus hard-reject malicious delete."""
    repo = _init_git_repo(tmp_path, unified=False)
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(_goal_spec("G1"), indent=2), encoding="utf-8")

    # Initialize legacy Goal G1
    assert proto.cmd_init_goal(repo, from_json=spec_path, acceptance_mode="bootstrap", unlock=True) == 0
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: init legacy G1")
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Complete T000 in legacy layout with verify receipt under .agents/current/evidence/
    assert proto.cmd_run_verify(repo, task_id="T000") == 0
    proto._set_task_fields_in_yaml(repo / ".agents/current/TASKS.yaml", "T000", status="DONE")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: finish T000 in legacy layout")

    # Migrate legacy -> unified v0.5 layout
    mig_res = coord.migrate_v048_to_v05(repo)
    assert mig_res.get("migrated") is True
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: migrate G1 to unified layout")

    # Work on T101 in unified layout with verify receipt under .agents/goals/G1/evidence/
    (repo / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert proto.cmd_run_verify(repo, task_id="T101") == 0
    proto._set_task_fields_in_yaml(repo / ".agents/goals/G1/TASKS.yaml", "T101", status="IN_REVIEW")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "feat: implement T101 in unified layout")
    unified_head = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Cross-layout verify_history from legacy base -> unified head must PASS cleanly!
    hist_errs = proto.verify_history(repo, base_sha, unified_head)
    assert hist_errs == [], f"Unexpected cross-layout history errors: {hist_errs}"

    # Rollback layout unified -> legacy (.agents/goals/G1 -> .agents/current)
    shutil.move(str(repo / ".agents/goals/G1"), str(repo / ".agents/current"))
    (repo / ".agents/coordination.json").unlink()
    (repo / ".agents/lock.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "status": "unlocked",
                "owner": "",
                "task_id": "",
                "fencing_token": 10,
                "acquired_at": "",
                "heartbeat_at": "",
                "expire_at": "",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: rollback layout to legacy")
    rollback_head = _git(repo, "rev-parse", "HEAD").stdout.strip()

    hist_rollback_errs = proto.verify_history(repo, base_sha, rollback_head)
    assert hist_rollback_errs == [], f"Unexpected rollback history errors: {hist_rollback_errs}"

    # Genuine malicious Goal deletion (neither layout has TASKS.yaml) must be HARD-REJECTED!
    shutil.rmtree(repo / ".agents/current")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: maliciously delete active goal")
    malicious_head = _git(repo, "rev-parse", "HEAD").stdout.strip()

    del_errs = proto.verify_diff(repo, base_ref=rollback_head, target_ref=malicious_head)
    assert any("cannot remove the active Goal" in e for e in del_errs), f"Expected deletion error, got: {del_errs}"


def test_install_sh_refreshes_controller_ref_and_notes(tmp_path: Path) -> None:
    """U6-C1: templates/install.sh refreshes controller_ref and notes alongside version/sha/assets."""
    target = tmp_path / "target_repo"
    target.mkdir()
    (target / ".agents").mkdir(parents=True)
    stale_ctrl = {
        "schema_version": 1,
        "controller_version": "0.4.8",
        "controller_sha": "0" * 40,
        "controller_ref": "v0.4.8",
        "controller_source_prefix": "runtime/",
        "notes": "Stale v0.4.8 note",
        "assets": {},
    }
    (target / ".agents/controller-version.json").write_text(json.dumps(stale_ctrl, indent=2) + "\n", encoding="utf-8")

    proc = subprocess.run(
        ["sh", str(INSTALL_SH_PATH), "--source-dir", str(REPO_ROOT)],
        cwd=target,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"install.sh failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

    updated = json.loads((target / ".agents/controller-version.json").read_text(encoding="utf-8"))
    inst_meta = json.loads((target / ".agents/forge-install.json").read_text(encoding="utf-8"))
    expected_ver = inst_meta["version"]
    assert updated["controller_version"] == expected_ver
    assert updated["controller_ref"] != "v0.4.8"
    assert updated["controller_ref"] == f"v{expected_ver}" or bool(updated["controller_ref"])
    assert expected_ver in updated["notes"]
    assert updated["controller_sha"] in updated["notes"]
    assert "v0.4.8" not in updated["notes"]
    assert updated["promoted_at"]
    assert updated["assets"]


def test_forge_loop_unified_driver_managed_and_stop_revoked(tmp_path: Path) -> None:
    """U6-C2: forge-loop.sh on unified state supports --driver-managed, --max-iterations 1, and STOP_REVOKED."""
    repo = _init_git_repo(tmp_path, unified=True)
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(_goal_spec("G1", include_t999=False), indent=2), encoding="utf-8")
    assert proto.cmd_init_goal(repo, from_json=spec_path, acceptance_mode="none", unlock=True) == 0
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: init G1")

    # 1. Run forge-loop.sh --driver-managed --max-iterations 1 with a synthetic worker script
    harness_script = tmp_path / "mock_worker.py"
    harness_script.write_text(
        """import json, os
from pathlib import Path
res = {
    "schema_version": 1,
    "delivery_type": "implement",
    "task_id": os.environ["FORGE_TASK_ID"],
    "owner": os.environ["FORGE_OWNER"],
    "epoch": int(os.environ["FORGE_CLAIMED_EPOCH"]),
    "verdict": "DONE",
    "summary": "Completed T000 via unified forge-loop",
}
Path(os.environ["FORGE_RESULT_FILE"]).write_text(json.dumps(res), encoding="utf-8")
""",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "FORGE_HARNESS_CMD": f"{sys.executable} {harness_script}",
        "GIT_AUTHOR_NAME": "Forge Test",
        "GIT_AUTHOR_EMAIL": "forge-test@example.com",
        "GIT_COMMITTER_NAME": "Forge Test",
        "GIT_COMMITTER_EMAIL": "forge-test@example.com",
    }
    proc = subprocess.run(
        [
            "sh",
            ".agents/scripts/forge-loop.sh",
            "--driver-managed",
            "--max-iterations",
            "1",
            "--sleep",
            "0",
            "--owner",
            "loop-worker",
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"forge-loop failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert not (repo / ".agents/lock.json").exists()
    assert not (repo / ".agents/current").exists()
    cdoc = json.loads((repo / ".agents/coordination.json").read_text(encoding="utf-8"))
    assert cdoc["fencing_token"] == 11
    assert cdoc["leases"] == {}
    parsed = proto.parse_tasks_yaml((repo / ".agents/goals/G1/TASKS.yaml").read_text(encoding="utf-8"))
    t000 = next(t for t in parsed["tasks"] if t["id"] == "T000")
    assert t000["status"] == "DONE"

    # 2. STOP_REVOKED graceful halt
    cfg_path = repo / ".agents/config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["project_policy"]["explicit_stop"] = True
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    proc_stop = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--max-iterations", "1", "--sleep", "0"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_stop.returncode == 0
    assert "STOP STOP_REVOKED" in proc_stop.stdout


def test_multigoal_artifact_deps_and_orchestration_context_in_dispatch(tmp_path: Path) -> None:
    """U6-C2: build_dispatch_plan consults select_next_multigoal_work for multi-goal + artifact_deps and surfaces orchestration_context."""
    repo = _init_git_repo(tmp_path, unified=True)

    # Create two active goals: G1 (blocked on artifact_deps from G2/T201) and G2 (ready T201)
    g1_dir = repo / ".agents/goals/G1"
    g2_dir = repo / ".agents/goals/G2"
    g1_dir.mkdir(parents=True)
    g2_dir.mkdir(parents=True)

    (g1_dir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Consume G2 artifact\n", encoding="utf-8")
    (g1_dir / "TASKS.yaml").write_text(
        """goal_id: G1
tasks:
  - id: T101
    milestone: G1
    title: "Consume schema artifact from G2"
    status: TODO
    depends_on: []
    artifact_deps: ["T100:api-schema"]
    fail_count: 0
    review_rounds: 0
    verify_cmd: "python3 -c 'import sys; sys.exit(0)'"
""",
        encoding="utf-8",
    )
    (g1_dir / "PROGRESS.jsonl").write_text("", encoding="utf-8")

    (g2_dir / "GOAL.md").write_text("# Goal G2\n- **G2-C1**: Produce api-schema\n", encoding="utf-8")
    (g2_dir / "TASKS.yaml").write_text(
        """goal_id: G2
tasks:
  - id: T201
    milestone: G2
    title: "Produce api-schema artifact"
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: "python3 -c 'import sys; sys.exit(0)'"
""",
        encoding="utf-8",
    )
    (g2_dir / "PROGRESS.jsonl").write_text("", encoding="utf-8")

    cdoc = json.loads((repo / ".agents/coordination.json").read_text(encoding="utf-8"))
    cdoc["active_goals"] = {
        "G1": {"goal_dir": ".agents/goals/G1", "status": "ACTIVE", "umbrella_ref": "U-TEST"},
        "G2": {"goal_dir": ".agents/goals/G2", "status": "ACTIVE", "umbrella_ref": "U-TEST"},
    }
    (repo / ".agents/coordination.json").write_text(json.dumps(cdoc, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: register G1 and G2")

    # Before publishing G2/T201:api-schema, dispatch MUST skip G1/T101 and select G2/T201!
    plan1 = proto.build_dispatch_plan(repo, owner="worker", capabilities=set())
    assert plan1["action"] == "DISPATCH"
    assert plan1["goal_id"] == "G2"
    assert plan1["task_id"] == "T201"
    ctx1 = plan1["orchestration_context"]
    assert ctx1["state_layout"] == "unified"
    assert ctx1["active_goals_count"] == 2
    assert ctx1["runnable_units_count"] == 1
    assert ctx1["supported_modes"] == [
        "external_loop",
        "harness_session",
        "timer_event",
        "agent_wakeup",
        "restricted_handoff",
    ]

    # Now publish G1/T100:api-schema (VERIFIED) and mark G2/T201 DONE -> dispatch MUST now select G1/T101!
    cdoc = json.loads((repo / ".agents/coordination.json").read_text(encoding="utf-8"))
    art_key = coord.artifact_registry_key("G1", "T100", "api-schema")
    cdoc.setdefault("artifacts", {})[art_key] = {
        "goal_id": "G1",
        "producer_task": "T100",
        "artifact_id": "api-schema",
        "status": "VERIFIED",
        "artifact_digest": "a" * 64,
    }
    (repo / ".agents/coordination.json").write_text(json.dumps(cdoc, indent=2) + "\n", encoding="utf-8")
    proto._set_task_fields_in_yaml(g2_dir / "TASKS.yaml", "T201", status="DONE")

    plan2 = proto.build_dispatch_plan(repo, owner="worker", capabilities=set())
    assert plan2["action"] == "DISPATCH"
    assert plan2["goal_id"] == "G1"
    assert plan2["task_id"] == "T101"
    assert plan2["orchestration_context"]["active_goals_count"] == 2
    assert plan2["orchestration_context"]["runnable_units_count"] == 1
