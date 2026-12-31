"""V6B1-C2 regression tests: original intent preservation (M3) and deterministic goal_revision concurrency guard (M4)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

import proto  # noqa: E402
from forge_lib import coordination, driver_ops, intent_control  # noqa: E402


def _init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-b", "dev/auto-dev"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / ".agents").mkdir(parents=True, exist_ok=True)
    (root / ".agents" / "config.json").write_text(
        json.dumps({"integration_branch": "dev/auto-dev", "default_branch": "main"}),
        encoding="utf-8",
    )
    coord = {
        "schema_version": 1,
        "fencing_token": 10,
        "active_goals": {
            "G1": {"goal_dir": ".agents/goals/G1", "status": "ACTIVE", "goal_revision": 1}
        },
        "leases": {},
        "max_concurrency": 1,
    }
    (root / ".agents" / "coordination.json").write_text(json.dumps(coord, indent=2), encoding="utf-8")
    (root / ".agents" / "goals" / "G1" / "evidence").mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)


def test_v6b1_c2_original_intent_and_sensitive_controlled_ref(tmp_path: Path) -> None:
    # contract: V6B1-C2
    _init_git_repo(tmp_path)
    # Normal natural language intent
    p1 = intent_control.record_original_intent(
        tmp_path,
        "G1",
        raw_intent="Build a clean Qt calculator with great UX; discover environment automatically",
        authorization_boundary="local-repo-only",
        must_preserve=["Qt", "calculator"],
    )
    assert p1["goal_revision"] == 1
    brief = intent_control.render_intent_brief(tmp_path, "G1")
    assert "rev=1" in brief
    assert "Qt calculator" in brief

    # Sensitive intent must never store raw text in INTENT.json
    p2 = intent_control.record_original_intent(
        tmp_path,
        "G1",
        raw_intent="TOP-SECRET-CLIENT-KEY-12345",
        sensitive=True,
    )
    assert p2["original_intent"] == ""
    assert p2["controlled_ref"].startswith("controlled-local-intent:sha256:")
    raw_file = intent_control.intent_path(tmp_path, "G1").read_text(encoding="utf-8")
    assert "TOP-SECRET-CLIENT-KEY-12345" not in raw_file


def test_v6b1_c2_revise_bumps_revision_fencing_and_invalidates_targeted_evidence_only(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    intent_control.record_original_intent(tmp_path, "G1", raw_intent="Initial calculator goal")
    ev_dir = tmp_path / ".agents" / "goals" / "G1" / "evidence"
    ev_ui = ev_dir / "ui-check.json"
    ev_core = ev_dir / "core-math.json"
    ev_ui.write_text('{"ok": true}\n', encoding="utf-8")
    ev_core.write_text('{"ok": true}\n', encoding="utf-8")

    out = intent_control.revise_goal_intent(
        tmp_path,
        "G1",
        correction="Switch layout to scientific mode with keyboard shortcuts",
        affected_tasks=["T102"],
        invalidate_evidence=["ui-check.json"],
    )
    assert out["ok"] is True
    assert out["previous_revision"] == 1
    assert out["goal_revision"] == 2
    assert out["fencing_token"] == 11
    inv_paths = [r["path"] for r in out["invalidated_evidence"]]
    assert inv_paths == [".agents/goals/G1/evidence/ui-check.json"]
    # Unaffected core evidence is untouched
    assert ev_core.is_file()
    coord = coordination.load_coordination(tmp_path)
    assert coord["active_goals"]["G1"]["goal_revision"] == 2
    assert coord["fencing_token"] == 11


def test_v6b1_c2_driver_settle_deterministically_blocks_stale_goal_revision(tmp_path: Path, capsys) -> None:
    _init_git_repo(tmp_path)
    intent_control.record_original_intent(tmp_path, "G1", raw_intent="Original goal")
    # User injects correction while an in-flight worker still holds goal_revision=1
    intent_control.revise_goal_intent(tmp_path, "G1", correction="Add dark theme requirement")

    rf = tmp_path / ".tmp" / "worker-result.json"
    rf.parent.mkdir(parents=True, exist_ok=True)
    rf.write_text(
        json.dumps({
            "schema_version": 1,
            "delivery_type": "implement",
            "task_id": "T101",
            "owner": "worker-1",
            "epoch": 10,
            "goal_revision": 1,
            "base_sha": "0" * 40,
            "verdict": "DONE",
            "summary": "Finished under old revision",
            "evidence_refs": [],
        }),
        encoding="utf-8",
    )
    driver_ops.bind_facade(proto)
    rc = driver_ops.cmd_driver_settle(
        tmp_path,
        owner="worker-1",
        result_file=str(rf),
        goal_id="G1",
        task_id="T101",
        as_json=True,
        no_push=True,
    )
    captured = json.loads(capsys.readouterr().out)
    assert rc == 2
    assert captured["ok"] is False
    assert captured["error_code"] == "STALE_GOAL_REVISION"
    assert captured["claimed_goal_revision"] == 1
    assert captured["current_goal_revision"] == 2
