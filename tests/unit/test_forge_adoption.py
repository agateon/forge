from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


def test_install_sh_and_non_python_repo_bootstrap(tmp_path: Path) -> None:
    """Non-Python repos with a tests/ folder must pass init.sh cleanly without failing on pytest exit 5."""
    target = tmp_path / "ts-app"
    target.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(target)], check=True, capture_output=True)
    _git(target, "config", "user.name", "dev")
    _git(target, "config", "user.email", "dev@example.com")

    (target / "README.md").write_text("# TS App\n", encoding="utf-8")
    (target / "tests").mkdir()
    (target / "tests" / "app.test.ts").write_text("test('ok', () => {});\n", encoding="utf-8")

    res = subprocess.run(
        ["sh", str(REPO_ROOT / "templates" / "install.sh"), str(target)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert (target / "AGENTS.md").is_file()
    assert (target / "CLAUDE.md").is_file()
    assert (target / ".agents" / "skills" / "autodev-protocol" / "SKILL.md").is_file()

    _git(target, "add", ".")
    _git(target, "commit", "-m", "init")

    init_res = subprocess.run(["sh", ".agents/scripts/init.sh"], cwd=target, capture_output=True, text=True)
    assert init_res.returncode == 0, f"init.sh failed:\n{init_res.stdout}\n{init_res.stderr}"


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
