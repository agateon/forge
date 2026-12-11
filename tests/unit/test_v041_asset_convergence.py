"""Contract tests for Forge v0.4.1 T502 (F5-C3): Authoritative Asset Convergence & v0.4.0 Post-Release Defect Fixes."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "templates/install.sh"
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))

from forge_lib import config_policy  # noqa: E402


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k != "BASH_ENV"}


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=True,
    )


def _init_host(tmp_path: Path, name: str) -> Path:
    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Tester")
    _git(host, "config", "user.email", "tester@example.com")
    (host / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    _git(host, "add", "README.md")
    _git(host, "commit", "-m", "init host")
    _git(host, "checkout", "-b", "dev/auto-dev")
    return host


def _install(host: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )


# contract: F5-C3
def test_fresh_install_starts_halted_empty_no_fake_g1_and_passes_check(tmp_path: Path) -> None:
    """Fresh install.sh produces halted + empty ready state with no fake G1 Goal and passes proto.py check immediately."""
    syn = subprocess.run(["sh", "-n", str(INSTALL_SH)], capture_output=True, text=True)
    assert syn.returncode == 0, syn.stderr

    host = _init_host(tmp_path, "fresh-host")
    res = _install(host)
    assert res.returncode == 0, res.stderr + res.stdout

    lock = json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock["schema_version"] == 2
    assert lock["status"] == "halted"
    assert lock["fencing_token"] == 0
    assert lock["task_id"] == ""

    tasks_text = (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert 'goal_id: ""' in tasks_text
    assert "tasks: []" in tasks_text
    assert "T000" not in tasks_text
    assert "T001" not in tasks_text

    goal_text = (host / ".agents/current/GOAL.md").read_text(encoding="utf-8")
    assert "G1-C1" not in goal_text
    assert "# Goal G1" not in goal_text
    assert not (host / ".agents/current/ACCEPTANCE.json").exists()

    _git(host, "add", ".")
    _git(host, "commit", "-m", "chore: install Forge")

    chk = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "check"],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert chk.returncode == 0, chk.stdout + chk.stderr

    hyg = subprocess.run(
        [sys.executable, ".agents/scripts/hygiene_check.py"],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert hyg.returncode == 0, hyg.stdout + hyg.stderr


# contract: F5-C3
def test_upgrade_preserves_active_goal_history_config_and_lock(tmp_path: Path) -> None:
    """Upgrading an existing host preserves active Goal, archive, config.json, PLAYBOOK.md, and lock.json untouched."""
    host = _init_host(tmp_path, "upgrade-host")
    (host / ".agents/current").mkdir(parents=True)
    (host / ".agents/archive/G6").mkdir(parents=True)

    preserved = {
        ".agents/config.json": json.dumps(
            {"schema_version": 1, "project_name": "KeepMe", "integration_branch": "dev/custom"},
            indent=2,
        )
        + "\n",
        ".agents/PLAYBOOK.md": "# Custom Host Playbook\n- Keep rule 42\n",
        ".agents/lock.json": json.dumps(
            {
                "schema_version": 2,
                "status": "unlocked",
                "owner": "",
                "task_id": "",
                "fencing_token": 17,
                "heartbeat_at": "",
                "expire_at": "",
            },
            indent=2,
        )
        + "\n",
        ".agents/current/GOAL.md": "# Goal G7\n- **G7-C1**: Preserve active goal\n",
        ".agents/current/TASKS.yaml": "goal_id: G7\ntasks:\n  - id: T701\n    status: TODO\n    depends_on: []\n",
        ".agents/current/HANDOFF.md": "# Active Handoff\nKeep me.\n",
        ".agents/current/PROGRESS.jsonl": '{"ts":"2026-12-11T00:00:00Z","task_id":"T700","action":"init"}\n',
        ".agents/archive/G6/GOAL.md": "# Archived Goal G6\n",
    }
    for rel, content in preserved.items():
        (host / rel).write_text(content, encoding="utf-8")

    res = _install(host)
    assert res.returncode == 0, res.stderr + res.stdout

    for rel, expected in preserved.items():
        assert (host / rel).read_text(encoding="utf-8") == expected, f"Upgrade overwrote {rel}"
    assert (host / ".agents/scripts/forge_lib/research_evidence.py").is_file()


# contract: F5-C3
def test_single_source_default_config_matches_config_policy(tmp_path: Path) -> None:
    """Fresh install.sh generates .agents/config.json directly from config_policy.DEFAULT_CONFIG without drift."""
    host = _init_host(tmp_path, "cfg-authority-host")
    res = _install(host)
    assert res.returncode == 0, res.stderr + res.stdout

    installed_cfg = json.loads((host / ".agents/config.json").read_text(encoding="utf-8"))
    expected_cfg = config_policy.build_default_config(project_name="cfg-authority-host")
    assert installed_cfg == expected_cfg


# contract: F5-C3
def test_converged_agents_claude_templates_and_adoption_guide_no_v022_drift() -> None:
    """AGENTS.md/CLAUDE.md are unified thin pointers, TEMPLATES.md is shrunk, and ADOPTION-GUIDE.md has zero v0.2.2 drift."""
    agents_tpl = (REPO_ROOT / "templates/AGENTS.md").read_text(encoding="utf-8")
    claude_tpl = (REPO_ROOT / "templates/CLAUDE.md").read_text(encoding="utf-8")
    assert agents_tpl == claude_tpl, "templates/AGENTS.md and templates/CLAUDE.md should converge identically"
    assert ".agents/skills/autodev-protocol/SKILL.md" in agents_tpl
    assert ".agents/PROTOCOL.md" in agents_tpl
    assert len(agents_tpl.splitlines()) <= 15

    templates_md = (REPO_ROOT / "runtime/TEMPLATES.md").read_text(encoding="utf-8")
    assert len(templates_md.splitlines()) <= 35, "runtime/TEMPLATES.md should stay thin and shrunk"
    assert ".agents/skills/autodev-protocol/SKILL.md" in templates_md
    assert ".agents/PROTOCOL.md" in templates_md

    guide = (REPO_ROOT / "docs/ADOPTION-GUIDE.md").read_text(encoding="utf-8")
    assert "v0.2.2" not in guide, "Stale v0.2.2 reference found in docs/ADOPTION-GUIDE.md"
    assert "halted" in guide
    assert "init-goal" in guide


# contract: F5-C3
def test_defect1_init_goal_acceptance_mode_none_omits_t999_and_passes_check(tmp_path: Path) -> None:
    """v0.4.0 Defect 1 fix: init-goal --acceptance-mode none omits T999 so proto.py check passes from init through completion."""
    host = _init_host(tmp_path, "defect1-host")
    assert _install(host).returncode == 0

    spec_path = tmp_path / "g50_spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "goal_id": "G50",
                "title": "Lightweight maintenance goal",
                "summary": "Fix health endpoint without release gate.",
                "clauses": [{"id": "G50-C1", "text": "Health endpoint returns ok"}],
                "tasks": [
                    {
                        "id": "T010",
                        "milestone": "M1",
                        "title": "Implement health endpoint",
                        "clauses": ["G50-C1"],
                        "write_scope": ["app.py"],
                        "bdd_criteria": ["Health endpoint returns ok"],
                        "verify_cmd": "python3 --version",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    init_res = subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "init-goal",
            "--from-json",
            str(spec_path),
            "--acceptance-mode",
            "none",
        ],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr

    tasks_text = (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert "T010" in tasks_text
    assert "T998" in tasks_text
    assert "T999" not in tasks_text, "init-goal --acceptance-mode none must not insert release-gated T999"
    assert not (host / ".agents/current/ACCEPTANCE.json").exists()

    # proto.py check passes immediately after init-goal --acceptance-mode none
    chk1 = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "check"],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert chk1.returncode == 0, chk1.stdout + chk1.stderr

    # Mark all tasks DONE and lock completed -> proto.py check still passes cleanly without manual TASKS.yaml surgery
    (host / ".agents/current/TASKS.yaml").write_text(
        tasks_text.replace("status: TODO", "status: DONE"),
        encoding="utf-8",
    )
    lock = json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))
    lock["status"] = "completed"
    (host / ".agents/lock.json").write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")

    chk2 = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "check"],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert chk2.returncode == 0, chk2.stdout + chk2.stderr

    # Regression guard: --acceptance-mode task still inserts T001 and T999
    host_task = _init_host(tmp_path, "defect1-task-mode")
    assert _install(host_task).returncode == 0
    init_task = subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "init-goal",
            "--from-json",
            str(spec_path),
            "--acceptance-mode",
            "task",
        ],
        cwd=host_task,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert init_task.returncode == 0, init_task.stdout + init_task.stderr
    tasks_task_mode = (host_task / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert "T001" in tasks_task_mode
    assert "T999" in tasks_task_mode


# contract: F5-C3
def test_defect2_metrics_progress_file_resolves_archived_sibling_tasks_and_explicit_tasks_file(tmp_path: Path) -> None:
    """v0.4.0 Defect 2 fix: metrics --progress-file resolves sibling archived TASKS.yaml by default and honors --tasks-file."""
    host = _init_host(tmp_path, "defect2-host")
    assert _install(host).returncode == 0

    # Current TASKS.yaml is empty (post-archive halted state)
    assert "tasks: []" in (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")

    # Seed archived Goal G50 with sibling PROGRESS.jsonl and TASKS.yaml
    arch = host / ".agents/archive/G50"
    arch.mkdir(parents=True)
    (arch / "PROGRESS.jsonl").write_text(
        json.dumps({"ts": "2026-12-11T00:00:00Z", "task_id": "T010", "action": "implement", "verify_exit": 0}) + "\n"
        + json.dumps({"ts": "2026-12-11T00:05:00Z", "task_id": "T010", "action": "review_pass", "verify_exit": 0}) + "\n",
        encoding="utf-8",
    )
    (arch / "TASKS.yaml").write_text(
        "goal_id: G50\n"
        "tasks:\n"
        "  - id: T000\n"
        "    status: DONE\n"
        "    review_rounds: 1\n"
        "  - id: T010\n"
        "    status: DONE\n"
        "    review_rounds: 1\n"
        "  - id: T998\n"
        "    status: TODO\n"
        "    review_rounds: 0\n",
        encoding="utf-8",
    )

    # 1. Default sibling lookup when --progress-file points to archive
    m1 = subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "metrics",
            "--progress-file",
            ".agents/archive/G50/PROGRESS.jsonl",
            "--json",
        ],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert m1.returncode == 0, m1.stdout + m1.stderr
    r1 = json.loads(m1.stdout)
    assert r1["tasks_total"] == 3
    assert r1["tasks_done"] == 2
    assert r1["review_pass_count"] == 1

    # 2. Explicit --tasks-file overrides sibling lookup
    alt_tasks = host / ".agents/archive/G50/ALT_TASKS.yaml"
    alt_tasks.write_text(
        "goal_id: G50\n"
        "tasks:\n"
        "  - id: T000\n"
        "    status: DONE\n"
        "    review_rounds: 1\n",
        encoding="utf-8",
    )
    m2 = subprocess.run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "metrics",
            "--progress-file",
            ".agents/archive/G50/PROGRESS.jsonl",
            "--tasks-file",
            ".agents/archive/G50/ALT_TASKS.yaml",
            "--json",
        ],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert m2.returncode == 0, m2.stdout + m2.stderr
    r2 = json.loads(m2.stdout)
    assert r2["tasks_total"] == 1
    assert r2["tasks_done"] == 1
