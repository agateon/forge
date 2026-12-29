"""Contract tests for Forge v0.5.6 (U6M4):
- U6M4-C1: Clause-bound supporting_artifacts verification & structured hygiene-only exemption (zero NL keyword heuristics).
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
INSTALL_SH = REPO_ROOT / "templates/install.sh"
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))

import proto  # noqa: E402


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


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _init_host(tmp_path: Path, name: str) -> Path:
    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Tester")
    _git(host, "config", "user.email", "tester@example.com")
    (host / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (host / "src").mkdir(exist_ok=True)
    (host / "src/__init__.py").write_text("", encoding="utf-8")
    (host / "src/a.py").write_text("A = 1\n", encoding="utf-8")
    (host / "src/b.py").write_text("B = 2\n", encoding="utf-8")
    (host / "tests").mkdir(exist_ok=True)
    (host / "tests/test_contracts.py").write_text(
        "# contract: G56-C1\n# contract: G56-C2\ndef test_c1():\n    assert True\n",
        encoding="utf-8",
    )
    _git(host, "add", ".")
    _git(host, "commit", "-m", "init host")
    _git(host, "checkout", "-b", "dev/auto-dev")

    # Seed legacy v0.4 marker so install.sh uses legacy layout (fresh installs now default to unified v0.5).
    (host / ".agents/current").mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    return host


def _write_release_json(
    host: Path,
    *,
    goal_id: str,
    candidate: str,
    results: dict[str, Any],
) -> None:
    rel_path = host / ".agents/current/RELEASE.json"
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


# ---------------------------------------------------------------------------
# U6M4-C1: Clause-Bound Supporting Receipts & Structured Hygiene Exemption
# ---------------------------------------------------------------------------


# contract: U6M4-C1
def test_unrelated_clause_supporting_receipt_rejected_and_matching_or_subsuming_t998_accepted(
    tmp_path: Path,
) -> None:
    """Unrelated verify-T101.json (G56-C1) cannot satisfy G56-C2; matching verify-T102.json or subsuming verify-T998.json can."""
    assert not hasattr(proto, "_HYGIENE_EXEMPT_PRODUCT_KEYWORDS")

    host = _init_host(tmp_path, "u6m4-c1-clause-bound")
    cmd_a = "python3 -c 'import src.a; assert src.a.A == 1'"
    cmd_b = "python3 -c 'import src.b; assert src.b.B == 2'"
    hygiene_cmd = "python3 .agents/scripts/hygiene_check.py --strict-contracts"

    spec = {
        "goal_id": "G56",
        "title": "Clause-Bound Supporting Receipts",
        "clauses": [
            {"id": "G56-C1", "text": "Module A passes target verification"},
            {"id": "G56-C2", "text": "Module B passes target verification"},
        ],
        "t998_verify_cmd": hygiene_cmd,
        "tasks": [
            {
                "id": "T101",
                "title": "Verify module A",
                "write_scope": ["src/a.py"],
                "bdd_criteria": ["Module A exports A == 1"],
                "verify_cmd": cmd_a,
                "clauses": ["G56-C1"],
            },
            {
                "id": "T102",
                "title": "Verify module B",
                "write_scope": ["src/b.py"],
                "bdd_criteria": ["Module B exports B == 2"],
                "verify_cmd": cmd_b,
                "clauses": ["G56-C2"],
            },
        ],
    }
    spec_file = tmp_path / "g56_clause.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    init_res = _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "bootstrap", "--unlock")
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr

    tasks_p = host / ".agents/current/TASKS.yaml"
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE"), encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "complete tasks")
    candidate = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T102").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0

    r101 = host / ".agents/current/evidence/verify-T101.json"
    r998 = host / ".agents/current/evidence/verify-T998.json"

    # 1. G56-C2 points to hygiene-only verify-T998.json with UNRELATED verify-T101.json (G56-C1) in supporting_artifacts -> REJECTED
    _write_release_json(
        host,
        goal_id="G56",
        candidate=candidate,
        results={
            "G56-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": cmd_a,
                "observation": "Module A verified",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T101.json",
                "sha256": _sha256_file(r101),
            },
            "G56-C2": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Attempted cross-clause substitution",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T998.json",
                "sha256": _sha256_file(r998),
                "supporting_artifacts": [".agents/current/evidence/verify-T101.json"],
            },
        },
    )
    chk_unrelated = _proto(host, "check", "--require-release")
    assert chk_unrelated.returncode == 1
    assert "release: G56-C2: hygiene/meta-only verify receipt" in (chk_unrelated.stdout + chk_unrelated.stderr)

    # 2. G56-C2 backed by matching verify-T102.json (clauses: ["G56-C2"]) -> ACCEPTED
    _write_release_json(
        host,
        goal_id="G56",
        candidate=candidate,
        results={
            "G56-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": cmd_a,
                "observation": "Module A verified",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T101.json",
                "sha256": _sha256_file(r101),
            },
            "G56-C2": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Module B verified via matching supporting receipt",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T998.json",
                "sha256": _sha256_file(r998),
                "supporting_artifacts": [".agents/current/evidence/verify-T102.json"],
            },
        },
    )
    chk_matching = _proto(host, "check", "--require-release")
    assert chk_matching.returncode == 0, chk_matching.stdout + chk_matching.stderr

    # 3. Non-hygiene verify-T998.json subsuming T102's verify_cmd in supporting_artifacts -> ACCEPTED
    # Use a hygiene-only task T103 as primary artifact and subsuming verify-T998.json as supporting_artifacts
    tasks_txt = tasks_p.read_text(encoding="utf-8")
    tasks_txt = tasks_txt.replace(
        f"verify_cmd: {hygiene_cmd}",
        f'verify_cmd: "{cmd_b} && {hygiene_cmd}"',
    )
    tasks_txt += (
        "  - id: T103\n"
        "    title: Hygiene audit\n"
        "    status: DONE\n"
        "    write_scope: [README.md]\n"
        "    bdd_criteria: [Hygiene clean]\n"
        f"    verify_cmd: {hygiene_cmd}\n"
        "    clauses: []\n"
    )
    tasks_p.write_text(tasks_txt, encoding="utf-8")
    _git(host, "add", ".agents/current/TASKS.yaml")
    _git(host, "commit", "-m", "chore: T998 subsumes T102 verify_cmd")
    candidate2 = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T102").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T103").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0

    r103 = host / ".agents/current/evidence/verify-T103.json"
    _write_release_json(
        host,
        goal_id="G56",
        candidate=candidate2,
        results={
            "G56-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": cmd_a,
                "observation": "Module A verified",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T101.json",
                "sha256": _sha256_file(r101),
            },
            "G56-C2": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Module B verified via subsuming T998 receipt",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T103.json",
                "sha256": _sha256_file(r103),
                "supporting_artifacts": [".agents/current/evidence/verify-T998.json"],
            },
        },
    )
    # W527-C2 strict verbatim verify_cmd_subsumes: compound `cmd_b && hygiene_cmd` must NOT subsume `cmd_b`.
    chk_t998_subsumes = _proto(host, "check", "--require-release")
    assert chk_t998_subsumes.returncode != 0, chk_t998_subsumes.stdout + chk_t998_subsumes.stderr
    assert "G56-C2" in (chk_t998_subsumes.stdout + chk_t998_subsumes.stderr) or "T103" in (chk_t998_subsumes.stdout + chk_t998_subsumes.stderr)


# contract: U6M4-C1
def test_no_natural_language_keyword_bypass_and_structured_hygiene_exemption(
    tmp_path: Path,
) -> None:
    """Chinese or non-keyword English criteria are still rejected when mapped task is non-hygiene; structured hygiene-only mapping or verification_scope='hygiene' is allowed."""
    host = _init_host(tmp_path, "u6m4-c1-no-nl-bypass")
    cmd_a = "python3 -c 'import src.a; assert src.a.A == 1'"
    hygiene_cmd = "python3 .agents/scripts/hygiene_check.py --strict-contracts"

    spec = {
        "goal_id": "G56",
        "title": "Structured Hygiene Exemption",
        "clauses": [
            {"id": "G56-C1", "text": "真实产品端到端安装与运行"},
            {"id": "G56-C2", "text": "All deliverables ready"},
        ],
        "t998_verify_cmd": hygiene_cmd,
        "tasks": [
            {
                "id": "T101",
                "title": "Product runtime A",
                "write_scope": ["src/a.py"],
                "bdd_criteria": ["Module A passes"],
                "verify_cmd": cmd_a,
                "clauses": ["G56-C1"],
            },
            {
                "id": "T102",
                "title": "Product runtime B",
                "write_scope": ["src/b.py"],
                "bdd_criteria": ["Module B passes"],
                "verify_cmd": "python3 -c 'import src.b; assert src.b.B == 2'",
                "clauses": ["G56-C2"],
            },
        ],
    }
    spec_file = tmp_path / "g56_nl.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "bootstrap", "--unlock").returncode == 0

    tasks_p = host / ".agents/current/TASKS.yaml"
    tasks_p.write_text(tasks_p.read_text(encoding="utf-8").replace("status: TODO", "status: DONE"), encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "complete tasks")
    candidate = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T102").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    r998 = host / ".agents/current/evidence/verify-T998.json"

    # 1. Both Chinese ("真实产品端到端安装与运行") and non-keyword English ("All deliverables ready")
    #    MUST be hard-rejected when mapped tasks have non-hygiene verify_cmd!
    _write_release_json(
        host,
        goal_id="G56",
        candidate=candidate,
        results={
            "G56-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Hygiene passed",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T998.json",
                "sha256": _sha256_file(r998),
            },
            "G56-C2": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Hygiene passed",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T998.json",
                "sha256": _sha256_file(r998),
            },
        },
    )
    chk_reject = _proto(host, "check", "--require-release")
    assert chk_reject.returncode == 1
    out_reject = chk_reject.stdout + chk_reject.stderr
    assert "release: G56-C1: hygiene/meta-only verify receipt" in out_reject
    assert "release: G56-C2: hygiene/meta-only verify receipt" in out_reject

    # 2. Structured hygiene-only exemptions:
    #    - G56-C1 gets explicit verification_scope="hygiene" in ACCEPTANCE.json
    #    - G56-C2's mapped task T102 has a hygiene-only verify_cmd in TASKS.yaml
    acc_p = host / ".agents/current/ACCEPTANCE.json"
    acc = json.loads(acc_p.read_text(encoding="utf-8"))
    acc["obligations"]["G56-C1"]["verification_scope"] = "hygiene"
    acc_p.write_text(json.dumps(acc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    tasks_p.write_text(
        tasks_p.read_text(encoding="utf-8").replace(
            "python3 -c 'import src.b; assert src.b.B == 2'",
            hygiene_cmd,
        ),
        encoding="utf-8",
    )
    _git(host, "add", ".agents/current/ACCEPTANCE.json", ".agents/current/TASKS.yaml")
    _git(host, "commit", "-m", "chore: structured hygiene-only obligations")
    candidate2 = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T102").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    _write_release_json(
        host,
        goal_id="G56",
        candidate=candidate2,
        results={
            "G56-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Explicit verification_scope=hygiene passed",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T998.json",
                "sha256": _sha256_file(r998),
            },
            "G56-C2": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": hygiene_cmd,
                "observation": "Mapped hygiene-only task T102 passed",
                "producer": "impl-1",
                "verifier": "verifier-1",
                "artifact": ".agents/current/evidence/verify-T998.json",
                "sha256": _sha256_file(r998),
            },
        },
    )
    chk_ok = _proto(host, "check", "--require-release")
    assert chk_ok.returncode == 0, chk_ok.stdout + chk_ok.stderr


# ---------------------------------------------------------------------------
# U6M4-C2: SKILL.md Priority 2 / session_policy Alignment & Multi-Slice Continuation
# ---------------------------------------------------------------------------


# contract: U6M4-C2
def test_skill_priority2_aligned_with_session_policy_and_evaluation_boundaries() -> None:
    """SKILL.md Priority 2, gemini-task-sandbox.md, and PROTOCOL.md route by session_policy without unconditional per-slice fresh spawns."""
    skill_txt = (REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md").read_text(encoding="utf-8")
    adapter_txt = (REPO_ROOT / "runtime/adapters/gemini-task-sandbox.md").read_text(encoding="utf-8")
    proto_txt = (REPO_ROOT / "runtime/PROTOCOL.md").read_text(encoding="utf-8")

    # Priority 2 must NOT unconditionally mandate spawning a fresh SubAgent for every slice
    assert 'While `action == "DISPATCH"`, spawn **one** fresh SubAgent' not in skill_txt
    assert "session_policy.session_reuse_allowed == true" in skill_txt
    assert "session_policy.requires_fresh_independent_session == true" in skill_txt
    assert "`T001`/`REVIEW`/`T998`/`T999`" in skill_txt
    assert "distinct `worker_owner`" in skill_txt

    # Adapter & PROTOCOL.md must be aligned with session_policy routing
    assert "session_reuse_allowed=true" in adapter_txt
    assert "requires_fresh_independent_session=true" in adapter_txt
    assert "session_reuse_allowed=true" in proto_txt
    assert "requires_fresh_independent_session=true" in proto_txt


# contract: U6M4-C2
def test_forge_loop_bounded_multi_slice_continuation_delivers_accurate_session_policy(
    tmp_path: Path,
) -> None:
    """forge-loop.sh --driver-managed --max-iterations 2 executes T101 REVIEW -> T102 IMPLEMENT cleanly with accurate session_policy and zero stale locks/temp files."""
    host = _init_host(tmp_path, "u6m4-c2-multislice")
    spec = {
        "goal_id": "G56",
        "title": "Bounded Multi-Slice Continuation",
        "clauses": [{"id": "G56-C1", "text": "Modules A and B updated and reviewed cleanly"}],
        "tasks": [
            {
                "id": "T101",
                "title": "Update A to 10",
                "write_scope": ["src/a.py"],
                "bdd_criteria": ["src.a.A == 10"],
                "verify_cmd": "python3 -c 'import src.a; assert src.a.A == 10'",
                "clauses": ["G56-C1"],
            },
            {
                "id": "T102",
                "title": "Update B to 42",
                "write_scope": ["src/b.py"],
                "bdd_criteria": ["src.b.B == 42"],
                "verify_cmd": "python3 -c 'import src.b; assert src.b.B == 42'",
                "clauses": ["G56-C1"],
            },
        ],
    }
    spec_file = tmp_path / "g56_multi.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "none", "--unlock").returncode == 0
    tp = host / ".agents/current/TASKS.yaml"
    tp.write_text(tp.read_text(encoding="utf-8").replace("    status: TODO\n", "    status: DONE\n", 1), encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "seed multi-slice host")

    # Seed T101 as IN_REVIEW by an independent prior implementer so round 1 is T101 REVIEW and round 2 is T102 IMPLEMENT
    assert _proto(host, "lock", "--owner", "prior-impl", "--task-id", "T101").returncode == 0
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "chore: lock T101 for prior-impl")
    (host / "src/a.py").write_text("A = 10\n", encoding="utf-8")
    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    tp.write_text(tp.read_text(encoding="utf-8").replace("    status: TODO\n", "    status: IN_REVIEW\n", 1), encoding="utf-8")
    prog_p = host / ".agents/current/PROGRESS.jsonl"
    with prog_p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": "2026-12-15T00:00:00Z", "node": "prior-impl", "epoch": 1, "task_id": "T101", "action": "implement", "commit": "seed", "verify_exit": 0, "summary": "Set A=10"}) + "\n")
    assert _proto(host, "unlock").returncode == 0
    _git(host, "add", ".")
    _git(host, "commit", "-m", "feat: T101 ready for review")

    captures_log = tmp_path / "slices.jsonl"
    harness = tmp_path / "multi_harness.py"
    harness.write_text(
        "import json, os\n"
        "from pathlib import Path\n"
        "cf = Path(os.environ['FORGE_EXECUTION_CONTRACT_FILE'])\n"
        "assert cf.is_file(), 'FORGE_EXECUTION_CONTRACT_FILE missing'\n"
        "ec = json.loads(cf.read_text(encoding='utf-8'))\n"
        "assert ec == json.loads(os.environ['FORGE_EXECUTION_CONTRACT'])\n"
        "mode = os.environ['FORGE_MODE']\n"
        "tid = os.environ['FORGE_TASK_ID']\n"
        "owner = os.environ['FORGE_OWNER']\n"
        "epoch = int(os.environ['FORGE_CLAIMED_EPOCH'])\n"
        f"with open({str(captures_log)!r}, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'mode': mode, 'task_id': tid, 'owner': owner, 'stage_role': ec['stage_role'], 'session_policy': ec['session_policy']}) + '\\n')\n"
        "if mode == 'REVIEW' and tid == 'T101':\n"
        "    payload = {\n"
        "        'schema_version': 1, 'delivery_type': 'review', 'verdict': 'APPROVE',\n"
        "        'task_id': tid, 'owner': owner, 'epoch': epoch,\n"
        "        'findings': [], 'required_obligations_passed': True, 'summary': 'Approved T101',\n"
        "    }\n"
        "elif mode == 'IMPLEMENT' and tid == 'T102':\n"
        "    Path('src/b.py').write_text('B = 42\\n', encoding='utf-8')\n"
        "    payload = {\n"
        "        'schema_version': 1, 'delivery_type': 'implement', 'verdict': 'READY_FOR_REVIEW',\n"
        "        'task_id': tid, 'owner': owner, 'epoch': epoch, 'summary': 'Set B=42',\n"
        "    }\n"
        "else:\n"
        "    raise RuntimeError(f'Unexpected mode={mode} task={tid}')\n"
        "Path(os.environ['FORGE_RESULT_FILE']).write_text(json.dumps(payload), encoding='utf-8')\n",
        encoding="utf-8",
    )

    run = subprocess.run(
        [
            "sh",
            ".agents/scripts/forge-loop.sh",
            "--driver-managed",
            "--serial",
            "--max-iterations",
            "2",
            "--sleep",
            "0",
            "--owner",
            "multi-node",
        ],
        cwd=host,
        env=_clean_env(FORGE_HARNESS_CMD=f"{sys.executable} {harness}"),
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stdout + run.stderr

    slices = [json.loads(line) for line in captures_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(slices) == 2

    # Slice 1: T101 REVIEW -> strict fresh independent session
    assert slices[0]["task_id"] == "T101"
    assert slices[0]["mode"] == "REVIEW"
    assert slices[0]["stage_role"] == "review"
    assert slices[0]["session_policy"]["session_reuse_allowed"] is False
    assert slices[0]["session_policy"]["requires_fresh_independent_session"] is True

    # Slice 2: T102 IMPLEMENT -> bounded same-role continuation allowed
    assert slices[1]["task_id"] == "T102"
    assert slices[1]["mode"] == "IMPLEMENT"
    assert slices[1]["stage_role"] == "implement"
    assert slices[1]["session_policy"]["session_reuse_allowed"] is True
    assert slices[1]["session_policy"]["requires_fresh_independent_session"] is False

    # Zero stale locks and zero stale temp files left behind
    lock_doc = json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock_doc["status"] == "unlocked"
    tmp_dir = host / ".tmp"
    if tmp_dir.is_dir():
        leftover = [p.name for p in tmp_dir.iterdir() if "contract" in p.name or "result" in p.name]
        assert leftover == []


# ---------------------------------------------------------------------------
# U6M4-C3: Evidence Grades Calibration & Immutable v0.5 Design Preservation
# ---------------------------------------------------------------------------


# contract: U6M4-C3
def test_evidence_grades_calibrated_and_v05_design_immutable() -> None:
    """RELEASE-ACCEPTANCE.md defines all 4 evidence grades and prompt-vs-intelligence warning; research README calibrates U6M3 replay and v0.5 design stays immutable."""
    ra_txt = (REPO_ROOT / "runtime/RELEASE-ACCEPTANCE.md").read_text(encoding="utf-8")
    rd_txt = (REPO_ROOT / "docs/research/README.md").read_text(encoding="utf-8")

    assert "## Evidence Grades & Observation Boundaries" in ra_txt
    for grade in (
        "Directed Review Replay（定向复审回放）",
        "Unprompted Autonomous Discovery（无提示自主发现）",
        "End-to-End Engineering Loop（完整研发闭环）",
        "Controlled Comparative Experiment（对照实验）",
    ):
        assert grade in ra_txt
    assert "Stronger prompt wording alone is **not** equivalent to proven intelligence improvement" in ra_txt

    assert "hint-free directed review replay" in rd_txt
    assert "v0.5.6" in rd_txt and "U6M4" in rd_txt

    # Immutable docs/research/v0.5-unified-product-architecture.md must have 0-line diff from 354ec94
    diff_res = _git(REPO_ROOT, "diff", "354ec94", "--", "docs/research/v0.5-unified-product-architecture.md")
    assert diff_res.stdout == ""
