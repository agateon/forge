#!/usr/bin/env python3
"""Contract tests for V517-C3: re-entrant thin continuous autonomy loop,
intake authorization, non-blocking scheduling, clarification/auto-resume,
PR-native delivery/review closure, crash/restart idempotency, and host neutrality.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))


def _load_proto():
    spec = importlib.util.spec_from_file_location("v517_proto", RUNTIME_SCRIPTS / "proto.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["v517_proto"] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_forge_loop():
    spec = importlib.util.spec_from_file_location("v517_forge_loop", RUNTIME_SCRIPTS / "forge-loop.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def _init_project_repo(tmp_path: Path, *, mode: str = "bounded_continuous", auth_ref: str = "auth:user-2026") -> Path:
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.email", "bot@example.com")
    _git(repo, "config", "user.name", "Bot")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")

    agents = repo / ".agents"
    goal_dir = agents / "goals" / "G1"
    goal_dir.mkdir(parents=True)
    cfg = {
        "protocol": {"integration_branch": "dev/auto-dev"},
        "project_policy": {
            "mode": mode,
            "authorization_ref": auth_ref,
            "explicit_stop": False,
            "authorization_revoked": False,
            "allowed_sources": ["natural_language", "design_doc", "external_feed", "github_issue", "pr_review"],
        },
    }
    (agents / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    coord = {
        "schema_version": 2,
        "primary_goal_id": "G1",
        "goals": {"G1": {"id": "G1", "path": ".agents/goals/G1", "status": "ACTIVE"}},
        "lock": {"status": "halted", "task_id": "", "owner": "", "fencing_token": 1, "base_sha": ""},
    }
    (agents / "coordination.json").write_text(json.dumps(coord, indent=2), encoding="utf-8")
    (goal_dir / "TASKS.yaml").write_text("goal_id: G1\ntasks: []\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init project repo")
    return repo


# contract: V517-C3
def test_v517_c3_cross_round_stall_detection() -> None:
    """Cross-round stall detector stops cleanly after max_stall_rounds unchanged fingerprints."""
    loop = _load_forge_loop()
    fp1 = ("a" * 40, "EXECUTE_SLICE", "T101", "CLAIM", 0)
    fp2 = ("b" * 40, "EXECUTE_SLICE", "T102", "CLAIM", 0)

    stop, cnt, code = loop.evaluate_cross_round_stall(None, fp1, 0, max_stall_rounds=3)
    assert (stop, cnt, code) == (False, 0, "PROGRESS")

    stop, cnt, code = loop.evaluate_cross_round_stall(fp1, fp1, cnt, max_stall_rounds=3)
    assert (stop, cnt, code) == (False, 1, "STALL_COUNTING")

    stop, cnt, code = loop.evaluate_cross_round_stall(fp1, fp1, cnt, max_stall_rounds=3)
    assert (stop, cnt, code) == (False, 2, "STALL_COUNTING")

    stop, cnt, code = loop.evaluate_cross_round_stall(fp1, fp1, cnt, max_stall_rounds=3)
    assert (stop, cnt, code) == (True, 3, "CROSS_ROUND_STALL_STOP")

    # Advancing fingerprint resets stall counter
    stop, cnt, code = loop.evaluate_cross_round_stall(fp1, fp2, cnt, max_stall_rounds=3)
    assert (stop, cnt, code) == (False, 0, "PROGRESS")


# contract: V517-C3
def test_v517_c3_no_sqlite_no_daemon_and_non_issue_inputs_with_non_blocking_queue(tmp_path: Path) -> None:
    """Bounded continuous mode accepts natural_language, design_doc, and external_feed inputs,
    skips blocked/awaiting_clarification sources without stalling runnable demands,
    deduplicates identical revisions, and enforces revocable authorization.
    """
    # Architecture redline: zero SQLite or daemon usage in forge-loop/writeback_ops
    for rel in ("runtime/scripts/forge-loop.py", "runtime/scripts/forge_lib/writeback_ops.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "import sqlite3" not in src
        assert "from sqlite3" not in src

    proto = _load_proto()
    from forge_lib import writeback_ops

    repo = _init_project_repo(tmp_path)

    # Queue one blocked/clarification source and one runnable natural_language source
    pstate = {
        "schema_version": 1,
        "authorization_ref": "auth:user-2026",
        "sources": {
            "nl:blocked-1": {
                "source_type": "natural_language",
                "revision": "r1",
                "disposition": "queued_next",
                "awaiting_clarification": True,
                "clarification_asked": True,
            },
            "doc:runnable-2": {
                "source_type": "design_doc",
                "revision": "r1",
                "disposition": "queued_next",
            },
        },
        "pending_writebacks": [],
    }
    writeback_ops.save_project_state(repo, pstate)

    # Non-blocking scheduling: blocked source is skipped, runnable design_doc triggers TRIAGE_AND_INIT_GOAL
    dec = writeback_ops.compute_project_decision(repo, allow_any_branch=True)
    assert dec["project_action"] == "TRIAGE_AND_INIT_GOAL"
    assert dec["queued_sources"] == ["doc:runnable-2"]
    assert "nl:blocked-1" not in dec["queued_sources"]

    # Unauthorized source_type rejected for actionable disposition
    rc_bad = writeback_ops.cmd_triage_input(
        repo,
        source_id="unauth:x",
        source_type="unknown_webhook",
        revision="r1",
        disposition="queued_next",
    )
    assert rc_bad == 1

    # Duplicate revision deduplicated idempotently
    rc_dup = writeback_ops.cmd_triage_input(
        repo,
        source_id="doc:runnable-2",
        source_type="design_doc",
        revision="r1",
        disposition="queued_next",
    )
    assert rc_dup == 0

    # Natural language, design_doc, external_feed accepted via inputs_file discovery
    inputs_file = tmp_path / "inputs.json"
    inputs_file.write_text(
        json.dumps([
            {"source_id": "nl:1", "source_type": "natural_language", "revision": "v1", "title": "Add export"},
            {"source_id": "feed:1", "source_type": "external_feed", "revision": "v1", "title": "Advisory"},
        ]),
        encoding="utf-8",
    )
    disc = writeback_ops.discover_inputs(repo, inputs_file=inputs_file, fetch_github=False)
    assert {x["source_id"] for x in disc["actionable"]} == {"nl:1", "feed:1"}

    # Revoking authorization immediately wins with STOP_REVOKED
    cfg_path = repo / ".agents/config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["project_policy"]["authorization_revoked"] = True
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    dec_revoked = writeback_ops.compute_project_decision(repo, allow_any_branch=True)
    assert dec_revoked["project_action"] == "STOP_REVOKED"


# contract: V517-C3
def test_v517_c3_single_clarification_auto_resume() -> None:
    """Blocked demands ask at most one focused clarification and auto-resume on new revision."""
    _load_proto()
    from forge_lib import writeback_ops

    r1 = writeback_ops.evaluate_single_clarification_resume(
        {"revision": "v1", "awaiting_clarification": True, "clarification_asked": False},
        incoming_revision="v1",
    )
    assert r1 == {"action": "ASK_SINGLE_CLARIFICATION", "ask_clarification": True, "auto_resume": False}

    r2 = writeback_ops.evaluate_single_clarification_resume(
        {"revision": "v1", "awaiting_clarification": True, "clarification_asked": True},
        incoming_revision="v1",
    )
    assert r2 == {"action": "WAIT_WITHOUT_REASK", "ask_clarification": False, "auto_resume": False}

    r3 = writeback_ops.evaluate_single_clarification_resume(
        {"revision": "v1", "awaiting_clarification": True, "clarification_asked": True},
        incoming_revision="v2",
    )
    assert r3 == {"action": "AUTO_RESUME", "ask_clarification": False, "auto_resume": True}


# contract: V517-C3
def test_v517_c3_pr_native_closure_review_feedback_and_auto_merge() -> None:
    """PR-native close only after verified merge to authorized target branch;
    review feedback updates existing PR in-place; autonomous merge runs when pre-authorized and protection allows.
    """
    _load_proto()
    from forge_lib import writeback_ops

    # Cannot close before merge
    c1 = writeback_ops.evaluate_pr_native_closure(
        pr_merged=False, merged_to_branch="", authorized_target_branch="main"
    )
    assert c1["can_close_source"] is False

    # Cannot close if merged to wrong branch
    c2 = writeback_ops.evaluate_pr_native_closure(
        pr_merged=True, merged_to_branch="dev/scratch", authorized_target_branch="main"
    )
    assert c2["can_close_source"] is False

    # Review feedback updates existing PR in-place (no duplicate PR)
    c3 = writeback_ops.evaluate_pr_native_closure(
        pr_merged=False,
        merged_to_branch="",
        authorized_target_branch="main",
        has_existing_pr=True,
        is_review_feedback=True,
    )
    assert c3["delivery_action"] == "UPDATE_EXISTING_PR_IN_PLACE"
    assert c3["in_place_pr_update"] is True
    assert c3["can_close_source"] is False

    # Autonomous merge allowed when pre-authorized, checks pass, and branch protection allows
    c4 = writeback_ops.evaluate_pr_native_closure(
        pr_merged=False,
        merged_to_branch="",
        authorized_target_branch="main",
        checks_passed=True,
        pre_authorized_merge=True,
        branch_protection_allows_auto_merge=True,
        has_existing_pr=True,
    )
    assert c4["can_auto_merge"] is True
    assert c4["delivery_action"] == "AUTO_MERGE_AUTHORIZED_PR"

    # Verified merge into authorized target branch allows closing source
    c5 = writeback_ops.evaluate_pr_native_closure(
        pr_merged=True, merged_to_branch="main", authorized_target_branch="main"
    )
    assert c5["can_close_source"] is True
    assert c5["delivery_action"] == "CLOSE_AFTER_VERIFIED_MERGE"


# contract: V517-C3
def test_v517_c3_host_neutral_backend_detection(tmp_path: Path) -> None:
    """Host neutrality covers offline, bare_git, gitea, and github."""
    _load_proto()
    from forge_lib import writeback_ops

    repo = _init_project_repo(tmp_path)
    assert writeback_ops.resolve_host_neutral_backend(repo, offline=True) == "offline"
    assert writeback_ops.resolve_host_neutral_backend(repo, offline=False) == "offline"

    _git(repo, "remote", "add", "origin", "/tmp/bare-repo.git")
    assert writeback_ops.resolve_host_neutral_backend(repo) == "bare_git"

    _git(repo, "remote", "set-url", "origin", "https://gitea.internal/org/repo.git")
    assert writeback_ops.resolve_host_neutral_backend(repo) == "gitea"

    _git(repo, "remote", "set-url", "origin", "https://github.com/agateon/forge.git")
    assert writeback_ops.resolve_host_neutral_backend(repo) == "github"
