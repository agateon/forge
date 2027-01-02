"""Isolated-host deterministic mechanism test suite for Forge v0.3.x.

Scope boundary (IMPORTANT):
This file contains **deterministic mechanism tests** that exercise protocol state
machines, staged atomic install/upgrade/rollback, input discovery/triage/writeback
mechanics, and stop/revocation/recovery invariants inside fresh temporary Git
repositories installed via `templates/install.sh` and driven through the installed
`.agents/scripts/proto.py`, `.agents/scripts/forge-loop.sh`,
`.agents/scripts/hygiene_check.py`, and `.agents/scripts/init.sh`.

These deterministic mechanism tests MUST NOT be conflated with **real-Harness
independent Agent product acceptance** (e.g., Goal F2-C4), which requires fresh,
independent real Agent sessions in an isolated host with zero simulated Python
state-writing workers.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "templates/install.sh"


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra:
        env.update(extra)
    return env


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


def _proto(cwd: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", *args],
        cwd=cwd,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


def _install_host(
    target: Path,
    *,
    extra_args: list[str] | None = None,
    with_remote: Path | None = None,
    policy: dict[str, Any] | None = None,
) -> None:
    """Create a fresh isolated Git host repository and install Forge from REPO_ROOT."""
    target.mkdir(parents=True, exist_ok=True)
    _git(target, "init", "-b", "main")
    _git(target, "config", "user.name", "Forge Host Dev")
    _git(target, "config", "user.email", "host-dev@example.com")
    (target / "README.md").write_text("# Isolated Host App\n", encoding="utf-8")

    (target / ".agents/current").mkdir(parents=True, exist_ok=True)
    cmd = ["sh", str(INSTALL_SH), str(target), "--source-dir", str(REPO_ROOT)]
    if extra_args:
        cmd.extend(extra_args)
    res = subprocess.run(cmd, env=_clean_env(), capture_output=True, text=True)
    assert res.returncode == 0, f"install.sh failed:\n{res.stdout}\n{res.stderr}"

    if policy:
        cfg_path = target / ".agents/config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg.setdefault("project_policy", {}).update(policy)
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    _git(target, "add", ".")
    _git(target, "commit", "-m", "chore: install forge runtime")

    if with_remote is not None:
        subprocess.run(["git", "init", "--bare", str(with_remote)], env=_clean_env(), check=True, capture_output=True)
        _git(target, "remote", "add", "origin", str(with_remote))
        _git(target, "push", "-u", "origin", "main")
        _git(target, "checkout", "-b", "dev/auto-dev")
        _git(target, "push", "-u", "origin", "dev/auto-dev")
    else:
        _git(target, "checkout", "-b", "dev/auto-dev")


def _append_progress(host: Path, entry: dict[str, Any]) -> None:
    prog = host / ".agents/current/PROGRESS.jsonl"
    existing = prog.read_text(encoding="utf-8") if prog.is_file() else ""
    prog.write_text(existing + json.dumps(entry) + "\n", encoding="utf-8")


def _write_release_receipt(
    host: Path,
    *,
    goal_id: str,
    obligation_id: str,
    candidate: str,
    producer: str,
    verifier: str,
    execution: str = "OBSERVED",
    verdict: str = "PASS",
    artifact_rel: str = ".agents/current/evidence/acceptance.txt",
    artifact_body: str = "OK\n",
    corrupt_sha: bool = False,
) -> None:
    ev_path = host / artifact_rel
    ev_path.parent.mkdir(parents=True, exist_ok=True)
    ev_path.write_text(artifact_body, encoding="utf-8")
    digest = hashlib.sha256(ev_path.read_bytes()).hexdigest()
    if corrupt_sha:
        digest = "0" * 64
    receipt = {
        "schema_version": 1,
        "goal_id": goal_id,
        "candidate": candidate,
        "results": {
            obligation_id: {
                "execution": execution,
                "verdict": verdict,
                "environment": "TARGET",
                "entrypoint": "python3 app.py",
                "observation": artifact_body.strip(),
                "producer": producer,
                "verifier": verifier,
                "artifact": artifact_rel,
                "sha256": digest,
            }
        },
    }
    (host / ".agents/current/RELEASE.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


# contract: F1-C1
# contract: F3-C1
# contract: F1-C5
# contract: F3-C5
def test_e2e_two_goal_continuous_rollover_and_idle_wait(tmp_path: Path) -> None:
    """Deterministic mechanism test: two-Goal continuous rollover (G1 -> verified release -> archive -> idle wait -> triage -> G2) under one authorization."""
    remote = tmp_path / "origin.git"
    host = tmp_path / "host-rollover"
    _install_host(
        host,
        with_remote=remote,
        policy={
            "mode": "bounded_continuous",
            "authorization_ref": "AUTH-ROLLOVER-01",
            "allowed_sources": ["roadmap", "github_issue", "pr_review"],
            "explicit_stop": False,
            "authorization_revoked": False,
        },
    )

    # Clear template starter tasks and initialize Goal G1 cleanly via proto.py init-goal
    (host / ".agents/current/TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 1, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    _git(host, "add", ".agents/current/TASKS.yaml", ".agents/lock.json")
    _git(host, "commit", "-m", "chore: enter dormant state before G1")
    _git(host, "push", "origin", "dev/auto-dev")

    g1_spec = tmp_path / "g1_spec.json"
    g1_spec.write_text(
        json.dumps(
            {
                "goal_id": "G1",
                "title": "Deliver core CLI greeting",
                "clauses": [{"id": "G1-C1", "text": "CLI prints HELLO_V1"}],
                "tasks": [
                    {
                        "id": "T010",
                        "title": "Implement greeting CLI",
                        "clauses": ["G1-C1"],
                        "write_scope": ["app.py", "tests/test_app.py"],
                        "verify_cmd": "python3 app.py",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    assert (
        _proto(
            host,
            "triage-input",
            "--source-id",
            "roadmap#phase-1",
            "--source-type",
            "roadmap",
            "--revision",
            "r1",
            "--disposition",
            "accepted_current",
            "--goal-id",
            "G1",
            "--rationale",
            "Initial roadmap milestone G1",
        ).returncode
        == 0
    )
    init_g1 = _proto(host, "init-goal", "--from-json", str(g1_spec), "--acceptance-mode", "bootstrap", "--unlock")
    assert init_g1.returncode == 0, init_g1.stdout + init_g1.stderr
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore(forge): init Goal G1")
    _git(host, "push", "origin", "dev/auto-dev")

    # 1. Execute G1 tasks through real installed proto.py lock/unlock/check/verify-diff
    dec1 = json.loads(_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec1["project_action"] == "EXECUTE_SLICE"
    assert dec1["next"]["task_id"] == "T000"

    # Complete T000
    assert _proto(host, "lock", "--owner", "worker-g1-t000", "--task-id", "T000").returncode == 0
    tasks_p = host / ".agents/current/TASKS.yaml"
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE", 1), encoding="utf-8")
    assert _proto(host, "run-verify", "--task-id", "T000").returncode == 0
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: complete T000")
    _git(host, "push", "origin", "dev/auto-dev")

    # Implement T010 -> IN_REVIEW
    assert _proto(host, "lock", "--owner", "worker-g1-impl", "--task-id", "T010").returncode == 0
    claimed_epoch = json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))["fencing_token"]
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "chore(forge): claim T010 in bounded turn")
    (host / "app.py").write_text("print('HELLO_V1')\n", encoding="utf-8")
    (host / "tests").mkdir(exist_ok=True)
    (host / "tests/test_app.py").write_text("# contract: G1-C1\ndef test_v1():\n    assert True\n", encoding="utf-8")
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: IN_REVIEW", 1), encoding="utf-8")
    _append_progress(
        host,
        {
            "ts": "2026-12-09T10:00:00Z",
            "node": "worker-g1-impl",
            "epoch": claimed_epoch,
            "task_id": "T010",
            "action": "implement",
            "commit": _git(host, "rev-parse", "HEAD").stdout.strip()[:12],
            "verify_exit": 0,
            "summary": "implement greeting CLI",
        },
    )
    assert _proto(host, "run-verify", "--task-id", "T010").returncode == 0
    assert _proto(host, "check").returncode == 0
    assert _proto(host, "verify-diff", "--base-ref", "HEAD", "--task-id", "T010", "--strict-scope").returncode == 0
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".")
    _git(host, "commit", "-m", "feat: implement G1 greeting CLI")
    _git(host, "push", "origin", "dev/auto-dev")

    # Independent REVIEW of T010 -> DONE, plus T998 -> DONE
    assert _proto(host, "lock", "--owner", "reviewer-g1", "--task-id", "T010").returncode == 0
    tasks_p.write_text(
        tasks_p.read_text(encoding="utf-8")
        .replace("status: IN_REVIEW", "status: DONE", 1)
        .replace("status: TODO", "status: DONE", 1),
        encoding="utf-8",
    )
    assert _proto(host, "run-verify", "--task-id", "T010").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: review T010 and close T998")
    _git(host, "push", "origin", "dev/auto-dev")

    # Candidate commit for T999 release verification
    candidate_sha = _git(host, "rev-parse", "HEAD").stdout.strip()
    assert _proto(host, "lock", "--owner", "verifier-g1", "--task-id", "T999").returncode == 0
    _write_release_receipt(
        host,
        goal_id="G1",
        obligation_id="G1-C1",
        candidate=candidate_sha,
        producer="worker-g1-impl",
        verifier="verifier-g1",
        artifact_body="HELLO_V1\n",
    )
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE"), encoding="utf-8")
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: verify G1 release receipt")
    _git(host, "push", "origin", "dev/auto-dev")

    # Verify release gate & READY_TO_RELEASE
    chk_rel = _proto(host, "check", "--require-release")
    assert chk_rel.returncode == 0, chk_rel.stdout + chk_rel.stderr
    dec_rel = json.loads(_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_rel["project_action"] == "RELEASE_OR_RECOVER"
    assert dec_rel["next"]["decision"] == "READY_TO_RELEASE"

    # Transition lock to completed (preserving fencing_token)
    lock_p = host / ".agents/lock.json"
    lock_obj = json.loads(lock_p.read_text(encoding="utf-8"))
    token_before_archive = lock_obj["fencing_token"]
    lock_obj["status"] = "completed"
    lock_p.write_text(json.dumps(lock_obj, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "chore(forge): mark G1 completed")
    _git(host, "push", "origin", "dev/auto-dev")

    # 2. Under single bounded_continuous authorization -> ROLLOVER_ARCHIVE_AND_TRIAGE
    dec_roll = json.loads(_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_roll["project_action"] == "ROLLOVER_ARCHIVE_AND_TRIAGE"

    # Archive G1 via installed proto.py archive and verify intact history + fencing_token + project-state.json
    arch = _proto(host, "archive")
    assert arch.returncode == 0, arch.stdout + arch.stderr
    assert (host / ".agents/archive/G1/GOAL.md").is_file()
    assert (host / ".agents/archive/G1/TASKS.yaml").is_file()
    assert (host / ".agents/archive/G1/RELEASE.json").is_file()
    assert (host / ".agents/archive/G1/ACCEPTANCE.json").is_file()
    assert json.loads(lock_p.read_text(encoding="utf-8"))["fencing_token"] == token_before_archive
    pstate = json.loads((host / ".agents/project-state.json").read_text(encoding="utf-8"))
    assert pstate["last_completed_goal"] == "G1"
    assert pstate["last_archived_goal"] == "G1"
    assert _proto(host, "verify-diff", "--base-ref", "HEAD").returncode == 0
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore(forge): archive G1")
    _git(host, "push", "origin", "dev/auto-dev")

    # 3. Idle wait: dormant with zero qualifying work -> WAIT_FOR_WORK and forge-loop exits 0 cleanly without spawning harness
    dec_idle = json.loads(_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_idle["project_action"] == "WAIT_FOR_WORK"
    loop_idle = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--sleep", "0", "--max-rounds", "3"],
        cwd=host,
        env=_clean_env({"FORGE_HARNESS_CMD": "exit 99"}),
        capture_output=True,
        text=True,
    )
    assert loop_idle.returncode == 0, loop_idle.stdout + loop_idle.stderr
    assert "WAIT_FOR_WORK" in loop_idle.stdout

    # 4. Triage qualifying roadmap input -> TRIAGE_AND_INIT_GOAL -> initialize G2 -> EXECUTE_SLICE
    tr = _proto(
        host,
        "triage-input",
        "--source-id",
        "roadmap#phase-2",
        "--source-type",
        "roadmap",
        "--revision",
        "r1",
        "--disposition",
        "queued_next",
        "--rationale",
        "Next milestone after G1 delivery",
    )
    assert tr.returncode == 0, tr.stdout + tr.stderr
    dec_triage = json.loads(_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_triage["project_action"] == "TRIAGE_AND_INIT_GOAL"
    assert "roadmap#phase-2" in dec_triage["queued_sources"]

    g2_spec = tmp_path / "g2_spec.json"
    g2_spec.write_text(
        json.dumps(
            {
                "goal_id": "G2",
                "title": "Add JSON output mode",
                "clauses": [{"id": "G2-C1", "text": "CLI supports --json flag"}],
                "tasks": [
                    {
                        "id": "T010",
                        "title": "Add --json flag",
                        "clauses": ["G2-C1"],
                        "write_scope": ["app.py"],
                        "verify_cmd": "python3 app.py",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    init_g2 = _proto(host, "init-goal", "--from-json", str(g2_spec), "--acceptance-mode", "bootstrap", "--unlock")
    assert init_g2.returncode == 0, init_g2.stdout + init_g2.stderr
    assert _proto(host, "check").returncode == 0
    dec_g2 = json.loads(_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_g2["project_action"] == "EXECUTE_SLICE"
    assert dec_g2["next"]["task_id"] == "T000"
    assert "goal_id: G2" in (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    # G1 archive remains untouched alongside active G2
    assert (host / ".agents/archive/G1/RELEASE.json").is_file()


# contract: F1-C2
# contract: F3-C2
# contract: F1-C5
# contract: F3-C5
def test_e2e_bounded_autonomy_revocation_precedence_and_policy_tamper_protection(tmp_path: Path) -> None:
    """Deterministic mechanism test: explicit_stop / authorization_revoked immediately stop project-decide, lock, init-goal, dispatch, and forge-loop; project_policy is tamper-protected."""
    host = tmp_path / "host-revocation"
    _install_host(
        host,
        policy={
            "mode": "bounded_continuous",
            "authorization_ref": "AUTH-REV-01",
            "allowed_sources": ["github_issue"],
            "explicit_stop": False,
            "authorization_revoked": False,
        },
    )

    # Seed active claimable task T101 and a queued external source
    (host / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Normal task\n    status: TODO\n    depends_on: []\n    write_scope: [src/**]\n",
        encoding="utf-8",
    )
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    assert (
        _proto(
            host,
            "triage-input",
            "--source-id",
            "gh#501",
            "--source-type",
            "github_issue",
            "--revision",
            "v1",
            "--disposition",
            "queued_next",
        ).returncode
        == 0
    )
    _git(host, "add", ".")
    _git(host, "commit", "-m", "chore: seed active G1 and queued issue")

    # Baseline authorized state -> EXECUTE_SLICE and DISPATCH
    assert json.loads(_proto(host, "project-decide", "--json", check=True).stdout)["project_action"] == "EXECUTE_SLICE"
    assert json.loads(_proto(host, "dispatch", "--owner", "coord", "--json", check=True).stdout)["action"] == "DISPATCH"

    # Test both explicit_stop and authorization_revoked flags
    cfg_path = host / ".agents/config.json"
    spec_file = tmp_path / "blocked_g2.json"
    spec_file.write_text(
        json.dumps(
            {
                "goal_id": "G2",
                "title": "Blocked Goal",
                "clauses": [{"id": "G2-C1", "text": "Must not initialize while revoked"}],
                "tasks": [{"id": "T010", "title": "Blocked task", "clauses": ["G2-C1"], "verify_cmd": "true"}],
            }
        ),
        encoding="utf-8",
    )

    for flag in ("explicit_stop", "authorization_revoked"):
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["project_policy"]["explicit_stop"] = flag == "explicit_stop"
        cfg["project_policy"]["authorization_revoked"] = flag == "authorization_revoked"
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

        # 1. project-decide immediately stops even with pending tasks and pending_inputs_count
        pd = json.loads(_proto(host, "project-decide", "--pending-inputs-count", "3", "--json", check=True).stdout)
        assert pd["project_action"] == "STOP_REVOKED"
        assert flag in pd["reason"]

        # 2. lock is refused
        lk = _proto(host, "lock", "--owner", "worker-1", "--task-id", "T101")
        assert lk.returncode == 1

        # 3. dispatch returns STOP / STOP_REVOKED
        dp = json.loads(_proto(host, "dispatch", "--owner", "coord", "--json", check=True).stdout)
        assert dp["action"] == "STOP"
        assert dp["decision"] == "STOP_REVOKED"
        assert flag in dp["reason"]

        # 4. forge-loop.sh stops cleanly without invoking harness
        fl = subprocess.run(
            ["sh", ".agents/scripts/forge-loop.sh", "--sleep", "0", "--max-rounds", "2"],
            cwd=host,
            env=_clean_env({"FORGE_HARNESS_CMD": "exit 99"}),
            capture_output=True,
            text=True,
        )
        assert fl.returncode == 0, fl.stdout + fl.stderr
        assert "STOP_REVOKED" in fl.stdout

        # 5. init-goal is refused even when dormant
        saved_tasks = (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
        saved_lock = (host / ".agents/lock.json").read_text(encoding="utf-8")
        (host / ".agents/current/TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
        (host / ".agents/lock.json").write_text(
            json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""}) + "\n",
            encoding="utf-8",
        )
        ig = _proto(host, "init-goal", "--from-json", str(spec_file))
        assert ig.returncode == 1
        assert "STOP_REVOKED" in ig.stdout
        (host / ".agents/current/TASKS.yaml").write_text(saved_tasks, encoding="utf-8")
        (host / ".agents/lock.json").write_text(saved_lock, encoding="utf-8")

    # Restore clean policy and verify tamper protection on project_policy (.agents/config.json) and .agents/project-state.json
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["project_policy"]["explicit_stop"] = False
    cfg["project_policy"]["authorization_revoked"] = False
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".agents/config.json")
    _git(host, "commit", "--allow-empty", "-m", "chore: restore authorized policy")

    # Ordinary task T101 attempting to tamper with project_policy -> blocked by verify-diff --strict-scope
    tampered_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    tampered_cfg["project_policy"]["allowed_sources"].append("untrusted_everything")
    cfg_path.write_text(json.dumps(tampered_cfg, indent=2) + "\n", encoding="utf-8")
    vd_cfg = _proto(host, "verify-diff", "--base-ref", "HEAD", "--task-id", "T101", "--strict-scope")
    assert vd_cfg.returncode == 1
    assert ".agents/config.json" in (vd_cfg.stdout + vd_cfg.stderr)
    _git(host, "checkout", "--", ".agents/config.json")

    # Ordinary task T101 attempting to tamper with .agents/project-state.json -> blocked by verify-diff --strict-scope
    ps_path = host / ".agents/project-state.json"
    ps = json.loads(ps_path.read_text(encoding="utf-8"))
    ps["last_completed_goal"] = "TAMPERED"
    ps_path.write_text(json.dumps(ps, indent=2) + "\n", encoding="utf-8")
    vd_ps = _proto(host, "verify-diff", "--base-ref", "HEAD", "--task-id", "T101", "--strict-scope")
    assert vd_ps.returncode == 1
    assert ".agents/project-state.json" in (vd_ps.stdout + vd_ps.stderr)


# contract: F1-C3
# contract: F3-C3
# contract: F1-C4
# contract: F3-C4
def test_e2e_multi_source_feedback_triage_dedup_reopen_and_writeback_retry(tmp_path: Path) -> None:
    """Deterministic mechanism test: multi-source feedback ingestion rejects untrusted sources, deduplicates same revisions, reopens new revisions, and retries writebacks idempotently."""
    host = tmp_path / "host-feedback"
    _install_host(
        host,
        policy={
            "mode": "bounded_continuous",
            "authorization_ref": "AUTH-FB-01",
            "allowed_sources": ["github_issue", "pr_review", "roadmap"],
        },
    )
    (host / ".agents/current/TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 1, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )

    # 1. Disallowed/untrusted source type is rejected and does not queue work
    bad_src = _proto(
        host,
        "triage-input",
        "--source-id",
        "webhook#999",
        "--source-type",
        "untrusted_webhook",
        "--revision",
        "r1",
        "--disposition",
        "queued_next",
    )
    assert bad_src.returncode == 1
    assert json.loads(_proto(host, "project-decide", "--json", check=True).stdout)["project_action"] == "WAIT_FOR_WORK"

    # 2. Multi-source ingestion (github_issue + pr_review + roadmap)
    assert (
        _proto(
            host,
            "triage-input",
            "--source-id",
            "gh#77",
            "--source-type",
            "github_issue",
            "--revision",
            "rev1",
            "--disposition",
            "queued_next",
            "--source-ref",
            "https://github.com/example/app/issues/77",
            "--rationale",
            "Verified crash on empty payload",
        ).returncode
        == 0
    )
    assert (
        _proto(
            host,
            "triage-input",
            "--source-id",
            "pr#12",
            "--source-type",
            "pr_review",
            "--revision",
            "rev1",
            "--disposition",
            "rejected_invalid",
            "--rationale",
            "Unable to reproduce on rev1",
        ).returncode
        == 0
    )

    # 3. Deduplication of identical (source_id, revision, disposition)
    state_before = json.loads((host / ".agents/project-state.json").read_text(encoding="utf-8"))
    dup = _proto(
        host,
        "triage-input",
        "--source-id",
        "gh#77",
        "--source-type",
        "github_issue",
        "--revision",
        "rev1",
        "--disposition",
        "queued_next",
    )
    assert dup.returncode == 0
    state_after = json.loads((host / ".agents/project-state.json").read_text(encoding="utf-8"))
    assert state_after == state_before

    # 4. New revision re-opens previously rejected external review feedback
    reopen = _proto(
        host,
        "triage-input",
        "--source-id",
        "pr#12",
        "--source-type",
        "pr_review",
        "--revision",
        "rev2",
        "--disposition",
        "queued_next",
        "--rationale",
        "Concrete failing test attached in rev2",
    )
    assert reopen.returncode == 0
    dec = json.loads(_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec["project_action"] == "TRIAGE_AND_INIT_GOAL"
    assert set(dec["queued_sources"]) == {"gh#77", "pr#12"}

    # 5. Idempotent record-writeback retry semantics: failed writeback takes precedence as RETRY_WRITEBACK
    wb_fail = _proto(
        host,
        "record-writeback",
        "--id",
        "wb-gh-77",
        "--source-id",
        "gh#77",
        "--goal-id",
        "G1",
        "--candidate",
        "a" * 40,
        "--delivery-state",
        "released",
        "--status",
        "failed",
        "--error",
        "503 transient API outage",
    )
    assert wb_fail.returncode == 0, wb_fail.stdout + wb_fail.stderr
    dec_wb = json.loads(_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_wb["project_action"] == "RETRY_WRITEBACK"
    assert dec_wb["pending_writebacks"] == ["wb-gh-77"]

    # forge-loop.sh --dry-run routes RETRY_WRITEBACK to writeback retry without re-developing
    dry_wb = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--dry-run", "--owner", "wb-worker"],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert dry_wb.returncode == 0, dry_wb.stderr
    assert "RETRY_WRITEBACK" in dry_wb.stdout

    # Successful retry updates the same writeback record idempotently (attempts == 2, no duplicate)
    wb_ok = _proto(
        host,
        "record-writeback",
        "--id",
        "wb-gh-77",
        "--source-id",
        "gh#77",
        "--goal-id",
        "G1",
        "--candidate",
        "a" * 40,
        "--delivery-state",
        "released",
        "--status",
        "completed",
    )
    assert wb_ok.returncode == 0
    pstate = json.loads((host / ".agents/project-state.json").read_text(encoding="utf-8"))
    assert len(pstate["pending_writebacks"]) == 1
    assert pstate["pending_writebacks"][0]["status"] == "completed"
    assert pstate["pending_writebacks"][0]["attempts"] == 2
    assert json.loads(_proto(host, "project-decide", "--json", check=True).stdout)["project_action"] == "TRIAGE_AND_INIT_GOAL"


# contract: F1-C3
# contract: F3-C3
# contract: F1-C4
# contract: F3-C4
def test_e2e_independent_review_defect_blocking_rework_and_verified_release(tmp_path: Path) -> None:
    """Deterministic mechanism test: independent review defect blocks release/completion, drives rework remediation, and enforces producer != verifier in RELEASE.json."""
    host = tmp_path / "host-review-release"
    _install_host(host)

    (host / ".agents/current/GOAL.md").write_text(
        "# Goal G1: Reliable Calculator\n\n## Acceptance Clauses\n\n- **G1-C1**: add(2, 3) returns 5\n",
        encoding="utf-8",
    )
    baseline = {
        "schema_version": 1,
        "goal_id": "G1",
        "obligations": {
            "G1-C1": {
                "criterion": "add(2, 3) returns 5",
                "applicability": "REQUIRED",
                "environment": "TARGET",
                "independent": True,
            }
        },
    }
    (host / ".agents/current/ACCEPTANCE.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    tasks_yaml = """goal_id: G1
tasks:
  - id: T010
    title: Implement add function
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    write_scope:
      - app.py
  - id: T999
    title: Independent release verification
    status: TODO
    depends_on: [T010]
    fail_count: 0
    review_rounds: 0
"""
    (host / ".agents/current/TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    (host / ".agents/lock.json").write_text(json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 0, "heartbeat_at": "", "expire_at": ""}, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "chore: seed G1 with independent acceptance obligation")

    # 1. Producer implements buggy code -> IN_REVIEW
    disp_impl = json.loads(_proto(host, "dispatch", "--owner", "coord", "--json", check=True).stdout)
    assert disp_impl["mode"] == "IMPLEMENT"
    producer_owner = disp_impl["worker_owner"]
    assert _proto(host, "lock", "--owner", producer_owner, "--task-id", "T010").returncode == 0
    (host / "app.py").write_text("def add(a, b):\n    return a - b  # defect\nprint(add(2, 3))\n", encoding="utf-8")
    tasks_p = host / ".agents/current/TASKS.yaml"
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: IN_REVIEW", 1), encoding="utf-8")
    _append_progress(
        host,
        {
            "ts": "2026-12-09T11:00:00Z",
            "node": producer_owner,
            "epoch": 1,
            "task_id": "T010",
            "action": "implement",
            "commit": _git(host, "rev-parse", "HEAD").stdout.strip()[:12],
            "verify_exit": 0,
            "summary": "initial add implementation",
        },
    )
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".")
    _git(host, "commit", "-m", "feat: initial add implementation")

    # 2. Independent reviewer rejects defect -> returns T010 to TODO with review_rounds: 1
    disp_rev1 = json.loads(_proto(host, "dispatch", "--owner", "coord", "--json", check=True).stdout)
    assert disp_rev1["mode"] == "REVIEW"
    reviewer1 = disp_rev1["worker_owner"]
    assert reviewer1 != producer_owner
    assert _proto(host, "lock", "--owner", reviewer1, "--task-id", "T010").returncode == 0
    tasks_p.write_text(
        tasks_p.read_text(encoding="utf-8")
        .replace("status: IN_REVIEW", "status: TODO", 1)
        .replace("review_rounds: 0", "review_rounds: 1", 1),
        encoding="utf-8",
    )
    _append_progress(
        host,
        {
            "ts": "2026-12-09T11:05:00Z",
            "node": reviewer1,
            "epoch": 2,
            "task_id": "T010",
            "action": "review_reject",
            "commit": _git(host, "rev-parse", "HEAD").stdout.strip(),
            "verify_exit": 1,
            "summary": "Defect: add(2, 3) returned -1 instead of 5",
        },
    )
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: reject T010 defect")

    # Defect MUST block release and normal archival
    assert _proto(host, "check", "--require-release").returncode == 1
    assert _proto(host, "archive").returncode == 1
    nxt_after_reject = json.loads(_proto(host, "next", "--json", check=True).stdout)
    assert nxt_after_reject["decision"] == "CLAIM"
    assert nxt_after_reject["mode"] == "REWORK"
    assert nxt_after_reject["task_id"] == "T010"

    # 3. Rework fixes the defect -> IN_REVIEW -> independent REVIEW passes -> DONE
    assert _proto(host, "lock", "--owner", "rework-worker", "--task-id", "T010").returncode == 0
    (host / "app.py").write_text("def add(a, b):\n    return a + b\nprint(add(2, 3))\n", encoding="utf-8")
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: IN_REVIEW", 1), encoding="utf-8")
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".")
    _git(host, "commit", "-m", "fix: correct add(a, b) arithmetic")

    assert _proto(host, "lock", "--owner", "reviewer-2", "--task-id", "T010").returncode == 0
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: IN_REVIEW", "status: DONE", 1), encoding="utf-8")
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: pass T010 review after fix")

    candidate = _git(host, "rev-parse", "HEAD").stdout.strip()
    out = subprocess.check_output([sys.executable, "app.py"], cwd=host, text=True)
    assert out.strip() == "5"

    # 4. Self-verification (producer == verifier) and corrupted SHA-256 MUST fail check --require-release
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE"), encoding="utf-8")
    _write_release_receipt(
        host,
        goal_id="G1",
        obligation_id="G1-C1",
        candidate=candidate,
        producer="rework-worker",
        verifier="rework-worker",
        artifact_body=out,
    )
    self_chk = _proto(host, "check", "--require-release")
    assert self_chk.returncode == 1
    assert "distinct producer and verifier" in (self_chk.stdout + self_chk.stderr)

    _write_release_receipt(
        host,
        goal_id="G1",
        obligation_id="G1-C1",
        candidate=candidate,
        producer="rework-worker",
        verifier="independent-qa",
        artifact_body=out,
        corrupt_sha=True,
    )
    bad_sha_chk = _proto(host, "check", "--require-release")
    assert bad_sha_chk.returncode == 1

    # 5. Valid independent verification (producer != verifier, OBSERVED/PASS, real SHA-256) passes & unlocks READY_TO_RELEASE
    prog_p = host / ".agents/current/PROGRESS.jsonl"
    prog_p.write_text(
        prog_p.read_text(encoding="utf-8")
        + json.dumps(
            {
                "ts": "2026-12-22T00:00:00Z",
                "node": "independent-qa",
                "epoch": 3,
                "task_id": "T010",
                "action": "review_pass",
                "commit": candidate[:12],
                "verify_exit": 0,
                "summary": "Verified fix",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    _write_release_receipt(
        host,
        goal_id="G1",
        obligation_id="G1-C1",
        candidate=candidate,
        producer="rework-worker",
        verifier="independent-qa",
        artifact_body=out,
    )
    ok_chk = _proto(host, "check", "--require-release")
    assert ok_chk.returncode == 0, ok_chk.stdout + ok_chk.stderr
    assert json.loads(_proto(host, "next", "--json", check=True).stdout)["decision"] == "READY_TO_RELEASE"


# contract: F1-C1
# contract: F3-C1
# contract: F1-C2
# contract: F3-C2
# contract: F1-C5
# contract: F3-C5
def test_e2e_holistic_cognition_recovery_and_context_switch_intent_retention(tmp_path: Path) -> None:
    """Deterministic mechanism test: installed runtime docs & dispatch packets preserve Project/Goal/Task orientation, 4-axis impact checks, and intent retention across worker switches."""
    host = tmp_path / "host-cognition"
    _install_host(
        host,
        policy={
            "mode": "bounded_continuous",
            "authorization_ref": "AUTH-COG-01",
            "allowed_sources": ["github_issue"],
        },
    )

    # 1. Verify installed runtime cognitive docs preserve Project/Goal/Task orientation, non-authoritative HANDOFF, and 4-axis impact checks
    protocol_text = (host / ".agents/PROTOCOL.md").read_text(encoding="utf-8")
    skill_text = (host / ".agents/skills/autodev-protocol/SKILL.md").read_text(encoding="utf-8")
    templates_text = (host / ".agents/TEMPLATES.md").read_text(encoding="utf-8")
    release_text = (host / ".agents/RELEASE-ACCEPTANCE.md").read_text(encoding="utf-8")

    for tok in ("HANDOFF.md", "不具权威性", "局部", "纵向", "横向", "全局", "project-decide"):
        assert tok in protocol_text, f"Missing {tok!r} in installed PROTOCOL.md"
    for tok in ("non-authoritative", "local", "vertical", "horizontal", "global", "project-decide", "STOP_REVOKED"):
        assert tok in skill_text, f"Missing {tok!r} in installed SKILL.md"
    for tok in ("project-decide", "HANDOFF.md", "Authority Refs"):
        assert tok in templates_text, f"Missing {tok!r} in installed TEMPLATES.md"
    assert "OBSERVED" in release_text and "PASS" in release_text

    # 2. Seed authoritative project spec + Goal with Authority Refs + multi-task plan
    (host / "docs").mkdir(exist_ok=True)
    (host / "docs/spec.md").write_text("# Product Spec\nOriginal obligation: preserve backward compatibility.\n", encoding="utf-8")
    (host / ".agents/current/GOAL.md").write_text(
        "# Goal G1: Preserve API Compatibility\n\n## Authority Refs\n\n- [Product Spec](../../docs/spec.md)\n\n"
        "## Acceptance Clauses\n\n- **G1-C1**: Backward-compatible response format\n",
        encoding="utf-8",
    )
    (host / ".agents/current/TASKS.yaml").write_text(
        """goal_id: G1
tasks:
  - id: T010
    title: Implement v1 adapter
    status: TODO
    depends_on: []
    context_files:
      - docs/spec.md
    write_scope:
      - src/adapter.py
  - id: T020
    title: Add compatibility tests
    status: TODO
    depends_on: [T010]
    context_files:
      - docs/spec.md
    write_scope:
      - tests/test_compat.py
""",
        encoding="utf-8",
    )
    (host / "tests").mkdir(exist_ok=True)
    (host / "tests/test_compat.py").write_text("# contract: G1-C1\ndef test_compat():\n    assert True\n", encoding="utf-8")
    (host / ".agents/lock.json").write_text(json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 0, "heartbeat_at": "", "expire_at": ""}, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "chore: seed authoritative spec and G1")

    # 3. Context-switch across fresh workers via dispatch: distinct worker_owner, exact epoch/task, single-slice isolation
    d1 = json.loads(_proto(host, "dispatch", "--owner", "coord", "--json", check=True).stdout)
    assert d1["action"] == "DISPATCH"
    assert d1["task_id"] == "T010"
    assert d1["mode"] == "IMPLEMENT"
    assert ".agents/skills/autodev-protocol/SKILL.md" in d1["worker_prompt"]
    assert "Do NOT claim a second task" in d1["worker_prompt"]

    # Complete T010 through implement + review
    assert _proto(host, "lock", "--owner", d1["worker_owner"], "--task-id", "T010").returncode == 0
    (host / "src").mkdir(exist_ok=True)
    (host / "src/adapter.py").write_text("COMPAT = True\n", encoding="utf-8")
    tp = host / ".agents/current/TASKS.yaml"
    tp.write_text(tp.read_text(encoding="utf-8").replace("status: TODO", "status: IN_REVIEW", 1), encoding="utf-8")
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".")
    _git(host, "commit", "-m", "feat: implement v1 adapter")

    d2 = json.loads(_proto(host, "dispatch", "--owner", "coord", "--json", check=True).stdout)
    assert d2["mode"] == "REVIEW"
    assert d2["task_id"] == "T010"
    assert d2["worker_owner"] != d1["worker_owner"]

    assert _proto(host, "lock", "--owner", d2["worker_owner"], "--task-id", "T010").returncode == 0
    tp.write_text(tp.read_text(encoding="utf-8").replace("status: IN_REVIEW", "status: DONE", 1), encoding="utf-8")
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: review T010 pass")

    # Fresh worker for T020 inherits exact Goal orientation
    d3 = json.loads(_proto(host, "dispatch", "--owner", "coord", "--json", check=True).stdout)
    assert d3["mode"] == "IMPLEMENT"
    assert d3["task_id"] == "T020"
    assert d3["worker_owner"] not in {d1["worker_owner"], d2["worker_owner"]}

    # 4. Untrusted external input cannot silently hijack original GOAL.md obligations
    orig_goal = (host / ".agents/current/GOAL.md").read_text(encoding="utf-8")
    assert (
        _proto(
            host,
            "triage-input",
            "--source-id",
            "gh#999",
            "--source-type",
            "github_issue",
            "--revision",
            "r1",
            "--disposition",
            "rejected_invalid",
            "--rationale",
            "Conflicts with authoritative backward compatibility spec",
        ).returncode
        == 0
    )
    assert (host / ".agents/current/GOAL.md").read_text(encoding="utf-8") == orig_goal

    # Direct attempt by ordinary task T020 to silently rewrite protected GOAL.md is blocked by verify-diff
    (host / ".agents/current/GOAL.md").write_text("# Hijacked Goal\n- **G1-C1**: Drop compatibility\n", encoding="utf-8")
    vd_hijack = _proto(host, "verify-diff", "--base-ref", "HEAD", "--task-id", "T020", "--strict-scope")
    assert vd_hijack.returncode == 1
    assert ".agents/current/GOAL.md" in (vd_hijack.stdout + vd_hijack.stderr)
    _git(host, "checkout", "--", ".agents/current/GOAL.md")

    # Installed init.sh and hygiene_check.py --strict-contracts pass cleanly in the isolated host
    init_res = subprocess.run(["sh", ".agents/scripts/init.sh"], cwd=host, env=_clean_env(), capture_output=True, text=True)
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr
    hyg_res = subprocess.run(
        [sys.executable, ".agents/scripts/hygiene_check.py", "--strict-contracts"],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert hyg_res.returncode == 0, hyg_res.stdout + hyg_res.stderr


# contract: F1-C6
# contract: F3-C6
def test_e2e_clean_host_install_v022_upgrade_and_staged_failure_rollback(tmp_path: Path) -> None:
    """Deterministic mechanism test: clean host install (zero internal leakage + forge-install.json), v0.2.2 -> v0.3.0 upgrade preserving host state, and rollback on staged failure."""
    # Part A: Clean host install from runtime/
    clean_host = tmp_path / "clean-host"
    _install_host(clean_host, extra_args=["--require-sha"])

    ident = json.loads((clean_host / ".agents/forge-install.json").read_text(encoding="utf-8"))
    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    head_sha = _git(REPO_ROOT, "rev-parse", "HEAD").stdout.strip().lower()
    expected_version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()

    assert ident["schema_version"] == 1
    assert ident["version"] == expected_version
    assert ident["commit_sha"] == head_sha
    assert set(ident["assets"].keys()) == {item["dst"] for item in manifest["runtime_assets"]}
    for rel, digest in ident["assets"].items():
        assert hashlib.sha256((clean_host / rel).read_bytes()).hexdigest() == digest

    for forbidden in ("docs/research", "tests", ".agents/archive", ".agents/controller-version.json", "VERSION", "CHANGELOG.md"):
        assert not (clean_host / forbidden).exists(), f"Internal Forge path leaked into clean host: {forbidden}"
    assert _proto(clean_host, "check").returncode == 0
    assert subprocess.run(["sh", ".agents/scripts/init.sh"], cwd=clean_host, env=_clean_env(), capture_output=True).returncode == 0

    # Part B: v0.2.2 -> v0.3.0 upgrade preserving host Goal, archive, config, PLAYBOOK, and lock
    v022_host = tmp_path / "v022-host"
    v022_host.mkdir()
    _git(v022_host, "init", "-b", "main")
    _git(v022_host, "config", "user.name", "Host Dev")
    _git(v022_host, "config", "user.email", "host@example.com")
    (v022_host / ".agents/scripts").mkdir(parents=True)
    (v022_host / ".agents/current").mkdir(parents=True)
    (v022_host / ".agents/archive/G0").mkdir(parents=True)

    (v022_host / ".agents/PROTOCOL.md").write_text("# Forge v0.2.2 Protocol\n", encoding="utf-8")
    (v022_host / ".agents/scripts/proto.py").write_text("#!/usr/bin/env python3\nprint('v0.2.2')\n", encoding="utf-8")
    (v022_host / ".agents/CONNECTOR-ADAPTER.md").write_text("# Legacy v0.2.2 Connector\n", encoding="utf-8")

    preserved = {
        ".agents/config.json": json.dumps(
            {
                "schema_version": 1,
                "project_name": "LegacyHost",
                "default_branch": "main",
                "integration_branch": "dev/auto-dev",
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "AUTH-LEGACY-1",
                    "allowed_sources": ["roadmap", "github_issue"],
                },
            },
            indent=2,
        )
        + "\n",
        ".agents/PLAYBOOK.md": "# LegacyHost Playbook\n- Keep custom deployment steps\n",
        ".agents/lock.json": json.dumps(
            {"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 19, "expire_at": ""},
            indent=2,
        )
        + "\n",
        ".agents/current/GOAL.md": "# Goal G1\n- **G1-C1**: Existing host goal\n",
        ".agents/current/TASKS.yaml": "goal_id: G1\ntasks:\n  - id: T010\n    status: TODO\n    depends_on: []\n",
        ".agents/archive/G0/GOAL.md": "# Archived Goal G0\nDelivered under v0.2.2.\n",
    }
    for rel, body in preserved.items():
        (v022_host / rel).write_text(body, encoding="utf-8")
    _git(v022_host, "add", ".")
    _git(v022_host, "commit", "-m", "chore: seed v0.2.2 host")
    _git(v022_host, "checkout", "-b", "dev/auto-dev")

    up = subprocess.run(
        ["sh", str(INSTALL_SH), str(v022_host), "--source-dir", str(REPO_ROOT)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert up.returncode == 0, up.stdout + up.stderr
    assert not (v022_host / ".agents/CONNECTOR-ADAPTER.md").exists()
    assert (v022_host / ".agents/adapters/connector-3d.md").is_file()
    assert (v022_host / ".agents/forge-install.json").is_file()
    for rel, expected in preserved.items():
        assert (v022_host / rel).read_text(encoding="utf-8") == expected, f"Upgrade mutated host file: {rel}"
    # Upgraded host immediately supports v0.3.0 project-decide CLI
    pd_up = json.loads(_proto(v022_host, "project-decide", "--json", check=True).stdout)
    assert pd_up["project_action"] == "EXECUTE_SLICE"
    assert pd_up["next"]["task_id"] == "T010"

    # Part C: Simulated mid-swap staged failure rolls back cleanly without mixing versions
    rollback_host = tmp_path / "rollback-host"
    rollback_host.mkdir()
    (rollback_host / ".agents/scripts").mkdir(parents=True)
    (rollback_host / ".agents/current").mkdir(parents=True)
    pre_state = {
        ".agents/PROTOCOL.md": "# Old v0.2.2 Protocol\n",
        ".agents/RELEASE-ACCEPTANCE.md": "# Old Release Acceptance\n",
        ".agents/TEMPLATES.md": "# Old Templates\n",
        ".agents/scripts/proto.py": "#!/usr/bin/env python3\nprint('old')\n",
        ".agents/CONNECTOR-ADAPTER.md": "# Old Legacy Connector\n",
        ".agents/forge-install.json": json.dumps({"schema_version": 1, "version": "0.2.2"}) + "\n",
        ".agents/current/GOAL.md": "# Unchanged Goal\n",
    }
    for rel, body in pre_state.items():
        (rollback_host / rel).write_text(body, encoding="utf-8")

    fail_res = subprocess.run(
        ["sh", str(INSTALL_SH), str(rollback_host), "--source-dir", str(REPO_ROOT)],
        env=_clean_env({"FORGE_INSTALL_FAIL_AFTER_N_SWAPS": "3"}),
        capture_output=True,
        text=True,
    )
    assert fail_res.returncode != 0
    assert "rolled back" in fail_res.stderr.lower()
    for rel, expected in pre_state.items():
        assert (rollback_host / rel).read_text(encoding="utf-8") == expected, f"Rollback failed to restore: {rel}"
    assert not (rollback_host / ".agents/adapters/connector-3d.md").exists()
    assert not list(rollback_host.glob(".forge-install-stage-*"))
    assert shutil.which("python3") is not None


# contract: F2-C3
def test_mechanism_installed_host_manifest_alignment_dormant_wake_writeback_and_stop_recovery(tmp_path: Path) -> None:
    """Deterministic mechanism test (not real-Harness Agent acceptance): verify runtime/manifest.json 1-to-1 alignment, HEAD --require-sha install, dormant wake via dispatch --inputs-file, idempotent file-sink execute-writeback, and explicit_stop revocation + clean recovery."""
    # 1. Verify exact 1-to-1 alignment between runtime/ files, templates/ files, and runtime/manifest.json
    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    actual_runtime_files = {
        path.relative_to(REPO_ROOT).as_posix()
        for path in (REPO_ROOT / "runtime").rglob("*")
        if path.is_file()
        and path.name != "manifest.json"
        and "__pycache__" not in path.parts
        and path.suffix != ".pyc"
    }
    manifest_runtime_files = {item["src"] for item in manifest["runtime_assets"]}
    assert manifest_runtime_files == actual_runtime_files, (
        f"runtime/manifest.json mismatch: missing={sorted(actual_runtime_files - manifest_runtime_files)}, "
        f"stale={sorted(manifest_runtime_files - actual_runtime_files)}"
    )
    for item in manifest.get("init_templates", []):
        assert (REPO_ROOT / item["src"]).is_file(), f"Missing init_template source: {item['src']}"
    for group in ("with_ci", "with_auto_pr"):
        for item in manifest.get("optional_ci_templates", {}).get(group, []):
            assert (REPO_ROOT / item["src"]).is_file(), f"Missing optional_ci_templates.{group} source: {item['src']}"

    # 2. Install isolated host from candidate runtime/ via templates/install.sh --source-dir <repo> --ref HEAD --require-sha
    host = tmp_path / "host-f2-c3"
    _install_host(
        host,
        extra_args=["--ref", "HEAD", "--require-sha"],
        policy={
            "mode": "bounded_continuous",
            "authorization_ref": "AUTH-F2-C3-01",
            "allowed_sources": ["github_issue", "pr_review", "roadmap"],
            "explicit_stop": False,
            "authorization_revoked": False,
        },
    )

    ident = json.loads((host / ".agents/forge-install.json").read_text(encoding="utf-8"))
    head_sha = _git(REPO_ROOT, "rev-parse", "HEAD").stdout.strip().lower()
    assert ident["commit_sha"] == head_sha
    assert ident["source_ref"] == "HEAD"
    assert set(ident["assets"].keys()) == {item["dst"] for item in manifest["runtime_assets"]}

    # Enter dormant (halted) state with zero active tasks
    (host / ".agents/current/TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 5, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    _git(host, "add", ".agents/current/TASKS.yaml", ".agents/lock.json")
    _git(host, "commit", "-m", "chore: enter dormant state")

    # Baseline dormant without unseen external inputs -> STOP / WAIT_FOR_WORK
    dp_wait = json.loads(_proto(host, "dispatch", "--owner", "coord-f2", "--json", check=True).stdout)
    assert dp_wait["action"] == "STOP"
    assert dp_wait["project_action"] == "WAIT_FOR_WORK"

    # 3. Dormant automatic wake via proto.py dispatch --inputs-file <feed> when new external Issue/PR Review arrives
    feed_path = tmp_path / "external_feedback.json"
    feed_path.write_text(
        json.dumps(
            [
                {
                    "source_id": "issue:host/app#203",
                    "source_type": "github_issue",
                    "revision": "rev-1",
                    "source_ref": "https://github.com/host/app/issues/203",
                    "title": "Add healthcheck endpoint",
                },
                {
                    "source_id": "pr:host/app#44",
                    "source_type": "pr_review",
                    "revision": "rev-1",
                    "source_ref": "https://github.com/host/app/pull/44",
                    "title": "Tighten timeout handling",
                },
            ],
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    dp_wake = json.loads(
        _proto(host, "dispatch", "--owner", "coord-f2", "--inputs-file", str(feed_path), "--json", check=True).stdout
    )
    assert dp_wake["action"] == "DISPATCH"
    assert dp_wake["project_action"] == "TRIAGE_AND_INIT_GOAL"
    assert dp_wake["mode"] == "TRIAGE_AND_INIT_GOAL"
    assert "discover-inputs" in dp_wake["worker_prompt"]

    # 4. Real idempotent file-sink writeback via proto.py execute-writeback
    sink_file = tmp_path / "writeback_sink.jsonl"
    cand_sha = _git(host, "rev-parse", "HEAD").stdout.strip()
    wb1_res = _proto(
        host,
        "execute-writeback",
        "--id",
        "wb-f2-c3-203",
        "--source-id",
        "issue:host/app#203",
        "--source-ref",
        "https://github.com/host/app/issues/203",
        "--goal-id",
        "G1",
        "--candidate",
        cand_sha,
        "--delivery-state",
        "released",
        "--sink",
        str(sink_file),
        "--body",
        "Released candidate for issue #203",
        "--json",
    )
    assert wb1_res.returncode == 0, wb1_res.stdout + wb1_res.stderr
    wb1 = json.loads(wb1_res.stdout)
    assert wb1["status"] == "completed"
    assert wb1["skipped_already_completed"] is False
    assert wb1["attempts"] == 1
    sink_lines = [json.loads(line) for line in sink_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(sink_lines) == 1
    assert sink_lines[0]["wb_id"] == "wb-f2-c3-203"
    assert sink_lines[0]["candidate"] == cand_sha
    assert sink_lines[0]["delivery_state"] == "released"

    # Re-running execute-writeback with the same --id is idempotent (no duplicate sink entry)
    wb2_res = _proto(
        host,
        "execute-writeback",
        "--id",
        "wb-f2-c3-203",
        "--sink",
        str(sink_file),
        "--body",
        "Duplicate retry attempt",
        "--json",
    )
    assert wb2_res.returncode == 0, wb2_res.stdout + wb2_res.stderr
    wb2 = json.loads(wb2_res.stdout)
    assert wb2["status"] == "completed"
    assert wb2["skipped_already_completed"] is True
    assert wb2["attempts"] == 1
    assert len([ln for ln in sink_file.read_text(encoding="utf-8").splitlines() if ln.strip()]) == 1

    # 5. explicit_stop revocation (STOP_REVOKED) blocks dispatch & execute-writeback, and clearing it cleanly recovers
    cfg_path = host / ".agents/config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["project_policy"]["explicit_stop"] = True
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    dp_stopped = json.loads(
        _proto(host, "dispatch", "--owner", "coord-f2", "--inputs-file", str(feed_path), "--json", check=True).stdout
    )
    assert dp_stopped["action"] == "STOP"
    assert dp_stopped["decision"] == "STOP_REVOKED"
    assert dp_stopped["project_action"] == "STOP_REVOKED"
    assert "explicit_stop" in dp_stopped["reason"]

    wb_stopped = _proto(
        host,
        "execute-writeback",
        "--id",
        "wb-f2-c3-44",
        "--source-id",
        "pr:host/app#44",
        "--goal-id",
        "G1",
        "--candidate",
        cand_sha,
        "--delivery-state",
        "released",
        "--sink",
        str(sink_file),
        "--body",
        "Must be blocked while explicit_stop is set",
        "--json",
    )
    assert wb_stopped.returncode == 1
    assert "STOP_REVOKED" in wb_stopped.stdout

    # Clear explicit_stop -> clean recovery for both dispatch dormant wake and writeback execution
    cfg["project_policy"]["explicit_stop"] = False
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    dp_recovered = json.loads(
        _proto(host, "dispatch", "--owner", "coord-f2", "--inputs-file", str(feed_path), "--json", check=True).stdout
    )
    assert dp_recovered["action"] == "DISPATCH"
    assert dp_recovered["project_action"] == "TRIAGE_AND_INIT_GOAL"

    wb_recovered = _proto(
        host,
        "execute-writeback",
        "--id",
        "wb-f2-c3-44",
        "--source-id",
        "pr:host/app#44",
        "--goal-id",
        "G1",
        "--candidate",
        cand_sha,
        "--delivery-state",
        "released",
        "--sink",
        str(sink_file),
        "--body",
        "Recovered writeback for PR #44",
        "--json",
    )
    assert wb_recovered.returncode == 0, wb_recovered.stdout + wb_recovered.stderr
    wb_rec_json = json.loads(wb_recovered.stdout)
    assert wb_rec_json["status"] == "completed"
    assert wb_rec_json["attempts"] == 1
    assert len([ln for ln in sink_file.read_text(encoding="utf-8").splitlines() if ln.strip()]) == 2
