"""Forge v0.4.6 T901 (F9-C2 / I-C2 / I-C4): Trusted Transaction Permission Boundary & Connector Structured Delivery tests."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TRUSTED_CONNECTOR = REPO_ROOT / "runtime/scripts/connector_turn.py"


def _isolated_env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "isolated_home"
    home.mkdir(exist_ok=True)
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git(cwd: Path, env: dict[str, str], *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "credential.helper=", *args],
        cwd=cwd,
        env=env,
        text=True,
    ).strip()


def _parse_marker(stdout: str) -> dict:
    for line in stdout.splitlines():
        if line.startswith("FORGE_CONNECTOR_RESULT="):
            return json.loads(line.split("=", 1)[1])
    raise AssertionError(f"Missing FORGE_CONNECTOR_RESULT in:\n{stdout}")


def _init_connector_host(tmp_path: Path, verify_cmd: str | None = None) -> tuple[Path, Path, dict[str, str]]:
    env = _isolated_env(tmp_path)
    bare = tmp_path / "origin.git"
    subprocess.run(
        ["git", "-c", "credential.helper=", "init", "--bare", "--initial-branch=main", str(bare)],
        check=True,
        env=env,
        stdout=subprocess.DEVNULL,
    )

    host = tmp_path / "host"
    host.mkdir()
    subprocess.run(
        ["git", "-c", "credential.helper=", "init", "--initial-branch=main"],
        cwd=host,
        check=True,
        env=env,
        stdout=subprocess.DEVNULL,
    )
    _git(host, env, "config", "user.name", "Forge Test")
    _git(host, env, "config", "user.email", "forge@test.local")
    _git(host, env, "remote", "add", "origin", str(bare))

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
    vcmd = verify_cmd or 'python3 -c "import calc; assert calc.mul(3, 4) == 12"'
    (cur / "TASKS.yaml").write_text(
        f"""goal_id: G1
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
    verify_cmd: '{vcmd}'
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
    _git(host, env, "add", "-A")
    _git(host, env, "commit", "-m", "chore: init")
    _git(host, env, "push", "-u", "origin", "main")
    _git(host, env, "checkout", "-b", "dev/auto-dev")
    _git(host, env, "push", "-u", "origin", "dev/auto-dev")
    return host, bare, env


def _stage_claim(host: Path, env: dict[str, str], base_sha: str, owner: str = "cloud-worker", branch: str = "forge/connector/claim/tx1") -> str:
    _git(host, env, "checkout", "-b", branch, base_sha)
    (host / ".agents/connector-request.json").write_text(
        json.dumps({"base_sha": base_sha, "owner": owner, "capabilities": []}) + "\n",
        encoding="utf-8",
    )
    _git(host, env, "add", ".agents/connector-request.json")
    _git(host, env, "commit", "-m", "chore: stage claim request")
    return _git(host, env, "rev-parse", "HEAD")


# contract: F8-C2
# contract: F9-C2
def test_privilege_boundary_high_priv_never_executes_verify_cmd_or_candidate_code(tmp_path: Path):
    """High-privilege apply-cas verifies low-privilege sealed payload purely against Git objects and NEVER executes candidate verify_cmd."""
    sentinel = tmp_path / "verify_cmd_trap.txt"
    vcmd = (
        f'python3 -c "from pathlib import Path; import calc; '
        f'assert calc.mul(3, 4) == 12; Path({str(sentinel)!r}).write_text(\'EXECUTED\')"'
    )
    host, bare, env = _init_connector_host(tmp_path, verify_cmd=vcmd)
    base_sha = _git(host, env, "rev-parse", "HEAD")

    # 1. Stage claim request & apply via trusted prepare (zero candidate execution)
    claim_req_sha = _stage_claim(host, env, base_sha)
    out_prep = subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "prepare",
         "--candidate", claim_req_sha, "--repo-root", str(host), "--push"],
        cwd=host,
        env=env,
        text=True,
    )
    res_prep = _parse_marker(out_prep)
    assert res_prep["status"] == "APPLIED"
    held_sha = res_prep["confirmed_head"]
    assert held_sha == _git(bare, env, "rev-parse", "refs/heads/dev/auto-dev")

    # 2. Worker stages legacy work candidate and pushes staging branch
    _git(host, env, "fetch", "origin", "dev/auto-dev")
    _git(host, env, "checkout", "-b", "forge/connector/work/tx1", held_sha)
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
    _git(host, env, "add", "-A")
    _git(host, env, "commit", "-m", "feat: implement mul")
    work_sha = _git(host, env, "rev-parse", "HEAD")
    _git(host, env, "push", "origin", f"{work_sha}:refs/heads/forge/connector/work/tx1")

    # 3. Low-privilege `seal --output-json`: runs verify_cmd (creates sentinel) and outputs sealed payload
    sealed_json = tmp_path / "forge-sealed-tx.json"
    out_low = subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "seal", "--candidate", work_sha,
         "--output-json", str(sealed_json), "--repo-root", str(host)],
        cwd=host,
        env=env,
        text=True,
    )
    res_low = _parse_marker(out_low)
    assert res_low["candidate_sha"] == work_sha
    assert res_low["task_id"] == "T101"
    assert res_low["product_tree_digest"]
    assert res_low["receipt_sha256"]
    assert sentinel.is_file() and sentinel.read_text() == "EXECUTED"

    # Remove sentinel BEFORE high-privilege writeback!
    sentinel.unlink()
    assert not sentinel.exists()

    # 4. Separate high-privilege workspace checking out ONLY `main` (NEVER candidate `work_sha`!)
    high_priv = tmp_path / "high_priv_runner"
    subprocess.run(
        ["git", "-c", "credential.helper=", "clone", "--branch", "main", str(bare), str(high_priv)],
        check=True,
        env=env,
        stdout=subprocess.DEVNULL,
    )
    _git(high_priv, env, "fetch", "--no-tags", "origin", "refs/heads/forge/connector/work/tx1")
    _git(high_priv, env, "fetch", "--no-tags", "origin", "refs/heads/dev/auto-dev")
    assert _git(high_priv, env, "rev-parse", "HEAD") != work_sha

    # 4a. Negative: apply-cas --tx-action seal WITHOUT --sealed-payload MUST be rejected
    no_payload = subprocess.run(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "seal",
         "--candidate", work_sha, "--repo-root", str(high_priv), "--push"],
        cwd=high_priv,
        env=env,
        capture_output=True,
        text=True,
    )
    assert no_payload.returncode != 0
    assert "MISSING_SEALED_PAYLOAD" in no_payload.stderr
    assert not sentinel.exists()

    # 4b. Negative: tampered receipt_sha256, wrong product_tree_digest, non-zero exit_code MUST be rejected
    good_payload = json.loads(sealed_json.read_text(encoding="utf-8"))

    bad_digest_payload = copy.deepcopy(good_payload)
    bad_digest_payload["product_tree_digest"] = "0" * 64
    bad_digest_path = tmp_path / "bad_digest.json"
    bad_digest_path.write_text(json.dumps(bad_digest_payload), encoding="utf-8")
    r_bad_digest = subprocess.run(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "seal",
         "--candidate", work_sha, "--sealed-payload", str(bad_digest_path), "--repo-root", str(high_priv), "--push"],
        cwd=high_priv,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r_bad_digest.returncode != 0
    assert "product_tree_digest" in r_bad_digest.stderr

    bad_exit_payload = copy.deepcopy(good_payload)
    for ch in bad_exit_payload["changes"]:
        if ch["path"].endswith("verify-T101.json"):
            rec = json.loads(ch["content"])
            rec["exit_code"] = 1
            ch["content"] = json.dumps(rec)
    bad_exit_path = tmp_path / "bad_exit.json"
    bad_exit_path.write_text(json.dumps(bad_exit_payload), encoding="utf-8")
    r_bad_exit = subprocess.run(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "seal",
         "--candidate", work_sha, "--sealed-payload", str(bad_exit_path), "--repo-root", str(high_priv), "--push"],
        cwd=high_priv,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r_bad_exit.returncode != 0
    assert "exit_code" in r_bad_exit.stderr

    tampered_rec_payload = copy.deepcopy(good_payload)
    for ch in tampered_rec_payload["changes"]:
        if ch["path"].endswith("verify-T101.json"):
            rec = json.loads(ch["content"])
            rec["receipt_sha256"] = "f" * 64
            ch["content"] = json.dumps(rec)
    tampered_rec_path = tmp_path / "tampered_rec.json"
    tampered_rec_path.write_text(json.dumps(tampered_rec_payload), encoding="utf-8")
    r_tampered = subprocess.run(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "seal",
         "--candidate", work_sha, "--sealed-payload", str(tampered_rec_path), "--repo-root", str(high_priv), "--push"],
        cwd=high_priv,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r_tampered.returncode != 0
    assert "tampered receipt" in r_tampered.stderr
    assert not sentinel.exists()

    # 4c. Positive: high-privilege apply-cas with valid sealed payload succeeds WITHOUT executing verify_cmd!
    out_high = subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "seal",
         "--candidate", work_sha, "--sealed-payload", str(sealed_json), "--repo-root", str(high_priv), "--push"],
        cwd=high_priv,
        env=env,
        text=True,
    )
    res_high = _parse_marker(out_high)
    assert res_high["status"] == "APPLIED"
    landed_sha = res_high["confirmed_head"]
    assert landed_sha == _git(bare, env, "rev-parse", "refs/heads/dev/auto-dev")
    # CRITICAL PROOF: verify_cmd was NEVER executed during high-privilege apply-cas!
    assert not sentinel.exists(), "SECURITY VIOLATION: high-privilege apply-cas executed candidate verify_cmd!"

    landed_lock = json.loads(_git(bare, env, "show", f"{landed_sha}:.agents/lock.json"))
    assert landed_lock["status"] == "unlocked"
    landed_receipt = json.loads(_git(bare, env, "show", f"{landed_sha}:.agents/current/evidence/verify-T101.json"))
    assert landed_receipt["execution_source"] == "ci.trusted"

    # 5. Idempotent replay (lost confirmation): calling apply-cas seal again returns ALREADY_APPLIED
    out_replay = subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "seal",
         "--candidate", work_sha, "--sealed-payload", str(sealed_json), "--repo-root", str(high_priv), "--push"],
        cwd=high_priv,
        env=env,
        text=True,
    )
    res_replay = _parse_marker(out_replay)
    assert res_replay["status"] == "ALREADY_APPLIED"
    assert res_replay["remote_head"] == landed_sha
    assert not sentinel.exists()


# contract: F9-C2
# contract: F9-C4
def test_connector_structured_delivery_and_tamper_rejection(tmp_path: Path):
    """Connector work commit with .agents/connector-result.json materializes all protocol state via trusted controller and rejects direct state tampering."""
    host, bare, env = _init_connector_host(tmp_path)
    base_sha = _git(host, env, "rev-parse", "HEAD")

    claim_req_sha = _stage_claim(host, env, base_sha, owner="structured-worker", branch="forge/connector/claim/s1")
    out_prep = subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "prepare",
         "--candidate", claim_req_sha, "--repo-root", str(host), "--push"],
        cwd=host,
        env=env,
        text=True,
    )
    held_sha = _parse_marker(out_prep)["confirmed_head"]

    # Negative: work commit with connector-result.json that ALSO tampers TASKS.yaml MUST be rejected
    _git(host, env, "fetch", "origin", "dev/auto-dev")
    _git(host, env, "checkout", "-b", "forge/connector/work/s-bad", held_sha)
    (host / "calc.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")
    tp = host / ".agents/current/TASKS.yaml"
    tp.write_text(tp.read_text(encoding="utf-8").replace("status: TODO", "status: DONE", 1), encoding="utf-8")
    (host / ".agents/connector-result.json").write_text(
        json.dumps({
            "schema_version": 1,
            "delivery_type": "implement",
            "verdict": "READY_FOR_REVIEW",
            "task_id": "T101",
            "owner": "structured-worker",
            "epoch": 2,
            "summary": "Tampered TASKS.yaml directly",
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    _git(host, env, "add", "-A")
    _git(host, env, "commit", "-m", "feat: tampered structured delivery")
    bad_work_sha = _git(host, env, "rev-parse", "HEAD")

    r_tamper = subprocess.run(
        [sys.executable, str(TRUSTED_CONNECTOR), "verify", "--candidate", bad_work_sha, "--repo-root", str(host)],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r_tamper.returncode != 0
    assert "WORKER_STATE_TAMPERED" in r_tamper.stderr

    # Positive: clean work commit with ONLY calc.py + .agents/connector-result.json
    _git(host, env, "checkout", "-b", "forge/connector/work/s-ok", held_sha)
    (host / "calc.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")
    (host / ".agents/connector-result.json").write_text(
        json.dumps({
            "schema_version": 1,
            "delivery_type": "implement",
            "verdict": "READY_FOR_REVIEW",
            "task_id": "T101",
            "owner": "structured-worker",
            "epoch": 2,
            "summary": "Implemented mul(a, b) via structured connector delivery",
            "evidence_refs": ["calc.py"],
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    _git(host, env, "add", "-A")
    _git(host, env, "commit", "-m", "feat: implement mul via structured delivery")
    good_work_sha = _git(host, env, "rev-parse", "HEAD")
    _git(host, env, "push", "origin", f"{good_work_sha}:refs/heads/forge/connector/work/s-ok")

    # Low-privilege seal materializes TASKS.yaml, PROGRESS.jsonl, HANDOFF.md, lock.json, verify-T101.json
    sealed_json = tmp_path / "structured-sealed.json"
    out_seal = subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "seal", "--candidate", good_work_sha,
         "--output-json", str(sealed_json), "--repo-root", str(host)],
        cwd=host,
        env=env,
        text=True,
    )
    res_seal = _parse_marker(out_seal)
    assert res_seal["structured_delivery"] is True

    # High-privilege apply-cas from main checkout (fetching objects only)
    high_priv = tmp_path / "high_priv_structured"
    subprocess.run(
        ["git", "-c", "credential.helper=", "clone", "--branch", "main", str(bare), str(high_priv)],
        check=True,
        env=env,
        stdout=subprocess.DEVNULL,
    )
    _git(high_priv, env, "fetch", "--no-tags", "origin", "refs/heads/forge/connector/work/s-ok")
    _git(high_priv, env, "fetch", "--no-tags", "origin", "refs/heads/dev/auto-dev")

    out_apply = subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "seal",
         "--candidate", good_work_sha, "--sealed-payload", str(sealed_json), "--repo-root", str(high_priv), "--push"],
        cwd=high_priv,
        env=env,
        text=True,
    )
    res_apply = _parse_marker(out_apply)
    assert res_apply["status"] == "APPLIED"
    landed_sha = res_apply["confirmed_head"]

    # Verify Driver-materialized state on remote bare repo
    landed_tasks = _git(bare, env, "show", f"{landed_sha}:.agents/current/TASKS.yaml")
    assert "status: IN_REVIEW" in landed_tasks
    landed_prog = _git(bare, env, "show", f"{landed_sha}:.agents/current/PROGRESS.jsonl")
    assert "structured-worker" in landed_prog and "Implemented mul(a, b) via structured connector delivery" in landed_prog
    landed_handoff = _git(bare, env, "show", f"{landed_sha}:.agents/current/HANDOFF.md")
    assert "T101" in landed_handoff
    landed_lock = json.loads(_git(bare, env, "show", f"{landed_sha}:.agents/lock.json"))
    assert landed_lock["status"] == "unlocked"
    landed_receipt = json.loads(_git(bare, env, "show", f"{landed_sha}:.agents/current/evidence/verify-T101.json"))
    assert landed_receipt["execution_source"] == "ci.trusted"
    # Ephemeral connector-result.json must be removed in the landed commit
    assert _git(bare, env, "ls-tree", landed_sha, "--", ".agents/connector-result.json") == ""


# contract: F9-C2
def test_stale_remote_head_and_propose_single_step_negative_guards(tmp_path: Path):
    """Unleased single-step proposal enforces isolation & negative guards; apply-cas rejects STALE_REMOTE_HEAD."""
    host, bare, env = _init_connector_host(tmp_path)
    base_sha = _git(host, env, "rev-parse", "HEAD")

    # 1. Valid isolated proposal (does not touch lock.json or protected files)
    _git(host, env, "checkout", "-b", "forge/proposal/p1", base_sha)
    (host / "calc.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")
    _git(host, env, "add", "calc.py")
    _git(host, env, "commit", "-m", "proposal: mul")
    prop_sha = _git(host, env, "rev-parse", "HEAD")

    out_ok = subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "propose", "--candidate", prop_sha,
         "--owner", "restricted-agent", "--task-id", "T101", "--repo-root", str(host)],
        cwd=host,
        env=env,
        text=True,
    )
    res_ok = _parse_marker(out_ok)
    assert res_ok["decision"] == "PROPOSAL_ELIGIBLE"
    assert res_ok["requires_trusted_reclaim"] is True
    assert res_ok["authoritative_write_granted"] is False

    # 2. Negative: proposal touching lock.json -> LOCK_TAMPERED
    _git(host, env, "checkout", "-b", "forge/proposal/p-lock", base_sha)
    lp = host / ".agents/lock.json"
    lp.write_text(lp.read_text(encoding="utf-8").replace('"unlocked"', '"locked"'), encoding="utf-8")
    _git(host, env, "add", ".agents/lock.json")
    _git(host, env, "commit", "-m", "bad proposal touching lock")
    bad_lock_sha = _git(host, env, "rev-parse", "HEAD")
    res_lock = _parse_marker(subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "propose", "--candidate", bad_lock_sha,
         "--owner", "restricted-agent", "--task-id", "T101", "--repo-root", str(host)],
        cwd=host,
        env=env,
        text=True,
    ))
    assert res_lock["decision"] == "PROPOSAL_REJECTED"
    assert res_lock["reason"] == "LOCK_TAMPERED"

    # 3. Negative: proposal touching protected file -> PROTECTED_FILE_TOUCHED
    _git(host, env, "checkout", "-b", "forge/proposal/p-prot", base_sha)
    cfg_p = host / ".agents/config.json"
    cfg_p.write_text(cfg_p.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    _git(host, env, "add", ".agents/config.json")
    _git(host, env, "commit", "-m", "bad proposal touching config")
    bad_prot_sha = _git(host, env, "rev-parse", "HEAD")
    res_prot = _parse_marker(subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "propose", "--candidate", bad_prot_sha,
         "--owner", "restricted-agent", "--task-id", "T101", "--repo-root", str(host)],
        cwd=host,
        env=env,
        text=True,
    ))
    assert res_prot["decision"] == "PROPOSAL_REJECTED"
    assert res_prot["reason"] == "PROTECTED_FILE_TOUCHED"

    # 4. Negative: proposal against active lease held by another owner -> ACTIVE_LEASE_CONFLICT
    claim_req_sha = _stage_claim(host, env, base_sha, owner="holder-a", branch="forge/connector/claim/c-active")
    held_sha = _parse_marker(subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "prepare",
         "--candidate", claim_req_sha, "--repo-root", str(host), "--push"],
        cwd=host,
        env=env,
        text=True,
    ))["confirmed_head"]
    _git(host, env, "fetch", "origin", "dev/auto-dev")
    _git(host, env, "checkout", "-b", "forge/proposal/p-conflict", held_sha)
    (host / "calc.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")
    _git(host, env, "add", "calc.py")
    _git(host, env, "commit", "-m", "proposal during active lease")
    conflict_sha = _git(host, env, "rev-parse", "HEAD")
    res_conflict = _parse_marker(subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "propose", "--candidate", conflict_sha,
         "--owner", "restricted-b", "--task-id", "T101", "--repo-root", str(host)],
        cwd=host,
        env=env,
        text=True,
    ))
    assert res_conflict["decision"] == "PROPOSAL_REJECTED"
    assert res_conflict["reason"] == "ACTIVE_LEASE_CONFLICT"

    # 5. Negative: STALE_REMOTE_HEAD on apply-cas prepare when remote has already moved past base_sha
    stale_claim_sha = _stage_claim(host, env, base_sha, owner="late-node", branch="forge/connector/claim/c-stale")
    r_stale = subprocess.run(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "prepare",
         "--candidate", stale_claim_sha, "--repo-root", str(host), "--push"],
        cwd=host,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r_stale.returncode != 0
    assert "STALE_REMOTE_HEAD" in r_stale.stderr

    # 6. Negative: STOP_REVOKED on propose
    _git(host, env, "checkout", "-b", "forge/proposal/p-revoked-base", base_sha)
    cfg_obj = json.loads((host / ".agents/config.json").read_text(encoding="utf-8"))
    cfg_obj["project_policy"]["explicit_stop"] = True
    (host / ".agents/config.json").write_text(json.dumps(cfg_obj, indent=2) + "\n", encoding="utf-8")
    _git(host, env, "add", ".agents/config.json")
    _git(host, env, "commit", "-m", "stop policy")
    (host / "calc.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")
    _git(host, env, "add", "calc.py")
    _git(host, env, "commit", "-m", "proposal after stop")
    revoked_prop_sha = _git(host, env, "rev-parse", "HEAD")
    res_revoked = _parse_marker(subprocess.check_output(
        [sys.executable, str(TRUSTED_CONNECTOR), "propose", "--candidate", revoked_prop_sha,
         "--owner", "restricted-agent", "--task-id", "T101", "--repo-root", str(host)],
        cwd=host,
        env=env,
        text=True,
    ))
    assert res_revoked["decision"] == "PROPOSAL_REJECTED"
    assert res_revoked["reason"] == "STOP_REVOKED"


# contract: F8-C2
# contract: F9-C2
def test_github_workflows_enforce_split_privilege_and_explicit_dispatch():
    """Verify GITHUB_TOKEN-only split privilege CI (low-priv seal artifact -> high-priv default-branch writeback) and explicit Auto-PR handoff."""
    for rel in ("templates/.github/workflows/ci.yml", ".github/workflows/ci.yml"):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "persist-credentials: false" in txt
        assert "connector-seal:" in txt
        assert "--output-json /tmp/forge-sealed-tx.json" in txt
        assert "actions/upload-artifact@v4" in txt
        assert "trusted-tx-writeback:" in txt
        assert "actions/download-artifact@v4" in txt
        assert "secrets.GITHUB_TOKEN" in txt
        assert "apply-cas --tx-action seal" in txt
        assert "--sealed-payload /tmp/forge-sealed-tx.json" in txt

        # Verify trusted-tx-writeback checks out ONLY default_branch, NEVER github.sha!
        writeback_block = txt.split("trusted-tx-writeback:", 1)[1]
        assert "ref: ${{ github.event.repository.default_branch }}" in writeback_block
        assert "ref: ${{ github.sha }}" not in writeback_block
        assert 'git fetch --no-tags origin "$GITHUB_SHA"' in writeback_block

    for rel in ("templates/.github/workflows/auto-pr.yml", ".github/workflows/auto-pr.yml"):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "workflow_dispatch:" in txt
        assert "inputs.head_branch" in txt


# contract: F10-C2
def test_connector_ci_repo_root_pytest_env_and_extraheader_propagation(tmp_path: Path):
    """Verify CI workflows pass --repo-root . on all 4 connector_turn.py commands, connector-seal installs pytest, and apply_cas propagates http.*.extraheader silently."""
    # 1. Verify CI workflows pass --repo-root . on prepare/verify/seal/apply-cas and connector-seal installs pytest
    for rel in (".github/workflows/ci.yml", "templates/.github/workflows/ci.yml"):
        txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
        connector_lines = [line.strip() for line in txt.splitlines() if "connector_turn.py" in line]
        assert len(connector_lines) == 4, f"{rel}: expected 4 connector_turn.py lines, got {len(connector_lines)}"
        for action in ("prepare", "verify", "seal", "apply-cas"):
            matched = [l for l in connector_lines if f"connector_turn.py {action} " in l]
            assert len(matched) == 1, f"{rel}: expected 1 line for {action}, got {matched}"
            assert "--repo-root ." in matched[0], f"{rel}: missing --repo-root . on {action}: {matched[0]}"

    repo_ci = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    seal_block = repo_ci.split("connector-seal:", 1)[1].split("trusted-tx-writeback:", 1)[0]
    assert "pip-pytest-xdist-${{ runner.os }}-py311-v1" in seal_block
    assert "pip install --disable-pip-version-check -q pytest pytest-xdist" in seal_block

    # 2. Verify apply_cas silently propagates local http.*.extraheader to its temporary push clone without leaking it
    host, bare, env = _init_connector_host(tmp_path)
    base_sha = _git(host, env, "rev-parse", "HEAD")
    claim_req_sha = _stage_claim(host, env, base_sha, owner="header-worker", branch="forge/connector/claim/hdr1")

    secret_header = "AUTHORIZATION: basic c2VjcmV0LXRva2VuLXYwNDc="
    header_key = "http.https://github.com/.extraheader"
    _git(host, env, "config", "--local", header_key, secret_header)

    real_git = shutil.which("git")
    assert real_git is not None
    capture_file = tmp_path / "captured_extraheader.txt"
    wrapper_dir = tmp_path / "git_wrapper"
    wrapper_dir.mkdir()
    wrapper_git = wrapper_dir / "git"
    wrapper_git.write_text(
        f"""#!{sys.executable}
import os, subprocess, sys
real_git = {real_git!r}
capture_file = {str(capture_file)!r}
args = sys.argv[1:]
if "push" in args and "-C" in args:
    idx = args.index("-C")
    if idx + 1 < len(args):
        repo_dir = args[idx + 1]
        out = subprocess.run(
            [real_git, "-C", repo_dir, "config", "--local", "--get-regexp", r"^http\\..*\\.extraheader$"],
            capture_output=True, text=True, check=False,
        )
        with open(capture_file, "w", encoding="utf-8") as fh:
            fh.write(out.stdout)
os.execv(real_git, [real_git] + args)
""",
        encoding="utf-8",
    )
    wrapper_git.chmod(0o755)
    wrapped_env = dict(env)
    wrapped_env["PATH"] = f"{wrapper_dir}{os.pathsep}{env.get('PATH', '')}"

    proc = subprocess.run(
        [sys.executable, str(TRUSTED_CONNECTOR), "apply-cas", "--tx-action", "prepare",
         "--candidate", claim_req_sha, "--repo-root", str(host), "--push"],
        cwd=host,
        env=wrapped_env,
        capture_output=True,
        text=True,
        check=True,
    )
    res = _parse_marker(proc.stdout)
    assert res["status"] == "APPLIED"
    assert capture_file.is_file()
    captured = capture_file.read_text(encoding="utf-8")
    assert header_key in captured
    assert secret_header in captured
    assert secret_header not in proc.stdout
    assert secret_header not in proc.stderr
    assert "c2VjcmV0LXRva2VuLXYwNDc=" not in proc.stdout
    assert "c2VjcmV0LXRva2VuLXYwNDc=" not in proc.stderr
