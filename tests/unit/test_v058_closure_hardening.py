"""Contract tests for Forge v0.5.8 (Goal U6M6 — Closure Hardening):
- U6M6-C1: `complete-release` actual delivery-fact verification against authoritative default_branch
  (rejects undelivered releases & unmerged/bogus --merge-sha; accepts ancestry or matching
  product_tree_digest + accepted RELEASE.json on both legacy and unified layouts).
- U6M6-C2: `run-verify` strict fail-closed receipt reuse (requires explicit verify_deterministic: true,
  hard-blocks non-deterministic/TARGET/independent/node_requirement/experiential/mapped ACCEPTANCE.json
  obligations and chained reuse, and preserves exact original provenance).
- U6M6-C3: Narrow CI template skip scope (`paths-ignore` + narrow coordination/admin allowlist in
  `classify-changes`) consistent across `templates/.github/workflows/ci.yml`, `runtime/PROTOCOL.md`,
  and `docs/ADOPTION-GUIDE.md`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "templates/install.sh"
sys.path.insert(0, str(REPO_ROOT / "runtime/scripts"))

import proto  # noqa: E402
from forge_lib import auto_exec  # noqa: E402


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


def _init_host_with_origin(tmp_path: Path, name: str) -> tuple[Path, Path]:
    bare = tmp_path / f"{name}-origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)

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
        "# contract: G58-C1\ndef test_app():\n    import src.app\n    assert src.app.VALUE >= 1\n",
        encoding="utf-8",
    )
    _git(host, "add", ".")
    _git(host, "commit", "-m", "init host")
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "push", "-u", "origin", "main")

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
    _git(host, "push", "-u", "origin", "dev/auto-dev")
    return host, bare


def _prepare_release_ready_goal(
    host: Path,
    goal_id: str = "G58",
    *,
    unified: bool = False,
) -> tuple[str, str]:
    """Initialize a release-gated goal and bring it to green `check --require-release` on dev/auto-dev."""
    spec = {
        "goal_id": goal_id,
        "title": f"Goal {goal_id} closure hardening",
        "anti_goals": ["No regressions"],
        "acceptance_mode": "target",
        "clauses": [{"id": f"{goal_id}-C1", "text": "src/app.py VALUE == 2"}],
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
                    "obligations": spec["obligations"],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    if unified:
        mig = _proto(host, "migrate-v05", "--goal-id", goal_id)
        assert mig.returncode == 0, mig.stdout + mig.stderr
        goal_rel = f".agents/goals/{goal_id}"
    else:
        goal_rel = ".agents/current"
        lock_path = host / ".agents/lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        lock["status"] = "unlocked"
        lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")

    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    tasks_path = host / goal_rel / "TASKS.yaml"
    for tid in ("T000", "T001", "T101", "T998"):
        proto._set_task_fields_in_yaml(tasks_path, tid, status="DONE")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", f"candidate commit for {goal_id}")
    candidate_sha = _git(host, "rev-parse", "HEAD").stdout.strip()
    cand_digest = auto_exec.compute_product_tree_digest(host, ref=candidate_sha)

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    ev_t101 = host / goal_rel / "evidence/verify-T101.json"

    rel_doc = {
        "schema_version": 1,
        "goal_id": goal_id,
        "candidate": candidate_sha,
        "verdict": "PASS",
        "accepted": True,
        "product_tree_digest": cand_digest,
        "results": {
            f"{goal_id}-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "python3 -c 'import src.app; assert src.app.VALUE == 2'",
                "observation": "src.app.VALUE == 2 passed",
                "verifier": "rel-verifier",
                "producer": "impl-worker",
                "artifact": f"{goal_rel}/evidence/verify-T101.json",
                "sha256": _sha256_file(ev_t101),
            }
        },
    }
    (host / goal_rel / "RELEASE.json").write_text(json.dumps(rel_doc, indent=2) + "\n", encoding="utf-8")
    proto._set_task_fields_in_yaml(tasks_path, "T999", status="DONE")
    if unified:
        coord_path = host / ".agents/coordination.json"
        coord = json.loads(coord_path.read_text(encoding="utf-8"))
        coord["active_goals"][goal_id]["status"] = "ACCEPTED"
        coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", f"seal release for {goal_id}")

    chk = _proto(host, "check", "--require-release")
    assert chk.returncode == 0, chk.stdout + chk.stderr
    return candidate_sha, cand_digest


# ---------------------------------------------------------------------------
# U6M6-C1: cmd_complete_release Actual Delivery-Fact Verification
# ---------------------------------------------------------------------------


# contract: U6M6-C1
@pytest.mark.parametrize("unified", [False, True], ids=["legacy", "unified"])
def test_complete_release_rejects_undelivered_and_unmerged_or_bogus_merge_sha(
    tmp_path: Path, unified: bool
) -> None:
    """complete-release MUST reject when check --require-release passes on dev/auto-dev but origin/main lacks the candidate, and reject unmerged/bogus --merge-sha."""
    host, _bare = _init_host_with_origin(tmp_path, f"u6m6-c1-neg-{'unified' if unified else 'legacy'}")
    candidate_sha, _cand_digest = _prepare_release_ready_goal(host, "G58", unified=unified)

    # 1. Undelivered on origin/main -> REJECT with DELIVERY_NOT_CONFIRMED
    args = ["complete-release", "--json"]
    if unified:
        args.extend(["--goal-id", "G58"])
    res_undeliv = _proto(host, *args)
    assert res_undeliv.returncode != 0
    payload = json.loads(res_undeliv.stdout)
    assert payload["ok"] is False
    assert any("DELIVERY_NOT_CONFIRMED" in e for e in payload["errors"]), payload

    # State MUST remain uncompleted
    if unified:
        coord = json.loads((host / ".agents/coordination.json").read_text(encoding="utf-8"))
        assert coord["active_goals"]["G58"]["status"] != "COMPLETED"
    else:
        lock = json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))
        assert lock["status"] != "completed"

    # 2. Unmerged --merge-sha (exists on dev/auto-dev, NOT on origin/main) -> REJECT with MERGE_SHA_NOT_ON_DEFAULT_BRANCH
    res_unmerged = _proto(host, *args, "--merge-sha", candidate_sha)
    assert res_unmerged.returncode != 0
    payload_u = json.loads(res_unmerged.stdout)
    assert any("MERGE_SHA_NOT_ON_DEFAULT_BRANCH" in e for e in payload_u["errors"]), payload_u

    # 3. Bogus --merge-sha -> REJECT with MERGE_SHA_NOT_ON_DEFAULT_BRANCH
    res_bogus = _proto(host, *args, "--merge-sha", "0123456789abcdef" * 2 + "01234567")
    assert res_bogus.returncode != 0
    payload_b = json.loads(res_bogus.stdout)
    assert any("MERGE_SHA_NOT_ON_DEFAULT_BRANCH" in e for e in payload_b["errors"]), payload_b


# contract: U6M6-C1
def test_complete_release_passes_after_real_merge_ancestry_and_records_delivery_metadata(
    tmp_path: Path,
) -> None:
    """complete-release passes after real merge onto origin/main (ancestry) and records delivery_ref/sha/provider/verification."""
    host, bare = _init_host_with_origin(tmp_path, "u6m6-c1-ancestry")
    candidate_sha, _cand_digest = _prepare_release_ready_goal(host, "G58", unified=True)

    # Land via real merge commit on origin/main from a separate clone
    integrator = tmp_path / "integrator"
    subprocess.run(["git", "clone", "-b", "main", str(bare), str(integrator)], check=True, capture_output=True)
    _git(integrator, "config", "user.name", "Integrator")
    _git(integrator, "config", "user.email", "integrator@example.com")
    _git(host, "push", "origin", "dev/auto-dev")
    _git(integrator, "fetch", "origin", "dev/auto-dev")
    _git(integrator, "merge", "--no-ff", "FETCH_HEAD", "-m", "Merge dev/auto-dev for G58")
    merge_sha = _git(integrator, "rev-parse", "HEAD").stdout.strip()
    _git(integrator, "push", "origin", "main")

    # complete-release fetches origin/main and verifies ancestry
    res_ok = _proto(host, "complete-release", "--goal-id", "G58", "--merge-sha", merge_sha, "--json")
    assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr
    data = json.loads(res_ok.stdout)
    assert data["ok"] is True
    assert data["status"] == "COMPLETED"
    assert data["delivery_ref"] == "refs/remotes/origin/main"
    assert data["delivery_sha"] == merge_sha
    assert data["delivery_provider"] == "bare_local"
    assert data["delivery_verification"] == "ancestry"

    coord = json.loads((host / ".agents/coordination.json").read_text(encoding="utf-8"))
    g_entry = coord["active_goals"]["G58"]
    assert g_entry["status"] == "COMPLETED"
    assert g_entry["delivery_ref"] == "refs/remotes/origin/main"
    assert g_entry["delivery_sha"] == merge_sha
    assert g_entry["delivery_provider"] == "bare_local"
    assert g_entry["delivery_verification"] == "ancestry"


# contract: U6M6-C1
def test_complete_release_passes_after_squash_merge_with_matching_tree_digest_and_accepted_release(
    tmp_path: Path,
) -> None:
    """complete-release passes after squash/clean-release merge onto origin/main when product_tree_digest and accepted RELEASE.json match."""
    host, bare = _init_host_with_origin(tmp_path, "u6m6-c1-squash")
    candidate_sha, cand_digest = _prepare_release_ready_goal(host, "G58", unified=False)

    # Create a squash commit on origin/main (NOT a descendant of candidate_sha!)
    _git(host, "push", "origin", "dev/auto-dev")
    integrator = tmp_path / "integrator-squash"
    subprocess.run(["git", "clone", "-b", "main", str(bare), str(integrator)], check=True, capture_output=True)
    _git(integrator, "config", "user.name", "Integrator")
    _git(integrator, "config", "user.email", "integrator@example.com")
    _git(integrator, "fetch", "origin", "dev/auto-dev")
    _git(integrator, "merge", "--squash", "FETCH_HEAD")
    _git(integrator, "commit", "-m", "Squash release G58 onto main")
    squash_sha = _git(integrator, "rev-parse", "HEAD").stdout.strip()
    _git(integrator, "push", "origin", "main")

    # Sanity check: candidate_sha is NOT an ancestor of squash_sha
    anc = subprocess.run(
        ["git", "merge-base", "--is-ancestor", candidate_sha, squash_sha],
        cwd=host,
        capture_output=True,
        check=False,
    )
    assert anc.returncode != 0

    res_ok = _proto(host, "complete-release", "--merge-sha", squash_sha, "--json")
    assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr
    data = json.loads(res_ok.stdout)
    assert data["ok"] is True
    assert data["status"] == "completed"
    assert data["delivery_ref"] == "refs/remotes/origin/main"
    assert data["delivery_sha"] == squash_sha
    assert data["delivery_provider"] == "bare_local"
    assert data["delivery_verification"] == "tree_digest_and_release_record"

    lock = json.loads((host / ".agents/lock.json").read_text(encoding="utf-8"))
    assert lock["status"] == "completed"
    assert lock["delivery_ref"] == "refs/remotes/origin/main"
    assert lock["delivery_sha"] == squash_sha
    assert lock["delivery_verification"] == "tree_digest_and_release_record"
    assert auto_exec.compute_product_tree_digest(host, ref=squash_sha) == cand_digest


# ---------------------------------------------------------------------------
# U6M6-C2: cmd_run_verify Strict Fail-Closed Receipt Reuse & Exact Provenance
# ---------------------------------------------------------------------------


# contract: U6M6-C2
def test_run_verify_fails_closed_by_default_and_blocks_disqualified_and_chained_reuse(
    tmp_path: Path,
) -> None:
    """run-verify MUST NOT reuse without verify_deterministic: true, MUST block all disqualified tasks even with verify_deterministic: true, and MUST block chained reuse."""
    host, _bare = _init_host_with_origin(tmp_path, "u6m6-c2-fail-closed")
    counter_file = host / ".tmp/c2-counter.log"
    shared_cmd = "python3 -c 'import src.app; assert src.app.VALUE == 2' && echo run >> .tmp/c2-counter.log"

    spec = {
        "goal_id": "G582",
        "title": "Strict fail-closed verify reuse",
        "acceptance_mode": "none",
        "anti_goals": ["No regressions"],
        "clauses": [
            {"id": "G582-C1", "text": "Deterministic unit check"},
            {"id": "G582-C2", "text": "Visual / experiential check"},
        ],
        "tasks": [
            {
                "id": "T101",
                "title": "Source deterministic task",
                "clauses": ["G582-C1"],
                "write_scope": ["src/app.py"],
                "verify_cmd": shared_cmd,
                "verify_deterministic": True,
            },
            {
                "id": "T102",
                "title": "Default task WITHOUT verify_deterministic",
                "clauses": ["G582-C1"],
                "write_scope": ["src/app.py"],
                "verify_cmd": shared_cmd,
            },
            {
                "id": "T103",
                "title": "TARGET env task",
                "clauses": ["G582-C1"],
                "write_scope": ["src/app.py"],
                "verify_cmd": shared_cmd,
                "verify_deterministic": True,
                "environment": "TARGET",
            },
            {
                "id": "T104",
                "title": "Independent task",
                "clauses": ["G582-C1"],
                "write_scope": ["src/app.py"],
                "verify_cmd": shared_cmd,
                "verify_deterministic": True,
                "independent": True,
            },
            {
                "id": "T105",
                "title": "Node-bound task",
                "clauses": ["G582-C1"],
                "write_scope": ["src/app.py"],
                "verify_cmd": shared_cmd,
                "verify_deterministic": True,
                "node_requirement": "local_gpu",
            },
            {
                "id": "T106",
                "title": "Model behavior task",
                "clauses": ["G582-C1"],
                "write_scope": ["src/app.py"],
                "verify_cmd": shared_cmd,
                "verify_deterministic": True,
                "obligation_kind": "model_behavior",
            },
            {
                "id": "T107",
                "title": "Mapped experiential ACCEPTANCE clause task",
                "clauses": ["G582-C2"],
                "write_scope": ["src/app.py"],
                "verify_cmd": shared_cmd,
                "verify_deterministic": True,
            },
            {
                "id": "T108",
                "title": "Eligible deterministic reuser 1",
                "clauses": ["G582-C1"],
                "write_scope": ["src/app.py"],
                "verify_cmd": shared_cmd,
                "verify_deterministic": True,
            },
            {
                "id": "T109",
                "title": "Eligible deterministic reuser 2 (chained check)",
                "clauses": ["G582-C1"],
                "write_scope": ["src/app.py"],
                "verify_cmd": shared_cmd,
                "verify_deterministic": True,
            },
        ],
    }
    spec_path = host / ".tmp/c2-spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_path), "--force").returncode == 0

    # Write ACCEPTANCE.json marking G582-C2 as visual/experiential
    acc_path = host / ".agents/current/ACCEPTANCE.json"
    acc_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": "G582",
                "obligations": {
                    "G582-C1": {
                        "criterion": "Unit check",
                        "applicability": "REQUIRED",
                        "environment": "CONTROLLED",
                    },
                    "G582-C2-VISUAL": {
                        "refines": "G582-C2",
                        "criterion": "Visual check",
                        "applicability": "REQUIRED",
                        "environment": "TARGET",
                        "obligation_kind": "visual",
                    },
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "setup c2 verify reuse")

    def _run_count() -> int:
        return len(counter_file.read_text(encoding="utf-8").splitlines()) if counter_file.is_file() else 0

    # Helper to update lock owner & fencing_token for provenance testing
    def _set_lock(owner: str, token: int) -> None:
        lp = host / ".agents/lock.json"
        ld = json.loads(lp.read_text(encoding="utf-8"))
        ld["owner"] = owner
        ld["fencing_token"] = token
        lp.write_text(json.dumps(ld, indent=2) + "\n", encoding="utf-8")

    # 1. Fresh run for T101 -> count = 1
    _set_lock("orig-owner", 11)
    r1 = _proto(host, "run-verify", "--task-id", "T101")
    assert r1.returncode == 0, r1.stdout + r1.stderr
    assert _run_count() == 1
    rec_t101 = json.loads((host / ".agents/current/evidence/verify-T101.json").read_text(encoding="utf-8"))

    # 2. T102 (no verify_deterministic) MUST NOT reuse -> count = 2
    r2 = _proto(host, "run-verify", "--task-id", "T102")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "reused from" not in r2.stdout
    assert _run_count() == 2

    # 3. Disqualified tasks T103..T107 MUST NOT reuse even with verify_deterministic: true -> count increments each time
    expected_count = 2
    for tid in ("T103", "T104", "T105", "T106", "T107"):
        expected_count += 1
        r = _proto(host, "run-verify", "--task-id", tid)
        assert r.returncode == 0, f"{tid}: {r.stdout}{r.stderr}"
        assert "reused from" not in r.stdout, f"{tid} unexpectedly reused: {r.stdout}"
        assert _run_count() == expected_count, f"{tid} did not execute freshly"

    # 4. Allowed reuse on T108 preserves exact original provenance from T101 (count stays unchanged)
    _set_lock("second-owner", 22)
    r_ok = _proto(host, "run-verify", "--task-id", "T108")
    assert r_ok.returncode == 0, r_ok.stdout + r_ok.stderr
    assert "reused from T101" in r_ok.stdout
    assert _run_count() == expected_count

    rec_t108 = json.loads((host / ".agents/current/evidence/verify-T108.json").read_text(encoding="utf-8"))
    assert rec_t108["owner"] == "orig-owner"
    assert rec_t108["executed_at"] == rec_t101["executed_at"]
    assert rec_t108["fencing_token"] == 11
    assert rec_t108["reused_by"] == "second-owner"
    assert rec_t108["reused_fencing_token"] == 22
    assert rec_t108["reused_at"]
    assert rec_t108["reused_from_task"] == "T101"
    assert rec_t108["reused_from_receipt"] == ".agents/current/evidence/verify-T101.json"
    assert rec_t108["reused_from_receipt_sha256"] == rec_t101["receipt_sha256"]
    assert rec_t108["original_head_sha"] == rec_t101["head_sha"]
    assert rec_t108["original_execution_source"] == rec_t101["execution_source"]
    assert rec_t108["reuse_basis"] == "explicit_deterministic_same_candidate"

    parsed = proto.parse_tasks_yaml((host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8"))
    t108_obj = next(t for t in parsed["tasks"] if t["id"] == "T108")
    assert proto.validate_verify_receipt(host, "T108", t108_obj, goal_id="G582", check_digest=True) == []

    # 5. Chained reuse MUST NOT happen: remove all fresh receipts leaving ONLY reused verify-T108.json -> T109 MUST execute freshly
    for p in (host / ".agents/current/evidence").glob("verify-*.json"):
        if p.name != "verify-T108.json":
            p.unlink()
    _set_lock("third-owner", 33)
    r_chain = _proto(host, "run-verify", "--task-id", "T109")
    assert r_chain.returncode == 0, r_chain.stdout + r_chain.stderr
    assert "reused from" not in r_chain.stdout
    assert _run_count() == expected_count + 1
    rec_t109 = json.loads((host / ".agents/current/evidence/verify-T109.json").read_text(encoding="utf-8"))
    assert "reused_from_task" not in rec_t109


# ---------------------------------------------------------------------------
# U6M6-C3: Narrow CI Template Skip Scope & Doc-Trigger Consistency
# ---------------------------------------------------------------------------


def _extract_ci_coord_regex() -> str:
    ci_text = (REPO_ROOT / "templates/.github/workflows/ci.yml").read_text(encoding="utf-8")
    m = re.search(r"COORD_ONLY_RE='([^']+)'", ci_text)
    assert m is not None, "COORD_ONLY_RE not found in templates/.github/workflows/ci.yml"
    return m.group(1)


# contract: U6M6-C3
def test_ci_template_narrow_skip_regex_on_real_git_repo(tmp_path: Path) -> None:
    """Exact shell/regex classification logic from ci.yml sets product_changed=false ONLY for narrow coord/admin paths and true for scripts/config/protocol/goal/acceptance/release/product."""
    coord_re = _extract_ci_coord_regex()

    repo = tmp_path / "ci-classify-repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "CI Tester")
    _git(repo, "config", "user.email", "ci@example.com")
    (repo / "README.md").write_text("# base\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")

    def _classify_commit(rel_paths: list[str], content: str) -> str:
        before_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
        for rp in rel_paths:
            fp = repo / rp
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", f"touch {rel_paths}")
        shell_cmd = (
            f"COORD_ONLY_RE='{coord_re}'\n"
            f'NON_COORD="$(git diff --name-only "{before_sha}" HEAD -- | grep -Ev "$COORD_ONLY_RE" || true)"\n'
            'if [ -n "$NON_COORD" ]; then echo "product_changed=true"; else echo "product_changed=false"; fi'
        )
        proc = subprocess.run(["sh", "-c", shell_cmd], cwd=repo, capture_output=True, text=True, check=True)
        return proc.stdout.strip()

    # Pure coordination/admin paths -> product_changed=false
    coord_only_cases = [
        [".agents/current/TASKS.yaml"],
        [".agents/current/PROGRESS.jsonl"],
        [".agents/current/HANDOFF.md"],
        [".agents/current/DECISIONS.md"],
        [".agents/current/evidence/verify-T1.json"],
        [".agents/goals/G1/TASKS.yaml", ".agents/goals/G1/evidence/verify-T1.json"],
        [".agents/state/control.json"],
        [".agents/research/run-handles/run-1.json"],
        [".agents/lock.json", ".agents/coordination.json", ".agents/archive/G0/TASKS.yaml"],
    ]
    for idx, paths in enumerate(coord_only_cases):
        assert _classify_commit(paths, f"coord-{idx}\n") == "product_changed=false", f"Expected false for {paths}"

    # Scripts, config, controller-version, protocol, playbook, skills, adapters, GOAL/ACCEPTANCE/RELEASE, product -> product_changed=true
    must_test_cases = [
        [".agents/scripts/proto.py"],
        [".agents/config.json"],
        [".agents/controller-version.json"],
        [".agents/PROTOCOL.md"],
        [".agents/PLAYBOOK.md"],
        [".agents/skills/autodev-protocol/SKILL.md"],
        [".agents/adapters/codex.md"],
        [".agents/goals/G1/GOAL.md"],
        [".agents/goals/G1/ACCEPTANCE.json"],
        [".agents/goals/G1/RELEASE.json"],
        ["src/app.py"],
        # Mixed commit (coord + product) MUST run project-tests
        [".agents/current/TASKS.yaml", "src/app.py"],
    ]
    for idx, paths in enumerate(must_test_cases):
        assert _classify_commit(paths, f"prod-{idx}\n") == "product_changed=true", f"Expected true for {paths}"


# contract: U6M6-C3
def test_ci_paths_ignore_matches_protocol_and_adoption_guide() -> None:
    """paths-ignore in templates/.github/workflows/ci.yml matches runtime/PROTOCOL.md and docs/ADOPTION-GUIDE.md."""
    ci_text = (REPO_ROOT / "templates/.github/workflows/ci.yml").read_text(encoding="utf-8")
    protocol_text = (REPO_ROOT / "runtime/PROTOCOL.md").read_text(encoding="utf-8")
    guide_text = (REPO_ROOT / "docs/ADOPTION-GUIDE.md").read_text(encoding="utf-8")

    # No broad `grep -v '^\.agents/'` left in ci.yml
    assert "grep -v '^\\.agents/'" not in ci_text

    # Workflow-level paths-ignore entries exist in ci.yml (both push and pull_request)
    expected_ignores = [
        ".agents/coordination.json",
        ".agents/archive/**",
    ]
    for entry in expected_ignores:
        assert ci_text.count(f'- "{entry}"') >= 2, f"Expected {entry} in both push & pull_request paths-ignore"
        assert entry in protocol_text, f"Expected {entry} documented in runtime/PROTOCOL.md"
        assert entry in guide_text, f"Expected {entry} documented in docs/ADOPTION-GUIDE.md"


# ---------------------------------------------------------------------------
# Regression Tests for Review P0 / P1 Defects
# ---------------------------------------------------------------------------


# contract: U6M6-C2
def test_legacy_validate_verify_receipt_and_unlock_accept_reused_receipt_for_new_owner_and_token(
    tmp_path: Path,
) -> None:
    """Legacy auto_exec.validate_verify_receipt and proto.py unlock validate reused receipts against reused_by/reused_fencing_token while preserving original owner/fencing_token."""
    host, _bare = _init_host_with_origin(tmp_path, "u6m6-c2-p0-legacy-unlock")
    shared_cmd = "python3 -c 'import src.app; assert src.app.VALUE == 2'"
    spec = {
        "goal_id": "G580",
        "title": "Legacy unlock reused receipt",
        "acceptance_mode": "none",
        "anti_goals": ["No regressions"],
        "clauses": [{"id": "G580-C1", "text": "Deterministic check"}],
        "tasks": [
            {"id": "T101", "title": "Task 1", "write_scope": ["src/app.py"], "verify_cmd": shared_cmd, "verify_deterministic": True},
            {"id": "T102", "title": "Task 2", "write_scope": ["src/app.py"], "verify_cmd": shared_cmd, "verify_deterministic": True},
        ],
    }
    spec_path = host / ".tmp/p0-spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_path), "--force").returncode == 0
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "setup p0 legacy unlock")

    lock_path = host / ".agents/lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock.update({"status": "locked", "owner": "orig-worker", "task_id": "T101", "fencing_token": 11})
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0

    # Different worker & fencing_token runs verify for T102 -> reuses T101
    lock.update({"status": "locked", "owner": "reuser-worker", "task_id": "T102", "fencing_token": 12})
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    r2 = _proto(host, "run-verify", "--task-id", "T102")
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert "reused from T101" in r2.stdout

    rec_t102 = json.loads((host / ".agents/current/evidence/verify-T102.json").read_text(encoding="utf-8"))
    assert rec_t102["owner"] == "orig-worker"
    assert rec_t102["fencing_token"] == 11
    assert rec_t102["reused_by"] == "reuser-worker"
    assert rec_t102["reused_fencing_token"] == 12

    parsed = proto.parse_tasks_yaml((host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8"))
    t102_obj = next(t for t in parsed["tasks"] if t["id"] == "T102")

    # Legacy auto_exec.validate_verify_receipt passes for reuser-worker / 12 and rejects mismatched owner/token
    assert auto_exec.validate_verify_receipt(
        host, "T102", t102_obj, goal_id="G580", check_digest=True, expected_fencing_token=12, expected_owner="reuser-worker"
    ) == []
    errs_wrong_owner = auto_exec.validate_verify_receipt(
        host, "T102", t102_obj, goal_id="G580", check_digest=True, expected_fencing_token=12, expected_owner="orig-worker"
    )
    assert any("owner" in e for e in errs_wrong_owner), errs_wrong_owner
    errs_wrong_tok = auto_exec.validate_verify_receipt(
        host, "T102", t102_obj, goal_id="G580", check_digest=True, expected_fencing_token=11, expected_owner="reuser-worker"
    )
    assert any("fencing_token" in e for e in errs_wrong_tok), errs_wrong_tok

    # proto.py unlock for T102 moving to IN_REVIEW MUST succeed on legacy layout
    proto._set_task_fields_in_yaml(host / ".agents/current/TASKS.yaml", "T102", status="IN_REVIEW")
    ul = _proto(host, "unlock")
    assert ul.returncode == 0, ul.stdout + ul.stderr


# contract: U6M6-C2
def test_run_verify_blocks_reuse_when_acceptance_obligation_declares_target_or_independent(
    tmp_path: Path,
) -> None:
    """Mapped ACCEPTANCE.json obligations with environment=TARGET or independent=true MUST block reuse even without obligation_kind and even when task sets verify_deterministic: true."""
    host, _bare = _init_host_with_origin(tmp_path, "u6m6-c2-p1-acc-disqual")
    counter_file = host / ".tmp/acc-disqual-counter.log"
    shared_cmd = "python3 -c 'import src.app; assert src.app.VALUE == 2' && echo run >> .tmp/acc-disqual-counter.log"
    spec = {
        "goal_id": "G583",
        "title": "ACCEPTANCE obligation disqualifiers",
        "acceptance_mode": "none",
        "anti_goals": ["No regressions"],
        "clauses": [
            {"id": "G583-C0", "text": "Controlled deterministic check"},
            {"id": "G583-C1", "text": "Target env obligation"},
            {"id": "G583-C2", "text": "Independent obligation"},
        ],
        "tasks": [
            {"id": "T101", "title": "Controlled source", "clauses": ["G583-C0"], "write_scope": ["src/app.py"], "verify_cmd": shared_cmd, "verify_deterministic": True},
            {"id": "T102", "title": "Mapped TARGET clause", "clauses": ["G583-C1"], "write_scope": ["src/app.py"], "verify_cmd": shared_cmd, "verify_deterministic": True},
            {"id": "T103", "title": "Mapped independent clause", "clauses": ["G583-C2"], "write_scope": ["src/app.py"], "verify_cmd": shared_cmd, "verify_deterministic": True},
        ],
    }
    spec_path = host / ".tmp/p1-acc-spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_path), "--force").returncode == 0

    (host / ".agents/current/ACCEPTANCE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": "G583",
                "obligations": {
                    "G583-C0": {"criterion": "Controlled", "applicability": "REQUIRED", "environment": "CONTROLLED"},
                    "G583-C1": {"criterion": "Target", "applicability": "REQUIRED", "environment": "TARGET"},
                    "G583-C2": {"criterion": "Independent", "applicability": "REQUIRED", "environment": "CONTROLLED", "independent": True},
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (host / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "setup acceptance disqualifiers")

    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert len(counter_file.read_text(encoding="utf-8").splitlines()) == 1

    r_target = _proto(host, "run-verify", "--task-id", "T102")
    assert r_target.returncode == 0, r_target.stdout + r_target.stderr
    assert "reused from" not in r_target.stdout
    assert len(counter_file.read_text(encoding="utf-8").splitlines()) == 2

    r_indep = _proto(host, "run-verify", "--task-id", "T103")
    assert r_indep.returncode == 0, r_indep.stdout + r_indep.stderr
    assert "reused from" not in r_indep.stdout
    assert len(counter_file.read_text(encoding="utf-8").splitlines()) == 3


# contract: U6M6-C1
def test_complete_release_fails_closed_when_remote_fetch_fails_unless_no_fetch(tmp_path: Path) -> None:
    """complete-release fails closed with DELIVERY_FETCH_FAILED when remote fetch fails (instead of using stale refs/remotes), unless --no-fetch is passed."""
    host, _bare = _init_host_with_origin(tmp_path, "u6m6-c1-p1-fetch-fail")
    _candidate_sha, _cand_digest = _prepare_release_ready_goal(host, "G58", unified=False)

    # Land on origin/main and populate local refs/remotes/origin/main
    _git(host, "push", "origin", "HEAD:refs/heads/main")
    _git(host, "fetch", "origin", "main")

    # Point origin to an unreachable path so git fetch fails
    _git(host, "remote", "set-url", "origin", str(tmp_path / "does-not-exist-remote.git"))

    res_fail = _proto(host, "complete-release", "--json")
    assert res_fail.returncode != 0
    payload = json.loads(res_fail.stdout)
    assert payload["ok"] is False
    assert any("DELIVERY_FETCH_FAILED" in e for e in payload["errors"]), payload

    # Explicit --no-fetch uses existing local refs/remotes/origin/main and succeeds
    res_nf = _proto(host, "complete-release", "--no-fetch", "--json")
    assert res_nf.returncode == 0, res_nf.stdout + res_nf.stderr
    assert json.loads(res_nf.stdout)["ok"] is True


# contract: U6M6-C1
def test_complete_release_none_mode_rejects_undelivered_agents_only_changes(tmp_path: Path) -> None:
    """Undelivered acceptance_mode=none goal with .agents/-only changes MUST be rejected with DELIVERY_NOT_CONFIRMED until actually landed."""
    host, _bare = _init_host_with_origin(tmp_path, "u6m6-c1-p1-none-agents-only")
    spec = {
        "goal_id": "G58",
        "title": "None-mode agents-only goal",
        "acceptance_mode": "none",
        "anti_goals": ["No regressions"],
        "clauses": [{"id": "G58-C1", "text": "Protocol-only update"}],
        "tasks": [
            {
                "id": "T101",
                "title": "Update docs/protocol metadata only",
                "write_scope": [".agents/current/DECISIONS.md"],
                "verify_cmd": "python3 .agents/scripts/proto.py check",
            }
        ],
    }
    spec_path = host / ".tmp/none-spec.json"
    spec_path.parent.mkdir(parents=True, exist_ok=True)
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_path), "--acceptance-mode", "none", "--force").returncode == 0

    lock_path = host / ".agents/lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lock["status"] = "unlocked"
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")

    tasks_path = host / ".agents/current/TASKS.yaml"
    for tid in ("T000", "T101", "T998"):
        proto._set_task_fields_in_yaml(tasks_path, tid, status="DONE")
    (host / ".agents/current/DECISIONS.md").write_text("# Decisions\n- D1: agents-only change\n", encoding="utf-8")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "complete agents-only none-mode goal")
    assert _proto(host, "run-verify", "--task-id", "T101").returncode == 0
    assert _proto(host, "run-verify", "--task-id", "T998").returncode == 0
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "record verify receipts")

    # Product tree digest is identical to origin/main, yet HEAD is NOT on origin/main -> MUST REJECT
    res_reject = _proto(host, "complete-release", "--json")
    assert res_reject.returncode != 0
    payload = json.loads(res_reject.stdout)
    assert any("DELIVERY_NOT_CONFIRMED" in e for e in payload["errors"]), payload

    # After landing on origin/main, complete-release succeeds via ancestry
    _git(host, "push", "origin", "HEAD:refs/heads/main")
    res_ok = _proto(host, "complete-release", "--json")
    assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr
    assert json.loads(res_ok.stdout)["delivery_verification"] == "ancestry"


# contract: U6M6-C1
def test_complete_release_squash_matches_archived_release_record_even_when_stale_current_exists(
    tmp_path: Path,
) -> None:
    """_release_record_at_ref filters by goal_id so a stale .agents/current/RELEASE.json for an older goal never masks .agents/archive/<gid>/RELEASE.json."""
    host, bare = _init_host_with_origin(tmp_path, "u6m6-c1-p1-stale-current")
    candidate_sha, cand_digest = _prepare_release_ready_goal(host, "G58", unified=False)

    _git(host, "push", "origin", "dev/auto-dev")
    integrator = tmp_path / "integrator-stale"
    subprocess.run(["git", "clone", "-b", "main", str(bare), str(integrator)], check=True, capture_output=True)
    _git(integrator, "config", "user.name", "Integrator")
    _git(integrator, "config", "user.email", "integrator@example.com")
    _git(integrator, "fetch", "origin", "dev/auto-dev")
    _git(integrator, "merge", "--squash", "FETCH_HEAD")

    # Move G58 RELEASE.json to .agents/archive/G58/RELEASE.json and plant a stale G_OLD record at .agents/current/RELEASE.json
    g58_rel_text = (integrator / ".agents/current/RELEASE.json").read_text(encoding="utf-8")
    arch_dir = integrator / ".agents/archive/G58"
    arch_dir.mkdir(parents=True, exist_ok=True)
    (arch_dir / "RELEASE.json").write_text(g58_rel_text, encoding="utf-8")
    (integrator / ".agents/current/RELEASE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": "G_OLD",
                "candidate": "0" * 40,
                "verdict": "PASS",
                "accepted": True,
                "product_tree_digest": "0" * 64,
                "results": {},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(integrator, "add", "-A")
    _git(integrator, "commit", "-m", "Squash G58 archived with stale current RELEASE.json")
    squash_sha = _git(integrator, "rev-parse", "HEAD").stdout.strip()
    _git(integrator, "push", "origin", "main")

    # Confirm candidate_sha is not an ancestor of squash_sha
    assert subprocess.run(
        ["git", "merge-base", "--is-ancestor", candidate_sha, squash_sha],
        cwd=host,
        capture_output=True,
        check=False,
    ).returncode != 0

    res_ok = _proto(host, "complete-release", "--merge-sha", squash_sha, "--json")
    assert res_ok.returncode == 0, res_ok.stdout + res_ok.stderr
    data = json.loads(res_ok.stdout)
    assert data["ok"] is True
    assert data["delivery_verification"] == "tree_digest_and_release_record"
    assert auto_exec.compute_product_tree_digest(host, ref=squash_sha) == cand_digest
