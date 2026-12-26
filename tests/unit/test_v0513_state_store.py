"""Unit tests for Goal V513-C1: forge_lib.state_store unified storage adapter."""
# contract: V513-C1

from __future__ import annotations

import ast
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

import proto  # noqa: E402
from forge_lib import coordination, state_store  # noqa: E402


def test_state_store_stdlib_only_ast() -> None:
    """state_store.py must contain zero third-party (non-stdlib) imports."""
    src_path = RUNTIME_SCRIPTS / "forge_lib" / "state_store.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=str(src_path))
    stdlib = set(sys.stdlib_module_names)
    non_stdlib: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top not in stdlib:
                    non_stdlib.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue
            if node.module:
                top = node.module.split(".", 1)[0]
                if top not in stdlib:
                    non_stdlib.append(node.module)
    assert non_stdlib == [], f"Unexpected non-stdlib imports in state_store.py: {non_stdlib}"


def test_state_store_legacy_layout(tmp_path: Path) -> None:
    """Legacy layout (.agents/lock.json + .agents/current/) round-trips through state_store and proto."""
    agents = tmp_path / ".agents"
    cur = agents / "current"
    cur.mkdir(parents=True)
    lock_payload = {
        "schema_version": 2,
        "status": "unlocked",
        "owner": "",
        "task_id": "",
        "fencing_token": 7,
        "acquired_at": "",
        "heartbeat_at": "",
        "expire_at": "",
        "base_sha": "",
    }
    state_store.save_control_state(tmp_path, lock_payload)

    assert not state_store.is_unified_state(tmp_path)
    assert state_store.has_legacy_state(tmp_path)
    assert not state_store.has_dual_state(tmp_path)
    assert state_store.state_layout(tmp_path) == "legacy"
    assert state_store.has_lock_state(tmp_path)
    assert state_store.resolve_lock_rel(tmp_path) == ".agents/lock.json"
    assert state_store.resolve_lock_path(tmp_path) == agents / "lock.json"
    assert state_store.resolve_goal_dir(tmp_path) == cur
    assert state_store.resolve_goal_rel(tmp_path) == ".agents/current"

    loaded = state_store.load_control_state(tmp_path)
    assert loaded["fencing_token"] == 7

    view, is_unified = state_store.load_lock_state(tmp_path)
    assert is_unified is False
    assert view["status"] == "unlocked"
    assert view["fencing_token"] == 7

    # proto delegation parity
    assert proto._has_lock_state(tmp_path) is True
    assert proto._resolve_goal_dir(tmp_path) == cur
    assert proto._resolve_goal_rel(tmp_path) == ".agents/current"
    p_view, p_unified = proto._load_lock_state(tmp_path)
    assert p_unified is False
    assert p_view == view

    updated = dict(lock_payload, status="locked", owner="worker-1", task_id="T101", fencing_token=8)
    proto._write_lock_state(tmp_path, updated)
    reloaded, _ = state_store.load_lock_state(tmp_path)
    assert reloaded["status"] == "locked"
    assert reloaded["owner"] == "worker-1"
    assert reloaded["fencing_token"] == 8
    assert not (agents / "coordination.json").exists()


def test_state_store_unified_layout_and_lock_transitions(tmp_path: Path) -> None:
    """Unified layout (.agents/coordination.json + .agents/goals/<gid>/) never creates .agents/lock.json."""
    agents = tmp_path / ".agents"
    g1_dir = agents / "goals" / "G1"
    g2_dir = agents / "goals" / "G2"
    g1_dir.mkdir(parents=True)
    g2_dir.mkdir(parents=True)

    coord = {
        "schema_version": 1,
        "max_concurrency": 1,
        "fencing_token": 10,
        "active_goals": {
            "G1": {"status": "COMPLETED", "umbrella_ref": None, "goal_dir": ".agents/goals/G1"},
            "G2": {"status": "ACTIVE", "umbrella_ref": None, "goal_dir": ".agents/goals/G2"},
        },
        "leases": {},
        "resources": {},
        "committed_tx_ids": [],
    }
    state_store.save_coordination(tmp_path, coord)

    assert state_store.is_unified_state(tmp_path)
    assert not state_store.has_legacy_state(tmp_path)
    assert not state_store.has_dual_state(tmp_path)
    assert state_store.state_layout(tmp_path) == "unified"
    assert state_store.has_lock_state(tmp_path)
    assert state_store.resolve_lock_rel(tmp_path) == ".agents/coordination.json"
    assert state_store.resolve_lock_path(tmp_path) == agents / "coordination.json"
    # Prefers ACTIVE goal G2 over COMPLETED G1
    assert state_store.resolve_goal_dir(tmp_path) == g2_dir
    assert state_store.resolve_goal_rel(tmp_path) == ".agents/goals/G2"
    assert state_store.resolve_goal_dir(tmp_path, goal_id="G1") == g1_dir
    assert state_store.resolve_goal_rel(tmp_path, goal_id="G1") == ".agents/goals/G1"

    now = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)
    proto._write_lock_state(
        tmp_path,
        {
            "status": "locked",
            "owner": "worker-t101",
            "task_id": "T101",
            "goal_id": "G2",
            "fencing_token": 11,
            "base_sha": "abc123",
            "acquired_at": "2026-12-25T11:55:00Z",
            "heartbeat_at": "2026-12-25T11:55:00Z",
            "expire_at": "2026-12-25T12:40:00Z",
        },
        goal_id="G2",
    )
    assert not (agents / "lock.json").exists()

    view, is_unified = proto._load_lock_state(tmp_path, goal_id="G2", now=now)
    assert is_unified is True
    assert view["status"] == "locked"
    assert view["owner"] == "worker-t101"
    assert view["task_id"] == "T101"
    assert view["fencing_token"] == 11
    assert view["active_lease_count"] == 1

    # Unlock preserves monotonic fencing_token
    state_store.save_lock_state(
        tmp_path,
        {"status": "unlocked", "task_id": "T101", "goal_id": "G2", "fencing_token": 11},
        goal_id="G2",
    )
    unlocked_view, is_unified = state_store.load_lock_state(tmp_path, goal_id="G2", now=now)
    assert is_unified is True
    assert unlocked_view["status"] == "unlocked"
    assert unlocked_view["fencing_token"] == 11
    assert unlocked_view["active_lease_count"] == 0
    assert not (agents / "lock.json").exists()


def test_state_store_dual_state_and_authoritative_paths(tmp_path: Path) -> None:
    """Detect dual state and classify authoritative paths across both layouts."""
    agents = tmp_path / ".agents"
    agents.mkdir(parents=True)
    (agents / "coordination.json").write_text("{}\n", encoding="utf-8")
    (agents / "lock.json").write_text("{}\n", encoding="utf-8")
    assert state_store.has_dual_state(tmp_path) is True

    assert state_store.is_authoritative_state_path(".agents/coordination.json")
    assert state_store.is_authoritative_state_path(".agents/lock.json")
    assert state_store.is_authoritative_state_path(".agents/goals/V513/TASKS.yaml")
    assert state_store.is_authoritative_state_path(".agents/current/PROGRESS.jsonl")
    assert not state_store.is_authoritative_state_path(".agents/goals/V513/GOAL.md")
    assert not state_store.is_authoritative_state_path("runtime/scripts/proto.py")


def test_coordination_reexports_state_store_symbols() -> None:
    """coordination.py re-exports state_store implementations as single source of truth."""
    assert coordination.is_unified_state is state_store.is_unified_state
    assert coordination.load_coordination is state_store.load_coordination
    assert coordination.save_coordination is state_store.save_coordination
    assert coordination.resolve_active_goal_dir is state_store.resolve_goal_dir
    assert coordination.resolve_active_goal_rel is state_store.resolve_goal_rel
    assert coordination.read_lock_view is state_store.read_lock_view
    assert coordination.write_unified_lock is state_store.write_unified_lock
    assert coordination.is_authoritative_state_path is state_store.is_authoritative_state_path


def test_manifest_registers_state_store_and_drops_stale_decisions_template() -> None:
    """runtime/manifest.json registers state_store.py and omits stale templates/.agents/current/DECISIONS.md."""
    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    asset_srcs = [item["src"] for item in manifest.get("runtime_assets", [])]
    assert "runtime/scripts/forge_lib/state_store.py" in asset_srcs
    entry = next(i for i in manifest["runtime_assets"] if i["src"] == "runtime/scripts/forge_lib/state_store.py")
    assert entry["dst"] == ".agents/scripts/forge_lib/state_store.py"

    template_srcs = [item["src"] for item in manifest.get("init_templates", [])]
    assert "templates/.agents/current/DECISIONS.md" not in template_srcs


def test_protocol_md_references_unified_layout_and_state_store() -> None:
    """runtime/PROTOCOL.md documents state_store and unified .agents/goals/<goal-id>/ layout."""
    text = (REPO_ROOT / "runtime" / "PROTOCOL.md").read_text(encoding="utf-8")
    assert "state_store" in text
    assert ".agents/coordination.json" in text
    assert ".agents/goals/" in text
