"""Contract tests for Forge v0.5.10 (T951 — U6M8 Targeted Closure):
- U6M8-C1: T001 ACCEPTANCE.json baseline validation, IN_REVIEW when baseline/GOAL.md
  is created/modified, single-pass DONE only when pre-existing baseline is unchanged,
  and check/verify-diff blocking T001 DONE without ACCEPTANCE.json.
- U6M8-C2: T998 discovery -> plan_updates -> remediation (T201) -> re-verify ->
  re-convergence (T998 again) -> T999 full closed loop, plus hard invariant
  PREMATURE_DONE_WITH_UNMET_DEPENDENCY in check and verify-diff.
- U6M8-C3: Local stub contract tests (NOT live host CLI binary verification) for
  native CLI session continuation across codex, claude, opencode, evaluation boundary
  isolation, resume-failure recovery, and honest DSH/probe-capabilities boundaries.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))

import proto  # noqa: E402
from forge_lib import config_policy, coordination  # noqa: E402


def _clean_env(**extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"BASH_ENV", "FORGE_INTEGRATION_BRANCH", "FORGE_HARNESS_CMD", "FORGE_NATIVE_SESSION_ID"}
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


def _sync_runtime_scripts(repo: Path) -> None:
    """Copy updated runtime/scripts into an isolated temp test repo."""
    dst = repo / ".agents/scripts"
    dst.mkdir(parents=True, exist_ok=True)
    for src_name in ("proto.py", "forge-loop.py", "forge-loop.sh"):
        src_p = REPO_ROOT / "runtime/scripts" / src_name
        dst_p = dst / src_name
        dst_p.write_text(src_p.read_text(encoding="utf-8"), encoding="utf-8")
        if src_name.endswith(".sh"):
            dst_p.chmod(0o755)
    lib_dst = dst / "forge_lib"
    lib_dst.mkdir(parents=True, exist_ok=True)
    for py_file in (REPO_ROOT / "runtime/scripts/forge_lib").glob("*.py"):
        (lib_dst / py_file.name).write_text(py_file.read_text(encoding="utf-8"), encoding="utf-8")


def _make_unified_repo(
    tmp_path: Path,
    name: str,
    *,
    goal_id: str = "U901",
    goal_md: str = "# Goal U901\n- U901-C1: Core feature works.\n",
    tasks: list[dict[str, Any]],
    acceptance: dict[str, Any] | None = None,
    progress_entries: list[dict[str, Any]] | None = None,
) -> tuple[Path, Path]:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Forge Tester")
    _git(repo, "config", "user.email", "tester@example.com")
    _git(repo, "checkout", "-b", "dev/auto-dev")

    (repo / ".gitignore").write_text(".tmp/\n", encoding="utf-8")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")

    cfg = config_policy.build_default_config(project_name=name)
    cfg_path = repo / ".agents/config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    _sync_runtime_scripts(repo)

    goal_dir = repo / ".agents/goals" / goal_id
    goal_dir.mkdir(parents=True, exist_ok=True)
    (goal_dir / "GOAL.md").write_text(goal_md, encoding="utf-8")
    (goal_dir / "TASKS.yaml").write_text(proto._render_tasks_yaml(goal_id, tasks), encoding="utf-8")
    prog_lines = [json.dumps(e) for e in (progress_entries or [
        {
            "ts": "2026-12-22T00:00:00Z",
            "node": "init-node",
            "epoch": 0,
            "task_id": "T000",
            "action": "bootstrap",
            "commit": "0000000",
            "verify_exit": 0,
            "summary": "bootstrap",
        }
    ])]
    (goal_dir / "PROGRESS.jsonl").write_text("\n".join(prog_lines) + "\n", encoding="utf-8")
    (goal_dir / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    if acceptance is not None:
        (goal_dir / "ACCEPTANCE.json").write_text(json.dumps(acceptance, indent=2) + "\n", encoding="utf-8")

    coord = {
        "schema_version": 1,
        "fencing_token": 0,
        "max_concurrency": 1,
        "active_goals": {
            goal_id: {
                "goal_dir": f".agents/goals/{goal_id}",
                "status": "ACTIVE",
                "plan_revision": 1,
            }
        },
        "leases": {},
        "artifacts": {},
    }
    coordination.save_coordination(repo, coord)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", f"init {name}")
    return repo, goal_dir


def _run_proto_json(repo: Path, *args: str) -> tuple[int, dict[str, Any], str]:
    proc = subprocess.run(
        [sys.executable, str(repo / ".agents/scripts/proto.py"), *args],
        cwd=repo,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    raw = (proc.stdout or "").strip()
    data: dict[str, Any] = {}
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                data = parsed
        except ValueError:
            pass
    return proc.returncode, data, raw + "\n" + (proc.stderr or "")


def _write_result(repo: Path, payload: dict[str, Any], rel: str = ".tmp/worker-result.json") -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return p


def _base_valid_acceptance(clause: str = "U901-C1") -> dict[str, Any]:
    return {
        "schema_version": 1,
        "obligations": {
            clause: {
                "criterion": "Core feature works",
                "environment": "HOST",
                "applicability": "REQUIRED",
                "independent": True,
            }
        },
    }


def _standard_c1_tasks() -> list[dict[str, Any]]:
    return [
        {
            "id": "T001",
            "milestone": "U901",
            "title": "Kickoff baseline review",
            "context_files": [],
            "write_scope": [".agents/goals/U901/ACCEPTANCE.json"],
            "bdd_criteria": ["ACCEPTANCE.json covers all Goal clauses"],
            "status": "TODO",
            "depends_on": [],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
        {
            "id": "T101",
            "milestone": "U901",
            "title": "Implement core feature",
            "context_files": [],
            "write_scope": ["src/**"],
            "bdd_criteria": ["VALUE updated"],
            "status": "TODO",
            "depends_on": ["T001"],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
        {
            "id": "T998",
            "milestone": "U901",
            "title": "Convergence audit",
            "context_files": [],
            "write_scope": ["src/**"],
            "bdd_criteria": ["All clauses verified"],
            "status": "TODO",
            "depends_on": ["T101"],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
        {
            "id": "T999",
            "milestone": "U901",
            "title": "Release validation",
            "context_files": [],
            "write_scope": [".agents/goals/U901/RELEASE.json"],
            "bdd_criteria": ["Release passes"],
            "status": "TODO",
            "depends_on": ["T998"],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
    ]


# contract: U6M8-C1
def test_c1_t001_missing_acceptance_blocks_settle_check_and_verify_diff(tmp_path: Path) -> None:
    repo, goal_dir = _make_unified_repo(tmp_path, "c1-missing", tasks=_standard_c1_tasks(), acceptance=None)

    rc, begin, out = _run_proto_json(repo, "driver-begin", "--owner", "kickoff-1", "--no-sync", "--no-push", "--json")
    assert rc == 0 and begin.get("task_id") == "T001", out
    epoch = int(begin["epoch"])
    base_sha = str(begin["base_sha"])

    # Attempt settle WITHOUT creating ACCEPTANCE.json
    res_path = _write_result(repo, {
        "schema_version": 1,
        "task_id": "T001",
        "owner": "kickoff-1",
        "epoch": epoch,
        "base_sha": base_sha,
        "delivery_type": "implement",
        "verdict": "PASS",
        "summary": "Attempted settle without baseline",
        "handoff_notes": "",
    })
    s_rc, s_data, s_out = _run_proto_json(
        repo, "driver-settle", "--result-file", str(res_path),
        "--owner", "kickoff-1", "--expected-epoch", str(epoch),
        "--task-id", "T001", "--no-push", "--json",
    )
    assert s_rc != 0, s_out
    assert "MISSING_ACCEPTANCE_BASELINE" in s_out

    # T001 remains TODO and T101 remains blocked
    tdoc = proto.parse_tasks_yaml((goal_dir / "TASKS.yaml").read_text(encoding="utf-8"))
    tmap = {t["id"]: t for t in tdoc["tasks"]}
    assert tmap["T001"]["status"] == "TODO"
    assert tmap["T101"]["status"] == "TODO"

    # Manually forcing T001: DONE without ACCEPTANCE.json must fail check and verify-diff
    proto._set_task_fields_in_yaml(goal_dir / "TASKS.yaml", "T001", status="DONE")
    inv_errs = proto.check_invariants(repo, require_verify_proof=False)
    assert any("MISSING_ACCEPTANCE_BASELINE" in e for e in inv_errs), inv_errs
    vd_errs = proto.verify_diff(repo, base_ref=base_sha, require_verify_proof=False)
    assert any("MISSING_ACCEPTANCE_BASELINE" in e for e in vd_errs), vd_errs


# contract: U6M8-C1
def test_c1_t001_creating_acceptance_goes_in_review_then_independent_approve_unlocks_t101(tmp_path: Path) -> None:
    repo, goal_dir = _make_unified_repo(tmp_path, "c1-create", tasks=_standard_c1_tasks(), acceptance=None)

    rc, begin, out = _run_proto_json(repo, "driver-begin", "--owner", "kickoff-author", "--no-sync", "--no-push", "--json")
    assert rc == 0 and begin.get("task_id") == "T001", out
    epoch = int(begin["epoch"])
    base_sha = str(begin["base_sha"])

    # T001 creates valid ACCEPTANCE.json
    (goal_dir / "ACCEPTANCE.json").write_text(json.dumps(_base_valid_acceptance(), indent=2) + "\n", encoding="utf-8")
    res_path = _write_result(repo, {
        "schema_version": 1,
        "task_id": "T001",
        "owner": "kickoff-author",
        "epoch": epoch,
        "base_sha": base_sha,
        "delivery_type": "implement",
        "verdict": "PASS",
        "summary": "Created valid acceptance baseline",
        "handoff_notes": "",
    })
    s_rc, s_data, s_out = _run_proto_json(
        repo, "driver-settle", "--result-file", str(res_path),
        "--owner", "kickoff-author", "--expected-epoch", str(epoch),
        "--task-id", "T001", "--no-push", "--json",
    )
    assert s_rc == 0 and s_data.get("ok"), s_out

    tdoc = proto.parse_tasks_yaml((goal_dir / "TASKS.yaml").read_text(encoding="utf-8"))
    tmap = {t["id"]: t for t in tdoc["tasks"]}
    assert tmap["T001"]["status"] == "IN_REVIEW", tmap["T001"]

    # Independent reviewer approves T001 -> DONE
    rc2, begin2, out2 = _run_proto_json(repo, "driver-begin", "--owner", "kickoff-reviewer", "--no-sync", "--no-push", "--json")
    assert rc2 == 0 and begin2.get("task_id") == "T001" and begin2.get("mode") == "REVIEW", out2
    ep2 = int(begin2["epoch"])
    base2 = str(begin2["base_sha"])
    rev_path = _write_result(repo, {
        "schema_version": 1,
        "task_id": "T001",
        "owner": "kickoff-reviewer",
        "epoch": ep2,
        "base_sha": base2,
        "delivery_type": "review",
        "verdict": "APPROVE",
        "blocking": False,
        "required_obligations_passed": True,
        "findings": [],
        "summary": "Baseline verified",
        "handoff_notes": "",
    })
    s2_rc, s2_data, s2_out = _run_proto_json(
        repo, "driver-settle", "--result-file", str(rev_path),
        "--owner", "kickoff-reviewer", "--expected-epoch", str(ep2),
        "--task-id", "T001", "--no-push", "--json",
    )
    assert s2_rc == 0 and s2_data.get("ok"), s2_out

    # T101 is now unlocked for dispatch!
    d_rc, d_data, d_out = _run_proto_json(repo, "dispatch", "--owner", "worker-1", "--json")
    assert d_rc == 0 and d_data.get("task_id") == "T101", d_out


# contract: U6M8-C1
def test_c1_t001_unchanged_preexisting_acceptance_settles_single_pass_done(tmp_path: Path) -> None:
    repo, goal_dir = _make_unified_repo(
        tmp_path,
        "c1-preexisting",
        tasks=_standard_c1_tasks(),
        acceptance=_base_valid_acceptance(),
    )
    rc, begin, out = _run_proto_json(repo, "driver-begin", "--owner", "kickoff-indep", "--no-sync", "--no-push", "--json")
    assert rc == 0 and begin.get("task_id") == "T001", out
    epoch = int(begin["epoch"])
    base_sha = str(begin["base_sha"])

    res_path = _write_result(repo, {
        "schema_version": 1,
        "task_id": "T001",
        "owner": "kickoff-indep",
        "epoch": epoch,
        "base_sha": base_sha,
        "delivery_type": "implement",
        "verdict": "PASS",
        "summary": "Pre-existing baseline verified unchanged",
        "handoff_notes": "",
    })
    s_rc, s_data, s_out = _run_proto_json(
        repo, "driver-settle", "--result-file", str(res_path),
        "--owner", "kickoff-indep", "--expected-epoch", str(epoch),
        "--task-id", "T001", "--no-push", "--json",
    )
    assert s_rc == 0 and s_data.get("ok"), s_out

    tdoc = proto.parse_tasks_yaml((goal_dir / "TASKS.yaml").read_text(encoding="utf-8"))
    tmap = {t["id"]: t for t in tdoc["tasks"]}
    assert tmap["T001"]["status"] == "DONE"

    d_rc, d_data, d_out = _run_proto_json(repo, "dispatch", "--owner", "worker-1", "--json")
    assert d_rc == 0 and d_data.get("task_id") == "T101", d_out


# contract: U6M8-C2
def test_c2_t998_discovery_plan_updates_remediation_reconvergence_closed_loop(tmp_path: Path) -> None:
    tasks = [
        {
            "id": "T101",
            "milestone": "U901",
            "title": "Done slice",
            "context_files": [],
            "write_scope": ["src/**"],
            "bdd_criteria": ["Done"],
            "status": "DONE",
            "depends_on": [],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
        {
            "id": "T998",
            "milestone": "U901",
            "title": "Convergence audit",
            "context_files": [],
            "write_scope": ["src/**"],
            "bdd_criteria": ["Zero gaps"],
            "status": "TODO",
            "depends_on": ["T101"],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
        {
            "id": "T999",
            "milestone": "U901",
            "title": "Release validation",
            "context_files": [],
            "write_scope": [".agents/goals/U901/RELEASE.json"],
            "bdd_criteria": ["Release ok"],
            "status": "TODO",
            "depends_on": ["T998"],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
    ]
    repo, goal_dir = _make_unified_repo(tmp_path, "c2-loop", tasks=tasks, acceptance=_base_valid_acceptance())

    # Round 1: T998 discovers gap and submits plan_updates appending T201
    rc, b1, out1 = _run_proto_json(repo, "driver-begin", "--owner", "conv-1", "--no-sync", "--no-push", "--json")
    assert rc == 0 and b1.get("task_id") == "T998", out1
    ep1, base1 = int(b1["epoch"]), str(b1["base_sha"])
    res1 = _write_result(repo, {
        "schema_version": 1,
        "task_id": "T998",
        "owner": "conv-1",
        "epoch": ep1,
        "base_sha": base1,
        "delivery_type": "implement",
        "verdict": "PASS",
        "summary": "Found gap; appended T201",
        "handoff_notes": "",
        "plan_updates": {
            "append_tasks": [
                {
                    "id": "T201",
                    "milestone": "U901",
                    "title": "Remediation task",
                    "write_scope": ["src/**"],
                    "depends_on": ["T101"],
                    "verify_cmd": "python3 -c 'pass'",
                    "bdd_criteria": ["Gap fixed"],
                }
            ]
        },
    })
    s1_rc, s1_data, s1_out = _run_proto_json(
        repo, "driver-settle", "--result-file", str(res1),
        "--owner", "conv-1", "--expected-epoch", str(ep1),
        "--task-id", "T998", "--no-push", "--json",
    )
    assert s1_rc == 0 and s1_data.get("ok"), s1_out
    assert s1_data.get("reconvergence_required") is True
    assert s1_data.get("next_status") == "TODO"

    tdoc1 = proto.parse_tasks_yaml((goal_dir / "TASKS.yaml").read_text(encoding="utf-8"))
    tmap1 = {t["id"]: t for t in tdoc1["tasks"]}
    assert tmap1["T998"]["status"] == "TODO"
    assert "T201" in tmap1["T998"]["depends_on"]
    assert "T201" not in tmap1["T999"]["depends_on"]
    assert "T998" in tmap1["T999"]["depends_on"]

    # Round 2: Next dispatch MUST select T201 (NOT T999!)
    rc2, b2, out2 = _run_proto_json(repo, "driver-begin", "--owner", "impl-201", "--no-sync", "--no-push", "--json")
    assert rc2 == 0 and b2.get("task_id") == "T201", out2
    ep2, base2 = int(b2["epoch"]), str(b2["base_sha"])
    (repo / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    res2 = _write_result(repo, {
        "schema_version": 1,
        "task_id": "T201",
        "owner": "impl-201",
        "epoch": ep2,
        "base_sha": base2,
        "delivery_type": "implement",
        "verdict": "PASS",
        "summary": "Fixed remediation gap",
        "handoff_notes": "",
    })
    s2_rc, s2_data, s2_out = _run_proto_json(
        repo, "driver-settle", "--result-file", str(res2),
        "--owner", "impl-201", "--expected-epoch", str(ep2),
        "--task-id", "T201", "--no-push", "--json",
    )
    assert s2_rc == 0 and s2_data.get("ok"), s2_out

    # Round 3: Independent reviewer approves T201 -> DONE
    rc3, b3, out3 = _run_proto_json(repo, "driver-begin", "--owner", "rev-201", "--no-sync", "--no-push", "--json")
    assert rc3 == 0 and b3.get("task_id") == "T201" and b3.get("mode") == "REVIEW", out3
    ep3, base3 = int(b3["epoch"]), str(b3["base_sha"])
    res3 = _write_result(repo, {
        "schema_version": 1,
        "task_id": "T201",
        "owner": "rev-201",
        "epoch": ep3,
        "base_sha": base3,
        "delivery_type": "review",
        "verdict": "APPROVE",
        "blocking": False,
        "required_obligations_passed": True,
        "findings": [],
        "summary": "T201 approved",
        "handoff_notes": "",
    })
    s3_rc, s3_data, s3_out = _run_proto_json(
        repo, "driver-settle", "--result-file", str(res3),
        "--owner", "rev-201", "--expected-epoch", str(ep3),
        "--task-id", "T201", "--no-push", "--json",
    )
    assert s3_rc == 0 and s3_data.get("ok"), s3_out

    # Round 4: Next dispatch MUST select T998 AGAIN (NOT T999!)
    rc4, b4, out4 = _run_proto_json(repo, "driver-begin", "--owner", "conv-2", "--no-sync", "--no-push", "--json")
    assert rc4 == 0 and b4.get("task_id") == "T998", out4
    ep4, base4 = int(b4["epoch"]), str(b4["base_sha"])
    res4 = _write_result(repo, {
        "schema_version": 1,
        "task_id": "T998",
        "owner": "conv-2",
        "epoch": ep4,
        "base_sha": base4,
        "delivery_type": "implement",
        "verdict": "PASS",
        "summary": "Re-convergence clean with zero new gaps",
        "handoff_notes": "",
    })
    s4_rc, s4_data, s4_out = _run_proto_json(
        repo, "driver-settle", "--result-file", str(res4),
        "--owner", "conv-2", "--expected-epoch", str(ep4),
        "--task-id", "T998", "--no-push", "--json",
    )
    assert s4_rc == 0 and s4_data.get("ok"), s4_out

    tdoc4 = proto.parse_tasks_yaml((goal_dir / "TASKS.yaml").read_text(encoding="utf-8"))
    tmap4 = {t["id"]: t for t in tdoc4["tasks"]}
    assert tmap4["T998"]["status"] == "DONE"

    # ONLY NOW does next dispatch select T999!
    d_rc, d_data, d_out = _run_proto_json(repo, "dispatch", "--owner", "rel-1", "--json")
    assert d_rc == 0 and d_data.get("task_id") == "T999", d_out


# contract: U6M8-C2
def test_c2_premature_done_with_unmet_dependency_blocked_by_check_and_verify_diff(tmp_path: Path) -> None:
    tasks = [
        {
            "id": "T101",
            "milestone": "U901",
            "title": "Done",
            "context_files": [],
            "write_scope": ["src/**"],
            "bdd_criteria": ["Done"],
            "status": "DONE",
            "depends_on": [],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
        {
            "id": "T201",
            "milestone": "U901",
            "title": "Open remediation",
            "context_files": [],
            "write_scope": ["src/**"],
            "bdd_criteria": ["Fix"],
            "status": "TODO",
            "depends_on": ["T101"],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
        {
            "id": "T998",
            "milestone": "U901",
            "title": "Convergence",
            "context_files": [],
            "write_scope": ["src/**"],
            "bdd_criteria": ["Audit"],
            "status": "TODO",
            "depends_on": ["T101", "T201"],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": "python3 -c 'pass'",
        },
    ]
    repo, goal_dir = _make_unified_repo(tmp_path, "c2-premature", tasks=tasks, acceptance=_base_valid_acceptance())
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Force T998: DONE while T201 is still TODO
    proto._set_task_fields_in_yaml(goal_dir / "TASKS.yaml", "T998", status="DONE")

    inv_errs = proto.check_invariants(repo, require_verify_proof=False)
    assert any("PREMATURE_DONE_WITH_UNMET_DEPENDENCY" in e for e in inv_errs), inv_errs

    vd_errs = proto.verify_diff(repo, base_ref=base_sha, require_verify_proof=False)
    assert any("PREMATURE_DONE_WITH_UNMET_DEPENDENCY" in e for e in vd_errs), vd_errs


def _load_forge_loop_module() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location("forge_loop_mod", REPO_ROOT / "runtime/scripts/forge-loop.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# contract: U6M8-C3
@pytest.mark.parametrize(
    "harness,sid_json,expected_capture,expected_resume",
    [
        ("codex", '{"thread_id":"codex-th-123"}\n', ["--json"], ["exec", "resume", "codex-th-123", "--json"]),
        ("claude", '{"session_id":"claude-sess-456"}', ["--output-format", "json"], ["--resume", "claude-sess-456", "--output-format", "json"]),
        ("opencode", '{"part":{"sessionID":"oc-sess-789"}}\n', ["--format", "json"], ["--session", "oc-sess-789", "--format", "json"]),
    ],
)
def test_c3_native_cli_session_continuation_stub_contract(
    tmp_path: Path,
    harness: str,
    sid_json: str,
    expected_capture: list[str],
    expected_resume: list[str],
) -> None:
    """Local stub contract test ONLY (does NOT verify live host CLI binaries)."""
    fl = _load_forge_loop_module()

    log_file = tmp_path / f"{harness}-invocations.jsonl"
    fake_bin_dir = tmp_path / "bin"
    fake_bin_dir.mkdir(exist_ok=True)
    stub = fake_bin_dir / harness
    stub.write_text(
        f"""#!/usr/bin/env python3
import json, os, sys
log_p = {str(log_file)!r}
argv = sys.argv[1:]
with open(log_p, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({{"argv": argv, "forge_native_sid": os.environ.get("FORGE_NATIVE_SESSION_ID", "")}}) + "\\n")
if os.environ.get("STUB_FAIL_ON_RESUME") == "1" and any(x in argv for x in ("resume", "--resume", "--session")):
    sys.exit(2)
print({sid_json!r}, end="")
""",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)

    env_base = _clean_env(PATH=f"{fake_bin_dir}:{os.environ.get('PATH', '')}")

    # Round 1: IMPLEMENT (session_reuse=True, no native_session_id yet)
    argv1 = fl._build_harness_argv(harness, "", "round1", session_reuse=True, native_session_id=None)
    for tok in expected_capture:
        assert tok in argv1, argv1
    rc1, _, out1 = fl._run_harness_subprocess(argv1, cwd=tmp_path, env=env_base, timeout_secs=10, capture_stdout=True)
    assert rc1 == 0
    captured_sid = fl._extract_native_session_id(harness, out1)
    assert captured_sid is not None and captured_sid

    # Round 2: same-role IMPLEMENT (session_reuse=True, with captured_sid)
    argv2 = fl._build_harness_argv(harness, "", "round2", session_reuse=True, native_session_id=captured_sid)
    for tok in expected_resume:
        assert tok in argv2, argv2
    rc2, _, out2 = fl._run_harness_subprocess(argv2, cwd=tmp_path, env=env_base, timeout_secs=10, capture_stdout=True)
    assert rc2 == 0

    # Round 3: REVIEW evaluation boundary (session_reuse=False -> NO resume flag!)
    argv3 = fl._build_harness_argv(harness, "", "round3-review", session_reuse=False, native_session_id=None)
    assert "resume" not in argv3 and "--resume" not in argv3 and "--session" not in argv3, argv3
    assert "--json" not in argv3 and "--output-format" not in argv3 and "--format" not in argv3, argv3
    rc3, _, _ = fl._run_harness_subprocess(argv3, cwd=tmp_path, env=env_base, timeout_secs=10, capture_stdout=False)
    assert rc3 == 0

    # Round 4: resume failure triggers clear signal for fresh recovery
    fail_env = dict(env_base)
    fail_env["STUB_FAIL_ON_RESUME"] = "1"
    rc4, _, _ = fl._run_harness_subprocess(argv2, cwd=tmp_path, env=fail_env, timeout_secs=10, capture_stdout=True)
    assert rc4 == 2

    records = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(records) == 4


# contract: U6M8-C3
def test_c3_dsh_preflight_fails_before_lease_and_probe_capabilities_honest(tmp_path: Path) -> None:
    fl = _load_forge_loop_module()
    ok, err = fl.preflight_harness("dsh", "", adapter="dsh")
    assert not ok
    assert "FORGE_HARNESS_CMD" in err

    caps = config_policy.probe_capabilities(
        tmp_path,
        which_fn=lambda name: "/fake/bin/" + name if name in ("git", "codex", "claude", "opencode") else None,
        check_remote=False,
    )
    sc = caps["capabilities"]["cli_harnesses"]["session_continuation"]
    assert sc["codex"]["live_binary_verified"] is False
    assert sc["claude"]["live_binary_verified"] is False
    assert sc["opencode"]["live_binary_verified"] is False
    assert sc["dsh"]["native_cli_resume"] is False
    assert sc["dsh"]["live_binary_verified"] is False
