"""Forge v0.5.4 U6M2 Parallel Driver Contract Hardening & Release Closure tests.

Covers:
- U6M2-C1: Parallel Driver-Worker contract parity & anti-bypass:
  - exit-0 no-progress -> exit 4 + lease released
  - direct TASKS.yaml tampering / direct commit without FORGE_RESULT_FILE -> rejected + lease released
  - trusted IMPLEMENT -> IN_REVIEW + independent REVIEW -> DONE parallel cycle with real verify-<ID>.json receipts
- U6M2-C2: Parallel reliability, timeout, interrupt & lease recovery:
  - parallel harness timeout (--timeout 1) -> exit 124 (UNKNOWN_TIMEOUT) + lease released + 0 leftover worktrees
  - release-unit idempotent lease recovery (local & remote CAS)
- U6M2-C3: v0.5.4 VERSION/CHANGELOG.md validation, docs/research/v0.5-unified-product-architecture.md 0-line diff,
  and byte-for-byte controller sync.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import bump_version  # noqa: E402
import proto  # noqa: E402
from forge_lib import coordination  # noqa: E402


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}")
    return proc


def _seed_parallel_repo(tmp_path: Path, name: str = "u6m2_par") -> tuple[Path, Path]:
    bare = tmp_path / f"{name}_origin.git"
    bare.mkdir(parents=True, exist_ok=True)
    _git(bare, "init", "--bare", "--initial-branch=dev/auto-dev")

    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "--initial-branch=dev/auto-dev")
    _git(repo, "config", "user.name", "Forge U6M2 Test")
    _git(repo, "config", "user.email", "u6m2@forge.local")
    _git(repo, "remote", "add", "origin", str(bare))
    (repo / ".gitignore").write_text(".tmp/\n__pycache__/\n", encoding="utf-8")

    scripts_dst = repo / ".agents" / "scripts"
    scripts_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / "runtime/scripts/proto.py", scripts_dst / "proto.py")
    shutil.copy2(REPO_ROOT / "runtime/scripts/forge-loop.sh", scripts_dst / "forge-loop.sh")
    shutil.copy2(REPO_ROOT / "runtime/scripts/forge-loop.py", scripts_dst / "forge-loop.py")
    shutil.copytree(REPO_ROOT / "runtime/scripts/forge_lib", scripts_dst / "forge_lib")
    (scripts_dst / "forge-loop.py").chmod(0o755)
    (scripts_dst / "forge-loop.sh").chmod(0o755)
    (repo / ".agents" / "config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "default_branch": "main",
                "protocol": {"lease_ttl_minutes": 30},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src/a.py").write_text("VAL_A = 0\n", encoding="utf-8")
    (repo / "src/b.py").write_text("VAL_B = 0\n", encoding="utf-8")

    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / "GOAL.md").write_text(
        "# Goal G1\n\n## Acceptance Clauses\n- **G1-C1**: Verified parallel units\n",
        encoding="utf-8",
    )
    (gdir / "TASKS.yaml").write_text(
        """goal_id: G1
tasks:
  - id: T1
    title: Implement G1 unit A
    status: TODO
    depends_on: []
    write_scope:
      - src/a.py
    verify_cmd: python3 -c "import os; assert os.path.exists('src/a.py')"
  - id: T2
    title: Implement G1 unit B
    status: TODO
    depends_on: []
    write_scope:
      - src/b.py
    verify_cmd: python3 -c "import os; assert os.path.exists('src/b.py')"
""",
        encoding="utf-8",
    )

    coord = {
        "schema_version": 1,
        "max_concurrency": 2,
        "fencing_token": 1,
        "plan_revision": 1,
        "active_goals": {
            "G1": {"status": "ACTIVE", "umbrella_ref": None, "goal_dir": ".agents/goals/G1"},
        },
        "leases": {},
        "resources": {},
        "artifacts": {},
        "committed_tx_ids": [],
    }
    (repo / ".agents/coordination.json").write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "seed u6m2 parallel repo")
    _git(repo, "push", "-u", "origin", "HEAD:refs/heads/dev/auto-dev")
    return repo, bare


def _read_origin_coord(repo: Path) -> dict:
    _git(repo, "fetch", "--no-tags", "origin", "refs/heads/dev/auto-dev")
    raw = _git(repo, "show", "FETCH_HEAD:.agents/coordination.json").stdout
    return json.loads(raw)


# contract: U6M2-C1
def test_u6m2_c1_parallel_anti_bypass_no_progress_and_tampering(tmp_path: Path) -> None:
    """Exit-0 no-progress and direct TASKS.yaml tampering/commit without FORGE_RESULT_FILE are hard-rejected and release leases."""
    # Case 1: exit-0 no-progress -> exit 4 + lease released + 0 leftover worktrees
    repo_np, _ = _seed_parallel_repo(tmp_path, name="np_case")
    noop_script = tmp_path / "noop_worker.py"
    noop_script.write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(0)\n", encoding="utf-8")
    noop_script.chmod(0o755)

    env_np = dict(os.environ)
    env_np["FORGE_HARNESS_CMD"] = f"{sys.executable} {noop_script}"
    p_np = subprocess.run(
        [
            "sh",
            str(repo_np / ".agents/scripts/forge-loop.sh"),
            "--parallel",
            "--max-workers",
            "2",
            "--max-rounds",
            "1",
            "--sleep",
            "0",
            "--owner",
            "u6m2-np",
        ],
        cwd=repo_np,
        env=env_np,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_np.returncode == 4, f"Expected exit 4 for NO_PROGRESS, got {p_np.returncode}\nSTDOUT:\n{p_np.stdout}\nSTDERR:\n{p_np.stderr}"
    assert "[forge:driver] NO_PROGRESS PARALLEL_BATCH" in p_np.stdout
    coord_np = _read_origin_coord(repo_np)
    assert coord_np["leases"] == {}, f"Leases not released after NO_PROGRESS: {coord_np['leases']}"
    leftover_np = list((repo_np / ".tmp").glob("wt-worker-*")) if (repo_np / ".tmp").is_dir() else []
    assert leftover_np == [], f"Leftover worktrees: {leftover_np}"

    # Case 2: direct TASKS.yaml tampering & direct commit without FORGE_RESULT_FILE -> rejected + lease released
    repo_tamp, _ = _seed_parallel_repo(tmp_path, name="tamper_case")
    tamper_script = tmp_path / "tamper_worker.py"
    tamper_script.write_text(
        r'''#!/usr/bin/env python3
import os, subprocess
from pathlib import Path

gid = os.environ["FORGE_GOAL_ID"]
wt = Path(os.environ["FORGE_WORKTREE_DIR"])
tp = wt / ".agents" / "goals" / gid / "TASKS.yaml"
tp.write_text(tp.read_text(encoding="utf-8").replace("status: TODO", "status: DONE", 1), encoding="utf-8")
subprocess.run(["git", "-C", str(wt), "add", "-A"], check=True)
subprocess.run(["git", "-C", str(wt), "commit", "-m", "rogue direct commit"], check=True)
''',
        encoding="utf-8",
    )
    tamper_script.chmod(0o755)
    env_tamp = dict(os.environ)
    env_tamp["FORGE_HARNESS_CMD"] = f"{sys.executable} {tamper_script}"
    p_tamp = subprocess.run(
        [
            "sh",
            str(repo_tamp / ".agents/scripts/forge-loop.sh"),
            "--parallel",
            "--max-workers",
            "2",
            "--max-rounds",
            "1",
            "--sleep",
            "0",
            "--owner",
            "u6m2-tamper",
        ],
        cwd=repo_tamp,
        env=env_tamp,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_tamp.returncode != 0, f"Tampered parallel batch must fail:\nSTDOUT:\n{p_tamp.stdout}\nSTDERR:\n{p_tamp.stderr}"
    assert "[forge:driver] HARNESS_FAILED PARALLEL_BATCH" in p_tamp.stdout
    coord_tamp = _read_origin_coord(repo_tamp)
    assert coord_tamp["leases"] == {}, f"Leases not released after tampering: {coord_tamp['leases']}"
    # TASKS.yaml on origin must still be TODO (never bypassed to DONE)
    for gid in ("G1",):
        raw_t = _git(repo_tamp, "show", f"FETCH_HEAD:.agents/goals/{gid}/TASKS.yaml").stdout
        assert "status: TODO" in raw_t
        assert "status: DONE" not in raw_t


# contract: U6M2-C1
def test_u6m2_c1_parallel_trusted_implement_and_independent_review_cycle(tmp_path: Path) -> None:
    """Trusted parallel IMPLEMENT -> IN_REVIEW and independent REVIEW -> DONE preserving BOTH workers without re-invoking implementers."""
    repo, _ = _seed_parallel_repo(tmp_path, name="trusted_cycle")
    calls_log = tmp_path / "worker_calls.jsonl"
    worker_script = tmp_path / "trusted_worker.py"
    worker_script.write_text(
        r'''#!/usr/bin/env python3
import json, os
from pathlib import Path

assert os.environ.get("FORGE_DRIVER_MANAGED") == "1"
gid = os.environ["FORGE_GOAL_ID"]
tid = os.environ["FORGE_TASK_ID"]
mode = os.environ["FORGE_MODE"].upper()
owner = os.environ["FORGE_OWNER"]
epoch = int(os.environ["FORGE_CLAIMED_EPOCH"])
base_sha = os.environ["FORGE_EXPECTED_BASE"]
wt = Path(os.environ["FORGE_WORKTREE_DIR"])
rf = Path(os.environ["FORGE_RESULT_FILE"])
log_p = Path(os.environ["TEST_CALLS_LOG"])
with log_p.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"mode": mode, "gid": gid, "tid": tid, "owner": owner}) + "\n")

if mode == "IMPLEMENT":
    if tid == "T1":
        (wt / "src/a.py").write_text("VAL_A = 5401\n", encoding="utf-8")
    else:
        (wt / "src/b.py").write_text("VAL_B = 5402\n", encoding="utf-8")
    payload = {
        "delivery_type": "implement",
        "task_id": tid,
        "owner": owner,
        "epoch": epoch,
        "base_sha": base_sha,
        "verdict": "READY_FOR_REVIEW",
        "summary": f"implemented {gid}/{tid}",
    }
elif mode == "REVIEW":
    payload = {
        "delivery_type": "review",
        "task_id": tid,
        "owner": owner,
        "epoch": epoch,
        "base_sha": base_sha,
        "verdict": "APPROVE",
        "findings": [],
        "required_obligations_passed": True,
        "summary": f"approved {gid}/{tid}",
    }
else:
    raise RuntimeError(f"Unexpected mode: {mode}")

rf.parent.mkdir(parents=True, exist_ok=True)
rf.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
''',
        encoding="utf-8",
    )
    worker_script.chmod(0o755)
    env = dict(os.environ)
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {worker_script}"
    env["TEST_CALLS_LOG"] = str(calls_log)

    # Round 1: both independent IMPLEMENT workers land -> IN_REVIEW (T2 re-verified on T1's new base without re-running implementer)
    p1 = subprocess.run(
        [
            "sh",
            str(repo / ".agents/scripts/forge-loop.sh"),
            "--parallel",
            "--max-workers",
            "2",
            "--max-rounds",
            "1",
            "--sleep",
            "0",
            "--owner",
            "u6m2-driver",
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p1.returncode == 0, f"Round 1 failed:\nSTDOUT:\n{p1.stdout}\nSTDERR:\n{p1.stderr}"
    assert "PARALLEL_BATCH_DONE ok=2 fail=0" in p1.stdout, p1.stdout
    assert "ok=2 fail=0 spawned_workers=2" in p1.stdout, p1.stdout
    assert "PARALLEL_REVERIFY_INTEGRATED unit=G1/T2" in p1.stdout, p1.stdout

    t_txt = (repo / ".agents/goals/G1/TASKS.yaml").read_text(encoding="utf-8")
    assert t_txt.count("status: IN_REVIEW") == 2, t_txt
    assert "status: DONE" not in t_txt
    for tid in ("T1", "T2"):
        rec_p = repo / ".agents/goals/G1/evidence" / f"verify-{tid}.json"
        assert rec_p.is_file(), f"Missing verify receipt for G1/{tid}"
        rec = json.loads(rec_p.read_text(encoding="utf-8"))
        assert rec["exit_code"] == 0
        assert rec["execution_source"] == "proto.run-verify"
    assert (repo / "src/a.py").read_text(encoding="utf-8").strip() == "VAL_A = 5401"
    assert (repo / "src/b.py").read_text(encoding="utf-8").strip() == "VAL_B = 5402"
    r1_calls = [json.loads(ln) for ln in calls_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(r1_calls) == 2, f"Expected exactly 2 implementer calls, got {r1_calls}"
    assert {(c["mode"], c["gid"], c["tid"]) for c in r1_calls} == {
        ("IMPLEMENT", "G1", "T1"),
        ("IMPLEMENT", "G1", "T2"),
    }
    coord_r1 = _read_origin_coord(repo)
    active_r1 = {k: v for k, v in (coord_r1.get("leases") or {}).items() if v.get("state") == "ACTIVE"}
    assert active_r1 == {}, f"Dangling active leases after Round 1: {active_r1}"
    leftover_r1 = list((repo / ".tmp").glob("wt-worker-*")) if (repo / ".tmp").is_dir() else []
    assert leftover_r1 == [], f"Leftover worktrees after Round 1: {leftover_r1}"

    # Round 2: both independent REVIEW workers land -> DONE with valid receipts
    p2 = subprocess.run(
        [
            "sh",
            str(repo / ".agents/scripts/forge-loop.sh"),
            "--parallel",
            "--max-workers",
            "2",
            "--max-rounds",
            "1",
            "--sleep",
            "0",
            "--owner",
            "u6m2-driver",
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p2.returncode == 0, f"Round 2 failed:\nSTDOUT:\n{p2.stdout}\nSTDERR:\n{p2.stderr}"
    assert "PARALLEL_BATCH_DONE ok=2 fail=0" in p2.stdout, p2.stdout
    assert "ok=2 fail=0 spawned_workers=2" in p2.stdout, p2.stdout

    t_txt_after = (repo / ".agents/goals/G1/TASKS.yaml").read_text(encoding="utf-8")
    assert t_txt_after.count("status: DONE") == 2, t_txt_after
    prog_lines = [
        json.loads(line)
        for line in (repo / ".agents/goals/G1/PROGRESS.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for tid in ("T1", "T2"):
        tid_entries = [e for e in prog_lines if e.get("task_id") == tid]
        assert [e["action"] for e in tid_entries] == ["implement", "review_pass"], f"Unexpected actions for {tid}: {tid_entries}"
        assert tid_entries[0]["node"] != tid_entries[1]["node"]
    all_calls = [json.loads(ln) for ln in calls_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(all_calls) == 4, f"Expected 2 IMPLEMENT + 2 REVIEW calls total, got {all_calls}"
    assert {(c["mode"], c["gid"], c["tid"]) for c in all_calls[2:]} == {
        ("REVIEW", "G1", "T1"),
        ("REVIEW", "G1", "T2"),
    }
    coord_r2 = _read_origin_coord(repo)
    active_r2 = {k: v for k, v in (coord_r2.get("leases") or {}).items() if v.get("state") == "ACTIVE"}
    assert active_r2 == {}, f"Dangling active leases after Round 2: {active_r2}"
    assert (repo / "src/a.py").read_text(encoding="utf-8").strip() == "VAL_A = 5401"
    assert (repo / "src/b.py").read_text(encoding="utf-8").strip() == "VAL_B = 5402"


# contract: U6M2-C2
def test_u6m2_c2_parallel_timeout_and_release_unit_idempotency(tmp_path: Path) -> None:
    """Parallel harness timeout exits 124 (UNKNOWN_TIMEOUT), releases leases, leaves 0 worktrees; release-unit is idempotent."""
    repo, _ = _seed_parallel_repo(tmp_path, name="timeout_case")
    sleep_script = tmp_path / "sleep_worker.py"
    sleep_script.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n", encoding="utf-8")
    sleep_script.chmod(0o755)
    env = dict(os.environ)
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {sleep_script}"

    p_to = subprocess.run(
        [
            "sh",
            str(repo / ".agents/scripts/forge-loop.sh"),
            "--parallel",
            "--max-workers",
            "2",
            "--max-rounds",
            "1",
            "--timeout",
            "1",
            "--sleep",
            "0",
            "--owner",
            "u6m2-to",
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_to.returncode == 124, f"Expected exit 124 on timeout, got {p_to.returncode}\nSTDOUT:\n{p_to.stdout}\nSTDERR:\n{p_to.stderr}"
    assert "[forge:driver] UNKNOWN_TIMEOUT PARALLEL_BATCH" in p_to.stdout
    coord_after = _read_origin_coord(repo)
    assert coord_after["leases"] == {}, f"Leases not released after timeout: {coord_after['leases']}"
    leftover_wts = list((repo / ".tmp").glob("wt-worker-*")) if (repo / ".tmp").is_dir() else []
    assert leftover_wts == [], f"Leftover worktrees after timeout: {leftover_wts}"

    # Verify release-unit CLI + coordination.release_work_unit idempotency (with remote CAS)
    claim_res = coordination.claim_work_unit(
        repo,
        goal_id="G1",
        task_id="T1",
        owner="u6m2-rel-test",
        remote="origin",
        branch="dev/auto-dev",
    )
    assert claim_res["ok"] is True
    ep = int(claim_res["lease_epoch"])

    # Wrong owner rejected
    bad_rel = coordination.release_work_unit(
        repo,
        goal_id="G1",
        task_id="T1",
        owner="other-owner",
        lease_epoch=ep,
        remote="origin",
        branch="dev/auto-dev",
    )
    assert bad_rel["ok"] is False
    assert bad_rel["code"] == "LEASE_OWNER_MISMATCH"

    # First release succeeds via CLI
    cli_rel1 = subprocess.run(
        [
            sys.executable,
            str(repo / ".agents/scripts/proto.py"),
            "release-unit",
            "--goal-id",
            "G1",
            "--task-id",
            "T1",
            "--owner",
            "u6m2-rel-test",
            "--lease-epoch",
            str(ep),
            "--remote",
            "origin",
            "--branch",
            "dev/auto-dev",
            "--reason",
            "unit_test_recovery",
            "--json",
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_rel1.returncode == 0, cli_rel1.stderr or cli_rel1.stdout
    rel1_data = json.loads(cli_rel1.stdout)
    assert rel1_data["ok"] is True
    assert rel1_data["code"] == "RELEASED"

    # Second release is idempotent (ALREADY_RELEASED)
    rel2_data = coordination.release_work_unit(
        repo,
        goal_id="G1",
        task_id="T1",
        owner="u6m2-rel-test",
        lease_epoch=ep,
        remote="origin",
        branch="dev/auto-dev",
        reason="idempotent_repeat",
    )
    assert rel2_data["ok"] is True
    assert rel2_data["code"] == "ALREADY_RELEASED"
    assert _read_origin_coord(repo)["leases"] == {}


# contract: U6M2-C3
def test_u6m2_c3_v054_version_changelog_docs_immutability_and_controller_sync() -> None:
    """v0.5.4 VERSION/CHANGELOG.md validate cleanly, v0.5 baseline is immutable, and .agents/ matches runtime/."""
    current_ver = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert tuple(int(p) for p in current_ver.split(".")) >= (0, 5, 4), f"Unexpected VERSION: {current_ver}"
    errs = bump_version.validate_repo(REPO_ROOT, expected_tag=f"v{current_ver}")
    assert errs == [], f"bump_version.validate_repo errors: {errs}"

    for doc_rel in ("README.md", "README.zh-CN.md", "docs/ADOPTION-GUIDE.md"):
        txt = (REPO_ROOT / doc_rel).read_text(encoding="utf-8")
        assert f"v{current_ver}" in txt, f"Expected active v{current_ver} reference in {doc_rel}"

    # Immutable v0.5 architecture baseline: 0-line diff from 354ec94
    diff_proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "diff", "354ec94", "--", "docs/research/v0.5-unified-product-architecture.md"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert diff_proc.returncode == 0
    assert diff_proc.stdout.strip() == "", "docs/research/v0.5-unified-product-architecture.md must remain immutable"

    # Byte-for-byte controller sync between runtime/ and .agents/
    for src_rel, dst_rel in (
        ("runtime/scripts/proto.py", ".agents/scripts/proto.py"),
        ("runtime/scripts/forge-loop.sh", ".agents/scripts/forge-loop.sh"),
        ("runtime/scripts/forge_lib/coordination.py", ".agents/scripts/forge_lib/coordination.py"),
        ("runtime/scripts/forge_lib/auto_exec.py", ".agents/scripts/forge_lib/auto_exec.py"),
    ):
        assert (REPO_ROOT / src_rel).read_bytes() == (REPO_ROOT / dst_rel).read_bytes(), (
            f"Controller drift detected between {src_rel} and {dst_rel}"
        )
