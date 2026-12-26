#!/usr/bin/env python3
"""Unit tests for Agateon Forge v0.5.15 V515-C1 deterministic verification warning signals."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

import proto  # noqa: E402
from forge_lib import auto_exec, config_policy, driver_ops, fsm_ops, verify_signals  # noqa: E402


def _init_git_repo(tmp_path: Path, verify_cmd: str = "python3 -c 'print(\"ok\")'", task_id: str = "T101") -> Path:
    subprocess.run(["git", "init", "-b", "dev/auto-dev"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True, capture_output=True)

    agents_dir = tmp_path / ".agents"
    goal_dir = agents_dir / "goals" / "V515T"
    (goal_dir / "evidence").mkdir(parents=True, exist_ok=True)

    cfg = config_policy.build_default_config("TestProj")
    (agents_dir / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (agents_dir / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active_goals": {
                    "V515T": {
                        "goal_dir": ".agents/goals/V515T",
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
    (goal_dir / "GOAL.md").write_text("# Goal V515T\n", encoding="utf-8")
    (goal_dir / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (goal_dir / "TASKS.yaml").write_text(
        f"""goal_id: V515T
tasks:
  - id: {task_id}
    milestone: M1
    title: Test verify warnings
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_deterministic: true
    verify_cmd: "{verify_cmd}"
  - id: T102
    milestone: M1
    title: Reuse candidate
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_deterministic: true
    verify_cmd: "{verify_cmd}"
""",
        encoding="utf-8",
    )
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


# contract: V515-C1
def test_v515_c1_stdlib_only_manifest_and_auto_exec_line_ceiling() -> None:
    src_path = REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "verify_signals.py"
    assert src_path.is_file()
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    stdlib = sys.stdlib_module_names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in stdlib, f"Non-stdlib import in verify_signals.py: {top}"
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                top = node.module.split(".")[0]
                assert top in stdlib, f"Non-stdlib import in verify_signals.py: {top}"

    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    srcs = {item["src"] for item in manifest["runtime_assets"]}
    assert "runtime/scripts/forge_lib/verify_signals.py" in srcs
    assert len(manifest["runtime_assets"]) == 40

    auto_exec_lines = len(
        (REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "auto_exec.py")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert auto_exec_lines <= 2000, f"auto_exec.py must stay <= 2000 lines, got {auto_exec_lines}"


# contract: V515-C1
def test_v515_c1_ansi_csi_and_cr_stripping_and_warning_capture() -> None:
    raw_out = (
        "\x1b[2K\r\x1b[33m(!) Some chunks are larger than 500 kB after minification.\x1b[0m\n"
        "\x1b[2K\r\x1b[33m(!) Circular dependency: a.ts -> b.ts\x1b[0m\n"
        "  \x1b[33mWARNING:\x1b[0m deprecated option used\r\n"
        "clean info line\n"
    )
    res = verify_signals.scan_warnings(
        raw_out,
        "",
        list(verify_signals.DEFAULT_VERIFY_WARNING_PATTERNS),
        [],
    )
    assert res["warnings_count"] == 3
    assert res["warning_gate_failed"] is False
    assert res["warnings_detected"][0].startswith("(!) Some chunks are larger than")
    assert res["warnings_detected"][1].startswith("(!) Circular dependency:")
    assert "WARNING: deprecated option used" in res["warnings_detected"][2]
    assert "\x1b" not in res["warnings_detected"][0]
    assert "\r" not in res["warnings_detected"][2]

    # Verify max_lines=10 and max_line_len=200 caps
    many = "\n".join(f"WARNING: line {i} " + ("x" * 250) for i in range(15))
    capped = verify_signals.scan_warnings(many, "", list(verify_signals.DEFAULT_VERIFY_WARNING_PATTERNS), [])
    assert capped["warnings_count"] == 15
    assert len(capped["warnings_detected"]) == 10
    assert all(len(line) <= 200 for line in capped["warnings_detected"])


# contract: V515-C1
def test_v515_c1_fail_on_warning_gate_and_receipt_bypass_closure(tmp_path: Path) -> None:
    cmd = "python3 -c 'import sys; print(\"\\x1b[2K\\r\\x1b[33m(!) Some chunks are larger than 500 kB\\x1b[0m\")'"
    repo = _init_git_repo(tmp_path, verify_cmd=cmd)

    # 1) Default fail_on_warning_patterns=[] -> PASS with warnings captured
    rc = fsm_ops.cmd_run_verify(repo, task_id="T101", owner="impl-1", fencing_token=1, as_json=False)
    assert rc == 0
    receipt_path = repo / ".agents" / "goals" / "V515T" / "evidence" / "verify-T101.json"
    rec = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert rec["exit_code"] == 0
    assert rec["warnings_count"] == 1
    assert rec["warning_gate_failed"] is False
    assert rec["warnings_detected"][0].startswith("(!) Some chunks are larger than")
    assert len(rec["warning_config_sha256"]) == 64

    # Backward-compatible validation on legacy receipt (missing warning_config_sha256) when unconfigured
    task_obj = {"id": "T101", "verify_cmd": cmd}
    legacy_rec = dict(rec)
    legacy_rec.pop("warning_config_sha256", None)
    legacy_rec.pop("warnings_detected", None)
    legacy_rec.pop("warnings_count", None)
    legacy_rec.pop("warning_gate_failed", None)
    legacy_rec["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(legacy_rec)
    receipt_path.write_text(json.dumps(legacy_rec, indent=2) + "\n", encoding="utf-8")
    assert auto_exec.validate_verify_receipt(repo, "T101", task_obj, goal_id="V515T") == []

    # 2) Host enables fail_on_warning_patterns -> old receipt MUST be rejected by validate_verify_receipt
    cfg_path = repo / ".agents" / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["protocol"]["fail_on_warning_patterns"] = [r"Some chunks are larger than"]
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    errs = auto_exec.validate_verify_receipt(repo, "T101", task_obj, goal_id="V515T")
    assert any("warning_config_sha256" in e for e in errs), f"Expected warning_config_sha256 error, got {errs}"

    # Reuse for T102 MUST NOT reuse stale T101 receipt; instead runs and fails closed!
    rc_t102 = fsm_ops.cmd_run_verify(repo, task_id="T102", owner="impl-1", fencing_token=1, as_json=False)
    assert rc_t102 == 1
    rec_t102 = json.loads((repo / ".agents" / "goals" / "V515T" / "evidence" / "verify-T102.json").read_text(encoding="utf-8"))
    assert rec_t102["exit_code"] == 1
    assert rec_t102["warning_gate_failed"] is True
    assert not rec_t102.get("reused_from_task")


# contract: V515-C1
def test_v515_c1_driver_begin_injects_warnings_before_prompt_file_and_zero_chars_when_clean(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path, verify_cmd="python3 -c 'print(\"clean\")'")

    # Clean run: 0 warnings -> 0 extra chars in worker_prompt_file and worker_prompt
    rc = fsm_ops.cmd_run_verify(repo, task_id="T101", owner="impl-1", fencing_token=1, as_json=False)
    assert rc == 0

    # Move T101 to IN_REVIEW so driver-begin dispatches REVIEW
    tasks_path = repo / ".agents" / "goals" / "V515T" / "TASKS.yaml"
    tasks_path.write_text(tasks_path.read_text(encoding="utf-8").replace("status: TODO", "status: IN_REVIEW", 1), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "mark in review"], cwd=repo, check=True, capture_output=True)

    # First check clean dispatch (--host-driver writes worker_prompt_file, leaves worker_prompt empty)
    out_clean: list[str] = []
    orig_print = driver_ops.print if hasattr(driver_ops, "print") else None
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        rc_b = driver_ops.cmd_driver_begin(repo, owner="rev-1", host_driver=True, no_sync=True, no_push=True, as_json=True)
    assert rc_b == 0
    payload_clean = json.loads(buf.getvalue())
    assert "verify_warnings" not in payload_clean
    assert payload_clean["worker_prompt"] == ""
    clean_file_text = (repo / payload_clean["worker_prompt_file"]).read_text(encoding="utf-8")
    assert "Verify warnings observed" not in clean_file_text

    # Unlock so we can test dispatch WITH warnings
    coord_path = repo / ".agents" / "coordination.json"
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    coord["leases"] = {}
    coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")

    # Write a receipt with warnings
    receipt_path = repo / ".agents" / "goals" / "V515T" / "evidence" / "verify-T101.json"
    rec = json.loads(receipt_path.read_text(encoding="utf-8"))
    rec["warnings_detected"] = ["(!) Some chunks are larger than 500 kB"]
    rec["warnings_count"] = 1
    receipt_path.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add warning receipt"], cwd=repo, check=True, capture_output=True)

    buf2 = io.StringIO()
    with redirect_stdout(buf2):
        rc_b2 = driver_ops.cmd_driver_begin(repo, owner="rev-2", host_driver=True, no_sync=True, no_push=True, as_json=True)
    assert rc_b2 == 0
    payload_warn = json.loads(buf2.getvalue())
    assert payload_warn["verify_warnings"] == ["(!) Some chunks are larger than 500 kB"]
    assert payload_warn["worker_prompt"] == ""  # host_driver still leaves inline worker_prompt empty
    warn_file_text = (repo / payload_warn["worker_prompt_file"]).read_text(encoding="utf-8")
    assert "- Verify warnings observed (1): (!) Some chunks are larger than 500 kB" in warn_file_text
