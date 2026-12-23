"""Unit and contract tests for Forge v0.4.0 T403:
- F4-C5: P0-P3 structured review grading with semantic enforcement that any REQUIRED
         obligation failure blocks regardless of severity label, plus §6.2 objective
         effectiveness metrics (`proto.py metrics`).
- F4-C3: Early §5.6 real-environment trigger & GitHub capability probe (`probe-capabilities`)
         honestly distinguishing AVAILABLE vs BLOCKED without mocking real-environment PASS.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_PATH = REPO_ROOT / "runtime/scripts/proto.py"
CONFIG_POLICY_PATH = REPO_ROOT / "runtime/scripts/forge_lib/config_policy.py"
AUTO_EXEC_PATH = REPO_ROOT / "runtime/scripts/forge_lib/auto_exec.py"
INSTALL_SH = REPO_ROOT / "templates/install.sh"


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


config_policy = _load_mod("forge_config_policy_t403", CONFIG_POLICY_PATH)
auto_exec = _load_mod("forge_auto_exec_t403", AUTO_EXEC_PATH)


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra:
        env.update(extra)
    return env


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


def _init_host(tmp_path: Path, name: str = "host") -> Path:
    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Test")
    _git(host, "config", "user.email", "forge@example.com")
    (host / "README.md").write_text("# Host\n", encoding="utf-8")
    _git(host, "add", "README.md")
    _git(host, "commit", "-m", "chore: init host")
    _git(host, "checkout", "-b", "dev/auto-dev")

    (host / ".agents/current").mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        capture_output=True,
        text=True,
        env=_clean_env(),
    )
    assert res.returncode == 0, res.stderr + res.stdout
    return host


def _host_proto(host: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", *args],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


# contract: F4-C5
def test_p0_p3_review_grading_and_required_obligation_blocking(tmp_path: Path) -> None:
    """P0/P1 block, P2/P3 pass when obligations pass, and required_obligations_passed=False ALWAYS blocks."""
    # 1. P2/P3 only with required_obligations_passed=True -> PASS (non-blocking)
    res_p2 = auto_exec.evaluate_review_findings(
        [
            {"severity": "P2", "message": "Extract helper for readability"},
            {"severity": "p3", "message": "Minor docstring wording"},
        ],
        required_obligations_passed=True,
    )
    assert res_p2["verdict"] == "PASS"
    assert res_p2["blocking"] is False
    assert res_p2["severity_counts"] == {"P0": 0, "P1": 0, "P2": 1, "P3": 1}

    # 2. P0 or P1 -> REJECT (blocking)
    res_p0 = auto_exec.evaluate_review_findings(
        [{"severity": "P0", "message": "Force push path bypasses CAS"}],
        required_obligations_passed=True,
    )
    assert res_p0["verdict"] == "REJECT"
    assert res_p0["blocking"] is True

    res_p1 = auto_exec.evaluate_review_findings(
        [{"severity": "P1", "message": "Contract F4-C5 assertion missing"}],
        required_obligations_passed=True,
    )
    assert res_p1["verdict"] == "REJECT"
    assert res_p1["blocking"] is True

    # 3. Critical §6.1 semantic rule: P2/P3 ONLY with required_obligations_passed=False -> MUST REJECT!
    res_override = auto_exec.evaluate_review_findings(
        [
            {"severity": "P2", "message": "Non-blocking style suggestion"},
            {"severity": "P3", "message": "Minor typo"},
        ],
        required_obligations_passed=False,
    )
    assert res_override["verdict"] == "REJECT"
    assert res_override["blocking"] is True
    assert res_override["override_reason"] == "REQUIRED_OBLIGATION_FAILED"

    # Even zero findings with required_obligations_passed=False -> MUST REJECT!
    res_empty_fail = auto_exec.evaluate_review_findings([], required_obligations_passed=False)
    assert res_empty_fail["verdict"] == "REJECT"
    assert res_empty_fail["blocking"] is True

    # Invalid severity rejected
    with pytest.raises(ValueError):
        auto_exec.evaluate_review_findings([{"severity": "P9", "message": "bad"}])

    # 4. CLI `proto.py record-review` enforces semantic blocking into PROGRESS.jsonl
    host = _init_host(tmp_path, "host-review")
    r_reject = _host_proto(
        host,
        "record-review",
        "--task-id",
        "T101",
        "--node",
        "reviewer-1",
        "--commit",
        "abc1234",
        "--summary",
        "Only P2 note but required obligation failed",
        "--finding",
        "P2:Minor refactor suggestion",
        "--required-obligations-failed",
        "--json",
    )
    assert r_reject.returncode == 0, r_reject.stderr + r_reject.stdout
    j_rej = json.loads(r_reject.stdout)
    assert j_rej["action"] == "review_reject"
    assert j_rej["verify_exit"] == 1
    assert j_rej["review_grading"]["verdict"] == "REJECT"
    assert j_rej["review_grading"]["blocking"] is True

    r_pass = _host_proto(
        host,
        "record-review",
        "--task-id",
        "T101",
        "--node",
        "reviewer-1",
        "--commit",
        "def5678",
        "--summary",
        "All obligations pass with minor P3 note",
        "--finding",
        "P3:Optional comment tweak",
        "--json",
    )
    assert r_pass.returncode == 0, r_pass.stderr + r_pass.stdout
    j_pass = json.loads(r_pass.stdout)
    assert j_pass["action"] == "review_pass"
    assert j_pass["verify_exit"] == 0
    assert j_pass["review_grading"]["verdict"] == "PASS"


# contract: F4-C5
def test_metrics_aggregates_auto_agent_turns_reviews_and_failures(tmp_path: Path) -> None:
    """proto.py metrics --json computes frozen §6.2 objective effectiveness indicators."""
    host = _init_host(tmp_path, "host-metrics")
    (host / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T101\n"
        "    milestone: M1\n"
        "    title: Task 1\n"
        "    status: DONE\n"
        "    depends_on: []\n"
        "    fail_count: 1\n"
        "    review_rounds: 1\n"
        "    verify_cmd: 'true'\n"
        "  - id: T102\n"
        "    milestone: M1\n"
        "    title: Task 2\n"
        "    status: IN_REVIEW\n"
        "    depends_on: [T101]\n"
        "    fail_count: 0\n"
        "    review_rounds: 0\n"
        "    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    (host / ".agents/project-state.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "pending_writebacks": [
                    {"id": "wb-1", "status": "completed"},
                    {"id": "wb-2", "status": "pending"},
                ],
            }
        ),
        encoding="utf-8",
    )

    progress_rows: list[dict[str, Any]] = [
        {"ts": "2026-12-10T01:00:00Z", "node": "w1", "epoch": 1, "task_id": "T101", "action": "implement", "commit": "c1", "verify_exit": 1, "summary": "initial fail"},
        {"ts": "2026-12-10T01:05:00Z", "node": "auto", "epoch": 1, "task_id": "T101", "action": "recover_preclaim", "execution_mode": "AUTO", "commit": "c1", "verify_exit": 0, "summary": "recovered dirty lock"},
        {"ts": "2026-12-10T01:10:00Z", "node": "loop", "epoch": 1, "task_id": "T101", "action": "no_progress_exit_zero", "reason": "NO_PROGRESS_EXIT_ZERO", "commit": "c1", "verify_exit": 4, "summary": "no progress"},
        {"ts": "2026-12-10T01:15:00Z", "node": "w2", "epoch": 2, "task_id": "T101", "action": "implement", "commit": "c2", "verify_exit": 0, "summary": "fixed"},
        {
            "ts": "2026-12-10T01:20:00Z",
            "node": "rev-1",
            "epoch": 3,
            "task_id": "T101",
            "action": "review_reject",
            "commit": "c2",
            "verify_exit": 1,
            "summary": "rejected P1",
            "review_grading": {
                "verdict": "REJECT",
                "blocking": True,
                "required_obligations_passed": True,
                "severity_counts": {"P0": 0, "P1": 1, "P2": 1, "P3": 0},
            },
        },
        {"ts": "2026-12-10T01:25:00Z", "node": "w3", "epoch": 4, "task_id": "T101", "action": "review_fix", "commit": "c3", "verify_exit": 0, "summary": "addressed P1"},
        {
            "ts": "2026-12-10T01:30:00Z",
            "node": "rev-2",
            "epoch": 5,
            "task_id": "T101",
            "action": "review_pass",
            "commit": "c3",
            "verify_exit": 0,
            "summary": "passed",
            "review_grading": {
                "verdict": "PASS",
                "blocking": False,
                "required_obligations_passed": True,
                "severity_counts": {"P0": 0, "P1": 0, "P2": 0, "P3": 1},
            },
        },
        {"ts": "2026-12-10T01:35:00Z", "node": "auto", "epoch": 5, "task_id": "T101", "action": "execute_writeback", "execution_mode": "AUTO", "commit": "c3", "verify_exit": 0, "summary": "writeback ok"},
        {"ts": "2026-12-10T01:40:00Z", "node": "auto", "epoch": 5, "task_id": "T101", "action": "idle_check", "execution_mode": "STOP", "commit": "c3", "verify_exit": 0, "summary": "no work"},
    ]
    (host / ".agents/current/PROGRESS.jsonl").write_text(
        "\n".join(json.dumps(r) for r in progress_rows) + "\n",
        encoding="utf-8",
    )

    res = _host_proto(host, "metrics", "--json", check=True)
    m = json.loads(res.stdout)
    assert m["total_turns"] == 9
    assert m["auto_turns"] == 2
    assert m["agent_turns"] == 7
    assert m["idle_wakes_avoided"] == 3
    assert m["review_rounds_total"] == 2
    assert m["review_pass_count"] == 1
    assert m["review_reject_count"] == 1
    assert m["p0_count"] == 0
    assert m["p1_count"] == 1
    assert m["p2_count"] == 1
    assert m["p3_count"] == 1
    assert m["failure_count"] == 3
    assert m["recovery_count"] == 2
    assert m["no_progress_exit_zero_count"] == 1
    assert m["tasks_done"] == 1
    assert m["tasks_total"] == 2
    assert m["pending_writebacks_count"] == 1
    assert m["completed_writebacks_count"] == 1


# contract: F4-C3
def test_probe_capabilities_honestly_reports_blocked_without_faking_pass(tmp_path: Path) -> None:
    """probe-capabilities --json reports BLOCKED with explicit blocker_reason when gh/crontab/systemctl/harness are absent."""
    host = _init_host(tmp_path, "host-probe")

    # 1. All trigger binaries absent except git -> BLOCKED with specific blocker_reasons
    report = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: "/usr/bin/git" if name == "git" else None,
        check_remote=False,
    )
    s56 = report["section_5_6_probe"]
    assert s56["overall_status"] == "BLOCKED"
    comps = s56["components"]
    assert comps["scheduler"]["status"] == "BLOCKED"
    assert "crontab" in comps["scheduler"]["blocker_reason"]
    assert comps["gh_cli"]["status"] == "BLOCKED"
    assert "gh" in comps["gh_cli"]["blocker_reason"]
    assert comps["cli_harness"]["status"] == "BLOCKED"
    assert comps["git_remote"]["status"] == "BLOCKED"
    assert comps["forge_loop"]["status"] == "AVAILABLE"
    blocker_names = {b["component"] for b in s56["blockers"]}
    assert {"scheduler", "gh_cli", "cli_harness", "git_remote"}.issubset(blocker_names)

    # 2. CLI `proto.py probe-capabilities --no-remote --json` includes section_5_6_probe
    cli_res = _host_proto(host, "probe-capabilities", "--no-remote", "--json", check=True)
    cli_json = json.loads(cli_res.stdout)
    assert "section_5_6_probe" in cli_json
    assert cli_json["section_5_6_probe"]["overall_status"] in {"AVAILABLE", "BLOCKED"}
