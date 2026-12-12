"""Forge v0.4.5 M3 (I-C1 & I-C2): Hosting Neutrality, Bare Git Authority & Real Gitea 1.23.7 tests."""
from __future__ import annotations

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


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def _install_runtime(dst_repo: Path) -> None:
    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["runtime_assets"]:
        src = REPO_ROOT / entry["src"]
        dst = dst_repo / entry["dst"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def _bootstrap_bare_authority(tmp_path: Path) -> tuple[Path, Path, Path]:
    bare = tmp_path / "authority.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(bare)], check=True, stdout=subprocess.DEVNULL)
    hosting.install_bare_receive_hook(bare, default_branch="main")

    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "--initial-branch=main")
    _git(seed, "config", "user.name", "Seed")
    _git(seed, "config", "user.email", "seed@local")
    _git(seed, "remote", "add", "origin", str(bare))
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
    (cur / "GOAL.md").write_text("# Goal G1\n", encoding="utf-8")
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
""",
        encoding="utf-8",
    )
    (seed / "work.txt").write_text("init\n", encoding="utf-8")
    _git(seed, "add", "-A")
    _git(seed, "commit", "-m", "chore: initial bare seed")
    env_trusted = os.environ.copy()
    env_trusted["FORGE_TRUSTED_INTEGRATOR"] = "1"
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=seed, env=env_trusted, check=True, capture_output=True)
    _git(seed, "checkout", "-b", "dev/auto-dev")
    _git(seed, "push", "-u", "origin", "dev/auto-dev")

    node_a = tmp_path / "node_a"
    node_b = tmp_path / "node_b"
    subprocess.run(["git", "clone", "-b", "dev/auto-dev", str(bare), str(node_a)], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["git", "clone", "-b", "dev/auto-dev", str(bare), str(node_b)], check=True, stdout=subprocess.DEVNULL)
    for n, name in ((node_a, "NodeA"), (node_b, "NodeB")):
        _git(n, "config", "user.name", name)
        _git(n, "config", "user.email", f"{name.lower()}@local")
    return bare, node_a, node_b


def test_detect_git_authority_providers(tmp_path: Path):
    bare, node_a, _ = _bootstrap_bare_authority(tmp_path)
    out = subprocess.check_output(
        [sys.executable, ".agents/scripts/proto.py", "inspect-authority", "--json"],
        cwd=node_a,
        text=True,
    )
    info = json.loads(out)
    assert info["provider"] == "bare_local"
    assert info["transport"] == "file"
    assert info["has_remote"] is True
    assert info["integration_branch"] == "dev/auto-dev"


# contract: F8-C1
def test_bare_git_two_node_contention_expired_takeover_and_controlled_integration(tmp_path: Path):
    """I-C1: Real non-GitHub shared bare Git contention, stale-write rejection, hook guard, and atomic update-ref integration."""
    bare, node_a, node_b = _bootstrap_bare_authority(tmp_path)

    # 1. Both Node A and Node B race to claim T101 at epoch 1
    subprocess.run([sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "node-a", "--task-id", "T101", "--expected-epoch", "1"], cwd=node_a, check=True)
    _git(node_a, "add", ".agents/lock.json")
    _git(node_a, "commit", "-m", "chore: lock node-a epoch 2")
    _git(node_a, "push", "origin", "dev/auto-dev")

    subprocess.run([sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "node-b", "--task-id", "T101", "--expected-epoch", "1"], cwd=node_b, check=True)
    _git(node_b, "add", ".agents/lock.json")
    _git(node_b, "commit", "-m", "chore: lock node-b epoch 2")
    p_race = _git(node_b, "push", "origin", "dev/auto-dev", check=False)
    assert p_race.returncode != 0  # Non-fast-forward CAS rejection!

    # 2. Simulate expired lease on Node A -> Node B syncs and takes over at epoch 3
    lock_a = json.loads((node_a / ".agents/lock.json").read_text(encoding="utf-8"))
    lock_a["expire_at"] = "2020-01-01T00:00:00Z"
    (node_a / ".agents/lock.json").write_text(json.dumps(lock_a, indent=2) + "\n", encoding="utf-8")
    _git(node_a, "add", ".agents/lock.json")
    _git(node_a, "commit", "-m", "chore: simulate expired lease")
    _git(node_a, "push", "origin", "dev/auto-dev")

    _git(node_b, "fetch", "origin", "dev/auto-dev")
    _git(node_b, "reset", "--hard", "origin/dev/auto-dev")
    # Expired takeover returns exit 2 (releases expired lease, increments fail_count) then claim
    p_exp = subprocess.run([sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "node-b", "--task-id", "T101"], cwd=node_b)
    assert p_exp.returncode in (0, 2)
    _git(node_b, "add", "-A")
    _git(node_b, "commit", "-m", "chore: node-b expired takeover")
    _git(node_b, "push", "origin", "dev/auto-dev")

    # Stale write from Node A must be rejected
    (node_a / "work.txt").write_text("stale\n", encoding="utf-8")
    _git(node_a, "add", "work.txt")
    _git(node_a, "commit", "-m", "stale write from node-a")
    p_stale = _git(node_a, "push", "origin", "dev/auto-dev", check=False)
    assert p_stale.returncode != 0

    # 3. Direct unprivileged worker push to protected default branch `main` MUST be rejected by pre-receive hook
    p_direct_main = _git(node_b, "push", "origin", "HEAD:refs/heads/main", check=False)
    assert p_direct_main.returncode != 0
    assert "REJECTED" in p_direct_main.stderr

    # 4. Controlled atomic integration via git update-ref expected-old CAS succeeds & confirms readback
    old_main = _git(bare, "rev-parse", "refs/heads/main").stdout.strip()
    dev_head = _git(bare, "rev-parse", "refs/heads/dev/auto-dev").stdout.strip()
    integ = hosting.controlled_bare_integrate(
        bare,
        source_ref="refs/heads/dev/auto-dev",
        target_branch="main",
        expected_old_sha=old_main,
    )
    assert integ["status"] == "INTEGRATED"
    assert integ["confirmed_sha"] == dev_head
    assert _git(bare, "rev-parse", "refs/heads/main").stdout.strip() == dev_head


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
def test_real_gitea_instance_end_to_end_collaboration(tmp_path: Path):
    """I-C2: Real local Gitea 1.23.7 instance end-to-end Issue -> PR -> Commit Status -> Independent Review -> Merge -> Idempotent Writeback."""
    creds = _gitea_live_creds()
    if creds is None:
        pytest.skip("No live local Gitea instance available in this runner environment.")

    admin = hosting.GiteaClient(creds["url"], creds["admin_token"])
    reviewer = hosting.GiteaClient(creds["url"], creds["reviewer_token"])

    ver = admin.version()
    assert "version" in ver

    repo_name = f"forge-e2e-{int(time.time())}"
    owner = creds["admin_user"]
    admin.create_repo(repo_name, private=False, auto_init=True)
    admin.add_collaborator(owner, repo_name, creds["reviewer_user"], permission="write")

    # Clone initialized repo over HTTP from Gitea
    remote_url = f"http://{creds['admin_user']}:{creds['admin_token']}@127.0.0.1:3000/{owner}/{repo_name}.git"
    work = tmp_path / repo_name
    subprocess.run(["git", "clone", remote_url, str(work)], check=True, capture_output=True)
    _git(work, "config", "user.name", "Forge Admin")
    _git(work, "config", "user.email", "admin@forge.local")

    # 1. Create & fetch Issue via GiteaClient
    issue = admin.create_issue(owner, repo_name, title="Add greeting helper", body="Implement greet() in hello.py")
    issue_num = int(issue["number"])
    fetched = admin.fetch_issues(owner, repo_name)
    assert any(it["source_id"] == f"gitea:{owner}/{repo_name}#{issue_num}" for it in fetched)

    # 2. Push feature branch & open PR
    _git(work, "checkout", "-b", "feat/greet")
    (work / "hello.py").write_text("def greet():\n    return 'hello from gitea'\n", encoding="utf-8")
    _git(work, "add", "hello.py")
    _git(work, "commit", "-m", "feat: add greet helper")
    head_sha = _git(work, "rev-parse", "HEAD").stdout.strip()
    _git(work, "push", "-u", "origin", "feat/greet")

    pr = admin.create_pull_request(owner, repo_name, head="feat/greet", base="main", title="feat: add greet helper", body=f"Closes #{issue_num}")
    pr_num = int(pr["number"])

    # 3. Post candidate-bound commit status check
    st = admin.create_commit_status(owner, repo_name, head_sha, state="success", context="forge/protocol-gate", description="Verified candidate")
    assert st.get("status") == "success"

    # 4. Independent reviewer (different Gitea user) submits APPROVED review
    rev = reviewer.submit_pr_review(owner, repo_name, pr_num, event="APPROVED", body="Independent Gitea review passed.")
    assert rev.get("state") == "APPROVED"

    # 5. Merge PR bound to exact head_sha
    merged = admin.merge_pull_request(owner, repo_name, pr_num, head_sha=head_sha)
    assert merged["merged"] is True
    assert merged["head_sha"] == head_sha

    # 6. Idempotent writeback to Issue (second call must return ALREADY_POSTED without duplicating)
    marker = f"forge-wb:gitea:{owner}/{repo_name}#{issue_num}:{head_sha[:12]}"
    wb1 = admin.post_issue_comment_idempotent(owner, repo_name, issue_num, body=f"Delivered in PR #{pr_num} ({head_sha[:12]}).", marker=marker)
    wb2 = admin.post_issue_comment_idempotent(owner, repo_name, issue_num, body=f"Delivered in PR #{pr_num} ({head_sha[:12]}).", marker=marker)
    assert wb1["status"] == "POSTED"
    assert wb2["status"] == "ALREADY_POSTED"
    assert wb2["comment_id"] == wb1["comment_id"]
