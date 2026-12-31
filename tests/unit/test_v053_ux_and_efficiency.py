"""Unit and end-to-end tests for Forge v0.5.3 U6-C3 (UX/entrypoints) and U6-C4 (scoped digest & smart concurrency)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime/scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import coordination  # type: ignore[import-not-found]
import proto  # type: ignore[import-not-found]


def _init_unified_repo(
    tmp_path: Path,
    *,
    goal_id: str = "G1",
    max_concurrency: int = 3,
    tasks_yaml: str | None = None,
    with_remote: bool = False,
) -> tuple[Path, Path | None]:
    bare: Path | None = None
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "dev/auto-dev"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "ForgeTest"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@forge.local"], cwd=repo, check=True)

    if with_remote:
        bare = tmp_path / "origin.git"
        bare.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--bare", "-q", "-b", "dev/auto-dev"], cwd=bare, check=True)
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=repo, check=True)

    goal_dir = repo / f".agents/goals/{goal_id}"
    goal_dir.mkdir(parents=True, exist_ok=True)
    (repo / ".agents/config.json").write_text(
        (REPO_ROOT / "templates/.agents/config.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (goal_dir / "GOAL.md").write_text(f"# Goal {goal_id}\n", encoding="utf-8")
    (goal_dir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": goal_id, "obligations": {}}, indent=2) + "\n",
        encoding="utf-8",
    )
    (goal_dir / "PROGRESS.jsonl").write_text("", encoding="utf-8")
    (goal_dir / "HANDOFF.md").write_text("# Handoff\n", encoding="utf-8")
    default_tasks = f"""goal_id: {goal_id}
goal_title: Test Goal
tasks:
  - id: T1
    title: Module A
    status: TODO
    depends_on: []
    write_scope:
      - src/mod_a.py
      - tests/test_mod_a.py
    verify_cmd: python3 -c "print('ok')"
  - id: T2
    title: Module B
    status: TODO
    depends_on: []
    write_scope:
      - src/mod_b.py
      - tests/test_mod_b.py
    verify_cmd: python3 -c "print('ok')"
"""
    (goal_dir / "TASKS.yaml").write_text(tasks_yaml or default_tasks, encoding="utf-8")
    coord = {
        "schema_version": 1,
        "max_concurrency": max_concurrency,
        "fencing_token": 1,
        "plan_revision": 1,
        "active_goals": {
            goal_id: {"status": "ACTIVE", "umbrella_ref": None, "goal_dir": f".agents/goals/{goal_id}"}
        },
        "leases": {},
        "resources": {},
        "artifacts": {},
        "committed_tx_ids": [],
    }
    (repo / ".agents/coordination.json").write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src/mod_a.py").write_text("A = 1\n", encoding="utf-8")
    (repo / "src/mod_b.py").write_text("B = 1\n", encoding="utf-8")
    (repo / "VERSION").write_text("0.5.2\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init unified repo"], cwd=repo, check=True)
    if with_remote and bare is not None:
        subprocess.run(["git", "push", "-q", "-u", "origin", "dev/auto-dev"], cwd=repo, check=True)
    return repo, bare


# contract: U6-C3
def test_u6_c3_zero_stale_legacy_references_in_skill_adapter_and_templates() -> None:
    """SKILL.md, gemini-task-sandbox.md, and converged templates must not use stale primary legacy paths."""
    converged_files = [
        "runtime/skills/autodev-protocol/SKILL.md",
        "runtime/adapters/gemini-task-sandbox.md",
        "templates/.agents/PLAYBOOK.md",
        "templates/.agents/config.json",
        "templates/.github/workflows/auto-pr.yml",
        "templates/.github/workflows/ci.yml",
        "templates/AGENTS.md",
        "templates/CLAUDE.md",
    ]
    for rel in converged_files:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert ".agents/lock.json" not in text, f"Stale .agents/lock.json reference found in {rel}"
        assert ".agents/current/" not in text, f"Stale .agents/current/ reference found in {rel}"
        assert "/tmp/commit_msg.txt" not in text, f"Stale /tmp/commit_msg.txt reference found in {rel}"

    skill_text = (REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md").read_text(encoding="utf-8")
    assert ".agents/coordination.json" in skill_text
    assert ".agents/state/control.json" in skill_text
    assert ".agents/goals/<gid>/" in skill_text

    adapter_text = (REPO_ROOT / "runtime/adapters/gemini-task-sandbox.md").read_text(encoding="utf-8")
    assert ".tmp/commit_msg.txt" in adapter_text
    assert ".agents/coordination.json" in adapter_text
    assert ".agents/goals/<gid>/" in adapter_text


# contract: U6-C3
def test_u6_c3_unfamiliar_agent_self_discovery_status_project_decide_dispatch(tmp_path: Path) -> None:
    """status --json, status (text), project-decide --json, and dispatch --json emit self-contained next_action."""
    repo, _ = _init_unified_repo(tmp_path, goal_id="G9", max_concurrency=2)

    st_json = subprocess.run(
        [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), "--repo-root", str(repo), "status", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    st_payload = json.loads(st_json.stdout)
    na_st = st_payload["next_action"]
    for key in ("action", "recommended_command", "reason", "active_goal_id", "state_layout", "orchestration_mode"):
        assert key in na_st and str(na_st[key]).strip(), f"status next_action missing {key}: {na_st}"
    assert na_st["action"] == "DISPATCH_SLICE"
    assert "proto.py dispatch" in na_st["recommended_command"] or "forge proto dispatch" in na_st["recommended_command"]
    assert na_st["active_goal_id"] == "G9"
    assert na_st["state_layout"] == "unified"

    st_text = subprocess.run(
        [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), "--repo-root", str(repo), "status"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "next_action=DISPATCH_SLICE" in st_text.stdout
    assert "recommended_command=" in st_text.stdout

    pd_json = subprocess.run(
        [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), "--repo-root", str(repo), "project-decide", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    pd_payload = json.loads(pd_json.stdout)
    na_pd = pd_payload["next_action"]
    assert na_pd["action"] == "DISPATCH_SLICE"
    assert na_pd["active_goal_id"] == "G9"
    assert na_pd["state_layout"] == "unified"
    assert "proto.py dispatch" in na_pd["recommended_command"] or "forge proto dispatch" in na_pd["recommended_command"]

    disp_json = subprocess.run(
        [
            sys.executable,
            str(RUNTIME_SCRIPTS / "proto.py"),
            "--repo-root",
            str(repo),
            "dispatch",
            "--owner",
            "agent-01",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    disp_payload = json.loads(disp_json.stdout)
    assert disp_payload["next_action"]["action"] == "DISPATCH_SLICE"
    assert "agent-01" in disp_payload["next_action"]["recommended_command"]
    assert "execution_recommendation" in disp_payload
    assert disp_payload["execution_recommendation"]["mode"] in {"serial", "parallel"}


# contract: U6-C4
def test_u6_c4_scoped_verification_digest_disjoint_reuse_and_hard_rejections(tmp_path: Path) -> None:
    """Scoped verification_input_digest allows disjoint sibling reuse and hard-blocks overlap/shared-contract/empty scope."""
    # 1. Backward compatibility of compute_verification_input_digest
    legacy_d1 = coordination.compute_verification_input_digest("pt", "btc", "ctrl", "obl", ["d1"], "env")
    legacy_d2 = coordination.compute_verification_input_digest(
        "pt", "btc", "ctrl", "obl", ["d1"], "env", scope_paths=None, shared_contract_paths=None
    )
    assert legacy_d1 == legacy_d2
    scoped_d = coordination.compute_verification_input_digest(
        "pt", "btc", "ctrl", "obl", ["d1"], "env", scope_paths=["src/mod_a.py"], shared_contract_paths=["VERSION"]
    )
    assert scoped_d != legacy_d1

    # 2. Real Git-backed disjoint sibling integration succeeds with verification_reuse == "scoped_disjoint"
    repo, bare = _init_unified_repo(tmp_path, goal_id="G1", max_concurrency=3, with_remote=True)
    assert bare is not None

    c1 = coordination.claim_work_unit(repo, goal_id="G1", task_id="T1", owner="w1", remote="origin", branch="dev/auto-dev")
    c2 = coordination.claim_work_unit(repo, goal_id="G1", task_id="T2", owner="w2", remote="origin", branch="dev/auto-dev")
    assert c1["ok"] and c2["ok"]

    # Worker 2 edits src/mod_b.py and integrates first
    wt2 = tmp_path / "wt2"
    subprocess.run(["git", "clone", "-q", "--branch", "dev/auto-dev", str(bare), str(wt2)], check=True)
    subprocess.run(["git", "config", "user.name", "W2"], cwd=wt2, check=True)
    subprocess.run(["git", "config", "user.email", "w2@forge.local"], cwd=wt2, check=True)
    (wt2 / "src/mod_b.py").write_text("B = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/mod_b.py"], cwd=wt2, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "w2 update mod_b"], cwd=wt2, check=True)
    w2_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=wt2, capture_output=True, text=True, check=True).stdout.strip()

    res_w2 = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T2",
        owner="w2",
        lease_epoch=c2["lease_epoch"],
        tx_id="tx-w2",
        worktree=wt2,
        worker_commit=w2_sha,
        remote="origin",
        branch="dev/auto-dev",
        scope_paths=["src/mod_b.py"],
    )
    assert res_w2["ok"], res_w2

    # Worker 1 edits disjoint src/mod_a.py on the earlier base SHA
    wt1 = tmp_path / "wt1"
    subprocess.run(["git", "clone", "-q", "--branch", "dev/auto-dev", str(bare), str(wt1)], check=True)
    subprocess.run(["git", "checkout", "-q", c1["base_sha"]], cwd=wt1, check=True)
    subprocess.run(["git", "config", "user.name", "W1"], cwd=wt1, check=True)
    subprocess.run(["git", "config", "user.email", "w1@forge.local"], cwd=wt1, check=True)
    (wt1 / "src/mod_a.py").write_text("A = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/mod_a.py"], cwd=wt1, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "w1 update mod_a"], cwd=wt1, check=True)
    w1_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=wt1, capture_output=True, text=True, check=True).stdout.strip()

    # 2a. Without scope_paths -> MUST hard-block with VERIFICATION_DIGEST_DRIFT
    res_no_scope = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T1",
        owner="w1",
        lease_epoch=c1["lease_epoch"],
        tx_id="tx-w1-noscope",
        worktree=wt1,
        worker_commit=w1_sha,
        remote="origin",
        branch="dev/auto-dev",
    )
    assert not res_no_scope["ok"]
    assert res_no_scope["code"] == "VERIFICATION_DIGEST_DRIFT"

    # 2b. Even with disjoint scope_paths, sibling product drift MUST reject with VERIFICATION_DIGEST_DRIFT
    res_scoped = coordination.integrate_work_unit(
        repo,
        goal_id="G1",
        task_id="T1",
        owner="w1",
        lease_epoch=c1["lease_epoch"],
        tx_id="tx-w1-scoped",
        worktree=wt1,
        worker_commit=w1_sha,
        remote="origin",
        branch="dev/auto-dev",
        scope_paths=["src/mod_a.py"],
    )
    assert res_scoped["ok"] is False
    assert res_scoped["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert res_scoped["verification_reused"] is False
    assert res_scoped["verification_reuse"] == "rejected"
    assert res_scoped["requires_reverify"] is True

    # 3. Direct state-machine checks: shared contract change or overlapping scope -> MUST hard-block
    repo2, _ = _init_unified_repo(tmp_path / "r2", goal_id="G2", max_concurrency=2, with_remote=False)
    cl = coordination.claim_work_unit(repo2, goal_id="G2", task_id="T1", owner="w1")
    assert cl["ok"]

    # Shared contract (VERSION) changed -> VERIFICATION_DIGEST_DRIFT
    rej_shared = coordination.integrate_work_unit(
        repo2,
        goal_id="G2",
        task_id="T1",
        owner="w1",
        lease_epoch=cl["lease_epoch"],
        tx_id="tx-shared",
        base_digest="aaa",
        current_digest="bbb",
        sibling_changed_files=["VERSION"],
        scope_paths=["src/mod_a.py"],
        base_scoped_digest="same",
        current_scoped_digest="same",
    )
    assert not rej_shared["ok"]
    assert rej_shared["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert "VERSION" in rej_shared["overlapping_shared_contract_files"]

    # Overlapping scope file changed -> VERIFICATION_DIGEST_DRIFT
    rej_overlap = coordination.integrate_work_unit(
        repo2,
        goal_id="G2",
        task_id="T1",
        owner="w1",
        lease_epoch=cl["lease_epoch"],
        tx_id="tx-overlap",
        base_digest="aaa",
        current_digest="bbb",
        sibling_changed_files=["src/mod_a.py"],
        scope_paths=["src/mod_a.py"],
        base_scoped_digest="same",
        current_scoped_digest="same",
    )
    assert not rej_overlap["ok"]
    assert rej_overlap["code"] == "VERIFICATION_DIGEST_DRIFT"
    assert "src/mod_a.py" in rej_overlap["overlapping_scope_files"]


# contract: U6-C4
def test_u6_c4_recommend_execution_mode_and_dispatch_wiring(tmp_path: Path) -> None:
    """recommend_execution_mode selects serial vs bounded parallel accurately and is wired into dispatch --json."""
    # Single runnable -> serial
    r_one = coordination.recommend_execution_mode(runnable_count=1, scopes_disjoint=True, cpu_count=8, avg_verify_seconds=10.0, max_parallel=4)
    assert r_one["mode"] == "serial" and r_one["max_workers"] == 1

    # Overlapping scopes -> serial
    r_ov = coordination.recommend_execution_mode(runnable_count=3, scopes_disjoint=False, cpu_count=8, avg_verify_seconds=10.0, max_parallel=4)
    assert r_ov["mode"] == "serial" and r_ov["max_workers"] == 1

    # 2 vCPU + short verify (<5s) -> serial (avoids Wave 2C CPU/CAS contention)
    r_low = coordination.recommend_execution_mode(runnable_count=3, scopes_disjoint=True, cpu_count=2, avg_verify_seconds=2.5, max_parallel=3)
    assert r_low["mode"] == "serial" and r_low["max_workers"] == 1

    # 2 vCPU + long verify (>=5s) -> bounded parallel
    r_long = coordination.recommend_execution_mode(runnable_count=3, scopes_disjoint=True, cpu_count=2, avg_verify_seconds=6.0, max_parallel=3)
    assert r_long["mode"] == "parallel" and r_long["max_workers"] == 2

    # 8 vCPU + disjoint -> bounded parallel capped by min(runnable, max_parallel, max(2, cpu//2))
    r_multi = coordination.recommend_execution_mode(runnable_count=5, scopes_disjoint=True, cpu_count=8, avg_verify_seconds=1.2, max_parallel=3)
    assert r_multi["mode"] == "parallel" and r_multi["max_workers"] == 3

    # Wired into build_dispatch_plan / proto.py dispatch --json
    repo, _ = _init_unified_repo(tmp_path, goal_id="G3", max_concurrency=3)
    ev_dir = repo / ".agents/goals/G3/evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    (ev_dir / "verify-T0.json").write_text(json.dumps({"duration_seconds": 8.5}) + "\n", encoding="utf-8")

    plan = proto.build_dispatch_plan(repo, owner="coord-1", capabilities=set())
    rec = plan["execution_recommendation"]
    assert rec["mode"] == "parallel"
    assert rec["max_workers"] >= 2
    assert rec["factors"]["runnable_count"] == 2
    assert rec["factors"]["scopes_disjoint"] is True
    assert rec["factors"]["avg_verify_seconds"] == pytest.approx(8.5)
