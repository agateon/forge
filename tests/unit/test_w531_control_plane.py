# contract: W531-C1
"""W531-C1: Deterministic control-plane offload tests (positive & negative counterexamples)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

import proto  # noqa: E402
from forge_lib import delivery_ops, init_goal_ops  # noqa: E402


def _load_forge_loop():
    spec = importlib.util.spec_from_file_location("forge_loop_w531", RUNTIME_SCRIPTS / "forge-loop.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def _init_mini_repo(tmp_path: Path, *, with_origin_drift: bool = False) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / ".agents").mkdir(parents=True)
    (repo / ".agents" / "config.json").write_text(
        json.dumps(
            {
                "protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"},
                "project_policy": {"explicit_stop": False, "authorization_revoked": False},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "lock.json").write_text(
        json.dumps({"status": "halted", "fencing_token": 1, "owner": "", "task_id": ""}) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")

    if with_origin_drift:
        # Create an unmerged commit on refs/remotes/origin/main
        _git(repo, "checkout", "-b", "tmp-main")
        (repo / "MAIN_ONLY.txt").write_text("remote main advance\n", encoding="utf-8")
        _git(repo, "add", "MAIN_ONLY.txt")
        _git(repo, "commit", "-m", "advance origin/main")
        main_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
        _git(repo, "update-ref", "refs/remotes/origin/main", main_sha)
        _git(repo, "checkout", "dev/auto-dev")
        _git(repo, "branch", "-D", "tmp-main")
    return repo


def _write_goal_spec(path: Path, *, scaffold_acceptance: bool = False) -> Path:
    spec = {
        "goal_id": "G531",
        "title": "Test deterministic init",
        "summary": "Verify init-goal scaffold and ancestor precheck",
        "authority_refs": ["README.md"],
        "scaffold_acceptance": scaffold_acceptance,
        "clauses": [
            {
                "id": "G531-C1",
                "text": "Deliver deterministic check",
                "independent": True,
                "evidence_contract": {
                    "format": "json",
                    "required_keys": ["goal_id", "obligation_id", "verdict"],
                },
            }
        ],
        "tasks": [
            {
                "id": "T101",
                "title": "Implement demo",
                "clauses": ["G531-C1"],
                "write_scope": ["README.md"],
                "verify_cmd": "python3 -c 'print(1)'",
            }
        ],
    }
    path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    return path


def test_init_goal_scaffold_acceptance_and_ancestor_precheck(tmp_path: Path):
    repo = _init_mini_repo(tmp_path, with_origin_drift=True)
    spec_path = _write_goal_spec(tmp_path / "spec.json", scaffold_acceptance=False)

    # Negative: --check-release-ancestor MUST reject when origin/main is not an ancestor of HEAD
    rc_drift = init_goal_ops.cmd_init_goal(
        repo,
        from_json=spec_path,
        acceptance_mode="task",
        check_release_ancestor=True,
    )
    assert rc_drift == 1

    # Sync origin/main into dev/auto-dev
    _git(repo, "merge", "--no-edit", "refs/remotes/origin/main")

    # Positive: with ancestor synced and scaffold_acceptance=True, ACCEPTANCE.json is compiled with digest & contract
    rc_ok = init_goal_ops.cmd_init_goal(
        repo,
        from_json=spec_path,
        acceptance_mode="task",
        scaffold_acceptance=True,
        check_release_ancestor=True,
    )
    assert rc_ok == 0
    acc_path = repo / ".agents" / "current" / "ACCEPTANCE.json"
    assert acc_path.is_file()
    acc = json.loads(acc_path.read_text(encoding="utf-8"))
    assert acc["goal_id"] == "G531"
    assert len(acc["goal_obligation_digest"]) == 64
    c1 = acc["obligations"]["G531-C1"]
    assert c1["independent"] is True
    assert c1["evidence_contract"]["required_keys"] == ["goal_id", "obligation_id", "verdict"]


def test_plan_update_in_lease_positive_and_negative(tmp_path: Path):
    repo = _init_mini_repo(tmp_path)
    spec_path = _write_goal_spec(tmp_path / "spec.json")
    assert init_goal_ops.cmd_init_goal(repo, from_json=spec_path, acceptance_mode="bootstrap", unlock=True) == 0

    # Mark T000 DONE and T101 IN_PROGRESS with active lock held by worker-a at epoch 7
    tasks_path = repo / ".agents" / "current" / "TASKS.yaml"
    txt = tasks_path.read_text(encoding="utf-8")
    txt = txt.replace("status: TODO", "status: DONE", 1)
    txt = txt.replace("status: TODO", "status: IN_PROGRESS", 1)
    tasks_path.write_text(txt, encoding="utf-8")
    expire = (datetime.now(timezone.utc) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (repo / ".agents" / "lock.json").write_text(
        json.dumps(
            {
                "status": "locked",
                "owner": "worker-a",
                "task_id": "T101",
                "fencing_token": 7,
                "expire_at": expire,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    update_json = tmp_path / "update.json"
    update_json.write_text(
        json.dumps({"update_tasks": [{"id": "T101", "write_scope": ["README.md", "docs/new.md"]}]}),
        encoding="utf-8",
    )

    # Negative 1: without --in-lease, updating IN_PROGRESS task must fail
    assert delivery_ops.cmd_plan_update(repo, from_json=update_json, reason="no-lease") == 1
    # Negative 2: wrong owner must fail
    assert delivery_ops.cmd_plan_update(
        repo, from_json=update_json, in_lease=True, lease_owner="worker-b", expected_epoch=7
    ) == 1
    # Negative 3: wrong epoch must fail
    assert delivery_ops.cmd_plan_update(
        repo, from_json=update_json, in_lease=True, lease_owner="worker-a", expected_epoch=99
    ) == 1

    # Positive: matching active lease owner + epoch updates IN_PROGRESS task cleanly without unlock
    assert delivery_ops.cmd_plan_update(
        repo, from_json=update_json, in_lease=True, lease_owner="worker-a", expected_epoch=7, reason="expand scope"
    ) == 0
    updated_tasks = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))["tasks"]
    t101 = next(t for t in updated_tasks if t["id"] == "T101")
    assert "docs/new.md" in t101["write_scope"]
    assert t101["status"] == "IN_PROGRESS"

    # Negative 4: attempting to update DONE task T000 even with valid in-lease auth must fail
    done_upd = tmp_path / "done_upd.json"
    done_upd.write_text(json.dumps({"update_tasks": [{"id": "T000", "title": "Tampered"}]}), encoding="utf-8")
    assert delivery_ops.cmd_plan_update(
        repo, from_json=done_upd, in_lease=True, lease_owner="worker-a", expected_epoch=7
    ) == 1


def test_deterministic_t000_slice_zero_llm_positive_and_negative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fl = _load_forge_loop()
    result_file = tmp_path / ".tmp" / "worker-result.json"
    calls: list[dict] = []

    def _fake_settle(repo_root, **kwargs):
        calls.append(kwargs)
        payload = json.loads(Path(kwargs["result_file"]).read_text(encoding="utf-8"))
        assert payload["task_id"] == "T000"
        assert payload["verdict"] == "DONE"
        print(json.dumps({"ok": True, "task_id": "T000", "verdict": "DONE"}))
        return 0

    monkeypatch.setattr(fl.proto, "cmd_driver_settle", _fake_settle)
    rc, data, _ = fl.execute_deterministic_t000_slice(
        tmp_path,
        result_file=result_file,
        owner="driver-t000",
        epoch=10,
        base_sha="abc123",
        goal_id="G531",
        no_push=True,
    )
    assert rc == 0
    assert data["ok"] is True
    assert len(calls) == 1

    # Negative: failing baseline verify_cmd inside driver-settle fails closed
    def _failing_settle(repo_root, **kwargs):
        print(json.dumps({"ok": False, "error": "VERIFY_FAILED"}))
        return 1

    monkeypatch.setattr(fl.proto, "cmd_driver_settle", _failing_settle)
    rc_fail, data_fail, _ = fl.execute_deterministic_t000_slice(
        tmp_path,
        result_file=result_file,
        owner="driver-t000",
        epoch=11,
        base_sha="abc123",
        goal_id="G531",
        no_push=True,
    )
    assert rc_fail == 1
    assert data_fail["ok"] is False


def test_zero_gap_seal_eligibility_never_bypasses_t999(tmp_path: Path):
    repo = _init_mini_repo(tmp_path)
    spec_path = _write_goal_spec(tmp_path / "spec.json")
    assert init_goal_ops.cmd_init_goal(repo, from_json=spec_path, acceptance_mode="bootstrap", unlock=True) == 0

    # Negative: upstream tasks still TODO -> not eligible
    res_todo = delivery_ops.evaluate_zero_gap_seal_eligibility(repo, t998_verdict="DONE", appended_tasks=[])
    assert res_todo["eligible"] is False
    assert res_todo["requires_independent_t999"] is True

    # Mark all non-T998/T999 tasks DONE
    tasks_path = repo / ".agents" / "current" / "TASKS.yaml"
    parsed = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    for t in parsed["tasks"]:
        if t["id"] not in {"T998", "T999"}:
            t["status"] = "DONE"
    tasks_path.write_text(init_goal_ops._render_tasks_yaml("G531", parsed["tasks"]), encoding="utf-8")

    # Negative: remediation task appended -> not eligible
    res_rem = delivery_ops.evaluate_zero_gap_seal_eligibility(repo, t998_verdict="DONE", appended_tasks=["T102"])
    assert res_rem["eligible"] is False
    assert res_rem["requires_independent_t999"] is True

    # Positive: all upstream DONE, 0 remediation appended -> eligible, independent T999 still required
    res_ok = delivery_ops.evaluate_zero_gap_seal_eligibility(repo, t998_verdict="DONE", appended_tasks=[])
    assert res_ok["eligible"] is True
    assert res_ok["reason"] == "ZERO_GAP_CONVERGED"
    assert res_ok["requires_independent_t999"] is True


def test_in_lease_plan_update_unified_state_lease_epoch_and_no_legacy_fallthrough(tmp_path: Path):
    """W531-C1: unified coordination.json uses lease_epoch and never falls through to legacy lock.json."""
    from datetime import UTC, datetime, timedelta

    from forge_lib import coordination, delivery_ops

    agents = tmp_path / ".agents"
    agents.mkdir(parents=True)
    future = (datetime.now(UTC) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    coord = {
        "schema_version": 2,
        "fencing_token": 390,
        "leases": {
            "W531/T998": {
                "goal_id": "W531",
                "task_id": "T998",
                "owner": "worker-unified",
                "lease_epoch": 390,
                "state": "ACTIVE",
                "expires_at": future,
            }
        },
    }
    (agents / "coordination.json").write_text(json.dumps(coord), encoding="utf-8")
    # Put a spoofed legacy lock.json that must NOT be trusted in unified state
    (agents / "lock.json").write_text(
        json.dumps(
            {
                "status": "locked",
                "owner": "legacy-spoof",
                "fencing_token": 999,
                "task_id": "T998",
                "expire_at": future,
            }
        ),
        encoding="utf-8",
    )
    assert coordination.is_unified_state(tmp_path)

    ok, err, leased = delivery_ops._verify_active_lease_for_plan_update(
        tmp_path,
        goal_id="W531",
        lease_owner="worker-unified",
        expected_epoch=390,
    )
    assert ok, err
    assert leased == {"T998"}

    ok_bad, err_bad, leased_bad = delivery_ops._verify_active_lease_for_plan_update(
        tmp_path,
        goal_id="W531",
        lease_owner="legacy-spoof",
        expected_epoch=999,
    )
    assert not ok_bad
    assert "IN_LEASE_AUTH_FAILED" in err_bad
    assert leased_bad == set()


def test_release_clause_extraction_ignores_cross_goal_prose_refs():
    """Cross-goal references like W530-C1 in W531 GOAL.md prose must not shadow W531-C* clauses."""
    import re

    goal_text = (
        "# Goal W531\n"
        "- **W531-C1**: Control plane.\n"
        "- **W531-C2**: Preserve W530-C1/C2 negative-case rejections.\n"
        "- **W531-C3**: Liveness.\n"
    )
    goal_id = "W531"
    all_clauses = set(re.findall(r"\b([A-Z][A-Z0-9]*\d+-C\d+)\b", goal_text))
    assert "W530-C1" in all_clauses
    own_prefix = f"{goal_id}-C"
    clauses = {c for c in all_clauses if c.startswith(own_prefix)} or all_clauses
    assert clauses == {"W531-C1", "W531-C2", "W531-C3"}
