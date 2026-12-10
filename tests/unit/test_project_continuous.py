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


def test_project_decide_release_or_recover_and_blocked_goal_priority(tmp_path: Path) -> None:
    """[F1-C5] Verify RELEASE_OR_RECOVER and BLOCKED_GOAL priority order in compute_project_decision."""
    # 1. READY_TO_RELEASE (all tasks DONE, no T999/release gate) -> RELEASE_OR_RECOVER
    done_tasks = """goal_id: G1
tasks:
  - id: T101
    status: DONE
    depends_on: []
"""
    _init_repo(
        tmp_path,
        policy={"mode": "bounded_continuous", "authorization_ref": "AUTH-3"},
        lock={"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""},
        tasks_yaml=done_tasks,
    )
    res_rel = proto.compute_project_decision(tmp_path, allow_any_branch=True)
    assert res_rel["project_action"] == "RELEASE_OR_RECOVER"
    assert res_rel["next"]["decision"] == "READY_TO_RELEASE"

    # 2. RECOVER_RELEASE (expired releasing lock) -> RELEASE_OR_RECOVER
    past = (datetime.now(UTC) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({
            "schema_version": 2, "status": "releasing", "owner": "node-old", "task_id": "",
            "fencing_token": 3, "acquired_at": past, "heartbeat_at": past, "expire_at": past,
        }),
        encoding="utf-8",
    )
    res_rec = proto.compute_project_decision(tmp_path, allow_any_branch=True)
    assert res_rec["project_action"] == "RELEASE_OR_RECOVER"
    assert res_rec["next"]["decision"] == "RECOVER_RELEASE"

    # 3. BLOCKED_ALL -> BLOCKED_GOAL (defect_or_evidence_blocked)
    blocked_tasks = """goal_id: G1
tasks:
  - id: T101
    status: BLOCKED
    depends_on: []
"""
    (tmp_path / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 4, "expire_at": ""}),
        encoding="utf-8",
    )
    (tmp_path / ".agents/current/TASKS.yaml").write_text(blocked_tasks, encoding="utf-8")
    res_blk = proto.compute_project_decision(tmp_path, allow_any_branch=True)
    assert res_blk["project_action"] == "BLOCKED_GOAL"
    assert res_blk["block_kind"] == "defect_or_evidence_blocked"

    # 4. SKIP_CAPABILITY -> BLOCKED_GOAL (capability_blocked)
    cap_tasks = """goal_id: G1
tasks:
  - id: T101
    status: TODO
    node_requirement: gpu_runner
    depends_on: []
"""
    (tmp_path / ".agents/current/TASKS.yaml").write_text(cap_tasks, encoding="utf-8")
    res_cap = proto.compute_project_decision(tmp_path, capabilities=set(), allow_any_branch=True)
    assert res_cap["project_action"] == "BLOCKED_GOAL"
    assert res_cap["block_kind"] == "capability_blocked"


def test_archive_with_project_state_passes_verify_diff(tmp_path: Path) -> None:
    """[F1-C5] cmd_archive updating .agents/project-state.json passes verify_diff cleanly."""
    done_tasks = """goal_id: G1
tasks:
  - id: T101
    status: DONE
    depends_on: []
"""
    _init_repo(
        tmp_path,
        policy={"mode": "bounded_continuous", "authorization_ref": "AUTH-4"},
        lock={"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 5, "expire_at": ""},
        tasks_yaml=done_tasks,
    )
    proto.save_project_state(
        tmp_path,
        {
            "schema_version": 1,
            "authorization_ref": "AUTH-4",
            "last_completed_goal": "",
            "last_archived_goal": "",
            "sources": {},
            "pending_writebacks": [],
        },
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "chore: baseline completed G1"], cwd=tmp_path, check=True)

    rc = proto.cmd_archive(tmp_path)
    assert rc == 0
    ps = proto.load_project_state(tmp_path)
    assert ps["last_archived_goal"] == "G1"
    assert ps["last_completed_goal"] == "G1"

    errs = proto.verify_diff(tmp_path, base_ref="HEAD")
    assert errs == [], f"Unexpected verify_diff errors on archival with project-state.json: {errs}"


def test_ordinary_task_cannot_modify_config_or_project_state(tmp_path: Path) -> None:
    """[F1-C5] verify_diff --strict-scope blocks ordinary task turns from modifying .agents/config.json or .agents/project-state.json."""
    tasks_yaml = """goal_id: G1
tasks:
  - id: T101
    status: TODO
    write_scope:
      - src/**
    depends_on: []
"""
    _init_repo(
        tmp_path,
        policy={"mode": "bounded_continuous", "authorization_ref": "AUTH-5"},
        lock={"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""},
        tasks_yaml=tasks_yaml,
    )
    proto.save_project_state(
        tmp_path,
        {
            "schema_version": 1,
            "authorization_ref": "AUTH-5",
            "last_completed_goal": "",
            "last_archived_goal": "",
            "sources": {},
            "pending_writebacks": [],
        },
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "chore: baseline G1"], cwd=tmp_path, check=True)

    # Modify .agents/config.json -> blocked by strict-scope
    cfg_path = tmp_path / ".agents/config.json"
    orig_cfg = cfg_path.read_text(encoding="utf-8")
    cfg = json.loads(orig_cfg)
    cfg["project_policy"]["explicit_stop"] = True
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    errs_cfg = proto.verify_diff(tmp_path, base_ref="HEAD", task_id="T101", strict_scope=True)
    assert any(".agents/config.json" in e for e in errs_cfg), f"Expected config.json violation, got: {errs_cfg}"
    cfg_path.write_text(orig_cfg, encoding="utf-8")

    # Modify .agents/project-state.json -> blocked by strict-scope
    ps_path = tmp_path / ".agents/project-state.json"
    orig_ps = ps_path.read_text(encoding="utf-8")
    ps = json.loads(orig_ps)
    ps["last_completed_goal"] = "FAKE"
    ps_path.write_text(json.dumps(ps, indent=2) + "\n", encoding="utf-8")
    errs_ps = proto.verify_diff(tmp_path, base_ref="HEAD", task_id="T101", strict_scope=True)
    assert any(".agents/project-state.json" in e for e in errs_ps), f"Expected project-state.json violation, got: {errs_ps}"
    ps_path.write_text(orig_ps, encoding="utf-8")


def test_revocation_blocks_lock_init_goal_and_dispatch(tmp_path: Path) -> None:
    """[F1-C5] explicit_stop and authorization_revoked block cmd_lock, cmd_init_goal, and build_dispatch_plan."""
    active_tasks = """goal_id: G1
tasks:
  - id: T101
    status: TODO
    depends_on: []
"""
    for flag in ("explicit_stop", "authorization_revoked"):
        repo = tmp_path / flag
        repo.mkdir()
        _init_repo(
            repo,
            policy={"mode": "bounded_continuous", "authorization_ref": "AUTH-6", flag: True},
            lock={"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""},
            tasks_yaml=active_tasks,
        )
        # 1. cmd_lock refuses with exit 1
        assert proto.cmd_lock(repo, owner="worker-1", task_id="T101", capabilities=set()) == 1

        # 2. build_dispatch_plan returns STOP / STOP_REVOKED
        plan = proto.build_dispatch_plan(repo, owner="coord", capabilities=set(), allow_any_branch=True)
        assert plan["action"] == "STOP"
        assert plan["decision"] == "STOP_REVOKED"
        assert flag in plan["reason"]

        # 3. cmd_init_goal refuses with exit 1 even when dormant
        (repo / ".agents/current/TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
        (repo / ".agents/lock.json").write_text(
            json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""}),
            encoding="utf-8",
        )
        spec_file = repo / "goal_spec.json"
        spec_file.write_text(
            json.dumps({
                "goal_id": "G2",
                "title": "Next Goal",
                "clauses": [{"id": "G2-C1", "text": "Do something"}],
                "tasks": [{"id": "T101", "title": "Task 1", "clauses": ["G2-C1"]}],
            }),
            encoding="utf-8",
        )
        assert proto.cmd_init_goal(repo, from_json=spec_file) == 1
