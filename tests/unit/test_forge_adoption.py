from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


def test_forge_scripts_shell_syntax_and_zero_project_leaks() -> None:
    """All shell scripts pass sh -n and forge-loop.sh contains zero project-specific leaks."""
    for rel in [".agents/scripts/init.sh", ".agents/scripts/forge-loop.sh", "templates/install.sh"]:
        res = subprocess.run(["sh", "-n", str(REPO_ROOT / rel)], capture_output=True, text=True)
        assert res.returncode == 0, f"sh -n failed for {rel}: {res.stderr}"

    loop_text = (REPO_ROOT / ".agents/scripts/forge-loop.sh").read_text(encoding="utf-8")
    for token in ["agateon", "Agateon", "PRODUCT-BASELINE", "9 个一等概念"]:
        assert token not in loop_text


def test_install_sh_with_ci_idempotent_and_non_python_repo(tmp_path: Path) -> None:
    """install.sh --with-ci sets up .gitignore/.github/CLAUDE.md idempotently, passes init.sh, and has zero CLAUDE.md orphan warning."""
    target = tmp_path / "ts-app"
    target.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(target)], check=True, capture_output=True)
    _git(target, "config", "user.name", "dev")
    _git(target, "config", "user.email", "dev@example.com")

    (target / "README.md").write_text("# TS App\n", encoding="utf-8")
    (target / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    (target / "tests").mkdir()
    (target / "tests" / "app.test.ts").write_text("test('ok', () => {});\n", encoding="utf-8")

    # Run twice to verify idempotency
    for _ in range(2):
        res = subprocess.run(
            ["sh", str(REPO_ROOT / "templates" / "install.sh"), str(target), "--with-auto-pr"],
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, res.stderr

    assert (target / "AGENTS.md").is_file()
    assert (target / "CLAUDE.md").is_file()
    assert (target / ".github" / "workflows" / "ci.yml").is_file()
    assert (target / ".github" / "workflows" / "auto-pr.yml").is_file()
    assert (target / ".agents" / "scripts" / "forge-loop.sh").is_file()
    assert (target / ".agents" / "skills" / "autodev-protocol" / "SKILL.md").is_file()

    # CI template must separate protocol-gate from project-tests; auto-pr must require non-protocol jobs
    ci_text = (target / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "protocol-gate:" in ci_text
    assert "project-tests:" in ci_text
    auto_pr_text = (target / ".github" / "workflows" / "auto-pr.yml").read_text(encoding="utf-8")
    assert "paths-ignore:" in auto_pr_text
    assert "NON_PROTOCOL_JOBS" in auto_pr_text

    gi_lines = [ln.strip() for ln in (target / ".gitignore").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert gi_lines.count(".tmp/") == 1

    _git(target, "add", ".")
    _git(target, "commit", "-m", "init")

    init_res = subprocess.run(["sh", ".agents/scripts/init.sh"], cwd=target, capture_output=True, text=True)
    assert init_res.returncode == 0, f"init.sh failed:\n{init_res.stdout}\n{init_res.stderr}"
    assert "CLAUDE.md" not in init_res.stdout


def test_forge_loop_dry_run_and_custom_harness_drain(tmp_path: Path) -> None:
    """forge-loop.sh drains remaining TODO tasks via FORGE_HARNESS_CMD, cleans PID file, and breaks on repeated failures."""
    target = tmp_path / "loop-app"
    target.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(target)], check=True, capture_output=True)
    _git(target, "config", "user.name", "dev")
    _git(target, "config", "user.email", "dev@example.com")
    (target / "README.md").write_text("# Loop App\n", encoding="utf-8")
    subprocess.run(["sh", str(REPO_ROOT / "templates" / "install.sh"), str(target)], check=True, capture_output=True)
    _git(target, "add", ".")
    _git(target, "commit", "-m", "init")

    dry = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--dry-run", "--owner", "ci-test"],
        cwd=target,
        capture_output=True,
        text=True,
    )
    assert dry.returncode == 0
    assert "DRY_RUN prompt:" in dry.stdout
    assert "CLAIM IMPLEMENT T000" in dry.stdout
    assert not (target / ".tmp" / "forge-loop.pid").exists()

    # Consecutive failure circuit breaker stops after FORGE_MAX_CONSECUTIVE_FAILURES
    fail_env = os.environ.copy()
    fail_env["FORGE_HARNESS_CMD"] = "exit 7"
    fail_env["FORGE_MAX_CONSECUTIVE_FAILURES"] = "2"
    fail_res = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--sleep", "0", "--max-rounds", "5"],
        cwd=target,
        env=fail_env,
        capture_output=True,
        text=True,
    )
    assert fail_res.returncode == 1
    assert "2/2 consecutive failures" in fail_res.stderr
    assert not (target / ".tmp" / "forge-loop.pid").exists()

    # Now simulate a real drain loop where custom harness marks T000 DONE and stops cleanly
    env = os.environ.copy()
    harness_script = tmp_path / "mock_harness.py"
    harness_script.write_text(
        "import json, os\n"
        "from pathlib import Path\n"
        "dec = os.environ.get('FORGE_DECISION')\n"
        "if dec == 'CLAIM':\n"
        "    p = Path('.agents/current/TASKS.yaml')\n"
        "    p.write_text(p.read_text().replace('status: TODO', 'status: DONE'))\n"
        "elif dec == 'READY_TO_RELEASE':\n"
        "    lp = Path('.agents/lock.json')\n"
        "    d = json.loads(lp.read_text())\n"
        "    d['status'] = 'completed'\n"
        "    lp.write_text(json.dumps(d))\n",
        encoding="utf-8",
    )
    env["FORGE_HARNESS_CMD"] = f"python3 {harness_script}"
    drain = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--sleep", "0", "--max-rounds", "5"],
        cwd=target,
        env=env,
        capture_output=True,
        text=True,
    )
    assert drain.returncode == 0, drain.stderr
    assert "round=1 decision=CLAIM mode=IMPLEMENT task=T000" in drain.stdout
    assert "round=2 decision=READY_TO_RELEASE" in drain.stdout
    assert "round=3 decision=SKIP" in drain.stdout
    assert not (target / ".tmp" / "forge-loop.pid").exists()


def test_custom_integration_branch_and_6_harness_cas_race(tmp_path: Path) -> None:
    """Custom integration_branch works and 6 concurrent harnesses contend safely via git push CAS."""
    remote = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)

    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(remote), str(seed)], check=True, capture_output=True)
    _git(seed, "checkout", "-b", "main")
    _git(seed, "config", "user.name", "seed")
    _git(seed, "config", "user.email", "seed@example.com")
    (seed / "README.md").write_text("# Custom Branch Repo\n", encoding="utf-8")
    subprocess.run(["sh", str(REPO_ROOT / "templates" / "install.sh"), str(seed)], check=True, capture_output=True)

    cfg_path = seed / ".agents" / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["integration_branch"] = "dev/custom-forge"
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "init")
    _git(seed, "push", "-u", "origin", "main")
    _git(seed, "checkout", "-b", "dev/custom-forge")
    _git(seed, "push", "-u", "origin", "dev/custom-forge")

    agents = ["gemini-task", "dsh", "codex", "chatgpt-work", "opencode", "claudecode"]
    clones: dict[str, Path] = {}
    for agent in agents:
        c = tmp_path / f"clone_{agent}"
        subprocess.run(
            ["git", "clone", "--branch", "dev/custom-forge", "--single-branch", str(remote), str(c)],
            check=True,
            capture_output=True,
        )
        _git(c, "config", "user.name", agent)
        _git(c, "config", "user.email", f"{agent}@example.com")
        clones[agent] = c

    for agent in agents:
        c = clones[agent]
        nxt = json.loads(subprocess.check_output(["python3", ".agents/scripts/proto.py", "next", "--json"], cwd=c, text=True))
        assert nxt["decision"] == "CLAIM"
        msg_file = tmp_path / f"msg_{agent}.txt"
        subprocess.run(
            ["python3", ".agents/scripts/proto.py", "lock", "--owner", agent, "--write-commit-msg", str(msg_file)],
            cwd=c,
            check=True,
            capture_output=True,
        )
        _git(c, "add", ".agents/lock.json")
        _git(c, "commit", "-F", str(msg_file))

    winners, losers = [], []
    for agent in agents:
        p = subprocess.run(["git", "-C", str(clones[agent]), "push", "origin", "dev/custom-forge"], capture_output=True, text=True)
        (winners if p.returncode == 0 else losers).append(agent)

    assert len(winners) == 1
    assert len(losers) == 5

    verify = tmp_path / "verify"
    subprocess.run(["git", "clone", "--branch", "dev/custom-forge", str(remote), str(verify)], check=True, capture_output=True)
    lock_state = json.loads((verify / ".agents" / "lock.json").read_text(encoding="utf-8"))
    assert lock_state["status"] == "locked"
    assert lock_state["owner"] == winners[0]
    assert lock_state["fencing_token"] == 1


def test_wrong_branch_guard_and_status_command(tmp_path: Path) -> None:
    """proto.py next/lock refuse to run on main when integration_branch exists; status reports clearly."""
    target = tmp_path / "branch-guard"
    target.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(target)], check=True, capture_output=True)
    _git(target, "config", "user.name", "dev")
    _git(target, "config", "user.email", "dev@example.com")
    (target / "README.md").write_text("# Guard App\n", encoding="utf-8")
    subprocess.run(["sh", str(REPO_ROOT / "templates" / "install.sh"), str(target)], check=True, capture_output=True)
    _git(target, "add", ".")
    _git(target, "commit", "-m", "init")
    _git(target, "branch", "dev/auto-dev")

    # Still on main while dev/auto-dev exists -> WRONG_BRANCH
    nxt_main = json.loads(subprocess.check_output(["python3", ".agents/scripts/proto.py", "next", "--json"], cwd=target, text=True))
    assert nxt_main["decision"] == "WRONG_BRANCH"
    assert nxt_main["current_branch"] == "main"
    assert nxt_main["expected_branch"] == "dev/auto-dev"

    lock_main = subprocess.run(["python3", ".agents/scripts/proto.py", "lock", "--owner", "bad-node"], cwd=target, capture_output=True, text=True)
    assert lock_main.returncode == 1
    assert "WRONG_BRANCH" in lock_main.stdout

    status_main = subprocess.run(["python3", ".agents/scripts/proto.py", "status", "--json"], cwd=target, capture_output=True, text=True)
    assert status_main.returncode == 1
    s_main = json.loads(status_main.stdout)
    assert s_main["branch"]["ok"] is False

    # Switch to dev/auto-dev -> OK & CLAIM
    _git(target, "checkout", "dev/auto-dev")
    status_dev = subprocess.run(["python3", ".agents/scripts/proto.py", "status", "--json"], cwd=target, capture_output=True, text=True)
    assert status_dev.returncode == 0
    s_dev = json.loads(status_dev.stdout)
    assert s_dev["branch"]["ok"] is True
    assert s_dev["next"]["decision"] == "CLAIM"
    assert s_dev["tasks"].get("TODO") == 1
    assert s_dev["local_loop_running"] is False
