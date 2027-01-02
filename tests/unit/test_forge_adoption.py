from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


def test_forge_scripts_shell_syntax_and_zero_project_leaks() -> None:
    """All shell scripts pass sh -n and forge-loop.sh contains zero project-specific leaks."""
    for rel in ["runtime/scripts/init.sh", "runtime/scripts/forge-loop.sh", "templates/install.sh"]:
        res = subprocess.run(["sh", "-n", str(REPO_ROOT / rel)], capture_output=True, text=True)
        assert res.returncode == 0, f"sh -n failed for {rel}: {res.stderr}"

    loop_text = (REPO_ROOT / "runtime/scripts/forge-loop.sh").read_text(encoding="utf-8")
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
    assert "paths-ignore:" not in auto_pr_text
    assert '["protocol-gate","project-tests"]' in auto_pr_text
    assert "jobs.project-tests.result" in ci_text

    gi_lines = [ln.strip() for ln in (target / ".gitignore").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert gi_lines.count(".tmp/") == 1

    _git(target, "add", ".")
    _git(target, "commit", "-m", "init")

    init_res = subprocess.run(["sh", ".agents/scripts/init.sh"], cwd=target, capture_output=True, text=True)
    assert init_res.returncode == 0, f"init.sh failed:\n{init_res.stdout}\n{init_res.stderr}"
    assert "CLAUDE.md" not in init_res.stdout


def _seed_starter_goal(target: Path) -> None:
    """Seed an active unlocked starter Goal (pre-v0.4.1 install.sh default) for legacy loop/CAS/dispatch tests."""
    (target / ".agents/lock.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "status": "unlocked",
                "owner": "",
                "task_id": "",
                "fencing_token": 0,
                "heartbeat_at": "",
                "expire_at": "",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (target / ".agents/current/GOAL.md").write_text(
        "# Goal G1: Starter\n\n- **G1-C1**: Baseline healthy\n",
        encoding="utf-8",
    )
    (target / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T000\n"
        "    milestone: M0\n"
        "    title: Bootstrap baseline\n"
        "    status: TODO\n"
        "    depends_on: []\n"
        "    fail_count: 0\n"
        "    review_rounds: 0\n"
        "    verify_cmd: python3 .agents/scripts/proto.py check\n"
        "  - id: T001\n"
        "    milestone: M1\n"
        "    title: Implement feature\n"
        "    status: TODO\n"
        "    depends_on: [T000]\n"
        "    fail_count: 0\n"
        "    review_rounds: 0\n"
        "    verify_cmd: python3 .agents/scripts/proto.py check\n"
        "  - id: T999\n"
        "    milestone: M1\n"
        "    title: Verify release\n"
        "    status: TODO\n"
        "    depends_on: [T001]\n"
        "    fail_count: 0\n"
        "    review_rounds: 0\n"
        "    verify_cmd: python3 .agents/scripts/proto.py check --require-release\n",
        encoding="utf-8",
    )


def test_forge_loop_dry_run_and_custom_harness_blocks_unverified_release(tmp_path: Path) -> None:
    """The loop claims work, stops on repeated failures and refuses an unverified release."""
    target = tmp_path / "loop-app"
    target.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(target)], check=True, capture_output=True)
    _git(target, "config", "user.name", "dev")
    _git(target, "config", "user.email", "dev@example.com")
    (target / "README.md").write_text("# Loop App\n", encoding="utf-8")
    (target / ".agents/current").mkdir(parents=True, exist_ok=True)
    subprocess.run(["sh", str(REPO_ROOT / "templates" / "install.sh"), str(target)], check=True, capture_output=True)
    _seed_starter_goal(target)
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
    assert "Decision: CLAIM | Mode: IMPLEMENT | Target: T000 | Expected epoch: 0 | Base SHA:" in dry.stdout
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
    (seed / ".agents/current").mkdir(parents=True, exist_ok=True)
    subprocess.run(["sh", str(REPO_ROOT / "templates" / "install.sh"), str(seed)], check=True, capture_output=True)
    _seed_starter_goal(seed)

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
    (target / ".agents/current").mkdir(parents=True, exist_ok=True)
    subprocess.run(["sh", str(REPO_ROOT / "templates" / "install.sh"), str(target)], check=True, capture_output=True)
    _seed_starter_goal(target)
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
    assert status_main.returncode == 0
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
    assert "&& 0 || 1" not in ci_tpl
    assert "github.event.pull_request.user.login != 'github-actions[bot]'" not in ci_tpl
    assert ci_tpl.count("fetch-depth: 0") >= 2

    connector_doc = (REPO_ROOT / "runtime/adapters/connector-3d.md").read_text(encoding="utf-8")
    assert "https://api.githubcopilot.com/mcp/" in connector_doc
    assert "expected_old_sha" in connector_doc
    assert "Capability self-check" in connector_doc

    for rel in (".agents/config.json", "templates/.agents/config.json"):
        cfg = json.loads((REPO_ROOT / rel).read_text(encoding="utf-8"))
        assert cfg["hygiene"]["ignore_globs"] == []


def _extract_workflow_step_script(workflow_rel: str, step_name: str) -> str:
    import textwrap

    workflow = (REPO_ROOT / workflow_rel).read_text(encoding="utf-8")
    _, after = workflow.split(f"      - name: {step_name}\n", 1)
    body = after.split("        run: |\n", 1)[1]
    lines: list[str] = []
    for line in body.splitlines():
        if line and not line.startswith("          "):
            break
        lines.append(line)
    return textwrap.dedent("\n".join(lines)) + "\n"


def test_adoption_guide_ci_template_and_autopr_concurrency_stay_aligned() -> None:
    """ADOPTION-GUIDE.md, templates/ci.yml, and auto-pr.yml stay unified on formal delivery & merge serialization."""
    guide = (REPO_ROOT / "docs/ADOPTION-GUIDE.md").read_text(encoding="utf-8")
    ci_tpl = (REPO_ROOT / "templates/.github/workflows/ci.yml").read_text(encoding="utf-8")

    for expr in (
        "ref: ${{ inputs.candidate_sha || github.sha }}",
        "run_verify_history: ${{ inputs.candidate_sha != '' || github.event_name == 'pull_request' }}",
        "allow_pending_review: ${{ inputs.candidate_sha == '' && github.event_name == 'pull_request' && github.base_ref != github.event.repository.default_branch }}",
        "require_release: ${{ inputs.candidate_sha != '' || (github.event_name == 'pull_request' && github.base_ref == github.event.repository.default_branch) }}",
    ):
        assert expr in guide, f"Missing unified Reusable Workflow expr in ADOPTION-GUIDE.md: {expr}"
        assert expr in ci_tpl, f"Missing unified Reusable Workflow expr in templates/.github/workflows/ci.yml: {expr}"

    for rel in (".github/workflows/auto-pr.yml", "templates/.github/workflows/auto-pr.yml"):
        auto_pr = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "group: auto-pr-merge-${{ needs.prepare.outputs.base }}" in auto_pr
        assert "cancel-in-progress: false" in auto_pr


def test_reusable_protocol_gate_executes_real_git_scenarios(tmp_path: Path) -> None:
    """Execute actual protocol-gate.yml shell steps on real Git intermediate PR, formal release, tampered merge, and halted host repos."""
    import hashlib

    check_script = _extract_workflow_step_script(".github/workflows/protocol-gate.yml", "Forge protocol state-machine check")
    history_script = _extract_workflow_step_script(".github/workflows/protocol-gate.yml", "Forge protocol history verification")
    hygiene_script = _extract_workflow_step_script(".github/workflows/protocol-gate.yml", "Repo hygiene & docs link check")

    def run_step(cwd: Path, script: str, env_updates: dict[str, str]) -> subprocess.CompletedProcess[str]:
        clean_env = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
        return subprocess.run(
            ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", script],
            cwd=cwd,
            env={**clean_env, **env_updates},
            capture_output=True,
            text=True,
        )

    # Scenario A: Host repo with non-G Goal prefix, inline code links, ignore_globs fixture,
    # intermediate PR where base advances PROGRESS.jsonl, tampered merge rejection, and formal release pass.
    repo = tmp_path / "host-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    _git(repo, "config", "user.name", "dev")
    _git(repo, "config", "user.email", "dev@example.com")
    (repo / "README.md").write_text("# Host\nInline example: `[demo](missing-inline.md)`\n", encoding="utf-8")
    (repo / ".agents/current").mkdir(parents=True, exist_ok=True)
    subprocess.run(["sh", str(REPO_ROOT / "templates/install.sh"), str(repo)], check=True, capture_output=True)

    cfg_path = repo / ".agents/config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["hygiene"]["ignore_globs"] = ["scripts/seed-data/**/*.md"]
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    seed_fixture = repo / "scripts/seed-data/sample/fixture.md"
    seed_fixture.parent.mkdir(parents=True, exist_ok=True)
    seed_fixture.write_text("# Fixture\nBroken fixture ref: [nope](missing.md)\n", encoding="utf-8")

    (repo / ".agents/current/GOAL.md").write_text("# Goal M1\n- **M1-C1**: App prints READY\n", encoding="utf-8")
    tasks_v0 = """goal_id: M1
tasks:
  - id: T001
    status: TODO
    write_scope: [.agents/current/ACCEPTANCE.json, .agents/current/GOAL.md]
    depends_on: []
  - id: T010
    status: TODO
    depends_on: [T001]
  - id: T998
    status: TODO
    depends_on: [T010]
  - id: T999
    status: TODO
    depends_on: [T998]
"""
    (repo / ".agents/current/TASKS.yaml").write_text(tasks_v0, encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests/test_app.py").write_text("# contract: M1-C1\ndef test_ready():\n    assert True\n", encoding="utf-8")
    (repo / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 1, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "bootstrap host repo")
    bootstrap_head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "checkout", "-b", "dev/auto-dev")

    # Feature branch proposes ACCEPTANCE.json (pending review) while dev/auto-dev advances PROGRESS.jsonl
    _git(repo, "checkout", "-b", "feat/baseline-proposal")
    baseline = {
        "schema_version": 1,
        "goal_id": "M1",
        "obligations": {
            "M1-C1": {
                "criterion": "App prints READY",
                "applicability": "REQUIRED",
                "environment": "TARGET",
            }
        },
    }
    (repo / ".agents/current/ACCEPTANCE.json").write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    (repo / ".agents/current/TASKS.yaml").write_text(tasks_v0.replace("status: TODO", "status: IN_REVIEW", 1), encoding="utf-8")
    prog = repo / ".agents/current/PROGRESS.jsonl"
    prog.write_text(
        prog.read_text(encoding="utf-8")
        + json.dumps({
            "ts": "2026-12-08T01:00:00Z", "node": "author-a", "epoch": 1,
            "task_id": "T001", "action": "implement", "commit": bootstrap_head,
            "verify_exit": 0, "summary": "propose baseline",
        }) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "propose baseline")
    feat_head = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Advance dev/auto-dev with an unrelated progress line so synthetic merge differs from HEAD^2 on PROGRESS.jsonl
    _git(repo, "checkout", "dev/auto-dev")
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs/note.md").write_text("# Note\nSee [README](../README.md)\n", encoding="utf-8")
    _git(repo, "add", "docs/note.md")
    _git(repo, "commit", "-m", "unrelated dev commit")
    dev_base = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Synthetic intermediate PR merge commit (dev/auto-dev + feat/baseline-proposal)
    _git(repo, "checkout", "--detach", dev_base)
    _git(repo, "merge", "--no-ff", feat_head, "-m", "Synthetic intermediate PR merge")
    inter_merge = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Intermediate PR: ALLOW_PENDING=true, REQUIRE_RELEASE=false -> MUST PASS
    assert run_step(repo, check_script, {"EXPECTED_REF": inter_merge, "REQUIRE_RELEASE": "false"}).returncode == 0
    assert run_step(repo, history_script, {"BASE_REF": "", "HEAD_REF": "", "ALLOW_PENDING": "true"}).returncode == 0
    assert run_step(repo, hygiene_script, {"STRICT_CONTRACTS": "true", "PHASE": ""}).returncode == 0

    # Candidate SHA mismatch must FAIL
    bad_sha = "0" * 40
    assert run_step(repo, check_script, {"EXPECTED_REF": bad_sha, "REQUIRE_RELEASE": "false"}).returncode != 0

    # Formal delivery PR: complete independent review, implementation, evidence, and T999 DONE
    _git(repo, "checkout", "feat/baseline-proposal")
    (repo / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".agents/lock.json")
    _git(repo, "commit", "-m", "advance fencing epoch for review")
    review_epoch_head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    prog = repo / ".agents/current/PROGRESS.jsonl"
    tasks_reviewed = tasks_v0.replace("status: TODO", "status: DONE", 1)
    (repo / ".agents/current/TASKS.yaml").write_text(tasks_reviewed, encoding="utf-8")
    with prog.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "ts": "2026-12-08T01:10:00Z", "node": "reviewer-b", "epoch": 2,
            "task_id": "T001", "action": "review_pass", "commit": review_epoch_head,
            "verify_exit": 0, "summary": "approve baseline",
        }) + "\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "independent review of baseline")

    app = repo / "app.py"
    app.write_text("print('READY')\n", encoding="utf-8")
    tasks_impl_review = tasks_reviewed.replace("status: TODO", "status: IN_REVIEW", 1)
    (repo / ".agents/current/TASKS.yaml").write_text(tasks_impl_review, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "implement app")

    tasks_all_done_pre_release = tasks_impl_review.replace("status: IN_REVIEW", "status: DONE", 1).replace("status: TODO", "status: DONE", 1)
    tasks_t999_review = tasks_all_done_pre_release.replace("status: TODO", "status: IN_REVIEW", 1)
    (repo / ".agents/current/TASKS.yaml").write_text(tasks_t999_review, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "ready for release verification")
    candidate = _git(repo, "rev-parse", "HEAD").stdout.strip()

    evidence = repo / ".agents/current/evidence/run.txt"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("READY\n", encoding="utf-8")
    receipt = {
        "schema_version": 1,
        "goal_id": "M1",
        "candidate": candidate,
        "results": {
            "M1-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "python3 app.py",
                "observation": "READY",
                "verifier": "reviewer-b",
                "artifact": ".agents/current/evidence/run.txt",
                "sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
            }
        },
    }
    (repo / ".agents/current/RELEASE.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    (repo / ".agents/current/TASKS.yaml").write_text(tasks_t999_review.replace("status: IN_REVIEW", "status: DONE"), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "record release evidence")
    release_head = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Valid formal release merge commit into main -> MUST PASS
    _git(repo, "checkout", "--detach", "main")
    _git(repo, "merge", "--no-ff", release_head, "-m", "Prospective formal release merge")
    formal_merge = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert run_step(repo, check_script, {"EXPECTED_REF": formal_merge, "REQUIRE_RELEASE": "true"}).returncode == 0
    assert run_step(repo, history_script, {"BASE_REF": "", "HEAD_REF": "", "ALLOW_PENDING": "false"}).returncode == 0
    assert run_step(repo, hygiene_script, {"STRICT_CONTRACTS": "true", "PHASE": ""}).returncode == 0

    # Tampered formal merge commit (mutating TASKS.yaml inside the merge commit itself) -> MUST FAIL
    _git(repo, "checkout", "--detach", "main")
    _git(repo, "merge", "--no-ff", "--no-commit", release_head)
    (repo / ".agents/current/TASKS.yaml").write_text(
        (repo / ".agents/current/TASKS.yaml").read_text(encoding="utf-8") + "# tampered in merge\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".agents/current/TASKS.yaml")
    _git(repo, "commit", "-m", "Tampered merge commit")
    assert run_step(repo, history_script, {"BASE_REF": "", "HEAD_REF": "", "ALLOW_PENDING": "false"}).returncode != 0

    # Scenario B: Dormant halted host cycle with empty tasks: [] and ignored synthetic fixture -> MUST PASS
    _git(repo, "checkout", "main")
    (repo / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "halted", "owner": "", "task_id": "", "fencing_token": 5, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    (repo / ".agents/current/TASKS.yaml").write_text("goal_id: M1\ntasks: []\n", encoding="utf-8")
    _git(repo, "add", ".agents/lock.json", ".agents/current/TASKS.yaml")
    _git(repo, "commit", "-m", "enter halted dormant state")
    dormant_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert run_step(repo, check_script, {"EXPECTED_REF": dormant_sha, "REQUIRE_RELEASE": "false"}).returncode == 0
    assert run_step(repo, hygiene_script, {"STRICT_CONTRACTS": "false", "PHASE": ""}).returncode == 0


def test_existing_project_upgrade_preserves_conventions_and_enforces_file_hygiene(tmp_path: Path) -> None:
    """Upgrading an existing repo via install.sh preserves host layout/config while activating deterministic & advisory file hygiene."""
    target = tmp_path / "existing-host"
    target.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(target)], check=True, capture_output=True)
    _git(target, "config", "user.name", "dev")
    _git(target, "config", "user.email", "dev@example.com")

    # Pre-existing host repo with custom directory names, custom .gitignore, custom PLAYBOOK, and custom config.json
    (target / "README.md").write_text("# Host\n[Architecture](handbook/arch.md)\n", encoding="utf-8")
    (target / "handbook").mkdir()
    (target / "handbook/arch.md").write_text("# Architecture\nExisting evergreen handbook.\n", encoding="utf-8")
    (target / "specs/001-auth").mkdir(parents=True)
    (target / "specs/001-auth/spec.md").write_text("# Auth Spec\n", encoding="utf-8")
    (target / "fixtures").mkdir()
    (target / "fixtures/seed.md").write_text("Synthetic [broken](nope.md)\n", encoding="utf-8")
    (target / ".gitignore").write_text("dist/\n*.local\n", encoding="utf-8")

    (target / ".agents/current").mkdir(parents=True)
    custom_playbook = "# Host Custom Playbook\n- Preserve custom rule X\n"
    (target / ".agents/PLAYBOOK.md").write_text(custom_playbook, encoding="utf-8")
    custom_cfg = {
        "schema_version": 1,
        "project_name": "ExistingHost",
        "default_branch": "main",
        "integration_branch": "dev/auto-dev",
        "local_tmp_dir": ".tmp",
        "hygiene": {
            "stale_patterns": [],
            "ignore_globs": ["fixtures/**/*.md"],
            "standard_entrypoints": ["README.md"],
            "max_evidence_file_kb": 1,
        },
    }
    (target / ".agents/config.json").write_text(json.dumps(custom_cfg, indent=2) + "\n", encoding="utf-8")

    # Upgrade via install.sh
    res = subprocess.run(["sh", str(REPO_ROOT / "templates/install.sh"), str(target)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr

    # Existing host constraints, layout, and custom config must be preserved intact
    assert (target / ".agents/PLAYBOOK.md").read_text(encoding="utf-8") == custom_playbook
    assert json.loads((target / ".agents/config.json").read_text(encoding="utf-8"))["hygiene"]["ignore_globs"] == ["fixtures/**/*.md"]
    assert (target / "handbook/arch.md").is_file()
    assert (target / "specs/001-auth/spec.md").is_file()
    gi = (target / ".gitignore").read_text(encoding="utf-8")
    assert "dist/" in gi and ".tmp/" in gi

    # Upgraded SKILL.md delivers the 3-zone boundary automatically
    skill_text = (target / ".agents/skills/autodev-protocol/SKILL.md").read_text(encoding="utf-8")
    assert "3-zone workspace boundary" in skill_text

    # Valid Authority Refs + oversized evidence + orphan note: advisory WARN/INFO only, exits 0 (no over-blocking)
    (target / ".agents/current/GOAL.md").write_text(
        "# Goal G1\n## Authority Refs\n- [Spec](../../specs/001-auth/spec.md)\n- **G1-C1**: Works\n",
        encoding="utf-8",
    )
    ev = target / ".agents/current/evidence/big.txt"
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text("x" * 2048, encoding="utf-8")
    (target / "unlinked_note.md").write_text("# Stray Note\n", encoding="utf-8")
    _git(target, "add", ".")
    _git(target, "commit", "-m", "upgrade forge in existing host")

    hyg_ok = subprocess.run(["python3", ".agents/scripts/hygiene_check.py"], cwd=target, capture_output=True, text=True)
    assert hyg_ok.returncode == 0, hyg_ok.stdout + hyg_ok.stderr
    assert "WARN: Evidence files exceeding 1 KB soft cap" in hyg_ok.stdout
    assert "hygiene.max_evidence_file_kb" in hyg_ok.stdout
    assert "hygiene.standard_entrypoints" in hyg_ok.stdout
    assert "unlinked_note.md" in hyg_ok.stdout
    assert "fixtures/seed.md" not in hyg_ok.stdout

    # Deterministic error 1: tracked file under .tmp/ MUST block
    (target / ".tmp").mkdir(exist_ok=True)
    (target / ".tmp/leak.log").write_text("debug\n", encoding="utf-8")
    _git(target, "add", "-f", ".tmp/leak.log")
    hyg_tmp = subprocess.run(["python3", ".agents/scripts/hygiene_check.py"], cwd=target, capture_output=True, text=True)
    assert hyg_tmp.returncode == 1
    assert ".tmp/leak.log" in hyg_tmp.stdout
    _git(target, "rm", "--cached", "-q", ".tmp/leak.log")

    # Deterministic error 2: broken Authority Refs link in GOAL.md MUST block
    (target / ".agents/current/GOAL.md").write_text(
        "# Goal G1\n## Authority Refs\n- [Missing](../../specs/001-auth/missing.md)\n- **G1-C1**: Works\n",
        encoding="utf-8",
    )
    hyg_ref = subprocess.run(["python3", ".agents/scripts/hygiene_check.py"], cwd=target, capture_output=True, text=True)
    assert hyg_ref.returncode == 1
    assert "missing.md" in hyg_ref.stdout
    assert "hygiene.ignore_globs" in hyg_ref.stdout


def test_subagent_dispatch_distinct_worker_owners_and_child_process_delegation(tmp_path: Path) -> None:
    """proto.py dispatch enforces branch guard, emits distinct implement/review worker owners, and delegates 1 slice."""
    target = tmp_path / "dispatch-app"
    target.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(target)], check=True, capture_output=True)
    _git(target, "config", "user.name", "dev")
    _git(target, "config", "user.email", "dev@example.com")
    (target / "README.md").write_text("# Dispatch App\n", encoding="utf-8")
    (target / ".agents/current").mkdir(parents=True, exist_ok=True)
    subprocess.run(["sh", str(REPO_ROOT / "templates" / "install.sh"), str(target)], check=True, capture_output=True)
    _seed_starter_goal(target)
    _git(target, "add", ".")
    _git(target, "commit", "-m", "init")

    # Create integration_branch then switch back to main to verify WRONG_BRANCH guard
    _git(target, "branch", "dev/auto-dev")

    # On main (wrong branch), dispatch must stop with exit 1
    wrong = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "coord", "--json"],
        cwd=target,
        capture_output=True,
        text=True,
    )
    assert wrong.returncode == 1
    wrong_data = json.loads(wrong.stdout)
    assert wrong_data["action"] == "STOP"
    assert wrong_data["decision"] == "WRONG_BRANCH"

    # Switch to integration_branch (dev/auto-dev)
    _git(target, "checkout", "dev/auto-dev")
    disp1 = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "coord", "--harness", "claude", "--json"],
        cwd=target,
        capture_output=True,
        text=True,
    )
    assert disp1.returncode == 0, disp1.stderr
    p1 = json.loads(disp1.stdout)
    assert p1["action"] == "DISPATCH"
    assert p1["decision"] == "CLAIM"
    assert p1["mode"] == "IMPLEMENT"
    assert p1["task_id"] == "T000"
    assert p1["worker_owner"] == "coord-e1-implement-T000"
    assert "proto.py lock --owner coord-e1-implement-T000 --task-id T000 --expected-epoch 0" in p1["worker_prompt"]
    assert "Do NOT claim a second task" in p1["worker_prompt"]
    assert "--harness claude --owner coord-e1-implement-T000 --expected-epoch 0 --expected-task-id T000 --max-rounds 1 --sleep 0" in p1["child_process_cmd"]

    # Execute the emitted child_process_cmd for 1 slice via custom harness
    harness_script = tmp_path / "slice_worker.py"
    harness_script.write_text(
        "import json, os, subprocess, sys\n"
        "from pathlib import Path\n"
        "owner = os.environ['FORGE_OWNER']\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'lock', '--owner', owner], check=True)\n"
        "subprocess.run(['git', 'add', '.agents/lock.json'], check=True)\n"
        "subprocess.run(['git', 'commit', '-m', 'claim T000'], check=True)\n"
        "tp = Path('.agents/current/TASKS.yaml')\n"
        "tp.write_text(tp.read_text(encoding='utf-8').replace('status: TODO', 'status: IN_REVIEW', 1), encoding='utf-8')\n"
        "lock = json.loads(Path('.agents/lock.json').read_text())\n"
        "with Path('.agents/current/PROGRESS.jsonl').open('a') as progress:\n"
        "    progress.write(json.dumps(dict(ts='2026-01-01T00:00:00Z', node=owner, epoch=lock['fencing_token'], task_id='T000', action='implement', commit=subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()[:12], verify_exit=0, summary='Implemented T000')) + '\\n')\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'run-verify', '--task-id', 'T000'], check=True)\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'unlock'], check=True)\n"
        "subprocess.run(['git', 'add', '.agents/current/TASKS.yaml', '.agents/current/PROGRESS.jsonl', '.agents/current/evidence', '.agents/lock.json'], check=True)\n"
        "subprocess.run(['git', 'commit', '-m', 'complete slice T000'], check=True)\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {harness_script}"
    run_child = subprocess.run(
        ["sh", "-c", p1["child_process_cmd"]],
        cwd=target,
        env=env,
        capture_output=True,
        text=True,
    )
    assert run_child.returncode == 0, run_child.stderr + run_child.stdout

    # Next dispatch must assign a strictly distinct worker_owner for REVIEW
    disp2 = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "coord", "--json"],
        cwd=target,
        capture_output=True,
        text=True,
    )
    assert disp2.returncode == 0, disp2.stderr
    p2 = json.loads(disp2.stdout)
    assert p2["action"] == "DISPATCH"
    assert p2["mode"] == "REVIEW"
    assert p2["task_id"] == "T000"
    assert p2["worker_owner"] == "coord-e2-review-T000"
    assert p2["worker_owner"] != p1["worker_owner"]

    # Completed lock cleanly produces STOP with exit 0
    lock_path = target / ".agents/lock.json"
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_data["status"] = "completed"
    lock_path.write_text(json.dumps(lock_data, indent=2) + "\n", encoding="utf-8")
    disp3 = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "coord", "--json"],
        cwd=target,
        capture_output=True,
        text=True,
    )
    assert disp3.returncode == 0
    p3 = json.loads(disp3.stdout)
    assert p3["action"] == "STOP"
    assert p3["decision"] == "SKIP"


def test_pinned_install_pipe_env_and_ref_flag_fetch_exact_version(tmp_path: Path) -> None:
    """Pinned install via `| FORGE_REF=<tag> bash` and `--ref <tag>` both fetch every asset from <tag>, never main."""
    # Ensure no tracked Markdown doc contains the broken `FORGE_REF=... curl ... |` pipe scoping anti-pattern
    for md in REPO_ROOT.rglob("*.md"):
        if ".git" in md.parts or ".tmp" in md.parts:
            continue
        content = md.read_text(encoding="utf-8")
        assert "FORGE_REF=" not in content or "FORGE_REF=v" not in content.split("curl")[0] if "curl" in content else True
        for line in content.splitlines():
            if "curl" in line and "|" in line and "FORGE_REF=" in line:
                assert line.index("FORGE_REF=") > line.index("|"), f"Broken pipe FORGE_REF scoping in {md}: {line}"

    # Create a mock curl executable that records requested URLs and serves files from REPO_ROOT
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_file = tmp_path / "curl_urls.log"
    mock_curl = bin_dir / "curl"
    mock_curl.write_text(
        f"#!/usr/bin/env python3\n"
        f"import shutil, sys\n"
        f"from pathlib import Path\n"
        f"args = sys.argv[1:]\n"
        f"url = next(a for a in args if a.startswith('https://'))\n"
        f"out = args[args.index('-o') + 1]\n"
        f"Path({str(log_file)!r}).open('a', encoding='utf-8').write(url + '\\n')\n"
        f"prefix = 'https://raw.githubusercontent.com/agateon/forge/'\n"
        f"rest = url.removeprefix(prefix)\n"
        f"ref, rel = rest.split('/', 1)\n"
        f"src = Path({str(REPO_ROOT)!r}) / rel\n"
        f"shutil.copyfile(src, out)\n",
        encoding="utf-8",
    )
    mock_curl.chmod(0o755)

    # Create a hermetic local bare git repo with tag v0.1.1 so remote SHA resolution is deterministic offline
    remote_src = tmp_path / "remote-src"
    remote_src.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(remote_src)], check=True, capture_output=True)
    _git(remote_src, "config", "user.name", "release")
    _git(remote_src, "config", "user.email", "release@example.com")
    (remote_src / "VERSION").write_text("0.1.1\n", encoding="utf-8")
    _git(remote_src, "add", "VERSION")
    _git(remote_src, "commit", "-m", "v0.1.1")
    _git(remote_src, "tag", "-a", "v0.1.1", "-m", "release v0.1.1")
    expected_sha = _git(remote_src, "rev-parse", "HEAD").stdout.strip()

    install_src = REPO_ROOT / "templates" / "install.sh"
    env = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    env["FORGE_GIT_URL"] = str(remote_src)

    # 1. Pipe-right FORGE_REF=v0.1.1 bash -s -- ... resolves tag to immutable 40-char SHA
    t1 = tmp_path / "repo-pipe-env"
    t1.mkdir()
    r1 = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", f"cat '{install_src}' | FORGE_REF=v0.1.1 bash --noprofile --norc -s -- '{t1}' --with-ci"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r1.returncode == 0, r1.stderr + r1.stdout
    urls1 = log_file.read_text(encoding="utf-8").splitlines()
    assert urls1, "Expected mock curl to be invoked"
    assert all(f"/agateon/forge/{expected_sha}/" in u for u in urls1), f"Expected immutable SHA {expected_sha} in all URLs: {urls1}"
    assert (t1 / ".agents/scripts/proto.py").read_bytes() == (REPO_ROOT / "runtime/scripts/proto.py").read_bytes()
    ident1 = json.loads((t1 / ".agents/forge-install.json").read_text(encoding="utf-8"))
    assert ident1["commit_sha"] == expected_sha
    assert ident1["source_ref"] == "v0.1.1"

    # 2. Explicit --ref v0.1.1 flag resolves tag to immutable 40-char SHA
    log_file.write_text("", encoding="utf-8")
    t2 = tmp_path / "repo-ref-flag"
    t2.mkdir()
    r2 = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", f"cat '{install_src}' | bash --noprofile --norc -s -- '{t2}' --ref v0.1.1 --with-ci"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert r2.returncode == 0, r2.stderr + r2.stdout
    urls2 = log_file.read_text(encoding="utf-8").splitlines()
    assert urls2, "Expected mock curl to be invoked"
    assert all(f"/agateon/forge/{expected_sha}/" in u for u in urls2), f"Expected immutable SHA {expected_sha} in all URLs: {urls2}"

    # 3. Unreachable git remote falls back to literal ref unless --require-sha is set
    log_file.write_text("", encoding="utf-8")
    env_no_git = {**env, "FORGE_GIT_URL": str(tmp_path / "nonexistent-remote.git")}
    t3 = tmp_path / "repo-ref-fallback"
    t3.mkdir()
    r3_req = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", f"cat '{install_src}' | bash --noprofile --norc -s -- '{t3}' --ref v0.1.1 --require-sha"],
        env=env_no_git,
        capture_output=True,
        text=True,
    )
    assert r3_req.returncode != 0
    assert "--require-sha" in r3_req.stderr

    r3_ok = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", f"cat '{install_src}' | bash --noprofile --norc -s -- '{t3}' --ref v0.1.1"],
        env=env_no_git,
        capture_output=True,
        text=True,
    )
    assert r3_ok.returncode == 0, r3_ok.stderr
    urls3 = log_file.read_text(encoding="utf-8").splitlines()
    assert all("/agateon/forge/v0.1.1/" in u for u in urls3), f"Expected fallback ref URLs: {urls3}"
    ident3 = json.loads((t3 / ".agents/forge-install.json").read_text(encoding="utf-8"))
    assert ident3["commit_sha"] is None
    assert ident3["source_ref"] == "v0.1.1"


def test_dispatch_stale_rejection_failure_propagation_and_real_implement_review_loop(tmp_path: Path) -> None:
    """End-to-end test: capability propagation, stale-dispatch discard, single-slice error exit, and real IMPLEMENT->REVIEW."""
    remote = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)

    coord = tmp_path / "coord"
    coord.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(coord)], check=True, capture_output=True)
    _git(coord, "config", "user.name", "coord")
    _git(coord, "config", "user.email", "coord@example.com")
    (coord / "README.md").write_text("# App\n", encoding="utf-8")
    (coord / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (coord / ".agents/current").mkdir(parents=True, exist_ok=True)
    subprocess.run(["sh", str(REPO_ROOT / "templates" / "install.sh"), str(coord)], check=True, capture_output=True)
    _seed_starter_goal(coord)
    (coord / ".agents/current/GOAL.md").write_text("# Goal G1\n\n- **G1-C1**: Update app value.\n", encoding="utf-8")
    (coord / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T001\n"
        "    milestone: M1\n"
        "    title: Update app value\n"
        "    status: TODO\n"
        "    depends_on: []\n"
        "    fail_count: 0\n"
        "    review_rounds: 0\n"
        "    node_requirement: local_browser\n"
        "    context_files: [app.py]\n"
        "    write_scope: [app.py]\n"
        "    bdd_criteria: [VALUE becomes 2]\n"
        "    verify_cmd: \"python3 -c 'import app; assert app.VALUE == 2'\"\n",
        encoding="utf-8",
    )
    _git(coord, "add", ".")
    _git(coord, "commit", "-m", "init")
    _git(coord, "remote", "add", "origin", str(remote))
    _git(coord, "push", "-u", "origin", "main")
    _git(coord, "checkout", "-b", "dev/auto-dev")
    _git(coord, "push", "-u", "origin", "dev/auto-dev")

    # 1. Dispatch with required capability embeds --capabilities, --task-id, --expected-epoch
    d0 = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "coord", "--capabilities", "local_browser", "--json"],
        cwd=coord,
        capture_output=True,
        text=True,
        check=True,
    )
    p0 = json.loads(d0.stdout)
    assert p0["action"] == "DISPATCH"
    assert p0["task_id"] == "T001"
    assert p0["expected_epoch"] == 0
    assert p0["capabilities"] == ["local_browser"]
    assert "--capabilities local_browser" in p0["worker_prompt"]
    assert "--expected-epoch 0" in p0["worker_prompt"]
    assert "--capabilities local_browser" in p0["child_process_cmd"]
    assert "--expected-epoch 0 --expected-task-id T001" in p0["child_process_cmd"]

    # 2. Single-slice child-process failure MUST propagate non-zero exit code (never masked as 0)
    env_fail = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
    env_fail["FORGE_HARNESS_CMD"] = "exit 7"
    fail_run = subprocess.run(
        ["sh", "-c", p0["child_process_cmd"]],
        cwd=coord,
        env=env_fail,
        capture_output=True,
        text=True,
    )
    assert fail_run.returncode == 7, f"Expected exit 7, got {fail_run.returncode}: {fail_run.stderr}"

    # 3. Real Worker 1 (IMPLEMENT) executes via child_process_cmd, locks, edits app.py, passes gates, unlocks & pushes
    impl_worker = tmp_path / "impl_worker.py"
    impl_worker.write_text(
        "import json, os, subprocess, sys\n"
        "from pathlib import Path\n"
        "owner = os.environ['FORGE_OWNER']\n"
        "tid = os.environ['FORGE_TASK_ID']\n"
        "caps = os.environ['FORGE_CAPABILITIES']\n"
        "exp_epoch = os.environ['FORGE_EXPECTED_EPOCH']\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'lock', '--owner', owner, '--task-id', tid, '--expected-epoch', exp_epoch, '--capabilities', caps], check=True)\n"
        "subprocess.run(['git', 'add', '.agents/lock.json'], check=True)\n"
        "subprocess.run(['git', 'commit', '-m', f'chore: lock {owner} {tid}'], check=True)\n"
        "subprocess.run(['git', 'push'], check=True)\n"
        "Path('app.py').write_text('VALUE = 2\\n', encoding='utf-8')\n"
        "tp = Path('.agents/current/TASKS.yaml')\n"
        "tp.write_text(tp.read_text(encoding='utf-8').replace('status: TODO', 'status: IN_REVIEW', 1), encoding='utf-8')\n"
        "with Path('.agents/current/PROGRESS.jsonl').open('a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps({'ts': '2026-12-09T00:00:00Z', 'node': owner, 'epoch': 1, 'task_id': tid, 'action': 'implement', 'commit': subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()[:12], 'verify_exit': 0, 'summary': 'updated VALUE to 2'}) + '\\n')\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'run-verify', '--task-id', tid], check=True)\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'check'], check=True)\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'verify-diff', '--base-ref', 'auto', '--task-id', tid, '--strict-scope'], check=True)\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'unlock'], check=True)\n"
        "subprocess.run(['git', 'add', '-A'], check=True)\n"
        "subprocess.run(['git', 'commit', '-m', f'feat: {tid} update value'], check=True)\n"
        "subprocess.run(['git', 'push'], check=True)\n",
        encoding="utf-8",
    )
    env_impl = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
    env_impl["FORGE_HARNESS_CMD"] = f"{sys.executable} {impl_worker}"
    r_impl = subprocess.run(["sh", "-c", p0["child_process_cmd"]], cwd=coord, env=env_impl, capture_output=True, text=True)
    assert r_impl.returncode == 0, r_impl.stderr + r_impl.stdout

    # 4. Stale dispatch p0 (expected_epoch=0) MUST now be rejected with exit 3 by both proto.py lock and forge-loop.sh
    stale_lock = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "lock", "--owner", "stale-w", "--task-id", "T001", "--expected-epoch", "0", "--capabilities", "local_browser"],
        cwd=coord,
        capture_output=True,
        text=True,
    )
    assert stale_lock.returncode == 3
    assert "STALE_DISPATCH" in stale_lock.stdout

    stale_child = subprocess.run(["sh", "-c", p0["child_process_cmd"]], cwd=coord, env=env_fail, capture_output=True, text=True)
    assert stale_child.returncode == 3
    assert "STALE_DISPATCH" in stale_child.stderr

    # 5. Recomputing dispatch produces fresh REVIEW packet with distinct worker_owner at expected_epoch=1
    d1 = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "coord", "--capabilities", "local_browser", "--json"],
        cwd=coord,
        capture_output=True,
        text=True,
        check=True,
    )
    p1 = json.loads(d1.stdout)
    assert p1["action"] == "DISPATCH"
    assert p1["mode"] == "REVIEW"
    assert p1["expected_epoch"] == 1
    assert p1["worker_owner"] == "coord-e2-review-T001"
    assert p1["worker_owner"] != p0["worker_owner"]

    # 6. Real Worker 2 (independent REVIEW) locks, verifies, marks DONE, unlocks & pushes
    rev_worker = tmp_path / "rev_worker.py"
    rev_worker.write_text(
        "import json, os, subprocess, sys\n"
        "from pathlib import Path\n"
        "owner = os.environ['FORGE_OWNER']\n"
        "tid = os.environ['FORGE_TASK_ID']\n"
        "caps = os.environ['FORGE_CAPABILITIES']\n"
        "exp_epoch = os.environ['FORGE_EXPECTED_EPOCH']\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'lock', '--owner', owner, '--task-id', tid, '--expected-epoch', exp_epoch, '--capabilities', caps], check=True)\n"
        "subprocess.run(['git', 'add', '.agents/lock.json'], check=True)\n"
        "subprocess.run(['git', 'commit', '-m', f'chore: lock {owner} {tid} review'], check=True)\n"
        "subprocess.run(['git', 'push'], check=True)\n"
        "tp = Path('.agents/current/TASKS.yaml')\n"
        "tp.write_text(tp.read_text(encoding='utf-8').replace('status: IN_REVIEW', 'status: DONE', 1), encoding='utf-8')\n"
        "with Path('.agents/current/PROGRESS.jsonl').open('a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps({'ts': '2026-12-09T00:01:00Z', 'node': owner, 'epoch': 2, 'task_id': tid, 'action': 'review_pass', 'commit': subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()[:12], 'verify_exit': 0, 'summary': 'verified VALUE == 2'}) + '\\n')\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'run-verify', '--task-id', tid], check=True)\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'check'], check=True)\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'verify-diff', '--base-ref', 'auto', '--task-id', tid], check=True)\n"
        "subprocess.run([sys.executable, '.agents/scripts/proto.py', 'unlock'], check=True)\n"
        "subprocess.run(['git', 'add', '-A'], check=True)\n"
        "subprocess.run(['git', 'commit', '-m', f'chore: review_pass {tid}'], check=True)\n"
        "subprocess.run(['git', 'push'], check=True)\n",
        encoding="utf-8",
    )
    env_rev = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
    env_rev["FORGE_HARNESS_CMD"] = f"{sys.executable} {rev_worker}"
    r_rev = subprocess.run(["sh", "-c", p1["child_process_cmd"]], cwd=coord, env=env_rev, capture_output=True, text=True)
    assert r_rev.returncode == 0, r_rev.stderr + r_rev.stdout

    # 7. Full multi-turn dispatched history passes proto.py verify-history
    vh = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "verify-history", "--base-ref", "main", "--head-ref", "dev/auto-dev", "--allow-pending-review"],
        cwd=coord,
        capture_output=True,
        text=True,
    )
    assert vh.returncode == 0, vh.stdout + vh.stderr


def test_progressive_disclosure_adapters_dispatch_and_loop_routing(tmp_path: Path) -> None:
    """install.sh syncs adapters & TEMPLATES.md; proto.py dispatch and forge-loop.sh route to per-runtime adapter without loading full PROTOCOL.md."""
    host = tmp_path / "host-adapters"
    host.mkdir()
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Tester")
    _git(host, "config", "user.email", "tester@example.com")
    (host / "README.md").write_text("# Host\n", encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "init")

    (host / ".agents/current").mkdir(parents=True, exist_ok=True)
    res = subprocess.run(["sh", str(REPO_ROOT / "templates/install.sh"), str(host)], cwd=REPO_ROOT, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr

    # All progressive-disclosure assets installed
    for rel in (
        ".agents/PROTOCOL.md",
        ".agents/RELEASE-ACCEPTANCE.md",
        ".agents/TEMPLATES.md",
        ".agents/adapters/README.md",
        ".agents/adapters/gemini-task-sandbox.md",
        ".agents/adapters/dsh.md",
        ".agents/adapters/local-cli.md",
        ".agents/adapters/connector-3d.md",
    ):
        assert (host / rel).is_file(), f"Missing installed asset {rel}"
    assert not (host / ".agents/CONNECTOR-ADAPTER.md").exists()

    # Set up active dev/auto-dev branch with a claimable task
    _git(host, "checkout", "-b", "dev/auto-dev")
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 4, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    (host / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T010\n    title: Build feature\n    status: TODO\n    depends_on: []\n    write_scope: [app.py]\n",
        encoding="utf-8",
    )
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "seed goal")

    # 1. proto.py dispatch --adapter gemini-task-sandbox injects adapter pointer & passes --adapter to child_process_cmd
    d_ok = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "coord-1", "--adapter", "gemini-task-sandbox", "--json"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert d_ok.returncode == 0, d_ok.stderr
    plan = json.loads(d_ok.stdout)
    assert plan["action"] == "DISPATCH"
    assert plan["adapter"] == "gemini-task-sandbox"
    assert plan["adapter_path"] == ".agents/adapters/gemini-task-sandbox.md"
    assert ".agents/adapters/gemini-task-sandbox.md" in plan["worker_prompt"]
    assert ".agents/PROTOCOL.md" not in plan["worker_prompt"]
    assert "--adapter gemini-task-sandbox" in plan["child_process_cmd"]

    # 2. Unknown adapter fails cleanly with exit 1
    d_bad = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "coord-1", "--adapter", "nonexistent", "--json"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert d_bad.returncode == 1
    bad_plan = json.loads(d_bad.stdout)
    assert bad_plan["decision"] == "ERROR"
    assert "gemini-task-sandbox" in bad_plan["reason"]

    # 3. forge-loop.sh auto-maps opencode -> local-cli and omits full PROTOCOL.md
    fl_auto = subprocess.run(["sh", ".agents/scripts/forge-loop.sh", "--harness", "opencode", "--dry-run"], cwd=host, capture_output=True, text=True)
    assert fl_auto.returncode == 0, fl_auto.stderr
    assert ".agents/skills/autodev-protocol/SKILL.md" in fl_auto.stdout
    assert ".agents/adapters/local-cli.md" in fl_auto.stdout
    assert ".agents/PROTOCOL.md" not in fl_auto.stdout

    # 4. forge-loop.sh --adapter explicitly overrides default mapping
    fl_ovr = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--harness", "codex", "--adapter", "gemini-task-sandbox", "--dry-run"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert fl_ovr.returncode == 0, fl_ovr.stderr
    assert ".agents/adapters/gemini-task-sandbox.md" in fl_ovr.stdout


def test_connector_3d_dispatch_isolation_and_legacy_upgrade_migration(tmp_path: Path) -> None:
    """Connector 3D dispatch omits Native Git commands & forge-loop.sh rejects connector-3d; install.sh migrates legacy CONNECTOR-ADAPTER.md."""
    host = tmp_path / "host-legacy-upgrade"
    host.mkdir()
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Tester")
    _git(host, "config", "user.email", "tester@example.com")
    (host / "README.md").write_text("# Legacy Host\n", encoding="utf-8")

    # Seed legacy host state with old .agents/CONNECTOR-ADAPTER.md and custom private files
    (host / ".agents").mkdir(parents=True)
    (host / ".agents/CONNECTOR-ADAPTER.md").write_text("# Legacy Connector Adapter\n", encoding="utf-8")
    (host / ".agents/PLAYBOOK.md").write_text("# Private Playbook\nKeep me.\n", encoding="utf-8")
    (host / ".agents/config.json").write_text(
        json.dumps({"integration_branch": "dev/auto-dev", "default_branch": "main", "protocol": {}, "hygiene": {}}, indent=2) + "\n",
        encoding="utf-8",
    )
    _git(host, "add", ".")
    _git(host, "commit", "-m", "seed legacy host")

    # 1. Upgrading via install.sh removes legacy CONNECTOR-ADAPTER.md without touching private files
    (host / ".agents/current").mkdir(parents=True, exist_ok=True)
    up = subprocess.run(
        ["sh", str(REPO_ROOT / "templates/install.sh"), str(host)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert up.returncode == 0, up.stderr
    assert not (host / ".agents/CONNECTOR-ADAPTER.md").exists()
    assert (host / ".agents/adapters/connector-3d.md").is_file()
    assert "Migrated legacy .agents/CONNECTOR-ADAPTER.md" in up.stdout
    assert "Keep me." in (host / ".agents/PLAYBOOK.md").read_text(encoding="utf-8")

    # Set up claimable task on dev/auto-dev
    _git(host, "checkout", "-b", "dev/auto-dev")
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 2, "expire_at": ""}) + "\n",
        encoding="utf-8",
    )
    (host / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T010\n    title: Connector slice\n    status: TODO\n    depends_on: []\n    write_scope: [app.py]\n",
        encoding="utf-8",
    )
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "seed goal")

    # 2. proto.py dispatch --adapter connector-3d emits Connector 3D steps with zero Native Git commands and empty child_process_cmd
    d3 = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "conn-coord", "--adapter", "connector-3d", "--json"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert d3.returncode == 0, d3.stderr
    plan = json.loads(d3.stdout)
    assert plan["action"] == "DISPATCH"
    assert plan["adapter"] == "connector-3d"
    assert plan["adapter_path"] == ".agents/adapters/connector-3d.md"
    assert plan["child_process_cmd"] == ""
    prompt = plan["worker_prompt"]
    assert ".agents/adapters/connector-3d.md" in prompt
    assert "connector_turn.py prepare" in prompt
    assert "forge/connector/claim/" in prompt
    for forbidden in ("git fetch", "git pull", "git push", "proto.py lock", "proto.py unlock"):
        assert forbidden not in prompt, f"Connector 3D dispatch prompt must not contain Native Git command {forbidden!r}"

    # 3. forge-loop.sh explicitly rejects --adapter connector-3d
    fl_bad = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--adapter", "connector-3d", "--dry-run"],
        cwd=host,
        capture_output=True,
        text=True,
    )
    assert fl_bad.returncode == 2
    assert "connector-3d" in fl_bad.stderr
# contract: F1-C6
# contract: F3-C6
def test_install_sh_host_asset_boundary_identity_and_local_ref_guard(tmp_path: Path) -> None:
    """Fresh install enforces host asset boundary, writes accurate .agents/forge-install.json, and blocks local ref spoofing."""
    import hashlib
    import shutil

    target = tmp_path / "clean-host"
    target.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(target)], check=True, capture_output=True)

    (target / ".agents/current").mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["sh", str(REPO_ROOT / "templates/install.sh"), str(target), "--source-dir", str(REPO_ROOT), "--require-sha"],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr + res.stdout

    # 1. Verify .agents/forge-install.json identity & exact SHA-256 digests
    ident_path = target / ".agents/forge-install.json"
    assert ident_path.is_file()
    ident = json.loads(ident_path.read_text(encoding="utf-8"))
    head_sha = _git(REPO_ROOT, "rev-parse", "HEAD").stdout.strip().lower()
    expected_version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))

    assert ident["schema_version"] == 1
    assert ident["version"] == expected_version
    assert ident["commit_sha"] == head_sha
    assert ident["source_origin"] == f"local:{REPO_ROOT.resolve()}"
    assert ident["installed_at"].endswith("Z")
    assert ident["manifest_sha256"] == hashlib.sha256((REPO_ROOT / "runtime/manifest.json").read_bytes()).hexdigest()

    expected_dsts = {item["dst"] for item in manifest["runtime_assets"]}
    assert set(ident["assets"].keys()) == expected_dsts
    for rel, digest in ident["assets"].items():
        installed_file = target / rel
        assert installed_file.is_file(), f"Missing installed runtime asset: {rel}"
        assert hashlib.sha256(installed_file.read_bytes()).hexdigest() == digest

    # 2. Strict host asset boundary: zero Forge internal docs/research/tests/controller/state leaked
    for forbidden in (
        "docs/research",
        "tests",
        "scripts/bump_version.py",
        "CHANGELOG.md",
        "VERSION",
        ".agents/controller-version.json",
        ".agents/current/ACCEPTANCE.json",
    ):
        assert not (target / forbidden).exists(), f"Forge internal asset leaked into host: {forbidden}"
    assert "Forge v0.3.0" not in (target / ".agents/current/GOAL.md").read_text(encoding="utf-8")
    assert not list(target.glob(".forge-install-stage-*"))

    # 3. Anti-spoofing: local checkout with mismatched --ref MUST fail without touching target
    target_mismatch = tmp_path / "mismatch-host"
    target_mismatch.mkdir()
    parent_sha = _git(REPO_ROOT, "rev-parse", "HEAD~1").stdout.strip()
    bad_ref = subprocess.run(
        ["sh", str(REPO_ROOT / "templates/install.sh"), str(target_mismatch), "--source-dir", str(REPO_ROOT), "--ref", parent_sha],
        capture_output=True,
        text=True,
    )
    assert bad_ref.returncode != 0
    assert "does not match requested --ref" in bad_ref.stderr
    assert not (target_mismatch / ".agents").exists()

    # 4. Offline non-git local copy records local-unversioned cleanly and enforces --require-sha
    offline_src = tmp_path / "offline-forge"
    shutil.copytree(REPO_ROOT / "runtime", offline_src / "runtime")
    shutil.copytree(REPO_ROOT / "templates", offline_src / "templates")
    shutil.copy2(REPO_ROOT / "VERSION", offline_src / "VERSION")

    t_offline = tmp_path / "offline-host"
    t_offline.mkdir()
    req_fail = subprocess.run(
        ["sh", str(offline_src / "templates/install.sh"), str(t_offline), "--require-sha"],
        capture_output=True,
        text=True,
    )
    assert req_fail.returncode != 0
    assert "--require-sha" in req_fail.stderr

    ok_offline = subprocess.run(
        ["sh", str(offline_src / "templates/install.sh"), str(t_offline)],
        capture_output=True,
        text=True,
    )
    assert ok_offline.returncode == 0, ok_offline.stderr
    off_ident = json.loads((t_offline / ".agents/forge-install.json").read_text(encoding="utf-8"))
    assert off_ident["commit_sha"] is None
    assert off_ident["source_ref"] == "local-unversioned"
    assert off_ident["version"] == expected_version


# contract: F1-C6
# contract: F3-C6
def test_install_sh_v022_to_v030_upgrade_preserves_all_host_state(tmp_path: Path) -> None:
    """Upgrading a v0.2.2 host to v0.3.0 refreshes runtime assets while preserving Goal, archive, config, project-state, and lock."""
    host = tmp_path / "v022-host"
    host.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(host)], check=True, capture_output=True)
    _git(host, "config", "user.name", "hostdev")
    _git(host, "config", "user.email", "hostdev@example.com")

    # Seed realistic v0.2.2 host layout & private state
    (host / ".agents/scripts").mkdir(parents=True)
    (host / ".agents/current").mkdir(parents=True)
    (host / ".agents/archive/G0").mkdir(parents=True)

    (host / ".agents/PROTOCOL.md").write_text("# Old v0.2.2 Protocol\n", encoding="utf-8")
    (host / ".agents/scripts/proto.py").write_text("#!/usr/bin/env python3\nprint('old v0.2.2')\n", encoding="utf-8")
    (host / ".agents/CONNECTOR-ADAPTER.md").write_text("# Legacy Connector\n", encoding="utf-8")

    host_files = {
        ".agents/config.json": json.dumps(
            {
                "schema_version": 1,
                "project_name": "HostV022",
                "default_branch": "main",
                "integration_branch": "dev/forge",
                "project_policy": {
                    "authorization_mode": "bounded_continuous",
                    "authorization_ref": "AUTH-2026-01",
                    "allowed_sources": ["roadmap", "issues"],
                },
            },
            indent=2,
        ) + "\n",
        ".agents/PLAYBOOK.md": "# HostV022 Playbook\n- Never break API v1\n",
        ".agents/lock.json": json.dumps(
            {"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 42, "expire_at": ""},
            indent=2,
        ) + "\n",
        ".agents/project-state.json": json.dumps(
            {"schema_version": 1, "authorization_ref": "AUTH-2026-01", "last_completed_goal": "G0", "triaged_sources": {}, "pending_writebacks": []},
            indent=2,
        ) + "\n",
        ".agents/current/GOAL.md": "# Goal G1\n- **G1-C1**: Preserve host goal\n",
        ".agents/current/TASKS.yaml": "goal_id: G1\ntasks:\n  - id: T010\n    status: TODO\n    depends_on: []\n",
        ".agents/current/DECISIONS.md": "# Decisions\n- D1: Keep SQLite\n",
        ".agents/current/HANDOFF.md": "# Handoff\n- In progress\n",
        ".agents/current/PROGRESS.jsonl": '{"ts":"2026-12-01T00:00:00Z","task_id":"T000","action":"bootstrap"}\n',
        ".agents/archive/G0/GOAL.md": "# Archived Goal G0\nCompleted in v0.2.2.\n",
    }
    for rel, content in host_files.items():
        (host / rel).write_text(content, encoding="utf-8")

    up = subprocess.run(
        ["sh", str(REPO_ROOT / "templates/install.sh"), str(host)],
        capture_output=True,
        text=True,
    )
    assert up.returncode == 0, up.stderr + up.stdout

    # Runtime assets upgraded to candidate v0.3.0
    assert (host / ".agents/scripts/proto.py").read_bytes() == (REPO_ROOT / "runtime/scripts/proto.py").read_bytes()
    assert "project-decide" in (host / ".agents/PROTOCOL.md").read_text(encoding="utf-8")
    assert not (host / ".agents/CONNECTOR-ADAPTER.md").exists()
    assert (host / ".agents/adapters/connector-3d.md").is_file()
    assert (host / ".agents/forge-install.json").is_file()

    # Every host-owned file preserved byte-for-byte
    for rel, expected in host_files.items():
        assert (host / rel).read_text(encoding="utf-8") == expected, f"Host state mutated on upgrade: {rel}"
    assert not list(host.glob(".forge-install-stage-*"))


# contract: F1-C6
# contract: F3-C6
def test_install_sh_staged_validation_failure_and_mid_swap_rollback(tmp_path: Path) -> None:
    """Staging validation errors and mid-swap failures roll back cleanly without mixing old/new versions."""
    import shutil

    host = tmp_path / "rollback-host"
    host.mkdir()
    (host / ".agents/scripts").mkdir(parents=True)
    (host / ".agents/current").mkdir(parents=True)

    old_state = {
        ".agents/PROTOCOL.md": "# Old Protocol v0.2.2\n",
        ".agents/RELEASE-ACCEPTANCE.md": "# Old Release Acceptance\n",
        ".agents/TEMPLATES.md": "# Old Templates\n",
        ".agents/scripts/proto.py": "#!/usr/bin/env python3\nprint('v0.2.2')\n",
        ".agents/CONNECTOR-ADAPTER.md": "# Old Legacy Connector\n",
        ".agents/forge-install.json": json.dumps({"schema_version": 1, "version": "0.2.2", "commit_sha": "a" * 40}) + "\n",
        ".agents/PLAYBOOK.md": "# Host Playbook\n",
        ".agents/config.json": '{"project_name": "RollbackHost"}\n',
        ".agents/current/GOAL.md": "# Goal G9\n",
    }
    for rel, content in old_state.items():
        (host / rel).write_text(content, encoding="utf-8")

    # 1. Pre-swap validation failure (corrupt Python syntax in source runtime/scripts/proto.py)
    bad_src = tmp_path / "corrupt-forge"
    shutil.copytree(REPO_ROOT / "runtime", bad_src / "runtime")
    shutil.copytree(REPO_ROOT / "templates", bad_src / "templates")
    (bad_src / "runtime/scripts/proto.py").write_text("def broken(:\n", encoding="utf-8")

    r_bad = subprocess.run(
        ["sh", str(bad_src / "templates/install.sh"), str(host)],
        capture_output=True,
        text=True,
    )
    assert r_bad.returncode != 0
    for rel, expected in old_state.items():
        assert (host / rel).read_text(encoding="utf-8") == expected
    assert not (host / ".agents/adapters/connector-3d.md").exists()
    assert not list(host.glob(".forge-install-stage-*"))

    # 2. Mid-swap failure after 3 swaps MUST roll back all swapped & newly created files atomically
    env_fail = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
    env_fail["FORGE_INSTALL_FAIL_AFTER_N_SWAPS"] = "3"
    r_mid = subprocess.run(
        ["sh", str(REPO_ROOT / "templates/install.sh"), str(host)],
        env=env_fail,
        capture_output=True,
        text=True,
    )
    assert r_mid.returncode != 0
    assert "rolled back" in r_mid.stderr.lower()

    # Every pre-existing file (including the first 3 swapped files & legacy file) restored byte-for-byte
    for rel, expected in old_state.items():
        assert (host / rel).read_text(encoding="utf-8") == expected, f"File not rolled back: {rel}"
    # Newly created runtime assets (like adapters/README.md) must not remain
    assert not (host / ".agents/adapters/README.md").exists()
    assert not (host / ".agents/scripts/hygiene_check.py").exists()
    assert not list(host.glob(".forge-install-stage-*"))


# contract: F4-C1
# contract: F4-C2
def test_unified_dispatch_forgel_loop_skill_and_gemini_sandbox_lock_commit_push_cas(tmp_path: Path) -> None:
    """dispatch, forge-loop.sh, SKILL.md, and gemini-task-sandbox.md enforce local lock/unlock -> stage -> commit -F -> non-force push CAS."""
    repo = tmp_path / "repo-t409"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "dev/auto-dev", str(repo)], check=True, capture_output=True)
    _git(repo, "config", "user.name", "coord")
    _git(repo, "config", "user.email", "coord@example.com")
    (repo / ".agents/current").mkdir(parents=True, exist_ok=True)
    subprocess.run(["sh", str(REPO_ROOT / "templates/install.sh"), str(repo)], check=True, capture_output=True)
    (repo / ".agents/config.json").write_text(
        json.dumps({"integration_branch": "dev/auto-dev"}, indent=2) + "\n",
        encoding="utf-8",
    )
    _seed_starter_goal(repo)
    (repo / ".agents/current/GOAL.md").write_text("# Goal G1\n\n- **G1-C1**: Verify dispatch contract.\n", encoding="utf-8")
    (repo / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G1\n"
        "tasks:\n"
        "  - id: T010\n"
        "    milestone: M1\n"
        "    title: Sample task\n"
        "    status: TODO\n"
        "    context_files: []\n"
        "    bdd_criteria: ['ok']\n"
        "    depends_on: []\n"
        "    fail_count: 0\n"
        "    review_rounds: 0\n"
        "    verify_cmd: python3 --version\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "chore: seed repo")

    # 1. Default dispatch worker_prompt clarifies lock/unlock local mutation -> stage -> commit -F -> non-force push
    d1 = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "dispatch", "--owner", "coord", "--json"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert d1.returncode == 0, d1.stderr + d1.stdout
    p1 = json.loads(d1.stdout)
    wp1 = p1["worker_prompt"]
    assert "only mutates local" in wp1
    assert "--write-commit-msg" in wp1
    assert "git add .agents/lock.json" in wp1
    assert "git commit -F" in wp1
    assert "non-force `git push`" in wp1
    assert "proto.py unlock --write-commit-msg" in wp1
    assert "push the lock commit" not in wp1

    # 2. gemini-task-sandbox dispatch stays platform-neutral in core proto.py and delegates sandbox rules to the adapter file
    d2 = subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "dispatch",
            "--owner",
            "coord",
            "--adapter",
            "gemini-task-sandbox",
            "--json",
        ],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert d2.returncode == 0, d2.stderr + d2.stdout
    p2 = json.loads(d2.stdout)
    assert p2["adapter"] == "gemini-task-sandbox"
    assert p2["adapter_path"] == ".agents/adapters/gemini-task-sandbox.md"
    wp2 = p2["worker_prompt"]
    assert ".agents/adapters/gemini-task-sandbox.md" in wp2
    assert "git commit -F" in wp2
    assert "non-force `git push`" in wp2
    assert "local_only" not in wp2
    assert "per_milestone" not in wp2

    # The native loop uses the same staged commit and CAS instructions from dispatch.
    loop_sh = (REPO_ROOT / "runtime/scripts/forge-loop.sh").read_text(encoding="utf-8")
    assert "forge-loop.py" in loop_sh
    loop_entry = (REPO_ROOT / "runtime/scripts/forge-loop.py").read_text(encoding="utf-8")
    loop_txt = (REPO_ROOT / "runtime/scripts/forge_lib/forge_loop_impl.py").read_text(encoding="utf-8")
    assert "forge_loop_impl.py" in loop_entry
    assert "proto.cmd_dispatch" in loop_txt
    assert 'get("worker_prompt")' in loop_txt

    skill_txt = (REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md").read_text(encoding="utf-8")
    assert "driver-begin" in skill_txt
    assert "driver-settle" in skill_txt
    assert "never push without committing first" in skill_txt
    assert "git add/commit/push" in skill_txt
    assert "no `local_only`/`per_milestone` skipping" in skill_txt

    # Platform-specific single-command & separate-turn commit -F discipline lives cleanly in gemini-task-sandbox.md
    adapter_txt = (REPO_ROOT / "runtime/adapters/gemini-task-sandbox.md").read_text(encoding="utf-8")
    assert "单条独立命令" in adapter_txt
    assert "git commit -F <msg_file>" in adapter_txt
    assert "严格拆为独立工具轮次" in adapter_txt
    assert "严禁未 commit 直接 push" in adapter_txt
    assert "逐切片远端 CAS/Fencing 持久化" in adapter_txt
