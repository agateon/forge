#!/usr/bin/env python3
"""Contract tests for V517-C1 (trusted blast-radius re-verification & invariant warning aggregation)
and V517-C2 (Guard semantic enforcement & standalone Guard CI onboarding).
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import auto_exec, fsm_ops, verify_signals


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_minimal_repo(tmp_path: Path, *, unified: bool = True) -> tuple[Path, str]:
    """Create a minimal git repo with Forge config, invariant_cmds, and a task."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test User")

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")

    agents = tmp_path / ".agents"
    goal_dir = agents / "goals" / "G1" if unified else agents / "current"
    (goal_dir / "evidence").mkdir(parents=True)

    cfg = {
        "protocol": {
            "invariant_cmds": ["python3 -c \"print('inv-ok')\""],
            "high_blast_radius_globs": ["**/pyproject.toml"],
            "invariant_timeout_seconds": 30,
        }
    }
    (agents / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    if unified:
        coord = {
            "schema_version": 2,
            "primary_goal_id": "G1",
            "goals": {
                "G1": {"id": "G1", "path": ".agents/goals/G1", "status": "ACTIVE"},
            },
            "lock": {
                "locked": False,
                "task_id": "",
                "owner": "",
                "fencing_token": 1,
                "base_sha": "",
            },
        }
        (agents / "coordination.json").write_text(json.dumps(coord, indent=2), encoding="utf-8")
    else:
        (agents / "lock.json").write_text(
            json.dumps({"locked": False, "task_id": "", "owner": "", "fencing_token": 1, "base_sha": ""}),
            encoding="utf-8",
        )

    tasks_yaml = (
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T101\n"
        "    title: Modify pyproject\n"
        "    status: IN_PROGRESS\n"
        "    verify_cmd: python3 -c \"print('ok')\"\n"
        "  - id: T102\n"
        "    title: Modify docs only\n"
        "    status: IN_PROGRESS\n"
        "    verify_cmd: python3 -c \"print('ok')\"\n"
    )
    (goal_dir / "TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "initial commit")
    base_sha = _git(tmp_path, "rev-parse", "HEAD")
    return goal_dir, base_sha


# contract: V517-C1
def test_v517_c1_rejects_tampered_blast_radius_receipt_in_worktree_and_historical_ref(tmp_path: Path) -> None:
    """Tampering blast_radius_hits=[] and invariant_results=[] (even with recomputed receipt_sha256)
    must be rejected in both current worktree and historical git ref across auto_exec, fsm_ops, and verify_signals.
    """
    goal_dir, base_sha = _init_minimal_repo(tmp_path, unified=True)

    # Touch high-blast-radius file in worktree
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\nversion = '0.2.0'\n", encoding="utf-8")

    # Run genuine cmd_run_verify first
    rc = fsm_ops.cmd_run_verify(tmp_path, task_id="T101", goal_id="G1", owner="impl-1", fencing_token=2)
    assert rc == 0

    receipt_path = goal_dir / "evidence" / "verify-T101.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert "pyproject.toml" in receipt["blast_radius_hits"]
    assert len(receipt["invariant_results"]) == 1
    assert receipt["invariant_results"][0]["exit_code"] == 0

    task_obj = {"id": "T101", "verify_cmd": "python3 -c \"print('ok')\""}

    # Genuine receipt passes in worktree
    assert fsm_ops.validate_verify_receipt(tmp_path, "T101", task_obj, goal_id="G1", check_digest=True) == []
    assert verify_signals.validate_receipt_signals(tmp_path, receipt, "T101", goal_rel=".agents/goals/G1") == []

    # Tamper receipt: strip blast_radius_hits and invariant_results, recompute receipt_sha256
    tampered = dict(receipt)
    tampered["blast_radius_hits"] = []
    tampered["invariant_results"] = []
    tampered["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(tampered)
    receipt_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")

    # 1. Worktree validation MUST reject tampered receipt
    sig_errs = verify_signals.validate_receipt_signals(tmp_path, tampered, "T101", goal_rel=".agents/goals/G1")
    assert any("blast_radius_hits" in e for e in sig_errs), f"Expected blast_radius_hits error, got: {sig_errs}"
    assert any("missing required invariant_cmd" in e for e in sig_errs), f"Expected missing invariant_cmd error, got: {sig_errs}"

    fsm_errs = fsm_ops.validate_verify_receipt(tmp_path, "T101", task_obj, goal_id="G1", check_digest=True)
    assert any("blast_radius_hits" in e for e in fsm_errs), f"fsm_ops failed to reject tampered receipt: {fsm_errs}"

    # 2. Historical ref validation MUST also reject tampered receipt after commit
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "commit tampered receipt with pyproject change")
    hist_sha = _git(tmp_path, "rev-parse", "HEAD")

    # Refresh product_tree_digest & head_sha on a second tampered commit so digest matches historical ref
    tampered_hist = dict(tampered)
    tampered_hist["head_sha"] = hist_sha
    tampered_hist["product_tree_digest"] = auto_exec.compute_product_tree_digest(tmp_path, ref=hist_sha)
    tampered_hist["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(tampered_hist)
    receipt_path.write_text(json.dumps(tampered_hist, indent=2), encoding="utf-8")

    hist_sig_errs = verify_signals.validate_receipt_signals(
        tmp_path, tampered_hist, "T101", ref=hist_sha, base_ref=base_sha, goal_rel=".agents/goals/G1"
    )
    assert any("blast_radius_hits" in e for e in hist_sig_errs), f"Historical ref failed to reject: {hist_sig_errs}"
    assert any("missing required invariant_cmd" in e for e in hist_sig_errs)

    hist_fsm_errs = fsm_ops.validate_verify_receipt(
        tmp_path, "T101", task_obj, goal_id="G1", check_digest=True, ref=hist_sha, receipt_ref="WORKTREE"
    )
    assert any("blast_radius_hits" in e for e in hist_fsm_errs), f"fsm_ops historical ref failed to reject: {hist_fsm_errs}"


# contract: V517-C1
def test_v517_c1_auto_exec_legacy_layout_rejects_tampered_blast_radius(tmp_path: Path) -> None:
    """auto_exec.validate_verify_receipt (legacy .agents/current layout) independently recomputes blast-radius hits."""
    goal_dir, _ = _init_minimal_repo(tmp_path, unified=False)
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\nversion = '0.3.0'\n", encoding="utf-8")

    sig_cfg = verify_signals.get_signal_config(tmp_path)
    i_sha = verify_signals.compute_invariant_config_sha256(
        sig_cfg["invariant_cmds"], sig_cfg["high_blast_radius_globs"], sig_cfg["invariant_timeout_seconds"]
    )
    head_sha = _git(tmp_path, "rev-parse", "HEAD")
    out_text = "ok\n\n---STDERR---\n"
    import hashlib
    tampered = {
        "schema_version": 1,
        "execution_source": "proto.run-verify",
        "goal_id": "G1",
        "task_id": "T101",
        "verify_cmd": "python3 -c \"print('ok')\"",
        "exit_code": 0,
        "executed_at": "2026-12-27T00:00:00+00:00",
        "head_sha": head_sha,
        "product_tree_digest": auto_exec.compute_product_tree_digest(tmp_path),
        "output_sha256": hashlib.sha256(out_text.encode("utf-8")).hexdigest(),
        "output_truncated": False,
        "stdout_tail": "ok\n",
        "stderr_tail": "",
        "invariant_config_sha256": i_sha,
        "blast_radius_hits": [],
        "invariant_results": [],
    }
    tampered["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(tampered)
    (goal_dir / "evidence" / "verify-T101.json").write_text(json.dumps(tampered, indent=2), encoding="utf-8")

    task_obj = {"id": "T101", "verify_cmd": "python3 -c \"print('ok')\""}
    errs = auto_exec.validate_verify_receipt(tmp_path, "T101", task_obj, goal_id="G1", check_digest=True)
    assert any("blast_radius_hits" in e for e in errs), f"auto_exec did not reject tampered blast_radius_hits: {errs}"
    assert any("missing required invariant_cmd" in e for e in errs)


# contract: V517-C1
def test_v517_c1_non_blast_radius_task_passes_without_invariants(tmp_path: Path) -> None:
    """A task modifying only non-blast-radius files passes cleanly with empty blast_radius_hits."""
    _init_minimal_repo(tmp_path, unified=True)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "notes.md").write_text("# Notes\n", encoding="utf-8")

    rc = fsm_ops.cmd_run_verify(tmp_path, task_id="T102", goal_id="G1", owner="impl-2", fencing_token=3)
    assert rc == 0
    task_obj = {"id": "T102", "verify_cmd": "python3 -c \"print('ok')\""}
    assert fsm_ops.validate_verify_receipt(tmp_path, "T102", task_obj, goal_id="G1", check_digest=True) == []


# contract: V517-C1
def test_v517_c1_t998_aggregates_invariant_warnings_with_dedup_and_zero_noise(tmp_path: Path) -> None:
    """load_goal_verify_warnings aggregates non-blocking invariant_results[].warnings_detected
    alongside top-level warnings_detected with source task IDs, deduplication, and 0 chars when clean.
    """
    goal_dir = tmp_path / ".agents" / "goals" / "G1"
    ev_dir = goal_dir / "evidence"
    ev_dir.mkdir(parents=True)

    # Clean state -> 0 warnings, 0 chars formatted
    (ev_dir / "verify-T101.json").write_text(
        json.dumps({"warnings_detected": [], "invariant_results": [{"cmd": "npm run build", "exit_code": 0, "warnings_detected": []}]}),
        encoding="utf-8",
    )
    assert verify_signals.load_goal_verify_warnings(tmp_path, goal_dir) == []
    assert verify_signals.format_verify_warnings_line(verify_signals.load_goal_verify_warnings(tmp_path, goal_dir)) == ""

    # Populate top-level + invariant_results warnings with duplicates across tasks and within a receipt
    (ev_dir / "verify-T101.json").write_text(
        json.dumps({
            "warnings_detected": ["DeprecationWarning: old API"],
            "invariant_results": [
                {
                    "cmd": "npm run build",
                    "exit_code": 0,
                    "warnings_detected": [
                        "(!) Some chunks are larger than 500 kB",
                        "DeprecationWarning: old API",
                    ],
                }
            ],
        }),
        encoding="utf-8",
    )
    (ev_dir / "verify-T102.json").write_text(
        json.dumps({
            "invariant_results": [
                {
                    "cmd": "npm run build",
                    "exit_code": 0,
                    "warnings_detected": [
                        "(!) Some chunks are larger than 500 kB",
                        "WARN: circular dependency detected",
                    ],
                }
            ],
        }),
        encoding="utf-8",
    )
    # T998/T999 receipts must be ignored by load_goal_verify_warnings
    (ev_dir / "verify-T998.json").write_text(
        json.dumps({"warnings_detected": ["WARN: should not self-aggregate"]}),
        encoding="utf-8",
    )

    agg = verify_signals.load_goal_verify_warnings(tmp_path, goal_dir)
    assert agg == [
        "[T101] DeprecationWarning: old API",
        "[T101] (!) Some chunks are larger than 500 kB",
        "[T102] WARN: circular dependency detected",
    ]

    task_warns = verify_signals.load_task_verify_warnings(tmp_path, ".agents/goals/G1", "T101")
    assert task_warns == [
        "DeprecationWarning: old API",
        "(!) Some chunks are larger than 500 kB",
    ]


# contract: V517-C1
def test_v517_c1_architecture_redlines() -> None:
    """Enforce auto_exec.py <= 2,000 lines and stdlib-only verify_signals.py."""
    ae_lines = sum(1 for _ in (REPO_ROOT / "runtime/scripts/forge_lib/auto_exec.py").open(encoding="utf-8"))
    assert ae_lines <= 2000, f"auto_exec.py exceeded 2,000 lines: {ae_lines}"

    vs_src = (REPO_ROOT / "runtime/scripts/forge_lib/verify_signals.py").read_text(encoding="utf-8")
    tree = ast.parse(vs_src)
    top_mods = {
        n.module.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.module and n.level == 0
    } | {
        a.name.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.Import)
        for a in n.names
    }
    non_stdlib = sorted(top_mods - sys.stdlib_module_names)
    assert not non_stdlib, f"verify_signals.py imported non-stdlib modules: {non_stdlib}"
