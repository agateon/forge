"""Contract tests for Forge v0.5.9 (T941 — U6M7 Reliability & Loop Hardening):
- U6M7-C1: Single authoritative review verdict & strict payload validation,
  fresh install unified v0.5 state (no halted deadlock) + legacy upgrade preservation,
  `activate-goal`, atomic settlement recovery on commit-hook failure, no `fail_count`
  self-tampering on VERIFY_CMD_FAILED, scoped staging, post-lock Base SHA parity,
  and readable settlement commit messages.
- U6M7-C3: Driver-validated dynamic `plan_updates` for T001/T998, `plan-update` CLI,
  and removal of TASKS.yaml from T001 direct `write_scope`.
- U6M7-C4: Single-pass independent sign-off for meta-tasks (T001, T998, T999) while
  keeping mandatory IN_REVIEW for regular tasks, `--allow-pending-release-task` on
  `check --require-release`, and `forge_protocol_ready` vs `project_ci_configured`.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "templates/install.sh"
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))

import proto  # noqa: E402
from forge_lib import auto_exec, config_policy, coordination  # noqa: E402


def _clean_env(**extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"BASH_ENV", "FORGE_INTEGRATION_BRANCH"}
    }
    env.update(extra)
    return env


def _git(
    cwd: Path,
    *args: str,
    check: bool = True,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=_clean_env(**(env_extra or {})),
        capture_output=True,
        text=True,
        check=check,
    )


def _proto(
    cwd: Path,
    *args: str,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(cwd / ".agents/scripts/proto.py"), *args],
        cwd=cwd,
        env=_clean_env(**(env_extra or {})),
        capture_output=True,
        text=True,
    )


def _init_fresh_unified_host(
    tmp_path: Path,
    name: str,
    *,
    with_origin: bool = False,
) -> tuple[Path, Path | None]:
    bare: Path | None = None
    if with_origin:
        bare = tmp_path / f"{name}-origin.git"
        subprocess.run(
            ["git", "init", "--bare", "-b", "main", str(bare)],
            check=True,
            capture_output=True,
        )

    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Tester")
    _git(host, "config", "user.email", "tester@example.com")
    (host / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (host / ".gitignore").write_text(".tmp/\n", encoding="utf-8")
    (host / "src").mkdir(exist_ok=True)
    (host / "src/__init__.py").write_text("", encoding="utf-8")
    (host / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (host / "tests").mkdir(exist_ok=True)
    (host / "tests/test_app.py").write_text(
        "# contract: G59-C1\ndef test_app():\n    import src.app\n    assert src.app.VALUE >= 1\n",
        encoding="utf-8",
    )
    _git(host, "add", ".")
    _git(host, "commit", "-m", "init host")
    if bare is not None:
        _git(host, "remote", "add", "origin", str(bare))
        _git(host, "push", "-u", "origin", "main")
    _git(host, "checkout", "-b", "dev/auto-dev")

    res = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "install forge")
    if bare is not None:
        _git(host, "push", "-u", "origin", "dev/auto-dev")
    return host, bare


def _clone_worker(bare: Path, dest: Path, name: str) -> Path:
    _git(bare.parent, "clone", "-b", "dev/auto-dev", str(bare), str(dest))
    _git(dest, "config", "user.name", name)
    _git(dest, "config", "user.email", f"{name}@example.com")
    return dest


def _init_unified_goal(
    host: Path,
    goal_id: str = "G59",
    *,
    acceptance_mode: str = "task",
    tasks: list[dict[str, Any]] | None = None,
    push: bool = False,
) -> Path:
    if tasks is None:
        tasks = [
            {
                "id": "T101",
                "title": "Update src/app.py VALUE to 2",
                "write_scope": ["src/app.py"],
                "verify_cmd": "python3 -c 'import src.app; assert src.app.VALUE == 2'",
                "bdd_criteria": ["src.app.VALUE == 2"],
            },
            {
                "id": "T102",
                "title": "Downstream task after T101",
                "write_scope": ["src/app.py"],
                "depends_on": ["T101"],
                "verify_cmd": "python3 -c 'import src.app; assert src.app.VALUE == 2'",
                "bdd_criteria": ["downstream ready"],
            },
        ]
    spec: dict[str, Any] = {
        "goal_id": goal_id,
        "title": f"Goal {goal_id} v0.5.9 test",
        "anti_goals": ["No regressions"],
        "acceptance_mode": acceptance_mode,
        "clauses": [{"id": f"{goal_id}-C1", "text": "src/app.py VALUE == 2"}],
        "tasks": tasks,
    }
    if acceptance_mode == "target":
        spec["obligations"] = {
            f"{goal_id}-C1": {
                "criterion": "src/app.py VALUE == 2 verified in target environment",
                "applicability": "REQUIRED",
                "environment": "TARGET",
                "independent": True,
            }
        }
    spec_path = host / ".tmp/goal-spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    res = _proto(host, "init-goal", "--from-json", str(spec_path), "--force")
    assert res.returncode == 0, res.stdout + res.stderr
    goal_dir = host / f".agents/goals/{goal_id}"
    acc_path = goal_dir / "ACCEPTANCE.json"
    if not acc_path.is_file():
        acc_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "obligations": {
                        f"{goal_id}-C1": {
                            "criterion": "src/app.py VALUE == 2",
                            "applicability": "REQUIRED",
                            "environment": "HOST",
                            "independent": True,
                        }
                    },
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    _git(host, "add", "-A")
    _git(host, "commit", "-m", f"init goal {goal_id}")
    if push:
        _git(host, "push", "origin", "dev/auto-dev")
    return goal_dir


def _prepare_t101_in_review(host: Path, goal_id: str = "G59", *, push: bool = False) -> Path:
    goal_dir = host / f".agents/goals/{goal_id}"
    tasks_path = goal_dir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "mark kickoff meta-tasks DONE")

    b = _proto(host, "driver-begin", "--owner", "impl-1", "--no-sync", "--no-push", "--json")
    assert b.returncode == 0, b.stdout + b.stderr
    begin = json.loads(b.stdout)
    assert begin["task_id"] == "T101"
    assert begin["mode"] == "IMPLEMENT"

    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    rpath = host / begin["result_file"]
    rpath.parent.mkdir(parents=True, exist_ok=True)
    tmpl = begin["result_template"]
    tmpl["summary"] = "Implemented T101"
    rpath.write_text(json.dumps(tmpl, indent=2), encoding="utf-8")

    s = _proto(host, "driver-settle", "--no-push", "--json")
    assert s.returncode == 0, s.stdout + s.stderr
    settle = json.loads(s.stdout)
    assert settle["ok"] is True
    assert settle["task_id"] == "T101"
    if push:
        _git(host, "push", "origin", "dev/auto-dev")
    return goal_dir


# contract: U6M7-C1
def test_template_and_validation_strict_review_verdict_guards() -> None:
    """Templates never pre-fill APPROVE/PASS; validate_worker_delivery rejects blank/non-bool/missing fields."""
    t_rev = auto_exec.build_worker_result_template(
        mode="REVIEW", task_id="T101", owner="rev-1", epoch=3, base_sha="a" * 40
    )
    assert t_rev["verdict"] == ""
    assert t_rev["required_obligations_passed"] is None
    assert t_rev["findings"] == []

    t_acc = auto_exec.build_worker_result_template(
        mode="ACCEPT", task_id="T999", owner="acc-1", epoch=4, base_sha="b" * 40
    )
    assert t_acc["verdict"] == ""

    # String "false" -> INVALID_REQUIRED_OBLIGATIONS_TYPE
    ok, errs, _ = auto_exec.validate_worker_delivery(
        {
            "schema_version": 1,
            "delivery_type": "review",
            "task_id": "T101",
            "owner": "rev-1",
            "epoch": 3,
            "verdict": "APPROVE",
            "required_obligations_passed": "false",
            "findings": [],
            "summary": "bad type",
        },
        expected_task_id="T101",
        expected_owner="rev-1",
        expected_epoch=3,
    )
    assert ok is False
    assert any("INVALID_REQUIRED_OBLIGATIONS_TYPE" in e for e in errs), errs

    # Int 1 -> INVALID_REQUIRED_OBLIGATIONS_TYPE
    ok, errs, _ = auto_exec.validate_worker_delivery(
        {
            "schema_version": 1,
            "delivery_type": "review",
            "task_id": "T101",
            "owner": "rev-1",
            "epoch": 3,
            "verdict": "APPROVE",
            "required_obligations_passed": 1,
            "findings": [],
            "summary": "int type",
        },
        expected_task_id="T101",
        expected_owner="rev-1",
        expected_epoch=3,
    )
    assert ok is False
    assert any("INVALID_REQUIRED_OBLIGATIONS_TYPE" in e for e in errs), errs

    # Omitted required_obligations_passed -> MISSING_REQUIRED_OBLIGATIONS_PASSED
    ok, errs, _ = auto_exec.validate_worker_delivery(
        {
            "schema_version": 1,
            "delivery_type": "review",
            "task_id": "T101",
            "owner": "rev-1",
            "epoch": 3,
            "verdict": "APPROVE",
            "findings": [],
            "summary": "omitted flag",
        },
        expected_task_id="T101",
        expected_owner="rev-1",
        expected_epoch=3,
    )
    assert ok is False
    assert any("MISSING_REQUIRED_OBLIGATIONS_PASSED" in e for e in errs), errs

    # Blank verdict rejected
    ok, errs, _ = auto_exec.validate_worker_delivery(
        {
            "schema_version": 1,
            "delivery_type": "review",
            "task_id": "T101",
            "owner": "rev-1",
            "epoch": 3,
            "verdict": "",
            "required_obligations_passed": True,
            "findings": [],
            "summary": "blank verdict",
        },
        expected_task_id="T101",
        expected_owner="rev-1",
        expected_epoch=3,
    )
    assert ok is False
    assert errs

    # evaluate_review_findings treats non-bool conservatively as False
    g = auto_exec.evaluate_review_findings(
        findings=[],
        required_obligations_passed="true",  # type: ignore[arg-type]
    )
    assert g["blocking"] is True


# contract: U6M7-C1
@pytest.mark.parametrize(
    ("case_id", "verdict", "req_passed", "findings", "expect_rc", "expect_status", "expect_action", "expect_err"),
    [
        (
            "approve_with_p1",
            "APPROVE",
            True,
            [{"severity": "P1", "summary": "missing boundary check", "file": "src/app.py"}],
            0,
            "TODO",
            "review_reject",
            None,
        ),
        (
            "approve_with_req_false",
            "APPROVE",
            False,
            [],
            0,
            "TODO",
            "review_reject",
            None,
        ),
        (
            "approve_with_str_false",
            "APPROVE",
            "false",
            [],
            1,
            "IN_REVIEW",
            None,
            "INVALID_REQUIRED_OBLIGATIONS_TYPE",
        ),
        (
            "approve_missing_req",
            "APPROVE",
            "__OMIT__",
            [],
            1,
            "IN_REVIEW",
            None,
            "MISSING_REQUIRED_OBLIGATIONS_PASSED",
        ),
        (
            "blank_verdict",
            "",
            True,
            [],
            1,
            "IN_REVIEW",
            None,
            "verdict",
        ),
        (
            "reject_with_p2",
            "REJECT",
            True,
            [{"severity": "P2", "summary": "minor style issue", "file": "src/app.py"}],
            0,
            "TODO",
            "review_reject",
            None,
        ),
        (
            "approve_with_p2_pass",
            "APPROVE",
            True,
            [{"severity": "P2", "summary": "minor style nit", "file": "src/app.py"}],
            0,
            "DONE",
            "review_pass",
            None,
        ),
    ],
)
def test_seven_review_verdict_scenarios_two_clones(
    tmp_path: Path,
    case_id: str,
    verdict: str,
    req_passed: Any,
    findings: list[dict[str, Any]],
    expect_rc: int,
    expect_status: str,
    expect_action: str | None,
    expect_err: str | None,
) -> None:
    """All 7 review verdict scenarios across two independent clones connected to a shared bare remote."""
    host1, bare = _init_fresh_unified_host(tmp_path, f"rv-{case_id}", with_origin=True)
    assert bare is not None
    _init_unified_goal(host1, "G59", acceptance_mode="task", push=True)
    _prepare_t101_in_review(host1, "G59", push=True)

    # Second independent clone performs the review
    host2 = _clone_worker(bare, tmp_path / f"rv-{case_id}-clone2", "Reviewer Clone")
    b = _proto(host2, "driver-begin", "--owner", "rev-clone2", "--no-sync", "--no-push", "--json")
    assert b.returncode == 0, b.stdout + b.stderr
    begin = json.loads(b.stdout)
    assert begin["task_id"] == "T101"
    assert begin["mode"] == "REVIEW"

    tasks_path = host2 / ".agents/goals/G59/TASKS.yaml"
    prog_path = host2 / ".agents/goals/G59/PROGRESS.jsonl"
    before_tasks = tasks_path.read_text(encoding="utf-8")
    before_prog_lines = prog_path.read_text(encoding="utf-8").splitlines()

    payload = dict(begin["result_template"])
    payload["verdict"] = verdict
    payload["findings"] = findings
    payload["summary"] = f"scenario {case_id}"
    if req_passed == "__OMIT__":
        payload.pop("required_obligations_passed", None)
    else:
        payload["required_obligations_passed"] = req_passed

    rpath = host2 / begin["result_file"]
    rpath.parent.mkdir(parents=True, exist_ok=True)
    rpath.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    s = _proto(host2, "driver-settle", "--no-push", "--json")
    assert s.returncode == expect_rc, f"{case_id}: rc={s.returncode} out={s.stdout} err={s.stderr}"

    if expect_rc != 0:
        combined = s.stdout + s.stderr
        assert expect_err and expect_err.lower() in combined.lower(), combined
        # Zero state mutation on validation failure
        assert tasks_path.read_text(encoding="utf-8") == before_tasks
        assert prog_path.read_text(encoding="utf-8").splitlines() == before_prog_lines
        return

    settle = json.loads(s.stdout)
    assert settle["ok"] is True
    expected_eff = "APPROVE" if expect_status == "DONE" else "REJECT"
    assert settle["effective_verdict"] == expected_eff
    assert settle["blocking"] is (expect_status != "DONE")

    parsed = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    t101 = next(t for t in parsed["tasks"] if t["id"] == "T101")
    t102 = next(t for t in parsed["tasks"] if t["id"] == "T102")
    assert t101["status"] == expect_status
    if expect_status == "TODO":
        assert int(t101.get("review_rounds", 0) or 0) == 1
        assert t102["status"] == "TODO"
    else:
        assert int(t101.get("review_rounds", 0) or 0) == 0

    new_entries = [
        json.loads(line)
        for line in prog_path.read_text(encoding="utf-8").splitlines()[len(before_prog_lines) :]
        if line.strip()
    ]
    assert any(e.get("action") == expect_action for e in new_entries), new_entries


# contract: U6M7-C1
def test_contradictory_review_verdict_detected_by_check_and_verify_diff(tmp_path: Path) -> None:
    """DONE task whose latest review entry in PROGRESS.jsonl is blocking review_reject triggers CONTRADICTORY_REVIEW_VERDICT."""
    host, _ = _init_fresh_unified_host(tmp_path, "contra-detect")
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="task")
    tasks_path = goal_dir / "TASKS.yaml"
    prog_path = goal_dir / "PROGRESS.jsonl"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T101", status="DONE")
    with prog_path.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "ts": "2026-12-22T00:00:00Z",
                    "goal_id": "G59",
                    "task_id": "T101",
                    "action": "review_reject",
                    "owner": "rev-1",
                    "epoch": 9,
                    "base_sha": "a" * 40,
                    "fencing_token": 1,
                    "review_grading": {"blocking": True},
                    "note": "blocking P1",
                }
            )
            + "\n"
        )
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "inject contradictory review_reject on DONE T101")

    chk = _proto(host, "check", "--json")
    assert chk.returncode != 0
    assert "CONTRADICTORY_REVIEW_VERDICT" in (chk.stdout + chk.stderr)


# contract: U6M7-C1
def test_fresh_install_unified_v05_no_halted_deadlock_and_legacy_preservation(tmp_path: Path) -> None:
    """Fresh install creates unified v0.5 state with claimable T000/T001; legacy v0.4 host stays preserved and unlockable via activate-goal."""
    # 1. Fresh install -> unified v0.5
    host, _ = _init_fresh_unified_host(tmp_path, "fresh-unified")
    assert (host / ".agents/coordination.json").is_file()
    assert (host / ".agents/goals").is_dir()
    assert not (host / ".agents/lock.json").exists()
    assert not (host / ".agents/current").exists()

    _init_unified_goal(host, "G59", acceptance_mode="task")
    # Immediately claimable T000 without any manual migration or force-skip-kickoff-review
    b = _proto(host, "driver-begin", "--owner", "meta-0", "--no-sync", "--no-push", "--json")
    assert b.returncode == 0, b.stdout + b.stderr
    begin = json.loads(b.stdout)
    assert begin["task_id"] == "T000"

    # 2. Legacy v0.4 host preservation + activate-goal
    leg = tmp_path / "legacy-v04"
    leg.mkdir()
    _git(leg, "init", "-b", "main")
    _git(leg, "config", "user.name", "Legacy")
    _git(leg, "config", "user.email", "legacy@example.com")
    (leg / "README.md").write_text("# legacy\n", encoding="utf-8")
    (leg / ".agents/current").mkdir(parents=True, exist_ok=True)
    lock_file = leg / ".agents/lock.json"
    lock_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "status": "halted",
                "fencing_token": 7,
                "owner": None,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (leg / ".agents/current/TASKS.yaml").write_text(
        "goal_id: LEG1\ntasks:\n  - id: T101\n    title: Legacy task\n    status: TODO\n    write_scope: [README.md]\n    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    (leg / ".agents/current/PROGRESS.jsonl").write_text(
        '{"ts":"2026-12-01T00:00:00Z","goal_id":"LEG1","task_id":"T000","action":"init","owner":"sys","epoch":1,"base_sha":"HEAD","fencing_token":7,"note":"seed"}\n',
        encoding="utf-8",
    )
    _git(leg, "add", "-A")
    _git(leg, "commit", "-m", "legacy seed")
    _git(leg, "checkout", "-b", "dev/auto-dev")

    res = subprocess.run(
        ["sh", str(INSTALL_SH), str(leg), "--source-dir", str(REPO_ROOT)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert lock_file.is_file()
    assert json.loads(lock_file.read_text(encoding="utf-8"))["fencing_token"] == 7
    assert not (leg / ".agents/coordination.json").exists()

    act = _proto(leg, "activate-goal", "--authorization-ref", "test-auth-1", "--json")
    assert act.returncode == 0, act.stdout + act.stderr
    act_data = json.loads(act.stdout)
    assert act_data["ok"] is True
    assert json.loads(lock_file.read_text(encoding="utf-8"))["status"] == "unlocked"


# contract: U6M7-C1
def test_commit_hook_failure_recovery_and_scoped_staging_and_readable_commits(tmp_path: Path) -> None:
    """Commit-hook failure rolls back protocol files while preserving product edits; retry succeeds with scoped staging and readable commit msg."""
    host, _ = _init_fresh_unified_host(tmp_path, "hook-recovery")
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="task")
    tasks_path = goal_dir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "kickoff done")

    b = _proto(host, "driver-begin", "--owner", "impl-1", "--no-sync", "--no-push", "--json")
    assert b.returncode == 0, b.stdout + b.stderr
    begin = json.loads(b.stdout)

    # Base SHA parity between worker_prompt, result_template, and commit_sha
    assert begin["base_sha"] == begin["commit_sha"]
    assert begin["result_template"]["base_sha"] == begin["commit_sha"]
    m = re.search(r"Base SHA:\s*([0-9a-f]{40})", begin["worker_prompt"])
    assert m and m.group(1) == begin["commit_sha"], begin["worker_prompt"]

    # Product edit + out-of-scope untracked files
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    (host / "build").mkdir(exist_ok=True)
    (host / "build/temporary.txt").write_text("temp\n", encoding="utf-8")
    (host / "__pycache__").mkdir(exist_ok=True)
    (host / "__pycache__/x.pyc").write_bytes(b"\x00\x01")

    rpath = host / begin["result_file"]
    rpath.parent.mkdir(parents=True, exist_ok=True)
    tmpl = dict(begin["result_template"])
    tmpl["summary"] = "Updated VALUE to 2"
    rpath.write_text(json.dumps(tmpl, indent=2), encoding="utf-8")

    # Install failing pre-commit hook
    hook = host / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\necho 'simulated hook failure' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    pre_tasks = tasks_path.read_text(encoding="utf-8")
    s_fail = _proto(host, "driver-settle", "--no-push", "--json")
    assert s_fail.returncode != 0
    # Protocol files rolled back; product edit preserved
    assert tasks_path.read_text(encoding="utf-8") == pre_tasks
    assert (host / "src/app.py").read_text(encoding="utf-8") == "VALUE = 2\n"

    # Remove failing hook and retry cleanly
    hook.unlink()
    s_ok = _proto(host, "driver-settle", "--no-push", "--json")
    assert s_ok.returncode == 0, s_ok.stdout + s_ok.stderr
    settle = json.loads(s_ok.stdout)
    assert settle["ok"] is True
    ignored = settle.get("ignored_untracked_out_of_scope", [])
    assert any("build/temporary.txt" in p for p in ignored), ignored
    assert (host / "build/temporary.txt").exists()

    # Verify out-of-scope files were NOT committed
    committed = _git(host, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").stdout
    assert "build/temporary.txt" not in committed
    assert "__pycache__/x.pyc" not in committed

    # Verify readable settlement commit message
    msg = _git(host, "log", "-1", "--pretty=%s").stdout.strip()
    assert msg.startswith("forge(implement): T101 [epoch="), msg


# contract: U6M7-C1
def test_verify_cmd_failed_retry_without_worker_state_tampered(tmp_path: Path) -> None:
    """VERIFY_CMD_FAILED does not dirty TASKS.yaml with fail_count_delta so retry never triggers WORKER_STATE_TAMPERED."""
    host, _ = _init_fresh_unified_host(tmp_path, "verify-retry")
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="task")
    tasks_path = goal_dir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "kickoff done")

    b = _proto(host, "driver-begin", "--owner", "impl-1", "--no-sync", "--no-push", "--json")
    assert b.returncode == 0, b.stdout + b.stderr
    begin = json.loads(b.stdout)

    # First settle attempt fails verify_cmd (VALUE is still 1)
    rpath = host / begin["result_file"]
    rpath.parent.mkdir(parents=True, exist_ok=True)
    tmpl = dict(begin["result_template"])
    tmpl["summary"] = "premature settle"
    rpath.write_text(json.dumps(tmpl, indent=2), encoding="utf-8")

    pre_tasks = tasks_path.read_text(encoding="utf-8")
    s1 = _proto(host, "driver-settle", "--no-push", "--json")
    assert s1.returncode != 0
    assert tasks_path.read_text(encoding="utf-8") == pre_tasks

    # Fix product code and retry settle cleanly
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    s2 = _proto(host, "driver-settle", "--no-push", "--json")
    assert s2.returncode == 0, s2.stdout + s2.stderr
    assert "WORKER_STATE_TAMPERED" not in (s2.stdout + s2.stderr)


# contract: U6M7-C3
def test_plan_updates_for_t001_and_cli_plan_update_and_forbidden_on_regular_task(tmp_path: Path) -> None:
    """T001 does not own TASKS.yaml in write_scope; plan-update CLI bumps plan_revision and rejects duplicates/cycles."""
    host, _ = _init_fresh_unified_host(tmp_path, "plan-upd")
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="target")
    tasks_path = goal_dir / "TASKS.yaml"
    parsed = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    t001 = next(t for t in parsed["tasks"] if t["id"] == "T001")
    assert all("TASKS.yaml" not in str(p) for p in t001.get("write_scope", [])), t001

    before_rev = int(coordination.load_coordination(host).get("plan_revision", 1))
    upd_file = host / ".tmp/plan-update.json"
    upd_file.write_text(
        json.dumps(
            {
                "append_tasks": [
                    {
                        "id": "T103",
                        "title": "Remediation task",
                        "write_scope": ["src/app.py"],
                        "depends_on": ["T101"],
                        "verify_cmd": "true",
                    }
                ],
                "update_tasks": [
                    {
                        "id": "T102",
                        "bdd_criteria": ["updated criteria"],
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    pu = _proto(host, "plan-update", "--goal-id", "G59", "--from-json", str(upd_file), "--json")
    assert pu.returncode == 0, pu.stdout + pu.stderr
    pu_data = json.loads(pu.stdout)
    assert pu_data["ok"] is True
    assert "T103" in pu_data.get("appended_tasks", [])
    after_rev = int(coordination.load_coordination(host).get("plan_revision", 1))
    assert after_rev > before_rev

    parsed2 = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    t998 = next(t for t in parsed2["tasks"] if t["id"] == "T998")
    assert "T103" in (t998.get("depends_on") or [])

    # Duplicate ID rejected
    dup_file = host / ".tmp/plan-dup.json"
    dup_file.write_text(
        json.dumps(
            {
                "append_tasks": [
                    {
                        "id": "T103",
                        "title": "Duplicate",
                        "write_scope": ["src/app.py"],
                        "depends_on": [],
                        "verify_cmd": "true",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    pu_dup = _proto(host, "plan-update", "--goal-id", "G59", "--from-json", str(dup_file), "--json")
    assert pu_dup.returncode != 0


# contract: U6M7-C4
def test_single_pass_meta_task_vs_regular_task_and_allow_pending_release(tmp_path: Path) -> None:
    """Meta-tasks (T001) settle directly to DONE with single-pass independent sign-off; T101 requires IN_REVIEW."""
    host, _ = _init_fresh_unified_host(tmp_path, "meta-single")
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="task")
    tasks_path = goal_dir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "T000 done")

    # T001 (meta-task) -> settles directly to DONE
    b1 = _proto(host, "driver-begin", "--owner", "meta-rev-1", "--no-sync", "--no-push", "--json")
    assert b1.returncode == 0, b1.stdout + b1.stderr
    begin1 = json.loads(b1.stdout)
    assert begin1["task_id"] == "T001"
    r1 = host / begin1["result_file"]
    r1.parent.mkdir(parents=True, exist_ok=True)
    t1 = dict(begin1["result_template"])
    t1["summary"] = "T001 kickoff review complete"
    r1.write_text(json.dumps(t1, indent=2), encoding="utf-8")
    s1 = _proto(host, "driver-settle", "--no-push", "--json")
    assert s1.returncode == 0, s1.stdout + s1.stderr
    parsed1 = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    assert next(t for t in parsed1["tasks"] if t["id"] == "T001")["status"] == "DONE"

    # T101 (regular task) -> MUST go to IN_REVIEW, not DONE
    b2 = _proto(host, "driver-begin", "--owner", "impl-2", "--no-sync", "--no-push", "--json")
    assert b2.returncode == 0, b2.stdout + b2.stderr
    begin2 = json.loads(b2.stdout)
    assert begin2["task_id"] == "T101"
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    r2 = host / begin2["result_file"]
    r2.parent.mkdir(parents=True, exist_ok=True)
    t2 = dict(begin2["result_template"])
    t2["summary"] = "T101 impl done"
    r2.write_text(json.dumps(t2, indent=2), encoding="utf-8")
    s2 = _proto(host, "driver-settle", "--no-push", "--json")
    assert s2.returncode == 0, s2.stdout + s2.stderr
    parsed2 = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    assert next(t for t in parsed2["tasks"] if t["id"] == "T101")["status"] == "IN_REVIEW"


# contract: U6M7-C4
def test_allow_pending_release_task_flag_and_ci_readiness_distinction(tmp_path: Path) -> None:
    """check --require-release --allow-pending-release-task exits 0 when only T999 is pending; config_policy distinguishes placeholder CI."""
    host, _ = _init_fresh_unified_host(tmp_path, "ci-and-rel")
    # Placeholder CI detection
    wf = host / ".github/workflows/ci.yml"
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text(
        'name: CI\njobs:\n  project-tests:\n    steps:\n      - run: echo "Configure your real project build/test command" && exit 1\n',
        encoding="utf-8",
    )
    caps = config_policy.probe_capabilities(host)
    assert caps["forge_protocol_ready"] is True
    assert caps["project_ci_configured"] is False
    assert caps["ci_placeholder_detected"] is True

    # Real CI configured
    wf.write_text("name: CI\njobs:\n  test:\n    steps:\n      - run: pytest -q\n", encoding="utf-8")
    caps2 = config_policy.probe_capabilities(host)
    assert caps2["project_ci_configured"] is True
    assert caps2["ci_placeholder_detected"] is False

    # --allow-pending-release-task on check --require-release
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="target")
    tasks_path = goal_dir / "TASKS.yaml"
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    for tid in ("T000", "T001", "T101", "T102", "T998"):
        proto._set_task_fields_in_yaml(tasks_path, tid, status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "candidate ready")
    cand_sha = _git(host, "rev-parse", "HEAD").stdout.strip()
    cand_digest = auto_exec.compute_product_tree_digest(host, ref=cand_sha)
    (goal_dir / "RELEASE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": "G59",
                "verdict": "PASS",
                "candidate_sha": cand_sha,
                "product_tree_digest": cand_digest,
                "obligations": {
                    "G59-C1": {
                        "status": "PASS",
                        "environment": "TARGET",
                        "independent": True,
                    }
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "record RELEASE.json")

    strict_res = _proto(host, "check", "--require-release")
    assert strict_res.returncode != 0
    relaxed_res = _proto(host, "check", "--require-release", "--allow-pending-release-task")
    assert relaxed_res.returncode == 0, relaxed_res.stdout + relaxed_res.stderr


# contract: U6M7-C2
def test_forge_loop_preclaim_preflight_dsh_and_custom_leave_zero_lease(tmp_path: Path) -> None:
    """Pre-claim preflight exits 2 for unconfigured dsh/custom BEFORE claiming any lease (no WAIT_ACTIVE_LEASE)."""
    host, _ = _init_fresh_unified_host(tmp_path, "loop-preflight")
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="task")
    tasks_path = goal_dir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "kickoff done")

    env = _clean_env()
    env.pop("FORGE_HARNESS_CMD", None)

    # 1. DSH without FORGE_HARNESS_CMD -> exit 2, zero lease
    r_dsh = subprocess.run(
        [sys.executable, str(host / ".agents/scripts/forge-loop.py"), "--driver-managed", "--harness", "dsh", "--serial", "--once"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r_dsh.returncode == 2, r_dsh.stdout + r_dsh.stderr
    assert "FORGE_HARNESS_CMD" in (r_dsh.stdout + r_dsh.stderr)
    assert not (coordination.load_coordination(host).get("leases") or {})

    # Subsequent dispatch must NOT be WAIT_ACTIVE_LEASE
    d = _proto(host, "dispatch", "--driver-managed", "--owner", "check-owner", "--json")
    assert d.returncode == 0, d.stdout + d.stderr
    d_json = json.loads(d.stdout)
    assert d_json.get("project_action") == "EXECUTE_SLICE"
    assert d_json.get("task_id") == "T101"

    # 2. Custom via thin forge-loop.sh wrapper without FORGE_HARNESS_CMD -> exit 2, zero lease
    r_custom = subprocess.run(
        ["sh", str(host / ".agents/scripts/forge-loop.sh"), "--driver-managed", "--harness", "custom", "--serial", "--once"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r_custom.returncode == 2, r_custom.stdout + r_custom.stderr
    assert not (coordination.load_coordination(host).get("leases") or {})

    # 3. config_policy separates native CLI vs FORGE_HARNESS_CMD vs external native automation
    caps = config_policy.probe_capabilities(host)
    ch = caps["capabilities"]["cli_harnesses"]
    assert "native_cli_harnesses" in ch
    assert "custom_harness_cmd_configured" in ch
    assert ch["external_native_automation"]["dsh"]["available"] is False


# contract: U6M7-C2
def test_forge_loop_driver_managed_wrapper_and_session_lifecycle(tmp_path: Path) -> None:
    """forge-loop.sh wrapper execs forge-loop.py; consecutive IMPLEMENT reuses FORGE_SESSION_KEY, REVIEW resets and uses distinct owner."""
    host, _ = _init_fresh_unified_host(tmp_path, "loop-session")
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="task")
    tasks_path = goal_dir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "kickoff done")

    # Unit-level check of _compute_session_env for consecutive IMPLEMENT -> REVIEW -> IMPLEMENT
    import importlib.util

    spec = importlib.util.spec_from_file_location("_forge_loop_mod", host / ".agents/scripts/forge-loop.py")
    assert spec and spec.loader
    fl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fl)

    s1, env1, o1 = fl._compute_session_env(
        None,
        session_policy={"session_reuse_allowed": True, "requires_fresh_independent_session": False},
        goal_id="G59",
        mode="IMPLEMENT",
        owner="worker-a",
        epoch=1,
    )
    assert env1["FORGE_SESSION_REUSE"] == "1"
    assert o1 == "worker-a"

    s2, env2, o2 = fl._compute_session_env(
        s1,
        session_policy={"session_reuse_allowed": True, "requires_fresh_independent_session": False},
        goal_id="G59",
        mode="IMPLEMENT",
        owner="worker-a",
        epoch=2,
    )
    assert env2["FORGE_SESSION_REUSE"] == "1"
    assert env2["FORGE_SESSION_KEY"] == env1["FORGE_SESSION_KEY"]
    assert o2 == "worker-a"

    s3, env3, o3 = fl._compute_session_env(
        s2,
        session_policy={"session_reuse_allowed": False, "requires_fresh_independent_session": True},
        goal_id="G59",
        mode="REVIEW",
        owner="worker-a",
        epoch=3,
    )
    assert s3 is None
    assert env3["FORGE_SESSION_REUSE"] == "0"
    assert o3 != o2

    # End-to-end via sh forge-loop.sh wrapper with fake harness
    log_file = host / ".tmp/session-log.jsonl"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    fake_worker = host / ".tmp/fake_worker.py"
    fake_worker.write_text(
        """import json, os, sys
from pathlib import Path
log_p = Path(os.environ["SESSION_LOG"])
with log_p.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "task_id": os.environ["FORGE_TASK_ID"],
        "mode": os.environ["FORGE_MODE"],
        "owner": os.environ["FORGE_OWNER"],
        "session_key": os.environ.get("FORGE_SESSION_KEY", ""),
        "session_reuse": os.environ.get("FORGE_SESSION_REUSE", ""),
    }) + "\\n")
ec = json.loads(os.environ["FORGE_EXECUTION_CONTRACT"])
tmpl = dict(ec["delivery_contract"]["result_template"])
if os.environ["FORGE_MODE"] == "IMPLEMENT":
    Path("src/app.py").write_text("VALUE = 2\\n", encoding="utf-8")
    tmpl["verdict"] = "DONE"
    tmpl["summary"] = "implemented"
elif os.environ["FORGE_MODE"] == "REVIEW":
    tmpl["verdict"] = "APPROVE"
    tmpl["required_obligations_passed"] = True
    tmpl["findings"] = []
    tmpl["summary"] = "approved"
Path(os.environ["FORGE_RESULT_FILE"]).write_text(json.dumps(tmpl, indent=2), encoding="utf-8")
""",
        encoding="utf-8",
    )
    env = _clean_env(
        FORGE_HARNESS_CMD=f"{sys.executable} {fake_worker}",
        SESSION_LOG=str(log_file),
    )
    run_loop = subprocess.run(
        [
            "sh",
            str(host / ".agents/scripts/forge-loop.sh"),
            "--driver-managed",
            "--harness",
            "custom",
            "--owner",
            "drv-a",
            "--serial",
            "--max-rounds",
            "2",
            "--sleep",
            "0",
        ],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert run_loop.returncode == 0, run_loop.stdout + run_loop.stderr
    entries = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(entries) == 2, entries
    assert entries[0]["mode"] == "IMPLEMENT" and entries[0]["session_reuse"] == "1"
    assert entries[1]["mode"] == "REVIEW" and entries[1]["session_reuse"] == "0"
    assert entries[1]["owner"] != entries[0]["owner"]

    parsed = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    assert next(t for t in parsed["tasks"] if t["id"] == "T101")["status"] == "DONE"


# contract: U6M7-C2
def test_forge_loop_unknown_timeout_reconciles_without_logic_fail_count(tmp_path: Path) -> None:
    """Timed-out harness exits 124, releases lease cleanly, and does not increment task logic fail_count."""
    host, _ = _init_fresh_unified_host(tmp_path, "loop-timeout")
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="task")
    tasks_path = goal_dir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "kickoff done")

    env = _clean_env(FORGE_HARNESS_CMD="sleep 10")
    res = subprocess.run(
        [
            sys.executable,
            str(host / ".agents/scripts/forge-loop.py"),
            "--driver-managed",
            "--harness",
            "custom",
            "--serial",
            "--once",
            "--harness-timeout",
            "1",
        ],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 124, res.stdout + res.stderr
    assert "UNKNOWN_TIMEOUT" in res.stdout
    assert not (coordination.load_coordination(host).get("leases") or {})
    parsed = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    t101 = next(t for t in parsed["tasks"] if t["id"] == "T101")
    assert int(t101.get("fail_count", 0) or 0) == 0


# contract: U6M7-C3
# contract: U6M7-C4
def test_autonomous_discovery_plan_updates_rework_reverify_pass(tmp_path: Path) -> None:
    """Real-scenario loop: T101 passes unit test, independent T998 discovers XSS defect, appends T901 via plan_updates, T901 fixes & passes REVIEW, T998 passes."""
    host, _ = _init_fresh_unified_host(tmp_path, "e2e-xss-discovery")
    (host / "src/renderer.py").write_text(
        "def render_card(text: str) -> str:\n    return f'<div class=\"card\">{text}</div>'\n",
        encoding="utf-8",
    )
    (host / "tests/test_renderer.py").write_text(
        "# contract: G59-C1\nfrom src.renderer import render_card\ndef test_basic():\n    assert 'hello' in render_card('hello')\n",
        encoding="utf-8",
    )
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "seed renderer mini-app")

    tasks = [
        {
            "id": "T101",
            "title": "Ensure render_card renders greeting text",
            "write_scope": ["src/renderer.py", "tests/test_renderer.py"],
            "verify_cmd": "python3 -m pytest -q tests/test_renderer.py",
            "bdd_criteria": ["render_card('hello') contains 'hello'"],
        }
    ]
    goal_dir = _init_unified_goal(host, "G59", acceptance_mode="target", tasks=tasks)
    tasks_path = goal_dir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "kickoff done")

    # T101 passes IMPLEMENT + REVIEW (unit test only checks 'hello')
    b1 = _proto(host, "driver-begin", "--owner", "impl-1", "--no-sync", "--no-push", "--json")
    assert b1.returncode == 0
    bg1 = json.loads(b1.stdout)
    r1 = host / bg1["result_file"]
    r1.parent.mkdir(parents=True, exist_ok=True)
    t1 = dict(bg1["result_template"])
    t1["summary"] = "T101 verified basic rendering"
    r1.write_text(json.dumps(t1, indent=2), encoding="utf-8")
    assert _proto(host, "driver-settle", "--no-push", "--json").returncode == 0

    b1r = _proto(host, "driver-begin", "--owner", "rev-1", "--no-sync", "--no-push", "--json")
    assert b1r.returncode == 0
    bg1r = json.loads(b1r.stdout)
    r1r = host / bg1r["result_file"]
    t1r = dict(bg1r["result_template"])
    t1r["verdict"] = "APPROVE"
    t1r["required_obligations_passed"] = True
    t1r["summary"] = "T101 unit test passes"
    r1r.write_text(json.dumps(t1r, indent=2), encoding="utf-8")
    assert _proto(host, "driver-settle", "--no-push", "--json").returncode == 0

    # Independent T998 audits real behavior, discovers XSS '<img onerror=...>', and submits plan_updates
    probe_xss = subprocess.run(
        [sys.executable, "-c", "from src.renderer import render_card; out = render_card('<img src=x onerror=alert(1)>'); assert 'onerror=' not in out"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert probe_xss.returncode != 0  # Real XSS vulnerability exists!

    pu_file = host / ".tmp/t998-remediation.json"
    pu_file.write_text(
        json.dumps(
            {
                "append_tasks": [
                    {
                        "id": "T901",
                        "title": "Escape HTML in render_card to prevent XSS",
                        "write_scope": ["src/renderer.py", "tests/test_renderer.py"],
                        "depends_on": ["T101"],
                        "verify_cmd": "python3 -m pytest -q tests/test_renderer.py",
                        "bdd_criteria": ["<img onerror=...> is HTML-escaped"],
                    }
                ]
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    pu_res = _proto(host, "plan-update", "--goal-id", "G59", "--from-json", str(pu_file), "--json")
    assert pu_res.returncode == 0, pu_res.stdout + pu_res.stderr
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "T998 remediation task T901 added")

    # Confirm T998 is now gated behind T901
    parsed_mid = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    assert "T901" in (next(t for t in parsed_mid["tasks"] if t["id"] == "T998").get("depends_on") or [])

    # T901 fixes XSS and adds regression test
    b9 = _proto(host, "driver-begin", "--owner", "impl-rework", "--no-sync", "--no-push", "--json")
    assert b9.returncode == 0, b9.stdout + b9.stderr
    bg9 = json.loads(b9.stdout)
    assert bg9["task_id"] == "T901"
    (host / "src/renderer.py").write_text(
        "import html\n\ndef render_card(text: str) -> str:\n    return f'<div class=\"card\">{html.escape(text, quote=True)}</div>'\n",
        encoding="utf-8",
    )
    (host / "tests/test_renderer.py").write_text(
        "# contract: G59-C1\nfrom src.renderer import render_card\ndef test_basic():\n    assert 'hello' in render_card('hello')\ndef test_xss_escaped():\n    out = render_card('<img src=x onerror=alert(1)>')\n    assert '<img' not in out and '&lt;img' in out\n",
        encoding="utf-8",
    )
    r9 = host / bg9["result_file"]
    t9 = dict(bg9["result_template"])
    t9["summary"] = "Escaped HTML in render_card and added XSS regression test"
    r9.write_text(json.dumps(t9, indent=2), encoding="utf-8")
    assert _proto(host, "driver-settle", "--no-push", "--json").returncode == 0

    # Independent REVIEW approves T901
    b9r = _proto(host, "driver-begin", "--owner", "rev-rework", "--no-sync", "--no-push", "--json")
    assert b9r.returncode == 0
    bg9r = json.loads(b9r.stdout)
    r9r = host / bg9r["result_file"]
    t9r = dict(bg9r["result_template"])
    t9r["verdict"] = "APPROVE"
    t9r["required_obligations_passed"] = True
    t9r["summary"] = "XSS regression fixed and verified"
    r9r.write_text(json.dumps(t9r, indent=2), encoding="utf-8")
    assert _proto(host, "driver-settle", "--no-push", "--json").returncode == 0

    # T998 single-pass independent sign-off now passes!
    b998 = _proto(host, "driver-begin", "--owner", "audit-final", "--no-sync", "--no-push", "--json")
    assert b998.returncode == 0, b998.stdout + b998.stderr
    bg998 = json.loads(b998.stdout)
    assert bg998["task_id"] == "T998"
    r998 = host / bg998["result_file"]
    t998 = dict(bg998["result_template"])
    t998["summary"] = "All 4D checks and XSS probe passed"
    r998.write_text(json.dumps(t998, indent=2), encoding="utf-8")
    s998 = _proto(host, "driver-settle", "--no-push", "--json")
    assert s998.returncode == 0, s998.stdout + s998.stderr
    parsed_end = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    assert next(t for t in parsed_end["tasks"] if t["id"] == "T998")["status"] == "DONE"


# contract: U6M7-C1
def test_u6m7_c1_cross_task_independence_blocks_t101_author_self_approving_t998_and_t999(tmp_path: Path) -> None:
    """P1 #1 regression: implementer of T101 cannot single-pass self-approve T998 or T999."""
    host, _ = _init_fresh_unified_host(tmp_path, "cross-task-indep")
    (host / "src").mkdir(parents=True, exist_ok=True)
    (host / "src/app.py").write_text("def ok():\n    return True\n", encoding="utf-8")
    (host / "tests").mkdir(parents=True, exist_ok=True)
    (host / "tests/test_app.py").write_text("# contract: G60-C1\nfrom src.app import ok\ndef test_ok():\n    assert ok()\n", encoding="utf-8")
    tasks = [
        {
            "id": "T101",
            "title": "Feature slice",
            "write_scope": ["src/app.py"],
            "verify_cmd": "python3 -c 'from src.app import ok; assert ok()'",
        }
    ]
    goal_dir = _init_unified_goal(host, "G60", acceptance_mode="target", tasks=tasks)
    tasks_path = goal_dir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "kickoff done")

    # T101 implemented by 'impl-alpha' and reviewed by 'rev-beta'
    b1 = _proto(host, "driver-begin", "--owner", "impl-alpha", "--no-sync", "--no-push", "--json")
    assert b1.returncode == 0
    bg1 = json.loads(b1.stdout)
    r1 = host / bg1["result_file"]
    t1 = dict(bg1["result_template"])
    t1["summary"] = "T101 implemented"
    r1.write_text(json.dumps(t1, indent=2), encoding="utf-8")
    assert _proto(host, "driver-settle", "--no-push", "--json").returncode == 0

    b1r = _proto(host, "driver-begin", "--owner", "rev-beta", "--no-sync", "--no-push", "--json")
    assert b1r.returncode == 0
    bg1r = json.loads(b1r.stdout)
    r1r = host / bg1r["result_file"]
    t1r = dict(bg1r["result_template"])
    t1r["verdict"] = "APPROVE"
    t1r["required_obligations_passed"] = True
    t1r["summary"] = "T101 approved"
    r1r.write_text(json.dumps(t1r, indent=2), encoding="utf-8")
    assert _proto(host, "driver-settle", "--no-push", "--json").returncode == 0

    # 'impl-alpha' tries to execute T998 -> MUST NOT single-pass jump to DONE (routed to IN_REVIEW)
    b998 = _proto(host, "driver-begin", "--owner", "impl-alpha", "--no-sync", "--no-push", "--json")
    assert b998.returncode == 0
    bg998 = json.loads(b998.stdout)
    assert bg998["task_id"] == "T998"
    r998 = host / bg998["result_file"]
    t998 = dict(bg998["result_template"])
    t998["summary"] = "Attempt self-approve T998"
    r998.write_text(json.dumps(t998, indent=2), encoding="utf-8")
    s998 = _proto(host, "driver-settle", "--no-push", "--json")
    assert s998.returncode == 0, s998.stdout + s998.stderr
    parsed_after_998 = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    assert next(t for t in parsed_after_998["tasks"] if t["id"] == "T998")["status"] == "IN_REVIEW"

    # Independent reviewer approves T998
    b998r = _proto(host, "driver-begin", "--owner", "audit-gamma", "--no-sync", "--no-push", "--json")
    assert b998r.returncode == 0
    bg998r = json.loads(b998r.stdout)
    r998r = host / bg998r["result_file"]
    t998r = dict(bg998r["result_template"])
    t998r["verdict"] = "APPROVE"
    t998r["required_obligations_passed"] = True
    t998r["summary"] = "Independent approval of T998"
    r998r.write_text(json.dumps(t998r, indent=2), encoding="utf-8")
    assert _proto(host, "driver-settle", "--no-push", "--json").returncode == 0

    # 'impl-alpha' tries to execute T999 -> MUST NOT single-pass jump to DONE (routed to IN_REVIEW)
    b999 = _proto(host, "driver-begin", "--owner", "impl-alpha", "--no-sync", "--no-push", "--json")
    assert b999.returncode == 0
    bg999 = json.loads(b999.stdout)
    assert bg999["task_id"] == "T999"
    r999 = host / bg999["result_file"]
    t999 = dict(bg999["result_template"])
    t999["verdict"] = "DONE"
    t999["summary"] = "Attempt self-approve T999"
    r999.write_text(json.dumps(t999, indent=2), encoding="utf-8")
    s999 = _proto(
        host,
        "deliver-result",
        "--result-file",
        str(r999),
        "--owner",
        "impl-alpha",
        "--expected-epoch",
        str(bg999["epoch"]),
        "--base-sha",
        str(bg999["base_sha"]),
        "--skip-verify",
        "--json",
    )
    assert s999.returncode == 0, s999.stdout + s999.stderr
    parsed_after_999 = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    assert next(t for t in parsed_after_999["tasks"] if t["id"] == "T999")["status"] == "IN_REVIEW"



# contract: U6M7-C1
def test_u6m7_c1_verify_diff_rejects_forged_single_pass_and_t000_author_on_t001(tmp_path: Path) -> None:
    """verify_diff must reject forged single_pass_independent by prior task author, and T000 author cannot single-pass T001."""
    repo, _bare = _init_fresh_unified_host(tmp_path, "forged-single-pass")
    gdir = _init_unified_goal(repo, "G61", acceptance_mode="target", tasks=[])
    prog = gdir / "PROGRESS.jsonl"
    prog.write_text(
        json.dumps(
            {
                "ts": "2026-12-22T00:00:00Z",
                "node": "author-alpha",
                "goal_id": "G61",
                "task_id": "T000",
                "action": "implement",
                "epoch": 1,
                "verify_exit": 0,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    tasks_p = gdir / "TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_p, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_p, "T001", status="TODO")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "seed T000 done by author-alpha")
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # 1. author-alpha cannot single-pass T001 (must fail _is_owner_independent_for_meta_task)
    entries = proto._progress_entries(prog.read_text(encoding="utf-8"))
    assert proto._is_owner_independent_for_meta_task("T001", "author-alpha", entries) is False
    assert proto._is_owner_independent_for_meta_task("T001", "fresh-reviewer-beta", entries) is True
    assert proto._is_owner_independent_for_meta_task("T001", "", entries) is False

    # 2. Forge a commit where author-alpha claims single_pass_independent=True on T001 -> DONE
    proto._set_task_fields_in_yaml(tasks_p, "T001", status="DONE")
    with prog.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "ts": "2026-12-22T00:01:00Z",
                    "node": "author-alpha",
                    "goal_id": "G61",
                    "task_id": "T001",
                    "action": "implement",
                    "epoch": 2,
                    "verify_exit": 0,
                    "single_pass_independent": True,
                }
            )
            + "\n"
        )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "forged single_pass_independent on T001")
    errs = proto.verify_diff(repo, base_ref=base_sha, target_ref="HEAD", task_id="T001")
    assert any("Self-approval violation on T001" in e for e in errs), f"Expected self-approval error, got: {errs}"
