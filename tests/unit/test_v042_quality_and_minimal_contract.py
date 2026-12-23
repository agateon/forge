"""Contract tests for Forge v0.4.2 T602 (F6-C1, F6-C3):
- Minimal-sufficient authority_files vs. explicit context_expansion_triggers & gate deduplication.
- Professional engineering quality_obligations, anti_exemption_rule, Goal authority_refs & bdd_criteria.
- Slimmed worker_prompt with instruction_bytes reporting in proto.py dispatch.
- Structured engineering quality_dimensions in record-review without aesthetic hard blocking.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "templates/install.sh"
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))

from forge_lib import auto_exec  # noqa: E402


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k != "BASH_ENV"}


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


def _init_host(tmp_path: Path, name: str) -> Path:
    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Tester")
    _git(host, "config", "user.email", "tester@example.com")
    (host / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (host / "docs").mkdir(exist_ok=True)
    (host / "docs/spec.md").write_text("# Spec\n", encoding="utf-8")
    (host / "src").mkdir(exist_ok=True)
    (host / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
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

    goal_spec = {
        "goal_id": "G20",
        "title": "Minimal Contract Host Goal",
        "summary": "Verify minimal vs expanded dispatch and structured quality review.",
        "authority_refs": ["README.md", "docs/spec.md"],
        "clauses": [{"id": "G20-C1", "text": "Implement core module cleanly"}],
        "tasks": [
            {
                "id": "T101",
                "title": "Implement core handler",
                "status": "TODO",
                "depends_on": [],
                "write_scope": ["src/app.py"],
                "bdd_criteria": [
                    "Handler keeps single authority",
                    "Unit tests pass with zero regression",
                ],
                "verify_cmd": "python3 -c 'print(1)'",
                "clauses": ["G20-C1"],
            }
        ],
    }
    spec_file = tmp_path / f"{name}_goal.json"
    spec_file.write_text(json.dumps(goal_spec), encoding="utf-8")
    init_res = _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "none", "--unlock")
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr

    # Mark T000 DONE so routine task T101 is next claimable
    tasks_path = host / ".agents/current/TASKS.yaml"
    tasks_text = tasks_path.read_text(encoding="utf-8")
    tasks_path.write_text(tasks_text.replace("    status: TODO\n", "    status: DONE\n", 1), encoding="utf-8")

    # Add an Acceptance authorization line to GOAL.md to verify parser ignores it
    goal_path = host / ".agents/current/GOAL.md"
    goal_text = goal_path.read_text(encoding="utf-8")
    goal_path.write_text(
        goal_text.replace(
            "## Acceptance Clauses",
            "- Acceptance authorization: User-approved Goal G20\n\n## Acceptance Clauses",
        ),
        encoding="utf-8",
    )

    _git(host, "add", ".")
    _git(host, "commit", "-m", "install forge and seed G20")
    return host


# contract: F6-C3
def test_minimal_vs_expanded_authority_files_triggers_and_gate_deduplication() -> None:
    """Routine slices get minimal authority_files without PROTOCOL.md; trigger conditions expand context and deduplicate gates."""
    common = dict(
        action="DISPATCH",
        project_action="EXECUTE_SLICE",
        execution_mode="AGENT",
        mode="IMPLEMENT",
        goal_id="F6",
        fencing_token=10,
        next_epoch=11,
        branch="dev/auto-dev",
        worker_owner="coord-e11-implement-T101",
    )

    # Routine slice -> minimal scope, no PROTOCOL.md
    minimal = auto_exec.build_execution_contract(
        **common,
        task_id="T101",
        write_scope=["src/a.py", "tests/test_a.py"],
        verify_cmd="python3 .agents/scripts/proto.py check",
    )
    assert minimal["context_scope"] == "minimal"
    assert minimal["context_expansion_triggers"] == []
    assert minimal["authority_files"] == list(auto_exec.MINIMAL_AUTHORITY_FILES)
    assert ".agents/PROTOCOL.md" not in minimal["authority_files"]
    # required_gates deduplicated (proto.py check appears once)
    assert minimal["required_gates"].count("python3 .agents/scripts/proto.py check") == 1
    assert minimal["required_gates"][0] == "python3 .agents/scripts/proto.py check"

    # Trigger cases -> expanded scope with PROTOCOL.md
    trigger_cases = [
        ("T001", "EXECUTE_SLICE", ["a.py"], 0, 0, "kickoff_review"),
        ("T998", "EXECUTE_SLICE", ["a.py"], 0, 0, "goal_convergence"),
        ("T999", "EXECUTE_SLICE", ["a.py"], 0, 0, "target_acceptance"),
        ("", "RELEASE_OR_RECOVER", [], 0, 0, "release_or_recovery"),
        ("", "TRIAGE_AND_INIT_GOAL", [], 0, 0, "project_rollover_or_triage"),
        ("T101", "EXECUTE_SLICE", ["a.py"], 1, 0, "repeated_failure"),
        ("T101", "EXECUTE_SLICE", ["a.py"], 0, 1, "review_rework"),
        ("T101", "EXECUTE_SLICE", [f"f{i}.py" for i in range(6)], 0, 0, "broad_write_scope"),
    ]
    for tid, pact, scope, fcnt, rrounds, expected_trigger in trigger_cases:
        ec = auto_exec.build_execution_contract(
            action="DISPATCH",
            project_action=pact,
            execution_mode="AGENT",
            mode="IMPLEMENT",
            task_id=tid,
            goal_id="F6",
            fencing_token=10,
            next_epoch=11,
            branch="dev/auto-dev",
            worker_owner="coord-e11",
            write_scope=scope,
            verify_cmd="pytest -q",
            fail_count=fcnt,
            review_rounds=rrounds,
        )
        assert ec["context_scope"] == "expanded", f"Expected expanded for {expected_trigger}"
        assert expected_trigger in ec["context_expansion_triggers"]
        assert ".agents/PROTOCOL.md" in ec["authority_files"]
        if tid == "T999" or pact == "RELEASE_OR_RECOVER":
            assert ".agents/RELEASE-ACCEPTANCE.md" in ec["authority_files"]
        else:
            assert ".agents/RELEASE-ACCEPTANCE.md" not in ec["authority_files"]


# contract: F6-C1
# contract: F6-C3
def test_role_tailored_quality_obligations_and_anti_exemption_rule() -> None:
    """execution_contract emits role-tailored quality_obligations and concise anti_exemption_rule."""
    for mode, action, expected_role in (
        ("IMPLEMENT", "DISPATCH", "implementer"),
        ("REVIEW", "DISPATCH", "reviewer"),
        ("", "DISPATCH", "coordinator"),
        ("", "STOP", "none"),
    ):
        ec = auto_exec.build_execution_contract(
            action=action,
            project_action="EXECUTE_SLICE" if action == "DISPATCH" else "WAIT_FOR_WORK",
            execution_mode="AGENT" if action == "DISPATCH" else "STOP",
            mode=mode,
            task_id="T101" if mode else "",
            goal_id="F6",
            fencing_token=5,
            next_epoch=6,
            branch="dev/auto-dev",
            worker_owner="coord-e6" if action == "DISPATCH" else "",
            write_scope=["src/app.py"] if mode else [],
            verify_cmd="pytest -q" if mode else "",
        )
        assert ec["role"] == expected_role
        obligations = ec["quality_obligations"]
        if expected_role == "none":
            assert obligations == []
        else:
            assert 3 <= len(obligations) <= 4
            joined = " ".join(obligations).lower()
            assert "4-axis" in joined
            assert "complexity" in joined
        assert "sandbox/environment limit" in ec["anti_exemption_rule"]
        assert "full failure stack" in ec["anti_exemption_rule"]


# contract: F6-C1
# contract: F6-C3
def test_dispatch_minimal_vs_expanded_instruction_bytes_authority_refs_and_slim_prompt(tmp_path: Path) -> None:
    """proto.py dispatch surfaces authority_refs, bdd_criteria, quality_obligations, anti_exemption_rule, and reduced static bytes on minimal slices."""
    host = _init_host(tmp_path, "dispatch-min-exp")

    # 1. Routine slice T101 -> minimal context_scope
    d_min = _proto(host, "dispatch", "--owner", "coord-1", "--adapter", "local-cli", "--json")
    assert d_min.returncode == 0, d_min.stdout + d_min.stderr
    p_min = json.loads(d_min.stdout)
    assert p_min["action"] == "DISPATCH"
    assert p_min["task_id"] == "T101"

    ec_min = p_min["execution_contract"]
    assert ec_min["context_scope"] == "minimal"
    assert ec_min["context_expansion_triggers"] == []
    assert ec_min["authority_files"] == list(auto_exec.MINIMAL_AUTHORITY_FILES)
    assert ec_min["authority_refs"] == ["README.md", "docs/spec.md"]
    assert ec_min["bdd_criteria"] == [
        "Handler keeps single authority",
        "Unit tests pass with zero regression",
    ]
    assert len(ec_min["quality_obligations"]) == 4
    assert "sandbox/environment limit" in ec_min["anti_exemption_rule"]

    ib_min = p_min["instruction_bytes"]
    assert ib_min["context_scope"] == "minimal"
    assert ib_min["worker_prompt_bytes"] == len(p_min["worker_prompt"].encode("utf-8"))
    assert ib_min["execution_contract_bytes"] > 0
    assert ib_min["authority_files_static_bytes"] > 0

    wp = p_min["worker_prompt"]
    assert p_min["worker_owner"] in wp
    assert p_min["base_sha"] in wp
    assert "README.md, docs/spec.md" in wp
    assert "Handler keeps single authority" in wp
    assert "Quality (implementer):" in wp
    assert "Anti-exemption:" in wp
    assert "proto.py lock --owner" in wp
    assert "proto.py unlock --write-commit-msg" in wp
    assert ".agents/PROTOCOL.md" not in wp

    # 2. Bump fail_count to 1 on T101 -> triggers repeated_failure expansion
    tasks_path = host / ".agents/current/TASKS.yaml"
    tasks_path.write_text(
        tasks_path.read_text(encoding="utf-8").replace("    fail_count: 0\n", "    fail_count: 1\n"),
        encoding="utf-8",
    )
    d_exp = _proto(host, "dispatch", "--owner", "coord-1", "--adapter", "local-cli", "--json")
    assert d_exp.returncode == 0, d_exp.stdout + d_exp.stderr
    p_exp = json.loads(d_exp.stdout)

    ec_exp = p_exp["execution_contract"]
    assert ec_exp["context_scope"] == "expanded"
    assert "repeated_failure" in ec_exp["context_expansion_triggers"]
    assert ".agents/PROTOCOL.md" in ec_exp["authority_files"]

    ib_exp = p_exp["instruction_bytes"]
    assert ib_exp["context_scope"] == "expanded"
    protocol_size = (host / ".agents/PROTOCOL.md").stat().st_size
    assert ib_exp["authority_files_static_bytes"] == ib_min["authority_files_static_bytes"] + protocol_size
    assert ib_min["authority_files_static_bytes"] < ib_exp["authority_files_static_bytes"]


# contract: F6-C1
def test_structured_quality_dimensions_in_record_review_never_block_on_concern(tmp_path: Path) -> None:
    """record-review records optional quality_dimensions without turning CONCERN or P2/P3 into hard blockers."""
    # Direct function evaluation: CONCERN on all 4 dimensions + P2 finding => PASS (non-blocking)
    grading = auto_exec.evaluate_review_findings(
        [{"severity": "P2", "message": "Consider extracting helper"}],
        required_obligations_passed=True,
        quality_dimensions={
            "design_boundaries": "PASS",
            "complexity_control": "CONCERN",
            "four_axis_impact": "CONCERN",
            "evidence_sufficiency": "N/A",
        },
    )
    assert grading["verdict"] == "PASS"
    assert grading["blocking"] is False
    assert grading["quality_dimensions"] == {
        "design_boundaries": "PASS",
        "complexity_control": "CONCERN",
        "four_axis_impact": "CONCERN",
        "evidence_sufficiency": "N/A",
    }

    # P1 finding still blocks even when all quality_dimensions are PASS
    grading_p1 = auto_exec.evaluate_review_findings(
        [{"severity": "P1", "message": "Missing contract invariant"}],
        required_obligations_passed=True,
        quality_dimensions={"design_boundaries": "PASS"},
    )
    assert grading_p1["verdict"] == "REJECT"
    assert grading_p1["blocking"] is True
    assert grading_p1["quality_dimensions"] == {"design_boundaries": "PASS"}

    # Invalid dimension key or value raises ValueError
    with pytest.raises(ValueError, match="Invalid quality dimension"):
        auto_exec.evaluate_review_findings([], quality_dimensions={"style_score": "PASS"})
    with pytest.raises(ValueError, match="Invalid quality dimension value"):
        auto_exec.evaluate_review_findings([], quality_dimensions={"design_boundaries": "FAIL"})

    # CLI end-to-end via proto.py record-review with --quality-dimension and --quality-dimensions-json
    host = _init_host(tmp_path, "review-qdims")
    r1 = _proto(
        host,
        "record-review",
        "--task-id",
        "T101",
        "--node",
        "reviewer-1",
        "--commit",
        "HEAD",
        "--summary",
        "Non-blocking complexity concern recorded",
        "--finding",
        "P2:Minor duplication in helper",
        "--quality-dimension",
        "design_boundaries=PASS",
        "--quality-dimension",
        "complexity_control=CONCERN",
        "--json",
    )
    assert r1.returncode == 0, r1.stdout + r1.stderr
    e1 = json.loads(r1.stdout)
    assert e1["action"] == "review_pass"
    assert e1["review_grading"]["verdict"] == "PASS"
    assert e1["review_grading"]["blocking"] is False
    assert e1["review_grading"]["quality_dimensions"] == {
        "design_boundaries": "PASS",
        "complexity_control": "CONCERN",
    }

    r2 = _proto(
        host,
        "record-review",
        "--task-id",
        "T101",
        "--node",
        "reviewer-2",
        "--commit",
        "HEAD",
        "--summary",
        "JSON quality dimensions with required failure",
        "--quality-dimensions-json",
        json.dumps({"four_axis_impact": "CONCERN", "evidence_sufficiency": "PASS"}),
        "--required-obligations-failed",
        "--json",
    )
    assert r2.returncode == 0, r2.stdout + r2.stderr
    e2 = json.loads(r2.stdout)
    assert e2["action"] == "review_reject"
    assert e2["review_grading"]["blocking"] is True
    assert e2["review_grading"]["quality_dimensions"] == {
        "four_axis_impact": "CONCERN",
        "evidence_sufficiency": "PASS",
    }

    # Invalid CLI quality dimension fails cleanly
    r_bad = _proto(
        host,
        "record-review",
        "--task-id",
        "T101",
        "--node",
        "reviewer-3",
        "--commit",
        "HEAD",
        "--summary",
        "Invalid dimension",
        "--quality-dimension",
        "unknown_dim=PASS",
    )
    assert r_bad.returncode == 1
