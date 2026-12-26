# contract: V514-C2
"""Contract tests for Goal V514-C2: read-only status exit codes, PATH isolation, and zero archived-goal skip noise."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_PROTO = REPO_ROOT / "runtime" / "scripts" / "proto.py"


def _init_minimal_forge_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "host_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True, capture_output=True)
    agents = repo / ".agents"
    agents.mkdir()
    (agents / "config.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "project_name": "BranchTest",
                "default_branch": "main",
                "integration_branch": "dev/auto-dev",
                "protocol": {
                    "protected_docs": [".agents/goals/*/GOAL.md", ".agents/goals/*/ACCEPTANCE.json", ".agents/config.json"],
                    "state_files_prefix": ".agents/goals/",
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (agents / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "fencing_token": 1,
                "status": "unlocked",
                "owner": "",
                "task_id": "",
                "active_goals": {},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Host\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "branch", "dev/auto-dev"], cwd=repo, check=True, capture_output=True)
    return repo


@pytest.mark.integration
@pytest.mark.contract
def test_readonly_status_returns_zero_on_main_and_detached_head_while_writes_remain_gated(tmp_path: Path) -> None:
    # contract: V514-C2
    repo = _init_minimal_forge_repo(tmp_path)

    # 1. On default branch 'main' (!= dev/auto-dev): status --brief, --html --out, --json all exit 0
    r_brief = subprocess.run(
        [sys.executable, str(RUNTIME_PROTO), "--repo-root", str(repo), "status", "--brief"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_brief.returncode == 0, r_brief.stdout + "\n" + r_brief.stderr
    assert "[NOTICE]" in r_brief.stdout
    assert "main" in r_brief.stdout
    assert "dev/auto-dev" in r_brief.stdout

    html_out = tmp_path / "status-main.html"
    r_html = subprocess.run(
        [sys.executable, str(RUNTIME_PROTO), "--repo-root", str(repo), "status", "--html", "--out", str(html_out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_html.returncode == 0, r_html.stdout + "\n" + r_html.stderr
    assert html_out.is_file()
    html_text = html_out.read_text(encoding="utf-8")
    assert "Read-only branch notice" in html_text
    assert "http://" not in html_text and "https://" not in html_text

    r_json = subprocess.run(
        [sys.executable, str(RUNTIME_PROTO), "--repo-root", str(repo), "status", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_json.returncode == 0, r_json.stdout + "\n" + r_json.stderr
    payload = json.loads(r_json.stdout)
    assert payload["branch"]["current"] == "main"
    assert payload["branch"]["expected"] == "dev/auto-dev"
    assert payload["branch"]["ok"] is False

    # 2. On detached HEAD: status --brief and --html also exit 0 with notice
    head_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(["git", "checkout", "--detach", head_sha], cwd=repo, capture_output=True, check=True)
    r_det = subprocess.run(
        [sys.executable, str(RUNTIME_PROTO), "--repo-root", str(repo), "status", "--brief"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_det.returncode == 0, r_det.stdout + "\n" + r_det.stderr
    assert "[NOTICE]" in r_det.stdout

    # 3. Write/claim operations remain strictly gated on non-integration branch
    subprocess.run(["git", "checkout", "main"], cwd=repo, capture_output=True, check=True)
    r_claim = subprocess.run(
        [sys.executable, str(RUNTIME_PROTO), "--repo-root", str(repo), "driver-begin", "--owner", "w1", "--no-sync", "--no-push", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_claim.returncode != 0


@pytest.mark.integration
@pytest.mark.contract
def test_startup_runtime_resolution_is_immune_to_ambient_codex_in_path(tmp_path: Path) -> None:
    # contract: V514-C2
    # Inject a fake 'codex' binary into ambient PATH and ensure test_startup_and_runtime_resolution.py still passes!
    fake_bin = tmp_path / "ambient_codex_bin"
    fake_bin.mkdir()
    fake_codex = fake_bin / "codex"
    fake_codex.write_text("#!/bin/sh\necho fake-codex\n", encoding="utf-8")
    fake_codex.chmod(fake_codex.stat().st_mode | stat.S_IXUSR)

    env = dict(os.environ)
    env["PATH"] = f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"
    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/unit/test_startup_and_runtime_resolution.py",
            "-k",
            "test_forge_loop_auto_detects_path_harness_and_guides_host_driver_when_missing",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + "\n" + res.stderr


@pytest.mark.fast
@pytest.mark.contract
def test_archived_u5_and_u6_baseline_suites_have_zero_pytest_skip_calls() -> None:
    # contract: V514-C2
    for rel in ("tests/unit/test_u5_contract_baseline.py", "tests/unit/test_u6_contract_baseline.py"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "pytest.skip(" not in text, f"Permanent skip noise still present in {rel}"
