#!/usr/bin/env python3
"""Unit tests for Agateon Forge v0.5.15 V515-C2 (Monorepo globs & invariant_cmds) and V515-C3 (prompt signals)."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

import proto  # noqa: E402
from forge_lib import auto_exec, config_policy, driver_ops, fsm_ops, verify_signals  # noqa: E402


def _init_repo(tmp_path: Path, tasks_yaml: str, *, invariant_cmds: list[str] | None = None, timeout_sec: int = 300) -> Path:
    subprocess.run(["git", "init", "-b", "dev/auto-dev"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True, capture_output=True)

    agents_dir = tmp_path / ".agents"
    goal_dir = agents_dir / "goals" / "V515M"
    (goal_dir / "evidence").mkdir(parents=True, exist_ok=True)

    cfg = config_policy.build_default_config("TestMono")
    if invariant_cmds is not None:
        cfg["protocol"]["invariant_cmds"] = invariant_cmds
    cfg["protocol"]["invariant_timeout_seconds"] = timeout_sec
    (agents_dir / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (agents_dir / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active_goals": {
                    "V515M": {
                        "goal_dir": ".agents/goals/V515M",
                        "status": "ACTIVE",
                        "umbrella_ref": None,
                    }
                },
                "fencing_token": 1,
                "leases": {},
                "max_concurrency": 1,
                "plan_revision": 1,
                "resources": {},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (goal_dir / "GOAL.md").write_text("# Goal V515M\n", encoding="utf-8")
    (goal_dir / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (goal_dir / "TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


# contract: V515-C2
def test_v515_c2_monorepo_glob_matching_root_and_subdirs() -> None:
    globs = list(verify_signals.DEFAULT_HIGH_BLAST_RADIUS_GLOBS)
    samples = [
        "vite.config.ts",
        "frontend/vite.config.ts",
        "apps/web/vite.config.mts",
        "package.json",
        "frontend/package.json",
        "pyproject.toml",
        "backend/pyproject.toml",
        "services/api/Dockerfile",
        "services/api/Dockerfile.prod",
        "docker-compose.yml",
        "deploy/docker-compose.prod.yaml",
        ".github/workflows/ci.yml",
        ".github/workflows/nested/release.yml",
        "src/router.ts",
        "src/utils/helper.ts",
        "README.md",
    ]
    hits = verify_signals.filter_blast_radius_paths(samples, globs)
    for expected in [
        "vite.config.ts",
        "frontend/vite.config.ts",
        "apps/web/vite.config.mts",
        "package.json",
        "frontend/package.json",
        "pyproject.toml",
        "backend/pyproject.toml",
        "services/api/Dockerfile",
        "services/api/Dockerfile.prod",
        "docker-compose.yml",
        "deploy/docker-compose.prod.yaml",
        ".github/workflows/ci.yml",
        ".github/workflows/nested/release.yml",
        "src/router.ts",
    ]:
        assert expected in hits, f"Expected blast-radius hit for {expected}"
    assert "src/utils/helper.ts" not in hits
    assert "README.md" not in hits


# contract: V515-C2
def test_v515_c2_invariant_cmds_trigger_output_isolation_and_bypass_closure(tmp_path: Path) -> None:
    tasks_yaml = """goal_id: V515M
tasks:
  - id: T101
    milestone: M1
    title: Normal task
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: "echo MAIN_OK"
  - id: T998
    milestone: M1
    title: Convergence audit
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: "echo MAIN_OK"
"""
    repo = _init_repo(
        tmp_path,
        tasks_yaml,
        invariant_cmds=["python3 -c 'print(\"INV_PASS\")'"],
    )

    # 1) Ordinary file change -> blast_radius_hits empty -> invariant_cmds skipped
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    rc1 = fsm_ops.cmd_run_verify(repo, task_id="T101", owner="impl-1", fencing_token=1)
    assert rc1 == 0
    rec1 = json.loads((repo / ".agents" / "goals" / "V515M" / "evidence" / "verify-T101.json").read_text(encoding="utf-8"))
    assert rec1["blast_radius_hits"] == []
    assert rec1["invariant_results"] == []
    assert len(rec1["invariant_config_sha256"]) == 64

    # 2) Touch Monorepo blast-radius file -> invariant_cmds auto-runs, output_sha256 stays strictly scoped to main verify_cmd
    (repo / "frontend").mkdir(exist_ok=True)
    (repo / "frontend" / "package.json").write_text('{"name":"web"}\n', encoding="utf-8")
    rc2 = fsm_ops.cmd_run_verify(repo, task_id="T101", owner="impl-1", fencing_token=1)
    assert rc2 == 0
    rec2 = json.loads((repo / ".agents" / "goals" / "V515M" / "evidence" / "verify-T101.json").read_text(encoding="utf-8"))
    assert rec2["blast_radius_hits"] == ["frontend/package.json"]
    assert len(rec2["invariant_results"]) == 1
    assert rec2["invariant_results"][0]["exit_code"] == 0
    expected_main_sha = hashlib.sha256("MAIN_OK\n\n---STDERR---\n".encode("utf-8")).hexdigest()
    assert rec2["output_sha256"] == expected_main_sha
    assert "INV_PASS" not in rec2["stdout_tail"]

    # 3) T998 always runs invariant_cmds even with clean tree
    (repo / "frontend" / "package.json").unlink()
    rc3 = fsm_ops.cmd_run_verify(repo, task_id="T998", owner="audit-1", fencing_token=1)
    assert rc3 == 0
    rec3 = json.loads((repo / ".agents" / "goals" / "V515M" / "evidence" / "verify-T998.json").read_text(encoding="utf-8"))
    assert len(rec3["invariant_results"]) == 1
    assert rec3["invariant_results"][0]["exit_code"] == 0

    # 4) Host changes invariant_cmds -> old receipt rejected by auto_exec.validate_verify_receipt
    cfg_path = repo / ".agents" / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["protocol"]["invariant_cmds"] = ["python3 -c 'print(\"NEW_INV\")'"]
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    errs = auto_exec.validate_verify_receipt(
        repo,
        "T998",
        {"id": "T998", "verify_cmd": "echo MAIN_OK"},
        goal_id="V515M",
    )
    assert any("invariant_config_sha256" in e for e in errs), f"Expected invariant_config_sha256 error, got {errs}"


# contract: V515-C2
def test_v515_c2_invariant_timeout_and_missing_binary(tmp_path: Path) -> None:
    tasks_yaml = """goal_id: V515M
tasks:
  - id: T998
    milestone: M1
    title: Timeout check
    status: TODO
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: "echo OK"
"""
    repo = _init_repo(
        tmp_path,
        tasks_yaml,
        invariant_cmds=["python3 -c 'import time; time.sleep(3)'", "nonexistent_forge_bin_xyz_999"],
        timeout_sec=1,
    )
    rc = fsm_ops.cmd_run_verify(repo, task_id="T998", owner="audit-1", fencing_token=1)
    assert rc == 1
    rec = json.loads((repo / ".agents" / "goals" / "V515M" / "evidence" / "verify-T998.json").read_text(encoding="utf-8"))
    assert rec["exit_code"] == 1
    assert rec["invariant_results"][0]["exit_code"] == 124
    assert rec["invariant_results"][0]["error"] == "timeout"
    assert rec["invariant_results"][1]["exit_code"] == 127


# contract: V515-C3
def test_v515_c3_review_blast_radius_and_t998_goal_diff_anchor_and_redlines(tmp_path: Path) -> None:
    # Architectural redlines: SKILL.md <= 12,089 bytes & zero new mandatory deliver-result fields
    skill_bytes = (REPO_ROOT / "runtime" / "skills" / "autodev-protocol" / "SKILL.md").stat().st_size
    assert skill_bytes <= 12089, f"SKILL.md grew beyond 12,089 bytes: {skill_bytes}"

    tasks_yaml = """goal_id: V515M
tasks:
  - id: T101
    milestone: M1
    title: Touch vite config
    status: IN_REVIEW
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: "echo OK"
  - id: T998
    milestone: M1
    title: Convergence audit
    status: TODO
    depends_on: [T101]
    fail_count: 0
    review_rounds: 0
    verify_cmd: "echo OK"
"""
    repo = _init_repo(tmp_path, tasks_yaml)

    # Commit a blast-radius file change and record it in PROGRESS.jsonl
    (repo / "frontend").mkdir(exist_ok=True)
    (repo / "frontend" / "vite.config.ts").write_text("export default {};\n", encoding="utf-8")
    subprocess.run(["git", "add", "frontend/vite.config.ts"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "feat: add frontend vite config"], cwd=repo, check=True, capture_output=True)
    impl_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    prog_path = repo / ".agents" / "goals" / "V515M" / "PROGRESS.jsonl"
    prog_path.write_text(
        json.dumps({"task_id": "T101", "action": "implement", "commit": impl_sha}) + "\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", ".agents/goals/V515M/PROGRESS.jsonl"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "record progress"], cwd=repo, check=True, capture_output=True)

    # 1) REVIEW dispatch in host_driver mode writes Blast-radius files touched into worker_prompt_file
    buf_rev = io.StringIO()
    with redirect_stdout(buf_rev):
        rc_rev = driver_ops.cmd_driver_begin(repo, owner="rev-1", host_driver=True, no_sync=True, no_push=True, as_json=True)
    assert rc_rev == 0
    pay_rev = json.loads(buf_rev.getvalue())
    assert pay_rev["blast_radius_files"] == ["frontend/vite.config.ts"]
    rev_prompt_file = (repo / pay_rev["worker_prompt_file"]).read_text(encoding="utf-8")
    assert "- Blast-radius files touched: frontend/vite.config.ts" in rev_prompt_file

    # 2) Advance T101 -> DONE and unlock to dispatch T998
    coord_path = repo / ".agents" / "coordination.json"
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    coord["leases"] = {}
    coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    tasks_path = repo / ".agents" / "goals" / "V515M" / "TASKS.yaml"
    tasks_path.write_text(tasks_path.read_text(encoding="utf-8").replace("status: IN_REVIEW", "status: DONE", 1), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "complete T101"], cwd=repo, check=True, capture_output=True)

    buf_998 = io.StringIO()
    with redirect_stdout(buf_998):
        rc_998 = driver_ops.cmd_driver_begin(repo, owner="audit-1", host_driver=True, no_sync=True, no_push=True, as_json=True)
    assert rc_998 == 0
    pay_998 = json.loads(buf_998.getvalue())
    anchor = pay_998["goal_diff_anchor"]
    assert anchor["changed_files_count"] >= 1
    assert "frontend/vite.config.ts" in anchor["blast_radius_files"]
    p998_text = (repo / pay_998["worker_prompt_file"]).read_text(encoding="utf-8")
    assert f"- Whole-goal diff: git diff --stat {anchor['base_sha'][:12]}..HEAD" in p998_text
    assert "- Blast-radius files touched: frontend/vite.config.ts" in p998_text


# contract: V515-C4
def test_v515_c4_adoption_guide_documents_signal_and_invariant_config() -> None:
    doc_text = (REPO_ROOT / "docs" / "ADOPTION-GUIDE.md").read_text(encoding="utf-8")
    for key in (
        "invariant_cmds",
        "high_blast_radius_globs",
        "invariant_timeout_seconds",
        "fail_on_warning_patterns",
    ):
        assert key in doc_text, f"Missing {key} documentation in docs/ADOPTION-GUIDE.md"
