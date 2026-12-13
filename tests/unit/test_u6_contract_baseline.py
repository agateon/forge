"""Executable contract baseline tests for Goal U6 (Forge v0.5.3 stabilization).

Dynamically resolves the active Goal U6 directory so the suite stays green:
- while active under `.agents/goals/U6/`, and
- after final archival into `.agents/archive/U6/` (gracefully skipping active-goal checks).
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ARCH_DOC = REPO_ROOT / "docs" / "research" / "v0.5-unified-product-architecture.md"
ARCH_BASELINE_COMMIT = "354ec94"
ARCH_BASELINE_SHA256 = "890cf1e08aa40c055616066824250c8a4f9eb3e2f8d250017c588f5bc6464609"
U5_ARCHIVE_DIR = REPO_ROOT / ".agents" / "archive" / "U5"
U5_RELEASE_JSON = U5_ARCHIVE_DIR / "RELEASE.json"
U5_ECONOMICS_DOC = U5_ARCHIVE_DIR / "evidence" / "wave2-comparable-economics.md"
BUMP_SCRIPT = REPO_ROOT / "scripts" / "bump_version.py"
PROTO_SCRIPT = REPO_ROOT / ".agents" / "scripts" / "proto.py"

EXPECTED_CLAUSES = tuple(f"U6-C{i}" for i in range(1, 7))
EXPECTED_U5_CLAUSES = tuple(f"U5-C{i}" for i in range(1, 7))
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def _resolve_u6_goal_dir() -> tuple[str, Path | None]:
    """Return (state, path) for Goal U6 across active and archived layouts."""
    active_dir = REPO_ROOT / ".agents" / "goals" / "U6"
    if (active_dir / "GOAL.md").is_file():
        return "active", active_dir

    archived_dir = REPO_ROOT / ".agents" / "archive" / "U6"
    if (archived_dir / "GOAL.md").is_file():
        return "archived", archived_dir

    return "missing", None


def _require_active_u6_dir() -> Path:
    state, goal_dir = _resolve_u6_goal_dir()
    if state == "archived":
        pytest.skip("Goal U6 has been archived into .agents/archive/U6/; skipping active-goal check.")
    if state != "active" or goal_dir is None:
        pytest.skip("Goal U6 is not currently active in .agents/goals/U6/.")
    return goal_dir


def _load_acceptance(goal_dir: Path) -> dict[str, Any]:
    acceptance_path = goal_dir / "ACCEPTANCE.json"
    assert acceptance_path.is_file(), f"Missing {acceptance_path}"
    return json.loads(acceptance_path.read_text(encoding="utf-8"))


def _load_tasks_yaml(tasks_path: Path) -> dict[str, Any]:
    """Load TASKS.yaml using proto.py's authoritative parser (no external PyYAML dependency)."""
    scripts_dir = str(REPO_ROOT / ".agents" / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import proto  # type: ignore[import-not-found]

    return proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# contract: U6-C1
def test_u6_c1_acceptance_schema_obligations_and_arch_immutability() -> None:
    """Verify U6 ACCEPTANCE.json schema, U6-C1..U6-C6 obligations, and immutable v0.5 architecture baseline."""
    assert ARCH_DOC.is_file(), f"Missing immutable architecture baseline: {ARCH_DOC}"
    assert _sha256_file(ARCH_DOC) == ARCH_BASELINE_SHA256, (
        "docs/research/v0.5-unified-product-architecture.md diverged from immutable baseline SHA-256"
    )

    rev_check = subprocess.run(
        ["git", "cat-file", "-e", f"{ARCH_BASELINE_COMMIT}^{{commit}}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if rev_check.returncode == 0:
        diff_res = subprocess.run(
            ["git", "diff", ARCH_BASELINE_COMMIT, "--", "docs/research/v0.5-unified-product-architecture.md"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert diff_res.returncode == 0
        assert diff_res.stdout == "", (
            "docs/research/v0.5-unified-product-architecture.md must remain a 0-line diff from 354ec94"
        )

    goal_dir = _require_active_u6_dir()
    goal_text = (goal_dir / "GOAL.md").read_text(encoding="utf-8")
    for cid in EXPECTED_CLAUSES:
        assert cid in goal_text, f"GOAL.md missing obligation clause {cid}"

    acceptance = _load_acceptance(goal_dir)
    assert acceptance.get("schema_version") == 1
    assert acceptance.get("goal_id") == "U6"

    authority_refs = acceptance.get("authority_refs") or []
    for required_ref in (
        "docs/research/v0.5-unified-product-architecture.md",
        ".agents/archive/U5/RELEASE.json",
        ".agents/archive/U5/evidence/wave2-comparable-economics.md",
    ):
        assert required_ref in authority_refs, f"ACCEPTANCE.json missing authority_ref {required_ref!r}"

    obligations = acceptance.get("obligations")
    assert isinstance(obligations, dict)
    assert tuple(sorted(obligations)) == EXPECTED_CLAUSES

    for cid in EXPECTED_CLAUSES:
        ob = obligations[cid]
        assert ob.get("applicability") == "REQUIRED", f"{cid} must be REQUIRED"
        assert ob.get("environment") == "TARGET", f"{cid} must require TARGET environment"
        assert isinstance(ob.get("criterion"), str) and ob["criterion"].strip(), f"{cid} criterion must be non-empty"

    c1_criterion = obligations["U6-C1"]["criterion"]
    for required_phrase in (
        "proto.py archive",
        "init-goal",
        "verify-history",
        "T999",
        "deliver-result",
        "install.sh",
        "controller-version.json",
    ):
        assert required_phrase in c1_criterion, f"U6-C1 weakened: missing {required_phrase!r}"


# contract: U6-C2
def test_u6_c2_multi_mode_convergence_and_tasks_dag_integrity() -> None:
    """Verify U6-C2 multi-mode convergence obligation and TASKS.yaml DAG acyclicity rooted at T001."""
    goal_dir = _require_active_u6_dir()
    acceptance = _load_acceptance(goal_dir)
    c2_criterion = acceptance["obligations"]["U6-C2"]["criterion"]
    for required_phrase in (
        "forge-loop.sh",
        "Harness",
        "DAG",
        "dispatch",
        "run-auto",
    ):
        assert required_phrase in c2_criterion, f"U6-C2 weakened: missing {required_phrase!r}"

    parsed = _load_tasks_yaml(goal_dir / "TASKS.yaml")
    assert parsed.get("goal_id") == "U6"

    tasks = parsed.get("tasks", [])
    task_map = {str(t["id"]): t for t in tasks}
    assert {"T000", "T001", "T601", "T602", "T603", "T604", "T605", "T998", "T999"} <= set(task_map)

    state: dict[str, int] = {}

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


# contract: U6-C3
def test_u6_c3_product_entrypoint_and_low_adoption_cost_anchors() -> None:
    """Verify U6-C3 preserves SKILL/adapter/entrypoint convergence and T603 write scopes."""
    goal_dir = _require_active_u6_dir()
    acceptance = _load_acceptance(goal_dir)
    c3_criterion = acceptance["obligations"]["U6-C3"]["criterion"]
    for required_phrase in (
        "SKILL.md",
        "adapters/*.md",
        "Forge",
    ):
        assert required_phrase in c3_criterion, f"U6-C3 weakened: missing {required_phrase!r}"

    parsed = _load_tasks_yaml(goal_dir / "TASKS.yaml")
    task_map = {str(t["id"]): t for t in parsed.get("tasks", [])}
    t603_scope = task_map["T603"].get("write_scope") or []
    assert "runtime/skills/autodev-protocol/SKILL.md" in t603_scope
    assert "runtime/adapters/**" in t603_scope


# contract: U6-C4
def test_u6_c4_scoped_digest_and_v052_benchmark_baseline() -> None:
    """Verify U6-C4 preserves scoped verification_input_digest and v0.5.2 comparable economics baseline."""
    assert U5_ECONOMICS_DOC.is_file(), f"Missing v0.5.2 comparable economics baseline: {U5_ECONOMICS_DOC}"

    goal_dir = _require_active_u6_dir()
    acceptance = _load_acceptance(goal_dir)
    c4_criterion = acceptance["obligations"]["U6-C4"]["criterion"]
    for required_phrase in (
        "verification_input_digest",
        "v0.5.2",
        "sleep",
    ):
        assert required_phrase in c4_criterion, f"U6-C4 weakened: missing {required_phrase!r}"


# contract: U6-C5
def test_u6_c5_real_host_practice_and_u5_release_preservation() -> None:
    """Verify archived U5 RELEASE.json is preserved intact and U6-C5 real-host anchors hold."""
    assert U5_RELEASE_JSON.is_file(), f"Missing archived U5 release seal: {U5_RELEASE_JSON}"
    u5_release = json.loads(U5_RELEASE_JSON.read_text(encoding="utf-8"))
    assert u5_release.get("schema_version") == 1
    assert u5_release.get("goal_id") == "U5"
    assert u5_release.get("release_version") == "0.5.2"
    assert u5_release.get("verdict") == "PASS"
    assert u5_release.get("accepted") is True
    assert tuple(sorted(u5_release.get("accepted_obligations", []))) == EXPECTED_U5_CLAUSES
    assert u5_release.get("unobserved_obligations") == []

    design_ref = (u5_release.get("economics_and_historical_notes") or {}).get("design_baseline_immutable") or {}
    assert design_ref.get("path") == "docs/research/v0.5-unified-product-architecture.md"
    assert design_ref.get("baseline_commit") == ARCH_BASELINE_COMMIT
    assert design_ref.get("sha256") == ARCH_BASELINE_SHA256

    goal_dir = _require_active_u6_dir()
    acceptance = _load_acceptance(goal_dir)
    c5_criterion = acceptance["obligations"]["U6-C5"]["criterion"]
    for required_phrase in (
        "Agateon/Recteon",
        "Harness",
        "UNKNOWN",
    ):
        assert required_phrase in c5_criterion, f"U6-C5 weakened: missing {required_phrase!r}"


# contract: U6-C6
def test_u6_c6_release_gate_version_and_protocol_integrity() -> None:
    """Verify VERSION SemVer >= 0.5.2, bump_version.py check, proto.py check, and U6-C6 release anchors."""
    version_text = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    m = SEMVER_RE.match(version_text)
    assert m is not None, f"Invalid SemVer in VERSION: {version_text!r}"
    version_tuple = tuple(int(part) for part in m.groups())
    assert version_tuple >= (0, 5, 2), f"Expected Forge VERSION >= 0.5.2, got {version_text}"

    bump_res = subprocess.run(
        [sys.executable, str(BUMP_SCRIPT), "--repo-root", str(REPO_ROOT), "check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bump_res.returncode == 0, f"bump_version.py check failed:\n{bump_res.stdout}\n{bump_res.stderr}"

    goal_dir = _require_active_u6_dir()
    acceptance = _load_acceptance(goal_dir)
    c6_criterion = acceptance["obligations"]["U6-C6"]["criterion"]
    for required_phrase in (
        "Gitea",
        "Offline",
        "Bare Git",
        "GitHub Actions",
        "v0.5.3",
        "T998/T999",
    ):
        assert required_phrase in c6_criterion, f"U6-C6 weakened: missing {required_phrase!r}"

    if PROTO_SCRIPT.is_file():
        proto_res = subprocess.run(
            [sys.executable, str(PROTO_SCRIPT), "check"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proto_res.returncode == 0, f"proto.py check failed:\n{proto_res.stdout}\n{proto_res.stderr}"
