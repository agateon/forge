from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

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
    assert '["protocol-gate","project-tests"]' in auto_pr_text
    assert "jobs.project-tests.result" in ci_text

    gi_lines = [ln.strip() for ln in (target / ".gitignore").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert gi_lines.count(".tmp/") == 1

    _git(target, "add", ".")
    _git(target, "commit", "-m", "init")

    init_res = subprocess.run(["sh", ".agents/scripts/init.sh"], cwd=target, capture_output=True, text=True)
    assert init_res.returncode == 0, f"init.sh failed:\n{init_res.stdout}\n{init_res.stderr}"
    assert "CLAUDE.md" not in init_res.stdout


def test_forge_loop_dry_run_and_custom_harness_blocks_unverified_release(tmp_path: Path) -> None:
    """The loop claims work, stops on repeated failures and refuses an unverified release."""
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

    # A harness can report tasks done, but the loop still requires release evidence.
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
    assert "round=2 decision=BLOCKED_ALL" in drain.stdout
    assert "READY_TO_RELEASE" not in drain.stdout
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
    assert s_dev["tasks"].get("TODO") == 3
    assert s_dev["local_loop_running"] is False


def test_auto_pr_verifies_required_jobs_on_exact_merged_sha(tmp_path: Path) -> None:
    import shutil
    import textwrap

    if not shutil.which("jq"):
        pytest.skip("Auto-PR uses jq on its Ubuntu runner")

    workflow = (REPO_ROOT / "templates/.github/workflows/auto-pr.yml").read_text(encoding="utf-8")
    before, after = workflow.split("      - name: Verify exact merged commit and required jobs\n", 1)
    script = textwrap.dedent(after.split("        run: |\n", 1)[1])
    # Exercise the checked-in workflow shell with canned GitHub responses.
    gh = tmp_path / "gh"
    gh.write_text(textwrap.dedent("""\
        #!/usr/bin/env python3
        import json, os, sys
        args = sys.argv[1:]
        if args[:2] == ["pr", "view"]:
            print("merged")
        elif args[0] == "api" and "/git/commits/" in args[1]:
            print(json.dumps({"tree": {"sha": os.environ.get("ACTUAL_TREE", "tree")},
                              "parents": [{"sha": "base"}, {"sha": "head"}]}))
        elif args[0] == "api":
            print("merged")
        elif args[:2] == ["workflow", "run"]:
            pass
        elif args[:2] == ["run", "list"]:
            assert args[args.index("--commit") + 1] == "merged"
            print(json.dumps({"databaseId": 1, "headSha": os.environ["RUN_SHA"],
                              "status": "completed", "conclusion": "success"}))
        elif args[:2] == ["run", "view"]:
            names = os.environ["JOB_NAMES"].split(",")
            print(json.dumps({"jobs": [{"name": name, "conclusion": "success"} for name in names]}))
        else:
            sys.exit(2)
        """), encoding="utf-8")
    gh.chmod(0o755)
    sleeper = tmp_path / "sleep"
    sleeper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    sleeper.chmod(0o755)
    env = {
        **os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "PR_NUM": "1",
        "REPO": "example/project", "DEFAULT_BRANCH": "main", "CHECKED_TREE": "tree",
        "CHECKED_BASE": "base", "SHA": "head", "REQUIRED_JOBS": '["protocol-gate","project-tests"]',
    }
    for sha, jobs, tree, succeeds in (
        ("merged", "protocol-gate,project-tests", "tree", True),
        ("merged", "protocol-gate / protocol-gate,project-tests", "tree", True),
        ("merged", "protocol-gate-fake,project-tests", "tree", False),
        ("merged", "protocol-gate,lint", "tree", False),
        ("unrelated", "protocol-gate,project-tests", "tree", False),
        ("merged", "protocol-gate,project-tests", "different-tree", False),
    ):
        result = subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", script],
            env={**env, "RUN_SHA": sha, "JOB_NAMES": jobs, "ACTUAL_TREE": tree},
            capture_output=True, text=True,
        )
        assert (result.returncode == 0) == succeeds, (result.stdout, result.stderr)
    assert "test \"$CANDIDATE_CHECKS\" = true" in before


def test_reusable_protocol_gate_workflow_and_connector_mcp_boundary() -> None:
    """Reusable protocol-gate workflow, template docs, config defaults, and Connector MCP boundary are wired."""
    reusable = (REPO_ROOT / ".github/workflows/protocol-gate.yml").read_text(encoding="utf-8")
    assert "workflow_call:" in reusable
    assert "contents: read" in reusable
    assert "proto.py check" in reusable
    assert "verify-history" in reusable
    assert "hygiene_check.py" in reusable
    assert "HEAD^2" in reusable
    assert 'if [ "$ALLOW_PENDING" != "true" ]; then' in reusable

    ci_tpl = (REPO_ROOT / "templates/.github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "agateon/forge/.github/workflows/protocol-gate.yml@main" in ci_tpl
    assert "protocol-gate:" in ci_tpl
    assert "project-tests:" in ci_tpl

    connector_doc = (REPO_ROOT / ".agents/CONNECTOR-ADAPTER.md").read_text(encoding="utf-8")
    assert "https://api.githubcopilot.com/mcp/" in connector_doc
    assert "expected_old_sha" in connector_doc
    assert "Capability self-check" in connector_doc

    for rel in (".agents/config.json", "templates/.agents/config.json"):
        cfg = json.loads((REPO_ROOT / rel).read_text(encoding="utf-8"))
        assert cfg["hygiene"]["ignore_globs"] == []
