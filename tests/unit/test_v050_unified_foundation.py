"""Contract tests for Forge v0.5.0 T501 (U5-C1, U5-C2, U5-C3):
- Unified authoritative state (.agents/coordination.json + .agents/goals/<goal_id>/)
- Zero-dual-state idempotent v0.4.8 -> v0.5 migration, post-migration hygiene_check & tamper guard
- Six-tuple trusted identity, verification_input_digest, and deterministic vs experiential reuse rules
- Executable Counterexample B gate: authority obligation inheritance, goal_obligation_digest,
  KICKOFF_REVIEW_REQUIRED rejection on premature --unlock, and self-explanatory delivery_contract.
"""

from __future__ import annotations

import hashlib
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
import proto  # type: ignore[import-not-found]
from forge_lib import auto_exec, coordination, research_evidence  # type: ignore[import-not-found]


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


# contract: U5-C1
def test_multi_party_capability_ensemble_admission_and_counterexamples(tmp_path: Path) -> None:
    """Multi-party capability ensemble admits 3 heterogeneous participants where no single node
    covers all 4 predicate dimensions, and rejects missing capability, unverified/blocked probes,
    broken/illegal handoff connectivity, and unavailable mutex resources."""
    repo = _seed_v048_repo(tmp_path, "ens-repo", goal_id="G52", fencing_token=7)
    assert _proto(repo, "migrate-v05", "--json").returncode == 0

    required = {
        "intelligence": ["fresh_independent_context", "vision_eval"],
        "execution_env": ["os:linux", "browser:playwright"],
        "observation_channels": ["screenshot_read"],
        "permissions_and_resources": ["trusted_tx_write", "resource:db_migration"],
    }
    participants = [
        {
            "id": "cloud-harness",
            "authorized": True,
            "probes": {
                "fresh_independent_context": "verified_available",
                "vision_eval": "verified_available",
                "screenshot_read": "verified_available",
            },
        },
        {
            "id": "ci-runner",
            "authorized": True,
            "probes": {
                "os:linux": "verified_available",
                "browser:playwright": "verified_available",
                "resource:db_migration": "verified_available",
            },
        },
        {
            "id": "trusted-exec",
            "authorized": True,
            "probes": {
                "trusted_tx_write": "verified_available",
            },
        },
    ]
    legal_edges = [
        {"from": "ci-runner", "to": "cloud-harness", "channel": "artifact_digest"},
        {"from": "cloud-harness", "to": "trusted-exec", "channel": "trusted_tx_boundary"},
    ]

    # Prove no single participant covers all required predicates
    all_req = {p for vals in required.values() for p in vals}
    assert all(not all_req.issubset(set(node["probes"].keys())) for node in participants)

    # 1. Positive: 3-party ensemble admitted via API & CLI
    res_ok = coordination.admit_capability_ensemble(required, participants, legal_edges)
    assert res_ok["admitted"] is True
    assert res_ok["status"] == "ADMITTED"
    assert res_ok["reason"] == "ENSEMBLE_ADMITTED"
    assert res_ok["handoff_connected"] is True
    assert set(res_ok["used_participants"]) == {"ci-runner", "cloud-harness", "trusted-exec"}

    spec_file = tmp_path / "ensemble_ok.json"
    spec_file.write_text(
        json.dumps(
            {
                "required_predicates": required,
                "participants": participants,
                "handoff_edges": legal_edges,
            }
        ),
        encoding="utf-8",
    )
    cli_ok = _proto(repo, "check-ensemble", "--from-json", str(spec_file), "--json")
    assert cli_ok.returncode == 0, cli_ok.stdout + cli_ok.stderr
    assert json.loads(cli_ok.stdout)["admitted"] is True

    # 2. Negative: Missing required capability (vision_eval absent -> no DOM fallback)
    no_vision = [
        {
            "id": "text-harness",
            "authorized": True,
            "probes": {
                "fresh_independent_context": "verified_available",
                "screenshot_read": "verified_available",
            },
        },
        participants[1],
        participants[2],
    ]
    res_missing = coordination.admit_capability_ensemble(
        required,
        no_vision,
        [
            {"from": "ci-runner", "to": "text-harness", "channel": "artifact_digest"},
            {"from": "text-harness", "to": "trusted-exec", "channel": "trusted_tx_boundary"},
        ],
    )
    assert res_missing["admitted"] is False
    assert res_missing["reason"] == "MISSING_CAPABILITY"
    assert "vision_eval" in res_missing["missing_capabilities"]

    # 3. Negative: Unverified / discovered / configured / blocked probe rejected
    for non_verified in ("discovered", "configured", "blocked"):
        unver_nodes = [
            {
                "id": "cloud-harness",
                "authorized": True,
                "probes": {
                    "fresh_independent_context": "verified_available",
                    "vision_eval": non_verified,
                    "screenshot_read": "verified_available",
                },
            },
            participants[1],
            participants[2],
        ]
        res_unver = coordination.admit_capability_ensemble(required, unver_nodes, legal_edges)
        assert res_unver["admitted"] is False
        assert res_unver["reason"] == "UNVERIFIED_OR_BLOCKED_PROBE"
        assert any(
            u["predicate"] == "vision_eval" and u["status"] == non_verified
            for u in res_unver["unverified_probes"]
        )

    # 4. Negative: Broken handoff connectivity & illegal handoff channel rejected
    bad_edges = [
        {"from": "ci-runner", "to": "cloud-harness", "channel": "raw_shell"},
        {"from": "cloud-harness", "to": "trusted-exec", "channel": "trusted_tx_boundary"},
    ]
    res_broken = coordination.admit_capability_ensemble(required, participants, bad_edges)
    assert res_broken["admitted"] is False
    assert res_broken["reason"] == "BROKEN_HANDOFF_CONNECTIVITY"
    assert res_broken["handoff_connected"] is False
    assert res_broken["disconnected_participants"]
    assert any(e["reason"] == "ILLEGAL_HANDOFF_CHANNEL" for e in res_broken["rejected_handoff_edges"])

    # 5. Negative: Mutex resource held in coordination.json blocks admission
    coord_path = repo / ".agents" / "coordination.json"
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    coord["resources"]["db_migration"] = "other-worker"
    coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")

    cli_mutex = _proto(
        repo,
        "check-ensemble",
        "--from-json",
        str(spec_file),
        "--use-repo-resources",
        "--owner",
        "worker-1",
        "--json",
    )
    assert cli_mutex.returncode == 1
    mutex_out = json.loads(cli_mutex.stdout)
    assert mutex_out["admitted"] is False
    assert mutex_out["reason"] == "MUTEX_RESOURCE_UNAVAILABLE"

    # 6. Positive: Simple CLI task with no extra predicates admitted without unnecessary ceremony
    simple_res = coordination.admit_capability_ensemble({}, [])
    assert simple_res["admitted"] is True
    assert simple_res["status"] == "ADMITTED"


# contract: U5-C2
def test_dual_phase_external_artifact_verification_and_research_alignment(tmp_path: Path) -> None:
    """Dual-phase verify_evidence_artifact & _release_artifact verify real bytes at acceptance,
    reject tampered/expired/unreadable/wrong-env artifacts, preserve sealed archived artifacts
    after remote expiry, and forbid reusing expired artifacts for new candidates."""
    repo = _seed_v048_repo(tmp_path, "art-repo", goal_id="G53", fencing_token=9)
    cand_a = "a" * 40
    cand_b = "b" * 40

    # Stage an external large artifact file outside .agents/current/evidence
    ext_file = tmp_path / "ci-artifacts" / "trace-bundle.tar.gz"
    ext_file.parent.mkdir(parents=True, exist_ok=True)
    raw_bytes = b"real-external-trace-bytes-v0.5"
    ext_file.write_bytes(raw_bytes)
    real_sha = hashlib.sha256(raw_bytes).hexdigest()

    # Validate research_evidence.py helper alignment (stdlib-only)
    ext_meta = research_evidence.build_external_artifact_metadata(
        uri="https://ci.example.invalid/runs/9001/artifacts/trace-bundle.tar.gz",
        local_path=str(ext_file),
        sha256=real_sha,
        candidate_sha=cand_a,
        run_id="9001",
        run_attempt=1,
        env_fingerprint="linux-x86_64-py311",
        expired=False,
        sealed=False,
    )
    assert research_evidence.validate_external_artifact_metadata(ext_meta)["ok"] is True

    evidence_payload = {"external_artifact": ext_meta}

    # 1. Acceptance phase: valid bytes + matching identity -> PASS (API, _release_artifact, CLI)
    v_ok = coordination.verify_evidence_artifact(
        repo,
        evidence_payload,
        phase="acceptance",
        expected_candidate_sha=cand_a,
        expected_run_id="9001",
        expected_run_attempt=1,
        expected_env_fingerprint="linux-x86_64-py311",
    )
    assert v_ok["ok"] is True
    assert v_ok["verdict"] == "PASS"
    assert proto._release_artifact(
        repo,
        evidence_payload,
        phase="acceptance",
        expected_candidate_sha=cand_a,
        expected_env_fingerprint="linux-x86_64-py311",
    ) is True

    ev_json = tmp_path / "ext_ev.json"
    ev_json.write_text(json.dumps(evidence_payload), encoding="utf-8")
    cli_ok = _proto(
        repo,
        "verify-artifact",
        "--from-json",
        str(ev_json),
        "--phase",
        "acceptance",
        "--candidate-sha",
        cand_a,
        "--env-fingerprint",
        "linux-x86_64-py311",
        "--json",
    )
    assert cli_ok.returncode == 0, cli_ok.stdout + cli_ok.stderr
    assert json.loads(cli_ok.stdout)["verdict"] == "PASS"

    # 2. Negative acceptance: wrong env_fingerprint -> FAIL
    v_env = coordination.verify_evidence_artifact(
        repo,
        evidence_payload,
        phase="acceptance",
        expected_candidate_sha=cand_a,
        expected_env_fingerprint="macos-arm64-py312",
    )
    assert v_env["ok"] is False
    assert v_env["verdict"] == "FAIL"
    assert v_env["reason"] == "ENV_FINGERPRINT_MISMATCH"

    # 3. Negative acceptance: tampered bytes -> FAIL
    ext_file.write_bytes(raw_bytes + b"-tampered")
    v_tamper = coordination.verify_evidence_artifact(
        repo, evidence_payload, phase="acceptance", expected_candidate_sha=cand_a
    )
    assert v_tamper["ok"] is False
    assert v_tamper["verdict"] == "FAIL"
    assert v_tamper["reason"] == "ARTIFACT_SHA256_MISMATCH"
    assert proto._release_artifact(repo, evidence_payload, phase="acceptance", expected_candidate_sha=cand_a) is False

    # 4. Negative acceptance: unreadable / missing local bytes -> UNKNOWN
    ext_file.unlink()
    v_unreadable = coordination.verify_evidence_artifact(
        repo, evidence_payload, phase="acceptance", expected_candidate_sha=cand_a
    )
    assert v_unreadable["ok"] is False
    assert v_unreadable["verdict"] == "UNKNOWN"
    assert v_unreadable["reason"] == "EXTERNAL_ARTIFACT_UNREADABLE"

    # 5. Negative acceptance: expired external artifact -> FAIL
    expired_payload = {"external_artifact": {**ext_meta, "expired": True, "sealed": True}}
    v_exp_acc = coordination.verify_evidence_artifact(
        repo, expired_payload, phase="acceptance", expected_candidate_sha=cand_a
    )
    assert v_exp_acc["ok"] is False
    assert v_exp_acc["verdict"] == "FAIL"
    assert v_exp_acc["reason"] == "EXTERNAL_ARTIFACT_EXPIRED"

    # 6. Positive archive phase: sealed artifact remains valid after remote expiry for its own candidate
    exp_json = tmp_path / "ext_expired_sealed.json"
    exp_json.write_text(json.dumps(expired_payload), encoding="utf-8")
    cli_arch_ok = _proto(
        repo,
        "verify-artifact",
        "--from-json",
        str(exp_json),
        "--phase",
        "archive",
        "--candidate-sha",
        cand_a,
        "--sealed",
        "--json",
    )
    assert cli_arch_ok.returncode == 0, cli_arch_ok.stdout + cli_arch_ok.stderr
    arch_ok = json.loads(cli_arch_ok.stdout)
    assert arch_ok["ok"] is True
    assert arch_ok["verdict"] == "PASS"
    assert arch_ok["reason"] == "ARCHIVED_SEALED_ARTIFACT_VALID"
    assert arch_ok["remote_expired"] is True

    # 7. Negative archive phase: reusing expired sealed artifact for NEW candidate cand_b is forbidden
    cli_reuse_bad = _proto(
        repo,
        "verify-artifact",
        "--from-json",
        str(exp_json),
        "--phase",
        "archive",
        "--candidate-sha",
        cand_b,
        "--sealed",
        "--json",
    )
    assert cli_reuse_bad.returncode == 1
    reuse_bad = json.loads(cli_reuse_bad.stdout)
    assert reuse_bad["ok"] is False
    assert reuse_bad["verdict"] == "FAIL"
    assert reuse_bad["reason"] == "EXPIRED_ARTIFACT_REUSE_FORBIDDEN"

    # 8. Controlled local evidence artifact still works via _release_artifact
    local_ev = repo / ".agents" / "current" / "evidence" / "baseline.json"
    local_sha = hashlib.sha256(local_ev.read_bytes()).hexdigest()
    assert proto._release_artifact(
        repo,
        {"artifact": ".agents/current/evidence/baseline.json", "sha256": local_sha},
    ) is True


# contract: U5-C5
def test_isolated_exploration_run_handles_and_branch_prefix_guard(tmp_path: Path) -> None:
    """Run Handles persist under .agents/research/run-handles/ with no write lease and zero
    mutation of authoritative state, while strictly rejecting auto-PR branch prefixes."""
    repo = _seed_v048_repo(tmp_path, "rh-repo", goal_id="G54", fencing_token=11)
    lock_before = (repo / ".agents" / "lock.json").read_text(encoding="utf-8")
    tasks_before = (repo / ".agents" / "current" / "TASKS.yaml").read_text(encoding="utf-8")

    # 1. Positive: allowed exploration prefixes persist cleanly via CLI without write lease
    for idx, br in enumerate(("research/visual-probe", "probe/linux-gpu", "exp/perf-baseline"), start=1):
        rec = _proto(
            repo,
            "record-run-handle",
            "--branch",
            br,
            "--commit-sha",
            f"{idx}" * 40,
            "--provider",
            "github_actions",
            "--run-id",
            f"49000{idx}",
            "--run-attempt",
            "1",
            "--summary",
            f"Probe {idx}",
            "--json",
        )
        assert rec.returncode == 0, rec.stdout + rec.stderr
        data = json.loads(rec.stdout)
        assert data["ok"] is True
        assert data["requires_write_lease"] is False
        assert data["mutates_authoritative_state"] is False
        assert data["path"].startswith(".agents/research/run-handles/")
        assert (repo / data["path"]).is_file()

    # Authoritative state remained completely untouched
    assert (repo / ".agents" / "lock.json").read_text(encoding="utf-8") == lock_before
    assert (repo / ".agents" / "current" / "TASKS.yaml").read_text(encoding="utf-8") == tasks_before
    assert not (repo / ".agents" / "coordination.json").exists()

    # List & filter via CLI
    listed = _proto(repo, "list-run-handles", "--branch", "probe/linux-gpu", "--json")
    assert listed.returncode == 0, listed.stdout + listed.stderr
    listed_data = json.loads(listed.stdout)
    assert listed_data["count"] == 1
    assert listed_data["handles"][0]["run_id"] == "490002"

    # 2. Negative: auto-PR branch prefixes strictly rejected
    for forbidden_branch in (
        "feat/new-ui",
        "fix/bug-123",
        "chore/bump-deps",
        "refactor/core",
        "docs/update-readme",
    ):
        bad = _proto(
            repo,
            "record-run-handle",
            "--branch",
            forbidden_branch,
            "--commit-sha",
            "c" * 40,
            "--run-id",
            "99999",
            "--json",
        )
        assert bad.returncode == 1, f"Expected rejection for {forbidden_branch}"
        err_payload = json.loads(bad.stdout)
        assert err_payload["ok"] is False
        assert "FORBIDDEN_AUTO_PR_BRANCH_PREFIX" in err_payload["error"]

    # 3. Negative: non-exploration branch (main / dev/auto-dev) rejected
    bad_main = _proto(
        repo,
        "record-run-handle",
        "--branch",
        "dev/auto-dev",
        "--commit-sha",
        "d" * 40,
        "--run-id",
        "99998",
        "--json",
    )
    assert bad_main.returncode == 1
    assert "INVALID_EXPLORATION_BRANCH_PREFIX" in json.loads(bad_main.stdout)["error"]


# contract: U5-C4
def test_progress_aware_adaptive_circuit_breaker_and_cli(tmp_path: Path) -> None:
    """Adaptive circuit breaker has no fixed rework round cap: allows 5-round verified convergence,
    while tripping immediately on repeated identical failure signatures with zero progress,
    explicit resource budget exhaustion, or unrecoverable capability/auth blocks."""
    repo = _seed_v048_repo(tmp_path, "brk-repo", goal_id="G55", fencing_token=12)

    # 1. Positive: 5 rounds of genuine verified progress converges without hitting any fixed cap
    converging_attempts = [
        {"open_defects": 5, "failure_signature": "layout-overflow", "cost_units": 10, "wall_seconds": 20},
        {"open_defects": 3, "failure_signature": "contrast-low", "cost_units": 10, "wall_seconds": 20},
        {"open_defects": 2, "failure_signature": "focus-trap", "cost_units": 10, "wall_seconds": 20},
        {"open_defects": 1, "failure_signature": "aria-label-missing", "cost_units": 10, "wall_seconds": 20},
        {"open_defects": 0, "failure_signature": "", "cost_units": 10, "wall_seconds": 20},
    ]
    conv_file = tmp_path / "conv.json"
    conv_file.write_text(
        json.dumps({"attempts": converging_attempts, "max_cost_units": 100, "max_wall_seconds": 300}),
        encoding="utf-8",
    )
    cli_conv = _proto(repo, "check-breaker", "--from-json", str(conv_file), "--json")
    assert cli_conv.returncode == 0, cli_conv.stdout + cli_conv.stderr
    conv = json.loads(cli_conv.stdout)
    assert conv["status"] == "CONVERGED"
    assert conv["tripped"] is False
    assert conv["round"] == 5
    assert conv["fixed_round_cap"] is None

    # 2. Positive: ongoing multi-round progress (4 rounds, still converging) -> CONTINUE
    ongoing = coordination.evaluate_adaptive_circuit_breaker(
        converging_attempts[:4],
        max_cost_units=100,
    )
    assert ongoing["status"] == "CONTINUE"
    assert ongoing["tripped"] is False
    assert ongoing["round"] == 4
    assert ongoing["fixed_round_cap"] is None

    # 3. Negative: repeated identical failure root-cause signature with zero progress -> TRIPS at round 2
    stuck_file = tmp_path / "stuck.json"
    stuck_file.write_text(
        json.dumps(
            {
                "attempts": [
                    {"open_defects": 2, "failure_signature": "timeout-connect-db", "cost_units": 10},
                    {"open_defects": 2, "failure_signature": "timeout-connect-db", "cost_units": 10},
                    {"open_defects": 2, "failure_signature": "timeout-connect-db", "cost_units": 10},
                ],
                "max_cost_units": 100,
            }
        ),
        encoding="utf-8",
    )
    cli_stuck = _proto(repo, "check-breaker", "--from-json", str(stuck_file), "--json")
    assert cli_stuck.returncode == 1
    stuck = json.loads(cli_stuck.stdout)
    assert stuck["status"] == "TRIPPED"
    assert stuck["tripped"] is True
    assert stuck["reason"] == "NO_PROGRESS_REPEAT_FAILURE"
    assert stuck["round"] == 2
    assert stuck["repeated_failure_signature"] == "timeout-connect-db"

    # 4. Negative: explicit resource budget exhaustion -> TRIPS immediately
    budget_res = coordination.evaluate_adaptive_circuit_breaker(
        converging_attempts,
        max_cost_units=25,
    )
    assert budget_res["status"] == "TRIPPED"
    assert budget_res["reason"] == "RESOURCE_BUDGET_EXCEEDED"
    assert budget_res["round"] == 3
    assert budget_res["exceeded_budgets"][0]["budget"] == "cost_units"

    # 5. Negative: unrecoverable capability/auth block -> TRIPS immediately
    block_res = coordination.evaluate_adaptive_circuit_breaker(
        [
            {"open_defects": 2, "failure_signature": "token-401", "failure_category": "auth_revoked", "cost_units": 5},
        ],
        max_cost_units=100,
    )
    assert block_res["status"] == "TRIPPED"
    assert block_res["reason"] == "UNRECOVERABLE_CAPABILITY_OR_AUTH_BLOCK"
    assert block_res["action"] == "BLOCK_OR_ESCALATE"
    assert block_res["round"] == 1


def _build_signed_offline_bundle(
    dst: Path, *, version: str = "0.5.0", commit_sha: str = "e" * 40
) -> tuple[Path, str]:
    """Copy runtime/ + templates/ into a non-Git offline bundle with bundle-meta.json asset_sha256."""
    import shutil

    dst.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REPO_ROOT / "runtime", dst / "runtime")
    shutil.copytree(REPO_ROOT / "templates", dst / "templates")
    (dst / "VERSION").write_text(f"{version}\n", encoding="utf-8")

    manifest = json.loads((dst / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    manifest_sha = hashlib.sha256((dst / "runtime" / "manifest.json").read_bytes()).hexdigest()
    asset_sha256: dict[str, str] = {"runtime/manifest.json": manifest_sha}
    for item in manifest["runtime_assets"]:
        src = item["src"]
        asset_sha256[src] = hashlib.sha256((dst / src).read_bytes()).hexdigest()

    meta_bytes = (
        json.dumps(
            {
                "version": version,
                "ref": f"v{version}",
                "commit_sha": commit_sha,
                "manifest_sha256": manifest_sha,
                "asset_sha256": asset_sha256,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    (dst / "bundle-meta.json").write_bytes(meta_bytes)
    oob_manifest_sha256 = hashlib.sha256(meta_bytes).hexdigest()
    return dst, oob_manifest_sha256


# contract: U5-C2
def test_install_sh_five_cell_out_of_band_source_identity_and_v05_upgrade_preservation(tmp_path: Path) -> None:
    """5-cell install.sh source identity matrix closing DIRTY_SOURCE_ACCEPTED plus v0.5 unified-state upgrade preservation:
    1. Clean Git checkout with --expected-sha -> PASS
    2. Dirty Git working tree asset (same HEAD) with --expected-sha -> REJECTED (SOURCE_IDENTITY_REJECTED, zero residue)
    3. Offline bundle with valid out-of-band --expected-manifest-sha256 -> PASS
    4. Offline bundle with tampered asset -> REJECTED (SOURCE_IDENTITY_REJECTED, zero residue)
    5. Offline bundle with tampered asset + tampered bundle-meta.json -> REJECTED (UNTRUSTED_OR_TAMPERED_MANIFEST, zero residue)
    """
    import shutil

    # Build a clean local Git Forge checkout
    git_src = tmp_path / "forge-git-src"
    git_src.mkdir()
    _git(git_src, "init", "-b", "main")
    _git(git_src, "config", "user.name", "Forge Tester")
    _git(git_src, "config", "user.email", "tester@example.com")
    shutil.copytree(REPO_ROOT / "runtime", git_src / "runtime")
    shutil.copytree(REPO_ROOT / "templates", git_src / "templates")
    shutil.copy2(REPO_ROOT / "VERSION", git_src / "VERSION")
    _git(git_src, "add", ".")
    _git(git_src, "commit", "-m", "clean forge release snapshot")
    clean_sha = _git(git_src, "rev-parse", "HEAD").stdout.strip().lower()

    install_sh = str(git_src / "templates" / "install.sh")

    # Cell 1: Clean Git source with --expected-sha -> PASS
    host1 = tmp_path / "host-cell1"
    host1.mkdir()
    r1 = subprocess.run(
        ["sh", install_sh, str(host1), "--source-dir", str(git_src), "--expected-sha", clean_sha],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert json.loads((host1 / ".agents" / "forge-install.json").read_text(encoding="utf-8"))["commit_sha"] == clean_sha

    # Cell 2: Dirty Git working tree asset (same HEAD) -> REJECTED with zero target residue
    tpl_path = git_src / "runtime" / "TEMPLATES.md"
    orig_tpl = tpl_path.read_text(encoding="utf-8")
    tpl_path.write_text(orig_tpl + "\n<!-- dirty-uncommitted-tamper -->\n", encoding="utf-8")

    host2 = tmp_path / "host-cell2"
    host2.mkdir()
    r2 = subprocess.run(
        ["sh", install_sh, str(host2), "--source-dir", str(git_src), "--expected-sha", clean_sha],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r2.returncode != 0
    assert "SOURCE_IDENTITY_REJECTED" in r2.stderr
    assert not (host2 / ".agents").exists()
    assert not list(host2.glob(".forge-install-stage-*"))
    tpl_path.write_text(orig_tpl, encoding="utf-8")

    # Cell 3: Offline bundle with valid out-of-band --expected-manifest-sha256 -> PASS
    bundle_sha = "f" * 40
    bundle_dir, oob_sha256 = _build_signed_offline_bundle(tmp_path / "offline-bundle", version="0.5.0", commit_sha=bundle_sha)
    host3 = tmp_path / "host-cell3"
    host3.mkdir()
    r3 = subprocess.run(
        [
            "sh",
            str(bundle_dir / "templates" / "install.sh"),
            str(host3),
            "--offline",
            "--source-dir",
            str(bundle_dir),
            "--expected-sha",
            bundle_sha,
            "--expected-manifest-sha256",
            oob_sha256,
        ],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r3.returncode == 0, r3.stdout + r3.stderr
    ident3 = json.loads((host3 / ".agents" / "forge-install.json").read_text(encoding="utf-8"))
    assert ident3["commit_sha"] == bundle_sha
    assert ident3["offline"] is True

    # Cell 4: Offline bundle with tampered asset -> REJECTED (SOURCE_IDENTITY_REJECTED, zero residue)
    b_tpl = bundle_dir / "runtime" / "TEMPLATES.md"
    b_tpl.write_text(b_tpl.read_text(encoding="utf-8") + "\n<!-- offline-tamper -->\n", encoding="utf-8")
    host4 = tmp_path / "host-cell4"
    host4.mkdir()
    r4 = subprocess.run(
        [
            "sh",
            str(bundle_dir / "templates" / "install.sh"),
            str(host4),
            "--offline",
            "--source-dir",
            str(bundle_dir),
            "--expected-sha",
            bundle_sha,
            "--expected-manifest-sha256",
            oob_sha256,
        ],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r4.returncode != 0
    assert "SOURCE_IDENTITY_REJECTED" in r4.stderr
    assert not (host4 / ".agents").exists()
    assert not list(host4.glob(".forge-install-stage-*"))

    # Cell 5: Offline bundle with tampered asset AND tampered bundle-meta.json -> REJECTED against out-of-band digest
    meta_path = bundle_dir / "bundle-meta.json"
    tampered_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    tampered_meta["asset_sha256"]["runtime/TEMPLATES.md"] = hashlib.sha256(b_tpl.read_bytes()).hexdigest()
    meta_path.write_text(json.dumps(tampered_meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    host5 = tmp_path / "host-cell5"
    host5.mkdir()
    r5 = subprocess.run(
        [
            "sh",
            str(bundle_dir / "templates" / "install.sh"),
            str(host5),
            "--offline",
            "--source-dir",
            str(bundle_dir),
            "--expected-sha",
            bundle_sha,
            "--expected-manifest-sha256",
            oob_sha256,
        ],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r5.returncode != 0
    assert "UNTRUSTED_OR_TAMPERED_MANIFEST" in r5.stderr
    assert not (host5 / ".agents").exists()
    assert not list(host5.glob(".forge-install-stage-*"))

    # Bonus: Upgrading a v0.5 unified-state host preserves .agents/coordination.json and .agents/goals/ without re-creating legacy lock/current
    v05_host = _seed_v048_repo(tmp_path, "v05-upgrade-host", goal_id="G60", fencing_token=14)
    assert _proto(v05_host, "migrate-v05", "--json").returncode == 0
    coord_before = (v05_host / ".agents" / "coordination.json").read_text(encoding="utf-8")
    goal_before = (v05_host / ".agents" / "goals" / "G60" / "GOAL.md").read_text(encoding="utf-8")
    r_upg = subprocess.run(
        ["sh", install_sh, str(v05_host), "--source-dir", str(git_src), "--expected-sha", clean_sha],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r_upg.returncode == 0, r_upg.stdout + r_upg.stderr
    assert (v05_host / ".agents" / "coordination.json").read_text(encoding="utf-8") == coord_before
    assert (v05_host / ".agents" / "goals" / "G60" / "GOAL.md").read_text(encoding="utf-8") == goal_before
    assert not (v05_host / ".agents" / "lock.json").exists()
    assert not (v05_host / ".agents" / "current").exists()


# contract: U5-C2
def test_install_sh_tmp_subdir_does_not_leak_parent_git_head(tmp_path: Path) -> None:
    """Regression for F12 .tmp/ parent-.git leak: a non-Git offline bundle inside a Git repo
    subdirectory MUST NOT inherit the parent repository's HEAD."""
    import shutil

    parent_repo = tmp_path / "parent-git-repo"
    parent_repo.mkdir()
    _git(parent_repo, "init", "-b", "main")
    _git(parent_repo, "config", "user.name", "Parent Dev")
    _git(parent_repo, "config", "user.email", "parent@example.com")
    (parent_repo / "README.md").write_text("# Parent Repo\n", encoding="utf-8")
    _git(parent_repo, "add", ".")
    _git(parent_repo, "commit", "-m", "parent commit")
    parent_head = _git(parent_repo, "rev-parse", "HEAD").stdout.strip().lower()

    # 1. Plain non-Git copy placed under parent_repo/.tmp/offline-forge (no bundle-meta.json)
    nested_unversioned = parent_repo / ".tmp" / "offline-forge"
    nested_unversioned.mkdir(parents=True)
    shutil.copytree(REPO_ROOT / "runtime", nested_unversioned / "runtime")
    shutil.copytree(REPO_ROOT / "templates", nested_unversioned / "templates")
    shutil.copy2(REPO_ROOT / "VERSION", nested_unversioned / "VERSION")

    target_a = tmp_path / "host-unversioned"
    target_a.mkdir()
    # --require-sha must fail rather than inheriting parent_head
    r_req = subprocess.run(
        [
            "sh",
            str(nested_unversioned / "templates" / "install.sh"),
            str(target_a),
            "--source-dir",
            str(nested_unversioned),
            "--require-sha",
        ],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r_req.returncode != 0
    assert "--require-sha" in r_req.stderr

    r_ok = subprocess.run(
        [
            "sh",
            str(nested_unversioned / "templates" / "install.sh"),
            str(target_a),
            "--source-dir",
            str(nested_unversioned),
        ],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
    ident_a = json.loads((target_a / ".agents" / "forge-install.json").read_text(encoding="utf-8"))
    assert ident_a["commit_sha"] is None
    assert ident_a["commit_sha"] != parent_head
    assert ident_a["source_ref"] == "local-unversioned"

    # 2. Signed offline bundle placed under parent_repo/.tmp/signed-bundle uses bundle-meta.json SHA, not parent_head
    bundle_sha = "1" * 40
    assert bundle_sha != parent_head
    nested_bundle, oob_sha256 = _build_signed_offline_bundle(
        parent_repo / ".tmp" / "signed-bundle", version="0.5.0", commit_sha=bundle_sha
    )
    target_b = tmp_path / "host-signed"
    target_b.mkdir()
    r_b = subprocess.run(
        [
            "sh",
            str(nested_bundle / "templates" / "install.sh"),
            str(target_b),
            "--offline",
            "--source-dir",
            str(nested_bundle),
            "--expected-sha",
            bundle_sha,
            "--expected-manifest-sha256",
            oob_sha256,
        ],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert r_b.returncode == 0, r_b.stdout + r_b.stderr
    ident_b = json.loads((target_b / ".agents" / "forge-install.json").read_text(encoding="utf-8"))
    assert ident_b["commit_sha"] == bundle_sha
    assert ident_b["source_origin"].startswith("offline-bundle:")


# contract: U5-C6
def test_counterexample_a_concise_natural_entrypoints_and_host_injection(tmp_path: Path) -> None:
    """Executable Counterexample A verification: root AGENTS.md and templates/{AGENTS,CLAUDE}.md
    stay <= 12 lines with the Forge natural entrypoint, and install.sh injects/preserves it cleanly."""
    root_agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    tpl_agents = (REPO_ROOT / "templates" / "AGENTS.md").read_text(encoding="utf-8")
    tpl_claude = (REPO_ROOT / "templates" / "CLAUDE.md").read_text(encoding="utf-8")

    assert tpl_agents == tpl_claude, "templates/AGENTS.md and templates/CLAUDE.md must stay identical"
    for label, content in (
        ("AGENTS.md", root_agents),
        ("templates/AGENTS.md", tpl_agents),
        ("templates/CLAUDE.md", tpl_claude),
    ):
        lines = content.splitlines()
        assert len(lines) <= 12, f"{label} exceeds 12 lines ({len(lines)})"
        assert "Forge" in content and "autonomous engineering" in content, f"{label} missing Forge identity"
        assert "integration_branch" in content, f"{label} missing integration_branch entrypoint"
        assert "proto.py project-decide --json" in content, f"{label} missing project-decide entrypoint"
        assert ".agents/skills/autodev-protocol/SKILL.md" in content, f"{label} missing SKILL.md entrypoint"

    # Fresh host receives pointer block; existing host preserves custom user rules idempotently
    host = tmp_path / "ce-a-host"
    host.mkdir()
    _git(host, "init", "-b", "main")
    custom_rules = "# My Host Repo\n\nAlways run make lint before pushing.\n"
    (host / "AGENTS.md").write_text(custom_rules, encoding="utf-8")

    for _ in range(2):
        res = subprocess.run(
            ["sh", str(REPO_ROOT / "templates" / "install.sh"), str(host), "--source-dir", str(REPO_ROOT)],
            env=_clean_env(),
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, res.stdout + res.stderr

    merged_agents = (host / "AGENTS.md").read_text(encoding="utf-8")
    created_claude = (host / "CLAUDE.md").read_text(encoding="utf-8")
    assert "Always run make lint before pushing." in merged_agents
    assert "<!-- FORGE:BEGIN -->" in merged_agents and "<!-- FORGE:END -->" in merged_agents
    assert "proto.py project-decide --json" in merged_agents
    assert "<!-- FORGE:BEGIN -->" in created_claude and "proto.py project-decide --json" in created_claude
    assert merged_agents.count("<!-- FORGE:BEGIN -->") == 1


# contract: U5-C1
def test_wave1_migrate_v05_adjusts_relative_markdown_links_for_strict_hygiene(tmp_path: Path) -> None:
    """migrate-v05 automatically adjusts repo-root-relative Markdown links (../../ -> ../../../)
    in GOAL/DECISIONS/HANDOFF.md so hygiene_check.py --strict-contracts passes with zero manual edits."""
    repo = _seed_v048_repo(tmp_path, "mig-links-repo", goal_id="G60", fencing_token=3)
    (repo / "docs").mkdir(parents=True, exist_ok=True)
    (repo / "docs" / "spec.md").write_text("# Spec\n", encoding="utf-8")
    (repo / "README.md").write_text("# Repo\n\nSee [Spec](docs/spec.md).\n", encoding="utf-8")
    (repo / ".agents/current/GOAL.md").write_text(
        "# Goal G60\n\nSee [Spec](../../docs/spec.md#top) and [README](../../README.md).\n",
        encoding="utf-8",
    )
    (repo / ".agents/current/DECISIONS.md").write_text(
        "# Decisions\n\nRef: [Spec](../../docs/spec.md).\n",
        encoding="utf-8",
    )
    (repo / ".agents/current/HANDOFF.md").write_text(
        "# Handoff\n\nNext: [README](../../README.md).\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed links")

    mig = _proto(repo, "migrate-v05", "--json")
    assert mig.returncode == 0, mig.stdout + mig.stderr
    payload = json.loads(mig.stdout)
    assert payload["migrated"] is True
    assert len(payload.get("adjusted_link_files") or []) == 3

    goal_md = (repo / ".agents/goals/G60/GOAL.md").read_text(encoding="utf-8")
    assert "](../../../docs/spec.md#top)" in goal_md
    assert "](../../../README.md)" in goal_md
    assert "](../../../docs/spec.md)" in (repo / ".agents/goals/G60/DECISIONS.md").read_text(encoding="utf-8")
    assert "](../../../README.md)" in (repo / ".agents/goals/G60/HANDOFF.md").read_text(encoding="utf-8")

    hyg = subprocess.run(
        [sys.executable, str(REPO_ROOT / "runtime/scripts/hygiene_check.py"), "--repo-root", str(repo), "--strict-contracts"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert hyg.returncode == 0, hyg.stdout + hyg.stderr


# contract: U5-C1
def test_wave1_unified_deliver_result_t999_release_scope_and_leak_free_paths(tmp_path: Path) -> None:
    """Unified state Driver-Worker path convergence:
    - deliver-result allows T999 to create/update .agents/goals/<gid>/RELEASE.json ONLY when in write_scope;
    - non-T999 tasks touching RELEASE.json remain hard-rejected with WORKER_STATE_TAMPERED;
    - recover-preclaim and dispatch operate leak-free on .agents/coordination.json + .agents/goals/<gid>/."""
    repo = _seed_v048_repo(tmp_path, "unified-dw-repo", goal_id="G61", fencing_token=4)
    (repo / ".agents/current/TASKS.yaml").write_text(
        "goal_id: G61\n"
        "tasks:\n"
        "  - id: T101\n"
        "    title: Normal task\n"
        "    phase: P1\n"
        "    status: TODO\n"
        "    depends_on: []\n"
        "    write_scope: [src/**]\n"
        "    verify_cmd: \"python3 -c 'print(1)'\"\n"
        "    fail_count: 0\n"
        "    review_rounds: 0\n"
        "    last_error: null\n"
        "  - id: T999\n"
        "    title: Release validation\n"
        "    phase: P2\n"
        "    status: TODO\n"
        "    depends_on: [T101]\n"
        "    write_scope: [.agents/goals/G61/RELEASE.json]\n"
        "    verify_cmd: \"python3 -c 'print(1)'\"\n"
        "    fail_count: 0\n"
        "    review_rounds: 0\n"
        "    last_error: null\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "seed tasks")
    assert _proto(repo, "migrate-v05", "--json").returncode == 0
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "migrated to unified")

    # 1. dispatch emits unified paths without .agents/lock.json or .agents/current/ leaks
    disp = _proto(repo, "dispatch", "--owner", "worker-1", "--driver-managed", "--json")
    assert disp.returncode == 0, disp.stdout + disp.stderr
    disp_data = json.loads(disp.stdout)
    assert ".agents/coordination.json" in disp_data["worker_prompt"]
    assert ".agents/goals/G61/" in disp_data["worker_prompt"]
    assert ".agents/lock.json" not in disp_data["worker_prompt"]
    assert ".agents/current/" not in disp_data["worker_prompt"]

    # 2. recover-preclaim restores uncommitted .agents/coordination.json cleanly
    coord_p = repo / ".agents/coordination.json"
    orig_coord = coord_p.read_text(encoding="utf-8")
    coord_p.write_text(orig_coord + "\n", encoding="utf-8")
    rec = _proto(repo, "recover-preclaim", "--json")
    assert rec.returncode == 0, rec.stdout + rec.stderr
    rec_data = json.loads(rec.stdout)
    assert rec_data["recovered"] is True
    assert rec_data["restored_file"] == ".agents/coordination.json"

    # 3. Non-T999 task (T101) tampering with RELEASE.json MUST be hard-rejected
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert _proto(repo, "lock", "--owner", "w1", "--task-id", "T101").returncode == 0
    _git(repo, "add", ".agents/coordination.json")
    _git(repo, "commit", "-m", "lock T101")
    lock_view, _ = coordination.read_lock_view(repo)
    (repo / ".agents/goals/G61/RELEASE.json").write_text('{"tamper": true}\n', encoding="utf-8")
    res_bad_file = tmp_path / "res_t101.json"
    res_bad_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "delivery_type": "implement",
                "task_id": "T101",
                "owner": "w1",
                "epoch": lock_view["fencing_token"],
                "base_sha": base_sha,
                "verdict": "PASS",
                "summary": "tried to tamper RELEASE.json",
            }
        ),
        encoding="utf-8",
    )
    deliv_bad = _proto(
        repo,
        "deliver-result",
        "--result-file",
        str(res_bad_file),
        "--owner",
        "w1",
        "--expected-epoch",
        str(lock_view["fencing_token"]),
        "--base-sha",
        base_sha,
        "--json",
    )
    assert deliv_bad.returncode != 0
    assert "WORKER_STATE_TAMPERED" in deliv_bad.stdout
    (repo / ".agents/goals/G61/RELEASE.json").unlink()
    assert _proto(repo, "unlock").returncode == 0

    # 4. T999 with RELEASE.json explicitly in write_scope IS allowed to create/update RELEASE.json
    tasks_p = repo / ".agents/goals/G61/TASKS.yaml"
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE", 1), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "complete T101")
    base_t999 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    assert _proto(repo, "lock", "--owner", "w-rel", "--task-id", "T999").returncode == 0
    _git(repo, "add", ".agents/coordination.json")
    _git(repo, "commit", "-m", "lock T999")
    lock_t999, _ = coordination.read_lock_view(repo)
    (repo / ".agents/goals/G61/RELEASE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G61", "verdict": "PASS"}) + "\n",
        encoding="utf-8",
    )
    res_t999_file = tmp_path / "res_t999.json"
    res_t999_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "delivery_type": "accept",
                "task_id": "T999",
                "owner": "w-rel",
                "epoch": lock_t999["fencing_token"],
                "base_sha": base_t999,
                "verdict": "PASS",
                "evidence_refs": [".agents/goals/G61/RELEASE.json"],
                "summary": "Release accepted with RELEASE.json",
            }
        ),
        encoding="utf-8",
    )
    deliv_ok = _proto(
        repo,
        "deliver-result",
        "--result-file",
        str(res_t999_file),
        "--owner",
        "w-rel",
        "--expected-epoch",
        str(lock_t999["fencing_token"]),
        "--base-sha",
        base_t999,
        "--json",
    )
    assert deliv_ok.returncode == 0, deliv_ok.stdout + deliv_ok.stderr
    assert json.loads(deliv_ok.stdout[deliv_ok.stdout.index("{"):])["ok"] is True


# contract: U5-C2
def test_wave1_verify_artifact_binds_real_git_candidate_and_digest(tmp_path: Path) -> None:
    """verify-artifact in acceptance phase verifies bound candidate_sha and verification_input_digest
    against actual Git repo state, rejecting stale/drifted artifacts while preserving archive semantics."""
    repo = _seed_v048_repo(tmp_path, "bind-art-repo", goal_id="G62", fencing_token=2)
    assert _proto(repo, "migrate-v05", "--json").returncode == 0
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial app")
    head_v1 = _git(repo, "rev-parse", "HEAD").stdout.strip()

    ev_file = repo / ".agents/goals/G62/evidence/report.txt"
    ev_file.parent.mkdir(parents=True, exist_ok=True)
    ev_file.write_bytes(b"verified-output-v1")
    real_sha = hashlib.sha256(b"verified-output-v1").hexdigest()
    vid_v1 = coordination.compute_repo_verification_input_digest(repo, goal_id="G62", ref="HEAD")["verification_input_digest"]

    spec_path = tmp_path / "local_bound.json"
    spec_path.write_text(
        json.dumps(
            {
                "artifact": ".agents/goals/G62/evidence/report.txt",
                "sha256": real_sha,
                "goal_id": "G62",
                "candidate_sha": head_v1,
                "verification_input_digest": vid_v1,
            }
        ),
        encoding="utf-8",
    )
    ok_res = _proto(repo, "verify-artifact", "--from-json", str(spec_path), "--phase", "acceptance", "--json")
    assert ok_res.returncode == 0, ok_res.stdout + ok_res.stderr
    assert json.loads(ok_res.stdout)["verdict"] == "PASS"

    # Mutate product file & commit -> HEAD and verification_input_digest drift; acceptance MUST reject
    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "product drift")
    bad_cand = _proto(repo, "verify-artifact", "--from-json", str(spec_path), "--phase", "acceptance", "--json")
    assert bad_cand.returncode == 1
    assert json.loads(bad_cand.stdout)["reason"] == "CANDIDATE_SHA_MISMATCH"

    # Even if candidate_sha is updated to new HEAD, stale verification_input_digest MUST fail
    head_v2 = _git(repo, "rev-parse", "HEAD").stdout.strip()
    spec_path.write_text(
        json.dumps(
            {
                "artifact": ".agents/goals/G62/evidence/report.txt",
                "sha256": real_sha,
                "goal_id": "G62",
                "candidate_sha": head_v2,
                "verification_input_digest": vid_v1,
            }
        ),
        encoding="utf-8",
    )
    bad_vid = _proto(repo, "verify-artifact", "--from-json", str(spec_path), "--phase", "acceptance", "--json")
    assert bad_vid.returncode == 1
    assert json.loads(bad_vid.stdout)["reason"] == "VERIFICATION_INPUT_DIGEST_MISMATCH"
