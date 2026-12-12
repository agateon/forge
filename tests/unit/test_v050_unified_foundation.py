"""Contract tests for Forge v0.5.0 T501 (U5-C1, U5-C2, U5-C3):
- Unified authoritative state (.agents/coordination.json + .agents/goals/<goal_id>/)
- Zero-dual-state idempotent v0.4.8 -> v0.5 migration, post-migration hygiene_check & tamper guard
- Six-tuple trusted identity, verification_input_digest, and deterministic vs experiential reuse rules
- Executable Counterexample B gate: authority obligation inheritance, goal_obligation_digest,
  KICKOFF_REVIEW_REQUIRED rejection on premature --unlock, and self-explanatory delivery_contract.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
PROTO_PY = RUNTIME_SCRIPTS / "proto.py"
HYGIENE_PY = RUNTIME_SCRIPTS / "hygiene_check.py"

if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

import connector_turn  # type: ignore[import-not-found]
from forge_lib import auto_exec, coordination  # type: ignore[import-not-found]


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k != "BASH_ENV"}


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


def _proto(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PROTO_PY), "--repo-root", str(repo), *args],
        cwd=repo,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )


def _hygiene(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HYGIENE_PY), "--repo-root", str(repo), *args],
        cwd=repo,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )


def _seed_v048_repo(tmp_path: Path, name: str, *, goal_id: str = "G50", fencing_token: int = 17) -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Forge Tester")
    _git(repo, "config", "user.email", "tester@example.com")

    (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_app.py").write_text(
        f"# contract: {goal_id}-C1\ndef test_ok():\n    assert True\n",
        encoding="utf-8",
    )

    cur = repo / ".agents" / "current"
    ev = cur / "evidence"
    ev.mkdir(parents=True, exist_ok=True)
    (ev / "baseline.json").write_text(json.dumps({"ok": True}) + "\n", encoding="utf-8")
    (cur / "GOAL.md").write_text(
        f"# Goal {goal_id}: Sample Goal\n\n## Acceptance Clauses\n\n- **{goal_id}-C1**: App passes tests\n",
        encoding="utf-8",
    )
    (cur / "TASKS.yaml").write_text(
        f"goal_id: {goal_id}\n"
        "tasks:\n"
        "  - id: T000\n"
        "    title: Baseline\n"
        "    status: DONE\n"
        "    depends_on: []\n"
        "    verify_cmd: \"python3 -c 'print(1)'\"\n"
        "  - id: T010\n"
        "    title: Feature work\n"
        "    status: TODO\n"
        "    depends_on: [T000]\n"
        "    write_scope: [src/app.py]\n"
        f"    clauses: [{goal_id}-C1]\n"
        "    verify_cmd: \"python3 -c 'print(1)'\"\n",
        encoding="utf-8",
    )
    (cur / "PROGRESS.jsonl").write_text(
        json.dumps(
            {
                "ts": "2026-12-12T00:00:00Z",
                "node": "init-goal",
                "epoch": fencing_token,
                "task_id": "T000",
                "action": "bootstrap",
                "commit": "HEAD",
                "verify_exit": 0,
                "summary": f"initialize {goal_id}",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (cur / "HANDOFF.md").write_text(f"# Handoff\n\n- Goal: `{goal_id}`\n", encoding="utf-8")
    (cur / "DECISIONS.md").write_text(f"# Decisions ({goal_id})\n", encoding="utf-8")

    (repo / ".agents" / "lock.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "status": "unlocked",
                "owner": "",
                "task_id": "",
                "fencing_token": fencing_token,
                "acquired_at": "",
                "heartbeat_at": "",
                "expire_at": "",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "config.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "integration_branch": "dev/auto-dev",
                "default_branch": "main",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed v0.4.8 repo")
    return repo


# contract: U5-C3
def test_v048_to_v05_migration_zero_dual_state_idempotent_hygiene_and_tamper_guard(tmp_path: Path) -> None:
    """One-time migration removes legacy .agents/current + lock.json cleanly, is idempotent,
    keeps hygiene_check + connector_turn working, and enforces tamper detection on unified paths."""
    repo = _seed_v048_repo(tmp_path, "mig-repo", goal_id="G50", fencing_token=23)

    # Pre-migration helpers fall back to .agents/current
    assert coordination.is_unified_state(repo) is False
    assert coordination.resolve_active_goal_rel(repo) == ".agents/current"
    pre_ct = connector_turn.resolve_goal_state_paths(repo)
    assert pre_ct["unified"] == "false"
    assert pre_ct["goal_dir"] == ".agents/current"

    # Run CLI migrate-v05
    res = _proto(repo, "migrate-v05", "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert payload["status"] == "migrated"
    assert payload["migrated"] is True
    assert payload["dual_state_detected"] is False
    assert payload["goal_id"] == "G50"
    assert payload["fencing_token"] == 23

    # Zero dual state on disk
    assert not (repo / ".agents" / "current").exists()
    assert not (repo / ".agents" / "lock.json").exists()
    assert (repo / ".agents" / "coordination.json").is_file()
    assert (repo / ".agents" / "goals" / "G50" / "GOAL.md").is_file()
    assert (repo / ".agents" / "goals" / "G50" / "TASKS.yaml").is_file()
    assert (repo / ".agents" / "goals" / "G50" / "evidence" / "baseline.json").is_file()

    coord = json.loads((repo / ".agents" / "coordination.json").read_text(encoding="utf-8"))
    assert coord["schema_version"] == 1
    assert coord["max_concurrency"] == 1
    assert coord["fencing_token"] == 23
    assert coord["active_goals"]["G50"]["goal_dir"] == ".agents/goals/G50"
    assert coord["leases"] == {}
    assert coord["resources"] == {}
    assert coord["committed_tx_ids"] == []

    # Unified path helpers & connector_turn recognize post-migration layout
    assert coordination.is_unified_state(repo) is True
    assert coordination.resolve_active_goal_rel(repo) == ".agents/goals/G50"
    post_ct = connector_turn.resolve_goal_state_paths(repo)
    assert post_ct["unified"] == "true"
    assert post_ct["goal_dir"] == ".agents/goals/G50"
    assert post_ct["tasks"] == ".agents/goals/G50/TASKS.yaml"

    # Idempotent when re-run
    res2 = _proto(repo, "migrate-v05", "--json")
    assert res2.returncode == 0, res2.stdout + res2.stderr
    payload2 = json.loads(res2.stdout)
    assert payload2["ok"] is True
    assert payload2["status"] == "already_migrated"
    assert payload2["migrated"] is False

    # Post-migration hygiene_check --strict-contracts passes
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "migrate to unified v0.5 state")
    hyg = _hygiene(repo, "--strict-contracts")
    assert hyg.returncode == 0, hyg.stdout + hyg.stderr

    # Dual state detection refuses silent coexistence
    (repo / ".agents" / "lock.json").write_text("{}\n", encoding="utf-8")
    res_dual = _proto(repo, "migrate-v05", "--json")
    assert res_dual.returncode == 1
    assert "DUAL_STATE_DETECTED" in res_dual.stdout
    (repo / ".agents" / "lock.json").unlink()

    # auto_exec tamper guard blocks unified authoritative state edits
    valid_delivery: dict[str, Any] = {
        "delivery_type": "implement",
        "task_id": "T010",
        "owner": "worker-1",
        "epoch": 24,
        "verdict": "READY_FOR_REVIEW",
        "summary": "Implemented feature",
    }
    for forbidden in (
        ".agents/coordination.json",
        ".agents/goals/G50/TASKS.yaml",
        ".agents/goals/G50/PROGRESS.jsonl",
        ".agents/goals/G50/HANDOFF.md",
        ".agents/goals/G50/RELEASE.json",
    ):
        assert coordination.is_authoritative_state_path(forbidden) is True
        ok, errs, _ = auto_exec.validate_worker_delivery(
            valid_delivery,
            expected_task_id="T010",
            expected_owner="worker-1",
            expected_epoch=24,
            dirty_paths={forbidden},
        )
        assert ok is False, f"Expected tamper rejection for {forbidden}"
        assert any("WORKER_STATE_TAMPERED" in e for e in errs)

    # Normal product file edit passes tamper guard
    ok_clean, errs_clean, _ = auto_exec.validate_worker_delivery(
        valid_delivery,
        expected_task_id="T010",
        expected_owner="worker-1",
        expected_epoch=24,
        dirty_paths={"src/app.py"},
    )
    assert ok_clean is True, errs_clean


# contract: U5-C2
def test_six_tuple_trusted_identity_verification_digest_and_reuse_rules(tmp_path: Path) -> None:
    """verification_input_digest allows deterministic reuse on coordination churn, rejects
    product drift, and mandates fresh observation for experiential/non-deterministic obligations."""
    repo = _seed_v048_repo(tmp_path, "vdig-repo", goal_id="G51", fencing_token=5)
    assert _proto(repo, "migrate-v05", "--json").returncode == 0
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "migrate G51")

    d1_proc = _proto(
        repo,
        "verification-digest",
        "--goal-id",
        "G51",
        "--task-id",
        "T010",
        "--trusted-controller-sha",
        "abc1234",
        "--env-fingerprint",
        "linux-py311",
        "--json",
    )
    assert d1_proc.returncode == 0, d1_proc.stdout + d1_proc.stderr
    d1 = json.loads(d1_proc.stdout)

    # Case A: Unrelated coordination churn (lease renewal in coordination.json) -> digest identical
    coord_path = repo / ".agents" / "coordination.json"
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    coord["leases"]["G51/T099"] = {"owner": "other-worker", "lease_epoch": 9}
    coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")

    d2_proc = _proto(
        repo,
        "verification-digest",
        "--goal-id",
        "G51",
        "--task-id",
        "T010",
        "--trusted-controller-sha",
        "abc1234",
        "--env-fingerprint",
        "linux-py311",
        "--json",
    )
    assert d2_proc.returncode == 0, d2_proc.stdout + d2_proc.stderr
    d2 = json.loads(d2_proc.stdout)
    assert d2["verification_input_digest"] == d1["verification_input_digest"]

    reuse_ok = coordination.check_evidence_reuse_eligibility(
        d1["verification_input_digest"],
        d2["verification_input_digest"],
        change_kind="coordination_only",
        obligation_kind="deterministic",
    )
    assert reuse_ok["reusable"] is True
    assert reuse_ok["requires_fresh_observation"] is False
    assert reuse_ok["reason"] == "DETERMINISTIC_DIGEST_MATCH"

    # Case B: Product file drift -> digest changes -> reuse rejected
    (repo / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    d3_proc = _proto(
        repo,
        "verification-digest",
        "--goal-id",
        "G51",
        "--task-id",
        "T010",
        "--trusted-controller-sha",
        "abc1234",
        "--env-fingerprint",
        "linux-py311",
        "--json",
    )
    assert d3_proc.returncode == 0
    d3 = json.loads(d3_proc.stdout)
    assert d3["verification_input_digest"] != d1["verification_input_digest"]

    reuse_drift = coordination.check_evidence_reuse_eligibility(
        d1["verification_input_digest"],
        d3["verification_input_digest"],
        change_kind="coordination_only",
        obligation_kind="deterministic",
    )
    assert reuse_drift["reusable"] is False
    assert reuse_drift["requires_fresh_observation"] is True
    assert reuse_drift["reason"] == "VERIFICATION_INPUT_DRIFT"

    # Case C: Non-deterministic / experiential obligations reject reuse even with identical digest
    for exp_kind in ("visual", "interactive", "performance", "model_behavior"):
        reuse_exp = coordination.check_evidence_reuse_eligibility(
            d1["verification_input_digest"],
            d1["verification_input_digest"],
            change_kind="coordination_only",
            obligation_kind=exp_kind,
        )
        assert reuse_exp["reusable"] is False
        assert reuse_exp["requires_fresh_observation"] is True
        assert reuse_exp["reason"] == "NON_DETERMINISTIC_OR_EXPERIENTIAL_OBLIGATION"
        assert exp_kind in reuse_exp["blocked_kinds"]

    # Six-tuple trusted identity construction
    ident = coordination.build_trusted_identity(
        candidate_sha="1" * 40,
        parent_base_sha="2" * 40,
        product_tree_digest=d1["product_tree_digest"],
        goal_id="G51",
        task_id="T010",
        plan_revision=1,
        goal_obligation_digest="3" * 64,
        owner="worker-1",
        lease_epoch=6,
        authority_scope=["src/app.py"],
        env_fingerprint="linux-py311",
        build_test_config_digest=d1["build_test_config_digest"],
        trusted_controller_sha="abc1234",
        obligation_and_contract_digest=d1["obligation_and_contract_digest"],
        dep_digests=[],
    )
    for key in (
        "candidate_identity",
        "plan_obligation_identity",
        "lease_identity",
        "artifact_dep_identity",
        "environment_source_identity",
        "verification_input_identity",
    ):
        assert key in ident
    assert ident["verification_input_identity"]["verification_input_digest"] == d1["verification_input_digest"]


# contract: U5-C1
def test_counterexample_b_obligation_inheritance_kickoff_gate_and_delivery_contract(tmp_path: Path) -> None:
    """Executable Counterexample B gate:
    - Direct inheritance of native authority obligation IDs (e.g. U5-C1, U5-C2) works & persists digest.
    - Stripping/paraphrasing formal authority obligations is rejected at init-goal.
    - Premature --unlock with --acceptance-mode task fails with KICKOFF_REVIEW_REQUIRED.
    - dispatch execution_contract.delivery_contract exposes required_fields & valid verdicts."""
    repo = tmp_path / "ce-b-repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Forge Tester")
    _git(repo, "config", "user.email", "tester@example.com")

    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "authority.md").write_text(
        "# Authority Spec\n\n- **U5-C1**: Multi-party capability admission.\n- **U5-C2**: Trusted evidence.\n",
        encoding="utf-8",
    )
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "app.py").write_text("OK = True\n", encoding="utf-8")
    (repo / ".agents").mkdir(exist_ok=True)
    (repo / ".agents" / "config.json").write_text(
        json.dumps({"schema_version": 1, "integration_branch": "dev/auto-dev", "default_branch": "main"}, indent=2)
        + "\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "lock.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "status": "halted",
                "owner": "",
                "task_id": "",
                "fencing_token": 10,
                "acquired_at": "",
                "heartbeat_at": "",
                "expire_at": "",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed dormant repo")

    # 1. Counterexample B part 1: paraphrasing U5-C1/U5-C2 into F12-C1 is rejected
    paraphrased_spec = tmp_path / "paraphrased.json"
    paraphrased_spec.write_text(
        json.dumps(
            {
                "goal_id": "F12",
                "title": "Paraphrased Goal",
                "authority_refs": ["docs/authority.md"],
                "clauses": [{"id": "F12-C1", "text": "Weakened summary"}],
                "tasks": [
                    {
                        "id": "T010",
                        "title": "Work",
                        "clauses": ["F12-C1"],
                        "write_scope": ["src/app.py"],
                        "verify_cmd": "python3 -c 'print(1)'",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    bad_inherit = _proto(repo, "init-goal", "--from-json", str(paraphrased_spec))
    assert bad_inherit.returncode == 1
    assert "AUTHORITY_OBLIGATION_STRIPPED_OR_MISSING" in bad_inherit.stdout

    # 2. Counterexample B part 2: native authority obligation IDs (U5-C1, U5-C2) under Goal F12
    #    WITH premature --unlock on --acceptance-mode task -> rejected with KICKOFF_REVIEW_REQUIRED
    native_spec = tmp_path / "native.json"
    native_clauses = [
        {"id": "U5-C1", "text": "Multi-party capability admission."},
        {"id": "U5-C2", "text": "Trusted evidence."},
    ]
    native_spec.write_text(
        json.dumps(
            {
                "goal_id": "F12",
                "title": "Faithful Inherited Goal",
                "authority_refs": ["docs/authority.md"],
                "clauses": native_clauses,
                "tasks": [
                    {
                        "id": "T010",
                        "title": "Work",
                        "clauses": ["U5-C1", "U5-C2"],
                        "write_scope": ["src/app.py"],
                        "verify_cmd": "python3 -c 'print(1)'",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    premature_unlock = _proto(repo, "init-goal", "--from-json", str(native_spec), "--unlock")
    assert premature_unlock.returncode == 1
    assert "KICKOFF_REVIEW_REQUIRED" in premature_unlock.stdout

    # 3. Without --unlock (halted for kickoff review): succeeds & persists goal_obligation_digest
    ok_halted = _proto(repo, "init-goal", "--from-json", str(native_spec))
    assert ok_halted.returncode == 0, ok_halted.stdout + ok_halted.stderr
    expected_digest = coordination.compute_goal_obligation_digest(native_clauses)
    goal_md = (repo / ".agents" / "current" / "GOAL.md").read_text(encoding="utf-8")
    assert expected_digest in goal_md
    assert "**U5-C1**" in goal_md and "**U5-C2**" in goal_md
    assert json.loads((repo / ".agents" / "lock.json").read_text(encoding="utf-8"))["status"] == "halted"

    # proto.py check passes cleanly
    chk = _proto(repo, "check")
    assert chk.returncode == 0, chk.stdout + chk.stderr

    # 4. Explicit --force-skip-kickoff-review allows --unlock when intentionally requested
    _git(repo, "reset", "--hard", "HEAD")
    _git(repo, "clean", "-fd")
    ok_force = _proto(
        repo,
        "init-goal",
        "--from-json",
        str(native_spec),
        "--unlock",
        "--force-skip-kickoff-review",
    )
    assert ok_force.returncode == 0, ok_force.stdout + ok_force.stderr
    assert json.loads((repo / ".agents" / "lock.json").read_text(encoding="utf-8"))["status"] == "unlocked"

    # 5. Self-explanatory delivery_contract in dispatch --json
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init F12")
    disp_proc = _proto(repo, "dispatch", "--owner", "u5-coord", "--json")
    assert disp_proc.returncode == 0, disp_proc.stdout + disp_proc.stderr
    disp = json.loads(disp_proc.stdout)
    dc = disp["execution_contract"]["delivery_contract"]
    assert dc["required_fields"] == ["delivery_type", "task_id", "owner", "epoch", "verdict", "summary"]
    assert dc["valid_implement_verdicts"] == ["DONE", "PASS", "READY_FOR_REVIEW"]
    assert dc["valid_review_verdicts"] == ["APPROVE", "REJECT"]
    assert ".agents/coordination.json" in dc["driver_owned_state"]
