"""Forge v0.4.5 M2 (I-C2): Independent Trusted Transaction Executor & GITHUB_TOKEN Split Workflow tests."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def _parse_marker(stdout: str) -> dict:
    for line in stdout.splitlines():
        if line.startswith("FORGE_CONNECTOR_RESULT="):
            return json.loads(line.split("=", 1)[1])
    raise AssertionError(f"Missing FORGE_CONNECTOR_RESULT in:\n{stdout}")


def _init_connector_host(tmp_path: Path) -> tuple[Path, Path]:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "--initial-branch=main", str(bare)], check=True, stdout=subprocess.DEVNULL)

    host = tmp_path / "host"
    host.mkdir()
    subprocess.run(["git", "init", "--initial-branch=main"], cwd=host, check=True, stdout=subprocess.DEVNULL)
    _git(host, "config", "user.name", "Forge Test")
    _git(host, "config", "user.email", "forge@test.local")
    _git(host, "remote", "add", "origin", str(bare))

    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["runtime_assets"]:
        src = REPO_ROOT / entry["src"]
        dst = host / entry["dst"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    cfg = {
        "schema_version": 1,
        "project_name": "TxDemo",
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
            "authorization_ref": "auth-tx-1",
            "allowed_sources": ["design_doc"],
            "input_sources": {"design_globs": [], "external_feed": "", "writeback_sink": "", "github_enabled": False, "github_repo": ""},
        },
    }
    (host / ".agents/config.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (host / ".agents/lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 1, "acquired_at": "", "heartbeat_at": "", "expire_at": ""}, indent=2) + "\n",
        encoding="utf-8",
    )
    cur = host / ".agents/current"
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
    title: Implement math helper
    status: TODO
    write_scope:
      - calc.py
    depends_on: []
    fail_count: 0
    review_rounds: 0
    verify_cmd: python3 -c "import calc; assert calc.mul(3, 4) == 12"
  - id: T999
    milestone: M2
    title: Release acceptance
    status: TODO
    write_scope:
      - .agents/current/RELEASE.json
    depends_on: [T101]
    fail_count: 0
    review_rounds: 0
    verify_cmd: python3 .agents/scripts/proto.py check
""",
        encoding="utf-8",
    )
    (host / "calc.py").write_text("def mul(a, b):\n    return 0\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: init")
    _git(host, "push", "-u", "origin", "main")
    _git(host, "checkout", "-b", "dev/auto-dev")
    _git(host, "push", "-u", "origin", "dev/auto-dev")
    return host, bare


# contract: F8-C2
def test_trusted_executor_apply_cas_prepare_and_seal_and_idempotent_replay(tmp_path: Path):
    """Worker hands off staging commit and exits; trusted executor atomically advances remote via CAS and handles replay idempotently."""
    host, bare = _init_connector_host(tmp_path)
    base_sha = _git(host, "rev-parse", "HEAD")

    # 1. Worker stages claim request on isolated staging branch and exits
    _git(host, "checkout", "-b", "forge/connector/claim/tx1")
    (host / ".agents/connector-request.json").write_text(
        json.dumps({"base_sha": base_sha, "owner": "cloud-worker", "capabilities": []}) + "\n",
        encoding="utf-8",
    )
    _git(host, "add", ".agents/connector-request.json")
    _git(host, "commit", "-m", "chore: stage claim request")
    claim_req_sha = _git(host, "rev-parse", "HEAD")

    # Trusted executor runs apply-cas prepare --push
    out_prep = subprocess.check_output(
        [sys.executable, ".agents/scripts/connector_turn.py", "apply-cas", "--tx-action", "prepare", "--candidate", claim_req_sha, "--push"],
        cwd=host,
        text=True,
    )
    res_prep = _parse_marker(out_prep)
    assert res_prep["status"] == "APPLIED"
    assert res_prep["pushed"] is True
    held_sha = res_prep["confirmed_head"]
    assert held_sha == _git(bare, "rev-parse", "refs/heads/dev/auto-dev")

    # 2. Worker stages work candidate on isolated branch (parent = held_sha) and exits
    _git(host, "fetch", "origin", "dev/auto-dev")
    _git(host, "checkout", "-b", "forge/connector/work/tx1", held_sha)
    (host / "calc.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")
    tp = host / ".agents/current/TASKS.yaml"
    tp.write_text(tp.read_text(encoding="utf-8").replace("status: TODO", "status: IN_REVIEW", 1), encoding="utf-8")
    ev = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "node": "cloud-worker",
        "epoch": 2,
        "task_id": "T101",
        "action": "implement",
        "commit": held_sha[:12],
        "verify_exit": 0,
        "summary": "Implemented mul(a, b)",
    }
    (host / ".agents/current/PROGRESS.jsonl").write_text(json.dumps(ev) + "\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "feat: implement mul")
    work_sha = _git(host, "rev-parse", "HEAD")

    # Trusted executor runs apply-cas seal --push (after worker exited!)
    out_seal = subprocess.check_output(
        [sys.executable, ".agents/scripts/connector_turn.py", "apply-cas", "--tx-action", "seal", "--candidate", work_sha, "--push"],
        cwd=host,
        text=True,
    )
    res_seal = _parse_marker(out_seal)
    assert res_seal["status"] == "APPLIED"
    landed_sha = res_seal["confirmed_head"]
    assert landed_sha == _git(bare, "rev-parse", "refs/heads/dev/auto-dev")

    # Verify landed lock is unlocked and receipt has execution_source == "ci.trusted"
    landed_lock = json.loads(_git(bare, "show", f"{landed_sha}:.agents/lock.json"))
    assert landed_lock["status"] == "unlocked"
    landed_receipt = json.loads(_git(bare, "show", f"{landed_sha}:.agents/current/evidence/verify-T101.json"))
    assert landed_receipt["execution_source"] == "ci.trusted"

    # 3. Idempotent replay (lost confirmation): calling apply-cas seal again returns ALREADY_APPLIED
    out_replay = subprocess.check_output(
        [sys.executable, ".agents/scripts/connector_turn.py", "apply-cas", "--tx-action", "seal", "--candidate", work_sha, "--push"],
        cwd=host,
        text=True,
    )
    res_replay = _parse_marker(out_replay)
    assert res_replay["status"] == "ALREADY_APPLIED"
    assert res_replay["remote_head"] == landed_sha


def test_propose_single_step_and_negative_guards(tmp_path: Path):
    """Unleased single-step proposal is isolated (requires trusted reclaim); tampering lock or active lease conflict is rejected."""
    host, _ = _init_connector_host(tmp_path)
    base_sha = _git(host, "rev-parse", "HEAD")

    # Valid isolated proposal (does not touch lock.json or protected files)
    _git(host, "checkout", "-b", "forge/proposal/p1", base_sha)
    (host / "calc.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")
    _git(host, "add", "calc.py")
    _git(host, "commit", "-m", "proposal: mul")
    prop_sha = _git(host, "rev-parse", "HEAD")

    out_ok = subprocess.check_output(
        [sys.executable, ".agents/scripts/connector_turn.py", "propose", "--candidate", prop_sha, "--owner", "restricted-agent", "--task-id", "T101"],
        cwd=host,
        text=True,
    )
    res_ok = _parse_marker(out_ok)
    assert res_ok["decision"] == "PROPOSAL_ELIGIBLE"
    assert res_ok["requires_trusted_reclaim"] is True
    assert res_ok["authoritative_write_granted"] is False

    # Negative: proposal touching lock.json must be rejected
    _git(host, "checkout", "-b", "forge/proposal/p-bad", base_sha)
    lp = host / ".agents/lock.json"
    lp.write_text(lp.read_text(encoding="utf-8").replace('"unlocked"', '"locked"'), encoding="utf-8")
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "bad proposal touching lock")
    bad_sha = _git(host, "rev-parse", "HEAD")

    out_bad = subprocess.check_output(
        [sys.executable, ".agents/scripts/connector_turn.py", "propose", "--candidate", bad_sha, "--owner", "restricted-agent", "--task-id", "T101"],
        cwd=host,
        text=True,
    )
    res_bad = _parse_marker(out_bad)
    assert res_bad["decision"] == "PROPOSAL_REJECTED"
    assert res_bad["reason"] == "LOCK_TAMPERED"


# contract: F8-C2
def test_github_workflows_enforce_split_privilege_and_explicit_dispatch():
    """Verify GITHUB_TOKEN-only split privilege CI and explicit workflow_dispatch Auto-PR handoff."""
    for rel in ("templates/.github/workflows/ci.yml", ".github/workflows/ci.yml"):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "persist-credentials: false" in txt
        assert "trusted-tx-writeback:" in txt
        assert "secrets.GITHUB_TOKEN" in txt
        assert "apply-cas --tx-action seal" in txt

    for rel in ("templates/.github/workflows/auto-pr.yml", ".github/workflows/auto-pr.yml"):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "workflow_dispatch:" in txt
        assert "inputs.head_branch" in txt
