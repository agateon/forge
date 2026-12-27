#!/usr/bin/env python3
"""Unit tests for Agateon Forge v0.5.16 deterministic closure (V516-C1..C4)."""

from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

from forge_lib import auto_exec, config_policy, driver_ops, fsm_ops, verify_signals  # noqa: E402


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


# contract: V516-C3
def test_v516_c3_scan_warnings_deduplication_preserves_count_and_distinct_anomalies() -> None:
    repeated = "\n".join(["WARNING: repeated deprecation noise"] * 20)
    stdout = f"{repeated}\nWARNING: BUNDLE_TOO_LARGE (612 kB > 500 kB)\n(!) Circular dependency detected\n"
    sig = verify_signals.scan_warnings(
        stdout,
        "",
        list(verify_signals.DEFAULT_VERIFY_WARNING_PATTERNS),
        [],
        max_lines=10,
    )
    assert sig["warnings_count"] == 22
    assert len(sig["warnings_detected"]) == 3
    assert sig["warnings_detected"][0] == "WARNING: repeated deprecation noise"
    assert "WARNING: BUNDLE_TOO_LARGE (612 kB > 500 kB)" in sig["warnings_detected"]
    assert "(!) Circular dependency detected" in sig["warnings_detected"]


# contract: V516-C3
def test_v516_c3_t998_goal_wide_warning_aggregation_and_zero_overhead_when_clean(tmp_path: Path) -> None:
    tasks_yaml = """goal_id: V516T
tasks:
  - id: T101
    milestone: M1
    title: Prior task 1
    status: DONE
    depends_on: []
    fail_count: 0
    review_rounds: 1
    verify_cmd: "python3 -c 'print(1)'"
  - id: T102
    milestone: M1
    title: Prior task 2
    status: DONE
    depends_on: [T101]
    fail_count: 0
    review_rounds: 1
    verify_cmd: "python3 -c 'print(1)'"
  - id: T998
    milestone: M9
    title: Convergence audit
    status: TODO
    depends_on: [T101, T102]
    fail_count: 0
    review_rounds: 0
    verify_cmd: "python3 -c 'print(1)'"
"""
    repo = _init_repo(tmp_path, tasks_yaml)
    goal_dir = repo / ".agents" / "goals" / "V516T"
    ev_dir = goal_dir / "evidence"

    # Case 1: Clean prior receipts -> 0 extra warning chars in T998 worker_prompt_file and no verify_warnings in payload
    (ev_dir / "verify-T101.json").write_text(json.dumps({"warnings_detected": []}) + "\n", encoding="utf-8")
    (ev_dir / "verify-T102.json").write_text(json.dumps({"warnings_detected": []}) + "\n", encoding="utf-8")
    buf_clean = io.StringIO()
    with redirect_stdout(buf_clean):
        rc_clean = driver_ops.cmd_driver_begin(repo, owner="audit-clean", as_json=True, no_push=True)
    assert rc_clean == 0
    payload_clean = json.loads(buf_clean.getvalue())
    assert payload_clean["task_id"] == "T998"
    assert "verify_warnings" not in payload_clean
    prompt_clean = (repo / payload_clean["worker_prompt_file"]).read_text(encoding="utf-8")
    assert "Verify warnings observed" not in prompt_clean

    # Reset lock/status for Case 2
    coord_path = repo / ".agents" / "coordination.json"
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    coord["leases"] = {}
    coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    (goal_dir / "TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")

    # Case 2: Prior receipts contain duplicate + distinct warnings -> deduplicated with source task IDs in both prompt file and payload
    (ev_dir / "verify-T101.json").write_text(
        json.dumps({"warnings_detected": ["WARNING: BUNDLE_TOO_LARGE", "WARNING: DeprecationWarning: old_api"]}) + "\n",
        encoding="utf-8",
    )
    (ev_dir / "verify-T102.json").write_text(
        json.dumps({"warnings_detected": ["WARNING: BUNDLE_TOO_LARGE", "(!) Chunk exceeds 500 kB"]}) + "\n",
        encoding="utf-8",
    )
    buf_warn = io.StringIO()
    with redirect_stdout(buf_warn):
        rc_warn = driver_ops.cmd_driver_begin(repo, owner="audit-warn", as_json=True, no_push=True)
    assert rc_warn == 0
    payload_warn = json.loads(buf_warn.getvalue())
    assert payload_warn["task_id"] == "T998"
    assert payload_warn["verify_warnings"] == [
        "[T101] WARNING: BUNDLE_TOO_LARGE",
        "[T101] WARNING: DeprecationWarning: old_api",
        "[T102] (!) Chunk exceeds 500 kB",
    ]
    prompt_warn = (repo / payload_warn["worker_prompt_file"]).read_text(encoding="utf-8")
    assert "[T101] WARNING: BUNDLE_TOO_LARGE" in prompt_warn
    assert "[T102] (!) Chunk exceeds 500 kB" in prompt_warn
    assert "Verify warnings observed (3):" in prompt_warn


# contract: V516-C3
def test_v516_c3_e2e_host_bundle_budget_discover_block_fix_pass(tmp_path: Path) -> None:
    """Real end-to-end host bundle-budget regression: discover -> block -> fix -> pass."""
    tasks_yaml = """goal_id: V516E2E
tasks:
  - id: T101
    milestone: M1
    title: Update frontend Vite bundle config
    status: IN_PROGRESS
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: "python3 -c 'print(1)'"
"""
    repo = _init_repo(
        tmp_path,
        tasks_yaml,
        goal_id="V516E2E",
        fail_on_patterns=["BUNDLE_TOO_LARGE"],
        invariant_cmds=["python3 scripts/check_bundle.py"],
    )
    (repo / "scripts").mkdir(exist_ok=True)
    (repo / "scripts" / "check_bundle.py").write_text(
        "from pathlib import Path\n"
        "cfg = Path('frontend/vite.config.ts').read_text(encoding='utf-8')\n"
        "if 'manualChunks' not in cfg:\n"
        "    print('WARNING: BUNDLE_TOO_LARGE (612 kB > 500 kB budget)')\n"
        "else:\n"
        "    print('Bundle budget OK (210 kB <= 500 kB)')\n",
        encoding="utf-8",
    )
    (repo / "frontend").mkdir(exist_ok=True)
    (repo / "frontend" / "vite.config.ts").write_text("export default { build: {} };\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add bundle checker"], cwd=repo, check=True, capture_output=True)

    goal_dir = repo / ".agents" / "goals" / "V516E2E"
    task_obj = {"id": "T101", "verify_cmd": "python3 -c 'print(1)'"}

    # Step 1 (Discover & Block): touching frontend/vite.config.ts without manualChunks triggers invariant_cmds -> blocked!
    (repo / "frontend" / "vite.config.ts").write_text("export default { build: { minify: true } };\n", encoding="utf-8")
    rc_block = fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="V516E2E", owner="impl-1", fencing_token=1, as_json=False)
    assert rc_block == 1
    rec_block = json.loads((goal_dir / "evidence" / "verify-T101.json").read_text(encoding="utf-8"))
    assert "frontend/vite.config.ts" in rec_block["blast_radius_hits"]
    assert len(rec_block["invariant_results"]) == 1
    assert rec_block["invariant_results"][0]["exit_code"] == 1
    assert rec_block["invariant_results"][0]["error"] == "warning_gate_failed"
    assert "WARNING: BUNDLE_TOO_LARGE (612 kB > 500 kB budget)" in rec_block["invariant_results"][0]["warnings_detected"]
    errs_block = auto_exec.validate_verify_receipt(repo, "T101", task_obj, goal_id="V516E2E")
    assert errs_block, "Blocked bundle-budget receipt must be rejected by validate_verify_receipt"

    # Step 2 (Fix & Pass): add manualChunks chunk splitting -> invariant passes cleanly -> receipt accepted!
    (repo / "frontend" / "vite.config.ts").write_text(
        "export default { build: { rollupOptions: { output: { manualChunks: { vendor: ['react'] } } } } };\n",
        encoding="utf-8",
    )
    rc_pass = fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="V516E2E", owner="impl-1", fencing_token=2, as_json=False)
    assert rc_pass == 0
    rec_pass = json.loads((goal_dir / "evidence" / "verify-T101.json").read_text(encoding="utf-8"))
    assert "frontend/vite.config.ts" in rec_pass["blast_radius_hits"]
    assert len(rec_pass["invariant_results"]) == 1
    assert rec_pass["invariant_results"][0]["exit_code"] == 0
    assert rec_pass["invariant_results"][0]["warnings_detected"] == []
    assert auto_exec.validate_verify_receipt(repo, "T101", task_obj, goal_id="V516E2E") == []


# contract: V516-C4
def test_v516_c4_runtime_redlines_and_manifest_count() -> None:
    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["runtime_assets"]) == 40
    assert (REPO_ROOT / "runtime" / "skills" / "autodev-protocol" / "SKILL.md").stat().st_size <= 12089
    assert (REPO_ROOT / ".agents" / "skills" / "autodev-protocol" / "SKILL.md").stat().st_size <= 12089
    assert sum(1 for _ in (REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "auto_exec.py").open(encoding="utf-8")) <= 2000
    vs_tree = ast.parse((REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "verify_signals.py").read_text(encoding="utf-8"))
    imported_mods = {
        n.module.split(".")[0] for n in ast.walk(vs_tree) if isinstance(n, ast.ImportFrom) and n.module and n.level == 0
    } | {
        a.name.split(".")[0] for n in ast.walk(vs_tree) if isinstance(n, ast.Import) for a in n.names
    }
    assert imported_mods <= sys.stdlib_module_names
