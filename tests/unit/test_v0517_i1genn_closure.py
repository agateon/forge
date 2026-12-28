from __future__ import annotations

import os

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


def test_p2_guard_rejects_self_declared_override_and_enforces_config_policy(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    cfg = tmp_path / ".forge-guard" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    req_cmd = 'python3 -c "import sys; sys.exit(0)"'

    # Case 1: allow_cmd_override not enabled in config -> even self-declared flag + reason MUST FAIL
    cfg.write_text(
        json.dumps(
            {
                "schema_version": guard_ops.GUARD_SCHEMA_VERSION,
                "mode": "guard",
                "required_verify_cmd": req_cmd,
                "require_independent_review": False,
            }
        ),
        encoding="utf-8",
    )
    self_decl = guard_ops.verify_guard(
        tmp_path,
        cmd="true",
        actor="ordinary-agent",
        allow_cmd_override=True,
        override_reason="I promise this is authorized",
    )
    assert self_decl["ok"] is False
    assert self_decl["error"] == "UNAUTHORIZED_VERIFY_CMD_OVERRIDE"

    # Case 2: Config explicitly allows override ONLY for release-lead
    cfg.write_text(
        json.dumps(
            {
                "schema_version": guard_ops.GUARD_SCHEMA_VERSION,
                "mode": "guard",
                "required_verify_cmd": req_cmd,
                "allow_cmd_override": True,
                "authorized_override_actors": ["release-lead"],
                "require_independent_review": False,
            }
        ),
        encoding="utf-8",
    )
    unauth = guard_ops.verify_guard(
        tmp_path,
        cmd="true",
        actor="ordinary-agent",
        allow_cmd_override=True,
        override_reason="trying to bypass",
    )
    assert unauth["ok"] is False
    assert unauth["error"] == "UNAUTHORIZED_VERIFY_CMD_OVERRIDE"

    from unittest import mock as _mock
    with _mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "GITHUB_ACTOR": "release-lead"}, clear=False):
        auth = guard_ops.verify_guard(
            tmp_path,
            cmd="true",
            actor="release-lead",
            allow_cmd_override=True,
            override_reason="Approved hotfix check",
        )
        assert auth["ok"] is True
        assert auth["cmd_override"] is True
        assert guard_ops.check_guard(tmp_path)["ok"] is True

    # Tampering receipt actor to ordinary-agent must be rejected by check_guard against live config
    rec_path = tmp_path / guard_ops.GUARD_RECEIPT_REL
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    rec["actor"] = "ordinary-agent"
    rec_path.write_text(json.dumps(rec), encoding="utf-8")
    chk_tampered = guard_ops.check_guard(tmp_path)
    assert chk_tampered["ok"] is False
    assert "UNAUTHORIZED_VERIFY_CMD_OVERRIDE" in chk_tampered["reason_codes"]

    # Wrong candidate SHA rejected
    rec["actor"] = "release-lead"
    rec["cmd"] = req_cmd
    rec["candidate_sha"] = "0" * 40
    rec_path.write_text(json.dumps(rec), encoding="utf-8")
    chk_stale = guard_ops.check_guard(tmp_path)
    assert chk_stale["ok"] is False
    assert "STALE_RECEIPT_HEAD_MISMATCH" in chk_stale["reason_codes"]


def test_p1_1_forge_loop_persists_stall_state_across_restarts(tmp_path: Path) -> None:
    loop = _load_forge_loop()
    _init_git_repo(tmp_path)
    fp = ("digest-abc", "EXECUTE_SLICE", "T101", "CLAIM", 0)

    prev, stalls = loop._load_stall_state(tmp_path)
    assert prev is None and stalls == 0
    stop, stalls, reason = loop.evaluate_cross_round_stall(prev, fp, stalls, max_stall_rounds=3)
    assert (stop, stalls, reason) == (False, 0, "PROGRESS")
    loop._save_stall_state(tmp_path, fp, stalls)

    for expected_stalls, expected_stop, expected_reason in [
        (1, False, "STALL_COUNTING"),
        (2, False, "STALL_COUNTING"),
        (3, True, "CROSS_ROUND_STALL_STOP"),
    ]:
        prev, stalls = loop._load_stall_state(tmp_path)
        stop, stalls, reason = loop.evaluate_cross_round_stall(prev, fp, stalls, max_stall_rounds=3)
        assert (stop, stalls, reason) == (expected_stop, expected_stalls, expected_reason)
        loop._save_stall_state(tmp_path, fp, stalls)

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

    rc = writeback_ops.cmd_triage_input(
        tmp_path,
        source_id="issue-1",
        source_type="github_issue",
        revision="rev1",
        disposition="needs_clarification",
        as_json=True,
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["clarification_action"] == "ASK_SINGLE_CLARIFICATION"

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

    rc = writeback_ops.cmd_triage_input(
        tmp_path,
        source_id="issue-1",
        source_type="github_issue",
        revision="rev2",
        disposition="accepted_current",
        as_json=True,
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["clarification_action"] == "AUTO_RESUME"

    pstate = writeback_ops.load_project_state(tmp_path)
    pstate["sources"]["issue-1"].update(
        {"pr_merged": False, "merged_to_branch": "", "authorized_target_branch": "main"}
    )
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
    assert "PREMATURE_SOURCE_CLOSE_BLOCKED" in json.loads(capsys.readouterr().out)["error"]

    pstate["sources"]["issue-1"].update({"pr_merged": True, "merged_to_branch": "main"})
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


def test_p1_3_structured_evidence_contract_binding(tmp_path: Path) -> None:
    cand = "a" * 40

    # Reject prose markdown when obligation requires structured JSON artifact
    md = tmp_path / "notes.md"
    md.write_text("Everything looks great!\n", encoding="utf-8")
    err_md = release_ops._validate_structured_evidence_contract(
        tmp_path,
        {"required_evidence": {"require_structured_artifact": True}},
        {"artifact": "notes.md"},
        expected_candidate_sha=cand,
    )
    assert err_md is not None and "structured JSON" in err_md

    # Reject non-PASS structured status
    bad_js = tmp_path / "bad.json"
    bad_js.write_text(json.dumps({"summary": {"status": "NOT_RUN"}}), encoding="utf-8")
    err_bad = release_ops._validate_structured_evidence_contract(
        tmp_path,
        {},
        {"artifact": "bad.json"},
        expected_candidate_sha=cand,
    )
    assert err_bad is not None and "NOT_RUN" in err_bad

    # Reject mismatched candidate_sha
    stale_js = tmp_path / "stale.json"
    stale_js.write_text(json.dumps({"status": "PASS", "candidate_sha": "b" * 40}), encoding="utf-8")
    err_stale = release_ops._validate_structured_evidence_contract(
        tmp_path,
        {},
        {"artifact": "stale.json"},
        expected_candidate_sha=cand,
    )
    assert err_stale is not None and "candidate_sha" in err_stale

    # Reject min_distinct_harnesses=2 when only 1 passing harness is recorded
    one_h = tmp_path / "one.json"
    one_h.write_text(
        json.dumps(
            {
                "status": "PASS",
                "candidate_sha": cand,
                "harness_runs": [
                    {"harness": "opencode@1.19.6", "executed": True, "status": "PASS"},
                    {"harness": "pi@0.73.1", "executed": False, "status": "NOT_RUN"},
                ],
            }
        ),
        encoding="utf-8",
    )
    err_one = release_ops._validate_structured_evidence_contract(
        tmp_path,
        {"required_evidence": {"require_structured_artifact": True, "min_distinct_harnesses": 2}},
        {"artifact": "one.json"},
        expected_candidate_sha=cand,
    )
    assert err_one is not None and "only 1 passing harness" in err_one

    # Accept when both distinct real harnesses pass and match candidate_sha
    two_h = tmp_path / "two.json"
    two_h.write_text(
        json.dumps(
            {
                "status": "PASS",
                "candidate_sha": cand,
                "harness_runs": [
                    {"harness": "opencode@1.19.6", "executed": True, "status": "PASS"},
                    {"harness": "pi@0.73.1", "executed": True, "status": "PASS"},
                ],
            }
        ),
        encoding="utf-8",
    )
    err_ok = release_ops._validate_structured_evidence_contract(
        tmp_path,
        {"required_evidence": {"require_structured_artifact": True, "min_distinct_harnesses": 2}},
        {"artifact": "two.json"},
        expected_candidate_sha=cand,
    )
    assert err_ok is None


def test_p1_3_real_archived_v517_erroneous_receipt_is_blocked(tmp_path: Path) -> None:
    """Replay the real published v0.5.17 RELEASE.json + t999-e244-acceptance.txt and verify check_release blocks it."""
    def _load_v517_file(rel: str) -> bytes:
        arch = REPO_ROOT / ".agents" / "archive" / "V517" / rel
        if arch.is_file():
            return arch.read_bytes()
        proc = subprocess.run(
            ["git", "show", f"v0.5.17:.agents/goals/V517/{rel}"],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
        raise AssertionError(f"Unable to load v0.5.17 fixture .agents/goals/V517/{rel}")

    _init_git_repo(tmp_path)
    goal_dir = tmp_path / ".agents" / "goals" / "V517"
    ev_dir = goal_dir / "evidence"
    ev_dir.mkdir(parents=True)
    (tmp_path / ".agents" / "coordination.json").write_text(
        json.dumps({"schema_version": 1, "active_goals": {"V517": {"goal_dir": ".agents/goals/V517", "status": "ACTIVE"}}}),
        encoding="utf-8",
    )
    for fname in ("GOAL.md", "ACCEPTANCE.json", "TASKS.yaml"):
        (goal_dir / fname).write_bytes(_load_v517_file(fname))
    (ev_dir / "t999-e244-acceptance.txt").write_bytes(_load_v517_file("evidence/t999-e244-acceptance.txt"))

    subprocess.run(["git", "add", ".agents"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "baseline"], cwd=tmp_path, check=True, capture_output=True)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    rel_doc = json.loads(_load_v517_file("RELEASE.json").decode("utf-8"))
    rel_doc["candidate"] = sha
    (goal_dir / "RELEASE.json").write_text(json.dumps(rel_doc, indent=2), encoding="utf-8")

    errs = release_ops.check_release(tmp_path, "V517", require_verify_proof=False)
    assert any("V517-C3" in e and "shared non-JSON artifact" in e for e in errs), errs
    assert any("V517-C4" in e and "shared non-JSON artifact" in e for e in errs), errs
