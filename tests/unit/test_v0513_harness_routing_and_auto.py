"""Unit tests for Goal V513-C2: Multi-Harness Routing, Failover & Deterministic AUTO Closure."""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "runtime" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from forge_lib import auto_exec, config_policy, release_ops  # noqa: E402


def _load_forge_loop() -> Any:
    spec = importlib.util.spec_from_file_location("forge_loop_mod", SCRIPTS_DIR / "forge-loop.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _init_minimal_repo(tmp_path: Path, *, config: dict[str, Any] | None = None, goal_id: str = "V513", task_status: str = "DONE") -> Path:
    import subprocess

    subprocess.run(["git", "init", "-b", "dev/auto-dev"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True, capture_output=True)

    agents = tmp_path / ".agents"
    gdir = agents / "current"
    gdir.mkdir(parents=True)
    cfg = config if config is not None else config_policy.build_default_config("demo")
    (agents / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (agents / "lock.json").write_text(json.dumps({"status": "unlocked", "fencing_token": 1}) + "\n", encoding="utf-8")
    (agents / "project-state.json").write_text(
        json.dumps({"schema_version": 1, "sources": {}, "pending_writebacks": []}) + "\n",
        encoding="utf-8",
    )
    (gdir / "TASKS.yaml").write_text(
        f"goal_id: {goal_id}\ntasks:\n  - id: T101\n    status: {task_status}\n",
        encoding="utf-8",
    )
    (gdir / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


# contract: V513-C2
def test_zero_config_single_harness_default_preserved(tmp_path: Path) -> None:
    _init_minimal_repo(tmp_path)
    assert "harness_routing" not in config_policy.DEFAULT_CONFIG

    routing = config_policy.load_harness_routing(tmp_path)
    assert routing["enabled"] is False
    assert routing["roles"] == {}

    queue = config_policy.resolve_harness_queue(
        routing, "implement", default_harness="codex", default_cmd="", default_adapter="local-cli"
    )
    assert len(queue) == 1
    assert queue[0]["harness"] == "codex"
    assert queue[0]["is_primary"] is True


# contract: V513-C2
def test_optional_harness_routing_config_and_role_mapping(tmp_path: Path) -> None:
    cfg = config_policy.build_default_config("demo")
    cfg["harness_routing"] = {
        "failover_on": ["rate_limit", "quota_exhausted", "unavailable_binary", "repeated_timeout"],
        "max_timeouts_before_failover": 2,
        "implement": {"primary": "codex", "fallbacks": ["claude", {"harness": "opencode", "timeout": 120}]},
        "review": ["claude", "codex"],
        "meta_audit": {"primary": {"harness": "custom", "cmd": "echo audit"}, "fallback": "claude"},
    }
    _init_minimal_repo(tmp_path, config=cfg)

    routing = config_policy.load_harness_routing(tmp_path)
    assert routing["enabled"] is True
    assert routing["max_timeouts_before_failover"] == 2
    assert [c["harness"] for c in config_policy.resolve_harness_queue(routing, "implement", default_harness="codex")] == [
        "codex",
        "claude",
        "opencode",
    ]
    assert [c["harness"] for c in config_policy.resolve_harness_queue(routing, "review", default_harness="codex")] == [
        "claude",
        "codex",
    ]
    assert [c["harness"] for c in config_policy.resolve_harness_queue(routing, "meta_audit", default_harness="codex")] == [
        "custom",
        "claude",
    ]

    assert config_policy.classify_harness_routing_role("IMPLEMENT", task_id="T101") == "implement"
    assert config_policy.classify_harness_routing_role("REVIEW", task_id="T101") == "review"
    assert config_policy.classify_harness_routing_role("IMPLEMENT", task_id="T998") == "meta_audit"
    assert config_policy.classify_harness_routing_role("IMPLEMENT", task_id="T001") == "meta_audit"
    assert config_policy.classify_harness_routing_role("IMPLEMENT", task_id="", project_action="RELEASE_OR_RECOVER") == "meta_audit"


# contract: V513-C2
@pytest.mark.parametrize(
    "fail_rc,timed_out,fail_out,expected_reason",
    [
        (1, False, "HTTP 429 Too Many Requests: rate limit exceeded", "rate_limit"),
        (1, False, "Error: insufficient_quota — credit balance exhausted", "quota_exhausted"),
    ],
)
def test_failover_on_rate_limit_and_quota_writes_progress_audit(
    tmp_path: Path,
    fail_rc: int,
    timed_out: bool,
    fail_out: str,
    expected_reason: str,
) -> None:
    _init_minimal_repo(tmp_path)
    fl = _load_forge_loop()

    calls: list[str] = []

    def _run_fn(cand: dict[str, Any]) -> tuple[int, bool, str]:
        calls.append(cand["harness"])
        if cand["harness"] == "codex":
            return fail_rc, timed_out, fail_out
        return 0, False, "ok"

    rc, to, out, audit = fl.run_with_harness_failover(
        tmp_path,
        role="implement",
        candidates=[{"harness": "codex", "cmd": ""}, {"harness": "claude", "cmd": ""}],
        failover_on=["rate_limit", "quota_exhausted", "unavailable_binary", "repeated_timeout"],
        max_timeouts_before_failover=2,
        preflight_fn=lambda h, c, adapter="": (True, ""),
        run_fn=_run_fn,
        goal_id="V513",
        task_id="T201",
        epoch=5,
        owner="worker-1",
        routing_enabled=True,
    )
    assert rc == 0
    assert to is False
    assert out == "ok"
    assert calls == ["codex", "claude"]
    assert audit["failover_triggered"] is True
    assert audit["failover_reason"] == expected_reason
    assert audit["selected_harness"] == "claude"
    assert audit["attempted_harnesses"] == ["codex", "claude"]

    entries = [json.loads(line) for line in (tmp_path / ".agents/current/PROGRESS.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(entries) == 1
    assert entries[0]["action"] == "harness_routing"
    assert entries[0]["routing_role"] == "implement"
    assert entries[0]["routing_mode"] == "multi_harness"
    assert entries[0]["failover_triggered"] is True
    assert entries[0]["failover_reason"] == expected_reason
    assert entries[0]["selected_harness"] == "claude"
    assert entries[0]["attempted_harnesses"] == ["codex", "claude"]


# contract: V513-C2
def test_failover_on_unavailable_binary_and_repeated_timeout(tmp_path: Path) -> None:
    _init_minimal_repo(tmp_path)
    fl = _load_forge_loop()

    # 1. Unavailable binary fails over immediately
    rc1, _, _, audit1 = fl.run_with_harness_failover(
        tmp_path,
        role="review",
        candidates=[{"harness": "codex", "cmd": ""}, {"harness": "claude", "cmd": ""}],
        failover_on=["unavailable_binary"],
        preflight_fn=lambda h, c, adapter="": (h != "codex", "not found in PATH"),
        run_fn=lambda cand: (0, False, "review ok"),
        goal_id="V513",
        task_id="T201",
        routing_enabled=True,
    )
    assert rc1 == 0
    assert audit1["failover_triggered"] is True
    assert audit1["failover_reason"] == "unavailable_binary"
    assert audit1["selected_harness"] == "claude"

    # 2. Repeated timeout retries primary twice before failing over
    attempts: list[str] = []

    def _timeout_run(cand: dict[str, Any]) -> tuple[int, bool, str]:
        attempts.append(cand["harness"])
        if cand["harness"] == "codex":
            return 124, True, "timed out"
        return 0, False, "recovered"

    rc2, _, _, audit2 = fl.run_with_harness_failover(
        tmp_path,
        role="implement",
        candidates=[{"harness": "codex", "cmd": ""}, {"harness": "claude", "cmd": ""}],
        failover_on=["repeated_timeout"],
        max_timeouts_before_failover=2,
        preflight_fn=lambda h, c, adapter="": (True, ""),
        run_fn=_timeout_run,
        goal_id="V513",
        task_id="T201",
        routing_enabled=True,
    )
    assert rc2 == 0
    assert attempts == ["codex", "codex", "claude"]
    assert audit2["failover_triggered"] is True
    assert audit2["failover_reason"] == "repeated_timeout"
    assert audit2["selected_harness"] == "claude"


# contract: V513-C2
def test_no_failover_on_normal_logic_failure(tmp_path: Path) -> None:
    _init_minimal_repo(tmp_path)
    fl = _load_forge_loop()
    attempts: list[str] = []

    def _logic_fail(cand: dict[str, Any]) -> tuple[int, bool, str]:
        attempts.append(cand["harness"])
        return 1, False, "AssertionError: test failed"

    rc, _, _, audit = fl.run_with_harness_failover(
        tmp_path,
        role="implement",
        candidates=[{"harness": "codex", "cmd": ""}, {"harness": "claude", "cmd": ""}],
        failover_on=["rate_limit", "quota_exhausted", "unavailable_binary", "repeated_timeout"],
        preflight_fn=lambda h, c, adapter="": (True, ""),
        run_fn=_logic_fail,
        goal_id="V513",
        task_id="T201",
        routing_enabled=True,
    )
    assert rc == 1
    assert attempts == ["codex"]
    assert audit["failover_triggered"] is False


# contract: V513-C2
def test_deterministic_release_closure_via_run_auto(tmp_path: Path) -> None:
    _init_minimal_repo(tmp_path)
    assert auto_exec.classify_execution_mode({"project_action": "RELEASE_OR_RECOVER"}) == ("AGENT", ["check"])
    assert auto_exec.classify_execution_mode(
        {"project_action": "RELEASE_OR_RECOVER"}, release_config={"mode": "integrate-bare"}
    ) == ("AUTO", ["integrate_bare", "complete_release"])
    assert auto_exec.classify_execution_mode(
        {"project_action": "RELEASE_OR_RECOVER"}, release_config={"mode": "integrate-gitea"}
    ) == ("AUTO", ["integrate_gitea", "complete_release"])
    assert auto_exec.classify_execution_mode(
        {"project_action": "RELEASE_OR_RECOVER"}, release_config={"mode": "complete-release"}
    ) == ("AUTO", ["complete_release"])

    call_log: list[str] = []

    def _stub_ib(root: Path, **kwargs: Any) -> int:
        call_log.append("integrate-bare")
        print(json.dumps({"confirmed_sha": "a" * 40}))
        return 0

    def _stub_ig(root: Path, **kwargs: Any) -> int:
        call_log.append("integrate-gitea")
        return 0

    def _stub_cr(root: Path, **kwargs: Any) -> int:
        call_log.append(f"complete-release:{kwargs.get('merge_sha', '')[:7]}")
        return 0

    def _parse_tasks(txt: str) -> dict[str, Any]:
        return {"goal_id": "V513", "tasks": [{"id": "T101", "status": "DONE"}]}

    # Dry-run does not execute
    rc_dry, dry_res = auto_exec.run_auto_action(
        tmp_path,
        apply=False,
        release_config={"mode": "integrate-bare", "bare_repo": str(tmp_path)},
        compute_project_decision_fn=lambda *a, **k: {"project_action": "RELEASE_OR_RECOVER", "reason": "ready"},
        detect_pre_claim_anomaly_fn=lambda r: {},
        check_invariants_fn=lambda r: [],
        cmd_recover_preclaim_fn=lambda *a, **k: 0,
        cmd_execute_writeback_fn=lambda *a, **k: 0,
        cmd_archive_fn=lambda *a, **k: 0,
        cmd_integrate_bare_fn=_stub_ib,
        cmd_integrate_gitea_fn=_stub_ig,
        cmd_complete_release_fn=_stub_cr,
        parse_tasks_fn=_parse_tasks,
        progress_entries_fn=lambda t: [],
        load_project_state_fn=lambda r: {"pending_writebacks": []},
    )
    assert rc_dry == 0
    assert dry_res["execution_mode"] == "AUTO"
    assert dry_res["state_advanced"] is False
    assert call_log == []

    # Apply executes integrate-bare -> complete-release with propagated confirmed_sha
    rc_ib, res_ib = auto_exec.run_auto_action(
        tmp_path,
        apply=True,
        release_config={"mode": "integrate-bare", "bare_repo": str(tmp_path)},
        compute_project_decision_fn=lambda *a, **k: {"project_action": "RELEASE_OR_RECOVER", "reason": "ready"},
        detect_pre_claim_anomaly_fn=lambda r: {},
        check_invariants_fn=lambda r: [],
        cmd_recover_preclaim_fn=lambda *a, **k: 0,
        cmd_execute_writeback_fn=lambda *a, **k: 0,
        cmd_archive_fn=lambda *a, **k: 0,
        cmd_integrate_bare_fn=_stub_ib,
        cmd_integrate_gitea_fn=_stub_ig,
        cmd_complete_release_fn=_stub_cr,
        parse_tasks_fn=_parse_tasks,
        progress_entries_fn=lambda t: [],
        load_project_state_fn=lambda r: {"pending_writebacks": []},
    )
    assert rc_ib == 0
    assert res_ib["state_advanced"] is True
    assert call_log == ["integrate-bare", "complete-release:aaaaaaa"]

    # Gitea failure short-circuits before complete-release
    call_log.clear()
    rc_fail, res_fail = release_ops.run_deterministic_release_closure(
        tmp_path,
        mode="integrate-gitea",
        release_config={"url": "https://gitea.local", "repo": "o/r", "pr_number": 7, "head_sha": "b" * 40},
        apply=True,
        integrate_gitea_fn=lambda *a, **k: 1,
        complete_release_fn=_stub_cr,
    )
    assert rc_fail == 1
    assert res_fail["ok"] is False
    assert call_log == []


# contract: V513-C2
def test_rollover_pre_archive_blocks_on_open_tasks(tmp_path: Path) -> None:
    _init_minimal_repo(tmp_path, task_status="TODO")
    archived_called = False

    def _archive_spy(root: Path, dry_run: bool = False) -> int:
        nonlocal archived_called
        archived_called = True
        return 0

    rc, res = auto_exec.run_auto_action(
        tmp_path,
        apply=True,
        compute_project_decision_fn=lambda *a, **k: {"project_action": "ROLLOVER_ARCHIVE_AND_TRIAGE", "reason": "rollover"},
        detect_pre_claim_anomaly_fn=lambda r: {},
        check_invariants_fn=lambda r: [],
        cmd_recover_preclaim_fn=lambda *a, **k: 0,
        cmd_execute_writeback_fn=lambda *a, **k: 0,
        cmd_archive_fn=_archive_spy,
        parse_tasks_fn=lambda t: {"goal_id": "V513", "tasks": [{"id": "T101", "status": "TODO"}]},
        progress_entries_fn=lambda t: [],
        load_project_state_fn=lambda r: {"pending_writebacks": []},
    )
    assert rc == 1
    assert archived_called is False
    assert res["details"]["pre_archive"]["ok"] is False
    assert res["state_advanced"] is False


# contract: V513-C2
def test_v513_c2_modified_files_line_limits_and_stdlib_only() -> None:
    targets = [
        REPO_ROOT / "runtime/scripts/forge-loop.py",
        REPO_ROOT / "runtime/scripts/forge_lib/config_policy.py",
        REPO_ROOT / "runtime/scripts/forge_lib/auto_exec.py",
        REPO_ROOT / "runtime/scripts/forge_lib/release_ops.py",
    ]
    allowed_local = {"proto", "forge_lib"}
    for path in targets:
        text = path.read_text(encoding="utf-8")
        assert len(text.splitlines()) <= 2000, f"{path.name} exceeded 2000 lines"
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in sys.stdlib_module_names or top in allowed_local, f"non-stdlib import {top} in {path}"
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                assert top in sys.stdlib_module_names or top in allowed_local, f"non-stdlib import {top} in {path}"
