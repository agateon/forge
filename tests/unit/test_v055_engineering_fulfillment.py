"""Contract tests for Forge v0.5.5 (U6M3):
- U6M3-C1: Verification scope, hygiene-receipt anti-substitution & conservative incremental reuse.
- U6M3-C2: Full professional contract delivery, stage-specific duties & parallel forge-loop parity.
- U6M3-C3: Session lifecycle decoupling (bounded same-role continuation vs evaluation independence).
- U6M3-C4: Runtime documentation convergence for v0.5.5.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "templates/install.sh"
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))

from forge_lib import auto_exec  # noqa: E402


def _clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "BASH_ENV"}
    env.update(extra)
    return env


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=True,
    )


def _proto(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(cwd / ".agents/scripts/proto.py"), *args],
        cwd=cwd,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )


def _init_host(tmp_path: Path, name: str, *, with_origin: bool = False) -> Path:
    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Tester")
    _git(host, "config", "user.email", "tester@example.com")
    (host / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (host / "src").mkdir(exist_ok=True)
    (host / "src/__init__.py").write_text("", encoding="utf-8")
    (host / "src/shared.py").write_text("BASE = 1\n", encoding="utf-8")
    (host / "src/a.py").write_text("A = 1\n", encoding="utf-8")
    (host / "src/b.py").write_text("B = 2\n", encoding="utf-8")
    (host / "tests").mkdir(exist_ok=True)
    (host / "tests/test_contracts.py").write_text(
        "# contract: G55-C1\ndef test_c1():\n    assert True\n",
        encoding="utf-8",
    )
    _git(host, "add", ".")
    _git(host, "commit", "-m", "init host")
    _git(host, "checkout", "-b", "dev/auto-dev")

    (host / ".agents/current").mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr

    if with_origin:
        bare = tmp_path / f"{name}-origin.git"
        _git(tmp_path, "init", "--bare", str(bare))
        _git(host, "remote", "add", "origin", str(bare))
        _git(host, "push", "-u", "origin", "dev/auto-dev")
    return host


def _write_release_json(
    host: Path,
    *,
    goal_id: str,
    candidate: str,
    results: dict[str, Any],
    goal_rel: str = ".agents/current",
) -> None:
    rel_path = host / goal_rel / "RELEASE.json"
    rel_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": goal_id,
                "candidate": candidate,
                "results": results,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# U6M3-C1: Verification Scope, Hygiene-Receipt Anti-Substitution & Incremental Reuse
# ---------------------------------------------------------------------------


# contract: U6M3-C1
def test_hygiene_or_meta_verify_cmd_and_subsumes() -> None:
    """is_hygiene_or_meta_verify_cmd and verify_cmd_subsumes accurately distinguish meta vs product commands."""
    assert auto_exec.is_hygiene_or_meta_verify_cmd("python3 .agents/scripts/proto.py check") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd("python3 .agents/scripts/proto.py check --require-release") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd("python3 .agents/scripts/hygiene_check.py --strict-contracts") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(
        "python3 .agents/scripts/proto.py check && python3 .agents/scripts/hygiene_check.py --strict-contracts"
    ) is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(
        "python3 .agents/scripts/proto.py check; python3 .agents/scripts/hygiene_check.py"
    ) is True

    assert auto_exec.is_hygiene_or_meta_verify_cmd("") is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd("pytest -q") is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd("sh scripts/verify.sh") is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd("npm test") is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd("node test.js") is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd("python3 -c 'import sys; sys.exit(0)'") is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd(
        "pytest -q && python3 .agents/scripts/hygiene_check.py --strict-contracts"
    ) is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd(
        "python3 .agents/scripts/proto.py check; python3 -c 'import app; assert app.OK'"
    ) is False

    # verify_cmd_subsumes
    hygiene_only = "python3 .agents/scripts/hygiene_check.py --strict-contracts"
    assert auto_exec.verify_cmd_subsumes(hygiene_only, hygiene_only) is False
    assert auto_exec.verify_cmd_subsumes(hygiene_only, "pytest -q") is False
    assert auto_exec.verify_cmd_subsumes("pytest -q", "pytest -q") is True
    assert auto_exec.verify_cmd_subsumes("  pytest -q  ", "pytest -q") is True
    assert auto_exec.verify_cmd_subsumes("pytest   -q", "pytest -q") is False
    assert auto_exec.verify_cmd_subsumes(
        f"pytest -q && {hygiene_only}",
        "pytest -q",
    ) is False
    assert auto_exec.verify_cmd_subsumes(
        f"python3 -c 'import sys; sys.exit(0)' && {hygiene_only}",
        "python3 -c 'import sys; sys.exit(0)'",
    ) is False
    assert auto_exec.verify_cmd_subsumes(
        f"python3 -c 'import sys; sys.exit(0)' ; {hygiene_only}",
        "python3 -c 'import sys; sys.exit(0)'",
    ) is False
    # Substring match that is NOT an exact segment must return False
    assert auto_exec.verify_cmd_subsumes("pytest -q tests/a.py", "pytest -q") is False


# contract: U6M3-C1
def test_hygiene_only_t998_cannot_relax_stale_task_digest_and_conservative_reuse_works(tmp_path: Path) -> None:
    """Hygiene-only T998 cannot bypass stale digest checks when scoped/dependency files changed, while unchanged scoped tasks reuse conservatively."""
    host = _init_host(tmp_path, "t901-reuse")
    cmd_a = "python3 -c 'import src.a; assert src.a.A >= 1'"
    cmd_b = "python3 -c 'import src.b; assert src.b.B >= 2'"
    hygiene_cmd = "python3 .agents/scripts/hygiene_check.py --strict-contracts"

    spec = {
        "goal_id": "G55",
        "title": "Verification Scope Hardening",
        "clauses": [{"id": "G55-C1", "text": "Product modules A and B pass runtime verification"}],
        "t998_verify_cmd": hygiene_cmd,
        "tasks": [
            {
                "id": "T101",
                "title": "Update module A",
                "write_scope": ["src/a.py"],
                "bdd_criteria": ["Module A exports A >= 1"],
                "verify_cmd": cmd_a,
                "clauses": ["G55-C1"],
            },
            {
                "id": "T102",
                "title": "Update module B",
                "write_scope": ["src/b.py", "src/shared.py"],
                "bdd_criteria": ["Module B exports B >= 2"],
                "verify_cmd": cmd_b,
                "clauses": ["G55-C1"],
            },
        ],
    }
    spec_file = tmp_path / "g55.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    init_res = _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "bootstrap", "--unlock")
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr
    _git(host, "add", ".")
    _git(host, "commit", "-m", "seed G55")

    # 1. T101 edits src/a.py (does NOT import src/b.py or src/shared.py), verifies and commits
    (host / "src/a.py").write_text("A = 10\n", encoding="utf-8")
    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    _git(host, "add", ".")
    _git(host, "commit", "-m", "feat: T101")

    # 2. T102 edits unrelated src/b.py, verifies and commits
    (host / "src/b.py").write_text("B = 20\n", encoding="utf-8")
    assert _proto(host, "run-verify", "--task-id", "T102").returncode == 0
    _git(host, "add", ".")
    _git(host, "commit", "-m", "feat: T102")

    # Mark all tasks DONE and run hygiene-only T998
    tasks_p = host / ".agents/current/TASKS.yaml"
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE"), encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "chore: mark done")
    candidate1 = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    ev_log = host / ".agents/current/evidence/prod-e2e.log"
    ev_log.write_text("product runtime verified\n", encoding="utf-8")
    _write_release_json(
        host,
        goal_id="G55",
        candidate=candidate1,
        results={
            "G55-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": cmd_a,
                "observation": "Modules A and B passed in target environment",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/prod-e2e.log",
                "sha256": _sha256_file(ev_log),
            }
        },
    )

    # W527-C2 removed unsound heuristic incremental reuse (_conservative_incremental_reuse_holds):
    # stale T101 product_tree_digest must be rejected even when only unrelated src/b.py changed.
    chk_reuse = _proto(host, "check", "--require-release")
    assert chk_reuse.returncode != 0, chk_reuse.stdout + chk_reuse.stderr
    assert "T101" in chk_reuse.stdout + chk_reuse.stderr

    # 3. Now make src/a.py statically import src/shared.py, verify T101, then mutate src/shared.py in a later commit!
    (host / "src/a.py").write_text("from src import shared\nA = shared.BASE + 10\n", encoding="utf-8")
    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    _git(host, "add", ".")
    _git(host, "commit", "-m", "feat: T101 imports shared")

    # Mutate src/shared.py (static dependency of src/a.py) WITHOUT re-verifying T101
    (host / "src/shared.py").write_text("BASE = 99\n", encoding="utf-8")
    assert _proto(host, "run-verify", "--task-id", "T102").returncode == 0
    _git(host, "add", ".")
    _git(host, "commit", "-m", "feat: T102 modifies shared dependency")
    candidate2 = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    _write_release_json(
        host,
        goal_id="G55",
        candidate=candidate2,
        results={
            "G55-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": cmd_a,
                "observation": "Modules A and B passed",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/prod-e2e.log",
                "sha256": _sha256_file(ev_log),
            }
        },
    )

    # Hygiene-only T998 MUST NOT relax T101's digest check when static dependency src/shared.py changed!
    chk_drift = _proto(host, "check", "--require-release")
    assert chk_drift.returncode == 1
    assert "stale verification receipt for T101" in (chk_drift.stdout + chk_drift.stderr)

    # 4. If T998 actually subsumes T101's product verify_cmd on candidate2 -> PASS!
    tasks_p.write_text(
        tasks_p.read_text(encoding="utf-8").replace(
            f"verify_cmd: {hygiene_cmd}",
            f"verify_cmd: \"{cmd_a} && {hygiene_cmd}\"",
        ),
        encoding="utf-8",
    )
    _git(host, "add", ".")
    _git(host, "commit", "-m", "chore: T998 subsumes T101 product verify_cmd")
    candidate3 = _git(host, "rev-parse", "HEAD").stdout.strip()
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    _write_release_json(
        host,
        goal_id="G55",
        candidate=candidate3,
        results={
            "G55-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": cmd_a,
                "observation": "Modules A and B passed",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/prod-e2e.log",
                "sha256": _sha256_file(ev_log),
            }
        },
    )
    chk_subsumed = _proto(host, "check", "--require-release")
    assert chk_subsumed.returncode != 0, chk_subsumed.stdout + chk_subsumed.stderr
    assert "stale verification receipt for T101" in (chk_subsumed.stdout + chk_subsumed.stderr)


# contract: U6M3-C1
def test_release_json_blocks_hygiene_only_receipt_substitution(tmp_path: Path) -> None:
    """REQUIRED TARGET product obligations reject hygiene/meta-only verify-*.json artifacts unless backed by non-hygiene supporting receipt or strictly hygiene-only obligation."""
    host = _init_host(tmp_path, "t901-hygiene-sub")
    cmd_a = "python3 -c 'import src.a; assert src.a.A == 1'"
    hygiene_cmd = "python3 .agents/scripts/hygiene_check.py --strict-contracts"

    spec = {
        "goal_id": "G55",
        "title": "Hygiene Substitution Guard",
        "clauses": [{"id": "G55-C1", "text": "Product runtime passes end-to-end tests"}],
        "t998_verify_cmd": hygiene_cmd,
        "tasks": [
            {
                "id": "T101",
                "title": "Verify product module",
                "write_scope": ["src/a.py"],
                "bdd_criteria": ["Module A passes"],
                "verify_cmd": cmd_a,
                "clauses": ["G55-C1"],
            }
        ],
    }
    spec_file = tmp_path / "g55_sub.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "bootstrap", "--unlock").returncode == 0
    tasks_p = host / ".agents/current/TASKS.yaml"
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE"), encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "complete tasks")
    candidate = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    r998 = host / ".agents/current/evidence/verify-T998.json"

    # 1. Point REQUIRED TARGET product obligation directly to hygiene-only verify-T998.json -> REJECTED
    _write_release_json(
        host,
        goal_id="G55",
        candidate=candidate,
        results={
            "G55-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Hygiene passed",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T998.json",
                "sha256": _sha256_file(r998),
            }
        },
    )
    chk_bad = _proto(host, "check", "--require-release")
    assert chk_bad.returncode == 1
    assert "hygiene/meta-only verify receipt" in (chk_bad.stdout + chk_bad.stderr)

    # 2. Providing non-hygiene supporting_artifacts verify-T101.json -> ALLOWED
    _write_release_json(
        host,
        goal_id="G55",
        candidate=candidate,
        results={
            "G55-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Hygiene and product verify passed",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T998.json",
                "sha256": _sha256_file(r998),
                "supporting_artifacts": [".agents/current/evidence/verify-T101.json"],
            }
        },
    )
    chk_supp = _proto(host, "check", "--require-release")
    assert chk_supp.returncode == 0, chk_supp.stdout + chk_supp.stderr

    # 3. Obligation with structured verification_scope="hygiene" -> ALLOWED (no keyword heuristics)
    acc_p = host / ".agents/current/ACCEPTANCE.json"
    acc = json.loads(acc_p.read_text(encoding="utf-8"))
    acc["obligations"]["G55-C1"]["criterion"] = "Repository hygiene and protocol contract markers remain clean"
    acc["obligations"]["G55-C1"]["verification_scope"] = "hygiene"
    acc_p.write_text(json.dumps(acc, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".agents/current/ACCEPTANCE.json")
    _git(host, "commit", "-m", "chore: hygiene-only criterion")
    candidate_hyg = _git(host, "rev-parse", "HEAD").stdout.strip()
    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    _write_release_json(
        host,
        goal_id="G55",
        candidate=candidate_hyg,
        results={
            "G55-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Hygiene passed",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T998.json",
                "sha256": _sha256_file(r998),
            }
        },
    )
    chk_hyg_ok = _proto(host, "check", "--require-release")
    assert chk_hyg_ok.returncode == 0, chk_hyg_ok.stdout + chk_hyg_ok.stderr


# contract: U6M3-C1
def test_init_goal_t998_default_verify_cmd(tmp_path: Path) -> None:
    """init-goal sets T998 verify_cmd from spec.t998_verify_cmd, common product verify_cmd + hygiene, or hygiene fallback."""
    hygiene = "python3 .agents/scripts/hygiene_check.py --strict-contracts"

    # Case 1: Single common product verify_cmd across functional tasks
    h1 = _init_host(tmp_path, "init-common")
    s1 = tmp_path / "s1.json"
    s1.write_text(
        json.dumps(
            {
                "goal_id": "G55",
                "title": "Common Cmd",
                "clauses": [{"id": "G55-C1", "text": "Clause 1"}],
                "tasks": [
                    {"id": "T101", "title": "A", "verify_cmd": "pytest -q"},
                    {"id": "T102", "title": "B", "verify_cmd": "pytest -q"},
                ],
            }
        ),
        encoding="utf-8",
    )
    assert _proto(h1, "init-goal", "--from-json", str(s1), "--acceptance-mode", "none", "--unlock").returncode == 0
    t1_txt = (h1 / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert f"pytest -q && {hygiene}" in t1_txt

    # Case 2: Explicit t998_verify_cmd in spec
    h2 = _init_host(tmp_path, "init-explicit")
    s2 = tmp_path / "s2.json"
    s2.write_text(
        json.dumps(
            {
                "goal_id": "G55",
                "title": "Explicit Cmd",
                "clauses": [{"id": "G55-C1", "text": "Clause 1"}],
                "t998_verify_cmd": "sh scripts/full-verify.sh",
                "tasks": [{"id": "T101", "title": "A", "verify_cmd": "pytest -q"}],
            }
        ),
        encoding="utf-8",
    )
    assert _proto(h2, "init-goal", "--from-json", str(s2), "--acceptance-mode", "none", "--unlock").returncode == 0
    t2_txt = (h2 / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert "sh scripts/full-verify.sh" in t2_txt

    # Case 3: Divergent product verify_cmds -> fallback to hygiene_check.py --strict-contracts
    h3 = _init_host(tmp_path, "init-divergent")
    s3 = tmp_path / "s3.json"
    s3.write_text(
        json.dumps(
            {
                "goal_id": "G55",
                "title": "Divergent Cmds",
                "clauses": [{"id": "G55-C1", "text": "Clause 1"}],
                "tasks": [
                    {"id": "T101", "title": "A", "verify_cmd": "pytest -q tests/a.py"},
                    {"id": "T102", "title": "B", "verify_cmd": "pytest -q tests/b.py"},
                ],
            }
        ),
        encoding="utf-8",
    )
    assert _proto(h3, "init-goal", "--from-json", str(s3), "--acceptance-mode", "none", "--unlock").returncode == 0
    t3_txt = (h3 / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert f"verify_cmd: {hygiene}" in t3_txt


# ---------------------------------------------------------------------------
# U6M3-C2: Full Professional Contract Delivery & Stage-Specific Duties
# ---------------------------------------------------------------------------


# contract: U6M3-C2
def test_stage_roles_obligations_and_full_worker_prompt(tmp_path: Path) -> None:
    """dispatch renders full non-truncated quality_obligations, stage_obligations, goal_context, verify_cmd, and session_policy."""
    assert auto_exec.resolve_stage_role("DISPATCH", "EXECUTE_SLICE", "IMPLEMENT", "T001") == "kickoff_review"
    assert auto_exec.resolve_stage_role("DISPATCH", "EXECUTE_SLICE", "IMPLEMENT", "T101") == "implement"
    assert auto_exec.resolve_stage_role("DISPATCH", "EXECUTE_SLICE", "REWORK", "T101") == "rework"
    assert auto_exec.resolve_stage_role("DISPATCH", "EXECUTE_SLICE", "REVIEW", "T101") == "review"
    assert auto_exec.resolve_stage_role("DISPATCH", "EXECUTE_SLICE", "IMPLEMENT", "T998") == "convergence_audit"
    assert auto_exec.resolve_stage_role("DISPATCH", "EXECUTE_SLICE", "IMPLEMENT", "T999") == "release_acceptance"
    assert auto_exec.resolve_stage_role("DISPATCH", "RELEASE_OR_RECOVER", "", "") == "release_acceptance"
    assert auto_exec.resolve_stage_role("DISPATCH", "TRIAGE_AND_INIT_GOAL", "", "") == "project_coordinator"
    assert auto_exec.resolve_stage_role("STOP", "WAIT_FOR_WORK", "", "") == "none"

    for stage_key in ("kickoff_review", "implement", "rework", "review", "convergence_audit", "release_acceptance", "project_coordinator"):
        assert len(auto_exec.STAGE_OBLIGATIONS[stage_key]) >= 1
    assert auto_exec.STAGE_OBLIGATIONS["none"] == ()

    host = _init_host(tmp_path, "t902-dispatch")
    spec = {
        "goal_id": "G55",
        "title": "Full Contract Delivery Goal",
        "anti_goals": ["No simulated shortcuts", "No cognitive engine bloat"],
        "clauses": [{"id": "G55-C1", "text": "Deliver full contract to workers"}],
        "tasks": [
            {
                "id": "T101",
                "title": "Implement core module",
                "write_scope": ["src/a.py"],
                "bdd_criteria": ["Exports A"],
                "verify_cmd": "python3 -c 'import src.a; assert src.a.A == 1'",
                "clauses": ["G55-C1"],
            }
        ],
    }
    spec_file = tmp_path / "g55_disp.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "none", "--unlock").returncode == 0
    tp = host / ".agents/current/TASKS.yaml"
    tp.write_text(tp.read_text(encoding="utf-8").replace("    status: TODO\n", "    status: DONE\n", 1), encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "seed dispatch test")

    disp = _proto(host, "dispatch", "--owner", "coord", "--adapter", "local-cli", "--json")
    assert disp.returncode == 0, disp.stdout + disp.stderr
    payload = json.loads(disp.stdout)
    ec = payload["execution_contract"]
    wp = payload["worker_prompt"]

    assert ec["stage_role"] == "implement"
    assert ec["stage_obligations"] == list(auto_exec.STAGE_OBLIGATIONS["implement"])
    assert "Full Contract Delivery Goal" in ec["goal_context"]["title"]
    assert "No simulated shortcuts" in ec["goal_context"]["anti_goals"]

    # Full quality_obligations text must be present in worker_prompt (NOT truncated at ':')
    for q in ec["quality_obligations"]:
        assert q in wp
    for s_ob in ec["stage_obligations"]:
        assert s_ob in wp
    assert "(full terms in `execution_contract.quality_obligations`)" not in wp
    assert "- Goal: " in wp and "Full Contract Delivery Goal" in wp
    assert "- Anti-goals: " in wp and "No simulated shortcuts" in wp
    assert "- Verify cmd: python3 -c 'import src.a; assert src.a.A == 1'" in wp
    assert "- Stage (implement):" in wp
    assert "- Session policy:" in wp
    assert ".agents/PROTOCOL.md" not in wp


# contract: U6M3-C2
def test_forge_loop_serial_and_parallel_contract_delivery(tmp_path: Path) -> None:
    """forge-loop.sh writes FORGE_EXECUTION_CONTRACT_FILE in both serial and parallel modes and delivers full contracts to parallel workers."""
    # 1. Serial mode check
    h_ser = _init_host(tmp_path, "loop-serial")
    s_ser = tmp_path / "s_ser.json"
    s_ser.write_text(
        json.dumps(
            {
                "goal_id": "G55",
                "title": "Serial Contract Loop",
                "anti_goals": ["No shortcuts"],
                "clauses": [{"id": "G55-C1", "text": "Serial contract delivery"}],
                "tasks": [
                    {
                        "id": "T101",
                        "title": "Serial task",
                        "write_scope": ["src/a.py"],
                        "bdd_criteria": ["A updated"],
                        "verify_cmd": "python3 -c 'import src.a; assert src.a.A == 2'",
                        "clauses": ["G55-C1"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert _proto(h_ser, "init-goal", "--from-json", str(s_ser), "--acceptance-mode", "none", "--unlock").returncode == 0
    tp = h_ser / ".agents/current/TASKS.yaml"
    tp.write_text(tp.read_text(encoding="utf-8").replace("    status: TODO\n", "    status: DONE\n", 1), encoding="utf-8")
    _git(h_ser, "add", ".")
    _git(h_ser, "commit", "-m", "seed serial")

    ser_capture = tmp_path / "serial_capture.json"
    ser_harness = tmp_path / "serial_harness.py"
    ser_harness.write_text(
        "import json, os\n"
        "from pathlib import Path\n"
        "cf = Path(os.environ['FORGE_EXECUTION_CONTRACT_FILE'])\n"
        "assert cf.is_file(), 'FORGE_EXECUTION_CONTRACT_FILE missing'\n"
        "ec_file = json.loads(cf.read_text(encoding='utf-8'))\n"
        "ec_env = json.loads(os.environ['FORGE_EXECUTION_CONTRACT'])\n"
        "assert ec_file == ec_env\n"
        f"Path({str(ser_capture)!r}).write_text(json.dumps({{'contract': ec_file, 'prompt': os.environ['FORGE_PROMPT']}}), encoding='utf-8')\n"
        "Path('src/a.py').write_text('A = 2\\n', encoding='utf-8')\n"
        "Path(os.environ['FORGE_RESULT_FILE']).write_text(json.dumps({\n"
        "  'schema_version': 1, 'delivery_type': 'implement', 'verdict': 'READY_FOR_REVIEW',\n"
        "  'task_id': os.environ['FORGE_TASK_ID'], 'owner': os.environ['FORGE_OWNER'],\n"
        "  'epoch': int(os.environ['FORGE_CLAIMED_EPOCH']), 'summary': 'Updated A=2'\n"
        "}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    run_ser = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--serial", "--once", "--sleep", "0", "--owner", "ser-node"],
        cwd=h_ser,
        env=_clean_env(FORGE_HARNESS_CMD=f"{sys.executable} {ser_harness}"),
        capture_output=True,
        text=True,
    )
    assert run_ser.returncode == 0, run_ser.stdout + run_ser.stderr
    ser_data = json.loads(ser_capture.read_text(encoding="utf-8"))
    assert ser_data["contract"]["stage_role"] == "implement"
    assert ser_data["contract"]["session_policy"]["session_reuse_allowed"] is True
    assert "Serial Contract Loop" in ser_data["prompt"]

    # 2. Parallel mode check (unified state + origin + 2 disjoint tasks)
    h_par = _init_host(tmp_path, "loop-parallel", with_origin=True)
    s_par = tmp_path / "s_par.json"
    s_par.write_text(
        json.dumps(
            {
                "goal_id": "G55",
                "title": "Parallel Contract Loop",
                "anti_goals": ["Keep scopes disjoint"],
                "clauses": [{"id": "G55-C1", "text": "Parallel contract delivery"}],
                "tasks": [
                    {
                        "id": "T101",
                        "title": "Parallel task A",
                        "write_scope": ["src/a.py"],
                        "bdd_criteria": ["A updated to 3"],
                        "verify_cmd": "python3 -c 'import src.a; assert src.a.A == 3'",
                        "clauses": ["G55-C1"],
                    },
                    {
                        "id": "T102",
                        "title": "Parallel task B",
                        "write_scope": ["src/b.py"],
                        "bdd_criteria": ["B updated to 4"],
                        "verify_cmd": "python3 -c 'import src.b; assert src.b.B == 4'",
                        "clauses": ["G55-C1"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    assert _proto(h_par, "init-goal", "--from-json", str(s_par), "--acceptance-mode", "none", "--unlock").returncode == 0
    assert _proto(h_par, "migrate-v05").returncode == 0
    # Allow max_concurrency=2 in coordination.json and mark T000 DONE
    coord_p = h_par / ".agents/coordination.json"
    cdoc = json.loads(coord_p.read_text(encoding="utf-8"))
    cdoc["max_concurrency"] = 2
    coord_p.write_text(json.dumps(cdoc, indent=2) + "\n", encoding="utf-8")
    tp_par = h_par / ".agents/goals/G55/TASKS.yaml"
    tp_par.write_text(tp_par.read_text(encoding="utf-8").replace("    status: TODO\n", "    status: DONE\n", 1), encoding="utf-8")
    _git(h_par, "add", ".")
    _git(h_par, "commit", "-m", "seed parallel unified G55")
    _git(h_par, "push", "origin", "dev/auto-dev")

    par_cap_dir = tmp_path / "par_captures"
    par_cap_dir.mkdir(exist_ok=True)
    par_harness = tmp_path / "par_harness.py"
    par_harness.write_text(
        "import json, os\n"
        "from pathlib import Path\n"
        "tid = os.environ['FORGE_TASK_ID']\n"
        "cf = Path(os.environ['FORGE_EXECUTION_CONTRACT_FILE'])\n"
        "assert cf.is_file(), f'missing contract file for {tid}'\n"
        "ec = json.loads(cf.read_text(encoding='utf-8'))\n"
        "assert ec == json.loads(os.environ['FORGE_EXECUTION_CONTRACT'])\n"
        f"(Path({str(par_cap_dir)!r}) / f'{{tid}}.json').write_text(json.dumps({{'contract': ec, 'prompt': os.environ['FORGE_PROMPT']}}), encoding='utf-8')\n"
        "if tid == 'T101':\n"
        "    Path('src/a.py').write_text('A = 3\\n', encoding='utf-8')\n"
        "else:\n"
        "    Path('src/b.py').write_text('B = 4\\n', encoding='utf-8')\n"
        "Path(os.environ['FORGE_RESULT_FILE']).write_text(json.dumps({\n"
        "  'schema_version': 1, 'delivery_type': 'implement', 'verdict': 'READY_FOR_REVIEW',\n"
        "  'task_id': tid, 'owner': os.environ['FORGE_OWNER'],\n"
        "  'epoch': int(os.environ['FORGE_CLAIMED_EPOCH']), 'summary': f'Completed {tid}'\n"
        "}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    run_par = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--parallel", "--max-workers", "2", "--once", "--sleep", "0", "--owner", "par-node"],
        cwd=h_par,
        env=_clean_env(FORGE_HARNESS_CMD=f"{sys.executable} {par_harness}"),
        capture_output=True,
        text=True,
    )
    assert run_par.returncode == 0, run_par.stdout + run_par.stderr
    for tid in ("T101", "T102"):
        cap = json.loads((par_cap_dir / f"{tid}.json").read_text(encoding="utf-8"))
        ec = cap["contract"]
        wp = cap["prompt"]
        assert ec["task_id"] == tid
        assert ec["stage_role"] == "implement"
        assert ec["stage_obligations"] == list(auto_exec.STAGE_OBLIGATIONS["implement"])
        assert "Parallel Contract Loop" in ec["goal_context"]["title"]
        assert "Keep scopes disjoint" in ec["goal_context"]["anti_goals"]
        assert ec["session_policy"]["session_reuse_allowed"] is True
        assert "- Goal:" in wp and "Parallel Contract Loop" in wp
        assert "- Anti-goals:" in wp and "Keep scopes disjoint" in wp
        assert "- Verify cmd:" in wp
        assert "- Stage (implement):" in wp
        assert "- Session policy:" in wp
        for q in ec["quality_obligations"]:
            assert q in wp


# ---------------------------------------------------------------------------
# U6M3-C3 & U6M3-C4: Session Lifecycle Decoupling & Runtime Docs Convergence
# ---------------------------------------------------------------------------


# contract: U6M3-C3
def test_session_policy_continuity_vs_strict_evaluation_independence() -> None:
    """Routine IMPLEMENT/REWORK allows bounded same-role session reuse; T001/REVIEW/T998/T999 require fresh independent sessions."""
    for mode in ("IMPLEMENT", "REWORK"):
        sp = auto_exec.build_session_policy("DISPATCH", "EXECUTE_SLICE", mode, "T101")
        assert sp["session_reuse_allowed"] is True
        assert sp["requires_fresh_independent_session"] is False
        assert sp["lease_granularity"] == "per_slice"
        assert "Bounded same-role continuation" in sp["continuation_rule"]

    for mode, tid in (
        ("IMPLEMENT", "T001"),
        ("REVIEW", "T101"),
        ("IMPLEMENT", "T998"),
        ("IMPLEMENT", "T999"),
    ):
        sp = auto_exec.build_session_policy("DISPATCH", "EXECUTE_SLICE", mode, tid)
        assert sp["session_reuse_allowed"] is False
        assert sp["requires_fresh_independent_session"] is True
        assert sp["lease_granularity"] == "per_slice"
        assert "fresh independent session" in sp["continuation_rule"]

    sp_rel = auto_exec.build_session_policy("DISPATCH", "RELEASE_OR_RECOVER", "", "")
    assert sp_rel["session_reuse_allowed"] is False
    assert sp_rel["requires_fresh_independent_session"] is False
    assert sp_rel["lease_granularity"] == "per_slice"

    sp_stop = auto_exec.build_session_policy("STOP", "WAIT_FOR_WORK", "", "")
    assert sp_stop["session_reuse_allowed"] is False
    assert sp_stop["requires_fresh_independent_session"] is False
    assert sp_stop["lease_granularity"] == "per_slice"


# contract: U6M3-C4
def test_runtime_docs_converged_for_v055() -> None:
    """Runtime docs document verification scope anti-substitution, full contract delivery, and session_policy decoupling."""
    skill_txt = (REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md").read_text(encoding="utf-8")
    proto_txt = (REPO_ROOT / "runtime/PROTOCOL.md").read_text(encoding="utf-8")
    rel_txt = (REPO_ROOT / "runtime/RELEASE-ACCEPTANCE.md").read_text(encoding="utf-8")
    tpl_txt = (REPO_ROOT / "runtime/TEMPLATES.md").read_text(encoding="utf-8")

    assert "stage_obligations" in skill_txt
    assert "session_policy" in skill_txt
    assert "FORGE_EXECUTION_CONTRACT_FILE" in skill_txt
    assert "host_driver" in skill_txt

    assert "stage_obligations" in proto_txt
    assert "session_policy" in proto_txt
    assert "FORGE_EXECUTION_CONTRACT_FILE" in proto_txt

    assert "hygiene/meta-only" in rel_txt
    assert "extract_static_import_dependencies" in rel_txt
    assert "conclusion sufficiency" in rel_txt

    assert "stage_obligations" in tpl_txt
    assert "session_policy" in tpl_txt
# ---------------------------------------------------------------------------
# P1 Adversarial Review Regression Tests (v0.5.5)
# ---------------------------------------------------------------------------


# contract: U6M3-C1
def test_shell_classification_and_subsumption_hardening() -> None:
    """is_hygiene_or_meta_verify_cmd unwraps subshells/sh -c/no-ops/flags; verify_cmd_subsumes enforces strict &&-only splitting."""
    hygiene = "python3 .agents/scripts/hygiene_check.py --strict-contracts"
    proto_chk = "python3 .agents/scripts/proto.py check"

    # Subshells, sh/bash/dash/zsh -c wrappers, no-op/plumbing prefixes, and Python/proto option-value pairs
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"({hygiene})") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"(({proto_chk}))") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"sh -c '{proto_chk}'") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"bash -ec 'true && {hygiene}'") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"dash -c '{hygiene}'") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"zsh -c '{proto_chk}'") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"true && {hygiene}") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f": && {proto_chk}") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"cd . && {hygiene}") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"echo ok | {hygiene}") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"cat /dev/null | {proto_chk}") is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(
        "python3 -W ignore .agents/scripts/hygiene_check.py --strict-contracts"
    ) is True
    assert auto_exec.is_hygiene_or_meta_verify_cmd(
        "python3 -X utf8 .agents/scripts/proto.py --repo-root /tmp/repo --goal-id G55 check"
    ) is True

    # Real product verification inside wrappers or combined with no-ops must NOT be classified as hygiene-only
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"sh -c 'pytest -q && {hygiene}'") is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd(f"(pytest -q && {hygiene})") is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd("true && pytest -q") is False
    assert auto_exec.is_hygiene_or_meta_verify_cmd("true") is False

    # verify_cmd_subsumes must reject unquoted ;, ||, |, &, and newline in covering_cmd
    assert auto_exec.verify_cmd_subsumes("pytest -q ; true", "pytest -q") is False
    assert auto_exec.verify_cmd_subsumes(f"pytest -q && {hygiene} || true", "pytest -q") is False
    assert auto_exec.verify_cmd_subsumes("pytest -q | cat", "pytest -q") is False
    assert auto_exec.verify_cmd_subsumes("pytest -q & true", "pytest -q") is False
    assert auto_exec.verify_cmd_subsumes(f"pytest -q\n{hygiene}", "pytest -q") is False
    # Compound && commands are NOT subsumed under strict verbatim identity (W527-C2)
    assert auto_exec.verify_cmd_subsumes(
        f"python3 -c 'import sys; sys.exit(0)' && {hygiene}",
        "python3 -c 'import sys; sys.exit(0)'",
    ) is False


# contract: U6M3-C1
def test_supporting_verify_receipt_rejects_escape_symlink_and_unverified_receipts(tmp_path: Path) -> None:
    """supporting_artifacts verify receipts must reside inside ev_dir (no path escape or symlink) and pass candidate-bound validation."""
    host = _init_host(tmp_path, "t901-supp-guard")
    cmd_a = "python3 -c 'import src.a; assert src.a.A >= 1'"
    hygiene_cmd = "python3 .agents/scripts/hygiene_check.py --strict-contracts"

    spec = {
        "goal_id": "G55",
        "title": "Supporting Receipt Guard",
        "clauses": [{"id": "G55-C1", "text": "Product runtime passes end-to-end tests"}],
        "t998_verify_cmd": hygiene_cmd,
        "tasks": [
            {
                "id": "T101",
                "title": "Verify product module",
                "write_scope": ["src/a.py"],
                "bdd_criteria": ["Module A passes"],
                "verify_cmd": cmd_a,
                "clauses": ["G55-C1"],
            }
        ],
    }
    spec_file = tmp_path / "g55_supp.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "bootstrap", "--unlock").returncode == 0
    tasks_p = host / ".agents/current/TASKS.yaml"
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE"), encoding="utf-8")
    # Commit a forged receipt OUTSIDE ev_dir so candidate tree is clean while attacker references it
    forged_sibling = host / ".agents/current/verify-T101.json"
    forged_sibling.write_text(
        json.dumps({"task_id": "T101", "exit_code": 0, "verify_cmd": cmd_a}, indent=2) + "\n",
        encoding="utf-8",
    )
    _git(host, "add", ".")
    _git(host, "commit", "-m", "complete tasks")
    candidate = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    ev_dir = host / ".agents/current/evidence"
    r101 = ev_dir / "verify-T101.json"
    r998 = ev_dir / "verify-T998.json"
    valid_r101_bytes = r101.read_bytes()

    # Copy valid receipt outside the repo for symlink-escape test
    forged_outside = tmp_path / "outside_verify-T101.json"
    forged_outside.write_bytes(valid_r101_bytes)

    def _check_with_supporting(supp: list[str], cand: str) -> subprocess.CompletedProcess[str]:
        _write_release_json(
            host,
            goal_id="G55",
            candidate=cand,
            results={
                "G55-C1": {
                    "execution": "OBSERVED",
                    "verdict": "PASS",
                    "environment": "TARGET",
                    "entrypoint": hygiene_cmd,
                    "observation": "Hygiene and product verify passed",
                    "producer": "impl-1",
                    "verifier": "verifier-1",
                    "artifact": ".agents/current/evidence/verify-T998.json",
                    "sha256": _sha256_file(r998),
                    "supporting_artifacts": supp,
                }
            },
        )
        return _proto(host, "check", "--require-release")

    # 1. Out-of-ev_dir supporting verify receipt -> REJECTED
    res_out = _check_with_supporting([".agents/current/verify-T101.json"], candidate)
    assert res_out.returncode == 1
    assert "hygiene/meta-only verify receipt" in (res_out.stdout + res_out.stderr)

    # 2. Path traversal escaping ev_dir -> REJECTED
    res_trav = _check_with_supporting([".agents/current/evidence/../verify-T101.json"], candidate)
    assert res_trav.returncode == 1
    assert "hygiene/meta-only verify receipt" in (res_trav.stdout + res_trav.stderr)

    # 3. Symlink inside ev_dir pointing outside -> REJECTED
    sym_receipt = ev_dir / "verify-T101.json"
    sym_receipt.unlink()
    sym_receipt.symlink_to(forged_outside)
    res_sym = _check_with_supporting([".agents/current/evidence/verify-T101.json"], candidate)
    assert res_sym.returncode == 1
    assert "hygiene/meta-only verify receipt" in (res_sym.stdout + res_sym.stderr)

    # Restore real verify-T101.json
    sym_receipt.unlink()
    r101.write_bytes(valid_r101_bytes)

    # 4. Supporting receipt with exit_code != 0 -> REJECTED
    bad_rc = json.loads(valid_r101_bytes.decode("utf-8"))
    bad_rc["exit_code"] = 1
    r101.write_text(json.dumps(bad_rc, indent=2) + "\n", encoding="utf-8")
    res_rc = _check_with_supporting([".agents/current/evidence/verify-T101.json"], candidate)
    assert res_rc.returncode == 1
    assert "hygiene/meta-only verify receipt" in (res_rc.stdout + res_rc.stderr)

    # 5. Restore valid receipt, then mutate src/a.py without re-verifying T101 (stale on candidate2) -> REJECTED
    r101.write_bytes(valid_r101_bytes)
    (host / "src/a.py").write_text("A = 42\n", encoding="utf-8")
    _git(host, "add", "src/a.py")
    _git(host, "commit", "-m", "feat: mutate src/a.py without re-verifying T101")
    candidate2 = _git(host, "rev-parse", "HEAD").stdout.strip()
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    res_stale = _check_with_supporting([".agents/current/evidence/verify-T101.json"], candidate2)
    assert res_stale.returncode == 1
    assert "hygiene/meta-only verify receipt" in (res_stale.stdout + res_stale.stderr)

    # 6. Re-verify T101 on candidate2 so receipt is fresh and candidate-bound -> PASSES
    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    res_ok = _check_with_supporting([".agents/current/evidence/verify-T101.json"], candidate2)
    assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr


# contract: U6M3-C2
def test_forge_loop_cleans_up_execution_contract_files_on_all_paths(tmp_path: Path) -> None:
    """FORGE_EXECUTION_CONTRACT_FILE is cleaned up across dry-run, harness failure, and parallel DELIV_RC != 0 (preserving NO_PROGRESS detection)."""
    # 1. Serial dry-run and serial harness failure cleanup
    h_ser = _init_host(tmp_path, "loop-cleanup-ser")
    s_ser = tmp_path / "s_clean_ser.json"
    s_ser.write_text(
        json.dumps(
            {
                "goal_id": "G55",
                "title": "Cleanup Serial",
                "clauses": [{"id": "G55-C1", "text": "Contract files cleaned up"}],
                "tasks": [
                    {
                        "id": "T101",
                        "title": "Serial cleanup task",
                        "write_scope": ["src/a.py"],
                        "bdd_criteria": ["A updated"],
                        "verify_cmd": "python3 -c 'import src.a; assert src.a.A >= 1'",
                        "clauses": ["G55-C1"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert _proto(h_ser, "init-goal", "--from-json", str(s_ser), "--acceptance-mode", "none", "--unlock").returncode == 0
    tp = h_ser / ".agents/current/TASKS.yaml"
    tp.write_text(tp.read_text(encoding="utf-8").replace("    status: TODO\n", "    status: DONE\n", 1), encoding="utf-8")
    _git(h_ser, "add", ".")
    _git(h_ser, "commit", "-m", "seed serial cleanup")

    # 1a. --dry-run must not leave execution-contract-*.json behind
    res_dry = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--serial", "--dry-run", "--once", "--sleep", "0", "--owner", "ser-dry"],
        cwd=h_ser,
        env=_clean_env(FORGE_HARNESS_CMD="true"),
        capture_output=True,
        text=True,
    )
    assert res_dry.returncode == 0, res_dry.stdout + res_dry.stderr
    assert list((h_ser / ".tmp").glob("execution-contract-*.json")) == []

    # 1b. Harness failure (exit 1) must clean up execution-contract-*.json
    fail_harness = tmp_path / "fail_harness.py"
    fail_harness.write_text(
        "import os, sys\n"
        "from pathlib import Path\n"
        "assert Path(os.environ['FORGE_EXECUTION_CONTRACT_FILE']).is_file()\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    res_fail = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--driver-managed", "--serial", "--once", "--sleep", "0", "--owner", "ser-fail"],
        cwd=h_ser,
        env=_clean_env(FORGE_HARNESS_CMD=f"{sys.executable} {fail_harness}"),
        capture_output=True,
        text=True,
    )
    assert res_fail.returncode != 0
    assert list((h_ser / ".tmp").glob("execution-contract-*.json")) == []

    # 2. Parallel DELIV_RC != 0 (worker exits 0 without writing FORGE_RESULT_FILE)
    # Must clean W_CONTRACT_FILE BEFORE git status --porcelain so NO_PROGRESS (exit 4) is cleanly detected
    h_par = _init_host(tmp_path, "loop-cleanup-par", with_origin=True)
    s_par = tmp_path / "s_clean_par.json"
    s_par.write_text(
        json.dumps(
            {
                "goal_id": "G55",
                "title": "Cleanup Parallel",
                "clauses": [{"id": "G55-C1", "text": "Parallel contract cleanup"}],
                "tasks": [
                    {
                        "id": "T101",
                        "title": "Parallel no-progress task",
                        "write_scope": ["src/a.py"],
                        "bdd_criteria": ["A updated"],
                        "verify_cmd": "python3 -c 'import src.a; assert src.a.A >= 1'",
                        "clauses": ["G55-C1"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert _proto(h_par, "init-goal", "--from-json", str(s_par), "--acceptance-mode", "none", "--unlock").returncode == 0
    assert _proto(h_par, "migrate-v05").returncode == 0
    tp_par = h_par / ".agents/goals/G55/TASKS.yaml"
    tp_par.write_text(tp_par.read_text(encoding="utf-8").replace("    status: TODO\n", "    status: DONE\n", 1), encoding="utf-8")
    _git(h_par, "add", ".")
    _git(h_par, "commit", "-m", "seed parallel cleanup")
    _git(h_par, "push", "origin", "dev/auto-dev")

    noprog_harness = tmp_path / "noprog_harness.py"
    noprog_harness.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "assert Path(os.environ['FORGE_EXECUTION_CONTRACT_FILE']).is_file()\n"
        "# Exit 0 without writing FORGE_RESULT_FILE or modifying repo files\n",
        encoding="utf-8",
    )
    res_par = subprocess.run(
        ["sh", ".agents/scripts/forge-loop.sh", "--parallel", "--max-workers", "1", "--once", "--sleep", "0", "--owner", "par-noprog"],
        cwd=h_par,
        env=_clean_env(FORGE_HARNESS_CMD=f"{sys.executable} {noprog_harness}"),
        capture_output=True,
        text=True,
    )
    assert res_par.returncode == 4, f"Expected NO_PROGRESS (rc=4), got rc={res_par.returncode}: {res_par.stdout}\n{res_par.stderr}"
    assert list(h_par.rglob("execution-contract-*.json")) == []
