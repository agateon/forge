from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

import proto  # noqa: E402,F401
from forge_lib import check_ops  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return res.stdout.strip()


def _seed_multigoal_repo(tmp_path: Path, *, v1_status: str = "ACCEPTED", v1_t101_status: str = "DONE") -> str:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")

    (tmp_path / ".agents" / "archive" / "OLD").mkdir(parents=True)
    (tmp_path / ".agents" / "archive" / "OLD" / "GOAL.md").write_text("# Old\n", encoding="utf-8")

    g1 = tmp_path / ".agents" / "goals" / "G1"
    g2 = tmp_path / ".agents" / "goals" / "G2"
    g1.mkdir(parents=True)
    g2.mkdir(parents=True)

    (g1 / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: done\n", encoding="utf-8")
    (g1 / "TASKS.yaml").write_text(
        f"goal_id: G1\ntasks:\n  - id: T101\n    status: {v1_t101_status}\n  - id: T999\n    status: DONE\n",
        encoding="utf-8",
    )
    (g1 / "ACCEPTANCE.json").write_text(json.dumps({"goal_id": "G1", "obligations": {}}), encoding="utf-8")
    (g1 / "RELEASE.json").write_text(json.dumps({"goal_id": "G1", "verdict": "PASS"}), encoding="utf-8")

    (g2 / "GOAL.md").write_text("# Goal G2\n- **G2-C1**: paused\n", encoding="utf-8")
    (g2 / "TASKS.yaml").write_text("goal_id: G2\ntasks:\n  - id: T000\n    status: TODO\n", encoding="utf-8")

    (tmp_path / ".agents" / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "fencing_token": 10,
                "active_goals": {
                    "G1": {"goal_dir": ".agents/goals/G1", "status": v1_status},
                    "G2": {"goal_dir": ".agents/goals/G2", "status": "PAUSED"},
                },
                "leases": {},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "seed multigoal")
    return _git(tmp_path, "rev-parse", "HEAD")


def test_p0_1_real_commit_5a7b376_passes_verify_diff() -> None:
    """Real multi-goal archive commit 5a7b376 (V517 archived, V518 PAUSED retained) must pass verify_diff."""
    chk = subprocess.run(["git", "cat-file", "-t", "5a7b3763f86246390f6106991f78ae0cd783578a"], cwd=REPO_ROOT, capture_output=True)
    if chk.returncode != 0:
        return  # shallow clone without 5a7b376
    errs = check_ops.verify_diff(REPO_ROOT, base_ref="5a7b3763f86246390f6106991f78ae0cd783578a^1", target_ref="5a7b3763f86246390f6106991f78ae0cd783578a",
    )
    assert errs == [], errs


def test_p0_1_multigoal_archive_positive_retains_paused_goal(tmp_path: Path) -> None:
    base = _seed_multigoal_repo(tmp_path)
    shutil.move(str(tmp_path / ".agents/goals/G1"), str(tmp_path / ".agents/archive/G1"))
    coord = json.loads((tmp_path / ".agents/coordination.json").read_text(encoding="utf-8"))
    del coord["active_goals"]["G1"]
    (tmp_path / ".agents/coordination.json").write_text(json.dumps(coord, indent=2), encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "archive G1 keep G2")
    head = _git(tmp_path, "rev-parse", "HEAD")

    errs = check_ops.verify_diff(tmp_path, base_ref=base, target_ref=head)
    assert errs == [], errs


def test_p0_1_rejects_unarchived_removal_and_direct_replacement(tmp_path: Path) -> None:
    # Negative 1: Remove G1 without archiving
    r1 = tmp_path / "unarchived"
    r1.mkdir()
    base1 = _seed_multigoal_repo(r1)
    shutil.rmtree(r1 / ".agents/goals/G1")
    coord = json.loads((r1 / ".agents/coordination.json").read_text(encoding="utf-8"))
    del coord["active_goals"]["G1"]
    (r1 / ".agents/coordination.json").write_text(json.dumps(coord, indent=2), encoding="utf-8")
    _git(r1, "add", "-A")
    _git(r1, "commit", "-m", "drop G1 without archive")
    errs1 = check_ops.verify_diff(r1, base_ref=base1, target_ref=_git(r1, "rev-parse", "HEAD"))
    assert any("Goal transition violation" in e for e in errs1), errs1

    # Negative 2: Direct replacement (remove G1 and add G3 in same commit)
    r2 = tmp_path / "direct_replace"
    r2.mkdir()
    base2 = _seed_multigoal_repo(r2)
    shutil.move(str(r2 / ".agents/goals/G1"), str(r2 / ".agents/archive/G1"))
    g3 = r2 / ".agents/goals/G3"
    g3.mkdir(parents=True)
    (g3 / "TASKS.yaml").write_text("goal_id: G3\ntasks:\n  - id: T000\n    status: TODO\n", encoding="utf-8")
    coord2 = json.loads((r2 / ".agents/coordination.json").read_text(encoding="utf-8"))
    del coord2["active_goals"]["G1"]
    coord2["active_goals"]["G3"] = {"goal_dir": ".agents/goals/G3", "status": "ACTIVE"}
    (r2 / ".agents/coordination.json").write_text(json.dumps(coord2, indent=2), encoding="utf-8")
    _git(r2, "add", "-A")
    _git(r2, "commit", "-m", "replace G1 with G3")
    errs2 = check_ops.verify_diff(r2, base_ref=base2, target_ref=_git(r2, "rev-parse", "HEAD"))
    assert any("Goal transition violation" in e for e in errs2), errs2


def test_p0_1_rejects_unfinished_archive_tampered_archive_and_retained_goal_mutation(tmp_path: Path) -> None:
    # Negative 3: Unfinished G1 archived without ARCHIVE_META.json
    r3 = tmp_path / "unfinished"
    r3.mkdir()
    base3 = _seed_multigoal_repo(r3, v1_t101_status="TODO")
    shutil.move(str(r3 / ".agents/goals/G1"), str(r3 / ".agents/archive/G1"))
    coord3 = json.loads((r3 / ".agents/coordination.json").read_text(encoding="utf-8"))
    del coord3["active_goals"]["G1"]
    (r3 / ".agents/coordination.json").write_text(json.dumps(coord3, indent=2), encoding="utf-8")
    _git(r3, "add", "-A")
    _git(r3, "commit", "-m", "archive unfinished G1")
    errs3 = check_ops.verify_diff(r3, base_ref=base3, target_ref=_git(r3, "rev-parse", "HEAD"))
    assert any("unfinished tasks" in e for e in errs3), errs3

    # Negative 4: Tampering with existing .agents/archive/OLD/GOAL.md during archive
    r4 = tmp_path / "tamper_archive"
    r4.mkdir()
    base4 = _seed_multigoal_repo(r4)
    shutil.move(str(r4 / ".agents/goals/G1"), str(r4 / ".agents/archive/G1"))
    (r4 / ".agents/archive/OLD/GOAL.md").write_text("# Tampered\n", encoding="utf-8")
    coord4 = json.loads((r4 / ".agents/coordination.json").read_text(encoding="utf-8"))
    del coord4["active_goals"]["G1"]
    (r4 / ".agents/coordination.json").write_text(json.dumps(coord4, indent=2), encoding="utf-8")
    _git(r4, "add", "-A")
    _git(r4, "commit", "-m", "tamper archive")
    errs4 = check_ops.verify_diff(r4, base_ref=base4, target_ref=_git(r4, "rev-parse", "HEAD"))
    assert any("read-only" in e for e in errs4), errs4

    # Negative 5: Unauthorized modification of retained coexisting G2 during archive of G1
    r5 = tmp_path / "mutate_retained"
    r5.mkdir()
    base5 = _seed_multigoal_repo(r5)
    shutil.move(str(r5 / ".agents/goals/G1"), str(r5 / ".agents/archive/G1"))
    (r5 / ".agents/goals/G2/GOAL.md").write_text("# Sneaky edit\n", encoding="utf-8")
    coord5 = json.loads((r5 / ".agents/coordination.json").read_text(encoding="utf-8"))
    del coord5["active_goals"]["G1"]
    (r5 / ".agents/coordination.json").write_text(json.dumps(coord5, indent=2), encoding="utf-8")
    _git(r5, "add", "-A")
    _git(r5, "commit", "-m", "mutate G2 during G1 archive")
    errs5 = check_ops.verify_diff(r5, base_ref=base5, target_ref=_git(r5, "rev-parse", "HEAD"))
    assert any("retained coexisting Goal 'G2'" in e for e in errs5), errs5


def test_p0_1_legacy_single_goal_direct_replacement_still_rejected(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    cur = tmp_path / ".agents/current"
    cur.mkdir(parents=True)
    (cur / "TASKS.yaml").write_text("goal_id: G1\ntasks:\n  - id: T101\n    status: DONE\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "g1")
    base = _git(tmp_path, "rev-parse", "HEAD")

    (cur / "TASKS.yaml").write_text("goal_id: G2\ntasks:\n  - id: T101\n    status: TODO\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "replace g1->g2")
    errs = check_ops.verify_diff(tmp_path, base_ref=base, target_ref=_git(tmp_path, "rev-parse", "HEAD"))
    assert any("Goal transition violation" in e for e in errs), errs
