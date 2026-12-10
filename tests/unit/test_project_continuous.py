"""Tests for Forge v0.3.0 project-level operational contract, input triage, and continuous control.

Contract coverage: [F1-C4][F3-C4][F1-C5][F3-C5]
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_proto() -> Any:
    spec = importlib.util.spec_from_file_location("v03_proto", REPO_ROOT / "runtime/scripts/proto.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


proto = _load_proto()


def _init_repo(root: Path, *, policy: dict[str, Any] | None = None, lock: dict[str, Any] | None = None, tasks_yaml: str = 'goal_id: ""\ntasks: []\n') -> None:
    subprocess.run(["git", "init", "-q", "-b", "dev/auto-dev"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    (root / ".agents/current").mkdir(parents=True, exist_ok=True)
    cfg = json.loads((REPO_ROOT / "templates/.agents/config.json").read_text(encoding="utf-8"))
    if policy:
        cfg["project_policy"].update(policy)
    (root / ".agents/config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    lock_obj = lock or {
        "schema_version": 2,
        "status": "halted",
        "owner": "",
        "task_id": "",
        "fencing_token": 1,
        "acquired_at": "",
        "heartbeat_at": "",
        "expire_at": "",
    }
    (root / ".agents/lock.json").write_text(json.dumps(lock_obj, indent=2) + "\n", encoding="utf-8")
    (root / ".agents/current/TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    (root / ".agents/current/GOAL.md").write_text("# Goal\n", encoding="utf-8")
    (root / ".agents/current/DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (root / ".agents/current/HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    (root / ".agents/current/PROGRESS.jsonl").write_text("", encoding="utf-8")


def test_project_decide_priority_order_and_revocation_precedence(tmp_path: Path) -> None:
    """[F1-C5][F3-C5] Verify exact §5A priority order: explicit_stop/revocation > active lease > active work > rollover > wait > single-goal stop."""
    future = (datetime.now(UTC) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    active_tasks = """goal_id: G1
tasks:
  - id: T101
    status: TODO
    depends_on: []
"""
    # 1. Explicit stop & authorization revocation ALWAYS beat active work and completed/halted continuous wake
    _init_repo(
        tmp_path,
        policy={"mode": "bounded_continuous", "authorization_ref": "AUTH-1", "explicit_stop": True},
        lock={"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""},
        tasks_yaml=active_tasks,
    )
    res_stop = proto.compute_project_decision(tmp_path, allow_any_branch=True)
    assert res_stop["project_action"] == "STOP_REVOKED"
    assert "explicit_stop" in res_stop["reason"]

    # Revocation on completed Goal in bounded_continuous mode MUST NOT roll over
    cfg_p = tmp_path / ".agents/config.json"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    cfg["project_policy"].update({"explicit_stop": False, "authorization_revoked": True})
    cfg_p.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""}),
        encoding="utf-8",
    )
    res_rev = proto.compute_project_decision(tmp_path, allow_any_branch=True)
    assert res_rev["project_action"] == "STOP_REVOKED"
    assert "authorization_revoked" in res_rev["reason"]

    # 2. Active unexpired lease -> WAIT_ACTIVE_LEASE
    cfg["project_policy"]["authorization_revoked"] = False
    cfg_p.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({
            "schema_version": 2, "status": "locked", "owner": "node-1", "task_id": "T101",
            "fencing_token": 3, "acquired_at": future, "heartbeat_at": future, "expire_at": future,
        }),
        encoding="utf-8",
    )
    assert proto.compute_project_decision(tmp_path, allow_any_branch=True)["project_action"] == "WAIT_ACTIVE_LEASE"

    # 3. Active Goal with claimable task -> EXECUTE_SLICE
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 3, "expire_at": ""}),
        encoding="utf-8",
    )
    res_exec = proto.compute_project_decision(tmp_path, allow_any_branch=True)
    assert res_exec["project_action"] == "EXECUTE_SLICE"
    assert res_exec["next"]["task_id"] == "T101"

    # 4. Delivered Goal under bounded_continuous -> ROLLOVER_ARCHIVE_AND_TRIAGE
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 3, "expire_at": ""}),
        encoding="utf-8",
    )
    assert proto.compute_project_decision(tmp_path, allow_any_branch=True)["project_action"] == "ROLLOVER_ARCHIVE_AND_TRIAGE"

    # 5. Dormant halted with no queued sources -> WAIT_FOR_WORK (no busy polling)
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 3, "expire_at": ""}),
        encoding="utf-8",
    )
    (tmp_path / ".agents/current/TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
    assert proto.compute_project_decision(tmp_path, allow_any_branch=True)["project_action"] == "WAIT_FOR_WORK"

    # 6. Dormant halted with pending_inputs_count > 0 -> TRIAGE_AND_INIT_GOAL
    res_triage = proto.compute_project_decision(tmp_path, pending_inputs_count=2, allow_any_branch=True)
    assert res_triage["project_action"] == "TRIAGE_AND_INIT_GOAL"

    # 7. Single-Goal mode completed -> STOP_GOAL_COMPLETED
    cfg["project_policy"]["mode"] = "single_goal"
    cfg_p.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 3, "expire_at": ""}),
        encoding="utf-8",
    )
    assert proto.compute_project_decision(tmp_path, allow_any_branch=True)["project_action"] == "STOP_GOAL_COMPLETED"


def test_triage_input_dedup_revision_reopen_and_idempotent_writeback(tmp_path: Path) -> None:
    """[F1-C4][F3-C4][F1-C5][F3-C5] Source triage deduplicates same revision, re-opens new revision, and retries failed writebacks without re-developing."""
    _init_repo(
        tmp_path,
        policy={"mode": "bounded_continuous", "authorization_ref": "AUTH-2", "allowed_sources": ["github_issue", "pr_review"]},
    )

    # Disallowed source type cannot be accepted as queued_next
    assert proto.cmd_triage_input(
        tmp_path,
        source_id="slack#99",
        source_type="slack_chat",
        revision="r1",
        disposition="queued_next",
    ) == 1

    # Valid GitHub issue triaged as queued_next -> triggers TRIAGE_AND_INIT_GOAL
    assert proto.cmd_triage_input(
        tmp_path,
        source_id="gh#42",
        source_type="github_issue",
        revision="rev1",
        disposition="queued_next",
        source_ref="https://github.com/org/repo/issues/42",
        rationale="confirmed bug affecting checkout",
    ) == 0
    dec = proto.compute_project_decision(tmp_path, allow_any_branch=True)
    assert dec["project_action"] == "TRIAGE_AND_INIT_GOAL"
    assert dec["queued_sources"] == ["gh#42"]

    # Duplicate same (source_id, revision, disposition) is idempotent
    pstate_before = proto.load_project_state(tmp_path)
    assert proto.cmd_triage_input(
        tmp_path,
        source_id="gh#42",
        source_type="github_issue",
        revision="rev1",
        disposition="queued_next",
    ) == 0
    assert proto.load_project_state(tmp_path) == pstate_before

    # New revision of previously rejected source re-opens evaluation
    assert proto.cmd_triage_input(
        tmp_path,
        source_id="gh#43",
        source_type="github_issue",
        revision="rev1",
        disposition="rejected_invalid",
        rationale="missing repro",
    ) == 0
    assert proto.cmd_triage_input(
        tmp_path,
        source_id="gh#43",
        source_type="github_issue",
        revision="rev2",
        disposition="queued_next",
        rationale="repro added in rev2",
    ) == 0
    assert proto.load_project_state(tmp_path)["sources"]["gh#43"]["disposition"] == "queued_next"

    # Record failed external writeback -> project-decide returns RETRY_WRITEBACK (before rollover/triage)
    assert proto.cmd_record_writeback(
        tmp_path,
        wb_id="wb-gh-42",
        source_id="gh#42",
        goal_id="G1",
        candidate="abc1234",
        delivery_state="released",
        status="failed",
        error="503 transient",
    ) == 0
    dec_wb = proto.compute_project_decision(tmp_path, allow_any_branch=True)
    assert dec_wb["project_action"] == "RETRY_WRITEBACK"
    assert dec_wb["pending_writebacks"] == ["wb-gh-42"]

    # Completing writeback idempotently increments attempts and clears RETRY_WRITEBACK
    assert proto.cmd_record_writeback(
        tmp_path,
        wb_id="wb-gh-42",
        source_id="gh#42",
        goal_id="G1",
        candidate="abc1234",
        delivery_state="released",
        status="completed",
    ) == 0
    wb_rec = proto.load_project_state(tmp_path)["pending_writebacks"][0]
    assert wb_rec["status"] == "completed"
    assert wb_rec["attempts"] == 2
    assert proto.compute_project_decision(tmp_path, allow_any_branch=True)["project_action"] == "TRIAGE_AND_INIT_GOAL"
