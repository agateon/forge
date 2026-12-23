"""Forge v0.5.3 U6M1 Maintenance Closure contract & adversarial tests.

Covers:
- U6M1-C1: forge-loop.sh + proto.py separation of scheduling recommendation vs actual execution,
  real bounded parallel worktree batch across multi-Goal / artifact_deps DAG, and clean serial degradation.
- U6M1-C2: scoped verification_input_digest cross-module static import & shared fixture dependency safety
  (Python AST transitive imports, shared __init__.py/conftest.py, JS/ESM relative imports) vs true disjoint reuse.
- U6M1-C3: convergence of legacy state paths in runtime/TEMPLATES.md & runtime/RELEASE-ACCEPTANCE.md
  and self-hosted controller sync.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))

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


def _init_git_repo_with_origin(tmp_path: Path, name: str = "work") -> tuple[Path, Path]:
    bare = tmp_path / f"{name}_origin.git"
    bare.mkdir(parents=True, exist_ok=True)
    _git(bare, "init", "--bare", "--initial-branch=dev/auto-dev")

    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "--initial-branch=dev/auto-dev")
    _git(repo, "config", "user.name", "Forge U6M1 Test")
    _git(repo, "config", "user.email", "u6m1@forge.local")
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
    return repo, bare


def _commit_and_push(repo: Path, msg: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", msg)
    _git(repo, "push", "-u", "origin", "HEAD:refs/heads/dev/auto-dev")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _seed_multigoal_dag_repo(tmp_path: Path, *, overlapping: bool = False) -> tuple[Path, Path]:
    repo, bare = _init_git_repo_with_origin(tmp_path, name="multigoal_dag")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src/a.py").write_text("VAL_A = 0\n", encoding="utf-8")
    (repo / "src/b.py").write_text("VAL_B = 0\n", encoding="utf-8")
    (repo / "src/c.py").write_text("VAL_C = 0\n", encoding="utf-8")

    g1_dir = repo / ".agents/goals/G1"
    g2_dir = repo / ".agents/goals/G2"
    g1_dir.mkdir(parents=True, exist_ok=True)
    g2_dir.mkdir(parents=True, exist_ok=True)

    (g1_dir / "GOAL.md").write_text("# Goal G1\n\n## Acceptance Clauses\n- **G1-C1**: Core + consumer\n", encoding="utf-8")
    (g2_dir / "GOAL.md").write_text("# Goal G2\n\n## Acceptance Clauses\n- **G2-C1**: Parallel independent\n", encoding="utf-8")

    g1_tasks = """goal_id: G1
tasks:
  - id: T1
    title: Produce core artifact
    status: TODO
    depends_on: []
    write_scope:
      - src/a.py
    verify_cmd: python3 -c "import os; assert os.path.exists('src/a.py')"
  - id: T2
    title: Consume core artifact
    status: TODO
    depends_on: []
    artifact_deps:
      - producer_goal: G1
        producer_task: T1
        artifact_id: art-core
    write_scope:
      - src/c.py
    verify_cmd: python3 -c "import os; assert os.path.exists('src/c.py')"
"""
    g2_scope = "src/a.py" if overlapping else "src/b.py"
    g2_tasks = f"""goal_id: G2
tasks:
  - id: T1
    title: Independent goal task
    status: TODO
    depends_on: []
    write_scope:
      - {g2_scope}
    verify_cmd: python3 -c "import os; assert os.path.exists('{g2_scope}')"
"""
    (g1_dir / "TASKS.yaml").write_text(g1_tasks, encoding="utf-8")
    (g2_dir / "TASKS.yaml").write_text(g2_tasks, encoding="utf-8")

    coord = {
        "schema_version": 1,
        "max_concurrency": 2,
        "fencing_token": 1,
        "plan_revision": 1,
        "active_goals": {
            "G1": {"status": "ACTIVE", "umbrella_ref": None, "goal_dir": ".agents/goals/G1"},
            "G2": {"status": "ACTIVE", "umbrella_ref": None, "goal_dir": ".agents/goals/G2"},
        },
        "leases": {},
        "resources": {},
        "artifacts": {},
        "committed_tx_ids": [],
    }
    (repo / ".agents/coordination.json").write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    _commit_and_push(repo, "seed multigoal dag repo")
    return repo, bare


_PARALLEL_AND_SERIAL_WORKER = r'''#!/usr/bin/env python3
import json
import os
import subprocess
import sys
from pathlib import Path

gid = os.environ.get("FORGE_GOAL_ID", "")
tid = os.environ.get("FORGE_TASK_ID", "")
par_batch = os.environ.get("FORGE_PARALLEL_BATCH", "0")
wt_dir = Path(os.environ.get("FORGE_WORKTREE_DIR") or os.getcwd())
owner = os.environ.get("FORGE_OWNER", "worker")


def git(*args):
    p = subprocess.run(["git", "-C", str(wt_dir), *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"git {args} failed: {p.stderr or p.stdout}")
    return p.stdout.strip()


def run_proto(*pargs):
    pr = subprocess.run(
        [sys.executable, str(wt_dir / ".agents/scripts/proto.py"), *pargs],
        cwd=wt_dir,
        capture_output=True,
        text=True,
    )
    if pr.returncode != 0:
        raise RuntimeError(f"proto {pargs} failed: {pr.stderr or pr.stdout}")
    return pr.stdout


def set_task_status(goal_id, task_id, new_status):
    tp = wt_dir / ".agents" / "goals" / goal_id / "TASKS.yaml"
    lines = tp.read_text(encoding="utf-8").splitlines()
    out = []
    in_target = False
    for line in lines:
        if f"id: {task_id}" in line:
            in_target = True
        elif line.strip().startswith("- id:"):
            in_target = False
        if in_target and line.strip().startswith("status:"):
            indent = line[: len(line) - len(line.lstrip())]
            out.append(f"{indent}status: {new_status}")
            continue
        out.append(line)
    tp.write_text("\n".join(out) + "\n", encoding="utf-8")


if par_batch == "1":
    result_file = Path(os.environ["FORGE_RESULT_FILE"])
    mode = os.environ.get("FORGE_MODE", "IMPLEMENT").upper()
    epoch = int(os.environ["FORGE_CLAIMED_EPOCH"])
    base_sha = os.environ.get("FORGE_EXPECTED_BASE", "")
    if mode == "IMPLEMENT":
        payload = {
            "delivery_type": "implement",
            "task_id": tid,
            "owner": owner,
            "epoch": epoch,
            "base_sha": base_sha,
            "verdict": "READY_FOR_REVIEW",
            "summary": f"implemented {gid}/{tid} via Driver-Worker contract",
        }
        if gid == "G1" and tid == "T1":
            (wt_dir / "src/a.py").write_text("VAL_A = 101\n", encoding="utf-8")
            payload["published_artifacts"] = [
                {"artifact_id": "art-core", "artifact_path": "src/a.py"}
            ]
        elif gid == "G2" and tid == "T1":
            (wt_dir / "src/b.py").write_text("VAL_B = 202\n", encoding="utf-8")
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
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
            "summary": f"independent review approved {gid}/{tid}",
        }
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
else:
    assert gid == "G1" and tid == "T2", f"Unexpected serial unit: {gid}/{tid}"
    run_proto("lock", "--owner", owner, "--task-id", tid)
    git("add", ".agents/coordination.json")
    git("commit", "-m", f"lock({tid})")
    git("push", "origin", "HEAD:refs/heads/dev/auto-dev")
    (wt_dir / "src/c.py").write_text("VAL_C = 303\n", encoding="utf-8")
    set_task_status(gid, tid, "IN_REVIEW")
    run_proto("run-verify", "--task-id", tid)
    epoch = json.loads((wt_dir / ".agents/coordination.json").read_text(encoding="utf-8"))["fencing_token"]
    prog = wt_dir / ".agents/goals" / gid / "PROGRESS.jsonl"
    with prog.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "ts": "2026-12-14T00:00:00Z",
                    "node": owner,
                    "epoch": epoch,
                    "task_id": tid,
                    "action": "implement",
                    "commit": "pending",
                    "verify_exit": 0,
                    "summary": "implemented unlocked T2",
                }
            )
            + "\n"
        )
    run_proto("unlock")
    git("add", "-A")
    git("commit", "-m", f"worker({gid}/{tid}): complete unlocked downstream unit")
    git("push", "origin", "HEAD:refs/heads/dev/auto-dev")
'''

_SERIAL_ONLY_WORKER = r'''#!/usr/bin/env python3
import json
import os
import subprocess
import sys
from pathlib import Path

repo = Path(os.getcwd())
owner = os.environ.get("FORGE_OWNER", "ser-worker")
gid = os.environ.get("FORGE_GOAL_ID", "G1")
tid = os.environ.get("FORGE_TASK_ID", "T1")


def run_proto(*pargs):
    pr = subprocess.run(
        [sys.executable, str(repo / ".agents/scripts/proto.py"), *pargs],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if pr.returncode != 0:
        raise RuntimeError(f"proto {pargs} failed: {pr.stderr or pr.stdout}")


run_proto("lock", "--owner", owner, "--task-id", tid)
subprocess.run(["git", "add", ".agents/coordination.json"], cwd=repo, check=True)
subprocess.run(["git", "commit", "-m", f"lock({tid})"], cwd=repo, check=True)
subprocess.run(["git", "push", "origin", "HEAD:refs/heads/dev/auto-dev"], cwd=repo, check=True)
(repo / "src/a.py").write_text("VAL_A = 999\n", encoding="utf-8")
tp = repo / ".agents/goals" / gid / "TASKS.yaml"
tp.write_text(tp.read_text(encoding="utf-8").replace("status: TODO", "status: IN_REVIEW", 1), encoding="utf-8")
run_proto("run-verify", "--task-id", tid)
epoch = json.loads((repo / ".agents/coordination.json").read_text(encoding="utf-8"))["fencing_token"]
prog = repo / ".agents/goals" / gid / "PROGRESS.jsonl"
prog.write_text(
    json.dumps(
        {
            "ts": "2026-12-14T00:00:00Z",
            "node": owner,
            "epoch": epoch,
            "task_id": tid,
            "action": "implement",
            "commit": "pending",
            "verify_exit": 0,
            "summary": "serial edit",
        }
    )
    + "\n",
    encoding="utf-8",
)
run_proto("unlock")
subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
subprocess.run(["git", "commit", "-m", "serial edit"], cwd=repo, check=True)
subprocess.run(["git", "push", "origin", "HEAD:refs/heads/dev/auto-dev"], cwd=repo, check=True)
'''


# contract: U6M1-C1
def test_u6m1_c1_parallel_worktree_multigoal_dag_and_serial_degradation(tmp_path: Path) -> None:
    """forge-loop.sh runs real parallel worktrees across multi-Goal/artifact_deps DAG and degrades cleanly."""
    repo, _ = _seed_multigoal_dag_repo(tmp_path, overlapping=False)

    # 1. Verify build_dispatch_plan separates execution_recommendation from parallel_candidates and exposes active_goal_id
    plan = proto.build_dispatch_plan(repo, owner="u6m1-coord", capabilities=set())
    assert plan["active_goal_id"] == "G1"
    assert plan["execution_recommendation"]["advisory_only"] is True
    par_cands = plan["parallel_candidates"]
    assert len(par_cands) == 2
    assert {c["unit_key"] for c in par_cands} == {"G1/T1", "G2/T1"}
    assert all(c["unit_key"] != "G1/T2" for c in par_cands)

    # 2. Run forge-loop.sh --parallel --max-workers 2 for 2 rounds:
    #    Round 1: parallel_worktree executes G1/T1 + G2/T1 concurrently in isolated worktrees
    #    Round 2: G1/T2 is unlocked via artifact_deps (art-core) and runs in serial
    harness_script = tmp_path / "u6m1_worker.py"
    harness_script.write_text(_PARALLEL_AND_SERIAL_WORKER, encoding="utf-8")
    harness_script.chmod(0o755)

    env = dict(os.environ)
    env["FORGE_HARNESS_CMD"] = f"{sys.executable} {harness_script}"

    proc = subprocess.run(
        [
            "sh",
            str(repo / ".agents/scripts/forge-loop.sh"),
            "--parallel",
            "--max-workers",
            "2",
            "--max-rounds",
            "3",
            "--sleep",
            "0",
            "--owner",
            "u6m1-driver",
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"forge-loop.sh failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "actual_execution_mode=parallel_worktree" in proc.stdout
    assert "spawned_workers=2" in proc.stdout
    assert "PARALLEL_BATCH_DONE ok=2 fail=0" in proc.stdout
    assert "round=3" in proc.stdout
    assert "task=T2" in proc.stdout
    assert "actual_execution_mode=serial" in proc.stdout

    assert (repo / "src/a.py").read_text(encoding="utf-8").strip() == "VAL_A = 101"
    assert (repo / "src/b.py").read_text(encoding="utf-8").strip() == "VAL_B = 202"
    assert (repo / "src/c.py").read_text(encoding="utf-8").strip() == "VAL_C = 303"
    leftover_wts = list((repo / ".tmp").glob("wt-worker-*")) if (repo / ".tmp").is_dir() else []
    assert leftover_wts == [], f"Leftover worker worktrees not cleaned up: {leftover_wts}"

    # 3. Verify clean degradation to serial under --serial
    repo_ser, _ = _seed_multigoal_dag_repo(tmp_path / "ser_case", overlapping=False)
    ser_worker = tmp_path / "ser_worker.py"
    ser_worker.write_text(_SERIAL_ONLY_WORKER, encoding="utf-8")
    ser_worker.chmod(0o755)
    env_ser = dict(os.environ)
    env_ser["FORGE_HARNESS_CMD"] = f"{sys.executable} {ser_worker}"
    p_ser = subprocess.run(
        [
            "sh",
            str(repo_ser / ".agents/scripts/forge-loop.sh"),
            "--serial",
            "--max-rounds",
            "1",
            "--sleep",
            "0",
        ],
        cwd=repo_ser,
        env=env_ser,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_ser.returncode == 0, f"serial failed:\nSTDOUT:\n{p_ser.stdout}\nSTDERR:\n{p_ser.stderr}"
    assert "actual_execution_mode=serial" in p_ser.stdout
    assert "fallback_reason=forced_serial" in p_ser.stdout

    # 4. Verify clean degradation to serial under overlapping write_scopes
    repo_ov, _ = _seed_multigoal_dag_repo(tmp_path / "ov_case", overlapping=True)
    p_ov = subprocess.run(
        [
            "sh",
            str(repo_ov / ".agents/scripts/forge-loop.sh"),
            "--parallel",
            "--max-workers",
            "2",
            "--max-rounds",
            "1",
            "--sleep",
            "0",
        ],
        cwd=repo_ov,
        env=env_ser,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_ov.returncode == 0, f"overlap failed:\nSTDOUT:\n{p_ov.stdout}\nSTDERR:\n{p_ov.stderr}"
    assert "actual_execution_mode=serial" in p_ov.stdout
    assert "fallback_reason=insufficient_disjoint_candidates" in p_ov.stdout


def _seed_dependency_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo, bare = _init_git_repo_with_origin(tmp_path, name="dep_safety")
    (repo / "pkg").mkdir(parents=True, exist_ok=True)
    (repo / "pkg/__init__.py").write_text("PKG_VERSION = '1.0'\n", encoding="utf-8")
    (repo / "pkg/tax.py").write_text("def tax_rate():\n    return 0.1\n", encoding="utf-8")
    (repo / "pkg/calc.py").write_text("from pkg.tax import tax_rate\ndef total(x):\n    return x * (1 + tax_rate())\n", encoding="utf-8")
    (repo / "pkg/order.py").write_text("from pkg import calc\ndef checkout(x):\n    return calc.total(x)\n", encoding="utf-8")
    (repo / "pkg/independent_a.py").write_text("A = 1\n", encoding="utf-8")
    (repo / "pkg/independent_b.py").write_text("B = 2\n", encoding="utf-8")
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "src/a.mjs").write_text("export const factor = 2;\n", encoding="utf-8")
    (repo / "src/b.mjs").write_text("import { factor } from './a.mjs';\nexport const compute = (x) => x * factor;\n", encoding="utf-8")

    g_dir = repo / ".agents/goals/G1"
    g_dir.mkdir(parents=True, exist_ok=True)
    (g_dir / "GOAL.md").write_text("# Goal G1\n", encoding="utf-8")
    (g_dir / "TASKS.yaml").write_text(
        """goal_id: G1
tasks:
  - id: T1
    title: Edit order
    status: TODO
    write_scope: [pkg/order.py]
  - id: T2
    title: Edit independent_b
    status: TODO
    write_scope: [pkg/independent_b.py]
  - id: T3
    title: Edit b.mjs
    status: TODO
    write_scope: [src/b.mjs]
""",
        encoding="utf-8",
    )
    coord = {
        "schema_version": 1,
        "max_concurrency": 3,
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
    _commit_and_push(repo, "seed dependency repo")
    return repo, bare


# contract: U6M1-C2
def test_u6m1_c2_cross_module_semantic_dependency_hard_block_and_disjoint_reuse(tmp_path: Path) -> None:
    """Disjoint write_scopes with static Python/JS import or shared fixture drift hard-block VERIFICATION_DIGEST_DRIFT."""
    repo, _ = _seed_dependency_repo(tmp_path)
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    deps_py = coordination.extract_static_import_dependencies(repo, base_sha, ["pkg/order.py"])
    assert "pkg/order.py" in deps_py
    assert "pkg/calc.py" in deps_py
    assert "pkg/tax.py" in deps_py
    assert "pkg/__init__.py" in deps_py
    assert "pkg/independent_a.py" not in deps_py

    deps_js = coordination.extract_static_import_dependencies(repo, base_sha, ["src/b.mjs"])
    assert "src/b.mjs" in deps_js
    assert "src/a.mjs" in deps_js

    # 1. Adversarial Python direct cross-module drift (Task A modified pkg/calc.py; Task B scope is pkg/order.py)
    claim1 = coordination.claim_work_unit(repo, goal_id="G1", task_id="T1", owner="worker-b")
    assert claim1["ok"]
    res_block_py = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T1",
        owner="worker-b",
        lease_epoch=claim1["lease_epoch"],
        tx_id="tx-py-direct",
        base_digest="full-digest-old",
        current_digest="full-digest-new",
        sibling_changed_files=["pkg/calc.py"],
        scope_paths=["pkg/order.py"],
        base_scoped_digest="scoped-same",
        current_scoped_digest="scoped-same",
        verified_base_sha=base_sha,
    )
    assert res_block_py["ok"] is False
    assert res_block_py["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert res_block_py["reason"] == "CROSS_MODULE_DEPENDENCY_DRIFT"
    assert res_block_py["cross_module_dependency_drift"] == ["pkg/calc.py"]
    assert res_block_py["verification_reused"] is False
    assert res_block_py["requires_reverify"] is True

    # 2. Adversarial transitive Python import drift (pkg/tax.py imported via pkg/calc.py)
    res_block_trans = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T1",
        owner="worker-b",
        lease_epoch=claim1["lease_epoch"],
        tx_id="tx-py-trans",
        base_digest="full-digest-old",
        current_digest="full-digest-new",
        sibling_changed_files=["pkg/tax.py"],
        scope_paths=["pkg/order.py"],
        base_scoped_digest="scoped-same",
        current_scoped_digest="scoped-same",
        verified_base_sha=base_sha,
    )
    assert res_block_trans["ok"] is False
    assert res_block_trans["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert res_block_trans["cross_module_dependency_drift"] == ["pkg/tax.py"]

    # 3. Positive isolation test: Task A modifies pkg/independent_a.py, Task B scope is pkg/independent_b.py
    claim2 = coordination.claim_work_unit(repo, goal_id="G1", task_id="T2", owner="worker-ind")
    assert claim2["ok"]
    res_allow = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T2",
        owner="worker-ind",
        lease_epoch=claim2["lease_epoch"],
        tx_id="tx-ind-ok",
        base_digest="full-digest-old",
        current_digest="full-digest-new",
        sibling_changed_files=["pkg/independent_a.py"],
        scope_paths=["pkg/independent_b.py"],
        base_scoped_digest="scoped-ind-same",
        current_scoped_digest="scoped-ind-same",
        verified_base_sha=base_sha,
    )
    assert res_allow["ok"] is True
    assert res_allow["verification_reused"] is True
    assert res_allow["verification_reuse"] == "scoped_disjoint"

    # 4. Adversarial JS/ESM relative import drift (src/b.mjs imports ./a.mjs)
    claim3 = coordination.claim_work_unit(repo, goal_id="G1", task_id="T3", owner="worker-js")
    assert claim3["ok"]
    res_block_js = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T3",
        owner="worker-js",
        lease_epoch=claim3["lease_epoch"],
        tx_id="tx-js-direct",
        base_digest="full-digest-old",
        current_digest="full-digest-new",
        sibling_changed_files=["src/a.mjs"],
        scope_paths=["src/b.mjs"],
        base_scoped_digest="scoped-js-same",
        current_scoped_digest="scoped-js-same",
        verified_base_sha=base_sha,
    )
    assert res_block_js["ok"] is False
    assert res_block_js["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert res_block_js["reason"] == "CROSS_MODULE_DEPENDENCY_DRIFT"
    assert res_block_js["cross_module_dependency_drift"] == ["src/a.mjs"]
    assert res_block_js["verification_reused"] is False
    assert res_block_js["requires_reverify"] is True


# contract: U6M1-C2
def test_u6m1_c2_edge_cases_circular_syntax_error_and_non_utf8(tmp_path: Path) -> None:
    """Static dependency analyzer handles circular imports, SyntaxError fallback, and non-UTF8 Git blobs."""
    repo = tmp_path / "edge_repo"
    repo.mkdir()

    def git(*args: str) -> str:
        p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)
        assert p.returncode == 0, f"git {args} failed: {p.stderr}"
        return p.stdout.strip()

    git("init", "-b", "main")
    git("config", "user.name", "Forge Test")
    git("config", "user.email", "forge@example.com")

    (repo / "src").mkdir()
    (repo / "src/__init__.py").write_text("", encoding="utf-8")
    (repo / "src/dep_x.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "src/circ_a.py").write_text("from src import circ_b\n", encoding="utf-8")
    (repo / "src/circ_b.py").write_text("from src import circ_a, dep_x\n", encoding="utf-8")
    (repo / "src/broken_syntax.py").write_text(
        "from src import dep_x\ndef broken(:\n    pass\n",
        encoding="utf-8",
    )
    (repo / "src/non_utf8.py").write_bytes(b"# raw bytes: \xff\xfe\x80\nfrom src import dep_x\nVAL = 1\n")

    git("add", "-A")
    git("commit", "-m", "init edge cases")
    base_sha = git("rev-parse", "HEAD")

    # 1. Circular imports terminate cleanly and transitively reach dep_x
    circ_deps = coordination.extract_static_import_dependencies(repo, base_sha, ["src/circ_a.py"])
    assert "src/circ_b.py" in circ_deps
    assert "src/dep_x.py" in circ_deps

    # 2. SyntaxError file still resolves static import via regex fallback (does not silently bypass)
    syn_deps = coordination.extract_static_import_dependencies(repo, base_sha, ["src/broken_syntax.py"])
    assert "src/dep_x.py" in syn_deps

    # 3. Non-UTF8 Git blob does not crash with UnicodeDecodeError and still resolves static import
    non_utf8_deps = coordination.extract_static_import_dependencies(repo, base_sha, ["src/non_utf8.py"])
    assert "src/dep_x.py" in non_utf8_deps


# contract: U6M1-C3
def test_u6m1_c3_legacy_path_convergence_and_controller_sync() -> None:
    """TEMPLATES.md and RELEASE-ACCEPTANCE.md converge on unified v0.5.3 state paths and stay synced with .agents/."""
    tpl = (REPO_ROOT / "runtime/TEMPLATES.md").read_text(encoding="utf-8")
    ra = (REPO_ROOT / "runtime/RELEASE-ACCEPTANCE.md").read_text(encoding="utf-8")

    assert ".agents/coordination.json" in tpl
    assert ".agents/goals/<goal_id>/HANDOFF.md" in tpl
    assert ".agents/lock.json" not in tpl
    assert ".agents/current/" not in tpl

    assert ".agents/goals/<goal_id>/" in ra
    assert ".agents/goals/<goal_id>/evidence" in ra
    assert ".agents/goals/<goal_id>/TASKS.yaml" in ra
    assert "Keep the two JSON records under .agents/current." not in ra
    assert "Store artifacts below .agents/current/evidence" not in ra
    assert '".agents/current/evidence/first-operation.txt"' not in ra
    assert "`.agents/current/TASKS.yaml`" not in ra
    assert "`.agents/current/evidence/verify-<ID>.json`" not in ra

    for src_rel, dst_rel in (
        ("runtime/scripts/proto.py", ".agents/scripts/proto.py"),
        ("runtime/scripts/forge-loop.sh", ".agents/scripts/forge-loop.sh"),
        ("runtime/scripts/forge_lib/coordination.py", ".agents/scripts/forge_lib/coordination.py"),
        ("runtime/TEMPLATES.md", ".agents/TEMPLATES.md"),
        ("runtime/RELEASE-ACCEPTANCE.md", ".agents/RELEASE-ACCEPTANCE.md"),
    ):
        assert (REPO_ROOT / src_rel).read_bytes() == (REPO_ROOT / dst_rel).read_bytes(), (
            f"Controller drift detected between {src_rel} and {dst_rel}"
        )

    for rel in ("runtime/scripts/proto.py", "runtime/scripts/forge_lib/coordination.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "shell=True" not in src, f"Forbidden shell=True found in {rel}"
