"""Forge v0.5.12 regression tests: hard evaluation-boundary & Host-Driver session isolation.

Closes the v0.5.11 field-report loopholes where a single-session Agent could:
1. Omit --owner (synthetic driver-eN-implement-T / driver-eM-review-T bypassing string equality),
2. Claim REVIEW with the same author as IMPLEMENT,
3. Self-approve REVIEW / T998 / T999 in host_driver mode with same_session or duplicate worker_session_id,
4. Receive full inline worker_prompt in host_driver mode without file-backed SubAgent handoff.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

FORGE_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = FORGE_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import auto_exec  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def _proto(cwd: Path, *args: str, env_extra: dict[str, str] | None = None) -> tuple[int, dict, str]:
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, str(cwd / ".agents" / "scripts" / "proto.py"), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=env,
    )
    out = proc.stdout.strip()
    data: dict = {}
    if out:
        try:
            data = json.loads(out)
        except ValueError:
            idx = out.find("{")
            if idx != -1:
                try:
                    data = json.loads(out[idx:])
                except ValueError:
                    data = {}
    return proc.returncode, data, out + ("\n" + proc.stderr.strip() if proc.stderr.strip() else "")


def _init_host_repo(tmp_path: Path) -> Path:
    host = tmp_path / "host-v0512"
    host.mkdir()
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Test")
    _git(host, "config", "user.email", "forge@test.local")
    (host / "README.md").write_text("# Host App\n", encoding="utf-8")
    (host / ".gitignore").write_text(".tmp/\n", encoding="utf-8")
    (host / "src").mkdir()
    (host / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (host / "src" / "check_app.py").write_text("import app\nassert app.VALUE == 2\n", encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "init")

    # Install Forge runtime from current workspace
    agents_dir = host / ".agents"
    shutil.copytree(FORGE_ROOT / "runtime" / "scripts", agents_dir / "scripts")
    shutil.copytree(FORGE_ROOT / "runtime" / "skills", agents_dir / "skills")
    (agents_dir / "config.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "integration_branch": "dev/auto-dev",
                "default_branch": "main",
                "effective_mode": "single_goal",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(host, "checkout", "-b", "dev/auto-dev")
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: install forge")

    spec = {
        "goal_id": "G10",
        "title": "Isolation Enforcement Goal",
        "authorization_ref": "user:g10",
        "clauses": [{"id": "G10-C1", "text": "app.py exports VALUE = 2"}],
        "tasks": [
            {
                "id": "T101",
                "title": "Update VALUE to 2",
                "write_scope": ["src/app.py"],
                "verify_cmd": "python3 src/check_app.py",
                "depends_on": [],
            },
            {
                "id": "T998",
                "title": "Goal convergence audit",
                "write_scope": [".agents/goals/G10/evidence/**"],
                "verify_cmd": "python3 src/check_app.py",
                "depends_on": ["T101"],
            },
        ],
    }
    spec_path = tmp_path / "g10.json"
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    rc, _, out = _proto(host, "init-goal", "--from-json", str(spec_path), "--acceptance-mode", "none", "--unlock")
    assert rc == 0, out
    goal_dir = host / ".agents" / "goals" / "G10"
    if not (goal_dir / "TASKS.yaml").is_file():
        goal_dir = host / ".agents" / "current"
    tasks_p = goal_dir / "TASKS.yaml"
    tasks_txt = tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE", 1)
    tasks_p.write_text(tasks_txt, encoding="utf-8")
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: init G10")
    return host


def test_canonical_base_owner_catches_synthetic_dispatch_suffix() -> None:
    """Synthetic -eN-implement-T / -eM-review-T owners from the same base must be detected as same logical owner."""
    assert auto_exec.canonical_base_owner("driver-e5-implement-t002") == "driver"
    assert auto_exec.canonical_base_owner("driver-e6-review-t002") == "driver"
    assert auto_exec.is_same_logical_owner("driver-e5-implement-t002", "driver-e6-review-t002") is True
    assert auto_exec.is_same_logical_owner("impl-alpha", "rev-beta") is False
    # forge-loop.py explicit fresh-subprocess eval owner remains distinct
    assert auto_exec.is_same_logical_owner("slot-1", "slot-1-eval-e6") is False


def test_host_driver_enforces_prelock_and_session_isolation_end_to_end(tmp_path: Path) -> None:
    """End-to-end proof that host_driver blocks anonymous owners, pre-lock self-review, same_session, and duplicate session IDs."""
    host = _init_host_repo(tmp_path)

    # 0. project-decide without CLI harness recommends driver-begin --host-driver
    clean_env = {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "FORGE_HARNESS_CMD": ""}
    rc_pd, pd, out_pd = _proto(host, "project-decide", "--json", env_extra=clean_env)
    assert rc_pd == 0, out_pd
    assert pd["runtime_resolution"]["control_plane"] == "host_driver"
    assert "driver-begin --host-driver" in pd["runtime_resolution"]["driver_command"]
    assert "driver-begin --host-driver" in pd["next_action"]["driver_command"]

    # 1. IMPLEMENT T101 via host_driver -> prompt written to file, inline prompt suppressed
    rc_b1, b1, out_b1 = _proto(
        host,
        "driver-begin",
        "--host-driver",
        "--driver-session-id",
        "drv-sess-main",
        "--owner",
        "impl-subagent-1",
        "--no-sync",
        "--no-push",
        "--json",
    )
    assert rc_b1 == 0, out_b1
    assert b1["ok"] is True
    assert b1["task_id"] == "T101"
    assert b1["host_driver"] is True
    assert b1["delegation_required"] is True
    assert b1["worker_prompt"] == ""
    prompt_file = host / b1["worker_prompt_file"]
    assert prompt_file.is_file()
    assert "T101" in prompt_file.read_text(encoding="utf-8")

    # Worker edits src/app.py and writes worker-result.json with worker_session_id
    (host / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    res_impl = dict(b1["result_template"])
    res_impl["summary"] = "Updated VALUE to 2"
    res_impl["isolation_mode"] = "fresh_subagent"
    res_impl["worker_session_id"] = "sub-sess-impl-01"
    (host / ".tmp" / "worker-result.json").write_text(json.dumps(res_impl, indent=2), encoding="utf-8")

    rc_s1, s1, out_s1 = _proto(host, "driver-settle", "--no-push", "--json")
    assert rc_s1 == 0, out_s1
    assert s1["ok"] is True

    # 2. REVIEW T101: omitting --owner (or --owner driver) is REJECTED BEFORE LOCKING
    head_before = _git(host, "rev-parse", "HEAD").stdout.strip()
    rc_anon, anon, out_anon = _proto(host, "driver-begin", "--host-driver", "--no-sync", "--no-push", "--json")
    assert rc_anon != 0, out_anon
    assert anon.get("error_code") == "INDEPENDENT_WORKER_OWNER_REQUIRED"
    assert _git(host, "rev-parse", "HEAD").stdout.strip() == head_before

    # 3. REVIEW T101: same owner as implementer is REJECTED BEFORE LOCKING
    rc_self, self_res, out_self = _proto(
        host,
        "driver-begin",
        "--host-driver",
        "--owner",
        "impl-subagent-1",
        "--no-sync",
        "--no-push",
        "--json",
    )
    assert rc_self != 0, out_self
    assert self_res.get("error_code") == "SELF_REVIEW_FORBIDDEN"
    assert _git(host, "rev-parse", "HEAD").stdout.strip() == head_before

    # 4. REVIEW T101: distinct owner acquires lock cleanly in host_driver mode
    rc_b2, b2, out_b2 = _proto(
        host,
        "driver-begin",
        "--host-driver",
        "--driver-session-id",
        "drv-sess-main",
        "--owner",
        "rev-subagent-1",
        "--no-sync",
        "--no-push",
        "--json",
    )
    assert rc_b2 == 0, out_b2
    assert b2["mode"] == "REVIEW"
    assert b2["session_policy"]["requires_fresh_independent_session"] is True
    assert b2["worker_prompt"] == ""
    assert (host / b2["worker_prompt_file"]).is_file()

    def _write_review(iso_mode: str | None, wsid: str | None) -> None:
        doc = dict(b2["result_template"])
        doc["verdict"] = "APPROVE"
        doc["required_obligations_passed"] = True
        doc["findings"] = []
        doc["summary"] = "Independent review passed"
        if iso_mode is None:
            doc.pop("isolation_mode", None)
        else:
            doc["isolation_mode"] = iso_mode
        if wsid is None:
            doc.pop("worker_session_id", None)
        else:
            doc["worker_session_id"] = wsid
        (host / ".tmp" / "worker-result.json").write_text(json.dumps(doc, indent=2), encoding="utf-8")

    # 4a. Missing isolation_mode & worker_session_id -> REJECTED
    _write_review(None, None)
    rc_bad1, bad1, _ = _proto(host, "driver-settle", "--no-push", "--json")
    assert rc_bad1 != 0
    assert any("FRESH_INDEPENDENT_SESSION_REQUIRED" in e for e in bad1.get("errors", []))
    assert any("MISSING_WORKER_SESSION_ID" in e for e in bad1.get("errors", []))

    # 4b. isolation_mode="same_session" -> REJECTED
    _write_review("same_session", "sub-sess-rev-99")
    rc_bad2, bad2, _ = _proto(host, "driver-settle", "--no-push", "--json")
    assert rc_bad2 != 0
    assert any("SAME_SESSION_EVALUATION_FORBIDDEN" in e for e in bad2.get("errors", []))

    # 4c. worker_session_id == driver_session_id -> REJECTED
    _write_review("fresh_subagent", "drv-sess-main")
    rc_bad3, bad3, _ = _proto(host, "driver-settle", "--no-push", "--json")
    assert rc_bad3 != 0
    assert any("DRIVER_SESSION_COLLISION" in e for e in bad3.get("errors", []))

    # 4d. worker_session_id == implementer's worker_session_id -> REJECTED
    _write_review("fresh_subagent", "sub-sess-impl-01")
    rc_bad4, bad4, _ = _proto(host, "driver-settle", "--no-push", "--json")
    assert rc_bad4 != 0
    assert any("SESSION_ISOLATION_VIOLATION" in e for e in bad4.get("errors", []))

    # 4e. Genuine fresh_subagent + unique worker_session_id -> ACCEPTED & persisted in PROGRESS.jsonl
    _write_review("fresh_subagent", "sub-sess-rev-02")
    rc_ok2, ok2, out_ok2 = _proto(host, "driver-settle", "--no-push", "--json")
    assert rc_ok2 == 0, out_ok2
    assert ok2["ok"] is True

    prog_file = host / ".agents" / "goals" / "G10" / "PROGRESS.jsonl"
    if not prog_file.is_file():
        prog_file = host / ".agents" / "current" / "PROGRESS.jsonl"
    prog_lines = [
        json.loads(line)
        for line in prog_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    rev_ev = next(ev for ev in prog_lines if ev.get("task_id") == "T101" and ev.get("action") == "review_pass")
    assert rev_ev["worker_session_id"] == "sub-sess-rev-02"
    assert rev_ev["isolation_mode"] == "fresh_subagent"

    # 5. T998 meta-task in host_driver mode also blocks duplicate worker_session_id from T101 implementer
    rc_b998, b998, out_b998 = _proto(
        host,
        "driver-begin",
        "--host-driver",
        "--driver-session-id",
        "drv-sess-main",
        "--owner",
        "audit-subagent-1",
        "--no-sync",
        "--no-push",
        "--json",
    )
    assert rc_b998 == 0, out_b998
    assert b998["task_id"] == "T998"

    t998_bad = dict(b998["result_template"])
    t998_bad["summary"] = "Convergence audit"
    t998_bad["isolation_mode"] = "fresh_subagent"
    t998_bad["worker_session_id"] = "sub-sess-impl-01"  # Collides with T101 implementer!
    (host / ".tmp" / "worker-result.json").write_text(json.dumps(t998_bad, indent=2), encoding="utf-8")
    rc_998_bad, d998_bad, _ = _proto(host, "driver-settle", "--no-push", "--json")
    assert rc_998_bad != 0
    assert any("SESSION_ISOLATION_VIOLATION" in e for e in d998_bad.get("errors", []))

    t998_ok = dict(t998_bad)
    t998_ok["worker_session_id"] = "sub-sess-audit-03"
    (host / ".tmp" / "worker-result.json").write_text(json.dumps(t998_ok, indent=2), encoding="utf-8")
    rc_998_ok, d998_ok, out_998_ok = _proto(host, "driver-settle", "--no-push", "--json")
    assert rc_998_ok == 0, out_998_ok
    assert d998_ok["ok"] is True
