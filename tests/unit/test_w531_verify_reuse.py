# contract: W531-C2
"""W531-C2: Conservative stack-neutral verification reuse and product_tree_digest evidence binding tests."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

import proto  # noqa: E402
from forge_lib import auto_exec, fsm_ops, init_goal_ops, verify_signals  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _init_repo_with_counter(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    (repo / ".agents").mkdir(parents=True)
    (repo / ".agents" / "config.json").write_text(
        json.dumps(
            {
                "protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"},
                "project_policy": {"explicit_stop": False, "authorization_revoked": False},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "lock.json").write_text(
        json.dumps({"status": "unlocked", "fencing_token": 1, "owner": "w1", "task_id": "T101"}) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")

    counter_file = tmp_path / "run_count.txt"
    counter_file.write_text("0", encoding="utf-8")
    py = sys.executable
    runner_script = tmp_path / "inc_counter.py"
    runner_script.write_text(
        f"from pathlib import Path\np = Path({str(counter_file)!r})\np.write_text(str(int(p.read_text()) + 1))\n",
        encoding="utf-8",
    )
    verify_cmd = f"{py} {runner_script}"
    spec = {
        "goal_id": "G532",
        "title": "Verify reuse test",
        "summary": "Test same-task content-addressed verification reuse",
        "authority_refs": ["README.md"],
        "clauses": [{"id": "G532-C1", "text": "Reuse on identical tree, rerun on change"}],
        "tasks": [
            {
                "id": "T101",
                "title": "Test task",
                "clauses": ["G532-C1"],
                "write_scope": ["app.txt"],
                "verify_cmd": verify_cmd,
            }
        ],
    }
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    assert init_goal_ops.cmd_init_goal(repo, from_json=spec_path, acceptance_mode="bootstrap", unlock=True) == 0
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init goal")
    return repo, counter_file


def test_same_task_verify_reuse_positive_and_all_negative_invalidations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo, counter_file = _init_repo_with_counter(tmp_path)
    monkeypatch.delenv("FORGE_FORCE_VERIFY", raising=False)
    monkeypatch.delenv("FORGE_VERIFY_ENV_SALT", raising=False)

    # 1. First run executes verify_cmd (count -> 1)
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=2) == 0
    assert int(counter_file.read_text()) == 1
    receipt_path = repo / ".agents" / "current" / "evidence" / "verify-T101.json"
    rec1 = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert rec1.get("env_fingerprint")
    assert not rec1.get("reused_same_task")

    # 2. Positive: identical (product_tree_digest, verify_cmd, env_fingerprint) reuses receipt (count stays 1)
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="driver-settle", fencing_token=3) == 0
    assert int(counter_file.read_text()) == 1
    rec2 = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert rec2.get("reused_same_task") is True
    assert rec2.get("reused_from_task") == "T101"
    tasks = proto.parse_tasks_yaml((repo / ".agents" / "current" / "TASKS.yaml").read_text(encoding="utf-8"))["tasks"]
    t101 = next(t for t in tasks if t["id"] == "T101")
    errs = fsm_ops.validate_verify_receipt(
        repo, "T101", t101, goal_id="G532", expected_fencing_token=3, expected_owner="driver-settle"
    )
    assert errs == []

    # 3. Negative: 1-byte change to a product file MUST cache-miss and rerun (count -> 2)
    (repo / "app.txt").write_text("v2\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=4) == 0
    assert int(counter_file.read_text()) == 2

    # 4. Negative: environment fingerprint change MUST cache-miss and rerun (count -> 3)
    monkeypatch.setenv("FORGE_VERIFY_ENV_SALT", "toolchain-v2")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=5) == 0
    assert int(counter_file.read_text()) == 3

    # 5. Negative: explicit force_verify=True MUST bypass reuse (count -> 4)
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=6, force_verify=True) == 0
    assert int(counter_file.read_text()) == 4

    # 6. Negative: FORGE_FORCE_VERIFY=1 MUST bypass reuse (count -> 5)
    monkeypatch.setenv("FORGE_FORCE_VERIFY", "1")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=7) == 0
    assert int(counter_file.read_text()) == 5
    monkeypatch.delenv("FORGE_FORCE_VERIFY", raising=False)

    # 7. Negative: tampered receipt_sha256 MUST cache-miss and rerun (count -> 6)
    rec_tampered = json.loads(receipt_path.read_text(encoding="utf-8"))
    rec_tampered["receipt_sha256"] = "0" * 64
    receipt_path.write_text(json.dumps(rec_tampered, indent=2) + "\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=8) == 0
    assert int(counter_file.read_text()) == 6

    # 8. Negative: verify_cmd change MUST cache-miss and rerun (count -> 7)
    tasks_path = repo / ".agents" / "current" / "TASKS.yaml"
    tasks_txt = tasks_path.read_text(encoding="utf-8")
    tasks_path.write_text(tasks_txt.replace("inc_counter.py", "inc_counter.py --v2"), encoding="utf-8")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=9) == 0
    assert int(counter_file.read_text()) == 7


def test_structured_evidence_product_tree_equivalence_across_governance_head_drift(tmp_path: Path):
    repo, _ = _init_repo_with_counter(tmp_path)
    sha1 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    tree1 = auto_exec.compute_product_tree_digest(repo, ref=sha1)

    ev_rel = ".agents/current/evidence/c1-proof.json"
    ev_path = repo / ev_rel
    ev_path.parent.mkdir(parents=True, exist_ok=True)
    ev_path.write_text(
        json.dumps(
            {
                "goal_id": "G532",
                "obligation_id": "G532-C1",
                "candidate_sha": sha1,
                "product_tree_digest": tree1,
                "verdict": "PASS",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    # Advance HEAD with a pure governance (.agents/) commit -> product tree unchanged!
    (repo / ".agents" / "lock.json").write_text(
        json.dumps({"status": "locked", "fencing_token": 10, "owner": "t999", "task_id": "T999"}) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".agents/")
    _git(repo, "commit", "-m", "chore: lock T999 governance commit")
    sha2 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert sha2 != sha1

    obligation = {
        "criterion": "Demo",
        "applicability": "REQUIRED",
        "evidence_contract": {
            "format": "json",
            "required_keys": ["goal_id", "obligation_id", "candidate_sha", "verdict"],
        },
    }
    result = {"status": "OBSERVED", "verdict": "PASS", "artifact": ev_rel}

    # Positive: pure governance HEAD move preserves product_tree_digest -> ACCEPTED
    err_gov = verify_signals.validate_structured_evidence_contract(
        repo, obligation, result, expected_candidate_sha=sha2
    )
    assert err_gov is None

    # Negative: 1-byte change to a tracked product file -> product_tree_digest differs -> REJECTED
    (repo / "app.txt").write_text("v1-mutated\n", encoding="utf-8")
    _git(repo, "add", "app.txt")
    _git(repo, "commit", "-m", "feat: mutate product file")
    sha3 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    err_prod = verify_signals.validate_structured_evidence_contract(
        repo, obligation, result, expected_candidate_sha=sha3
    )
    assert err_prod is not None
    assert "candidate_sha" in err_prod


    # Negative (P1 regression): stale candidate_sha + forged product_tree_digest MUST BE REJECTED
    tree3 = auto_exec.compute_product_tree_digest(repo, ref=sha3)
    forged_stale_rel = ".agents/current/evidence/c1-forged-stale.json"
    (repo / forged_stale_rel).write_text(
        json.dumps(
            {
                "goal_id": "G532",
                "obligation_id": "G532-C1",
                "candidate_sha": sha1,
                "product_tree_digest": tree3,
                "verdict": "PASS",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    err_forged_stale = verify_signals.validate_structured_evidence_contract(
        repo, obligation, {"status": "OBSERVED", "verdict": "PASS", "artifact": forged_stale_rel}, expected_candidate_sha=sha3
    )
    assert err_forged_stale is not None

    # Negative (P1 regression): bogus non-SHA + forged product_tree_digest MUST BE REJECTED
    forged_bogus_rel = ".agents/current/evidence/c1-forged-bogus.json"
    (repo / forged_bogus_rel).write_text(
        json.dumps(
            {
                "goal_id": "G532",
                "obligation_id": "G532-C1",
                "candidate_sha": "bogus-not-a-sha",
                "product_tree_digest": tree3,
                "verdict": "PASS",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    err_forged_bogus = verify_signals.validate_structured_evidence_contract(
        repo, obligation, {"status": "OBSERVED", "verdict": "PASS", "artifact": forged_bogus_rel}, expected_candidate_sha=sha3
    )
    assert err_forged_bogus is not None


def test_p1_1_project_env_change_invalidates_reuse_without_leaking_secrets(tmp_path: Path, monkeypatch):
    """W531-C2 / P1-1: Changing arbitrary project env vars (e.g. APP_MODE) must never falsely reuse PASS or leak secrets."""
    import sys

    repo = tmp_path / "repo_p1_1"
    repo.mkdir()
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "check_env.py").write_text(
        "import os, sys\nsys.exit(0 if os.environ.get('APP_MODE') == 'pass' else 9)\n",
        encoding="utf-8",
    )
    (repo / ".agents/current").mkdir(parents=True)
    cmd = f"{sys.executable} check_env.py"
    (repo / ".agents/current/TASKS.yaml").write_text(
        f"""schema_version: 1
goal_id: W531
tasks:
  - id: T101
    title: Env sensitivity check
    phase: IMPLEMENTATION
    status: IN_PROGRESS
    depends_on: []
    write_scope: ["check_env.py"]
    verify_cmd: "{cmd}"
""",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")

    monkeypatch.setenv("APP_MODE", "pass")
    monkeypatch.setenv("MY_API_SECRET", "super_secret_token_987654")
    monkeypatch.delenv("FORGE_FORCE_VERIFY", raising=False)

    # First run: passes and writes receipt
    rc1 = proto.cmd_run_verify(repo, task_id="T101", as_json=False)
    assert rc1 == 0
    receipt_path = repo / ".agents/current/evidence/verify-T101.json"
    assert receipt_path.is_file()
    raw1 = receipt_path.read_text(encoding="utf-8")
    # Zero credential/env leakage in receipt
    assert "super_secret_token_987654" not in raw1
    assert "MY_API_SECRET" not in raw1
    assert "APP_MODE" not in raw1

    # Second run with identical env (even with different volatile FORGE_EPOCH): safely reuses PASS
    monkeypatch.setenv("FORGE_EPOCH", "999")
    rc2 = proto.cmd_run_verify(repo, task_id="T101", as_json=False)
    assert rc2 == 0
    rec2 = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert rec2.get("reused_same_task") is True

    # Third run: flip APP_MODE=fail on identical product tree & verify_cmd -> MUST NOT reuse, MUST return 9
    monkeypatch.setenv("APP_MODE", "fail")
    rc3 = proto.cmd_run_verify(repo, task_id="T101", as_json=False)
    assert rc3 == 9
    rec3 = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert rec3.get("exit_code") == 9
    assert rec3.get("reused_same_task") is not True
    raw3 = receipt_path.read_text(encoding="utf-8")
    assert "super_secret_token_987654" not in raw3
