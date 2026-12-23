"""Forge v0.4.5 / v0.4.6 M3 (I-C1 & I-C2): Hosting Neutrality, Bare Git Authority & Real Gitea 1.23.7 Unified Lifecycle tests."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))
from forge_lib import hosting  # noqa: E402


def _isolated_git_env(tmp_path: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    git_home = tmp_path / "_git_home"
    xdg_config = git_home / ".config"
    xdg_config.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["HOME"] = str(git_home)
    env["XDG_CONFIG_HOME"] = str(xdg_config)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra:
        env.update(extra)
    return env


def _git(
    cwd: Path,
    *args: str,
    env: dict[str, str],
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "credential.helper=", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=check,
    )


def _install_runtime(dst_repo: Path) -> None:
    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["runtime_assets"]:
        src = REPO_ROOT / entry["src"]
        dst = dst_repo / entry["dst"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if entry.get("executable"):
            dst.chmod(0o755)


def _seal_release(
    repo: Path,
    *,
    goal_id: str,
    clause_id: str,
    candidate_sha: str,
    evidence_rel: str,
    verifier: str,
    env: dict[str, str],
) -> str:
    ev_file = repo / evidence_rel
    ev_file.parent.mkdir(parents=True, exist_ok=True)
    ev_bytes = f"Verified {goal_id} candidate {candidate_sha}\n".encode("utf-8")
    ev_file.write_bytes(ev_bytes)
    ev_sha = hashlib.sha256(ev_bytes).hexdigest()
    release_doc = {
        "schema_version": 1,
        "goal_id": goal_id,
        "candidate": candidate_sha,
        "results": {
            clause_id: {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "proto.py run-verify --task-id T101",
                "observation": f"Candidate {candidate_sha[:12]} passed target verification.",
                "verifier": verifier,
                "artifact": evidence_rel,
                "sha256": ev_sha,
            }
        },
    }
    (repo / ".agents/current/RELEASE.json").write_text(
        json.dumps(release_doc, indent=2) + "\n", encoding="utf-8"
    )
    tasks_path = repo / ".agents/current/TASKS.yaml"
    tasks_txt = tasks_path.read_text(encoding="utf-8")
    tasks_txt = tasks_txt.replace("id: T999\n    milestone: M2\n    title: Release gate\n    status: TODO", "id: T999\n    milestone: M2\n    title: Release gate\n    status: DONE")
    tasks_path.write_text(tasks_txt, encoding="utf-8")

    lock_path = repo / ".agents/lock.json"
    lock_doc = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_doc["status"] = "completed"
    lock_doc["owner"] = ""
    lock_doc["task_id"] = ""
    lock_doc["expire_at"] = ""
    lock_path.write_text(json.dumps(lock_doc, indent=2) + "\n", encoding="utf-8")

    _git(repo, "add", "-A", env=env)
    _git(repo, "commit", "-m", f"chore(release): seal {goal_id} RELEASE.json", env=env)
    return _git(repo, "rev-parse", "HEAD", env=env).stdout.strip()


def _bootstrap_bare_authority(tmp_path: Path, *, install_hook_via_proto: bool = False) -> tuple[Path, Path, Path]:
    git_env = _isolated_git_env(tmp_path)
    bare = tmp_path / "authority.git"
    subprocess.run(
        ["git", "-c", "credential.helper=", "init", "--bare", "--initial-branch=main", str(bare)],
        env=git_env,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    if not install_hook_via_proto:
        hosting.install_bare_receive_hook(bare, default_branch="main")

    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "--initial-branch=main", env=git_env)
    _git(seed, "config", "user.name", "Seed", env=git_env)
    _git(seed, "config", "user.email", "seed@local", env=git_env)
    _git(seed, "remote", "add", "origin", str(bare), env=git_env)
    _install_runtime(seed)

    cfg = {
        "schema_version": 1,
        "project_name": "BareDemo",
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
        },
        "project_policy": {
            "mode": "single_goal",
            "authorization_revoked": False,
            "explicit_stop": False,
            "authorization_ref": "bare-auth-1",
            "allowed_sources": ["design_doc"],
            "input_sources": {"design_globs": [], "external_feed": "", "writeback_sink": "", "github_enabled": False, "github_repo": ""},
        },
    }
    (seed / ".agents/config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (seed / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 1, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}, indent=2) + "\n",
        encoding="utf-8",
    )
    cur = seed / ".agents/current"
    cur.mkdir(parents=True, exist_ok=True)
    (cur / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Bare Git unified lifecycle verified.\n", encoding="utf-8")
    (cur / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (cur / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    (cur / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {"G1-C1": {"criterion": "ok", "applicability": "REQUIRED", "environment": "TARGET"}}}, indent=2) + "\n",
        encoding="utf-8",
    )
    (cur / "TASKS.yaml").write_text(
        """goal_id: G1
tasks:
  - id: T101
    milestone: M1
    title: Bare task
    status: TODO
    write_scope:
      - work.txt
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: python3 -c "from pathlib import Path; assert Path('work.txt').read_text().strip() == 'ok'"
  - id: T999
    milestone: M2
    title: Release gate
    status: TODO
    write_scope:
      - .agents/current/RELEASE.json
      - .agents/current/evidence/**
    depends_on: [T101]
    fail_count: 0
    review_rounds: 0
    verify_cmd: python3 .agents/scripts/proto.py check --require-release
""",
        encoding="utf-8",
    )
    (seed / ".gitignore").write_text(".tmp/\n", encoding="utf-8")
    (seed / "work.txt").write_text("init\n", encoding="utf-8")
    _git(seed, "add", "-A", env=git_env)
    _git(seed, "commit", "-m", "chore: initial bare seed", env=git_env)
    env_trusted = _isolated_git_env(tmp_path, {"FORGE_TRUSTED_INTEGRATOR": "1"})
    subprocess.run(
        ["git", "-c", "credential.helper=", "push", "-u", "origin", "main"],
        cwd=seed,
        env=env_trusted,
        check=True,
        capture_output=True,
    )
    _git(seed, "checkout", "-b", "dev/auto-dev", env=git_env)
    _git(seed, "push", "-u", "origin", "dev/auto-dev", env=git_env)

    node_a = tmp_path / "node_a"
    node_b = tmp_path / "node_b"
    subprocess.run(
        ["git", "-c", "credential.helper=", "clone", "-b", "dev/auto-dev", str(bare), str(node_a)],
        env=git_env,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    subprocess.run(
        ["git", "-c", "credential.helper=", "clone", "-b", "dev/auto-dev", str(bare), str(node_b)],
        env=git_env,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    for n, name in ((node_a, "NodeA"), (node_b, "NodeB")):
        _git(n, "config", "user.name", name, env=git_env)
        _git(n, "config", "user.email", f"{name.lower()}@local", env=git_env)
    return bare, node_a, node_b


def test_detect_git_authority_providers(tmp_path: Path):
    git_env = _isolated_git_env(tmp_path)
    bare, node_a, _ = _bootstrap_bare_authority(tmp_path)
    out = subprocess.check_output(
        [sys.executable, ".agents/scripts/proto.py", "inspect-authority", "--json"],
        cwd=node_a,
        env=git_env,
        text=True,
    )
    info = json.loads(out)
    assert info["provider"] == "bare_local"
    assert info["transport"] == "file"
    assert info["has_remote"] is True
    assert info["integration_branch"] == "dev/auto-dev"


# contract: F8-C1
# contract: F9-C1
def test_bare_git_unified_lifecycle_contention_release_gate_and_archive(tmp_path: Path):
    """I-C1: Unified Bare Git lifecycle via proto.py setup-bare-guard, 2-node contention, expired takeover,
    unsealed integrate-bare REJECTION, Driver-managed forge-loop.sh completion + RELEASE.json seal,
    atomic integrate-bare update-ref, and proto.py archive."""
    git_env = _isolated_git_env(tmp_path)
    bare, node_a, node_b = _bootstrap_bare_authority(tmp_path, install_hook_via_proto=True)

    # 0. Install pre-receive guard via unified proto.py CLI
    guard_out = subprocess.check_output(
        [sys.executable, ".agents/scripts/proto.py", "setup-bare-guard", "--bare-repo", str(bare), "--default-branch", "main", "--json"],
        cwd=node_a,
        env=git_env,
        text=True,
    )
    guard_res = json.loads(guard_out)
    assert guard_res["status"] == "INSTALLED"
    assert Path(guard_res["hook_path"]).is_file()

    # 1. Both Node A and Node B race to claim T101 at epoch 1
    subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "node-a", "--task-id", "T101", "--expected-epoch", "1"],
        cwd=node_a,
        env=git_env,
        check=True,
    )
    _git(node_a, "add", ".agents/lock.json", env=git_env)
    _git(node_a, "commit", "-m", "chore: lock node-a epoch 2", env=git_env)
    _git(node_a, "push", "origin", "dev/auto-dev", env=git_env)

    subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "node-b", "--task-id", "T101", "--expected-epoch", "1"],
        cwd=node_b,
        env=git_env,
        check=True,
    )
    _git(node_b, "add", ".agents/lock.json", env=git_env)
    _git(node_b, "commit", "-m", "chore: lock node-b epoch 2", env=git_env)
    p_race = _git(node_b, "push", "origin", "dev/auto-dev", env=git_env, check=False)
    assert p_race.returncode != 0  # Non-fast-forward CAS rejection!

    # 2. Simulate expired lease on Node A -> Node B syncs and takes over
    lock_a = json.loads((node_a / ".agents/lock.json").read_text(encoding="utf-8"))
    lock_a["expire_at"] = "2020-01-01T00:00:00Z"
    (node_a / ".agents/lock.json").write_text(json.dumps(lock_a, indent=2) + "\n", encoding="utf-8")
    _git(node_a, "add", ".agents/lock.json", env=git_env)
    _git(node_a, "commit", "-m", "chore: simulate expired lease", env=git_env)
    _git(node_a, "push", "origin", "dev/auto-dev", env=git_env)

    _git(node_b, "fetch", "origin", "dev/auto-dev", env=git_env)
    _git(node_b, "reset", "--hard", "origin/dev/auto-dev", env=git_env)
    p_exp = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "node-b", "--task-id", "T101"],
        cwd=node_b,
        env=git_env,
    )
    assert p_exp.returncode in (0, 2)
    _git(node_b, "add", "-A", env=git_env)
    _git(node_b, "commit", "-m", "chore: node-b expired takeover", env=git_env)
    _git(node_b, "push", "origin", "dev/auto-dev", env=git_env)

    # Stale write from Node A must be rejected
    (node_a / "work.txt").write_text("stale\n", encoding="utf-8")
    _git(node_a, "add", "work.txt", env=git_env)
    _git(node_a, "commit", "-m", "stale write from node-a", env=git_env)
    p_stale = _git(node_a, "push", "origin", "dev/auto-dev", env=git_env, check=False)
    assert p_stale.returncode != 0

    # 3. Direct unprivileged worker push to protected default branch `main` MUST be rejected by pre-receive hook
    p_direct_main = _git(node_b, "push", "origin", "HEAD:refs/heads/main", env=git_env, check=False)
    assert p_direct_main.returncode != 0
    assert "REJECTED" in p_direct_main.stderr

    # 4. Unsealed proto.py integrate-bare MUST be REJECTED before RELEASE.json
    p_unsealed = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "integrate-bare", "--bare-repo", str(bare), "--json"],
        cwd=node_b,
        env=git_env,
        capture_output=True,
        text=True,
    )
    assert p_unsealed.returncode != 0
    unsealed_res = json.loads(p_unsealed.stdout)
    assert unsealed_res["status"] == "REJECTED"
    assert unsealed_res["reason"] == "RELEASE_GATE_FAILED"

    # Release node-b's takeover lease so Driver-managed forge-loop.sh can claim & settle T101 cleanly
    subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "unlock"],
        cwd=node_b,
        env=git_env,
        check=True,
    )
    _git(node_b, "add", ".agents/lock.json", env=git_env)
    _git(node_b, "commit", "-m", "chore: unlock node-b before driver-managed loop", env=git_env)
    _git(node_b, "push", "origin", "dev/auto-dev", env=git_env)

    # 5. Complete T101 via Driver-managed forge-loop.sh (IMPLEMENT + independent REVIEW)
    worker_script = tmp_path / "bare_worker.py"
    worker_script.write_text(
        """import json, os
from pathlib import Path

mode = os.environ.get("FORGE_MODE", "IMPLEMENT").upper()
task_id = os.environ["FORGE_TASK_ID"]
owner = os.environ["FORGE_OWNER"]
epoch = int(os.environ["FORGE_CLAIMED_EPOCH"])
result_file = Path(os.environ["FORGE_RESULT_FILE"])

if mode == "IMPLEMENT":
    Path("work.txt").write_text("ok\\n", encoding="utf-8")
    payload = {
        "schema_version": 1,
        "delivery_type": "implement",
        "verdict": "READY_FOR_REVIEW",
        "task_id": task_id,
        "owner": owner,
        "epoch": epoch,
        "summary": "Implemented work.txt on bare Git authority.",
    }
else:
    assert Path("work.txt").read_text(encoding="utf-8").strip() == "ok"
    payload = {
        "schema_version": 1,
        "delivery_type": "review",
        "verdict": "APPROVE",
        "required_obligations_passed": True,
        "task_id": task_id,
        "owner": owner,
        "epoch": epoch,
        "summary": "Independent review approved work.txt.",
    }

result_file.parent.mkdir(parents=True, exist_ok=True)
result_file.write_text(json.dumps(payload, indent=2) + "\\n", encoding="utf-8")
""",
        encoding="utf-8",
    )
    loop_env = {**git_env, "FORGE_HARNESS_CMD": f"{sys.executable} {worker_script}"}
    r_impl = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "custom", "--owner", "bare-impl", "--sleep", "0"],
        cwd=node_b,
        env=loop_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r_impl.returncode == 0, f"Bare IMPLEMENT failed:\n{r_impl.stdout}\n{r_impl.stderr}"
    assert "status: IN_REVIEW" in (node_b / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")

    r_rev = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "custom", "--owner", "bare-reviewer", "--sleep", "0"],
        cwd=node_b,
        env=loop_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r_rev.returncode == 0, f"Bare REVIEW failed:\n{r_rev.stdout}\n{r_rev.stderr}"
    assert "status: DONE" in (node_b / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")

    # 6. Seal RELEASE.json and push to bare authority
    candidate_sha = _git(node_b, "rev-parse", "HEAD", env=git_env).stdout.strip()
    dev_head = _seal_release(
        node_b,
        goal_id="G1",
        clause_id="G1-C1",
        candidate_sha=candidate_sha,
        evidence_rel=".agents/current/evidence/bare-g1.txt",
        verifier="bare-release-verifier",
        env=git_env,
    )
    _git(node_b, "push", "origin", "dev/auto-dev", env=git_env)

    # 7. Policy stop check: explicit_stop must reject integrate-bare
    cfg_path = node_b / ".agents/config.json"
    cfg_orig = cfg_path.read_text(encoding="utf-8")
    cfg_stopped = json.loads(cfg_orig)
    cfg_stopped["project_policy"]["explicit_stop"] = True
    cfg_path.write_text(json.dumps(cfg_stopped, indent=2) + "\n", encoding="utf-8")
    p_stop = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "integrate-bare", "--bare-repo", str(bare), "--json"],
        cwd=node_b,
        env=git_env,
        capture_output=True,
        text=True,
    )
    assert p_stop.returncode != 0
    assert "STOP_REVOKED" in p_stop.stdout
    cfg_path.write_text(cfg_orig, encoding="utf-8")

    # 8. RELEASE-gated proto.py integrate-bare succeeds atomically and confirms readback
    p_integ = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "integrate-bare", "--bare-repo", str(bare), "--source-ref", "refs/heads/dev/auto-dev", "--target-branch", "main", "--json"],
        cwd=node_b,
        env=git_env,
        capture_output=True,
        text=True,
    )
    assert p_integ.returncode == 0, f"integrate-bare failed:\n{p_integ.stdout}\n{p_integ.stderr}"
    integ = json.loads(p_integ.stdout)
    assert integ["status"] == "INTEGRATED"
    assert integ["confirmed_sha"] == dev_head
    assert _git(bare, "rev-parse", "refs/heads/main", env=git_env).stdout.strip() == dev_head

    # 9. Complete lifecycle with proto.py archive
    p_arch = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "archive"],
        cwd=node_b,
        env=git_env,
        capture_output=True,
        text=True,
    )
    assert p_arch.returncode == 0, f"archive failed:\n{p_arch.stdout}\n{p_arch.stderr}"
    assert (node_b / ".agents/archive/G1/RELEASE.json").is_file()
    assert json.loads((node_b / ".agents/lock.json").read_text(encoding="utf-8"))["status"] == "halted"


def _gitea_live_creds() -> dict | None:
    creds_path = Path(
        os.environ.get(
            "FORGE_GITEA_CREDS_PATH",
            "/working_dir/c_ffdbb8588e7088de/forge_env/gitea_creds.json",
        )
    )
    if not creds_path.is_file():
        return None
    try:
        creds = json.loads(creds_path.read_text(encoding="utf-8"))
        with urllib.request.urlopen(f"{creds['url']}/api/v1/version", timeout=2) as r:
            if r.status == 200:
                return creds
    except Exception:
        return None
    return None


# contract: F8-C2
# contract: F9-C2
def test_real_gitea_instance_unified_lifecycle_end_to_end(tmp_path: Path):
    """I-C2: Real local Gitea 1.23.7 unified lifecycle:
    discover-inputs -> Driver-managed forge-loop.sh (IMPLEMENT + independent REVIEW) -> RELEASE.json seal
    -> PR + independent Gitea review -> proto.py integrate-gitea -> record-writeback + idempotent execute-writeback."""
    creds = _gitea_live_creds()
    if creds is None:
        pytest.skip("No live local Gitea instance available in this runner environment.")

    git_env = _isolated_git_env(tmp_path)
    admin = hosting.GiteaClient(creds["url"], creds["admin_token"])
    reviewer = hosting.GiteaClient(creds["url"], creds["reviewer_token"])

    ver = admin.version()
    assert "version" in ver

    repo_name = f"forge-e2e-{int(time.time())}"
    owner = creds["admin_user"]
    admin.create_repo(repo_name, private=False, auto_init=True)
    admin.add_collaborator(owner, repo_name, creds["reviewer_user"], permission="write")

    # Clone initialized repo over HTTP from Gitea (isolated Git env, zero host credentials)
    remote_url = f"http://{creds['admin_user']}:{creds['admin_token']}@127.0.0.1:3000/{owner}/{repo_name}.git"
    work = tmp_path / repo_name
    subprocess.run(
        ["git", "-c", "credential.helper=", "clone", remote_url, str(work)],
        env=git_env,
        check=True,
        capture_output=True,
    )
    _git(work, "config", "user.name", "Forge Admin", env=git_env)
    _git(work, "config", "user.email", "admin@forge.local", env=git_env)
    _install_runtime(work)

    # Configure Gitea input source in .agents/config.json
    cfg = {
        "schema_version": 1,
        "project_name": repo_name,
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
        },
        "project_policy": {
            "mode": "single_goal",
            "authorization_revoked": False,
            "explicit_stop": False,
            "authorization_ref": "gitea-auth-1",
            "allowed_sources": ["gitea_issue"],
            "input_sources": {
                "design_globs": [],
                "external_feed": "",
                "writeback_sink": "gitea",
                "github_enabled": False,
                "github_repo": "",
                "gitea_enabled": True,
                "gitea_url": creds["url"],
                "gitea_repo": f"{owner}/{repo_name}",
            },
        },
    }
    (work / ".agents/config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (work / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 1, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}, indent=2) + "\n",
        encoding="utf-8",
    )
    cur = work / ".agents/current"
    cur.mkdir(parents=True, exist_ok=True)
    (cur / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Gitea unified lifecycle verified.\n", encoding="utf-8")
    (cur / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
    (cur / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    (cur / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {"G1-C1": {"criterion": "greet ok", "applicability": "REQUIRED", "environment": "TARGET"}}}, indent=2) + "\n",
        encoding="utf-8",
    )
    (cur / "TASKS.yaml").write_text(
        """goal_id: G1
tasks:
  - id: T101
    milestone: M1
    title: Implement greet helper
    status: TODO
    write_scope:
      - hello.py
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: python3 -c "import hello; assert hello.greet() == 'hello from gitea'"
  - id: T999
    milestone: M2
    title: Release gate
    status: TODO
    write_scope:
      - .agents/current/RELEASE.json
      - .agents/current/evidence/**
    depends_on: [T101]
    fail_count: 0
    review_rounds: 0
    verify_cmd: python3 .agents/scripts/proto.py check --require-release
""",
        encoding="utf-8",
    )
    (work / ".gitignore").write_text(".tmp/\n", encoding="utf-8")
    (work / "hello.py").write_text("def greet():\n    return ''\n", encoding="utf-8")

    # 1. Create real Issue on Gitea and verify proto.py discover-inputs
    issue = admin.create_issue(owner, repo_name, title="Add greeting helper", body="Implement greet() in hello.py")
    issue_num = int(issue["number"])
    expected_source_id = f"gitea:{owner}/{repo_name}#{issue_num}"

    # 1a. Missing FORGE_GITEA_TOKEN must surface explicit error (never silently empty)
    env_no_tok = {k: v for k, v in git_env.items() if k != "FORGE_GITEA_TOKEN"}
    disc_err_out = subprocess.check_output(
        [sys.executable, ".agents/scripts/proto.py", "discover-inputs", "--json"],
        cwd=work,
        env=env_no_tok,
        text=True,
    )
    disc_err = json.loads(disc_err_out)
    assert disc_err["source_error"] is True
    assert disc_err["discovery_status"] == "ERROR"
    assert any("FORGE_GITEA_TOKEN" in e for e in disc_err["errors"])

    # 1b. With FORGE_GITEA_TOKEN, discover-inputs natively discovers gitea:<owner>/<repo>#<N>
    gitea_env = {**git_env, "FORGE_GITEA_TOKEN": creds["admin_token"]}
    disc_out = subprocess.check_output(
        [sys.executable, ".agents/scripts/proto.py", "discover-inputs", "--json"],
        cwd=work,
        env=gitea_env,
        text=True,
    )
    disc = json.loads(disc_out)
    assert disc["source_error"] is False
    assert disc["discovery_status"] == "OK"
    assert disc["gitea_discovery_effective"] is True
    assert any(it["source_id"] == expected_source_id and it["source_type"] == "gitea_issue" for it in disc["actionable"])

    # 2. Create dev/auto-dev branch, push seed, and execute Driver-managed IMPLEMENT + independent REVIEW
    _git(work, "checkout", "-b", "dev/auto-dev", env=git_env)
    _git(work, "add", "-A", env=git_env)
    _git(work, "commit", "-m", "chore: seed gitea forge goal G1", env=git_env)
    _git(work, "push", "-u", "origin", "dev/auto-dev", env=git_env)

    worker_script = tmp_path / "gitea_worker.py"
    worker_script.write_text(
        """import json, os
from pathlib import Path

mode = os.environ.get("FORGE_MODE", "IMPLEMENT").upper()
task_id = os.environ["FORGE_TASK_ID"]
owner = os.environ["FORGE_OWNER"]
epoch = int(os.environ["FORGE_CLAIMED_EPOCH"])
result_file = Path(os.environ["FORGE_RESULT_FILE"])

if mode == "IMPLEMENT":
    Path("hello.py").write_text("def greet():\\n    return 'hello from gitea'\\n", encoding="utf-8")
    payload = {
        "schema_version": 1,
        "delivery_type": "implement",
        "verdict": "READY_FOR_REVIEW",
        "task_id": task_id,
        "owner": owner,
        "epoch": epoch,
        "summary": "Implemented greet() for Gitea issue.",
    }
else:
    assert "hello from gitea" in Path("hello.py").read_text(encoding="utf-8")
    payload = {
        "schema_version": 1,
        "delivery_type": "review",
        "verdict": "APPROVE",
        "required_obligations_passed": True,
        "task_id": task_id,
        "owner": owner,
        "epoch": epoch,
        "summary": "Independent review passed for greet().",
    }

result_file.parent.mkdir(parents=True, exist_ok=True)
result_file.write_text(json.dumps(payload, indent=2) + "\\n", encoding="utf-8")
""",
        encoding="utf-8",
    )
    loop_env = {**gitea_env, "FORGE_HARNESS_CMD": f"{sys.executable} {worker_script}"}
    r1 = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "custom", "--owner", "gitea-impl", "--sleep", "0"],
        cwd=work,
        env=loop_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r1.returncode == 0, f"Gitea IMPLEMENT failed:\n{r1.stdout}\n{r1.stderr}"

    r2 = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--once", "--harness", "custom", "--owner", "gitea-reviewer", "--sleep", "0"],
        cwd=work,
        env=loop_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r2.returncode == 0, f"Gitea REVIEW failed:\n{r2.stdout}\n{r2.stderr}"

    # 3. Open PR on Gitea; unsealed integrate-gitea MUST be rejected before RELEASE.json
    candidate_sha = _git(work, "rev-parse", "HEAD", env=git_env).stdout.strip()
    pr = admin.create_pull_request(
        owner,
        repo_name,
        head="dev/auto-dev",
        base="main",
        title="feat: add greet helper",
        body=f"Closes #{issue_num}",
    )
    pr_num = int(pr["number"])

    p_unsealed = subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "integrate-gitea",
            "--url",
            creds["url"],
            "--repo",
            f"{owner}/{repo_name}",
            "--pr-number",
            str(pr_num),
            "--head-sha",
            candidate_sha,
            "--json",
        ],
        cwd=work,
        env=gitea_env,
        capture_output=True,
        text=True,
    )
    assert p_unsealed.returncode != 0
    assert json.loads(p_unsealed.stdout)["reason"] == "RELEASE_GATE_FAILED"

    # 4. Seal RELEASE.json, push branch, independent Gitea reviewer approves PR
    head_sha = _seal_release(
        work,
        goal_id="G1",
        clause_id="G1-C1",
        candidate_sha=candidate_sha,
        evidence_rel=".agents/current/evidence/gitea-g1.txt",
        verifier="gitea-release-verifier",
        env=git_env,
    )
    _git(work, "push", "origin", "dev/auto-dev", env=git_env)

    rev = reviewer.submit_pr_review(owner, repo_name, pr_num, event="APPROVED", body="Independent Gitea review passed.")
    assert rev.get("state") == "APPROVED"

    # 4b. Unverified post-candidate commit sharing ancestry MUST be rejected by integrate-gitea BEFORE any status/merge
    _git(work, "checkout", "-b", "unverified-gitea-sneak", head_sha, env=git_env)
    (work / "hello.py").write_text("def greet():\n    return 'sneaky unverified change'\n", encoding="utf-8")
    _git(work, "add", "hello.py", env=git_env)
    _git(work, "commit", "-m", "feat: unverified post-candidate change", env=git_env)
    sneak_gitea_sha = _git(work, "rev-parse", "HEAD", env=git_env).stdout.strip()
    _git(work, "checkout", "dev/auto-dev", env=git_env)

    p_gitea_sneak = subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "integrate-gitea",
            "--url",
            creds["url"],
            "--repo",
            f"{owner}/{repo_name}",
            "--pr-number",
            str(pr_num),
            "--head-sha",
            sneak_gitea_sha,
            "--status-context",
            "forge/protocol-gate",
            "--json",
        ],
        cwd=work,
        env=gitea_env,
        capture_output=True,
        text=True,
    )
    assert p_gitea_sneak.returncode != 0
    gitea_sneak_res = json.loads(p_gitea_sneak.stdout)
    assert gitea_sneak_res["status"] == "REJECTED"
    assert "CANDIDATE_CONTENT_MISMATCH" in gitea_sneak_res["reason"]

    # 5. Run unified proto.py integrate-gitea (validates RELEASE.json, posts commit status, merges bound to head_sha)
    p_ig = subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "integrate-gitea",
            "--url",
            creds["url"],
            "--repo",
            f"{owner}/{repo_name}",
            "--pr-number",
            str(pr_num),
            "--head-sha",
            head_sha,
            "--status-context",
            "forge/protocol-gate",
            "--json",
        ],
        cwd=work,
        env=gitea_env,
        capture_output=True,
        text=True,
    )
    assert p_ig.returncode == 0, f"integrate-gitea failed:\n{p_ig.stdout}\n{p_ig.stderr}"
    ig_res = json.loads(p_ig.stdout)
    assert ig_res["status"] == "INTEGRATED"
    assert ig_res["commit_status"]["status"] == "success"
    assert ig_res["merge"]["merged"] is True
    assert ig_res["merge"]["head_sha"] == head_sha

    # 6. Run proto.py record-writeback + execute-writeback -> idempotent Gitea issue comment
    wb_id = f"wb-gitea-{issue_num}"
    wb_body = f"Delivered in PR #{pr_num} ({head_sha[:12]})."
    subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "record-writeback",
            "--id",
            wb_id,
            "--source-id",
            expected_source_id,
            "--goal-id",
            "G1",
            "--candidate",
            head_sha,
            "--delivery-state",
            "released",
            "--status",
            "pending",
            "--json",
        ],
        cwd=work,
        env=gitea_env,
        check=True,
        capture_output=True,
        text=True,
    )

    ewb1_out = subprocess.check_output(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "execute-writeback",
            "--id",
            wb_id,
            "--body",
            wb_body,
            "--json",
        ],
        cwd=work,
        env=gitea_env,
        text=True,
    )
    ewb1 = json.loads(ewb1_out)
    assert ewb1["status"] == "completed"
    assert ewb1["provider"] == "gitea"
    assert ewb1["gitea_status"] == "POSTED"

    # Simulate crash/retry after external POST by resetting local status to failed and re-executing
    pstate_path = work / ".agents/project-state.json"
    pstate_doc = json.loads(pstate_path.read_text(encoding="utf-8"))
    for wb in pstate_doc["pending_writebacks"]:
        if wb["id"] == wb_id:
            wb["status"] = "failed"
    pstate_path.write_text(json.dumps(pstate_doc, indent=2) + "\n", encoding="utf-8")

    ewb2_out = subprocess.check_output(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "execute-writeback",
            "--id",
            wb_id,
            "--body",
            wb_body,
            "--json",
        ],
        cwd=work,
        env=gitea_env,
        text=True,
    )
    ewb2 = json.loads(ewb2_out)
    assert ewb2["status"] == "completed"
    assert ewb2["gitea_status"] == "ALREADY_POSTED"
    assert ewb2["reconciled_from_sink"] is True
    assert ewb2["remote_comment_id"] == ewb1["remote_comment_id"]
    comments = admin.list_issue_comments(owner, repo_name, issue_num)
    assert len(comments) == 1


# contract: F10-C1
def test_integrate_bare_and_gitea_reject_unverified_descendant_commits(tmp_path: Path):
    """F10-C1: Both integrate-bare and integrate-gitea must strictly bind the integrated commit
    to RELEASE.json's candidate product_tree_digest and release-seal metadata allowlist, rejecting
    unverified post-candidate product or protected-config changes even when candidate is an ancestor."""
    git_env = _isolated_git_env(tmp_path)
    bare, node_a, _ = _bootstrap_bare_authority(tmp_path)

    # Complete T101 with trusted verify receipt and seal RELEASE.json
    (node_a / "work.txt").write_text("ok\n", encoding="utf-8")
    tasks_path = node_a / ".agents/current/TASKS.yaml"
    tasks_path.write_text(
        tasks_path.read_text(encoding="utf-8").replace(
            "id: T101\n    milestone: M1\n    title: Bare task\n    status: TODO",
            "id: T101\n    milestone: M1\n    title: Bare task\n    status: DONE",
        ),
        encoding="utf-8",
    )
    subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "run-verify", "--task-id", "T101"],
        cwd=node_a,
        env=git_env,
        check=True,
        capture_output=True,
    )
    _git(node_a, "add", "-A", env=git_env)
    _git(node_a, "commit", "-m", "feat: complete T101", env=git_env)
    candidate_sha = _git(node_a, "rev-parse", "HEAD", env=git_env).stdout.strip()

    sealed_head = _seal_release(
        node_a,
        goal_id="G1",
        clause_id="G1-C1",
        candidate_sha=candidate_sha,
        evidence_rel=".agents/current/evidence/f10-c1.txt",
        verifier="f10-verifier",
        env=git_env,
    )
    _git(node_a, "push", "origin", "dev/auto-dev", env=git_env)

    # 1. Unverified descendant commit modifying product file `work.txt` (candidate IS its ancestor!)
    _git(node_a, "checkout", "-b", "sneak-product", sealed_head, env=git_env)
    (node_a / "work.txt").write_text("unverified-post-candidate-mutation\n", encoding="utf-8")
    _git(node_a, "add", "work.txt", env=git_env)
    _git(node_a, "commit", "-m", "feat: sneak unverified product change after release seal", env=git_env)
    sneak_product_sha = _git(node_a, "rev-parse", "HEAD", env=git_env).stdout.strip()
    _git(node_a, "push", "origin", "sneak-product", env=git_env)

    # 2. Unverified descendant commit modifying protected `.agents/config.json` (same product_tree_digest!)
    _git(node_a, "checkout", "-b", "sneak-config", sealed_head, env=git_env)
    cfg_path = node_a / ".agents/config.json"
    cfg_doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg_doc["project_name"] = "TamperedAfterRelease"
    cfg_path.write_text(json.dumps(cfg_doc, indent=2) + "\n", encoding="utf-8")
    _git(node_a, "add", ".agents/config.json", env=git_env)
    _git(node_a, "commit", "-m", "chore: sneak protected config change after release seal", env=git_env)
    sneak_config_sha = _git(node_a, "rev-parse", "HEAD", env=git_env).stdout.strip()
    _git(node_a, "push", "origin", "sneak-config", env=git_env)

    # Return to validated sealed_head on dev/auto-dev
    _git(node_a, "checkout", "dev/auto-dev", env=git_env)
    main_before = _git(bare, "rev-parse", "refs/heads/main", env=git_env).stdout.strip()

    # 3. integrate-bare MUST reject both unverified descendant refs
    for bad_ref in ("refs/heads/sneak-product", "refs/heads/sneak-config"):
        p_bad = subprocess.run(
            [
                sys.executable,
                ".agents/scripts/proto.py",
                "integrate-bare",
                "--bare-repo",
                str(bare),
                "--source-ref",
                bad_ref,
                "--target-branch",
                "main",
                "--json",
            ],
            cwd=node_a,
            env=git_env,
            capture_output=True,
            text=True,
        )
        assert p_bad.returncode != 0, f"Expected integrate-bare to reject {bad_ref}"
        bad_res = json.loads(p_bad.stdout)
        assert bad_res["status"] == "REJECTED"
        assert "CANDIDATE_CONTENT_MISMATCH" in bad_res["reason"]
        assert _git(bare, "rev-parse", "refs/heads/main", env=git_env).stdout.strip() == main_before

    # 4. integrate-gitea MUST reject both unverified descendant SHAs BEFORE touching Gitea HTTP API
    fake_gitea_env = {**git_env, "FORGE_GITEA_TOKEN": "dummy-offline-token"}
    for bad_sha in (sneak_product_sha, sneak_config_sha):
        p_gitea_bad = subprocess.run(
            [
                sys.executable,
                ".agents/scripts/proto.py",
                "integrate-gitea",
                "--url",
                "http://127.0.0.1:9",
                "--repo",
                "owner/demo",
                "--pr-number",
                "1",
                "--head-sha",
                bad_sha,
                "--json",
            ],
            cwd=node_a,
            env=fake_gitea_env,
            capture_output=True,
            text=True,
        )
        assert p_gitea_bad.returncode != 0, f"Expected integrate-gitea to reject {bad_sha}"
        gbad_res = json.loads(p_gitea_bad.stdout)
        assert gbad_res["status"] == "REJECTED"
        assert "CANDIDATE_CONTENT_MISMATCH" in gbad_res["reason"]

    # 5. Valid sealed dev/auto-dev still integrates cleanly and reports product_tree_digest
    p_ok = subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "integrate-bare",
            "--bare-repo",
            str(bare),
            "--source-ref",
            "refs/heads/dev/auto-dev",
            "--target-branch",
            "main",
            "--json",
        ],
        cwd=node_a,
        env=git_env,
        capture_output=True,
        text=True,
    )
    assert p_ok.returncode == 0, f"Valid integrate-bare failed:\n{p_ok.stdout}\n{p_ok.stderr}"
    ok_res = json.loads(p_ok.stdout)
    assert ok_res["status"] == "INTEGRATED"
    assert ok_res["source_sha"] == sealed_head
    assert ok_res["confirmed_sha"] == sealed_head
    assert len(ok_res["product_tree_digest"]) == 64


# contract: F10-C2
def test_ci_workflow_trusted_tx_split_boundary_contract():
    """F10-C2: Verify GitHub Actions ci.yml enforces low-priv connector-seal -> high-priv trusted-tx-writeback
    split boundary (checks out default_branch, never candidate code, applies sealed payload via GITHUB_TOKEN)."""
    ci_text = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "connector-seal:" in ci_text
    assert "trusted-tx-writeback:" in ci_text
    assert "needs: [protocol-gate, unit-tests, connector-seal]" in ci_text
    assert "ref: ${{ github.event.repository.default_branch }}" in ci_text
    assert "apply-cas --tx-action seal" in ci_text
    assert "--sealed-payload /tmp/forge-sealed-tx.json --push" in ci_text


def test_integrate_bare_passes_immutable_verified_sha_not_mutable_ref(tmp_path: Path, monkeypatch):
    """Ensure cmd_integrate_bare passes the immutable 40-char verified source_sha to
    controlled_bare_integrate rather than the mutable source_ref name (eliminates TOCTOU)."""
    import proto as proto_mod

    git_env = _isolated_git_env(tmp_path)
    bare, node_a, _ = _bootstrap_bare_authority(tmp_path)

    (node_a / "work.txt").write_text("ok\n", encoding="utf-8")
    tasks_path = node_a / ".agents/current/TASKS.yaml"
    tasks_path.write_text(
        tasks_path.read_text(encoding="utf-8").replace(
            "id: T101\n    milestone: M1\n    title: Bare task\n    status: TODO",
            "id: T101\n    milestone: M1\n    title: Bare task\n    status: DONE",
        ),
        encoding="utf-8",
    )
    subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "run-verify", "--task-id", "T101"],
        cwd=node_a,
        env=git_env,
        check=True,
        capture_output=True,
    )
    _git(node_a, "add", "-A", env=git_env)
    _git(node_a, "commit", "-m", "feat: complete T101", env=git_env)
    candidate_sha = _git(node_a, "rev-parse", "HEAD", env=git_env).stdout.strip()

    sealed_head = _seal_release(
        node_a,
        goal_id="G1",
        clause_id="G1-C1",
        candidate_sha=candidate_sha,
        evidence_rel=".agents/current/evidence/immutable-sha.txt",
        verifier="immutable-sha-verifier",
        env=git_env,
    )
    _git(node_a, "push", "origin", "dev/auto-dev", env=git_env)

    captured: dict[str, str] = {}
    real_integrate = proto_mod.hosting.controlled_bare_integrate

    def spy_integrate(bare_repo, *, source_ref, target_branch="main", expected_old_sha):
        captured["source_ref_arg"] = str(source_ref)
        return real_integrate(
            bare_repo,
            source_ref=source_ref,
            target_branch=target_branch,
            expected_old_sha=expected_old_sha,
        )

    monkeypatch.setattr(proto_mod.hosting, "controlled_bare_integrate", spy_integrate)
    rc = proto_mod.cmd_integrate_bare(
        node_a,
        bare_repo=bare,
        source_ref="refs/heads/dev/auto-dev",
        target_branch="main",
        as_json=True,
    )
    assert rc == 0
    assert captured["source_ref_arg"] == sealed_head
    assert not captured["source_ref_arg"].startswith("refs/")
