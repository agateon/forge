"""Forge v0.4.5 M1 (I-C4): Driver-Worker Delivery Contract & Control Inversion tests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime/scripts"
sys.path.insert(0, str(RUNTIME_SCRIPTS))
from forge_lib import auto_exec  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def _init_host_with_runtime(tmp_path: Path) -> tuple[Path, Path]:
    """Create a bare origin + host checkout with latest runtime/ installed and an active Goal."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(bare)], check=True, stdout=subprocess.DEVNULL)

    host = tmp_path / "host"
    host.mkdir()
    subprocess.run(["git", "init", "--initial-branch=main"], cwd=host, check=True, stdout=subprocess.DEVNULL)
    _git(host, "config", "user.name", "Forge Test")
    _git(host, "config", "user.email", "forge@test.local")
    _git(host, "remote", "add", "origin", str(bare))

    # Install latest runtime/ directly into host/.agents/
    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["runtime_assets"]:
        src = REPO_ROOT / entry["src"]
        dst = host / entry["dst"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    cfg = {
        "schema_version": 1,
        "project_name": "HostDemo",
        "default_branch": "main",
        "integration_branch": "dev/auto-dev",
        "local_tmp_dir": ".tmp",
        "protocol": {
            "lease_minutes": 45,
            "max_fail_count": 3,
            "max_review_rounds": 2,
            "max_decisions_lines": 80,
            "doc_only_globs": ["*.md"],
            "protected_docs": [".agents/current/GOAL.md", ".agents/current/ACCEPTANCE.json", ".agents/config.json"],
            "state_files_prefix": ".agents/current/",
            "default_adapter": "local-cli",
        },
        "project_policy": {
            "mode": "single_goal",
            "authorization_revoked": False,
            "explicit_stop": False,
            "authorization_ref": "auth-test-1",
            "allowed_sources": ["design_doc"],
            "input_sources": {"design_globs": [], "external_feed": "", "writeback_sink": "", "github_enabled": False, "github_repo": ""},
        },
    }
    (host / ".agents/config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 1, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}, indent=2) + "\n",
        encoding="utf-8",
    )
    cur = host / ".agents/current"
    cur.mkdir(parents=True, exist_ok=True)
    (cur / "GOAL.md").write_text("# Goal G1\n\nDemo goal.\n", encoding="utf-8")
    (cur / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (cur / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    (cur / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {"G1-C1": {"criterion": "app works", "applicability": "REQUIRED", "environment": "TARGET"}}}, indent=2) + "\n",
        encoding="utf-8",
    )
    (cur / "TASKS.yaml").write_text(
        """goal_id: G1
tasks:
  - id: T101
    milestone: M1
    title: Implement app helper
    status: TODO
    write_scope:
      - app.py
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: python3 -c "import app; assert app.add(2, 3) == 5"
  - id: T999
    milestone: M2
    title: Release acceptance
    status: TODO
    write_scope:
      - .agents/current/RELEASE.json
    depends_on: [T101]
    fail_count: 0
    review_rounds: 0
    verify_cmd: python3 .agents/scripts/proto.py check
""",
        encoding="utf-8",
    )
    (host / "app.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8")
    (host / ".gitignore").write_text(".tmp/\n__pycache__/\n", encoding="utf-8")

    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: initial host")
    _git(host, "push", "-u", "origin", "main")
    _git(host, "checkout", "-b", "dev/auto-dev")
    _git(host, "push", "-u", "origin", "dev/auto-dev")
    return host, bare


# contract: F8-C4
def test_no_gemini_sandbox_hardcoding_in_proto():
    """Core proto.py must not hardcode gemini-task-sandbox platform checks (v0.4.5 §1/I-C4)."""
    proto_text = (REPO_ROOT / "runtime/scripts/proto.py").read_text(encoding="utf-8")
    assert 'resolved_adapter == "gemini-task-sandbox"' not in proto_text


def test_validate_worker_delivery_rejects_tamper_and_stale():
    ok, errs, _ = auto_exec.validate_worker_delivery(
        {"delivery_type": "implement", "task_id": "T101", "owner": "w1", "epoch": 2, "verdict": "PASS", "summary": "done"},
        expected_task_id="T101",
        expected_owner="w1",
        expected_epoch=2,
        dirty_paths={"app.py", ".agents/current/TASKS.yaml"},
    )
    assert not ok
    assert any("WORKER_STATE_TAMPERED" in e for e in errs)

    # Stale epoch rejected
    ok2, errs2, _ = auto_exec.validate_worker_delivery(
        {"delivery_type": "implement", "task_id": "T101", "owner": "w1", "epoch": 1, "verdict": "PASS", "summary": "done"},
        expected_task_id="T101",
        expected_owner="w1",
        expected_epoch=2,
    )
    assert not ok2
    assert any("STALE_EPOCH" in e for e in errs2)

    # Self-reported accept PASS without evidence_refs rejected
    ok3, errs3, _ = auto_exec.validate_worker_delivery(
        {"delivery_type": "accept", "task_id": "T999", "owner": "v1", "epoch": 5, "verdict": "PASS", "summary": "looks good"},
        expected_task_id="T999",
        expected_owner="v1",
        expected_epoch=5,
    )
    assert not ok3
    assert any("MISSING_ACCEPT_EVIDENCE" in e for e in errs3)


def test_classify_failure_timeout_is_unknown_not_logic():
    res = auto_exec.classify_failure("Process timed out waiting for approval", exit_code=124, context="EXECUTE_SLICE")
    assert res["failure_class"] == "unknown_timeout"
    assert res["execution_outcome"] == "UNKNOWN"
    assert res["increment_logic_fail_count"] is False


def test_default_adapter_resolution_and_delivery_contract_in_dispatch(tmp_path: Path):
    host, _ = _init_host_with_runtime(tmp_path)
    out = subprocess.check_output(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "dev-node", "--json"],
        cwd=host,
        text=True,
    )
    plan = json.loads(out)
    assert plan["adapter"] == "local-cli"
    assert plan["adapter_path"] == ".agents/adapters/local-cli.md"
    assert "delivery_contract" in plan["execution_contract"]
    assert ".agents/current/TASKS.yaml" in plan["execution_contract"]["delivery_contract"]["driver_owned_state"]


# contract: F8-C4
def test_driver_managed_forge_loop_implement_and_independent_review(tmp_path: Path):
    """End-to-end control inversion: Worker writes ONLY app.py + worker-result.json; Driver owns all Git/protocol state."""
    host, bare = _init_host_with_runtime(tmp_path)

    # Step 1: Implement via forge-loop.sh --driver-managed --once
    worker_impl = tmp_path / "worker_impl.py"
    worker_impl.write_text(
        """import json, os
from pathlib import Path
Path("app.py").write_text("def add(a, b):\\n    return a + b\\n", encoding="utf-8")
rf = Path(os.environ["FORGE_RESULT_FILE"])
rf.parent.mkdir(parents=True, exist_ok=True)
rf.write_text(json.dumps({
    "delivery_type": "implement",
    "task_id": os.environ["FORGE_TASK_ID"],
    "owner": os.environ["FORGE_OWNER"],
    "epoch": int(os.environ["FORGE_CLAIMED_EPOCH"]),
    "verdict": "PASS",
    "summary": "Implemented add(a, b)",
    "handoff_notes": "Ready for independent review"
}), encoding="utf-8")
""",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {worker_impl}"
    p1 = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--owner", "impl-node", "--once", "--sleep", "0"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert p1.returncode == 0, f"stdout={p1.stdout}\nstderr={p1.stderr}"

    # Verify Driver transitioned T101 -> IN_REVIEW, wrote PROGRESS.jsonl, unlocked, and pushed to bare origin
    tasks_text = (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert "status: IN_REVIEW" in tasks_text
    lock = json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock["status"] == "unlocked"
    assert _git(host, "rev-parse", "HEAD") == _git(bare, "rev-parse", "refs/heads/dev/auto-dev")

    # Step 2: Independent review via forge-loop.sh --driver-managed --once with a different owner
    worker_rev = tmp_path / "worker_rev.py"
    worker_rev.write_text(
        """import json, os
from pathlib import Path
rf = Path(os.environ["FORGE_RESULT_FILE"])
rf.parent.mkdir(parents=True, exist_ok=True)
rf.write_text(json.dumps({
    "delivery_type": "review",
    "task_id": os.environ["FORGE_TASK_ID"],
    "owner": os.environ["FORGE_OWNER"],
    "epoch": int(os.environ["FORGE_CLAIMED_EPOCH"]),
    "verdict": "APPROVE",
    "summary": "Independent review verified add(2,3)==5",
    "findings": [],
    "required_obligations_passed": True
}), encoding="utf-8")
""",
        encoding="utf-8",
    )
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {worker_rev}"
    p2 = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--owner", "review-node", "--once", "--sleep", "0"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert p2.returncode == 0, f"stdout={p2.stdout}\nstderr={p2.stderr}"
    tasks_text2 = (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert "status: DONE" in tasks_text2


def test_deliver_result_rejects_worker_direct_state_edit_and_supports_env_blocked(tmp_path: Path):
    host, _ = _init_host_with_runtime(tmp_path)
    # Lock T101
    subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "w-bad", "--task-id", "T101", "--expected-epoch", "1"],
        cwd=host,
        check=True,
    )
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "chore: lock T101")

    # Worker illegally tampers with TASKS.yaml directly
    tp = host / ".agents/current/TASKS.yaml"
    orig_tasks = tp.read_text(encoding="utf-8")
    tp.write_text(orig_tasks.replace("status: TODO", "status: DONE", 1), encoding="utf-8")

    rf = host / ".tmp/worker-result.json"
    rf.parent.mkdir(parents=True, exist_ok=True)
    rf.write_text(
        json.dumps({"delivery_type": "implement", "task_id": "T101", "owner": "w-bad", "epoch": 2, "verdict": "PASS", "summary": "tampered"}),
        encoding="utf-8",
    )
    p_bad = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "deliver-result", "--result-file", str(rf), "--owner", "w-bad", "--expected-epoch", "2", "--json"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert p_bad.returncode != 0
    assert "WORKER_STATE_TAMPERED" in p_bad.stdout

    # Restore TASKS.yaml and test environment BLOCKED (must not increment fail_count)
    tp.write_text(orig_tasks, encoding="utf-8")
    rf.write_text(
        json.dumps({
            "delivery_type": "blocked",
            "task_id": "T101",
            "owner": "w-bad",
            "epoch": 2,
            "verdict": "BLOCKED",
            "block_kind": "environment",
            "recovery_condition": "Install missing SDK",
            "summary": "Blocked by missing environment dependency",
        }),
        encoding="utf-8",
    )
    p_blk = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "deliver-result", "--result-file", str(rf), "--owner", "w-bad", "--expected-epoch", "2", "--json"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert p_blk.returncode == 0, f"stdout={p_blk.stdout}\nstderr={p_blk.stderr}"
    new_tasks = tp.read_text(encoding="utf-8")
    assert "status: BLOCKED" in new_tasks
    assert "fail_count: 0" in new_tasks


# contract: F8-C4
def test_deliver_result_rejects_committed_worker_state_tampering_and_validates_accept_progress(tmp_path: Path):
    """Committed Worker tampering of .agents/current/* or .agents/lock.json after lock commit is rejected; accept writes valid PROGRESS.jsonl."""
    host, _ = _init_host_with_runtime(tmp_path)
    subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "w-commit-bad", "--task-id", "T101", "--expected-epoch", "1"],
        cwd=host,
        check=True,
    )
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "chore: lock T101")

    # Rogue Worker edits TASKS.yaml AND commits it (clean working tree!)
    tp = host / ".agents/current/TASKS.yaml"
    tp.write_text(tp.read_text(encoding="utf-8").replace("status: TODO", "status: DONE", 1), encoding="utf-8")
    _git(host, "add", ".agents/current/TASKS.yaml")
    _git(host, "commit", "-m", "rogue worker committed state tamper")

    rf = host / ".tmp/worker-result.json"
    rf.parent.mkdir(parents=True, exist_ok=True)
    rf.write_text(
        json.dumps({"delivery_type": "implement", "task_id": "T101", "owner": "w-commit-bad", "epoch": 2, "verdict": "PASS", "summary": "sneaky commit"}),
        encoding="utf-8",
    )
    p_bad = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "deliver-result", "--result-file", str(rf), "--owner", "w-commit-bad", "--expected-epoch", "2", "--json"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert p_bad.returncode != 0
    assert "WORKER_STATE_TAMPERED" in p_bad.stdout
    assert ".agents/current/TASKS.yaml" in p_bad.stdout

    # Also verify accept delivery writes protocol-valid PROGRESS.jsonl + RELEASE.json passing proto.py check
    import hashlib
    host2, _ = _init_host_with_runtime(tmp_path / "accept_case")
    (host2 / ".agents/current/GOAL.md").write_text("# Goal G1\n\n- **G1-C1**: app works\n", encoding="utf-8")
    (host2 / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "run-verify", "--task-id", "T101"],
        cwd=host2,
        check=True,
    )
    tp2 = host2 / ".agents/current/TASKS.yaml"
    tp2.write_text(tp2.read_text(encoding="utf-8").replace("status: TODO", "status: DONE", 1), encoding="utf-8")
    _git(host2, "add", "-A")
    _git(host2, "commit", "-m", "chore: mark T101 done with verify receipt for T999 accept test")
    subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "v-accept", "--task-id", "T999", "--expected-epoch", "1"],
        cwd=host2,
        check=True,
    )
    _git(host2, "add", ".agents/lock.json")
    _git(host2, "commit", "-m", "chore: lock T999")
    ev_rel = ".agents/current/evidence/verify-T101.json"
    ev_sha = hashlib.sha256((host2 / ev_rel).read_bytes()).hexdigest()
    rf2 = host2 / ".tmp/worker-result.json"
    rf2.parent.mkdir(parents=True, exist_ok=True)
    rf2.write_text(
        json.dumps({
            "delivery_type": "accept",
            "task_id": "T999",
            "owner": "v-accept",
            "epoch": 2,
            "verdict": "PASS",
            "evidence_refs": [ev_rel],
            "release_obligations": {
                "G1-C1": {
                    "execution": "OBSERVED",
                    "verdict": "PASS",
                    "environment": "TARGET",
                    "entrypoint": "proto.py run-verify --task-id T101",
                    "observation": "Verified app.add(2, 3) == 5",
                    "verifier": "v-accept",
                    "artifact": ev_rel,
                    "sha256": ev_sha,
                }
            },
            "summary": "Verified release acceptance obligations.",
        }),
        encoding="utf-8",
    )
    p_acc = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "deliver-result", "--result-file", str(rf2), "--owner", "v-accept", "--expected-epoch", "2", "--json"],
        cwd=host2,
        capture_output=True,
        text=True,
    )
    assert p_acc.returncode == 0, f"stdout={p_acc.stdout}\nstderr={p_acc.stderr}"
    p_chk = subprocess.run([sys.executable, ".agents/scripts/proto.py", "check"], cwd=host2, capture_output=True, text=True)
    assert p_chk.returncode == 0, f"proto.py check failed after accept deliver-result: {p_chk.stdout}\n{p_chk.stderr}"


# contract: F8-C4
def test_driver_managed_deliver_result_failure_cleanly_unlocks_lease(tmp_path: Path):
    """When proto.py deliver-result fails in --driver-managed mode, forge-loop.sh releases the lock and pushes unlock to origin."""
    host, bare = _init_host_with_runtime(tmp_path)

    # Worker exits 0 without writing FORGE_RESULT_FILE -> deliver-result fails
    worker_bad = tmp_path / "worker_no_result.py"
    worker_bad.write_text("print('forgot result file')\n", encoding="utf-8")

    env = os.environ.copy()
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {worker_bad}"
    res = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--owner", "bad-node", "--once", "--sleep", "0"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 4
    lock_local = json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock_local["status"] == "unlocked", f"Local lock stuck locked: {lock_local}"
    remote_head = _git(bare, "rev-parse", "refs/heads/dev/auto-dev")
    lock_remote = json.loads(_git(bare, "show", f"{remote_head}:.agents/lock.json"))
    assert lock_remote["status"] == "unlocked", f"Remote lock stuck locked: {lock_remote}"


def _isolated_git_env(tmp_path: Path, extra_bin: Path | None = None) -> dict[str, str]:
    """Return a clean, isolated Git environment with no user/system config or credential helpers."""
    fake_home = tmp_path / "isolated_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.pop("FORGE_HARNESS_CMD", None)
    env["HOME"] = str(fake_home)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "credential.helper"
    env["GIT_CONFIG_VALUE_0"] = ""
    if extra_bin is not None:
        env["PATH"] = f"{extra_bin}{os.pathsep}{env.get('PATH', '')}"
    return env


def _write_exec_shim(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)


# contract: F9-C4
def test_native_harness_codex_claude_opencode_unified_delivery_and_timeout(tmp_path: Path):
    """Native codex/claude/opencode paths receive unified FORGE_* env, Driver-managed prompt, and --harness-timeout control."""
    host, bare = _init_host_with_runtime(tmp_path / "run_main")
    shim_bin = tmp_path / "bin"
    codex_capture = tmp_path / "codex_capture.json"
    claude_capture = tmp_path / "claude_capture.json"

    # 0. Verify proto.py dispatch --driver-managed JSON contract directly
    disp_out = subprocess.check_output(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "nat-impl", "--fixed-owner", "--harness", "codex", "--driver-managed", "--json"],
        cwd=host,
        env=_isolated_git_env(tmp_path),
        text=True,
    )
    disp = json.loads(disp_out)
    assert disp["driver_managed"] is True
    assert disp["execution_contract"]["delivery_contract"]["driver_managed"] is True
    assert "Driver-Managed Contract" in disp["worker_prompt"]
    assert "$FORGE_RESULT_FILE" in disp["worker_prompt"]
    assert "proto.py lock --owner" not in disp["worker_prompt"]
    assert "git add .agents/lock.json" not in disp["worker_prompt"]
    assert "git commit -F" not in disp["worker_prompt"]

    # 1. codex shim: implements app.py and writes structured JSON to FORGE_RESULT_FILE
    _write_exec_shim(
        shim_bin / "codex",
        f"""import json, os, sys
from pathlib import Path
capture = {{
    "argv": sys.argv,
    "env": {{k: v for k, v in os.environ.items() if k.startswith("FORGE_")}},
}}
Path({str(codex_capture)!r}).write_text(json.dumps(capture, indent=2), encoding="utf-8")
Path("app.py").write_text("def add(a, b):\\n    return a + b\\n", encoding="utf-8")
rf = Path(os.environ["FORGE_RESULT_FILE"])
rf.parent.mkdir(parents=True, exist_ok=True)
rf.write_text(json.dumps({{
    "schema_version": 1,
    "delivery_type": "implement",
    "task_id": os.environ["FORGE_TASK_ID"],
    "owner": os.environ["FORGE_OWNER"],
    "epoch": int(os.environ["FORGE_CLAIMED_EPOCH"]),
    "verdict": "PASS",
    "summary": "Implemented add(a, b) via native codex shim",
}}), encoding="utf-8")
""",
    )

    # 2. claude shim: independent review APPROVE
    _write_exec_shim(
        shim_bin / "claude",
        f"""import json, os, sys
from pathlib import Path
capture = {{
    "argv": sys.argv,
    "env": {{k: v for k, v in os.environ.items() if k.startswith("FORGE_")}},
}}
Path({str(claude_capture)!r}).write_text(json.dumps(capture, indent=2), encoding="utf-8")
rf = Path(os.environ["FORGE_RESULT_FILE"])
rf.parent.mkdir(parents=True, exist_ok=True)
rf.write_text(json.dumps({{
    "schema_version": 1,
    "delivery_type": "review",
    "task_id": os.environ["FORGE_TASK_ID"],
    "owner": os.environ["FORGE_OWNER"],
    "epoch": int(os.environ["FORGE_CLAIMED_EPOCH"]),
    "verdict": "APPROVE",
    "summary": "Independent native claude review approved T101",
    "findings": [],
    "required_obligations_passed": True,
}}), encoding="utf-8")
""",
    )

    # 3. opencode shim: hangs to test --harness-timeout UNKNOWN_TIMEOUT recovery
    _write_exec_shim(
        shim_bin / "opencode",
        """import time
time.sleep(15)
""",
    )

    env = _isolated_git_env(tmp_path, extra_bin=shim_bin)
    assert "FORGE_HARNESS_CMD" not in env

    # Run native codex implementation
    p_codex = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "codex", "--owner", "nat-impl", "--sleep", "0"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert p_codex.returncode == 0, f"stdout={p_codex.stdout}\nstderr={p_codex.stderr}"
    cap_codex = json.loads(codex_capture.read_text(encoding="utf-8"))
    assert cap_codex["argv"][1] == "exec"
    assert "--json" in cap_codex["argv"]
    prompt_codex = cap_codex["argv"][-1]
    assert "Driver-Managed Contract" in prompt_codex
    assert "The Driver owns the lease" in prompt_codex
    assert "$FORGE_RESULT_FILE" in prompt_codex
    assert "proto.py lock --owner" not in prompt_codex
    assert "git add .agents/lock.json" not in prompt_codex
    assert cap_codex["env"]["FORGE_DRIVER_MANAGED"] == "1"
    assert cap_codex["env"]["FORGE_RESULT_FILE"].endswith(".tmp/worker-result.json")
    assert cap_codex["env"]["FORGE_CLAIMED_EPOCH"] == "2"
    assert cap_codex["env"]["FORGE_TASK_ID"] == "T101"
    assert cap_codex["env"]["FORGE_MODE"] == "IMPLEMENT"
    assert "status: IN_REVIEW" in (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))["status"] == "unlocked"

    # Run native claude independent review
    p_claude = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "claude", "--owner", "nat-rev", "--sleep", "0"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert p_claude.returncode == 0, f"stdout={p_claude.stdout}\nstderr={p_claude.stderr}"
    cap_claude = json.loads(claude_capture.read_text(encoding="utf-8"))
    assert cap_claude["argv"][1] == "-p"
    assert cap_claude["env"]["FORGE_DRIVER_MANAGED"] == "1"
    assert cap_claude["env"]["FORGE_MODE"] == "REVIEW"
    assert cap_claude["env"]["FORGE_TASK_ID"] == "T101"
    assert "status: DONE" in (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert _git(host, "rev-parse", "HEAD") == _git(bare, "rev-parse", "refs/heads/dev/auto-dev")

    # Run native opencode with --harness-timeout 1 on fresh host
    host_to, bare_to = _init_host_with_runtime(tmp_path / "run_timeout")
    p_to = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "opencode", "--owner", "nat-to", "--harness-timeout", "1", "--sleep", "0"],
        cwd=host_to,
        env=env,
        capture_output=True,
        text=True,
    )
    assert p_to.returncode == 124, f"stdout={p_to.stdout}\nstderr={p_to.stderr}"
    assert "[forge:driver] UNKNOWN_TIMEOUT" in p_to.stdout
    lock_to_local = json.loads((host_to / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock_to_local["status"] == "unlocked"
    remote_to_head = _git(bare_to, "rev-parse", "refs/heads/dev/auto-dev")
    lock_to_remote = json.loads(_git(bare_to, "show", f"{remote_to_head}:.agents/lock.json"))
    assert lock_to_remote["status"] == "unlocked"
    tasks_to = (host_to / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert "status: TODO" in tasks_to
    assert "fail_count: 0" in tasks_to


# contract: F9-C4
def test_fresh_host_natural_intent_entry_stop_revoke_and_full_lifecycle(tmp_path: Path):
    """Fresh host supports read-only status/project-decide, explicit_stop/revoked halt without harness, and full Driver-managed lifecycle with tamper rejection."""
    host, bare = _init_host_with_runtime(tmp_path / "natural_host")
    shim_bin = tmp_path / "nat_bin"
    canary_file = tmp_path / "harness_was_invoked.flag"
    env = _isolated_git_env(tmp_path, extra_bin=shim_bin)

    # 1. Read-only status & project-decide must not mutate repository or protocol state
    head_before = _git(host, "rev-parse", "HEAD")
    tasks_before = (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    lock_before = (host / ".agents/lock.json").read_text(encoding="utf-8")
    prog_before = (host / ".agents/current/PROGRESS.jsonl").read_text(encoding="utf-8")

    st = subprocess.run([sys.executable, ".agents/scripts/proto.py", "status"], cwd=host, env=env, capture_output=True, text=True)
    assert st.returncode == 0, st.stderr
    pd = subprocess.run([sys.executable, ".agents/scripts/proto.py", "project-decide", "--json"], cwd=host, env=env, capture_output=True, text=True)
    assert pd.returncode == 0, pd.stderr
    assert json.loads(pd.stdout)["project_action"] == "EXECUTE_SLICE"
    assert _git(host, "rev-parse", "HEAD") == head_before
    assert _git(host, "status", "--porcelain") == ""
    assert (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8") == tasks_before
    assert (host / ".agents/lock.json").read_text(encoding="utf-8") == lock_before
    assert (host / ".agents/current/PROGRESS.jsonl").read_text(encoding="utf-8") == prog_before

    # 2. Canary codex shim proves explicit_stop and authorization_revoked stop cleanly without invoking harness
    _write_exec_shim(
        shim_bin / "codex",
        f"""from pathlib import Path
Path({str(canary_file)!r}).write_text("invoked", encoding="utf-8")
raise SystemExit(99)
""",
    )

    cfg_stop = subprocess.run([sys.executable, ".agents/scripts/proto.py", "configure", "--stop", "--json"], cwd=host, env=env, capture_output=True, text=True)
    assert cfg_stop.returncode == 0, cfg_stop.stderr
    p_stop = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "codex", "--owner", "nat-stop", "--sleep", "0"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert p_stop.returncode == 0, f"stdout={p_stop.stdout}\nstderr={p_stop.stderr}"
    assert "STOP_REVOKED" in p_stop.stdout
    assert not canary_file.exists()

    cfg_rev = subprocess.run([sys.executable, ".agents/scripts/proto.py", "configure", "--revoke", "--json"], cwd=host, env=env, capture_output=True, text=True)
    assert cfg_rev.returncode == 0, cfg_rev.stderr
    p_rev = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "codex", "--owner", "nat-revoked", "--sleep", "0"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert p_rev.returncode == 0, f"stdout={p_rev.stdout}\nstderr={p_rev.stderr}"
    assert "STOP_REVOKED" in p_rev.stdout
    assert not canary_file.exists()

    # Re-authorize and sync commit to bare origin
    cfg_res = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "configure", "--resume", "--authorization-ref", "auth-fresh-2", "--json"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert cfg_res.returncode == 0, cfg_res.stderr
    _git(host, "-c", "credential.helper=", "add", ".agents/config.json")
    _git(host, "-c", "credential.helper=", "commit", "-m", "chore: resume fresh authorization")
    _git(host, "-c", "credential.helper=", "push", "origin", "dev/auto-dev")

    # 3. Full Driver-managed lifecycle: IMPLEMENT -> IN_REVIEW -> REJECT -> Tamper Rejected -> IMPLEMENT fix -> APPROVE -> DONE
    mode_file = tmp_path / "shim_mode.txt"
    _write_exec_shim(
        shim_bin / "codex",
        f"""import json, os
from pathlib import Path
mode = Path({str(mode_file)!r}).read_text(encoding="utf-8").strip()
rf = Path(os.environ["FORGE_RESULT_FILE"])
rf.parent.mkdir(parents=True, exist_ok=True)
if mode == "impl_v1":
    Path("app.py").write_text("def add(a, b):\\n    return a + b\\n", encoding="utf-8")
elif mode == "tamper":
    tp = Path(".agents/current/TASKS.yaml")
    tp.write_text(tp.read_text(encoding="utf-8").replace("status: TODO", "status: DONE", 1), encoding="utf-8")
elif mode == "impl_v2":
    Path("app.py").write_text('def add(a, b):\\n    \"\"\"Return sum of a and b.\"\"\"\\n    return a + b\\n', encoding="utf-8")
rf.write_text(json.dumps({{
    "schema_version": 1,
    "delivery_type": "implement",
    "task_id": os.environ["FORGE_TASK_ID"],
    "owner": os.environ["FORGE_OWNER"],
    "epoch": int(os.environ["FORGE_CLAIMED_EPOCH"]),
    "verdict": "PASS",
    "summary": f"codex step {{mode}}",
}}), encoding="utf-8")
""",
    )
    _write_exec_shim(
        shim_bin / "claude",
        f"""import json, os
from pathlib import Path
mode = Path({str(mode_file)!r}).read_text(encoding="utf-8").strip()
rf = Path(os.environ["FORGE_RESULT_FILE"])
rf.parent.mkdir(parents=True, exist_ok=True)
if mode == "reject":
    payload = {{
        "schema_version": 1,
        "delivery_type": "review",
        "task_id": os.environ["FORGE_TASK_ID"],
        "owner": os.environ["FORGE_OWNER"],
        "epoch": int(os.environ["FORGE_CLAIMED_EPOCH"]),
        "verdict": "REJECT",
        "summary": "Missing docstring on add()",
        "findings": [{{"severity": "P1", "message": "Add docstring to add()"}}],
        "required_obligations_passed": False,
    }}
else:
    payload = {{
        "schema_version": 1,
        "delivery_type": "review",
        "task_id": os.environ["FORGE_TASK_ID"],
        "owner": os.environ["FORGE_OWNER"],
        "epoch": int(os.environ["FORGE_CLAIMED_EPOCH"]),
        "verdict": "APPROVE",
        "summary": "Verified fix and docstring on add()",
        "findings": [],
        "required_obligations_passed": True,
    }}
rf.write_text(json.dumps(payload), encoding="utf-8")
""",
    )

    # Round 1: IMPLEMENT -> IN_REVIEW
    mode_file.write_text("impl_v1", encoding="utf-8")
    r1 = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "codex", "--owner", "nat-w1", "--sleep", "0"],
        cwd=host, env=env, capture_output=True, text=True,
    )
    assert r1.returncode == 0, f"r1 failed: {r1.stdout}\n{r1.stderr}"
    assert "status: IN_REVIEW" in (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")

    # Round 2: REVIEW REJECT -> TODO (review_rounds: 1)
    mode_file.write_text("reject", encoding="utf-8")
    r2 = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "claude", "--owner", "nat-r1", "--sleep", "0"],
        cwd=host, env=env, capture_output=True, text=True,
    )
    assert r2.returncode == 0, f"r2 failed: {r2.stdout}\n{r2.stderr}"
    tasks_after_rej = (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert "status: TODO" in tasks_after_rej
    assert "review_rounds: 1" in tasks_after_rej

    # Round 3: Direct tampering by rogue worker -> rejected (exit 4, WORKER_STATE_TAMPERED), lock unlocked
    mode_file.write_text("tamper", encoding="utf-8")
    r3 = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "codex", "--owner", "nat-rogue", "--sleep", "0"],
        cwd=host, env=env, capture_output=True, text=True,
    )
    assert r3.returncode == 4, f"r3 expected 4: {r3.stdout}\n{r3.stderr}"
    assert "WORKER_STATE_TAMPERED" in (r3.stdout + r3.stderr)
    assert json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))["status"] == "unlocked"
    _git(host, "-c", "credential.helper=", "checkout", "--", ".agents/current/TASKS.yaml")

    # Round 4: IMPLEMENT fix -> IN_REVIEW
    mode_file.write_text("impl_v2", encoding="utf-8")
    r4 = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "codex", "--owner", "nat-w2", "--sleep", "0"],
        cwd=host, env=env, capture_output=True, text=True,
    )
    assert r4.returncode == 0, f"r4 failed: {r4.stdout}\n{r4.stderr}"
    assert "status: IN_REVIEW" in (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")

    # Round 5: REVIEW APPROVE -> DONE
    mode_file.write_text("approve", encoding="utf-8")
    r5 = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "claude", "--owner", "nat-r2", "--sleep", "0"],
        cwd=host, env=env, capture_output=True, text=True,
    )
    assert r5.returncode == 0, f"r5 failed: {r5.stdout}\n{r5.stderr}"
    assert "status: DONE" in (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))["status"] == "unlocked"
    assert _git(host, "rev-parse", "HEAD") == _git(bare, "rev-parse", "refs/heads/dev/auto-dev")
