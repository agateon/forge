"""Executable contract baseline tests for Goal U5 (Forge v0.5.0 -> v0.5.1 -> v0.5.2).

Dynamically resolves the active Goal U5 directory so the suite stays green:
- before v0.5.0 migration (`.agents/current/`),
- after v0.5.0 migration (`.agents/goals/U5/`), and
- after final archival into `.agents/archive/U5/` (gracefully skipping active-goal checks).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ARCH_DOC = REPO_ROOT / "docs" / "research" / "v0.5-unified-product-architecture.md"
PROVENANCE_DOC = REPO_ROOT / "docs" / "research" / "consolidation-provenance.md"
F12_FINDINGS_DOC = REPO_ROOT / ".agents" / "archive" / "F12" / "evidence" / "f12-abort-findings.md"
BUMP_SCRIPT = REPO_ROOT / "scripts" / "bump_version.py"
PROTO_SCRIPT = REPO_ROOT / ".agents" / "scripts" / "proto.py"

EXPECTED_CLAUSES = tuple(f"U5-C{i}" for i in range(1, 7))
CLAUSE_LINE_RE = re.compile(r"^- \*\*(U5-C\d+)\*\*:\s*(.+)$")
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def _resolve_u5_goal_dir() -> tuple[str, Path | None]:
    """Return (state, path) for Goal U5 across pre-migration, post-migration, and archived layouts."""
    current_dir = REPO_ROOT / ".agents" / "current"
    current_goal = current_dir / "GOAL.md"
    if current_goal.is_file():
        text = current_goal.read_text(encoding="utf-8")
        if "Goal U5:" in text or "U5-C1" in text:
            return "active", current_dir

    migrated_dir = REPO_ROOT / ".agents" / "goals" / "U5"
    if (migrated_dir / "GOAL.md").is_file():
        return "active", migrated_dir

    archived_dir = REPO_ROOT / ".agents" / "archive" / "U5"
    if (archived_dir / "GOAL.md").is_file():
        return "archived", archived_dir

    return "missing", None


def _require_active_u5_dir() -> Path:
    state, goal_dir = _resolve_u5_goal_dir()
    if state == "archived":
        pytest.skip("Goal U5 has been archived into .agents/archive/U5/; skipping active-goal check.")
    if state != "active" or goal_dir is None:
        pytest.skip("Goal U5 is not currently active in .agents/current/ or .agents/goals/U5/.")
    return goal_dir


def _parse_goal_clauses(goal_text: str) -> dict[str, str]:
    clauses: dict[str, str] = {}
    for line in goal_text.splitlines():
        m = CLAUSE_LINE_RE.match(line.strip())
        if m:
            clauses[m.group(1)] = m.group(2).strip()
    return clauses


def _parse_arch_section_81(arch_text: str) -> dict[str, tuple[str, str]]:
    """Extract (product_promise, acceptance_criteria) for U5-C1..U5-C6 from §8.1 table."""
    in_81 = False
    rows: dict[str, tuple[str, str]] = {}
    for line in arch_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("### 8.1 "):
            in_81 = True
            continue
        if in_81 and stripped.startswith("### "):
            break
        if not in_81 or not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) < 3:
            continue
        m = re.search(r"\b(U5-C\d+)\b", cells[0])
        if m:
            rows[m.group(1)] = (cells[1], cells[2])
    return rows


def _load_tasks_yaml(tasks_path: Path) -> dict[str, Any]:
    """Load TASKS.yaml using proto.py's authoritative parser (no external PyYAML dependency)."""
    scripts_dir = str(REPO_ROOT / ".agents" / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import proto  # type: ignore[import-not-found]

    return proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))


# contract: U5-C1
def test_u5_c1_verbatim_inheritance_and_acceptance_schema() -> None:
    """Verify U5-C1..U5-C6 verbatim inheritance across GOAL.md, ACCEPTANCE.json, and architecture §8.1."""
    arch_rows = _parse_arch_section_81(ARCH_DOC.read_text(encoding="utf-8"))
    assert tuple(sorted(arch_rows)) == EXPECTED_CLAUSES

    goal_dir = _require_active_u5_dir()
    goal_clauses = _parse_goal_clauses((goal_dir / "GOAL.md").read_text(encoding="utf-8"))
    assert tuple(sorted(goal_clauses)) == EXPECTED_CLAUSES

    acceptance_path = goal_dir / "ACCEPTANCE.json"
    assert acceptance_path.is_file(), f"Missing {acceptance_path}"
    acceptance = json.loads(acceptance_path.read_text(encoding="utf-8"))

    assert acceptance.get("schema_version") == 1
    assert acceptance.get("goal_id") == "U5"
    obligations = acceptance.get("obligations")
    assert isinstance(obligations, dict)
    assert tuple(sorted(obligations)) == EXPECTED_CLAUSES

    for cid in EXPECTED_CLAUSES:
        ob = obligations[cid]
        assert ob.get("applicability") == "REQUIRED", f"{cid} must be REQUIRED"
        assert ob.get("environment") == "TARGET", f"{cid} must require TARGET environment"
        assert ob.get("criterion") == goal_clauses[cid], f"{cid} criterion diverged from GOAL.md"

    # Stage verification (v0.5.0 / v0.5.1) must be explicitly distinguished from final joint v0.5.2 seal.
    seal_policy = acceptance.get("stage_vs_final_seal_policy")
    assert isinstance(seal_policy, dict)
    stage_gates = seal_policy.get("stage_gates", {})
    assert stage_gates.get("v0.5.0", {}).get("replaces_final_seal") is False
    assert stage_gates.get("v0.5.1", {}).get("replaces_final_seal") is False
    final_seal = seal_policy.get("final_release_seal", {})
    assert final_seal.get("version") == "v0.5.2"
    assert tuple(sorted(final_seal.get("required_obligations", []))) == EXPECTED_CLAUSES

    # Historical UNOBSERVED / UNKNOWN ledger preservation policy must be explicit.
    ledger_policy = acceptance.get("historical_unobserved_ledger_policy")
    assert isinstance(ledger_policy, dict)
    assert ledger_policy.get("preserve_unobserved_and_unknown") is True
    assert ledger_policy.get("forbid_retroactive_fabrication") is True

    # U5-C1 specific normative anchors from §8.1 must remain intact without weakening.
    u5_c1 = obligations["U5-C1"]["criterion"]
    promise_c1, criteria_c1 = arch_rows["U5-C1"]
    assert promise_c1 in u5_c1
    assert "跨节点能力组合准入通过" in criteria_c1 and "跨节点能力组合准入通过" in u5_c1
    assert "缺必需能力或断交接被拒绝" in u5_c1
    assert "goal_obligation_digest" in u5_c1


# contract: U5-C2
def test_u5_c2_real_host_closed_loop_and_offline_anchor_non_weakening() -> None:
    """Verify U5-C2 preserves Agateon/Recteon real-host closed-loop, dual-phase evidence, and offline anchor."""
    arch_rows = _parse_arch_section_81(ARCH_DOC.read_text(encoding="utf-8"))
    promise_c2, criteria_c2 = arch_rows["U5-C2"]
    assert "Agateon/Recteon" in criteria_c2

    goal_dir = _require_active_u5_dir()
    goal_clauses = _parse_goal_clauses((goal_dir / "GOAL.md").read_text(encoding="utf-8"))
    acceptance = json.loads((goal_dir / "ACCEPTANCE.json").read_text(encoding="utf-8"))
    c2_criterion = acceptance["obligations"]["U5-C2"]["criterion"]

    assert c2_criterion == goal_clauses["U5-C2"]
    assert promise_c2 in c2_criterion
    for required_phrase in (
        "真实宿主（Agateon/Recteon）",
        "观察→自主发现→修改→可比重验→独立复核",
        "交互/视觉 + 动态/性能或模型行为各 ≥1 例",
        "验收期外部制品篡改/过期/不可读/错环境拒绝放行",
        "归档期不因临时制品过期误报",
        "install.sh --expected-sha",
        ".tmp/",
    ):
        assert required_phrase in c2_criterion, f"U5-C2 weakened: missing {required_phrase!r}"


# contract: U5-C3
def test_u5_c3_tasks_dag_acyclicity_and_post_migration_write_scope() -> None:
    """Verify TASKS.yaml DAG is acyclic, rooted at T001, and aligns post-migration .agents/goals/U5/ scopes."""
    goal_dir = _require_active_u5_dir()
    parsed = _load_tasks_yaml(goal_dir / "TASKS.yaml")
    assert parsed.get("goal_id") == "U5"

    tasks = parsed.get("tasks", [])
    task_map = {str(t["id"]): t for t in tasks}
    assert {"T000", "T001", "T501", "T504", "T507", "T509", "T998", "T999"} <= set(task_map)

    # Full DFS cycle detection and dependency existence check.
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

    def _dfs(tid: str) -> None:
        state[tid] = 1
        for dep in task_map[tid].get("depends_on") or []:
            assert dep in task_map, f"Task {tid} depends on unknown task {dep}"
            dep_state = state.get(dep, 0)
            assert dep_state != 1, f"Dependency cycle detected at {tid} -> {dep}"
            if dep_state == 0:
                _dfs(dep)
        state[tid] = 2

    for tid in task_map:
        if state.get(tid, 0) == 0:
            _dfs(tid)

    # Every functional task after T001 must transitively depend on T001 (kickoff review non-bypass).
    def _depends_on(tid: str, target: str) -> bool:
        seen: set[str] = set()
        stack = list(task_map[tid].get("depends_on") or [])
        while stack:
            cur = stack.pop()
            if cur == target:
                return True
            if cur not in seen:
                seen.add(cur)
                stack.extend(task_map[cur].get("depends_on") or [])
        return False

    for tid in task_map:
        if tid not in {"T000", "T001"}:
            assert _depends_on(tid, "T001"), f"Task {tid} bypasses kickoff review T001"

    # Pre-migration stage-1 evidence lives under .agents/current/evidence/**;
    # post-migration tasks (T507, T509, T998, T999) MUST target .agents/goals/U5/**.
    assert ".agents/current/evidence/**" in (task_map["T504"].get("write_scope") or [])
    for post_mig_tid in ("T507", "T509", "T998", "T999"):
        scope = task_map[post_mig_tid].get("write_scope") or []
        assert any(p.startswith(".agents/goals/U5/") for p in scope), (
            f"{post_mig_tid} must declare post-migration .agents/goals/U5/ write_scope"
        )
        assert not any(p.startswith(".agents/current/") for p in scope), (
            f"{post_mig_tid} must not write to legacy .agents/current/ after v0.5.0 migration"
        )
    assert ".agents/goals/U5/RELEASE.json" in (task_map["T999"].get("write_scope") or [])


# contract: U5-C4
def test_u5_c4_pre_promotion_gate_separation_and_anti_piggyback_anchor() -> None:
    """Verify pre-promotion gates are separated from post-release controller promotion and U5-C4 anchors hold."""
    goal_dir = _require_active_u5_dir()
    parsed = _load_tasks_yaml(goal_dir / "TASKS.yaml")
    task_map = {str(t["id"]): t for t in parsed.get("tasks", [])}

    for gate_tid in ("T504", "T507", "T999"):
        title = str(task_map[gate_tid].get("title", ""))
        bdd = " ".join(str(x) for x in (task_map[gate_tid].get("bdd_criteria") or []))
        assert "Pre-Promotion Gate" in title, f"{gate_tid} must explicitly mark Pre-Promotion Gate"
        assert "Executed Separately on main" in title, f"{gate_tid} must separate post-release promotion on main"
        assert "separate" in bdd.lower() and "main" in bdd, (
            f"{gate_tid} BDD must separate pre-promotion gate from post-release main tag/promotion"
        )

    acceptance = json.loads((goal_dir / "ACCEPTANCE.json").read_text(encoding="utf-8"))
    c4_criterion = acceptance["obligations"]["U5-C4"]["criterion"]
    for required_phrase in (
        "verification_input_digest",
        "lease_epoch",
        "不相交文件但共享契约冲突",
        "UNACCEPTED_GOAL_PIGGYBACK",
    ):
        assert required_phrase in c4_criterion, f"U5-C4 weakened: missing {required_phrase!r}"

    t508_bdd = " ".join(str(x) for x in (task_map["T508"].get("bdd_criteria") or []))
    assert "UNACCEPTED_GOAL_PIGGYBACK" in t508_bdd


# contract: U5-C5
def test_u5_c5_f12_counterexample_evidence_and_regression_tracking() -> None:
    """Verify archived F12 counterexample evidence is preserved and U5-C5 deterministic regression is tracked."""
    assert F12_FINDINGS_DOC.is_file(), "Missing archived F12 counterexample findings"
    f12_text = F12_FINDINGS_DOC.read_text(encoding="utf-8")
    for needle in (
        "templates/install.sh",
        ".tmp/",
        "docs/research/experiments/README.md",
        "Counterexample A",
        "Counterexample B",
        "U5-C1",
        "U5-C6",
    ):
        assert needle in f12_text, f"F12 archived evidence missing {needle!r}"

    assert PROVENANCE_DOC.is_file(), "Missing docs/research/consolidation-provenance.md"

    goal_dir = _require_active_u5_dir()
    goal_text = (goal_dir / "GOAL.md").read_text(encoding="utf-8")
    assert "f12-abort-findings.md" in goal_text
    assert "consolidation-provenance.md" in goal_text

    acceptance = json.loads((goal_dir / "ACCEPTANCE.json").read_text(encoding="utf-8"))
    c5_criterion = acceptance["obligations"]["U5-C5"]["criterion"]
    assert "后续 CI 零模型成本复测" in c5_criterion
    assert "未核实日志不直接晋升为规则或训练标签" in c5_criterion
    assert ".agents/archive/F12/evidence/f12-abort-findings.md" in acceptance.get("authority_refs", [])


# contract: U5-C6
def test_u5_c6_baseline_version_and_protocol_integrity() -> None:
    """Verify VERSION SemVer >= 0.4.8, bump_version.py check, and U5-C6 economics/bootstrap anchors."""
    version_text = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    m = SEMVER_RE.match(version_text)
    assert m is not None, f"Invalid SemVer in VERSION: {version_text!r}"
    version_tuple = tuple(int(part) for part in m.groups())
    assert version_tuple >= (0, 4, 8), f"Expected Forge VERSION >= 0.4.8, got {version_text}"

    bump_res = subprocess.run(
        [sys.executable, str(BUMP_SCRIPT), "--repo-root", str(REPO_ROOT), "check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bump_res.returncode == 0, f"bump_version.py check failed:\n{bump_res.stdout}\n{bump_res.stderr}"

    goal_dir = _require_active_u5_dir()
    acceptance = json.loads((goal_dir / "ACCEPTANCE.json").read_text(encoding="utf-8"))
    c6_criterion = acceptance["obligations"]["U5-C6"]["criterion"]
    for required_phrase in (
        "UNKNOWN",
        "v0.4.8",
        "v0.5.0 -> v0.5.1 -> v0.5.2",
        "离线/Bare Git/Gitea/GitHub 零退化",
    ):
        assert required_phrase in c6_criterion, f"U5-C6 weakened: missing {required_phrase!r}"

    if PROTO_SCRIPT.is_file():
        proto_res = subprocess.run(
            [sys.executable, str(PROTO_SCRIPT), "check"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proto_res.returncode == 0, f"proto.py check failed:\n{proto_res.stdout}\n{proto_res.stderr}"
