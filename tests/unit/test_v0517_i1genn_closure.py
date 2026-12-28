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

import proto  # noqa: E402,F401
from forge_lib import guard_ops, release_ops, writeback_ops  # noqa: E402


def _load_forge_loop():
    spec = importlib.util.spec_from_file_location("forge_loop_i1genn", RUNTIME_SCRIPTS / "forge-loop.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _init_git_repo(tmp_path: Path) -> str:
    subprocess.run(["git", "init", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()


def test_p2_guard_malformed_config_fails_closed(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    cfg = tmp_path / ".forge-guard" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("{not valid json", encoding="utf-8")

    v_res = guard_ops.verify_guard(tmp_path, cmd="true")
    assert v_res["ok"] is False
    assert v_res["error"] == "INVALID_GUARD_CONFIG"

    c_res = guard_ops.check_guard(tmp_path)
    assert c_res["ok"] is False
    assert "INVALID_GUARD_CONFIG" in c_res["reason_codes"]


def test_p2_guard_required_verify_cmd_blocks_bypass_and_allows_authorized_override(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    cfg = tmp_path / ".forge-guard" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(
        json.dumps(
            {
                "schema_version": guard_ops.GUARD_SCHEMA_VERSION,
                "mode": "guard",
                "required_verify_cmd": "python3 -c \"import sys; sys.exit(0)\"",
                "require_independent_review": False,
            }
        ),
        encoding="utf-8",
    )

    # Ordinary caller cannot silently bypass required_verify_cmd with --cmd true
    bypass = guard_ops.verify_guard(tmp_path, cmd="true")
    assert bypass["ok"] is False
    assert bypass["error"] == "MANDATORY_VERIFY_CMD_BYPASS"

    # Authorized override succeeds and records provenance in receipt
    ov = guard_ops.verify_guard(
        tmp_path,
        cmd="true",
        allow_cmd_override=True,
        override_reason="Approved emergency hotfix verification",
    )
    assert ov["ok"] is True
    assert ov["cmd_override"] is True
    assert ov["override_reason"] == "Approved emergency hotfix verification"

    chk_ov = guard_ops.check_guard(tmp_path)
    assert chk_ov["ok"] is True

    # Tampering receipt cmd without override record must be rejected by check_guard
    rec_path = tmp_path / guard_ops.GUARD_RECEIPT_REL
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    rec["cmd"] = "true"
    rec["cmd_override"] = False
    rec["override_reason"] = ""
    rec_path.write_text(json.dumps(rec), encoding="utf-8")

    chk_tampered = guard_ops.check_guard(tmp_path)
    assert chk_tampered["ok"] is False
    assert "MANDATORY_VERIFY_CMD_BYPASS" in chk_tampered["reason_codes"]

    # Wrong candidate SHA rejected
    rec["cmd"] = "python3 -c \"import sys; sys.exit(0)\""
    rec["candidate_sha"] = "0" * 40
    rec_path.write_text(json.dumps(rec), encoding="utf-8")
    chk_stale = guard_ops.check_guard(tmp_path)
    assert chk_stale["ok"] is False
    assert "STALE_RECEIPT_HEAD_MISMATCH" in chk_stale["reason_codes"]


def test_p1_1_forge_loop_persists_stall_state_across_restarts(tmp_path: Path) -> None:
    loop = _load_forge_loop()
    _init_git_repo(tmp_path)
    fp = ("digest-abc", "EXECUTE_SLICE", "T101", "CLAIM", 0)

    # Round 1
    prev, stalls = loop._load_stall_state(tmp_path)
    assert prev is None and stalls == 0
    stop, stalls, reason = loop.evaluate_cross_round_stall(prev, fp, stalls, max_stall_rounds=3)
    assert (stop, stalls, reason) == (False, 0, "PROGRESS")
    loop._save_stall_state(tmp_path, fp, stalls)

    # Simulated restart #1 (round 2)
    prev, stalls = loop._load_stall_state(tmp_path)
    stop, stalls, reason = loop.evaluate_cross_round_stall(prev, fp, stalls, max_stall_rounds=3)
    assert (stop, stalls, reason) == (False, 1, "STALL_COUNTING")
    loop._save_stall_state(tmp_path, fp, stalls)

    # Simulated restart #2 (round 3 -> stall counting = 2)
    prev, stalls = loop._load_stall_state(tmp_path)
    stop, stalls, reason = loop.evaluate_cross_round_stall(prev, fp, stalls, max_stall_rounds=3)
    assert (stop, stalls, reason) == (False, 2, "STALL_COUNTING")
    loop._save_stall_state(tmp_path, fp, stalls)

    # Simulated restart #3 (round 4 -> CROSS_ROUND_STALL_STOP)
    prev, stalls = loop._load_stall_state(tmp_path)
    stop, stalls, reason = loop.evaluate_cross_round_stall(prev, fp, stalls, max_stall_rounds=3)
    assert (stop, stalls, reason) == (True, 3, "CROSS_ROUND_STALL_STOP")

    # Administrative HEAD commit with identical product tree does not change fingerprint
    fp_before = loop._compute_progress_fingerprint(tmp_path, "EXECUTE_SLICE", "T101", "CLAIM", 0)
    subprocess.run(["git", "commit", "--allow-empty", "-m", "chore: lock"], cwd=tmp_path, check=True, capture_output=True)
    fp_after = loop._compute_progress_fingerprint(tmp_path, "EXECUTE_SLICE", "T101", "CLAIM", 0)
    assert fp_before == fp_after


def test_p1_1_writeback_wires_clarification_and_pr_closure_and_backend(tmp_path: Path, capsys) -> None:
    sha = _init_git_repo(tmp_path)
    (tmp_path / ".agents" / "current").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".agents" / "config.json").write_text(
        json.dumps(
            {
                "project_policy": {
                    "mode": "bounded_continuous",
                    "integration_branch": "main",
                    "allowed_sources": ["github_issue"],
                    "input_sources": {"writeback_sink": "offline"},
                }
            }
        ),
        encoding="utf-8",
    )

    # First needs_clarification -> ASK_SINGLE_CLARIFICATION
    rc = writeback_ops.cmd_triage_input(
        tmp_path,
        source_id="issue-1",
        source_type="github_issue",
        revision="rev1",
        disposition="needs_clarification",
        as_json=True,
    )
    assert rc == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["clarification_action"] == "ASK_SINGLE_CLARIFICATION"
    assert out1["ask_clarification"] is True

    # Repeat same revision -> WAIT_WITHOUT_REASK (no nagging)
    rc = writeback_ops.cmd_triage_input(
        tmp_path,
        source_id="issue-1",
        source_type="github_issue",
        revision="rev1",
        disposition="needs_clarification",
        as_json=True,
    )
    assert rc == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["clarification_action"] == "WAIT_WITHOUT_REASK"
    assert out2["deduplicated"] is True

    # Updated revision -> AUTO_RESUME
    rc = writeback_ops.cmd_triage_input(
        tmp_path,
        source_id="issue-1",
        source_type="github_issue",
        revision="rev2",
        disposition="accepted_current",
        as_json=True,
    )
    assert rc == 0
    out3 = json.loads(capsys.readouterr().out)
    assert out3["clarification_action"] == "AUTO_RESUME"
    assert out3["auto_resume"] is True

    # Premature close blocked when PR is not verified merged into authorized_target_branch
    pstate = writeback_ops.load_project_state(tmp_path)
    pstate["sources"]["issue-1"]["pr_merged"] = False
    pstate["sources"]["issue-1"]["merged_to_branch"] = ""
    pstate["sources"]["issue-1"]["authorized_target_branch"] = "main"
    writeback_ops.save_project_state(tmp_path, pstate)

    rc = writeback_ops.cmd_execute_writeback(
        tmp_path,
        wb_id="wb-1",
        body="closing",
        source_id="issue-1",
        goal_id="G1",
        candidate=sha,
        delivery_state="merged",
        dry_run=True,
        as_json=True,
    )
    assert rc == 1
    out_blk = json.loads(capsys.readouterr().out)
    assert out_blk["host_backend"] == "offline"
    assert "PREMATURE_SOURCE_CLOSE_BLOCKED" in out_blk["error"]

    # Verified merge into authorized target branch allows dry-run close
    pstate["sources"]["issue-1"]["pr_merged"] = True
    pstate["sources"]["issue-1"]["merged_to_branch"] = "main"
    writeback_ops.save_project_state(tmp_path, pstate)

    rc = writeback_ops.cmd_execute_writeback(
        tmp_path,
        wb_id="wb-1",
        body="closing",
        source_id="issue-1",
        goal_id="G1",
        candidate=sha,
        delivery_state="merged",
        dry_run=True,
        as_json=True,
    )
    assert rc == 0
    out_ok = json.loads(capsys.readouterr().out)
    assert out_ok["host_backend"] == "offline"
    assert out_ok["record"]["pr_closure_eval"]["can_close_source"] is True


def test_p1_3_release_verdict_contradiction_blocks_pass(tmp_path: Path) -> None:
    # Explicit non-execution in observation
    hit1 = release_ops._result_contradicts_pass(
        tmp_path,
        {"observation": "OpenCode 和 Pi 未实际运行，仅验证矩阵。"},
    )
    assert hit1 is not None and "未实际运行" in hit1

    # Explicit NOT_INSTALLED table status in cited markdown
    md = tmp_path / "evidence.md"
    md.write_text("| Harness | Status |\n| opencode | NOT_INSTALLED |\n", encoding="utf-8")
    hit2 = release_ops._result_contradicts_pass(
        tmp_path,
        {"observation": "Matrix recorded.", "artifact": "evidence.md"},
    )
    assert hit2 is not None and "table status" in hit2

    # Explicit non-PASS status field in cited json
    js = tmp_path / "report.json"
    js.write_text(json.dumps({"summary": {"verdict": "BLOCKED"}}), encoding="utf-8")
    hit3 = release_ops._result_contradicts_pass(
        tmp_path,
        {"observation": "Checked.", "artifact": "report.json"},
    )
    assert hit3 is not None and "BLOCKED" in hit3

    # Exempt negative-test prose must NOT false-positive
    ok = release_ops._result_contradicts_pass(
        tmp_path,
        {"observation": "Negative test for NOT_RUN passed: gate properly rejected unexecuted claim."},
    )
    assert ok is None
