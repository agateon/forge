"""Real cross-platform & native Windows E2E onboarding + full Goal lifecycle test (W525-C4, W526-C3).

Runs on both Linux ``unit-tests`` and native ``windows-latest`` ``windows-smoke`` CI
without requiring Bash, WSL, or any third-party runtime dependencies.
Note: the worker step inside this CI E2E test is a deterministic simulated worker
(not a live external LLM harness).
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import subprocess
import sys
from typing import Any

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"


def _utf8_env(*, extra: dict[str, str] | None = None, include_src: bool = False) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    if include_src:
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{SRC_DIR}{os.pathsep}{existing_pp}" if existing_pp else str(SRC_DIR)
    if extra:
        env.update(extra)
    return env


def _run(
    cmd: list[str],
    *,
    cwd: pathlib.Path,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        env=env or _utf8_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"Command failed (rc={proc.returncode}): {cmd}\n"
            f"cwd={cwd}\n"
            f"--- stdout ---\n{proc.stdout}\n"
            f"--- stderr ---\n{proc.stderr}\n"
        )
    return proc


def _git(repo: pathlib.Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return _run(["git", *args], cwd=repo, check=check)


def _proto(repo: pathlib.Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return _run(
        [sys.executable, str(repo / ".agents" / "scripts" / "proto.py"), *args],
        cwd=repo,
        check=check,
    )


def _proto_json(repo: pathlib.Path, *args: str) -> dict[str, Any]:
    proc = _proto(repo, *args)
    raw = proc.stdout.strip()
    assert raw, f"Expected JSON output from proto.py {args}, got empty stdout (stderr={proc.stderr!r})"
    return json.loads(raw)


def _write_result(wt: pathlib.Path, rel_path: str, payload: dict[str, Any]) -> pathlib.Path:
    res_path = wt / rel_path
    res_path.parent.mkdir(parents=True, exist_ok=True)
    res_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return res_path


def _driver_step(
    wt: pathlib.Path,
    *,
    owner: str,
    harness: str = "generic",
    result_file: str = ".tmp/worker-result.json",
) -> dict[str, Any]:
    begin = _proto_json(
        wt,
        "driver-begin",
        "--owner",
        owner,
        "--harness",
        harness,
        "--result-file",
        result_file,
        "--allow-any-branch",
        "--json",
    )
    assert begin.get("ok") is True, f"driver-begin failed: {json.dumps(begin, indent=2)}"
    return begin


def _driver_settle(
    wt: pathlib.Path,
    *,
    owner: str,
    expected_epoch: int,
    base_sha: str,
    result_file: str = ".tmp/worker-result.json",
) -> dict[str, Any]:
    settle = _proto_json(
        wt,
        "driver-settle",
        "--result-file",
        result_file,
        "--owner",
        owner,
        "--expected-epoch",
        str(expected_epoch),
        "--base-sha",
        base_sha,
        "--json",
    )
    assert settle.get("ok") is True, f"driver-settle failed: {json.dumps(settle, indent=2)}"
    return settle


@pytest.mark.windows_smoke
def test_w525_c4_windows_real_onboarding_and_full_goal_lifecycle(tmp_path: pathlib.Path) -> None:
    # contract: W525-C4
    # 1. Fresh bare origin + fresh user repository on main.
    origin = tmp_path / "origin.git"
    repo = tmp_path / "user-repo"
    wt = tmp_path / "wt-G1"

    _run(["git", "init", "--bare", "-b", "main", str(origin)], cwd=tmp_path)
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Forge Win E2E")
    _git(repo, "config", "user.email", "forge-e2e@example.invalid")
    _git(repo, "remote", "add", "origin", str(origin))

    (repo / "README.md").write_text("# Calc Demo\n\nMinimal cross-platform demo repo.\n", encoding="utf-8")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (repo / "tests").mkdir(parents=True, exist_ok=True)
    (repo / "tests" / "test_calc.py").write_text(
        "import unittest\n"
        "from src.calc import add\n\n"
        "class TestCalc(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(add(2, 3), 5)\n\n"
        "if __name__ == '__main__':\n"
        "    unittest.main()\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: initial calc project")
    _git(repo, "push", "-u", "origin", "main")

    # 2. Run the real pure-Python cross-platform onboarding command (zero Bash/WSL).
    install_env = _utf8_env(include_src=True)
    inst_proc = _run(
        [sys.executable, "-m", "agateon_forge", "install", "--mode", "vendored", "--repo-root", str(repo), "--json"],
        cwd=repo,
        env=install_env,
    )
    inst_receipt = json.loads(inst_proc.stdout)
    assert inst_receipt["ok"] is True
    assert inst_receipt["mode"] == "full"
    expected_assets = len(json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))["runtime_assets"])
    assert inst_receipt["installed_assets_count"] == expected_assets
    assert inst_receipt["runtime_assets_count"] == expected_assets
    assert inst_receipt["config_initialized"] is True
    assert inst_receipt["playbook_initialized"] is True
    assert inst_receipt["coordination_initialized"] is True

    for rel in (
        "AGENTS.md",
        "CLAUDE.md",
        ".agents/PLAYBOOK.md",
        ".agents/skills/autodev-protocol/SKILL.md",
        ".agents/scripts/proto.py",
        ".agents/scripts/forge-loop.py",
        ".agents/config.json",
        ".agents/coordination.json",
        ".agents/controller-version.json",
        ".agents/forge-install.json",
    ):
        assert (repo / rel).is_file(), f"Missing onboarded file: {rel}"

    # Verify `forge init runtime` stays runtime-only and does not clobber host config/coord.
    cfg_before = (repo / ".agents" / "config.json").read_bytes()
    coord_before = (repo / ".agents" / "coordination.json").read_bytes()
    reinst_proc = _run(
        [sys.executable, "-m", "agateon_forge", "init", "runtime", "--repo-root", str(repo), "--json"],
        cwd=repo,
        env=install_env,
    )
    reinst_receipt = json.loads(reinst_proc.stdout)
    assert reinst_receipt["ok"] is True
    assert reinst_receipt["mode"] == "runtime_only"
    assert reinst_receipt["missing_host_entrypoints"] == []
    assert reinst_receipt["config_initialized"] is False
    assert reinst_receipt["coordination_initialized"] is False
    assert (repo / ".agents" / "config.json").read_bytes() == cfg_before
    assert (repo / ".agents" / "coordination.json").read_bytes() == coord_before

    # Enable push to remote + configure minimal clean repo settings before committing onboarding.
    cfg = json.loads((repo / ".agents" / "config.json").read_text(encoding="utf-8"))
    cfg["default_branch"] = "main"
    cfg["integration_branch"] = "dev/auto-dev"
    cfg["project_name"] = "calc-demo"
    (repo / ".agents" / "config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".tmp/\n__pycache__/\n*.pyc\n", encoding="utf-8")

    _git(repo, "add", ".agents", ".gitignore", "AGENTS.md", "CLAUDE.md")
    _git(repo, "commit", "-m", "chore: onboard Forge runtime via agateon_forge install")
    _git(repo, "push", "origin", "main")
    _git(repo, "branch", "dev/auto-dev", "main")
    _git(repo, "push", "-u", "origin", "dev/auto-dev")

    # 3. Probe capabilities and assert protocol ready + Windows never emits forge-loop.sh.
    probe = _proto_json(repo, "probe-capabilities", "--no-remote", "--json")
    assert probe.get("forge_protocol_ready") is True, f"probe not ready: {json.dumps(probe, indent=2)}"
    fl_cap = probe["capabilities"]["forge_loop"]
    assert fl_cap["py_available"] is True
    if sys.platform == "win32":
        assert fl_cap["path"] == ".agents/scripts/forge-loop.py"
        assert "forge-loop.sh" not in probe["runtime_resolution"].get("driver_command", "")

    # 4. Create Goal branch/worktree via proto.py start-goal-branch.
    sgb = _proto_json(
        repo,
        "start-goal-branch",
        "--goal",
        "G1",
        "--base-branch",
        "main",
        "--worktree",
        str(wt),
        "--json",
    )
    assert sgb.get("ok") is True, f"start-goal-branch failed: {json.dumps(sgb, indent=2)}"
    assert wt.is_dir()
    _git(wt, "config", "user.name", "Forge Win E2E")
    _git(wt, "config", "user.email", "forge-e2e@example.invalid")

    # 5. Initialize a real small engineering Goal (G1) using python -m unittest.
    py_exe = f'"{sys.executable}"' if " " in sys.executable else sys.executable
    verify_cmd = f"{py_exe} -m unittest discover -s tests"
    spec_path = wt / ".tmp" / "g1-spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec = {
        "goal_id": "G1",
        "title": "Add multiply helper to calc",
        "summary": "Add multiply(a, b) in src/calc.py with unit test.",
        "acceptance_mode": "task",
        "delivery_intent": {
            "kind": "source_delivery",
            "target_version": "unreleased",
            "authorization_state": "source-delivery-only",
        },
        "clauses": [
            {
                "id": "G1-C1",
                "text": "multiply(a, b) returns the product of two integers",
                "verification": "unittest tests/test_calc.py",
                "environment": "TARGET",
            }
        ],
        "tasks": [
            {
                "id": "T101",
                "title": "Implement multiply(a, b) and unit test",
                "kind": "code",
                "write_scope": ["src/calc.py", "tests/test_calc.py"],
                "verify_cmd": verify_cmd,
                "clauses": ["G1-C1"],
            }
        ],
    }
    spec_path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")

    _proto(
        wt,
        "init-goal",
        "--from-json",
        str(spec_path),
        "--unlock",
        "--force-skip-kickoff-review",
    )
    _git(wt, "add", ".agents")
    _git(wt, "commit", "-m", "chore(G1): initialize Goal G1")
    _git(wt, "push", "-u", "origin", "dev/goal/G1")

    # 6. Execute complete real lifecycle via driver-begin + driver-settle with distinct owners.
    final_settle: dict[str, Any] = {}
    max_iters = 16
    for _ in range(max_iters):
        nxt = _proto_json(wt, "next", "--allow-any-branch", "--json")
        if nxt.get("project_action") == "STOP_GOAL_COMPLETED" or nxt.get("decision") == "STOP":
            break

        mode = str(nxt.get("mode") or "")
        task_id = str(nxt.get("task_id") or "")
        if mode == "REVIEW":
            owner = f"reviewer-g1-{task_id.lower()}"
        elif task_id == "T998":
            owner = "auditor-g1"
        elif task_id == "T999":
            owner = "verifier-g1"
        else:
            owner = "impl-g1"

        begin = _driver_step(wt, owner=owner)
        b_task = str(begin.get("task_id") or "")
        b_mode = str(begin.get("mode") or "")
        b_epoch = int(begin["epoch"])
        b_base_sha = str(begin["base_sha"])
        gdir = wt / ".agents" / "goals" / "G1"

        if b_task == "T000":
            result = {
                "schema_version": 1,
                "delivery_type": "implement",
                "verdict": "DONE",
                "task_id": b_task,
                "owner": owner,
                "epoch": b_epoch,
                "base_sha": b_base_sha,
                "summary": "Baseline verified on fresh calc demo repo.",
            }
        elif b_task == "T001" and b_mode != "REVIEW":
            assert (gdir / "GOAL.md").is_file()
            acceptance_doc = {
                "schema_version": 1,
                "goal_id": "G1",
                "obligations": {
                    "G1-C1": {
                        "criterion": "multiply(a, b) returns the product of two integers",
                        "applicability": "REQUIRED",
                        "environment": "TARGET",
                        "independent": True,
                    }
                },
            }
            (gdir / "ACCEPTANCE.json").write_text(
                json.dumps(acceptance_doc, indent=2) + "\n",
                encoding="utf-8",
            )
            result = {
                "schema_version": 1,
                "delivery_type": "implement",
                "verdict": "DONE",
                "task_id": b_task,
                "owner": owner,
                "epoch": b_epoch,
                "base_sha": b_base_sha,
                "summary": "Authored G1 ACCEPTANCE.json binding G1-C1.",
            }
        elif b_mode == "REVIEW":
            result = {
                "schema_version": 1,
                "delivery_type": "review",
                "verdict": "APPROVE",
                "required_obligations_passed": True,
                "task_id": b_task,
                "owner": owner,
                "epoch": b_epoch,
                "base_sha": b_base_sha,
                "summary": f"Independent review approved {b_task}.",
                "findings": [],
            }
        elif b_task == "T101" and b_mode != "REVIEW":
            (wt / "src" / "calc.py").write_text(
                "def add(a: int, b: int) -> int:\n"
                "    return a + b\n\n"
                "def multiply(a: int, b: int) -> int:\n"
                "    return a * b\n",
                encoding="utf-8",
            )
            (wt / "tests" / "test_calc.py").write_text(
                "import unittest\n"
                "from src.calc import add, multiply\n\n"
                "class TestCalc(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertEqual(add(2, 3), 5)\n\n"
                "    def test_multiply(self):\n"
                "        # contract: G1-C1\n"
                "        self.assertEqual(multiply(3, 4), 12)\n\n"
                "if __name__ == '__main__':\n"
                "    unittest.main()\n",
                encoding="utf-8",
            )
            result = {
                "schema_version": 1,
                "delivery_type": "implement",
                "verdict": "DONE",
                "task_id": b_task,
                "owner": owner,
                "epoch": b_epoch,
                "base_sha": b_base_sha,
                "summary": "Implemented multiply(a, b) and G1-C1 unit test.",
            }
        elif b_task == "T998":
            result = {
                "schema_version": 1,
                "delivery_type": "implement",
                "verdict": "DONE",
                "task_id": b_task,
                "owner": owner,
                "epoch": b_epoch,
                "base_sha": b_base_sha,
                "summary": "Convergence audit passed: G1-C1 implemented, tested, and reviewed.",
            }
        elif b_task == "T999":
            # Run real target verification and write RELEASE.json with verdict="PASS".
            test_proc = _run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], cwd=wt)
            ev_dir = gdir / "evidence"
            ev_dir.mkdir(parents=True, exist_ok=True)
            ev_file = ev_dir / "g1-c1-unittest.txt"
            ev_bytes = (test_proc.stdout + test_proc.stderr).encode("utf-8")
            ev_file.write_bytes(ev_bytes)
            ev_sha = hashlib.sha256(ev_bytes).hexdigest()

            rel_doc = {
                "schema_version": 1,
                "goal_id": "G1",
                "candidate": b_base_sha,
                "verdict": "PASS",
                "results": {
                    "G1-C1": {
                        "execution": "OBSERVED",
                        "verdict": "PASS",
                        "environment": "TARGET",
                        "entrypoint": f"{sys.executable} -m unittest discover -s tests -v",
                        "observation": "multiply(3, 4) == 12 passed in unittest",
                        "producer": "impl-g1",
                        "verifier": owner,
                        "artifact": ".agents/goals/G1/evidence/g1-c1-unittest.txt",
                        "sha256": ev_sha,
                    }
                },
            }
            (gdir / "RELEASE.json").write_text(json.dumps(rel_doc, indent=2) + "\n", encoding="utf-8")
            result = {
                "schema_version": 1,
                "delivery_type": "accept",
                "verdict": "PASS",
                "task_id": b_task,
                "owner": owner,
                "epoch": b_epoch,
                "base_sha": b_base_sha,
                "summary": "Real unittest verification passed; RELEASE.json verdict=PASS recorded.",
                "evidence_refs": [".agents/goals/G1/evidence/g1-c1-unittest.txt"],
            }
        else:
            raise AssertionError(f"Unexpected dispatched step: task={b_task} mode={b_mode} begin={begin}")

        _write_result(wt, ".tmp/worker-result.json", result)
        final_settle = _driver_settle(
            wt,
            owner=owner,
            expected_epoch=b_epoch,
            base_sha=b_base_sha,
        )
        next_dec = final_settle.get("next_decision") or {}
        if next_dec.get("project_action") == "STOP_GOAL_COMPLETED":
            break
    else:
        raise AssertionError(f"Goal G1 lifecycle did not reach STOP_GOAL_COMPLETED within {max_iters} iterations")

    assert (final_settle.get("next_decision") or {}).get("project_action") == "STOP_GOAL_COMPLETED"

    # 7. Final authoritative gate, history, delivery projection, and neutral-tree checks.
    _proto(wt, "check", "--require-release")
    _proto(wt, "verify-history", "--base-ref", "origin/main", "--head-ref", "HEAD")

    proj = _proto_json(
        wt,
        "build-delivery-projection",
        "--goal",
        "G1",
        "--base-ref",
        "origin/main",
        "--source-ref",
        "HEAD",
        "--source-branch",
        "dev/goal/G1",
        "--projection-branch",
        "forge/deliver/G1",
        "--json",
    )
    assert proj.get("ok") is True, f"build-delivery-projection failed: {json.dumps(proj, indent=2)}"

    _proto(
        wt,
        "verify-delivery-projection",
        "--projection-ref",
        "forge/deliver/G1",
        "--expected-base-ref",
        "origin/main",
    )
    _proto(wt, "check-neutral", "--ref", "forge/deliver/G1")

    # 8. Complete real merge-commit landing onto main -> verify-landed-delivery -> cleanup-goal-branch.
    _git(repo, "checkout", "main")
    _git(repo, "merge", "--no-ff", "--no-edit", "forge/deliver/G1")
    _git(repo, "push", "origin", "main")

    landed = _proto_json(
        repo,
        "verify-landed-delivery",
        "--goal",
        "G1",
        "--base-ref",
        "main",
        "--projection-ref",
        "forge/deliver/G1",
        "--json",
    )
    assert landed.get("ok") is True, f"verify-landed-delivery failed: {json.dumps(landed, indent=2)}"
    assert landed.get("code") == "LANDED_VERIFIED"

    cleanup = _proto_json(
        repo,
        "cleanup-goal-branch",
        "--goal",
        "G1",
        "--base-branch",
        "main",
        "--worktree",
        str(wt),
        "--json",
    )
    assert cleanup.get("ok") is True, f"cleanup-goal-branch failed: {json.dumps(cleanup, indent=2)}"

