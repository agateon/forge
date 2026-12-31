"""Unit tests for V6B1-C4: Automatic session telemetry & compact program-driven dispatch (M5 + M6)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

from forge_lib import dispatch_ops, loop_helpers, session_telemetry  # noqa: E402


def test_parse_opencode_jsonl_and_unknown_fallback() -> None:
    # contract: V6B1-C4
    sample_jsonl = "\n".join(
        [
            json.dumps({"type": "step_start", "sessionID": "ses_abc123", "part": {"type": "step-start"}}),
            json.dumps(
                {
                    "type": "step_finish",
                    "sessionID": "ses_abc123",
                    "part": {
                        "type": "step-finish",
                        "model": "xrouter/nx5",
                        "provider": "xrouter",
                        "tokens": {"input": 1200, "output": 250, "total": 1450},
                        "cost": 0.0042,
                    },
                }
            ),
        ]
    )
    parsed = session_telemetry.parse_harness_usage(sample_jsonl)
    assert parsed["session_id"] == "ses_abc123"
    assert parsed["tokens_input"] == 1200
    assert parsed["tokens_output"] == 250
    assert parsed["tokens_total"] == 1450
    assert parsed["cost"] == 0.0042

    # Missing/non-JSON output must explicitly report UNKNOWN (never fabricate numbers)
    empty = session_telemetry.parse_harness_usage("plain text without json usage")
    assert empty["session_id"] == "UNKNOWN"
    assert empty["tokens_total"] == "UNKNOWN"
    assert empty["cost"] == "UNKNOWN"
    assert empty["model"] == "UNKNOWN"


def test_record_and_summarize_main_and_child_telemetry(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    rec_main = loop_helpers.record_loop_slice_telemetry(
        repo,
        goal_id="G_TEL1",
        task_id="T101",
        harness="opencode",
        elapsed_ms=3400,
        settle_status="DONE",
        role="driver",
        session_kind="main",
        model="xrouter/nx5",
        provider="xrouter",
        raw_harness_output=json.dumps(
            {
                "type": "step_finish",
                "sessionID": "ses_main_1",
                "part": {"tokens": {"input": 500, "output": 100, "total": 600}, "cost": 0},
            }
        ),
    )
    assert rec_main["session_kind"] == "main"
    assert rec_main["tokens_total"] == 600
    assert rec_main["failure_type"] == "NONE"

    rec_child = loop_helpers.record_loop_slice_telemetry(
        repo,
        goal_id="G_TEL1",
        task_id="T101",
        harness="dsh",
        elapsed_ms=1200,
        settle_status="FAILED",
        role="reviewer",
        session_kind="child",
        failure_type="VERIFY_FAILED",
        raw_harness_output="non-json stderr output",
    )
    assert rec_child["session_kind"] == "child"
    assert rec_child["tokens_total"] == "UNKNOWN"
    assert rec_child["cost"] == "UNKNOWN"
    assert rec_child["failure_type"] == "VERIFY_FAILED"

    summary = session_telemetry.summarize_goal_telemetry(repo, "G_TEL1")
    assert summary["total_sessions"] == 2
    assert summary["main_sessions"] == 1
    assert summary["child_sessions"] == 1
    assert summary["total_elapsed_ms"] == 4600
    assert summary["known_tokens_total"] == 600
    assert summary["unknown_token_sessions"] == 1
    assert summary["by_settle_status"]["DONE"] == 1
    assert summary["by_settle_status"]["FAILED"] == 1
    assert summary["by_failure_type"]["VERIFY_FAILED"] == 1


def test_compact_dispatch_envelope_strips_boilerplate_and_keeps_contract_fields() -> None:
    full_payload = {
        "ok": True,
        "action": "DISPATCH",
        "decision": "CLAIM",
        "project_action": "EXECUTE_SLICE",
        "goal_id": "V6B1",
        "task_id": "T104",
        "mode": "IMPLEMENT",
        "goal_revision": 2,
        "intent_brief": "rev=2 | original=Build X",
        "write_scope": ["runtime/scripts/forge_lib/session_telemetry.py"],
        "verify_cmd": "python3 -m pytest -q tests/unit/test_v6b1_telemetry_and_dispatch.py",
        "driver_command": "forge proto driver-begin --owner impl --json",
        "verbose_protocol_prose": "A" * 4000,
        "redundant_debug_dump": {"huge": ["x"] * 200},
    }
    compact = dispatch_ops.build_compact_dispatch_envelope(full_payload)
    assert compact["compact"] is True
    assert compact["goal_id"] == "V6B1"
    assert compact["task_id"] == "T104"
    assert compact["goal_revision"] == 2
    assert compact["intent_brief"] == "rev=2 | original=Build X"
    assert "verbose_protocol_prose" not in compact
    assert "redundant_debug_dump" not in compact
    assert len(json.dumps(compact)) < len(json.dumps(full_payload)) * 0.25


def test_rework_p1_partial_tokens_stay_unknown_and_cmd_dispatch_wires_compact(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    # Only total present -> input and output MUST remain UNKNOWN (never fabricated as 0)
    partial_line = json.dumps({"type": "step_finish", "sessionID": "ses_part", "part": {"tokens": {"total": 999}}})
    parsed = session_telemetry.parse_harness_usage(partial_line)
    assert parsed["tokens_total"] == 999
    assert parsed["tokens_input"] == "UNKNOWN"
    assert parsed["tokens_output"] == "UNKNOWN"
    assert parsed["cost"] == "UNKNOWN"

    # Live cmd_dispatch must attach compact_envelope and honor compact=True
    fake_plan = {
        "ok": True,
        "action": "DISPATCH",
        "project_action": "EXECUTE_SLICE",
        "decision": "CLAIM",
        "mode": "IMPLEMENT",
        "goal_id": "V6B1",
        "task_id": "T104",
        "worker_owner": "impl",
        "child_process_cmd": "echo hi",
        "worker_prompt": "X" * 3000,
        "reason": "",
    }
    monkeypatch.setattr(dispatch_ops, "build_dispatch_plan", lambda *a, **kw: dict(fake_plan))
    rc = dispatch_ops.cmd_dispatch(
        tmp_path,
        owner="impl",
        capabilities=set(),
        harness="opencode",
        as_json=True,
        compact=True,
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["compact"] is True
    assert out["task_id"] == "T104"
    assert "worker_prompt" not in out

    # Non-compact dispatch MUST NOT bloat output by attaching a redundant compact_envelope copy
    rc_full = dispatch_ops.cmd_dispatch(
        tmp_path,
        owner="impl",
        capabilities=set(),
        harness="opencode",
        as_json=True,
        compact=False,
    )
    assert rc_full == 0
    out_full = json.loads(capsys.readouterr().out)
    assert "compact_envelope" not in out_full
    assert len(json.dumps(out)) < len(json.dumps(out_full)) * 0.25
