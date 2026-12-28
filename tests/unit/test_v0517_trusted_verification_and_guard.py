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


# ==============================================================================
# V517-C2: Guard semantic enforcement & standalone Guard CI onboarding
# ==============================================================================


# contract: V517-C2
def test_v517_c2_guard_config_default_verify_cmd_and_require_independent_review(tmp_path: Path) -> None:
    """default_verify_cmd and require_independent_review in .forge-guard/config.json must actually take effect."""
    from forge_lib import guard_ops

    repo = tmp_path / "host_repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "init")
    head_sha = _git(repo, "rev-parse", "HEAD")

    # 1. Init with --verify-cmd and --require-review
    init_res = guard_ops.init_guard(
        repo,
        with_ci=True,
        verify_cmd=f"{sys.executable} -c \"print('from-default-cmd')\"",
        require_independent_review=True,
    )
    assert init_res["ok"] is True
    cfg = json.loads((repo / ".forge-guard/config.json").read_text(encoding="utf-8"))
    assert cfg["require_independent_review"] is True
    assert "from-default-cmd" in cfg["default_verify_cmd"]

    # 2. guard verify without --cmd executes default_verify_cmd from config
    v_res = guard_ops.verify_guard(repo, cmd="", session_id="impl-s1", actor="alice")
    assert v_res["ok"] is True
    assert v_res["passed"] is True
    assert v_res["used_default_verify_cmd"] is True
    assert "from-default-cmd" in v_res["stdout_tail"]

    # 3. guard check WITHOUT --require-review flag still enforces config require_independent_review=True
    c_missing = guard_ops.check_guard(repo)
    assert c_missing["ok"] is False
    assert c_missing["effective_require_review"] is True
    assert c_missing["review_independence_status"] == "UNKNOWN"
    assert "MISSING_REVIEW_FILE" in c_missing["reason_codes"]

    # 4. Review missing candidate_sha is rejected
    unbound_rev = tmp_path / "unbound_review.json"
    unbound_rev.write_text(
        json.dumps({"verdict": "PASS", "reviewer_session_id": "rev-s2", "reviewer": "bob", "findings": []}),
        encoding="utf-8",
    )
    c_unbound = guard_ops.check_guard(repo, review_file=str(unbound_rev))
    assert c_unbound["ok"] is False
    assert "MISSING_REVIEW_CANDIDATE_SHA" in c_unbound["reason_codes"]

    # 5. Review with missing reviewer identity -> independence UNKNOWN & rejected
    anon_rev = tmp_path / "anon_review.json"
    anon_rev.write_text(
        json.dumps({"verdict": "PASS", "candidate_sha": head_sha, "findings": []}),
        encoding="utf-8",
    )
    c_unknown = guard_ops.check_guard(repo, review_file=str(anon_rev))
    assert c_unknown["ok"] is False
    assert c_unknown["review_independence_status"] == "UNKNOWN"
    assert "REVIEW_INDEPENDENCE_UNKNOWN" in c_unknown["reason_codes"]

    # 6. Review with matching candidate_sha + distinct reviewer identity -> PROVEN & passes
    ok_rev = tmp_path / "ok_review.json"
    ok_rev.write_text(
        json.dumps({
            "verdict": "APPROVE",
            "candidate_sha": head_sha,
            "reviewer_session_id": "rev-s2",
            "reviewer": "bob",
            "findings": [],
        }),
        encoding="utf-8",
    )
    c_ok = guard_ops.check_guard(repo, review_file=str(ok_rev))
    assert c_ok["ok"] is True
    assert c_ok["review_independence_status"] == "PROVEN"
    assert c_ok["review_verdict"] == "APPROVE"


# contract: V517-C2
def test_v517_c2_standalone_guard_ci_runs_cleanly_on_isolated_host_repo(tmp_path: Path) -> None:
    """templates/.github/workflows/forge-guard.yml matches guard_ops template and executes cleanly
    on an isolated host repository that has neither .agents/ nor runtime/.
    """
    from forge_lib import guard_ops
    import os

    tpl_path = REPO_ROOT / "templates/.github/workflows/forge-guard.yml"
    assert tpl_path.is_file(), "templates/.github/workflows/forge-guard.yml must exist"
    tpl_text = tpl_path.read_text(encoding="utf-8")
    assert tpl_text == guard_ops._CI_WORKFLOW_TEMPLATE

    # Isolated host repo: NO .agents/, NO runtime/
    host = tmp_path / "isolated_host"
    host.mkdir()
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.email", "ci@example.com")
    _git(host, "config", "user.name", "CI Bot")
    (host / "main.py").write_text("print('hello')\n", encoding="utf-8")
    _git(host, "add", "main.py")
    _git(host, "commit", "-m", "initial host commit")

    # Run guard init --with-ci and guard verify (no --cmd, uses default_verify_cmd)
    init_res = guard_ops.init_guard(
        host,
        with_ci=True,
        verify_cmd=f"{sys.executable} -c \"print('ci-ok')\"",
        require_independent_review=False,
    )
    assert init_res["ok"] is True
    assert not (host / ".agents").exists()
    assert not (host / "runtime").exists()
    wf_file = host / ".github/workflows/forge-guard.yml"
    assert wf_file.is_file()
    assert wf_file.read_text(encoding="utf-8") == tpl_text

    v_res = guard_ops.verify_guard(host)
    assert v_res["ok"] is True

    # Extract the `run: |` shell snippet from the generated workflow and execute it in the isolated host repo
    lines = wf_file.read_text(encoding="utf-8").splitlines()
    run_idx = next(i for i, ln in enumerate(lines) if ln.strip() == "run: |")
    cmd_lines = [ln[10:] for ln in lines[run_idx + 1:] if ln.startswith("          ")]
    ci_script = "\n".join(cmd_lines) + "\n"

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    proc = subprocess.run(
        ["sh", "-e", "-c", ci_script],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Standalone Guard CI script failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    out = json.loads(proc.stdout)
    assert out["ok"] is True
    assert out["mode"] == "guard"
