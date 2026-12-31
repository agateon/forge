"""V6B1-C2 & V6B1R1-C3 regression tests: original intent preservation (M3) and fail-closed revision concurrency guard (M4)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

import proto  # noqa: E402
from forge_lib import coordination, coordination_leases, driver_ops, intent_control  # noqa: E402


def _init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-b", "dev/auto-dev"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True, capture_output=True)
    (root / "README.md").write_text("# Demo\n", encoding="utf-8")
    (root / ".agents").mkdir(parents=True, exist_ok=True)
    (root / ".agents" / "config.json").write_text(
        json.dumps({"integration_branch": "dev/auto-dev", "default_branch": "main"}),
        encoding="utf-8",
    )
    coord = {
        "schema_version": 1,
        "fencing_token": 10,
        "active_goals": {
            "G1": {"goal_dir": ".agents/goals/G1", "status": "ACTIVE", "goal_revision": 1}
        },
        "leases": {},
        "max_concurrency": 1,
    }
    (root / ".agents" / "coordination.json").write_text(json.dumps(coord, indent=2), encoding="utf-8")
    gdir = root / ".agents" / "goals" / "G1"
    (gdir / "evidence").mkdir(parents=True, exist_ok=True)
    (gdir / "TASKS.yaml").write_text(
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T101\n"
        "    title: Build calculator UI layout\n"
        "    status: DONE\n"
        "    depends_on: []\n"
        "  - id: T102\n"
        "    title: Implement core math engine\n"
        "    status: DONE\n"
        "    depends_on: []\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, capture_output=True)


def test_v6b1_c2_original_intent_and_sensitive_controlled_ref(tmp_path: Path) -> None:
    # contract: V6B1-C2
    # contract: V6B1R1-C3
    _init_git_repo(tmp_path)
    p1 = intent_control.record_original_intent(
        tmp_path,
        "G1",
        raw_intent="Build a clean Qt calculator with great UX; discover environment automatically",
        authorization_boundary="local-repo-only",
        must_preserve=["Qt", "calculator"],
    )
    assert p1["goal_revision"] == 1
    brief = intent_control.render_intent_brief(tmp_path, "G1")
    assert "rev=1" in brief
    assert "Qt calculator" in brief

    # Sensitive intent must never store raw text in INTENT.json
    p2 = intent_control.record_original_intent(
        tmp_path,
        "G1",
        raw_intent="TOP-SECRET-CLIENT-KEY-12345",
        sensitive=True,
    )
    assert p2["original_intent"] == ""
    assert p2["controlled_ref"].startswith("controlled-local-intent:sha256:")
    raw_file = intent_control.intent_path(tmp_path, "G1").read_text(encoding="utf-8")
    assert "TOP-SECRET-CLIENT-KEY-12345" not in raw_file


def test_p0_3_revise_reopens_affected_tasks_quarantines_evidence_and_preserves_unaffected(tmp_path: Path) -> None:
    """Reproduces tbs6v3 P0-3: TASKS.yaml + evidence must actually mutate and invalidate."""
    # contract: V6B1R1-C3
    _init_git_repo(tmp_path)
    intent_control.record_original_intent(tmp_path, "G1", raw_intent="Initial calculator goal")
    ev_dir = tmp_path / ".agents" / "goals" / "G1" / "evidence"
    ev_ui = ev_dir / "verify-T101.json"
    ev_core = ev_dir / "verify-T102.json"
    ev_ui.write_text('{"task_id": "T101", "exit_code": 0}\n', encoding="utf-8")
    ev_core.write_text('{"task_id": "T102", "exit_code": 0}\n', encoding="utf-8")
    ev_ui_sha = intent_control._sha256_file(ev_ui)

    # Natural-language correction WITHOUT explicitly passing affected_tasks must infer T101 (UI layout)
    out = intent_control.revise_goal_intent(
        tmp_path,
        "G1",
        correction="Switch calculator UI layout to scientific mode with dark theme",
    )
    assert out["ok"] is True
    assert out["previous_revision"] == 1
    assert out["goal_revision"] == 2
    assert out["fencing_token"] == 11
    assert "T101" in out["affected_tasks"]
    assert "T101" in out["reopened_tasks"]
    assert "T102" not in out["reopened_tasks"]

    # TASKS.yaml actually reopened T101 -> TODO while preserving unaffected T102 -> DONE
    parsed = proto.parse_tasks_yaml((tmp_path / ".agents" / "goals" / "G1" / "TASKS.yaml").read_text(encoding="utf-8"))
    by_id = {t["id"]: t["status"] for t in parsed["tasks"]}
    assert by_id["T101"] == "TODO"
    assert by_id["T102"] == "DONE"

    # Affected verify-T101.json was quarantined; unaffected verify-T102.json remains intact
    assert not ev_ui.is_file()
    assert ev_core.is_file()

    # Invalidated SHA-256 is rejected by release-gate evidence check even if copied back
    ok_ev, err_ev = intent_control.check_invalidated_evidence(
        tmp_path,
        "G1",
        artifact_rel=".agents/goals/G1/evidence/verify-T101.json",
        artifact_sha256=ev_ui_sha,
    )
    assert ok_ev is False
    assert "INVALIDATED_EVIDENCE" in err_ev


def test_p0_3_fail_closed_revision_guard_rejects_stale_missing_and_future_and_binds_lease(
    tmp_path: Path, capsys
) -> None:
    """Reproduces tbs6v3 P0-3: stale (1), missing (None), and future (999) revisions MUST all be rejected."""
    _init_git_repo(tmp_path)
    intent_control.record_original_intent(tmp_path, "G1", raw_intent="Original goal")

    # Program-bound claimed_goal_revision is recorded on lease at claim time
    claim = coordination_leases.claim_work_unit(
        tmp_path,
        goal_id="G1",
        task_id="T101",
        owner="worker-1",
        resources=["ui"],
    )
    assert claim["ok"] is True
    assert claim["lease"]["claimed_goal_revision"] == 1

    # User injects correction -> bumps revision to 2 and revokes active lease
    rev = intent_control.revise_goal_intent(tmp_path, "G1", correction="Add dark theme requirement", affected_tasks=["T101"])
    assert rev["goal_revision"] == 2
    assert "G1/T101" in rev["revoked_leases"]

    # Direct fail-closed check_revision_currency: rejects 1 (stale), None (missing), 999 (future); accepts 2
    for bad_rev, expected_code in [(1, "STALE_GOAL_REVISION"), (None, "MISSING_GOAL_REVISION"), (999, "FUTURE_GOAL_REVISION")]:
        ok, err, meta = intent_control.check_revision_currency(tmp_path, "G1", claimed_revision=bad_rev)
        assert ok is False, f"Expected rejection for claimed_revision={bad_rev!r}"
        assert expected_code in err
        assert meta["error_code"] == expected_code

    ok_cur, _, _ = intent_control.check_revision_currency(tmp_path, "G1", claimed_revision=2)
    assert ok_cur is True

    # driver_settle MUST reject stale (1), missing (omitted), and future (999) revisions
    rf = tmp_path / ".tmp" / "worker-result.json"
    rf.parent.mkdir(parents=True, exist_ok=True)
    for bad_payload_rev, expected_code in [(1, "STALE_GOAL_REVISION"), ("__OMIT__", "STALE_GOAL_REVISION"), (999, "STALE_GOAL_REVISION")]:
        payload = {
            "schema_version": 1,
            "delivery_type": "implement",
            "task_id": "T101",
            "owner": "worker-1",
            "epoch": 11,
            "base_sha": "0" * 40,
            "verdict": "DONE",
            "summary": "Attempt settle under invalid revision",
            "evidence_refs": [],
        }
        if bad_payload_rev != "__OMIT__":
            payload["goal_revision"] = bad_payload_rev
        rf.write_text(json.dumps(payload), encoding="utf-8")
        rc = driver_ops.cmd_driver_settle(
            tmp_path,
            result_file=str(rf),
            task_id="T101",
            owner="worker-1",
            goal_id="G1",
            no_push=True,
            as_json=True,
        )
        assert rc == 2
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is False
        assert out["error_code"] in {expected_code, "MISSING_GOAL_REVISION", "FUTURE_GOAL_REVISION"}


def test_v6b1r1_write_unified_lock_and_deliver_result_fail_closed_and_inference(tmp_path: Path, capsys) -> None:
    # contract: V6B1R1-C3
    """Verify write_unified_lock binds claimed_goal_revision, NL inference ignores YAML keys/stopwords,
    deliver-result + driver-settle reject missing/future/malformed revisions even without INTENT.json,
    and validate_verify_receipt rejects restored invalidated verify receipts."""
    from forge_lib import delivery_ops, driver_ops, fsm_ops, intent_control, state_store

    _init_git_repo(tmp_path)
    gdir = tmp_path / ".agents" / "goals" / "G2"
    (gdir / "evidence").mkdir(parents=True, exist_ok=True)
    tasks_yaml = (
        "goal_id: G2\n"
        "tasks:\n"
        "  - id: T101\n"
        "    milestone: M1\n"
        "    title: Build arithmetic parser engine\n"
        "    status: DONE\n"
        "    depends_on: []\n"
        "  - id: T102\n"
        "    milestone: M1\n"
        "    title: Build dark theme UI layout\n"
        "    status: DONE\n"
        "    depends_on: [T101]\n"
    )
    (gdir / "TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")

    # 1. NL inference MUST ignore YAML metadata keys (milestone/depends_on) and stopwords (to/on)
    inferred_1 = intent_control._infer_affected_tasks_from_yaml(
        tasks_yaml, "Switch calculator UI layout to scientific mode with dark theme"
    )
    assert inferred_1 == ["T102"], f"Expected only ['T102'], got {inferred_1}"
    inferred_2 = intent_control._infer_affected_tasks_from_yaml(
        tasks_yaml, "Turn on dark theme for the UI"
    )
    assert inferred_2 == ["T102"], f"Expected only ['T102'], got {inferred_2}"

    # 2. state_store.write_unified_lock binds program-owned claimed_goal_revision on authoritative lease (no INTENT.json)
    state_store.write_unified_lock(
        tmp_path,
        status="locked",
        task_id="T102",
        owner="worker-a",
        fencing_token=15,
        base_sha="0" * 40,
        goal_id="G2",
    )
    coord = state_store.load_coordination(tmp_path)
    lease = coord["leases"]["G2/T102"]
    assert lease["claimed_goal_revision"] == 1

    # 3. Active valid lease: v0.6+ INTENT.json goal rejects omitted/None/future/malformed goal_revision in BOTH driver-settle & deliver-result
    intent_control.record_original_intent(tmp_path, "G2", raw_intent="Build calculator with dark UI")
    rf = tmp_path / ".tmp" / "worker-result.json"
    rf.parent.mkdir(parents=True, exist_ok=True)
    for bad_val, expected_codes in [
        ("__OMIT__", {"MISSING_GOAL_REVISION"}),
        (None, {"MISSING_GOAL_REVISION"}),
        (999, {"FUTURE_GOAL_REVISION"}),
        ("not-an-int", {"INVALID_GOAL_REVISION"}),
    ]:
        payload = {
            "schema_version": 1,
            "delivery_type": "implement",
            "task_id": "T102",
            "owner": "worker-a",
            "epoch": 15,
            "base_sha": "0" * 40,
            "verdict": "DONE",
            "summary": "test",
            "evidence_refs": [],
        }
        if bad_val != "__OMIT__":
            payload["goal_revision"] = bad_val
        rf.write_text(json.dumps(payload), encoding="utf-8")

        rc_s = driver_ops.cmd_driver_settle(
            tmp_path,
            result_file=str(rf),
            task_id="T102",
            owner="worker-a",
            expected_epoch=15,
            goal_id="G2",
            no_push=True,
            as_json=True,
        )
        assert rc_s == 2
        out_s = json.loads(capsys.readouterr().out)
        assert out_s["error_code"] in expected_codes

        rc_d = delivery_ops.cmd_deliver_result(
            tmp_path,
            result_file=rf,
            unit_mode=True,
            owner="worker-a",
            expected_epoch=15,
            base_sha="0" * 40,
            goal_id="G2",
            task_id="T102",
            as_json=True,
        )
        assert rc_d == 2
        out_d = json.loads(capsys.readouterr().out)
        assert out_d["error_code"] in expected_codes

    # 4. Quarantine & verify-proof rejection: restored invalidated verify-T102.json MUST be rejected by validate_verify_receipt
    v_path = gdir / "evidence" / "verify-T102.json"
    v_bytes = json.dumps({"task_id": "T102", "ok": True}).encode("utf-8")
    v_path.write_bytes(v_bytes)
    intent_control.revise_goal_intent(
        tmp_path,
        "G2",
        correction="Turn on dark theme for the UI",
        actor="user",
    )
    assert not v_path.exists()
    # Simulate tampering / restoring the quarantined verify receipt
    v_path.write_bytes(v_bytes)
    v_errs = fsm_ops.validate_verify_receipt(
        tmp_path,
        "T102",
        {"id": "T102", "verify_cmd": "pytest -q"},
        goal_id="G2",
        receipt_ref="WORKTREE",
    )
    assert any("INVALIDATED_EVIDENCE" in e for e in v_errs), f"Expected INVALIDATED_EVIDENCE error, got {v_errs}"
