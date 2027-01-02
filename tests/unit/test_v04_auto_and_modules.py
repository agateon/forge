"""Unit and contract tests for Forge v0.4.0 T401:
- F4-C6: Incremental modularization of runtime/scripts/proto.py into runtime/scripts/forge_lib/
         registered in runtime/manifest.json and installed/upgraded cleanly via templates/install.sh.
- F4-C2: Deterministic-first AUTO execution classification & runner (project-decide, dispatch,
         run-auto), post-worker progress verification (snapshot-state, verify-progress), and
         forge-loop.sh AUTO-first + NO_PROGRESS_EXIT_ZERO enforcement.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_PATH = REPO_ROOT / "runtime/scripts/proto.py"
FORGE_LIB_DIR = REPO_ROOT / "runtime/scripts/forge_lib"
INSTALL_SH = REPO_ROOT / "templates/install.sh"
FORGE_LOOP_SH = REPO_ROOT / "runtime/scripts/forge-loop.sh"


def _load_proto():
    spec = importlib.util.spec_from_file_location("forge_proto_v04", PROTO_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


proto = _load_proto()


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


def _init_installed_host(tmp_path: Path, name: str = "host") -> Path:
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


# contract: F4-C6
def test_forge_lib_modular_stdlib_manifest_and_install_upgrade(tmp_path: Path) -> None:
    """forge_lib modules are stdlib-only, registered in runtime/manifest.json, and installed/upgraded with SHA-256 verification."""
    assert FORGE_LIB_DIR.is_dir()
    py_files = sorted(FORGE_LIB_DIR.glob("*.py"))
    assert len(py_files) >= 3
    names = {p.name for p in py_files}
    assert {"__init__.py", "config_policy.py", "auto_exec.py"}.issubset(names)

    # Verify stdlib-only imports across forge_lib
    stdlib_names = set(sys.stdlib_module_names) | {"forge_lib", "auto_exec", "config_policy", "agateon_forge"}
    for pf in py_files:
        assert pf.stat().st_size > 0, f"forge_lib module must be non-empty for install.sh: {pf}"
        tree = ast.parse(pf.read_text(encoding="utf-8"), filename=str(pf))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in stdlib_names, f"Non-stdlib import {top!r} in {pf.name}"
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    assert top in stdlib_names, f"Non-stdlib import {top!r} in {pf.name}"

    # Verify every forge_lib file is registered in runtime/manifest.json
    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    by_dst = {item["dst"]: item for item in manifest["runtime_assets"]}
    for pf in py_files:
        dst = f".agents/scripts/forge_lib/{pf.name}"
        src = f"runtime/scripts/forge_lib/{pf.name}"
        assert dst in by_dst, f"Missing {dst} from runtime/manifest.json"
        assert by_dst[dst]["src"] == src
        assert by_dst[dst]["overwrite"] is True
        assert by_dst[dst]["executable"] is False

    # Verify fresh install installs nested forge_lib/ and records exact SHA-256 digests
    host = _init_installed_host(tmp_path, "host-modular")
    ident = json.loads((host / ".agents/forge-install.json").read_text(encoding="utf-8"))
    for pf in py_files:
        dst = f".agents/scripts/forge_lib/{pf.name}"
        installed = host / dst
        assert installed.is_file(), f"Missing installed {dst}"
        assert ident["assets"][dst] == hashlib.sha256(installed.read_bytes()).hexdigest()

    # Installed proto.py CLI works seamlessly using installed forge_lib/
    chk = _host_proto(host, "project-decide", "--json", "--allow-any-branch")
    assert chk.returncode == 0, chk.stderr + chk.stdout
    dec = json.loads(chk.stdout)
    assert "execution_mode" in dec
    assert "auto_actions" in dec

    # Verify idempotent upgrade overwrites tampered forge_lib file and preserves host state
    target_mod = host / ".agents/scripts/forge_lib/auto_exec.py"
    target_mod.write_text("# tampered\n", encoding="utf-8")
    (host / ".agents/current/HANDOFF.md").write_text("# Custom Host Handoff\n", encoding="utf-8")
    upg = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        capture_output=True,
        text=True,
        env=_clean_env(),
    )
    assert upg.returncode == 0, upg.stderr + upg.stdout
    assert target_mod.read_bytes() == (FORGE_LIB_DIR / "auto_exec.py").read_bytes()
    assert (host / ".agents/current/HANDOFF.md").read_text(encoding="utf-8") == "# Custom Host Handoff\n"


# contract: F4-C2
def test_execution_mode_classification_auto_agent_stop(tmp_path: Path) -> None:
    """project-decide and dispatch classify STOP, AUTO, and AGENT modes deterministically."""
    host = _init_installed_host(tmp_path, "host-classify")
    cfg_path = host / ".agents/config.json"
    lock_path = host / ".agents/lock.json"
    tasks_path = host / ".agents/current/TASKS.yaml"
    pstate_path = host / ".agents/project-state.json"

    # 1. Active slice -> AGENT
    cfg_path.write_text(
        json.dumps({"integration_branch": "dev/auto-dev", "project_policy": {"mode": "single_goal"}}),
        encoding="utf-8",
    )
    lock_path.write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 1, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}),
        encoding="utf-8",
    )
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T001\n    milestone: M1\n    title: Impl\n    status: TODO\n    depends_on: []\n    fail_count: 0\n    review_rounds: 0\n    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: seed active slice")

    dec_agent = json.loads(_host_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_agent["project_action"] == "EXECUTE_SLICE"
    assert dec_agent["execution_mode"] == "AGENT"
    assert "check" in dec_agent["auto_actions"]

    disp_agent = json.loads(_host_proto(host, "dispatch", "--owner", "coord", "--json", check=True).stdout)
    assert disp_agent["execution_mode"] == "AGENT"
    assert disp_agent["project_action"] == "EXECUTE_SLICE"

    # 2. Explicit stop -> STOP
    cfg_path.write_text(
        json.dumps({"integration_branch": "dev/auto-dev", "project_policy": {"mode": "bounded_continuous", "explicit_stop": True, "authorization_ref": "auth-1"}}),
        encoding="utf-8",
    )
    dec_stop = json.loads(_host_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_stop["project_action"] == "STOP_REVOKED"
    assert dec_stop["execution_mode"] == "STOP"
    assert dec_stop["auto_actions"] == []

    # 3. Pending writeback on completed Goal -> AUTO (execute_writeback)
    cfg_path.write_text(
        json.dumps({"integration_branch": "dev/auto-dev", "project_policy": {"mode": "bounded_continuous", "authorization_ref": "auth-1", "input_sources": {"writeback_sink": "wb_sink.jsonl"}}}),
        encoding="utf-8",
    )
    lock_path.write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 2, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}),
        encoding="utf-8",
    )
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T001\n    milestone: M1\n    title: Impl\n    status: DONE\n    depends_on: []\n    fail_count: 0\n    review_rounds: 0\n    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    pstate_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "authorization_ref": "auth-1",
                "sources": {},
                "pending_writebacks": [
                    {
                        "id": "wb-1",
                        "source_id": "issue:org/repo#1",
                        "goal_id": "G1",
                        "candidate": "a" * 40,
                        "delivery_state": "released",
                        "status": "pending",
                        "attempts": 0,
                        "last_error": "",
                        "updated_at": "2026-12-10T00:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: seed pending writeback")

    dec_wb = json.loads(_host_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_wb["project_action"] == "RETRY_WRITEBACK"
    assert dec_wb["execution_mode"] == "AUTO"
    assert dec_wb["auto_actions"] == ["execute_writeback"]

    # 4. Completed Goal with no pending writeback under bounded_continuous -> AUTO (archive)
    pstate_path.write_text(json.dumps({"schema_version": 1, "authorization_ref": "auth-1", "sources": {}, "pending_writebacks": []}), encoding="utf-8")
    dec_arch = json.loads(_host_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_arch["project_action"] == "ROLLOVER_ARCHIVE_AND_TRIAGE"
    assert dec_arch["execution_mode"] == "AUTO"
    assert dec_arch["auto_actions"] == ["archive"]

    # 5. Dormant halted with no inputs -> STOP (WAIT_FOR_WORK)
    lock_path.write_text(
        json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 2, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}),
        encoding="utf-8",
    )
    tasks_path.write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
    dec_wait = json.loads(_host_proto(host, "project-decide", "--json", check=True).stdout)
    assert dec_wait["project_action"] == "WAIT_FOR_WORK"
    assert dec_wait["execution_mode"] == "STOP"


# contract: F4-C2
def test_run_auto_executes_writeback_archive_and_preclaim_recovery(tmp_path: Path) -> None:
    """proto.py run-auto executes writeback, archive, and preclaim recovery deterministically without LLM."""
    host = _init_installed_host(tmp_path, "host-run-auto")
    cfg_path = host / ".agents/config.json"
    lock_path = host / ".agents/lock.json"
    tasks_path = host / ".agents/current/TASKS.yaml"
    pstate_path = host / ".agents/project-state.json"

    cfg_path.write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-auto",
                    "allowed_sources": ["design_doc", "github_issue"],
                    "input_sources": {"writeback_sink": "wb_out.jsonl"},
                },
            }
        ),
        encoding="utf-8",
    )
    lock_path.write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 3, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}),
        encoding="utf-8",
    )
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T001\n    milestone: M1\n    title: Done\n    status: DONE\n    depends_on: []\n    fail_count: 0\n    review_rounds: 0\n    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    (host / ".agents/current/GOAL.md").write_text("# Goal G1\n", encoding="utf-8")
    (host / ".agents/current/PROGRESS.jsonl").write_text(
        '{"ts": "2026-12-10T00:00:00Z", "node": "w", "epoch": 3, "task_id": "T001", "action": "implement", "commit": "abc1234", "verify_exit": 0, "summary": "done"}\n',
        encoding="utf-8",
    )
    pstate_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "authorization_ref": "auth-auto",
                "sources": {},
                "pending_writebacks": [
                    {
                        "id": "wb-auto-1",
                        "source_id": "issue:org/repo#12",
                        "goal_id": "G1",
                        "candidate": "b" * 40,
                        "delivery_state": "released",
                        "status": "pending",
                        "attempts": 0,
                        "last_error": "",
                        "updated_at": "2026-12-10T00:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: seed completed goal with pending writeback")

    # 1. Dry-run does not mutate state
    dry_res = _host_proto(host, "run-auto", "--dry-run", "--json")
    assert dry_res.returncode == 0, dry_res.stderr + dry_res.stdout
    dry_json = json.loads(dry_res.stdout)
    assert dry_json["execution_mode"] == "AUTO"
    assert dry_json["action"] == "execute_writeback"
    assert dry_json["applied"] is False
    assert dry_json["state_advanced"] is False
    assert not (host / "wb_out.jsonl").exists()

    # 2. Apply executes writeback deterministically and advances state
    wb_res = _host_proto(host, "run-auto", "--apply", "--json")
    assert wb_res.returncode == 0, wb_res.stderr + wb_res.stdout
    wb_json = json.loads(wb_res.stdout)
    assert wb_json["execution_mode"] == "AUTO"
    assert wb_json["action"] == "execute_writeback"
    assert wb_json["executed"] is True
    assert wb_json["state_advanced"] is True
    assert "writeback_statuses" in wb_json["changes"]
    assert (host / "wb_out.jsonl").is_file()

    # 3. Next run-auto --apply archives the completed Goal deterministically
    arch_res = _host_proto(host, "run-auto", "--apply", "--json")
    assert arch_res.returncode == 0, arch_res.stderr + arch_res.stdout
    arch_json = json.loads(arch_res.stdout)
    assert arch_json["execution_mode"] == "AUTO"
    assert arch_json["action"] == "archive"
    assert arch_json["executed"] is True
    assert arch_json["state_advanced"] is True
    assert "archived_goals_count" in arch_json["changes"]
    assert arch_json["after_snapshot"]["lock_status"] == "halted"

    # 4. Pre-claim dirty lock crash -> run-auto --apply recovers lock.json from HEAD
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: commit archived halted state")
    lock_path.write_text(
        json.dumps({"schema_version": 2, "status": "locked", "owner": "crashed-worker", "task_id": "T001", "fencing_token": 4, "acquired_at": "2026-12-10T00:00:00Z", "heartbeat_at": "2026-12-10T00:00:00Z", "expire_at": "2099-12-10T00:00:00Z"}),
        encoding="utf-8",
    )
    rec_res = _host_proto(host, "run-auto", "--apply", "--json")
    assert rec_res.returncode == 0, rec_res.stderr + rec_res.stdout
    rec_json = json.loads(rec_res.stdout)
    assert rec_json["execution_mode"] == "AUTO"
    assert rec_json["action"] == "recover_preclaim"
    assert rec_json["executed"] is True
    assert rec_json["state_advanced"] is True
    assert rec_json["after_snapshot"]["lock_status"] == "halted"


# contract: F4-C2
def test_verify_progress_and_forge_loop_auto_first_and_no_progress_guard(tmp_path: Path) -> None:
    """verify-progress flags exit-0 zero-progress; forge-loop.sh passes sh -n, runs AUTO without LLM, and fails on exit-0 no-progress."""
    # 1. POSIX sh syntax check
    syn = subprocess.run(["sh", "-n", str(FORGE_LOOP_SH)], capture_output=True, text=True)
    assert syn.returncode == 0, syn.stderr

    host = _init_installed_host(tmp_path, "host-loop-v04")
    cfg_path = host / ".agents/config.json"
    lock_path = host / ".agents/lock.json"
    tasks_path = host / ".agents/current/TASKS.yaml"
    pstate_path = host / ".agents/project-state.json"

    # 2. snapshot-state & verify-progress: unchanged -> exit 1 (NO_PROGRESS_EXIT_ZERO); changed -> exit 0
    snap1 = _host_proto(host, "snapshot-state", "--json", check=True).stdout
    vp_same = _host_proto(host, "verify-progress", "--before-json", snap1, "--json")
    assert vp_same.returncode == 1
    vp_same_json = json.loads(vp_same.stdout)
    assert vp_same_json["state_advanced"] is False
    assert vp_same_json["reason"] == "NO_PROGRESS_EXIT_ZERO"

    # Uncommitted task status mutation, local PROGRESS.jsonl append, and bare lock claim are all rejected
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T001\n    milestone: M1\n    title: Work\n    status: TODO\n    depends_on: []\n    fail_count: 0\n    review_rounds: 0\n    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    vp_dirty_task = _host_proto(host, "verify-progress", "--before-json", snap1, "--json")
    assert vp_dirty_task.returncode == 1
    assert json.loads(vp_dirty_task.stdout)["reason"] == "NO_PROGRESS_EXIT_ZERO"

    (host / ".agents/current/PROGRESS.jsonl").write_text(
        '{"ts": "2026-12-10T00:00:00Z", "node": "w", "epoch": 1, "task_id": "T001", "action": "implement", "commit": "abc", "verify_exit": 0, "summary": "local only"}\n',
        encoding="utf-8",
    )
    vp_dirty_prog = _host_proto(host, "verify-progress", "--before-json", snap1, "--json")
    assert vp_dirty_prog.returncode == 1
    assert json.loads(vp_dirty_prog.stdout)["reason"] == "NO_PROGRESS_EXIT_ZERO"

    lock_path.write_text(
        json.dumps({"schema_version": 2, "status": "locked", "owner": "w", "task_id": "T001", "fencing_token": 2, "acquired_at": "2026-12-10T00:00:00Z", "heartbeat_at": "2026-12-10T00:00:00Z", "expire_at": "2099-12-10T00:00:00Z"}),
        encoding="utf-8",
    )
    vp_dirty_lock = _host_proto(host, "verify-progress", "--before-json", snap1, "--json")
    assert vp_dirty_lock.returncode == 1
    assert json.loads(vp_dirty_lock.stdout)["reason"] == "NO_PROGRESS_EXIT_ZERO"

    # Neither a committed claim nor an unrelated commit seals an engineering outcome.
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: claim task")
    assert _host_proto(host, "verify-progress", "--before-json", snap1, "--json").returncode == 1
    (host / "UNRELATED.txt").write_text("unrelated", encoding="utf-8")
    _git(host, "add", "UNRELATED.txt")
    _git(host, "commit", "-m", "unrelated change")
    assert _host_proto(host, "verify-progress", "--before-json", snap1, "--json").returncode == 1

    claimed = _host_proto(host, "snapshot-state", "--json", check=True).stdout
    tasks_path.write_text(tasks_path.read_text().replace("status: TODO", "status: IN_REVIEW"), encoding="utf-8")
    lock = json.loads(lock_path.read_text())
    lock.update(status="unlocked", owner="", task_id="")
    lock_path.write_text(json.dumps(lock), encoding="utf-8")
    assert _host_proto(host, "verify-progress", "--before-json", claimed, "--task-id", "T001").returncode == 1
    with (host / ".agents/current/PROGRESS.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({
            "ts":"2026-12-10T00:00:00Z", "node":"w", "epoch":2, "task_id":"T001",
            "action":"implement", "commit":_git(host, "rev-parse", "HEAD").stdout.strip()[:12], "verify_exit":0, "summary":"implemented",
        }) + "\n")
    assert _host_proto(host, "run-verify", "--task-id", "T001").returncode == 0
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: seal implementation")
    assert _host_proto(host, "verify-progress", "--before-json", claimed, "--task-id", "T002").returncode == 1
    assert _host_proto(
        host, "verify-progress", "--before-json", claimed, "--task-id", "T001", "--owner", "stale"
    ).returncode == 1
    vp_adv = _host_proto(host, "verify-progress", "--before-json", claimed, "--task-id", "T001", "--json")
    assert vp_adv.returncode == 0, vp_adv.stdout + vp_adv.stderr
    assert json.loads(vp_adv.stdout)["changes"] == ["task_statuses", "head_sha"]

    review_base = _host_proto(host, "snapshot-state", "--json", check=True).stdout
    _host_proto(host, "lock", "--task-id", "T001", "--owner", "fresh-reviewer", check=True)
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "claim review")
    tasks_path.write_text(tasks_path.read_text().replace("status: IN_REVIEW", "status: TODO"), encoding="utf-8")
    _host_proto(host, "record-review", "--task-id", "T001", "--node", "fresh-reviewer",
                "--summary", "Required criterion failed", "--finding", "P1:Observed failure", check=True)
    _host_proto(host, "unlock", check=True)
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "record review rejection")
    _host_proto(host, "verify-progress", "--before-json", review_base, "--task-id", "T001",
                "--owner", "fresh-reviewer", check=True)

    # 3. forge-loop.sh runs AUTO (writeback + archive) -> WAIT_FOR_WORK WITHOUT ever waking FORGE_HARNESS_CMD
    cfg_path.write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-loop",
                    "input_sources": {"writeback_sink": "loop_wb.jsonl"},
                },
            }
        ),
        encoding="utf-8",
    )
    lock_path.write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 5, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}),
        encoding="utf-8",
    )
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T001\n    milestone: M1\n    title: Done\n    status: DONE\n    depends_on: []\n    fail_count: 0\n    review_rounds: 0\n    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    (host / ".agents/current/GOAL.md").write_text("# Goal G1\n", encoding="utf-8")
    (host / ".agents/current/PROGRESS.jsonl").write_text(
        '{"ts": "2026-12-10T00:00:00Z", "node": "w", "epoch": 5, "task_id": "T001", "action": "implement", "commit": "abc1234", "verify_exit": 0, "summary": "done"}\n',
        encoding="utf-8",
    )
    pstate_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "authorization_ref": "auth-loop",
                "sources": {},
                "pending_writebacks": [
                    {
                        "id": "wb-loop-1",
                        "source_id": "issue:org/repo#55",
                        "goal_id": "G1",
                        "candidate": "c" * 40,
                        "delivery_state": "released",
                        "status": "pending",
                        "attempts": 0,
                        "last_error": "",
                        "updated_at": "2026-12-10T00:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: seed loop auto test")

    # FORGE_HARNESS_CMD=exit 99 proves the LLM harness is NEVER invoked during AUTO -> AUTO -> WAIT_FOR_WORK
    loop_auto = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--sleep", "0", "--max-rounds", "5"],
        cwd=host,
        env=_clean_env({"FORGE_HARNESS_CMD": "exit 99"}),
        capture_output=True,
        text=True,
    )
    assert loop_auto.returncode == 0, loop_auto.stdout + loop_auto.stderr
    assert "AUTO action (RETRY_WRITEBACK) completed" in loop_auto.stdout
    assert "AUTO action (ROLLOVER_ARCHIVE_AND_TRIAGE) completed" in loop_auto.stdout
    assert "Stopping cleanly (WAIT_FOR_WORK" in loop_auto.stdout
    assert (host / "loop_wb.jsonl").is_file()

    driver_log = tmp_path / "forge-driver.log"
    driver_log.write_text(loop_auto.stdout, encoding="utf-8")
    metrics = _host_proto(host, "metrics", "--driver-log", str(driver_log), "--json", check=True)
    observed = json.loads(metrics.stdout)["driver"]
    assert observed["status"] == "OBSERVED"
    assert observed["harness_dispatches"] == 0 and observed["auto_invocations"] == 2
    assert observed["idle_program_checks"] == 1 and observed["idle_harness_dispatches"] == 0
    assert observed["provider_model_requests"] is None
    unmeasured = _host_proto(host, "metrics", "--json", check=True)
    assert json.loads(unmeasured.stdout)["driver"]["status"] == "UNAVAILABLE"

    # 4. forge-loop.sh catches AGENT worker exiting 0 with zero progress (NO_PROGRESS_EXIT_ZERO)
    lock_path.write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 6, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}),
        encoding="utf-8",
    )
    tasks_path.write_text(
        "goal_id: G2\ntasks:\n  - id: T001\n    milestone: M1\n    title: Needs work\n    status: TODO\n    depends_on: []\n    fail_count: 0\n    review_rounds: 0\n    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "chore: seed agent no-progress test")

    loop_noop = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--sleep", "0", "--max-rounds", "1"],
        cwd=host,
        env=_clean_env({"FORGE_HARNESS_CMD": "exit 0"}),
        capture_output=True,
        text=True,
    )
    assert loop_noop.returncode == 4, loop_noop.stdout + loop_noop.stderr
    assert "NO_PROGRESS_EXIT_ZERO" in loop_noop.stderr


# contract: F4-C2
def test_run_auto_push_bare_remote_and_cas_divergence(tmp_path: Path) -> None:
    """run-auto --apply --push commits, pushes non-force, verifies remote SHA, and rejects CAS divergence."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True, text=True)

    host = _init_installed_host(tmp_path, "host-auto-push")
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "push", "-u", "origin", "dev/auto-dev")

    cfg_path = host / ".agents/config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-push",
                    "input_sources": {"writeback_sink": "auto_wb.jsonl"},
                },
            }
        ),
        encoding="utf-8",
    )
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 2, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}),
        encoding="utf-8",
    )
    (host / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T001\n    milestone: M1\n    title: Done\n    status: DONE\n    depends_on: []\n    fail_count: 0\n    review_rounds: 0\n    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    (host / ".agents/current/GOAL.md").write_text("# Goal G1\n", encoding="utf-8")
    (host / ".agents/current/PROGRESS.jsonl").write_text(
        '{"ts": "2026-12-10T00:00:00Z", "node": "w", "epoch": 2, "task_id": "T001", "action": "implement", "commit": "abc1234", "verify_exit": 0, "summary": "done"}\n',
        encoding="utf-8",
    )
    (host / ".agents/project-state.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "authorization_ref": "auth-push",
                "sources": {},
                "pending_writebacks": [
                    {
                        "id": "wb-push-1",
                        "source_id": "issue:org/repo#99",
                        "goal_id": "G1",
                        "candidate": "d" * 40,
                        "delivery_state": "released",
                        "status": "pending",
                        "attempts": 0,
                        "last_error": "",
                        "updated_at": "2026-12-10T00:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: seed completed goal with pending writeback")
    _git(host, "push", "origin", "dev/auto-dev")

    (host / "STAGED.txt").write_text("preserve my index", encoding="utf-8")
    _git(host, "add", "STAGED.txt")
    res = _host_proto(host, "run-auto", "--apply", "--push", "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    data = json.loads(res.stdout)
    assert data["execution_mode"] == "AUTO"
    assert data["action"] == "execute_writeback"
    assert data["executed"] is True
    assert data["pushed"] is True
    assert data["cas_conflict"] is False
    assert data["state_advanced"] is True
    assert data["details"]["seal"]["committed"] is True
    assert data["details"]["seal"]["pushed"] is True
    head_sha = _git(host, "rev-parse", "HEAD").stdout.strip()
    assert data["after_snapshot"]["head_sha"] == head_sha
    assert data["after_snapshot"]["remote_head_sha"] == head_sha

    assert _git(host, "diff", "--cached", "--name-only").stdout.strip() == "STAGED.txt"
    assert _git(host, "show", "HEAD:STAGED.txt", check=False).returncode != 0

    # Simulate remote divergence via a second clone pushing a competing commit
    other = tmp_path / "other-clone"
    subprocess.run(["git", "clone", "-b", "dev/auto-dev", str(bare), str(other)], check=True, capture_output=True, text=True)
    _git(other, "config", "user.name", "Other")
    _git(other, "config", "user.email", "other@example.com")
    (other / "REMOTE_CHANGE.txt").write_text("remote update\n", encoding="utf-8")
    _git(other, "add", "REMOTE_CHANGE.txt")
    _git(other, "commit", "-m", "chore: competing remote commit")
    _git(other, "push", "origin", "dev/auto-dev")

    # Now host is behind origin/dev/auto-dev; run-auto --apply --push must fail with cas_conflict=True
    cas_res = _host_proto(host, "run-auto", "--apply", "--push", "--json")
    assert cas_res.returncode == 1, cas_res.stdout + cas_res.stderr
    cas_data = json.loads(cas_res.stdout)
    assert cas_data["cas_conflict"] is True
    assert cas_data["state_advanced"] is False
    assert ".agents/" not in _git(host, "status", "--porcelain").stdout


# contract: F4-C2
def test_forge_loop_once_with_bare_remote_auto_sealing(tmp_path: Path) -> None:
    """forge-loop.sh --once executes one AUTO round, seals+pushes to bare remote, and wakes 0 LLMs."""
    help_res = subprocess.run(["sh", str(FORGE_LOOP_SH), "--help"], capture_output=True, text=True)
    assert help_res.returncode == 0
    assert "--once" in help_res.stdout

    bare = tmp_path / "origin-once.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True, text=True)

    host = _init_installed_host(tmp_path, "host-loop-once")
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "push", "-u", "origin", "dev/auto-dev")

    (host / ".agents/config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "project_policy": {
                    "mode": "bounded_continuous",
                    "authorization_ref": "auth-once",
                    "input_sources": {"writeback_sink": "once_wb.jsonl"},
                },
            }
        ),
        encoding="utf-8",
    )
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "completed", "owner": "", "task_id": "", "fencing_token": 3, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}),
        encoding="utf-8",
    )
    (host / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T001\n    milestone: M1\n    title: Done\n    status: DONE\n    depends_on: []\n    fail_count: 0\n    review_rounds: 0\n    verify_cmd: 'true'\n",
        encoding="utf-8",
    )
    (host / ".agents/current/GOAL.md").write_text("# Goal G1\n", encoding="utf-8")
    (host / ".agents/current/PROGRESS.jsonl").write_text(
        '{"ts": "2026-12-10T00:00:00Z", "node": "w", "epoch": 3, "task_id": "T001", "action": "implement", "commit": "abc1234", "verify_exit": 0, "summary": "done"}\n',
        encoding="utf-8",
    )
    (host / ".agents/project-state.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "authorization_ref": "auth-once",
                "sources": {},
                "pending_writebacks": [
                    {
                        "id": "wb-once-1",
                        "source_id": "issue:org/repo#101",
                        "goal_id": "G1",
                        "candidate": "e" * 40,
                        "delivery_state": "released",
                        "status": "pending",
                        "attempts": 0,
                        "last_error": "",
                        "updated_at": "2026-12-10T00:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: seed once auto test")
    _git(host, "push", "origin", "dev/auto-dev")

    loop_once = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--once", "--sleep", "0"],
        cwd=host,
        env=_clean_env({"FORGE_HARNESS_CMD": "exit 99"}),
        capture_output=True,
        text=True,
    )
    assert loop_once.returncode == 0, loop_once.stdout + loop_once.stderr
    assert "AUTO action (RETRY_WRITEBACK) completed" in loop_once.stdout
    assert "Reached max rounds (1)." in loop_once.stdout
    head_sha = _git(host, "rev-parse", "HEAD").stdout.strip()
    ls_out = _git(host, "ls-remote", "origin", "refs/heads/dev/auto-dev").stdout.strip()
    assert ls_out.startswith(head_sha)
