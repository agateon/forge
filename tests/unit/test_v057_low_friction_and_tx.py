"""Contract tests for Forge v0.5.7 (U6M5):
- U6M5-C1: Deterministic low-friction Driver compound commands (`driver-begin` / `driver-settle`),
  relative-path normalization in `verify_evidence_artifact` & `check_release`,
  and concrete `result_template` + actionable `validate_worker_delivery` diagnostics.
- U6M5-C2: T999 bootstrap conflict closure (default `write_scope`, legacy fallback, post-candidate
  `verify-T999.json` causal ancestor check), protected `complete-release` command (legacy & unified),
  and multi-line `integration_branches` + local workline binding.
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

import proto  # noqa: E402
from forge_lib import auto_exec, coordination  # noqa: E402


def _clean_env(**extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"BASH_ENV", "FORGE_INTEGRATION_BRANCH"}
    }
    env.update(extra)
    return env


def _git(cwd: Path, *args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=_clean_env(**(env_extra or {})),
        capture_output=True,
        text=True,
        check=True,
    )


def _proto(cwd: Path, *args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(cwd / ".agents/scripts/proto.py"), *args],
        cwd=cwd,
        env=_clean_env(**(env_extra or {})),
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
    (host / ".gitignore").write_text(".tmp/\n__pycache__/\n", encoding="utf-8")
    (host / "src").mkdir(exist_ok=True)
    (host / "src/__init__.py").write_text("", encoding="utf-8")
    (host / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (host / "tests").mkdir(exist_ok=True)
    (host / "tests/test_app.py").write_text(
        "# contract: G57-C1\ndef test_app():\n    import src.app\n    assert src.app.VALUE >= 1\n",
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
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "install forge")
    return host


def _init_simple_goal(host: Path, goal_id: str = "G57", *, unified: bool = False) -> None:
    spec = {
        "goal_id": goal_id,
        "title": f"Goal {goal_id} test",
        "anti_goals": ["No regressions"],
        "acceptance_mode": "target",
        "clauses": [
            {"id": f"{goal_id}-C1", "text": "src/app.py VALUE is updated and tested"},
        ],
        "obligations": {
            f"{goal_id}-C1": {
                "criterion": "src/app.py VALUE == 2 verified in target environment",
                "applicability": "REQUIRED",
                "environment": "TARGET",
                "independent": True,
            }
        },
        "tasks": [
            {
                "id": "T101",
                "title": "Update src/app.py VALUE to 2",
                "write_scope": ["src/app.py"],
                "verify_cmd": "python3 -c 'import src.app; assert src.app.VALUE == 2'",
                "bdd_criteria": ["src.app.VALUE == 2"],
            }
        ],
    }
    spec_path = host / ".tmp/goal-spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    res = _proto(host, "init-goal", "--from-json", str(spec_path), "--force")
    assert res.returncode == 0, res.stdout + res.stderr
    acc_path = host / ".agents/current/ACCEPTANCE.json"
    if not acc_path.is_file():
        acc_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "goal_id": goal_id,
                    "obligations": {
                        f"{goal_id}-C1": {
                            "criterion": "src/app.py VALUE == 2 verified in target environment",
                            "applicability": "REQUIRED",
                            "environment": "TARGET",
                            "independent": True,
                        }
                    },
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    if unified:
        mig = _proto(host, "migrate-v05", "--goal-id", goal_id)
        assert mig.returncode == 0, mig.stdout + mig.stderr
    else:
        lock_path = host / ".agents/lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        lock["status"] = "unlocked"
        lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", f"init goal {goal_id}")


def _write_release_json(
    host: Path,
    *,
    goal_id: str,
    candidate: str,
    results: dict[str, Any],
    unified: bool = False,
) -> Path:
    rel_path = (
        host / f".agents/goals/{goal_id}/RELEASE.json"
        if unified
        else host / ".agents/current/RELEASE.json"
    )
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
    return rel_path


# ---------------------------------------------------------------------------
# U6M5-C1: Driver Compound Commands, Relative Path Normalization & Templates
# ---------------------------------------------------------------------------


# contract: U6M5-C1
def test_driver_begin_and_driver_settle_end_to_end_implement_and_review(tmp_path: Path) -> None:
    """driver-begin -> worker edit -> driver-settle completes IMPLEMENT and REVIEW turns cleanly with compact JSON."""
    host = _init_host(tmp_path, "u6m5-c1-driver-e2e")
    _init_simple_goal(host, "G57")

    # Mark T000/T001 DONE so T101 is next claimable IMPLEMENT task
    tasks_path = host / ".agents/current/TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "complete kickoff tasks")

    # 1. driver-begin for IMPLEMENT (T101)
    res_begin = _proto(
        host,
        "driver-begin",
        "--owner",
        "worker-impl-1",
        "--no-sync",
        "--no-push",
        "--json",
    )
    assert res_begin.returncode == 0, res_begin.stdout + res_begin.stderr
    begin = json.loads(res_begin.stdout)
    assert begin["ok"] is True
    assert begin["action"] == "DISPATCH"
    assert begin["decision"] == "CLAIM"
    assert begin["mode"] == "IMPLEMENT"
    assert begin["goal_id"] == "G57"
    assert begin["task_id"] == "T101"
    assert begin["owner"] == "worker-impl-1"
    assert begin["epoch"] >= 1
    assert begin["base_sha"] == begin["commit_sha"]
    assert begin["pushed"] is False
    assert "project" not in begin  # compact payload, no bloated full project dump
    assert "result_template" in begin
    tmpl = begin["result_template"]
    assert tmpl["schema_version"] == 1
    assert tmpl["delivery_type"] == "implement"
    assert tmpl["task_id"] == "T101"
    assert tmpl["owner"] == "worker-impl-1"
    assert tmpl["epoch"] == begin["epoch"]
    assert tmpl["base_sha"] == begin["base_sha"]
    assert tmpl["verdict"] == "DONE"
    assert "session_policy" in begin
    assert set(begin["session_policy"].keys()) == {
        "session_reuse_allowed",
        "requires_fresh_independent_session",
        "role",
    }
    assert 'delivery_type: "implement"' in begin["worker_prompt"]

    # Lock commit touched ONLY .agents/lock.json
    committed_files = _git(host, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").stdout.strip().splitlines()
    assert committed_files == [".agents/lock.json"]

    # Worker edits product file & writes result JSON using result_template
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    result_path = host / begin["result_file"]
    result_path.parent.mkdir(parents=True, exist_ok=True)
    tmpl["summary"] = "Updated src/app.py VALUE to 2"
    result_path.write_text(json.dumps(tmpl, indent=2), encoding="utf-8")

    # 2. driver-settle for IMPLEMENT
    res_settle = _proto(host, "driver-settle", "--no-push", "--json")
    assert res_settle.returncode == 0, res_settle.stdout + res_settle.stderr
    settle = json.loads(res_settle.stdout)
    assert settle["ok"] is True
    assert settle["task_id"] == "T101"
    assert settle["owner"] == "worker-impl-1"
    assert settle["delivery_type"] == "implement"
    assert settle["verdict"] == "DONE"
    assert settle["unlocked"] is True
    assert settle["pushed"] is False
    assert len(settle["commit_sha"]) == 40
    assert settle["next_decision"]["decision"] == "CLAIM"
    assert settle["next_decision"]["mode"] == "REVIEW"

    # 3. driver-begin for REVIEW (T101)
    res_rev_begin = _proto(
        host,
        "driver-begin",
        "--owner",
        "worker-rev-1",
        "--no-sync",
        "--no-push",
        "--json",
    )
    assert res_rev_begin.returncode == 0, res_rev_begin.stdout + res_rev_begin.stderr
    rev_begin = json.loads(res_rev_begin.stdout)
    assert rev_begin["ok"] is True
    assert rev_begin["mode"] == "REVIEW"
    assert rev_begin["result_template"]["delivery_type"] == "review"
    assert rev_begin["result_template"]["verdict"] == ""
    assert rev_begin["result_template"]["required_obligations_passed"] is None
    assert rev_begin["session_policy"]["requires_fresh_independent_session"] is True
    assert 'delivery_type: "review"' in rev_begin["worker_prompt"]

    rev_tmpl = rev_begin["result_template"]
    rev_tmpl["verdict"] = "APPROVE"
    rev_tmpl["required_obligations_passed"] = True
    rev_tmpl["summary"] = "Reviewed T101 implementation; all checks pass"
    result_path.write_text(json.dumps(rev_tmpl, indent=2), encoding="utf-8")

    # 4. driver-settle for REVIEW -> T101 becomes DONE
    res_rev_settle = _proto(host, "driver-settle", "--no-push", "--json")
    assert res_rev_settle.returncode == 0, res_rev_settle.stdout + res_rev_settle.stderr
    rev_settle = json.loads(res_rev_settle.stdout)
    assert rev_settle["ok"] is True
    assert rev_settle["delivery_type"] == "review"
    assert rev_settle["verdict"] == "APPROVE"
    assert rev_settle["unlocked"] is True

    parsed = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    t101 = next(t for t in parsed["tasks"] if t["id"] == "T101")
    assert t101["status"] == "DONE"


# contract: U6M5-C1
def test_driver_begin_wrong_branch_and_no_slice(tmp_path: Path) -> None:
    """driver-begin exits non-zero on WRONG_BRANCH and exits 0 with compact JSON when halted."""
    host = _init_host(tmp_path, "u6m5-c1-driver-edge")
    _init_simple_goal(host, "G57")

    # Wrong branch -> exit 1
    _git(host, "checkout", "-b", "feature/wrong-branch")
    res_wb = _proto(host, "driver-begin", "--owner", "drv", "--no-sync", "--no-push", "--json")
    assert res_wb.returncode != 0
    wb = json.loads(res_wb.stdout)
    assert wb["ok"] is False
    assert wb["decision"] == "WRONG_BRANCH" or wb["action"] == "WRONG_BRANCH"

    # Halted -> exit 0, compact JSON
    _git(host, "checkout", "dev/auto-dev")
    lock_path = host / ".agents/lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["status"] = "halted"
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "halt")

    res_halt = _proto(host, "driver-begin", "--owner", "drv", "--no-sync", "--no-push", "--json")
    assert res_halt.returncode == 0, res_halt.stdout + res_halt.stderr
    halt = json.loads(res_halt.stdout)
    assert halt["ok"] is True
    assert halt["action"] != "DISPATCH"
    assert "project" not in halt


# contract: U6M5-C1
def test_verify_evidence_artifact_relative_repo_root_and_symlink_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """verify_evidence_artifact passes with relative Path('.') and still rejects symlink escapes."""
    host = _init_host(tmp_path, "u6m5-c1-relpath")
    _init_simple_goal(host, "G57")

    ev_dir = host / ".agents/current/evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    good_art = ev_dir / "proof.txt"
    good_art.write_text("verified output\n", encoding="utf-8")
    good_sha = _sha256_file(good_art)

    outside = tmp_path / "secret.txt"
    outside.write_text("outside secret\n", encoding="utf-8")
    outside_sha = _sha256_file(outside)

    sym_file = ev_dir / "escape.txt"
    sym_file.symlink_to(outside)

    sym_dir = ev_dir / "escape_dir"
    sym_dir.symlink_to(tmp_path)

    monkeypatch.chdir(host)

    # Relative Path(".") must PASS for valid artifact
    res_ok = coordination.verify_evidence_artifact(
        Path("."),
        {"artifact": ".agents/current/evidence/proof.txt", "sha256": good_sha},
        phase="acceptance",
    )
    assert res_ok["ok"] is True, res_ok
    assert res_ok["verdict"] == "PASS"

    # Symlink file escape must FAIL
    res_sym = coordination.verify_evidence_artifact(
        Path("."),
        {"artifact": ".agents/current/evidence/escape.txt", "sha256": outside_sha},
        phase="acceptance",
    )
    assert res_sym["ok"] is False
    assert res_sym["verdict"] == "FAIL"

    # Symlink parent directory escape must FAIL
    res_symdir = coordination.verify_evidence_artifact(
        Path("."),
        {"artifact": ".agents/current/evidence/escape_dir/secret.txt", "sha256": outside_sha},
        phase="acceptance",
    )
    assert res_symdir["ok"] is False
    assert res_symdir["verdict"] == "FAIL"


# contract: U6M5-C1
def test_result_template_and_validate_worker_delivery_role_hint(tmp_path: Path) -> None:
    """build_worker_result_template produces exact templates; validate_worker_delivery gives actionable 'role' hint."""
    t_impl = auto_exec.build_worker_result_template(
        mode="IMPLEMENT", task_id="T101", owner="w1", epoch=5, base_sha="a" * 40
    )
    assert t_impl["delivery_type"] == "implement"
    assert t_impl["verdict"] == "DONE"
    assert t_impl["schema_version"] == 1
    assert t_impl["epoch"] == 5

    t_rev = auto_exec.build_worker_result_template(
        mode="REVIEW", task_id="T101", owner="w2", epoch=6, base_sha="b" * 40
    )
    assert t_rev["delivery_type"] == "review"
    assert t_rev["verdict"] == ""
    assert t_rev["required_obligations_passed"] is None
    assert t_rev["findings"] == []

    t_acc = auto_exec.build_worker_result_template(
        mode="ACCEPT", task_id="T999", owner="w3", epoch=7, base_sha="c" * 40
    )
    assert t_acc["delivery_type"] == "accept"
    assert t_acc["verdict"] == ""

    # Using 'role' instead of 'delivery_type' produces explicit actionable diagnostic
    ok, errs, _ = auto_exec.validate_worker_delivery(
        {
            "schema_version": 1,
            "role": "implementer",
            "task_id": "T101",
            "owner": "w1",
            "epoch": 5,
            "verdict": "DONE",
            "summary": "done",
        },
        expected_task_id="T101",
        expected_owner="w1",
        expected_epoch=5,
    )
    assert ok is False
    assert any(
        "INVALID_DELIVERY_TYPE" in e and "detected 'role' field — use 'delivery_type' instead of 'role'" in e
        for e in errs
    ), errs

    # Dispatch exposes result_template in execution_contract.delivery_contract
    host = _init_host(tmp_path, "u6m5-c1-dispatch-tmpl")
    _init_simple_goal(host, "G57")
    res = _proto(host, "dispatch", "--driver-managed", "--owner", "drv", "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    disp = json.loads(res.stdout)
    dc = disp["execution_contract"]["delivery_contract"]
    assert "result_template" in dc
    assert dc["result_template"]["delivery_type"] == "implement"
    assert 'delivery_type: "implement"' in disp["worker_prompt"]


# ---------------------------------------------------------------------------
# U6M5-C2: T999 Bootstrap Closure, complete-release, and integration_branches
# ---------------------------------------------------------------------------


# contract: U6M5-C2
def test_t999_default_write_scope_and_legacy_empty_write_scope_compat(tmp_path: Path) -> None:
    """init-goal gives T999 default RELEASE.json write_scope; legacy empty write_scope allows ONLY RELEASE.json."""
    host = _init_host(tmp_path, "u6m5-c2-t999-scope")
    _init_simple_goal(host, "G57")

    tasks_path = host / ".agents/current/TASKS.yaml"
    parsed = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    t999 = next(t for t in parsed["tasks"] if t["id"] == "T999")
    assert t999.get("write_scope") == [".agents/current/RELEASE.json"]

    # Simulate legacy <= v0.5.6 TASKS.yaml where T999 has no write_scope
    raw_yaml = tasks_path.read_text(encoding="utf-8")
    raw_yaml = raw_yaml.replace("    write_scope:\n      - .agents/current/RELEASE.json\n", "")
    tasks_path.write_text(raw_yaml, encoding="utf-8")
    for tid in ("T000", "T001", "T101", "T998"):
        proto._set_task_fields_in_yaml(tasks_path, tid, status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "legacy tasks without T999 write_scope")

    # Lock T999
    lock_res = _proto(host, "lock", "--owner", "rel-worker", "--task-id", "T999")
    assert lock_res.returncode == 0, lock_res.stdout + lock_res.stderr
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "lock T999")
    lock_doc = json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))
    epoch = lock_doc["fencing_token"]

    # Worker edits ONLY RELEASE.json -> allowed (skip verify to isolate tamper check)
    _write_release_json(host, goal_id="G57", candidate=_git(host, "rev-parse", "HEAD").stdout.strip(), results={})
    rf = host / ".tmp/t999-res.json"
    rf.parent.mkdir(parents=True, exist_ok=True)
    rf.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "delivery_type": "implement",
                "task_id": "T999",
                "owner": "rel-worker",
                "epoch": epoch,
                "verdict": "DONE",
                "summary": "Wrote RELEASE.json",
            }
        ),
        encoding="utf-8",
    )
    ok_res = _proto(
        host,
        "deliver-result",
        "--result-file",
        str(rf),
        "--owner",
        "rel-worker",
        "--expected-epoch",
        str(epoch),
        "--skip-verify",
        "--no-unlock",
        "--json",
    )
    assert ok_res.returncode == 0, ok_res.stdout + ok_res.stderr

    # If worker ALSO tampers with TASKS.yaml -> strictly rejected with WORKER_STATE_TAMPERED
    tasks_path.write_text(tasks_path.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
    bad_res = _proto(
        host,
        "deliver-result",
        "--result-file",
        str(rf),
        "--owner",
        "rel-worker",
        "--expected-epoch",
        str(epoch),
        "--skip-verify",
        "--no-unlock",
        "--json",
    )
    assert bad_res.returncode != 0
    bad_payload = json.loads(bad_res.stdout)
    assert any("WORKER_STATE_TAMPERED" in e and "TASKS.yaml" in e for e in bad_payload["errors"]), bad_payload


# contract: U6M5-C2
def test_check_release_verify_t999_causal_ancestor_direction_and_complete_release_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """verify-T999.json on post-candidate lock commit passes check_release; non-descendant & drift rejected; complete-release -> archive works on legacy layout."""
    host = _init_host(tmp_path, "u6m5-c2-t999-causal-legacy")
    _init_simple_goal(host, "G57")
    pre_candidate_sha = _git(host, "rev-parse", "HEAD").stdout.strip()

    # Complete product work on candidate commit C
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    tasks_path = host / ".agents/current/TASKS.yaml"
    for tid in ("T000", "T001", "T101", "T998"):
        proto._set_task_fields_in_yaml(tasks_path, tid, status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "candidate commit C")
    candidate_sha = _git(host, "rev-parse", "HEAD").stdout.strip()

    # Generate valid verify-T101.json and verify-T998.json on candidate_sha
    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0

    ev_t101 = host / ".agents/current/evidence/verify-T101.json"
    _write_release_json(
        host,
        goal_id="G57",
        candidate=candidate_sha,
        results={
            "G57-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "python3 -c 'import src.app; assert src.app.VALUE == 2'",
                "observation": "src.app.VALUE == 2 passed",
                "verifier": "rel-verifier",
                "producer": "impl-worker",
                "artifact": ".agents/current/evidence/verify-T101.json",
                "sha256": _sha256_file(ev_t101),
            }
        },
    )
    proto._set_task_fields_in_yaml(tasks_path, "T999", status="DONE")

    # Commit post-candidate lock/seal commit L (descendant of C, zero product drift)
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "post-candidate seal commit L")
    seal_sha = _git(host, "rev-parse", "HEAD").stdout.strip()
    assert seal_sha != candidate_sha

    # Run run-verify for T999 on post-candidate commit L -> receipt.head_sha == L (descendant of C)
    rv_t999 = _proto(host, "run-verify", "--task-id", "T999")
    assert rv_t999.returncode == 0, rv_t999.stdout + rv_t999.stderr
    t999_receipt_path = host / ".agents/current/evidence/verify-T999.json"
    t999_receipt = json.loads(t999_receipt_path.read_text(encoding="utf-8"))
    assert t999_receipt["head_sha"] == seal_sha

    # check_release with relative Path(".") MUST PASS
    monkeypatch.chdir(host)
    errs_ok = proto.check_release(Path("."), "G57", require_verify_proof=True)
    assert errs_ok == [], errs_ok

    # Tamper verify-T999.json head_sha to pre-candidate commit (NOT a descendant of C) -> MUST FAIL
    orig_t999_bytes = t999_receipt_path.read_bytes()
    bad_rec = dict(t999_receipt)
    bad_rec["head_sha"] = pre_candidate_sha
    bad_rec["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(bad_rec)
    t999_receipt_path.write_text(json.dumps(bad_rec, indent=2) + "\n", encoding="utf-8")
    errs_non_desc = proto.check_release(host, "G57", require_verify_proof=True)
    assert any("is not an ancestor of receipt head_sha" in e for e in errs_non_desc), errs_non_desc

    # Tamper verify-T999.json product_tree_digest -> MUST FAIL
    bad_digest_rec = dict(t999_receipt)
    bad_digest_rec["product_tree_digest"] = "0" * 64
    bad_digest_rec["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(bad_digest_rec)
    t999_receipt_path.write_text(json.dumps(bad_digest_rec, indent=2) + "\n", encoding="utf-8")
    errs_drift = proto.check_release(host, "G57", require_verify_proof=True)
    assert any("product_tree_digest" in e for e in errs_drift), errs_drift

    # Restore valid verify-T999.json
    t999_receipt_path.write_bytes(orig_t999_bytes)

    # Archiving BEFORE complete-release must fail and suggest complete-release
    arch_before = _proto(host, "archive")
    assert arch_before.returncode != 0
    assert "complete-release" in arch_before.stdout

    # Active locked lease blocks complete-release
    lock_path = host / ".agents/lock.json"
    orig_lock = json.loads(lock_path.read_text(encoding="utf-8"))
    locked_doc = dict(orig_lock)
    locked_doc.update(
        {
            "status": "locked",
            "owner": "active-worker",
            "task_id": "T999",
            "acquired_at": "2099-01-01T00:00:00Z",
            "heartbeat_at": "2099-01-01T00:00:00Z",
            "expire_at": "2099-01-01T01:00:00Z",
        }
    )
    lock_path.write_text(json.dumps(locked_doc, indent=2) + "\n", encoding="utf-8")
    cr_blocked = _proto(host, "complete-release", "--json")
    assert cr_blocked.returncode != 0
    assert any("ACTIVE_LEASE_BLOCKS_COMPLETION" in e for e in json.loads(cr_blocked.stdout)["errors"])

    # Restore unlocked lock; before landing on main, complete-release MUST reject undelivered release & unmerged/bogus --merge-sha
    lock_path.write_text(json.dumps(orig_lock, indent=2) + "\n", encoding="utf-8")
    cr_undelivered = _proto(host, "complete-release", "--json")
    assert cr_undelivered.returncode != 0
    assert any("DELIVERY_NOT_CONFIRMED" in e for e in json.loads(cr_undelivered.stdout)["errors"])

    cr_unmerged_sha = _proto(host, "complete-release", "--merge-sha", candidate_sha, "--json")
    assert cr_unmerged_sha.returncode != 0
    assert any("MERGE_SHA_NOT_ON_DEFAULT_BRANCH" in e for e in json.loads(cr_unmerged_sha.stdout)["errors"])

    cr_bogus_sha = _proto(host, "complete-release", "--merge-sha", "deadbeef" * 5, "--json")
    assert cr_bogus_sha.returncode != 0
    assert any("MERGE_SHA_NOT_ON_DEFAULT_BRANCH" in e for e in json.loads(cr_bogus_sha.stdout)["errors"])

    # Land dev/auto-dev onto local default branch (main) so candidate_sha is delivered
    _git(host, "branch", "-f", "main", "HEAD")

    msg_file = host / ".tmp/complete-msg.txt"
    cr_ok = _proto(
        host,
        "complete-release",
        "--merge-sha",
        candidate_sha,
        "--write-commit-msg",
        str(msg_file),
        "--json",
    )
    assert cr_ok.returncode == 0, cr_ok.stdout + cr_ok.stderr
    cr_data = json.loads(cr_ok.stdout)
    assert cr_data["ok"] is True
    assert cr_data["layout"] == "legacy"
    assert cr_data["status"] == "completed"
    assert cr_data["delivery_ref"] == "refs/heads/main"
    assert cr_data["delivery_sha"] == candidate_sha
    assert cr_data["delivery_verification"] == "ancestry"
    assert msg_file.is_file()

    new_lock = json.loads(lock_path.read_text(encoding="utf-8"))
    assert new_lock["status"] == "completed"
    assert new_lock["fencing_token"] == orig_lock["fencing_token"]
    assert new_lock["owner"] == ""
    assert new_lock["task_id"] == ""
    assert new_lock["delivery_ref"] == "refs/heads/main"
    assert new_lock["delivery_sha"] == candidate_sha
    assert new_lock["delivery_verification"] == "ancestry"

    arch_after = _proto(host, "archive")
    assert arch_after.returncode == 0, arch_after.stdout + arch_after.stderr
    assert (host / ".agents/archive/G57/TASKS.yaml").is_file()


# contract: U6M5-C2
def test_complete_release_and_archive_unified_layout_and_rejects_invalid_release(tmp_path: Path) -> None:
    """complete-release rejects invalid release and transitions unified coordination.json ACCEPTED -> COMPLETED -> archive."""
    host = _init_host(tmp_path, "u6m5-c2-complete-unified")
    _init_simple_goal(host, "G57", unified=True)

    # Before release is valid, complete-release MUST reject
    cr_fail = _proto(host, "complete-release", "--goal-id", "G57", "--json")
    assert cr_fail.returncode != 0
    assert json.loads(cr_fail.stdout)["ok"] is False

    # Prepare valid candidate + receipts + RELEASE.json + T999 DONE
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    tasks_path = host / ".agents/goals/G57/TASKS.yaml"
    for tid in ("T000", "T001", "T101", "T998"):
        proto._set_task_fields_in_yaml(tasks_path, tid, status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "unified candidate C")
    candidate_sha = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    ev_t101 = host / ".agents/goals/G57/evidence/verify-T101.json"
    _write_release_json(
        host,
        goal_id="G57",
        candidate=candidate_sha,
        unified=True,
        results={
            "G57-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "python3 -c 'import src.app; assert src.app.VALUE == 2'",
                "observation": "src.app.VALUE == 2 passed",
                "verifier": "rel-verifier",
                "producer": "impl-worker",
                "artifact": ".agents/goals/G57/evidence/verify-T101.json",
                "sha256": _sha256_file(ev_t101),
            }
        },
    )
    proto._set_task_fields_in_yaml(tasks_path, "T999", status="DONE")
    coord_path = host / ".agents/coordination.json"
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    coord["active_goals"]["G57"]["status"] = "ACCEPTED"
    coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "unified accepted state")

    # Set up bare origin remote with main still at initial commit (undelivered)
    bare = tmp_path / "u6m5-c2-complete-unified-origin.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "push", "origin", "main")
    _git(host, "push", "origin", "dev/auto-dev")

    # Before landing on origin/main, complete-release MUST reject
    cr_undelivered = _proto(host, "complete-release", "--goal-id", "G57", "--json")
    assert cr_undelivered.returncode != 0
    assert any("DELIVERY_NOT_CONFIRMED" in e for e in json.loads(cr_undelivered.stdout)["errors"])

    cr_unmerged = _proto(host, "complete-release", "--goal-id", "G57", "--merge-sha", candidate_sha, "--json")
    assert cr_unmerged.returncode != 0
    assert any("MERGE_SHA_NOT_ON_DEFAULT_BRANCH" in e for e in json.loads(cr_unmerged.stdout)["errors"])

    # Land dev/auto-dev onto origin/main
    _git(host, "push", "origin", "HEAD:refs/heads/main")

    # complete-release transitions active_goals["G57"]["status"] -> COMPLETED
    cr_ok = _proto(host, "complete-release", "--goal-id", "G57", "--merge-sha", candidate_sha, "--json")
    assert cr_ok.returncode == 0, cr_ok.stdout + cr_ok.stderr
    cr_data = json.loads(cr_ok.stdout)
    assert cr_data["ok"] is True
    assert cr_data["layout"] == "unified"
    assert cr_data["status"] == "COMPLETED"
    assert cr_data["merge_sha"] == candidate_sha
    assert cr_data["delivery_ref"] == "refs/remotes/origin/main"
    assert cr_data["delivery_sha"] == candidate_sha
    assert cr_data["delivery_provider"] == "bare_local"
    assert cr_data["delivery_verification"] == "ancestry"

    updated_coord = json.loads(coord_path.read_text(encoding="utf-8"))
    assert updated_coord["active_goals"]["G57"]["status"] == "COMPLETED"
    assert updated_coord["active_goals"]["G57"]["merge_sha"] == candidate_sha
    assert updated_coord["active_goals"]["G57"]["delivery_ref"] == "refs/remotes/origin/main"
    assert updated_coord["active_goals"]["G57"]["delivery_sha"] == candidate_sha
    assert updated_coord["active_goals"]["G57"]["delivery_provider"] == "bare_local"
    assert updated_coord["active_goals"]["G57"]["delivery_verification"] == "ancestry"
    assert updated_coord["active_goals"]["G57"]["completed_at"]

    # archive succeeds cleanly
    arch_ok = _proto(host, "archive", "--goal-id", "G57")
    assert arch_ok.returncode == 0, arch_ok.stdout + arch_ok.stderr
    assert (host / ".agents/archive/G57/TASKS.yaml").is_file()


# contract: U6M5-C2
def test_multi_line_integration_branches_and_local_workline_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """check_integration_branch honors integration_branches, git config --local forge.integrationBranch, and FORGE_INTEGRATION_BRANCH."""
    host = _init_host(tmp_path, "u6m5-c2-multibranch")
    monkeypatch.delenv("FORGE_INTEGRATION_BRANCH", raising=False)

    # Create second workline branch design/auto-dev
    _git(host, "branch", "design/auto-dev")

    # Configure integration_branches in .agents/config.json
    cfg_path = host / ".agents/config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["integration_branch"] = "dev/auto-dev"
    cfg["integration_branches"] = ["dev/auto-dev", "design/auto-dev"]
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".agents/config.json")
    _git(host, "commit", "-m", "configure integration_branches")
    _git(host, "branch", "-f", "design/auto-dev", "HEAD")
    _git(host, "branch", "feature/other", "HEAD")

    # 1. dev/auto-dev -> OK
    ok, cur, exp = proto.check_integration_branch(host)
    assert ok is True and cur == "dev/auto-dev" and exp == "dev/auto-dev"

    # 2. design/auto-dev -> OK
    _git(host, "checkout", "design/auto-dev")
    ok, cur, exp = proto.check_integration_branch(host)
    assert ok is True and cur == "design/auto-dev" and exp == "design/auto-dev"

    # 3. feature/other (not in integration_branches) -> FAIL
    _git(host, "checkout", "feature/other")
    ok, cur, exp = proto.check_integration_branch(host)
    assert ok is False and cur == "feature/other"

    # 4. Repo-local git config forge.integrationBranch binds strictly to design/auto-dev
    _git(host, "config", "--local", "forge.integrationBranch", "design/auto-dev")
    _git(host, "checkout", "design/auto-dev")
    ok, cur, exp = proto.check_integration_branch(host)
    assert ok is True and cur == "design/auto-dev" and exp == "design/auto-dev"

    _git(host, "checkout", "dev/auto-dev")
    ok, cur, exp = proto.check_integration_branch(host)
    assert ok is False and cur == "dev/auto-dev" and exp == "design/auto-dev"

    # 5. Env var FORGE_INTEGRATION_BRANCH overrides git config
    monkeypatch.setenv("FORGE_INTEGRATION_BRANCH", "dev/auto-dev")
    ok, cur, exp = proto.check_integration_branch(host)
    assert ok is True and cur == "dev/auto-dev" and exp == "dev/auto-dev"

    _git(host, "checkout", "design/auto-dev")
    ok, cur, exp = proto.check_integration_branch(host)
    assert ok is False and cur == "design/auto-dev" and exp == "dev/auto-dev"


# ---------------------------------------------------------------------------
# U6M5-C3: Controlled Doc-Only Reuse, Same-Candidate Verify Reuse & Layered CI
# ---------------------------------------------------------------------------


# contract: U6M5-C3
def test_doc_only_incremental_reuse_allows_non_hygiene_and_blocks_docs_hygiene_protected_and_code(
    tmp_path: Path,
) -> None:
    """Pure doc_only_globs change allows non-hygiene product task reuse even with empty write_scope, while blocking doc/hygiene/protected/code changes."""
    host = _init_host(tmp_path, "u6m5-c3-doc-reuse")
    _init_simple_goal(host, "G57")

    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    tasks_path = host / ".agents/current/TASKS.yaml"
    for tid in ("T000", "T001", "T101", "T998"):
        proto._set_task_fields_in_yaml(tasks_path, tid, status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "code complete")
    code_sha = _git(host, "rev-parse", "HEAD").stdout.strip()
    digest_before = auto_exec.compute_product_tree_digest(host, ref=code_sha)

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    ev_t101 = host / ".agents/current/evidence/verify-T101.json"
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "record T101 verify receipt")

    # Pure doc-only change (README.md matches default doc_only_globs: *.md)
    (host / "README.md").write_text("# u6m5-c3-doc-reuse\n\nUpdated docs only.\n", encoding="utf-8")
    _git(host, "add", "README.md")
    _git(host, "commit", "-m", "docs: update README")
    doc_sha = _git(host, "rev-parse", "HEAD").stdout.strip()

    # Full product tree digest MUST still change (zero coarse exclusion in compute_product_tree_digest)
    digest_after = auto_exec.compute_product_tree_digest(host, ref=doc_sha)
    assert digest_after != digest_before

    # 1. Non-hygiene product task with empty write_scope -> ALLOWED
    non_hygiene_no_scope = {
        "id": "T101",
        "write_scope": [],
        "verify_cmd": "python3 -c 'import src.app; assert src.app.VALUE == 2'",
    }
    assert proto._conservative_incremental_reuse_holds(host, non_hygiene_no_scope, ev_t101, doc_sha) is True

    # 2. Doc task whose write_scope touches README.md -> BLOCKED
    doc_task = {
        "id": "T101",
        "write_scope": ["README.md"],
        "verify_cmd": "python3 -c 'import src.app; assert src.app.VALUE == 2'",
    }
    assert proto._conservative_incremental_reuse_holds(host, doc_task, ev_t101, doc_sha) is False

    # 3. Hygiene task -> BLOCKED
    hygiene_task = {
        "id": "T101",
        "write_scope": ["src/app.py"],
        "verify_cmd": "python3 .agents/scripts/hygiene_check.py --strict-contracts",
    }
    assert proto._conservative_incremental_reuse_holds(host, hygiene_task, ev_t101, doc_sha) is False

    # 4. Protected doc change -> BLOCKED
    cfg_path = host / ".agents/config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["protocol"]["protected_docs"].append("README.md")
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    assert proto._conservative_incremental_reuse_holds(host, non_hygiene_no_scope, ev_t101, doc_sha) is False
    # Restore protected_docs
    cfg["protocol"]["protected_docs"].remove("README.md")
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    # 5. Product code change -> BLOCKED (even for empty write_scope)
    (host / "src/app.py").write_text("VALUE = 2  # touched\n", encoding="utf-8")
    _git(host, "add", "src/app.py")
    _git(host, "commit", "-m", "touch product code")
    code2_sha = _git(host, "rev-parse", "HEAD").stdout.strip()
    assert proto._conservative_incremental_reuse_holds(host, non_hygiene_no_scope, ev_t101, code2_sha) is False


# contract: U6M5-C3
def test_run_verify_same_candidate_identical_cmd_reuse_and_no_reuse_and_1byte_invalidation(
    tmp_path: Path,
) -> None:
    """run-verify reuses identical verify_cmd on identical product_tree_digest; --no-reuse and 1-byte product drift force fresh execution."""
    host = _init_host(tmp_path, "u6m5-c3-verify-reuse")
    counter_file = host / ".tmp/verify-counter.log"
    shared_cmd = "python3 -c 'import src.app; assert src.app.VALUE == 2' && echo run >> .tmp/verify-counter.log"
    spec = {
        "goal_id": "G571",
        "title": "Verify reuse test",
        "acceptance_mode": "none",
        "anti_goals": ["No regressions"],
        "clauses": [{"id": "G571-C1", "text": "Shared verify command reuse"}],
        "tasks": [
            {"id": "T101", "title": "Task 1", "write_scope": ["src/app.py"], "verify_cmd": shared_cmd, "verify_deterministic": True},
            {"id": "T102", "title": "Task 2", "write_scope": ["src/app.py"], "verify_cmd": shared_cmd, "verify_deterministic": True},
        ],
    }
    spec_path = host / ".tmp/reuse-spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_path), "--force").returncode == 0
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "setup reuse test")

    def _set_lock(owner: str, token: int) -> None:
        lp = host / ".agents/lock.json"
        ld = json.loads(lp.read_text(encoding="utf-8"))
        ld["owner"] = owner
        ld["fencing_token"] = token
        lp.write_text(json.dumps(ld, indent=2) + "\n", encoding="utf-8")

    # 1. Fresh run for T101 executes command (count = 1)
    _set_lock("orig-worker", 7)
    r1 = _proto(host, "run-verify", "--task-id", "T101")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert len(counter_file.read_text(encoding="utf-8").splitlines()) == 1
    rec_t101 = json.loads((host / ".agents/current/evidence/verify-T101.json").read_text(encoding="utf-8"))

    # 2. T102 with verify_deterministic: true, byte-identical verify_cmd, and identical product_tree_digest REUSES T101 (count stays 1)
    _set_lock("reuser-worker", 8)
    r2 = _proto(host, "run-verify", "--task-id", "T102")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "reused from T101" in r2.stdout
    assert len(counter_file.read_text(encoding="utf-8").splitlines()) == 1

    rec_t102 = json.loads((host / ".agents/current/evidence/verify-T102.json").read_text(encoding="utf-8"))
    assert rec_t102["reused_from_task"] == "T101"
    assert rec_t102["owner"] == "orig-worker"
    assert rec_t102["executed_at"] == rec_t101["executed_at"]
    assert rec_t102["fencing_token"] == 7
    assert rec_t102["reused_by"] == "reuser-worker"
    assert rec_t102["reused_fencing_token"] == 8
    assert rec_t102["reused_from_receipt"] == ".agents/current/evidence/verify-T101.json"
    assert rec_t102["reused_from_receipt_sha256"] == rec_t101["receipt_sha256"]
    assert rec_t102["original_head_sha"] == rec_t101["head_sha"]
    assert rec_t102["original_execution_source"] == rec_t101["execution_source"]
    assert rec_t102["reuse_basis"] == "explicit_deterministic_same_candidate"
    parsed = proto.parse_tasks_yaml((host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8"))
    t102_obj = next(t for t in parsed["tasks"] if t["id"] == "T102")
    assert proto.validate_verify_receipt(host, "T102", t102_obj, goal_id="G571", check_digest=True) == []

    # 3. --no-reuse forces fresh execution (count = 2)
    r3 = _proto(host, "run-verify", "--task-id", "T102", "--no-reuse")
    assert r3.returncode == 0, r3.stdout + r3.stderr
    assert "reused from" not in r3.stdout
    assert len(counter_file.read_text(encoding="utf-8").splitlines()) == 2
    rec_t102_fresh = json.loads((host / ".agents/current/evidence/verify-T102.json").read_text(encoding="utf-8"))
    assert "reused_from_task" not in rec_t102_fresh

    # 4. 1-byte product tree change forces fresh execution even without --no-reuse (count = 3)
    (host / "src/app.py").write_text("VALUE = 2 \n", encoding="utf-8")
    r4 = _proto(host, "run-verify", "--task-id", "T102")
    assert r4.returncode == 0, r4.stdout + r4.stderr
    assert "reused from" not in r4.stdout
    assert len(counter_file.read_text(encoding="utf-8").splitlines()) == 3


# contract: U6M5-C3
def test_layered_ci_template_structure_and_platform_neutral_comment() -> None:
    """templates/.github/workflows/ci.yml has platform-neutral comment, protocol-gate product_changed output, and formal-candidate-preserving project-tests condition."""
    ci_path = REPO_ROOT / "templates/.github/workflows/ci.yml"
    text = ci_path.read_text(encoding="utf-8")

    # Platform-neutral optional reference template header
    assert "optional reference integration template" in text.lower()
    assert "not a universal prerequisite" in text.lower()

    # protocol-gate exposes product_changed output
    assert "outputs:" in text
    assert "product_changed: ${{ steps.classify-changes.outputs.product_changed }}" in text
    assert "id: classify-changes" in text

    # project-tests depends on protocol-gate and always runs on formal candidates
    assert "needs: [protocol-gate]" in text
    assert "needs.protocol-gate.outputs.product_changed == 'true'" in text
    assert "inputs.candidate_sha != ''" in text
    assert "github.event_name == 'pull_request' && github.base_ref == github.event.repository.default_branch" in text
    assert "github.event_name == 'workflow_dispatch'" in text
    assert "startsWith(github.ref, 'refs/heads/forge/connector/')" in text

    # workflow_call required_checks output remains intact
    assert "required_checks:" in text
    assert "jobs.protocol-gate.result == 'success' && jobs.project-tests.result == 'success'" in text


# ---------------------------------------------------------------------------
# Regression Tests for Reviewer P1 Defects
# ---------------------------------------------------------------------------


# contract: U6M5-C1
def test_driver_begin_push_failure_rolls_back_local_lock_commit(tmp_path: Path) -> None:
    """When driver-begin CAS push fails, it resets HEAD back to pre_lock_head so worktree/branch stay clean."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    host = _init_host(tmp_path, "u6m5-c1-push-rollback")
    _init_simple_goal(host, "G57")
    tasks_path = host / ".agents/current/TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "ready for T101")
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "push", "-u", "origin", "dev/auto-dev")

    # Advance origin/dev/auto-dev from a second clone so host push fails non-fast-forward
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-b", "dev/auto-dev", str(bare), str(other)], check=True, capture_output=True)
    _git(other, "config", "user.name", "Other")
    _git(other, "config", "user.email", "other@example.com")
    (other / "README.md").write_text("# competing commit\n", encoding="utf-8")
    _git(other, "add", "README.md")
    _git(other, "commit", "-m", "competing push")
    _git(other, "push", "origin", "dev/auto-dev")

    pre_lock_head = _git(host, "rev-parse", "HEAD").stdout.strip()
    res = _proto(host, "driver-begin", "--owner", "drv-1", "--no-sync", "--json")
    assert res.returncode != 0
    payload = json.loads(res.stdout)
    assert payload["ok"] is False
    assert payload["action"] == "PUSH_FAILED"

    # Local lock commit MUST be rolled back to pre_lock_head with clean worktree
    assert _git(host, "rev-parse", "HEAD").stdout.strip() == pre_lock_head
    assert _git(host, "status", "--porcelain").stdout.strip() == ""


# contract: U6M5-C1
def test_driver_begin_expired_lease_takeover_commits_tasks_yaml_and_leaves_clean_worktree(
    tmp_path: Path,
) -> None:
    """Expired-lease takeover in driver-begin commits both lock/coordination file and TASKS.yaml, leaving clean worktree."""
    host = _init_host(tmp_path, "u6m5-c1-expired-takeover")
    _init_simple_goal(host, "G57")
    tasks_path = host / ".agents/current/TASKS.yaml"
    proto._set_task_fields_in_yaml(tasks_path, "T000", status="DONE")
    proto._set_task_fields_in_yaml(tasks_path, "T001", status="DONE")

    # Simulate an expired lock held by a crashed worker on T101
    lock_path = host / ".agents/lock.json"
    lock_doc = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_doc.update(
        {
            "status": "locked",
            "owner": "crashed-worker",
            "task_id": "T101",
            "fencing_token": 3,
            "acquired_at": "2020-01-01T00:00:00Z",
            "heartbeat_at": "2020-01-01T00:00:00Z",
            "expire_at": "2020-01-01T00:45:00Z",
        }
    )
    lock_path.write_text(json.dumps(lock_doc, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "expired lock state")

    # Pre-stage an unrelated file to verify --only does not sweep it in
    (host / "README.md").write_text("# unrelated staged change\n", encoding="utf-8")
    _git(host, "add", "README.md")

    res = _proto(host, "driver-begin", "--owner", "recovery-worker", "--no-sync", "--no-push", "--json")
    assert res.returncode == 0, res.stdout + res.stderr
    begin = json.loads(res.stdout)
    assert begin["ok"] is True
    assert begin["task_id"] == "T101"

    committed = _git(host, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").stdout.strip().splitlines()
    assert set(committed) == {".agents/lock.json", ".agents/current/TASKS.yaml"}
    assert "README.md" not in committed

    # Unstage README.md and restore it; TASKS.yaml and lock.json must be clean
    _git(host, "checkout", "HEAD", "--", "README.md")
    assert _git(host, "status", "--porcelain").stdout.strip() == ""


# contract: U6M5-C1
def test_unified_validate_verify_receipt_rejects_empty_or_malformed_head_sha(tmp_path: Path) -> None:
    """Unified-state validate_verify_receipt rejects empty or non-40-hex head_sha even when ancestor/descendant checks are requested."""
    host = _init_host(tmp_path, "u6m5-c1-unified-headsha")
    _init_simple_goal(host, "G57", unified=True)
    head_sha = _git(host, "rev-parse", "HEAD").stdout.strip()

    assert _proto(host, "run-verify", "--task-id", "T101").returncode in (0, 1)
    rec_path = host / ".agents/goals/G57/evidence/verify-T101.json"
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    rec["exit_code"] = 0
    rec["head_sha"] = ""  # malformed empty head_sha
    rec["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(rec)
    rec_path.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")

    parsed = proto.parse_tasks_yaml((host / ".agents/goals/G57/TASKS.yaml").read_text(encoding="utf-8"))
    t101 = next(t for t in parsed["tasks"] if t["id"] == "T101")

    errs_anc = proto.validate_verify_receipt(
        host,
        "T101",
        t101,
        goal_id="G57",
        check_digest=False,
        receipt_ref="WORKTREE",
        require_head_ancestor_of=head_sha,
    )
    assert any("invalid 40-hex head_sha" in e for e in errs_anc), errs_anc

    errs_desc = proto.validate_verify_receipt(
        host,
        "T101",
        t101,
        goal_id="G57",
        check_digest=False,
        receipt_ref="WORKTREE",
        require_head_descendant_of=head_sha,
    )
    assert any("invalid 40-hex head_sha" in e for e in errs_desc), errs_desc
