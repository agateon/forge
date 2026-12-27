#!/usr/bin/env python3
"""Unit tests for Agateon Forge v0.5.16 deterministic closure (V516-C1..C4)."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

from forge_lib import auto_exec, config_policy, fsm_ops, verify_signals  # noqa: E402


def _init_repo(
    tmp_path: Path,
    tasks_yaml: str,
    *,
    goal_id: str = "V516T",
    fail_on_patterns: list[str] | None = None,
    invariant_cmds: list[str] | None = None,
    timeout_sec: int = 300,
) -> Path:
    subprocess.run(["git", "init", "-b", "dev/auto-dev"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True, capture_output=True)

    agents_dir = tmp_path / ".agents"
    goal_dir = agents_dir / "goals" / goal_id
    (goal_dir / "evidence").mkdir(parents=True, exist_ok=True)

    cfg = config_policy.build_default_config("TestV516")
    if fail_on_patterns is not None:
        cfg["protocol"]["fail_on_warning_patterns"] = fail_on_patterns
    if invariant_cmds is not None:
        cfg["protocol"]["invariant_cmds"] = invariant_cmds
    cfg["protocol"]["invariant_timeout_seconds"] = timeout_sec
    (agents_dir / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (agents_dir / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active_goals": {
                    goal_id: {
                        "goal_dir": f".agents/goals/{goal_id}",
                        "status": "ACTIVE",
                        "umbrella_ref": None,
                    }
                },
                "fencing_token": 1,
                "leases": {},
                "max_concurrency": 1,
                "plan_revision": 1,
                "resources": {},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (goal_dir / "GOAL.md").write_text(f"# Goal {goal_id}\n", encoding="utf-8")
    (goal_dir / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (goal_dir / "TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


def _git_head(repo: Path) -> str:
    return subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


# contract: V516-C1
def test_v516_c1_historical_ref_config_binding_and_current_worktree_enforcement(tmp_path: Path) -> None:
    # Architectural redlines: auto_exec.py <= 2,000 lines and verify_signals.py stdlib-only
    auto_exec_path = REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "auto_exec.py"
    assert sum(1 for _ in auto_exec_path.open(encoding="utf-8")) <= 2000
    vs_tree = ast.parse((REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "verify_signals.py").read_text(encoding="utf-8"))
    imported_mods = {
        n.module.split(".")[0] for n in ast.walk(vs_tree) if isinstance(n, ast.ImportFrom) and n.module and n.level == 0
    } | {
        a.name.split(".")[0] for n in ast.walk(vs_tree) if isinstance(n, ast.Import) for a in n.names
    }
    assert imported_mods <= sys.stdlib_module_names, f"Non-stdlib imports: {sorted(imported_mods - sys.stdlib_module_names)}"

    verify_cmd = "python3 -c 'print(1)'"
    tasks_yaml = f"""goal_id: V516T
tasks:
  - id: T101
    milestone: M1
    title: Historical config binding task
    status: IN_PROGRESS
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: "{verify_cmd}"
"""
    repo = _init_repo(tmp_path, tasks_yaml, fail_on_patterns=[], invariant_cmds=[])
    task_obj = {"id": "T101", "verify_cmd": verify_cmd}

    rc = fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="V516T", owner="impl-1", fencing_token=1, as_json=False)
    assert rc == 0

    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "t101 historical receipt"], cwd=repo, check=True, capture_output=True)
    hist_sha = _git_head(repo)

    # Tighten working-tree config with fail_on_warning_patterns and invariant_cmds
    cfg_path = repo / ".agents" / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["protocol"]["fail_on_warning_patterns"] = ["BUNDLE_TOO_LARGE"]
    cfg["protocol"]["invariant_cmds"] = ["python3 -c 'print(2)'"]
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    # Historical ref validation MUST pass using git show <hist_sha>:.agents/config.json
    hist_errors = auto_exec.validate_verify_receipt(
        repo,
        "T101",
        task_obj,
        goal_id="V516T",
        ref=hist_sha,
    )
    assert hist_errors == [], f"Historical ref verification unexpectedly failed: {hist_errors}"

    # Current worktree validation (ref=None and ref='WORKTREE') MUST fail closed against current config
    for cur_ref in (None, "WORKTREE"):
        cur_errors = auto_exec.validate_verify_receipt(
            repo,
            "T101",
            task_obj,
            goal_id="V516T",
            ref=cur_ref,
        )
        joined = "\n".join(cur_errors)
        assert "warning_config_sha256" in joined, f"Expected warning_config_sha256 mismatch for ref={cur_ref}: {cur_errors}"
        assert "invariant_config_sha256" in joined, f"Expected invariant_config_sha256 mismatch for ref={cur_ref}: {cur_errors}"


# contract: V516-C2
def test_v516_c2_tampered_invariant_results_rejected_and_reuse_blocked(tmp_path: Path) -> None:
    verify_cmd = "python3 -c 'print(1)'"
    inv_cmd_1 = "python3 -c 'print(11)'"
    inv_cmd_2 = "python3 -c 'print(22)'"
    tasks_yaml = f"""goal_id: V516T
tasks:
  - id: T101
    milestone: M1
    title: Normal task without blast-radius changes
    status: IN_PROGRESS
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_deterministic: true
    verify_cmd: "{verify_cmd}"
  - id: T102
    milestone: M1
    title: High blast-radius task
    status: IN_PROGRESS
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_deterministic: true
    verify_cmd: "{verify_cmd}"
  - id: T998
    milestone: M9
    title: Convergence audit
    status: IN_PROGRESS
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_deterministic: true
    verify_cmd: "{verify_cmd}"
"""
    repo = _init_repo(tmp_path, tasks_yaml, invariant_cmds=[inv_cmd_1, inv_cmd_2])
    goal_dir = repo / ".agents" / "goals" / "V516T"

    # 1. T101 runs with no blast-radius changes -> invariant_results is legitimately empty
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="V516T", owner="impl-1", fencing_token=1, as_json=False) == 0
    rec_101 = json.loads((goal_dir / "evidence" / "verify-T101.json").read_text(encoding="utf-8"))
    assert rec_101["blast_radius_hits"] == []
    assert rec_101["invariant_results"] == []

    # 2. T998 on the SAME candidate tree MUST NOT reuse T101's invariant-free receipt; must execute both invariant_cmds
    assert fsm_ops.cmd_run_verify(
        repo, task_id="T998", goal_id="V516T", owner="audit-1", fencing_token=2, allow_reuse=True, as_json=False
    ) == 0
    rec_998_path = goal_dir / "evidence" / "verify-T998.json"
    rec_998 = json.loads(rec_998_path.read_text(encoding="utf-8"))
    assert not rec_998.get("reused_from_task"), "T998 must not reuse a receipt missing required invariant_results"
    assert [r["cmd"] for r in rec_998["invariant_results"]] == [inv_cmd_1, inv_cmd_2]
    assert auto_exec.validate_verify_receipt(repo, "T998", {"id": "T998", "verify_cmd": verify_cmd}, goal_id="V516T") == []

    # 3. Tamper T998 receipt by dropping inv_cmd_2 and recomputing receipt_sha256 -> MUST be rejected
    tampered_partial = dict(rec_998)
    tampered_partial["invariant_results"] = [rec_998["invariant_results"][0]]
    tampered_partial["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(tampered_partial)
    rec_998_path.write_text(json.dumps(tampered_partial, indent=2) + "\n", encoding="utf-8")
    errs_partial = auto_exec.validate_verify_receipt(repo, "T998", {"id": "T998", "verify_cmd": verify_cmd}, goal_id="V516T")
    assert any("missing required invariant_cmd result" in e for e in errs_partial), errs_partial

    # 4. Tamper T998 receipt by clearing invariant_results to [] -> MUST be rejected
    tampered_empty = dict(rec_998)
    tampered_empty["invariant_results"] = []
    tampered_empty["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(tampered_empty)
    rec_998_path.write_text(json.dumps(tampered_empty, indent=2) + "\n", encoding="utf-8")
    errs_empty = auto_exec.validate_verify_receipt(repo, "T998", {"id": "T998", "verify_cmd": verify_cmd}, goal_id="V516T")
    assert any("missing required invariant_cmd result" in e for e in errs_empty), errs_empty

    # 5. Tamper T998 receipt by deleting invariant_results / blast_radius_hits keys -> MUST be rejected
    tampered_missing = dict(rec_998)
    tampered_missing.pop("invariant_results", None)
    tampered_missing.pop("blast_radius_hits", None)
    tampered_missing["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(tampered_missing)
    rec_998_path.write_text(json.dumps(tampered_missing, indent=2) + "\n", encoding="utf-8")
    errs_missing = auto_exec.validate_verify_receipt(repo, "T998", {"id": "T998", "verify_cmd": verify_cmd}, goal_id="V516T")
    assert any("missing invariant_results" in e for e in errs_missing), errs_missing
    assert any("missing blast_radius_hits" in e for e in errs_missing), errs_missing

    # 6. Blast-radius triggered normal task (T102 touching frontend/vite.config.ts): must run invariants and reject tampering
    (repo / "frontend").mkdir(exist_ok=True)
    (repo / "frontend" / "vite.config.ts").write_text("export default {};\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(
        repo, task_id="T102", goal_id="V516T", owner="impl-2", fencing_token=3, allow_reuse=True, as_json=False
    ) == 0
    rec_102_path = goal_dir / "evidence" / "verify-T102.json"
    rec_102 = json.loads(rec_102_path.read_text(encoding="utf-8"))
    assert "frontend/vite.config.ts" in rec_102["blast_radius_hits"]
    assert [r["cmd"] for r in rec_102["invariant_results"]] == [inv_cmd_1, inv_cmd_2]

    tampered_102 = dict(rec_102)
    tampered_102["invariant_results"] = []
    tampered_102["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(tampered_102)
    rec_102_path.write_text(json.dumps(tampered_102, indent=2) + "\n", encoding="utf-8")
    errs_102 = auto_exec.validate_verify_receipt(repo, "T102", {"id": "T102", "verify_cmd": verify_cmd}, goal_id="V516T")
    assert any("missing required invariant_cmd result" in e for e in errs_102), errs_102


# contract: V516-C2
def test_v516_c2_invalid_fail_on_regex_fails_closed_and_unconfigured_unaffected(tmp_path: Path) -> None:
    verify_cmd = "python3 -c 'print(1)'"
    tasks_yaml = f"""goal_id: V516T
tasks:
  - id: T101
    milestone: M1
    title: Invalid regex task
    status: IN_PROGRESS
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_deterministic: true
    verify_cmd: "{verify_cmd}"
"""
    repo = _init_repo(tmp_path, tasks_yaml, fail_on_patterns=["[unclosed"])
    goal_dir = repo / ".agents" / "goals" / "V516T"

    # cmd_run_verify must fail closed with exit_code=1, warning_gate_failed=True, invalid_fail_on_patterns recorded
    rc = fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="V516T", owner="impl-1", fencing_token=1, as_json=False)
    assert rc == 1
    rec_path = goal_dir / "evidence" / "verify-T101.json"
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    assert rec["exit_code"] == 1
    assert rec["warning_gate_failed"] is True
    assert rec.get("invalid_fail_on_patterns"), "Expected invalid_fail_on_patterns recorded on receipt"

    # Even a forged passing receipt must be rejected by validate_verify_receipt due to invalid regex
    forged = dict(rec)
    forged["exit_code"] = 0
    forged["warning_gate_failed"] = False
    forged.pop("invalid_fail_on_patterns", None)
    forged["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(forged)
    rec_path.write_text(json.dumps(forged, indent=2) + "\n", encoding="utf-8")
    errs = auto_exec.validate_verify_receipt(repo, "T101", {"id": "T101", "verify_cmd": verify_cmd}, goal_id="V516T")
    assert any("invalid regex in protocol.fail_on_warning_patterns" in e for e in errs), errs

    # Unconfigured host (fail_on_warning_patterns=[], invariant_cmds=[]) stays 100% backward-compatible with legacy receipts
    cfg_path = repo / ".agents" / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["protocol"]["fail_on_warning_patterns"] = []
    cfg["protocol"]["invariant_cmds"] = []
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    legacy_receipt = {"schema_version": 1, "goal_id": "V516T", "task_id": "T101", "exit_code": 0}
    assert verify_signals.validate_receipt_signals(repo, legacy_receipt, "T101") == []
