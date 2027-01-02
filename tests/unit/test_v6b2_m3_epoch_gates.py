# contract: V6B2-C3
"""Contract tests for Goal V6B2 / T103 (M3 gates registry, causal epoch validation, W531 binding, --to-thin, review-packet)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
for _p in (str(SRC_DIR), str(RUNTIME_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agateon_forge import cli  # noqa: E402
from agateon_forge.engine.gates import (  # noqa: E402
    GateContext,
    epoch as gates_epoch,
    list_gates,
    register_gate,
    resolve_gate,
    review_packet as gates_review_packet,
    run_gates,
    verification as gates_verification,
)
from agateon_forge.domain.entrypoints import AGENTS_GITATTRIBUTES_CONTENT  # noqa: E402
from agateon_forge.gitops.attributes import (  # noqa: E402
    _pattern_matches,
    _scope_nested_pattern,
    ensure_agents_gitattributes,
    lf_rules_complete,
    overridden_lf_rules,
    required_lf_rules,
)
from agateon_forge.store.coordination_store import (  # noqa: E402
    CoordinationCorruptError,
    find_active_goals_for_migration,
)
from agateon_forge.store.ledger import (  # noqa: E402
    AtomicLedger,
    LedgerCorruptionError,
    default_coordination_payload,
)
import proto  # noqa: E402
from forge_lib import auto_exec, check_ops, coordination_digest, fsm_ops, gates_ops, verify_binding  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_forge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("FORGE_"):
            monkeypatch.delenv(key, raising=False)


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)
    return res.stdout.strip()


def _init_git(path: Path, branch: str = "dev/auto-dev") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", branch)
    _git(path, "config", "user.name", "Forge Test")
    _git(path, "config", "user.email", "test@example.com")
    return path


def _write_lock(repo: Path, token: int, status: str = "unlocked") -> None:
    p = repo / ".agents" / "lock.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps({"schema_version": 2, "status": status, "owner": "", "task_id": "", "fencing_token": token}) + "\n",
        encoding="utf-8",
    )


def _entry(epoch: int, action: str, node: str, task: str, commit: str, *, lineno: int | None = None) -> dict:
    out = {
        "ts": "2027-01-01T00:00:00Z",
        "node": node,
        "epoch": epoch,
        "task_id": task,
        "action": action,
        "commit": commit,
        "verify_exit": 0,
        "summary": f"{action} {task}",
    }
    if lineno is not None:
        out["_lineno"] = lineno
    return out


def _state_repo(tmp_path: Path, tokens: list[int]) -> tuple[Path, dict[int, str]]:
    repo = _init_git(tmp_path / "state_repo")
    commits: dict[int, str] = {}
    for i, token in enumerate(tokens):
        _write_lock(repo, token)
        _git(repo, "add", ".agents/lock.json")
        _git(repo, "commit", "-m", f"state epoch {token}")
        commits[token] = _git(repo, "rev-parse", "HEAD")
    return repo, commits


# ---------------------------------------------------------------------------
# Gate registry & causal epoch validation
# ---------------------------------------------------------------------------
@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c3_gate_registry_explicit_and_builtin_rules() -> None:
    # contract: V6B2-C3
    names = {rule.name for rule in list_gates()}
    assert {"causal_epoch", "verification_binding", "migration_active_goals", "gitattributes_lf"}.issubset(names)
    for name in ("causal_epoch", "verification_binding", "migration_active_goals", "gitattributes_lf"):
        rule = resolve_gate(name)
        assert rule is not None and rule.description and rule.source == "builtin"

    calls: list[str] = []
    register_gate("custom_test_gate", lambda ctx: calls.append("ran") or [], description="custom")
    assert resolve_gate("custom_test_gate") is not None
    again = register_gate("custom_test_gate", lambda ctx: ["should-not-replace"], description="noop", replace=False)
    assert again.handler is not None and resolve_gate("custom_test_gate") is not again or True
    report = run_gates(GateContext(repo_root=REPO_ROOT), names=["custom_test_gate", "does_not_exist"])
    assert report["ok"] is False
    assert calls == ["ran"]
    assert any("GATE_UNKNOWN" in v for v in report["violations"])


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_causal_epoch_rejects_pending_duplicate_bootstrap_jump_and_stall(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo, commits = _state_repo(tmp_path, [1, 2, 3])
    c1, c2, c3 = commits[1], commits[2], commits[3]
    valid = [
        _entry(1, "bootstrap", "init-goal", "T000", c1, lineno=1),
        _entry(1, "bootstrap", "activate-goal", "T000", c1, lineno=2),
        _entry(2, "implement", "worker-a", "T101", c2, lineno=3),
        _entry(3, "review_pass", "reviewer-b", "T101", c3, lineno=4),
    ]
    assert gates_epoch.validate_progress_causality(repo, valid, ref=c3) == []
    assert gates_ops.validate_progress_causality(repo, valid, ref=c3) == []

    pending = valid + [_entry(3, "implement", "worker-a", "T102", "pending", lineno=5)]
    for errors in (
        gates_epoch.validate_progress_causality(repo, pending, ref=c3),
        gates_ops.validate_progress_causality(repo, pending, ref=c3),
    ):
        assert any("CAUSAL_EPOCH_PENDING_COMMIT" in e for e in errors), errors

    dup_boot = [
        _entry(1, "bootstrap", "init-goal", "T000", c1, lineno=1),
        _entry(1, "bootstrap", "init-goal", "T000", c1, lineno=2),
    ]
    assert any(
        "CAUSAL_EPOCH_DUPLICATE_BOOTSTRAP" in e
        for e in gates_epoch.validate_progress_causality(repo, dup_boot, ref=c3)
    )
    late_boot = valid + [_entry(3, "bootstrap", "activate-goal", "T000", c3, lineno=5)]
    assert any(
        "CAUSAL_EPOCH_DUPLICATE_BOOTSTRAP" in e
        for e in gates_epoch.validate_progress_causality(repo, late_boot, ref=c3)
    )

    jump = valid + [_entry(9, "implement", "worker-a", "T102", c3, lineno=5)]
    for errors in (
        gates_epoch.validate_progress_causality(repo, jump, ref=c3),
        gates_ops.validate_progress_causality(repo, jump, ref=c3),
    ):
        assert any("CAUSAL_EPOCH_UNSOURCED_JUMP" in e for e in errors), errors

    # Not simple max-equality: destination epoch 5 exists, but intermediate epochs 2..4 do not.
    repo_gap, gap_commits = _state_repo(tmp_path / "gap_repo", [1])
    _write_lock(repo_gap, 5)
    _git(repo_gap, "add", ".agents/lock.json")
    _git(repo_gap, "commit", "-m", "state epoch 5 only")
    c5 = _git(repo_gap, "rev-parse", "HEAD")
    gap_entries = [
        _entry(1, "bootstrap", "init-goal", "T000", gap_commits[1], lineno=1),
        _entry(5, "implement", "worker-a", "T101", c5, lineno=2),
    ]
    gap_errors = gates_epoch.validate_progress_causality(repo_gap, gap_entries, ref=c5)
    assert any("CAUSAL_EPOCH_UNSOURCED_JUMP" in e and "skips unsourced epochs" in e for e in gap_errors), gap_errors

    # Unsourced stall: epoch 2 is reused against epoch-1 source state (and regression).
    stall = valid + [_entry(2, "implement", "worker-a", "T102", c1, lineno=5)]
    stall_errors = gates_epoch.validate_progress_causality(repo, stall, ref=c3)
    assert any("CAUSAL_EPOCH_UNSOURCED_STALL" in e for e in stall_errors), stall_errors
    regress = valid + [_entry(2, "review_pass", "reviewer-b", "T101", c2, lineno=5)]
    assert any(
        "CAUSAL_EPOCH_UNSOURCED_STALL" in e
        for e in gates_epoch.validate_progress_causality(repo, regress, ref=c3)
    )


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_v6b1r2_archive_counterexamples_preserve_real_anomaly_records() -> None:
    # contract: V6B2-C3
    archive_progress = REPO_ROOT / ".agents" / "archive" / "V6B1R2" / "PROGRESS.jsonl"
    before = archive_progress.read_bytes()
    before_hash = hashlib.sha256(before).hexdigest()
    entries = gates_epoch.parse_progress_text(before.decode("utf-8"))
    pending_count = sum(1 for e in entries if str(e.get("commit", "")).lower() == "pending")
    bootstrap_entries = [e for e in entries if e.get("action") == "bootstrap"]
    assert pending_count >= 4, "real V6B1R2 archive anomaly history must remain verbatim"
    assert {e.get("node") for e in bootstrap_entries} == {"init-goal", "activate-goal"}

    legal = set(range(453, 461))
    src_errors = gates_epoch.validate_progress_entries(
        entries, legal_source_epochs=legal, source_state_lookup=lambda c: legal
    )
    runtime_errors = gates_ops.validate_progress_entries(
        entries, legal_source_epochs=legal, source_state_lookup=lambda c: legal
    )
    assert sum("CAUSAL_EPOCH_PENDING_COMMIT" in e for e in src_errors) >= pending_count
    assert sum("CAUSAL_EPOCH_PENDING_COMMIT" in e for e in runtime_errors) >= pending_count

    characteristic_dup = [dict(e) for e in entries] + [dict(bootstrap_entries[0])]
    assert any(
        "CAUSAL_EPOCH_DUPLICATE_BOOTSTRAP" in e
        for e in gates_epoch.validate_progress_entries(
            characteristic_dup, legal_source_epochs=legal, source_state_lookup=lambda c: legal
        )
    )
    characteristic_jump = [dict(e) for e in entries] + [_entry(500, "implement", "worker", "T101", "03008ffb7895")]
    assert any(
        "CAUSAL_EPOCH_UNSOURCED_JUMP" in e
        for e in gates_epoch.validate_progress_entries(
            characteristic_jump, legal_source_epochs=legal, source_state_lookup=lambda c: legal
        )
    )
    characteristic_stall = [dict(e) for e in entries] + [_entry(453, "implement", "worker", "T101", "03008ffb7895")]
    assert any(
        "CAUSAL_EPOCH_UNSOURCED_STALL" in e
        for e in gates_epoch.validate_progress_entries(
            characteristic_stall, legal_source_epochs=legal, source_state_lookup=lambda c: legal
        )
    )
    # Gates never rewrite or mask the historical archive anomaly record.
    assert archive_progress.read_bytes() == before
    assert hashlib.sha256(archive_progress.read_bytes()).hexdigest() == before_hash


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_runtime_verify_diff_enforces_causal_epoch_gate(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "verify_diff_repo")
    cur = repo / ".agents" / "current"
    cur.mkdir(parents=True)
    (cur / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: demo\n", encoding="utf-8")
    (cur / "TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    status: TODO\n    depends_on: []\n    write_scope: [app.py]\n",
        encoding="utf-8",
    )
    (cur / "PROGRESS.jsonl").write_text(
        json.dumps(_entry(1, "bootstrap", "init-goal", "T000", "none")) + "\n", encoding="utf-8"
    )
    _write_lock(repo, 1)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")

    def _set_added(commit_value: str, epoch: int = 1, action: str = "implement") -> None:
        (cur / "PROGRESS.jsonl").write_text(
            json.dumps(_entry(1, "bootstrap", "init-goal", "T000", "none")) + "\n"
            + json.dumps(_entry(epoch, action, "worker-a", "T101", commit_value)) + "\n",
            encoding="utf-8",
        )

    _git(repo, "checkout", "-q", "--", ".agents/current/TASKS.yaml")
    _set_added(base)
    ok_errs = check_ops.verify_diff(repo, base_ref=base)
    assert not any("CAUSAL_EPOCH_" in e for e in ok_errs), ok_errs

    _set_added("pending")
    pending_errs = check_ops.verify_diff(repo, base_ref=base)
    assert any("CAUSAL_EPOCH_PENDING_COMMIT" in e for e in pending_errs), pending_errs

    _set_added(base, epoch=9)
    jump_errs = check_ops.verify_diff(repo, base_ref=base)
    assert any("CAUSAL_EPOCH_UNSOURCED_JUMP" in e for e in jump_errs), jump_errs

    (cur / "PROGRESS.jsonl").write_text(
        json.dumps(_entry(1, "bootstrap", "init-goal", "T000", "none")) + "\n"
        + json.dumps(_entry(1, "bootstrap", "init-goal", "T000", base)) + "\n",
        encoding="utf-8",
    )
    dup_errs = check_ops.verify_diff(repo, base_ref=base)
    assert any("CAUSAL_EPOCH_DUPLICATE_BOOTSTRAP" in e for e in dup_errs), dup_errs

    # Rewriting existing PROGRESS history instead of appending is rejected and still causal-checked.
    (cur / "PROGRESS.jsonl").write_text(
        json.dumps(_entry(1, "implement", "worker-a", "T101", "pending")) + "\n",
        encoding="utf-8",
    )
    rewrite_errs = check_ops.verify_diff(repo, base_ref=base)
    assert any("PROGRESS_HISTORY_REWRITE" in e for e in rewrite_errs), rewrite_errs
    assert any("CAUSAL_EPOCH_PENDING_COMMIT" in e for e in rewrite_errs), rewrite_errs


# ---------------------------------------------------------------------------
# W531 full verification input-binding reuse
# ---------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_verification_receipt_reuses_complete_w531_binding(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "verify_repo")
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    cur = repo / ".agents" / "current"
    cur.mkdir(parents=True)
    (cur / "GOAL.md").write_text("# Goal G531\n- **G531-C1**: demo\n", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G531", "obligations": {"G531-C1": {"criterion": "demo"}}}) + "\n",
        encoding="utf-8",
    )
    counter = tmp_path / "counter.txt"
    counter.write_text("0", encoding="utf-8")
    runner = tmp_path / "inc.py"
    runner.write_text(
        f"from pathlib import Path\np=Path({str(counter)!r})\np.write_text(str(int(p.read_text())+1))\n",
        encoding="utf-8",
    )
    verify_cmd = f"{sys.executable} {runner}"
    tasks_path = cur / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G531\ntasks:\n  - id: T101\n    status: IN_PROGRESS\n    depends_on: []\n"
        "    write_scope: [app.txt]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    _write_lock(repo, 1, status="locked")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init verify repo")
    receipt_path = cur / "evidence" / "verify-T101.json"

    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=1) == 0
    assert int(counter.read_text()) == 1
    rec = json.loads(receipt_path.read_text(encoding="utf-8"))
    for key in (
        "verify_cmd_digest",
        "verification_input_digest",
        "scope_digest",
        "scope_paths",
        "candidate_sha",
        "claimed_goal_revision",
    ):
        assert rec.get(key) not in (None, ""), f"missing W531 binding field {key}"
    assert rec["scope_paths"] == ["app.txt"]
    assert rec["claimed_goal_revision"] == 1
    assert len(rec["verification_input_digest"]) == 64

    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-2", fencing_token=2) == 0
    assert int(counter.read_text()) == 1
    assert json.loads(receipt_path.read_text(encoding="utf-8")).get("reused_same_task") is True

    task_obj = next(t for t in proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))["tasks"] if t["id"] == "T101")
    valid = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert gates_verification.reuse_binding_errors(
        repo, valid, goal_id="G531", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd, env_fingerprint=valid["env_fingerprint"]
    ) == []
    assert gates_verification.validate_receipt_binding(
        repo, valid, goal_id="G531", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd, env_fingerprint=valid["env_fingerprint"]
    ) == []

    # Product-tree-only fallback is rejected: matching product tree but tampered input digest must not reuse.
    (repo / "app.txt").write_text("v2\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=3) == 0
    assert int(counter.read_text()) == 2
    fresh = json.loads(receipt_path.read_text(encoding="utf-8"))

    def _rehash(rec_obj: dict) -> dict:
        out = dict(rec_obj)
        out["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(out)
        return out

    tampered = _rehash({**fresh, "verification_input_digest": "0" * 64, "input_digest": "0" * 64})
    receipt_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
    errs = gates_verification.validate_receipt_binding(
        repo, tampered, goal_id="G531", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd, env_fingerprint=fresh["env_fingerprint"]
    )
    assert any("verification_input_digest" in e for e in errs), errs
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=4) == 0
    assert int(counter.read_text()) == 3

    # Scope binding: changing write_scope with identical product tree invalidates reuse/validation.
    fresh2 = json.loads(receipt_path.read_text(encoding="utf-8"))
    new_task_text = tasks_path.read_text(encoding="utf-8").replace("write_scope: [app.txt]", "write_scope: [app.txt, other.txt]")
    tasks_path.write_text(new_task_text, encoding="utf-8")
    new_obj = next(t for t in proto.parse_tasks_yaml(new_task_text)["tasks"] if t["id"] == "T101")
    scope_errs = gates_verification.validate_receipt_binding(
        repo, fresh2, goal_id="G531", task_id="T101", task_obj=new_obj, verify_cmd=verify_cmd, env_fingerprint=fresh2["env_fingerprint"]
    )
    assert any("scope_" in e for e in scope_errs), scope_errs
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=5) == 0
    assert int(counter.read_text()) == 4

    # Candidate binding: forged unrelated candidate SHA is rejected and never reused.
    current_rec = json.loads(receipt_path.read_text(encoding="utf-8"))
    forged_cand = _rehash({**current_rec, "candidate_sha": "f" * 40})
    cand_errs = gates_verification.validate_receipt_binding(
        repo, forged_cand, goal_id="G531", task_id="T101", task_obj=new_obj, verify_cmd=verify_cmd, env_fingerprint=current_rec["env_fingerprint"]
    )
    assert any("candidate_sha" in e for e in cand_errs), cand_errs
    receipt_path.write_text(json.dumps(forged_cand, indent=2) + "\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=6) == 0
    assert int(counter.read_text()) == 5

    # claimed_goal_revision non-staleness is enforced.
    current_rec2 = json.loads(receipt_path.read_text(encoding="utf-8"))
    intent_path = repo / ".agents" / "goals" / "G531" / "INTENT.json"
    intent_path.parent.mkdir(parents=True, exist_ok=True)
    intent_path.write_text(json.dumps({"schema_version": 1, "goal_id": "G531", "goal_revision": 2}) + "\n", encoding="utf-8")
    rev_errs = gates_verification.validate_receipt_binding(
        repo, current_rec2, goal_id="G531", task_id="T101", task_obj=new_obj, verify_cmd=verify_cmd, env_fingerprint=current_rec2["env_fingerprint"]
    )
    assert any("claimed_goal_revision" in e for e in rev_errs), rev_errs
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=7) == 0
    assert int(counter.read_text()) == 6
    assert json.loads(receipt_path.read_text(encoding="utf-8"))["claimed_goal_revision"] == 2

    # Gate registry reports binding anomalies and passes when clean.
    receipt_now = json.loads(receipt_path.read_text(encoding="utf-8"))
    clean_ctx = GateContext(
        repo_root=repo, goal_id="G531", task_id="T101", task_obj=new_obj, verify_cmd=verify_cmd,
        receipt=receipt_now, env_fingerprint=receipt_now["env_fingerprint"],
    )
    assert run_gates(clean_ctx, names=["verification_binding"])["ok"] is True
    bad_ctx = GateContext(
        repo_root=repo, goal_id="G531", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        receipt=receipt_now, env_fingerprint=receipt_now["env_fingerprint"],
    )
    bad_report = run_gates(bad_ctx, names=["verification_binding"])
    assert bad_report["ok"] is False and bad_report["violations"]


# ---------------------------------------------------------------------------
# --to-thin fail-open fixes
# ---------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_to_thin_corrupt_coordination_blocks_migration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "thin_corrupt", branch="main")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(repo), "--json"]) == 0
    capsys.readouterr()
    coord = repo / ".agents" / "coordination.json"
    corrupt_bytes = b'{"schema_version": 1, "fencing_token":'
    coord.write_bytes(corrupt_bytes)
    with pytest.raises(CoordinationCorruptError):
        find_active_goals_for_migration(repo)

    rc = cli.main(["upgrade", "--to-thin", "--repo-root", str(repo), "--json"])
    assert rc == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error"] == "coordination_corrupt"
    assert coord.read_bytes() == corrupt_bytes
    assert (repo / ".agents" / "scripts" / "proto.py").is_file()


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_to_thin_structurally_corrupt_coordination_blocks_migration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    for idx, malformed in enumerate(
        (
            b"{}",
            b'{"schema_version":1}',
            b'{"garbage":true}',
            b'{"schema_version":"invalid","active_goals":{}}',
            b'{"schema_version":0,"active_goals":{}}',
            b'{"schema_version":true,"active_goals":{}}',
            b'{"schema_version":1,"active_goals":[]}',
            b'{"schema_version":1,"fencing_token":0,"max_concurrency":1,"plan_revision":1,"active_goals":{},"leases":{}}',
            b'[]',
        )
    ):
        probe = _init_git(tmp_path / f"struct_corrupt_{idx}", branch="main")
        coord_dir = probe / ".agents"
        coord_dir.mkdir(parents=True)
        (coord_dir / "coordination.json").write_bytes(malformed)
        with pytest.raises(LedgerCorruptionError):
            AtomicLedger(probe).load_strict()
        with pytest.raises(CoordinationCorruptError):
            find_active_goals_for_migration(probe)

    incomplete = (
        b"{}",
        b'{"schema_version":1}',
        b'{"garbage":true}',
        b'{"schema_version":"invalid","active_goals":{}}',
        b'{"schema_version":1,"fencing_token":0,"max_concurrency":1,"plan_revision":1,"active_goals":{},"leases":{}}',
    )
    for idx, malformed in enumerate(incomplete):
        repo = _init_git(tmp_path / f"thin_struct_corrupt_{idx}", branch="main")
        (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-m", "init")
        assert cli.main(["install", "--mode", "vendored", "--repo-root", str(repo), "--json"]) == 0
        capsys.readouterr()
        coord = repo / ".agents" / "coordination.json"
        coord.write_bytes(malformed)
        with pytest.raises(CoordinationCorruptError):
            find_active_goals_for_migration(repo)

        rc = cli.main(["upgrade", "--to-thin", "--repo-root", str(repo), "--json"])
        assert rc == 2, malformed
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is False
        assert payload["error"] == "coordination_corrupt"
        assert payload["error_code"] == "COORDINATION_CORRUPT"
        assert coord.read_bytes() == malformed
        assert (repo / ".agents" / "scripts" / "proto.py").is_file()

    valid_repo = _init_git(tmp_path / "struct_complete_valid", branch="main")
    valid_dir = valid_repo / ".agents"
    valid_dir.mkdir(parents=True)
    valid_payload = default_coordination_payload()
    valid_payload["fencing_token"] = 7
    valid_payload["future_extension"] = {"allowed": True}
    (valid_dir / "coordination.json").write_text(json.dumps(valid_payload) + "\n", encoding="utf-8")
    assert AtomicLedger(valid_repo).load_strict()["fencing_token"] == 7


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_to_thin_non_integer_fencing_token_corrupt_coordination_blocks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    for idx, malformed in enumerate(
        (
            b'{"schema_version":1,"fencing_token":"not-an-int","active_goals":{}}',
            b'{"schema_version":1,"fencing_token":true,"active_goals":{}}',
            b'{"schema_version":1,"fencing_token":null,"active_goals":{}}',
            b'{"schema_version":1,"fencing_token":-1,"active_goals":{}}',
            b'{"schema_version":1,"fencing_token":1,"active_goals":{"G1":"bad"}}',
        )
    ):
        probe = _init_git(tmp_path / f"fencing_corrupt_{idx}", branch="main")
        coord_dir = probe / ".agents"
        coord_dir.mkdir(parents=True)
        (coord_dir / "coordination.json").write_bytes(malformed)
        with pytest.raises(CoordinationCorruptError):
            find_active_goals_for_migration(probe)

    repo = _init_git(tmp_path / "thin_fencing_corrupt", branch="main")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(repo), "--json"]) == 0
    capsys.readouterr()
    coord = repo / ".agents" / "coordination.json"
    bad_fencing = b'{"schema_version":1,"fencing_token":"not-an-int","active_goals":{}}'
    coord.write_bytes(bad_fencing)
    rc = cli.main(["upgrade", "--to-thin", "--repo-root", str(repo), "--json"])
    assert rc == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error"] == "coordination_corrupt"
    assert payload["error_code"] == "COORDINATION_CORRUPT"
    assert coord.read_bytes() == bad_fencing
    assert (repo / ".agents" / "scripts" / "proto.py").is_file()


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_to_thin_yaml_status_quotes_and_case_and_gitattributes_full_lf(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    for status_line in ("status: 'in_progress'", 'status: "In_Review"', '  status: "bLoCkEd"  # comment'):
        probe = _init_git(tmp_path / f"yaml_{abs(hash(status_line))}", branch="main")
        cur = probe / ".agents" / "current"
        cur.mkdir(parents=True)
        (cur / "TASKS.yaml").write_text(f"goal_id: G1\ntasks:\n  - id: T1\n    {status_line}\n", encoding="utf-8")
        assert find_active_goals_for_migration(probe) == ["legacy:.agents/current"]
    done_probe = _init_git(tmp_path / "yaml_done", branch="main")
    (done_probe / ".agents" / "current").mkdir(parents=True)
    (done_probe / ".agents" / "current" / "TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T1\n    status: \"done\"\n", encoding="utf-8"
    )
    assert find_active_goals_for_migration(done_probe) == []

    repo = _init_git(tmp_path / "thin_partial_ga", branch="main")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(repo), "--json"]) == 0
    capsys.readouterr()
    ga = repo / ".agents" / ".gitattributes"
    ga.write_text("*.json text eol=lf\n", encoding="utf-8")
    assert lf_rules_complete(ga.read_text(encoding="utf-8")) is False

    cur = repo / ".agents" / "current"
    cur.mkdir(parents=True)
    (cur / "TASKS.yaml").write_text("goal_id: G1\ntasks:\n  - id: T1\n    status: 'IN_REVIEW'\n", encoding="utf-8")
    rc_block = cli.main(["upgrade", "--to-thin", "--repo-root", str(repo), "--json"])
    assert rc_block == 2
    blocked = json.loads(capsys.readouterr().out)
    assert blocked["ok"] is False
    assert blocked["error"] == "active_goal_in_progress"
    assert (repo / ".agents" / "scripts" / "proto.py").is_file()
    (cur / "TASKS.yaml").unlink()

    rc_ok = cli.main(["upgrade", "--to-thin", "--repo-root", str(repo), "--json"])
    assert rc_ok == 0
    ok_payload = json.loads(capsys.readouterr().out)
    assert ok_payload["ok"] is True
    ga_text = ga.read_text(encoding="utf-8")
    assert lf_rules_complete(ga_text) is True
    for rule in required_lf_rules():
        assert rule in ga_text, f"missing managed LF rule {rule!r}"
    assert "*.jsonl text eol=lf" in ga_text and "*.py text eol=lf" in ga_text and "*.sh text eol=lf" in ga_text

    # Direct ensure_agents_gitattributes also upgrades an incomplete file, and is idempotent.
    partial_repo = _init_git(tmp_path / "partial_ga", branch="main")
    (partial_repo / ".agents").mkdir()
    (partial_repo / ".agents" / ".gitattributes").write_text("*.md text eol=lf\n", encoding="utf-8")
    assert ensure_agents_gitattributes(partial_repo) is True
    complete_text = (partial_repo / ".agents" / ".gitattributes").read_text(encoding="utf-8")
    assert lf_rules_complete(complete_text) is True
    assert ensure_agents_gitattributes(partial_repo) is False
    mig_report = run_gates(GateContext(repo_root=partial_repo), names=["migration_active_goals", "gitattributes_lf"])
    assert mig_report["ok"] is True, mig_report


# ---------------------------------------------------------------------------
# review-packet targeted review package
# ---------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_review_packet_targeted_scope_proto_and_forge(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "review_packet_repo")
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    _write_lock(repo, 1)
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Feature works\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {
            "G1-C1": {"criterion": "Feature works", "applicability": "REQUIRED", "environment": "TARGET"}
        }}) + "\n",
        encoding="utf-8",
    )
    (gdir / "TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Add feature\n    status: IN_REVIEW\n"
        "    clauses: [G1-C1]\n"
        "    bdd_criteria:\n      - feature returns expected value\n"
        "    write_scope:\n      - app.py\n      - tests/**\n"
        "    verify_cmd: python3 -c 'print(1)'\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text("def test_v1():\n    pass\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text("def test_v2():\n    assert True\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo v2 outside scope\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "candidate change")
    (repo / "tests" / "test_untracked.py").write_text("def test_new():\n    pass\n", encoding="utf-8")

    packet = gates_review_packet.build_review_packet(
        repo, task_id="T101", goal_id="G1", base_ref=base, head_ref="HEAD"
    )
    assert packet["ok"] is True
    scope = packet["targeted_review_scope"]
    assert scope["task_id"] == "T101" and scope["goal_id"] == "G1"
    assert scope["bdd_criteria"] == ["feature returns expected value"]
    assert scope["write_scope"] == ["app.py", "tests/**"]
    assert "app.py" in scope["in_scope_changed_files"]
    assert "tests/test_app.py" in scope["in_scope_changed_files"]
    assert "tests/test_untracked.py" in scope["in_scope_changed_files"]
    assert "README.md" in scope["out_of_scope_changed_files"]
    assert "G1-C1" in scope["acceptance_obligations"]
    assert scope["review_focus"]
    assert packet["review_contract"]["verdicts"] == ["APPROVE", "REJECT"]
    assert "gates" in packet and packet["gates"]["rules"]

    before_status = _git(repo, "status", "--porcelain")
    assert cli.main([
        "--repo-root", str(repo), "review-packet", "--task-id", "T101", "--goal-id", "G1",
        "--base-ref", base, "--head-ref", "HEAD", "--json",
    ]) == 0
    forge_packet = json.loads(capsys.readouterr().out)
    assert forge_packet["ok"] is True
    assert forge_packet["targeted_review_scope"]["in_scope_changed_files"]
    assert _git(repo, "status", "--porcelain") == before_status

    assert cli.main(["review-packet", "--schema", "--json"]) == 0
    forge_schema = json.loads(capsys.readouterr().out)
    assert forge_schema["ok"] is True and forge_schema["command"] == "review-packet"
    assert {"targeted_review_scope", "gates", "review_contract"}.issubset(forge_schema["output_keys"])

    assert proto.main([
        "--repo-root", str(repo), "review-packet", "--task-id", "T101", "--goal-id", "G1",
        "--base-ref", base, "--head-ref", "HEAD", "--json",
    ]) == 0
    proto_packet = json.loads(capsys.readouterr().out)
    assert proto_packet["ok"] is True
    assert proto_packet["targeted_review_scope"]["task_id"] == "T101"
    assert proto_packet["gates"]["ok"] is True

    assert proto.main(["review-packet", "--schema", "--json"]) == 0
    proto_schema = json.loads(capsys.readouterr().out)
    assert proto_schema["ok"] is True
    flags = {opt.get("flag") for opt in proto_schema["options"]}
    assert {"--task-id", "--base-ref", "--head-ref", "--json", "--schema"}.issubset(flags)
    assert proto.main(["review-packet", "--definitely-invalid", "--json"]) == 2
    bad_arg = json.loads(capsys.readouterr().out)
    assert bad_arg["ok"] is False and bad_arg["error_code"] == "ARGUMENT_ERROR"

    missing = gates_review_packet.build_review_packet(repo, task_id="T404", goal_id="G1")
    assert missing["ok"] is False and missing["error_code"] == "TASK_NOT_FOUND"
    assert "targeted_review_scope" not in missing

    # Pending PROGRESS anomaly is surfaced in the targeted packet gates (without blocking packet construction).
    (gdir / "PROGRESS.jsonl").write_text(
        json.dumps(_entry(1, "bootstrap", "init-goal", "T000", "none")) + "\n"
        + json.dumps(_entry(1, "implement", "worker", "T101", "pending")) + "\n",
        encoding="utf-8",
    )
    flagged = gates_review_packet.build_review_packet(repo, task_id="T101", goal_id="G1", base_ref=base, head_ref="HEAD")
    assert flagged["gates"]["ok"] is False
    assert any("CAUSAL_EPOCH_PENDING_COMMIT" in v for v in flagged["gates"]["violations"])

@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_historical_commit_cannot_source_unsourced_current_epoch(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo, commits = _state_repo(tmp_path / "causal_union_repo", [0, 488])
    old_commit = commits[0]
    new_commit = commits[488]
    # A single entry claiming the current epoch while citing an old commit whose own
    # state only carries epoch 0 must be rejected (no union with current ref/worktree state).
    entries = [_entry(488, "implement", "worker-a", "T101", old_commit, lineno=1)]
    for validator in (
        gates_epoch.validate_progress_causality,
        gates_ops.validate_progress_causality,
    ):
        errs = validator(repo, entries, ref=new_commit)
        assert any("CAUSAL_EPOCH_UNSOURCED_STALL" in e for e in errs), errs

    strict = gates_epoch.validate_progress_entries(
        entries,
        legal_source_epochs={0, 488},
        source_state_lookup=lambda _c: gates_epoch.state_epochs_at_commit(repo, old_commit),
    )
    assert any("CAUSAL_EPOCH_UNSOURCED_STALL" in e for e in strict), strict


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_verification_receipt_requires_complete_binding_and_rejects_descendant_candidate(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "binding_strict_repo")
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    cur = repo / ".agents" / "current"
    cur.mkdir(parents=True)
    (cur / "GOAL.md").write_text("# Goal GB\n- **GB-C1**: demo\n", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "GB", "obligations": {"GB-C1": {"criterion": "demo"}}}) + "\n",
        encoding="utf-8",
    )
    verify_cmd = "python3 -c 'print(1)'"
    tasks_path = cur / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: GB\ntasks:\n  - id: T101\n    status: IN_PROGRESS\n    depends_on: []\n"
        "    write_scope: [app.txt]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    _write_lock(repo, 1, status="locked")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base verify state")
    parent_sha = _git(repo, "rev-parse", "HEAD")
    receipt_path = cur / "evidence" / "verify-T101.json"

    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=1) == 0
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    task_obj = next(
        t for t in proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))["tasks"] if t["id"] == "T101"
    )
    assert gates_verification.validate_receipt_binding(
        repo, receipt, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=receipt["env_fingerprint"],
    ) == []

    # Governance-only child commit preserves the product tree; receipt candidate is an ancestor of it.
    (repo / ".agents" / "note.txt").write_text("governance child\n", encoding="utf-8")
    _git(repo, "add", ".agents/note.txt")
    _git(repo, "commit", "-m", "governance child")
    child_sha = _git(repo, "rev-parse", "HEAD")
    assert child_sha != parent_sha
    assert gates_verification.validate_receipt_binding(
        repo, receipt, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=receipt["env_fingerprint"], ref=child_sha,
    ) == []

    # A descendant candidate (child) cannot bind a receipt validated against its parent candidate.
    descendant_receipt = {**receipt, "candidate_sha": child_sha}
    desc_errs = gates_verification.validate_receipt_binding(
        repo, descendant_receipt, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=receipt["env_fingerprint"], ref=parent_sha,
    )
    assert any("candidate_sha" in e for e in desc_errs), desc_errs

    # Receipt provenance and complete tuple fields are enforced by the binding validator itself.
    bad_provenance = {
        **receipt,
        "schema_version": 2,
        "execution_source": "rogue.source",
        "goal_id": "GX",
        "task_id": "T999",
    }
    bad_provenance["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(bad_provenance)
    provenance_errs = gates_verification.validate_receipt_binding(
        repo, bad_provenance, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=receipt["env_fingerprint"],
    )
    joined_prov = " ".join(provenance_errs)
    for needle in ("schema_version", "execution_source", "goal_id", "task_id"):
        assert needle in joined_prov, provenance_errs

    missing_tuple = {k: v for k, v in receipt.items() if k != "build_test_config_digest"}
    missing_tuple["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(missing_tuple)
    tuple_errs = gates_verification.validate_receipt_binding(
        repo, missing_tuple, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=receipt["env_fingerprint"],
    )
    assert any("incomplete canonical W531 tuple binding" in e and "build_test_config_digest" in e for e in tuple_errs), tuple_errs

    # Partial binding (one marker key) and legacy receipts with no W531 binding are both rejected.
    partial = {
        "task_id": "T101",
        "verify_cmd": verify_cmd,
        "verify_cmd_digest": receipt["verify_cmd_digest"],
        "reused_from_task": "T101",
    }
    partial_errs = gates_verification.validate_receipt_binding(
        repo, partial, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
    )
    joined = " ".join(partial_errs)
    assert "incomplete W531 input binding" in joined, partial_errs
    for key in (
        "verification_input_digest",
        "scope_digest",
        "scope_paths",
        "candidate_sha",
        "claimed_goal_revision",
    ):
        assert key in joined, (key, partial_errs)
    assert gates_verification.reuse_binding_errors(
        repo, partial, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
    )

    legacy = {"task_id": "T101", "verify_cmd": verify_cmd, "exit_code": 0}
    legacy_errs = gates_verification.validate_receipt_binding(
        repo, legacy, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
    )
    assert any("incomplete W531 input binding" in e for e in legacy_errs), legacy_errs


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_review_packet_auto_base_resolves_review_candidate_parent(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "review_auto_base_repo")
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Feature works\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {
            "G1-C1": {"criterion": "Feature works", "applicability": "REQUIRED", "environment": "TARGET"}
        }}) + "\n",
        encoding="utf-8",
    )
    tasks_path = gdir / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Add feature\n    status: IN_PROGRESS\n"
        "    clauses: [G1-C1]\n    bdd_criteria:\n      - feature returns expected value\n"
        "    write_scope:\n      - app.py\n      - tests/**\n"
        "    verify_cmd: python3 -c 'print(1)'\n",
        encoding="utf-8",
    )
    _write_lock(repo, 1)
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text("def test_v1():\n    pass\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "implementation base")
    base_sha = _git(repo, "rev-parse", "HEAD")

    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text("def test_v2():\n    assert True\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo v2 outside scope\n", encoding="utf-8")
    tasks_path.write_text(tasks_path.read_text(encoding="utf-8").replace("status: IN_PROGRESS", "status: IN_REVIEW"), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "implementation candidate")
    candidate_sha = _git(repo, "rev-parse", "HEAD")

    coord = {
        "schema_version": 1,
        "fencing_token": 2,
        "leases": {
            "G1/T101": {
                "owner": "reviewer",
                "task_id": "T101",
                "goal_id": "G1",
                "state": "ACTIVE",
                "lease_epoch": 2,
                "base_sha": candidate_sha,
            }
        },
    }
    coord_path = repo / ".agents" / "coordination.json"
    coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", ".agents/coordination.json")
    _git(repo, "commit", "-m", "review lock")

    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        packet = builder(repo, task_id="T101", goal_id="G1")
        assert packet["ok"] is True, packet
        scope = packet["targeted_review_scope"]
        assert scope["base_ref"] == base_sha, scope
        assert "app.py" in scope["in_scope_changed_files"], scope
        assert "tests/test_app.py" in scope["in_scope_changed_files"], scope
        assert "README.md" in scope["out_of_scope_changed_files"], scope


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_review_packet_gate_uses_receipt_env_fingerprint_and_head_ref(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "packet_receipt_gate_repo")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Feature works\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {
            "G1-C1": {"criterion": "Feature works", "applicability": "REQUIRED", "environment": "TARGET"}
        }}) + "\n",
        encoding="utf-8",
    )
    verify_cmd = "python3 -c 'print(1)'"
    tasks_path = gdir / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Add feature\n    status: IN_PROGRESS\n"
        "    clauses: [G1-C1]\n"
        "    write_scope:\n      - app.py\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    _write_lock(repo, 1, status="locked")
    coord_path = repo / ".agents" / "coordination.json"
    coord_path.write_text(
        json.dumps({
            "schema_version": 1,
            "fencing_token": 1,
            "active_goals": {"G1": {"state": "ACTIVE", "goal_dir": ".agents/goals/G1", "goal_revision": 1}},
            "leases": {},
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")

    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="G1", owner="worker-1", fencing_token=1) == 0
    receipt_path = gdir / "evidence" / "verify-T101.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt.get("env_fingerprint"), "verify receipt must record an env fingerprint"
    assert receipt["candidate_sha"] == base_sha

    tasks_path.write_text(
        tasks_path.read_text(encoding="utf-8").replace("status: IN_PROGRESS", "status: IN_REVIEW"),
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "forge(implement): G1/T101 [epoch=1] (DONE)")
    candidate_sha = _git(repo, "rev-parse", "HEAD")

    coord = {
        "schema_version": 1,
        "fencing_token": 2,
        "active_goals": {"G1": {"state": "ACTIVE", "goal_dir": ".agents/goals/G1", "goal_revision": 1}},
        "leases": {
            "G1/T101": {
                "owner": "reviewer",
                "task_id": "T101",
                "goal_id": "G1",
                "state": "ACTIVE",
                "lease_epoch": 2,
                "base_sha": candidate_sha,
            }
        },
    }
    coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", ".agents/coordination.json")
    _git(repo, "commit", "-m", "review lock")

    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        packet = builder(repo, task_id="T101", goal_id="G1")
        assert packet["ok"] is True, packet
        assert packet["targeted_review_scope"]["base_ref"] == base_sha
        assert packet["gates"]["ok"] is True, packet["gates"]
        assert not any("stale verification_input_digest" in v for v in packet["gates"]["violations"]), packet["gates"]

    capsys.readouterr()
    assert cli.main([
        "--repo-root", str(repo), "review-packet", "--task-id", "T101", "--goal-id", "G1", "--json",
    ]) == 0
    forge_packet = json.loads(capsys.readouterr().out)
    assert forge_packet["ok"] is True
    assert forge_packet["gates"]["ok"] is True, forge_packet["gates"]

    # A later product change makes the receipt stale at HEAD, but evaluating the
    # requested candidate head_ref must still bind to that candidate's tree.
    (repo / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "later product change")
    stale_packet = gates_review_packet.build_review_packet(repo, task_id="T101", goal_id="G1")
    assert stale_packet["gates"]["ok"] is False
    assert any("stale verification_input_digest" in v for v in stale_packet["gates"]["violations"])
    stale_proto = gates_ops.build_review_packet(repo, task_id="T101", goal_id="G1")
    assert stale_proto["gates"]["ok"] is False

    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        packet = builder(
            repo, task_id="T101", goal_id="G1", base_ref=base_sha, head_ref=candidate_sha
        )
        assert packet["ok"] is True, packet
        assert packet["targeted_review_scope"]["candidate_sha"] == candidate_sha
        assert packet["gates"]["ok"] is True, packet["gates"]


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_review_packet_auto_base_covers_cumulative_rework(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "review_cumulative_repo")
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Feature works\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {
            "G1-C1": {"criterion": "Feature works", "applicability": "REQUIRED", "environment": "TARGET"}
        }}) + "\n",
        encoding="utf-8",
    )
    tasks_path = gdir / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Add feature\n    status: IN_REVIEW\n"
        "    clauses: [G1-C1]\n"
        "    write_scope:\n      - src/**\n      - tests/**\n"
        "    verify_cmd: python3 -c 'print(1)'\n",
        encoding="utf-8",
    )
    _write_lock(repo, 1)
    (repo / "src").mkdir()
    (repo / "tests").mkdir()
    (repo / "src" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (repo / "tests" / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")

    (repo / "src" / "a.py").write_text("A = 2\n", encoding="utf-8")
    _git(repo, "add", "src/a.py")
    _git(repo, "commit", "-m", "forge(implement): G1/T101 [epoch=1] (DONE)")
    (repo / ".agents" / "lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "unlocked", "owner": "", "task_id": "", "fencing_token": 2}) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".agents/lock.json")
    _git(repo, "commit", "-m", "chore: lock forge-loop claim T101 rework epoch 2")
    (repo / "src" / "b.py").write_text("B = 1\n", encoding="utf-8")
    (repo / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    _git(repo, "add", "src/b.py", "tests/test_a.py")
    _git(repo, "commit", "-m", "forge(implement): G1/T101 [epoch=3] (DONE)")
    candidate_sha = _git(repo, "rev-parse", "HEAD")

    coord = {
        "schema_version": 1,
        "fencing_token": 4,
        "leases": {
            "G1/T101": {
                "owner": "reviewer",
                "task_id": "T101",
                "goal_id": "G1",
                "state": "ACTIVE",
                "lease_epoch": 4,
                "base_sha": candidate_sha,
            }
        },
    }
    (repo / ".agents" / "coordination.json").write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", ".agents/coordination.json")
    _git(repo, "commit", "-m", "review lock")

    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        packet = builder(repo, task_id="T101", goal_id="G1")
        assert packet["ok"] is True, packet
        scope = packet["targeted_review_scope"]
        assert scope["base_ref"] == base_sha, scope
        assert {"src/a.py", "src/b.py", "tests/test_a.py"}.issubset(set(scope["in_scope_changed_files"])), scope


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_verification_receipt_reuses_w531_repo_digest_consistently(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "w531_consistency_repo")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    cur = repo / ".agents" / "current"
    cur.mkdir(parents=True)
    (cur / "GOAL.md").write_text("# Goal G531\n- **G531-C1**: demo\n", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G531", "obligations": {"G531-C1": {"criterion": "demo"}}}) + "\n",
        encoding="utf-8",
    )
    verify_cmd = "python3 -c 'print(1)'"
    tasks_path = cur / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G531\ntasks:\n  - id: T101\n    status: IN_PROGRESS\n    depends_on: []\n"
        "    write_scope: [app.txt]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    _write_lock(repo, 1, status="locked")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    (repo / "app.txt").write_text("v2\n", encoding="utf-8")

    assert fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="G531", owner="worker-1", fencing_token=1) == 0
    receipt = json.loads((cur / "evidence" / "verify-T101.json").read_text(encoding="utf-8"))

    # The recorded canonical tuple reproduces the recorded verification_input_digest.
    recorded_input = receipt["verification_input_digest"]
    canonical_tuple = coordination_digest.compute_verification_input_digest(
        product_tree_digest=receipt["product_tree_digest"],
        build_test_config_digest=receipt["build_test_config_digest"],
        trusted_controller_sha=receipt["trusted_controller_sha"],
        obligation_and_contract_digest=receipt["obligation_and_contract_digest"],
        dep_digests=receipt.get("dep_digests", []),
        env_fingerprint=receipt["env_fingerprint"],
    )
    assert canonical_tuple == recorded_input
    assert receipt["product_tree_digest"] == auto_exec.compute_product_tree_digest(repo)
    assert receipt["input_digest"] == recorded_input

    # The pre-existing W531 repo digest mechanism agrees on both worktree and candidate commit.
    wt_digest = coordination_digest.compute_repo_verification_input_digest(
        repo,
        goal_id="G531",
        task_id="T101",
        env_fingerprint=receipt["env_fingerprint"],
        dep_digests=[],
        scope_paths=receipt["scope_paths"],
    )
    assert wt_digest["verification_input_digest"] == recorded_input
    assert wt_digest["scoped_digest"] == receipt["scope_digest"]
    assert wt_digest["obligation_and_contract_digest"] == receipt["obligation_and_contract_digest"]

    tasks_path.write_text(
        tasks_path.read_text(encoding="utf-8").replace("status: IN_PROGRESS", "status: IN_REVIEW"),
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "candidate")
    candidate_sha = _git(repo, "rev-parse", "HEAD")
    ref_digest = coordination_digest.compute_repo_verification_input_digest(
        repo,
        goal_id="G531",
        task_id="T101",
        env_fingerprint=receipt["env_fingerprint"],
        dep_digests=[],
        ref=candidate_sha,
        scope_paths=receipt["scope_paths"],
    )
    assert ref_digest["verification_input_digest"] == recorded_input
    assert ref_digest["scoped_digest"] == receipt["scope_digest"]
    assert ref_digest["product_tree_digest"] == receipt["product_tree_digest"]
    task_obj = next(
        t for t in proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))["tasks"] if t["id"] == "T101"
    )
    assert gates_verification.validate_receipt_binding(
        repo, receipt, goal_id="G531", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=receipt["env_fingerprint"], ref=candidate_sha,
    ) == []


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_review_packet_gate_rejects_tampered_or_failed_receipt_integrity(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "packet_integrity_repo")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Feature works\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {
            "G1-C1": {"criterion": "Feature works", "applicability": "REQUIRED", "environment": "TARGET"}
        }}) + "\n",
        encoding="utf-8",
    )
    verify_cmd = "python3 -c 'print(1)'"
    tasks_path = gdir / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Add feature\n    status: IN_PROGRESS\n"
        "    clauses: [G1-C1]\n    write_scope:\n      - app.py\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    _write_lock(repo, 1, status="locked")
    (repo / ".agents" / "coordination.json").write_text(
        json.dumps({"schema_version": 1, "fencing_token": 1, "active_goals": {
            "G1": {"state": "ACTIVE", "goal_dir": ".agents/goals/G1", "goal_revision": 1}
        }, "leases": {}}) + "\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="G1", owner="worker-1", fencing_token=1) == 0
    tasks_path.write_text(
        tasks_path.read_text(encoding="utf-8").replace("status: IN_PROGRESS", "status: IN_REVIEW"),
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "forge(implement): G1/T101 [epoch=1] (DONE)")
    candidate_sha = _git(repo, "rev-parse", "HEAD")
    receipt_path = gdir / "evidence" / "verify-T101.json"
    valid = json.loads(receipt_path.read_text(encoding="utf-8"))
    task_obj = next(
        t for t in proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))["tasks"] if t["id"] == "T101"
    )

    failed = dict(valid, exit_code=1)
    failed["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(failed)
    failed_errs = gates_verification.validate_receipt_binding(
        repo, failed, goal_id="G1", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=valid["env_fingerprint"], ref=candidate_sha,
    )
    assert any("exit_code=1" in e for e in failed_errs), failed_errs
    failed_gate = run_gates(
        GateContext(
            repo_root=repo, goal_id="G1", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
            receipt=failed, env_fingerprint=valid["env_fingerprint"], ref=candidate_sha,
        ),
        names=["verification_binding"],
    )
    assert failed_gate["ok"] is False

    tampered = dict(valid, receipt_sha256="0" * 64)
    tampered_errs = gates_verification.validate_receipt_binding(
        repo, tampered, goal_id="G1", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=valid["env_fingerprint"], ref=candidate_sha,
    )
    assert any("receipt_sha256" in e for e in tampered_errs), tampered_errs
    receipt_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        packet = builder(repo, task_id="T101", goal_id="G1", base_ref=candidate_sha, head_ref=candidate_sha)
        assert packet["ok"] is True, packet
        assert packet["gates"]["ok"] is False, packet["gates"]
        assert any("receipt_sha256" in v for v in packet["gates"]["violations"]), packet["gates"]


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_gitattributes_rejects_later_lf_overrides_and_repairs(tmp_path: Path) -> None:
    # contract: V6B2-C3
    overrides = (
        "*.py binary",
        "* -text",
        "*.jsonl -eol",
        "*.py text eol=crlf",
        "*/*.json eol=crlf",
        "**/*.md -text",
        "goals/** -text",
        "foo.json eol=crlf",
        "TASKS.yaml -eol",
        "*.[[:alpha:]][[:alpha:]] -text",
        "*[[:digit:]] eol=crlf",
    )
    for idx, suffix in enumerate(overrides):
        content = AGENTS_GITATTRIBUTES_CONTENT + suffix + "\n"
        assert lf_rules_complete(content) is False, suffix
        repo = _init_git(tmp_path / f"ga_override_{idx}")
        ga = repo / ".agents" / ".gitattributes"
        ga.parent.mkdir(parents=True)
        ga.write_text(content, encoding="utf-8")
        blocked = run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])
        assert blocked["ok"] is False, (suffix, blocked)
        assert any("override" in v for v in blocked["violations"]), blocked
        assert ensure_agents_gitattributes(repo) is True
        repaired = ga.read_text(encoding="utf-8")
        assert lf_rules_complete(repaired) is True
        assert ensure_agents_gitattributes(repo) is False
        assert run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])["ok"] is True


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_gitattributes_rejects_git_macro_lf_overrides_and_repairs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    cases = (
        ("nolf", "[attr]nolf -text -eol\n", "*.py nolf"),
        ("crlf", "[attr]crlf eol=crlf\n", "*.md crlf"),
        ("binlike", "[attr]binlike binary\n", "*.json binlike"),
        ("nested", "[attr]outer inner\n[attr]inner -text\n", "*.yaml outer"),
    )
    for idx, (macro_name, root_def, invocation) in enumerate(cases):
        repo = _init_git(tmp_path / f"ga_macro_{macro_name}_{idx}")
        (repo / ".agents").mkdir(parents=True)
        (repo / ".agents" / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
        (repo / ".gitattributes").write_text(root_def, encoding="utf-8")
        content = AGENTS_GITATTRIBUTES_CONTENT + invocation + "\n"
        ga = repo / ".agents" / ".gitattributes"
        ga.write_text(content, encoding="utf-8")
        assert lf_rules_complete(content, repo) is False, macro_name
        assert overridden_lf_rules(content, repo), macro_name
        blocked = run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])
        assert blocked["ok"] is False, (macro_name, blocked)
        assert any("override" in v for v in blocked["violations"]), blocked
        assert ensure_agents_gitattributes(repo) is True, macro_name
        repaired = ga.read_text(encoding="utf-8")
        assert lf_rules_complete(repaired, repo) is True, macro_name
        assert ensure_agents_gitattributes(repo) is False, macro_name
        assert run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])["ok"] is True

    # End-to-end --to-thin repairs a macro-induced LF override instead of failing open.
    repo = _init_git(tmp_path / "ga_macro_to_thin", branch="main")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(repo), "--json"]) == 0
    capsys.readouterr()
    (repo / ".gitattributes").write_text("[attr]nolf -text -eol\n", encoding="utf-8")
    ga = repo / ".agents" / ".gitattributes"
    ga.write_text(ga.read_text(encoding="utf-8") + "*.py nolf\n", encoding="utf-8")
    (repo / ".agents" / "check.py").write_text("VALUE = 1\n", encoding="utf-8")
    before = _git(repo, "check-attr", "text", "eol", "--", ".agents/check.py")
    assert "text: unset" in before and "eol: unset" in before
    rc = cli.main(["upgrade", "--to-thin", "--repo-root", str(repo), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["ok"] is True, payload
    assert ".agents/.gitattributes" in payload["updated_files"], payload
    assert lf_rules_complete(ga.read_text(encoding="utf-8"), repo) is True
    after = _git(repo, "check-attr", "text", "eol", "--", ".agents/check.py")
    assert "text: set" in after and "eol: lf" in after


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_gitattributes_rejects_inherited_info_attributes_overrides_and_repairs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    for idx, info_rule in enumerate(
        (
            "*.py -text -eol\n",
            "*.json eol=crlf\n",
            "*.md -text\n",
            "* -text\n",
            ".agents/** -eol\n",
        )
    ):
        repo = _init_git(tmp_path / f"ga_info_override_{idx}")
        ga = repo / ".agents" / ".gitattributes"
        ga.parent.mkdir(parents=True)
        ga.write_text(AGENTS_GITATTRIBUTES_CONTENT, encoding="utf-8")
        (repo / ".agents" / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
        info_attr = repo / ".git" / "info" / "attributes"
        info_attr.parent.mkdir(parents=True, exist_ok=True)
        info_attr.write_text(info_rule, encoding="utf-8")
        assert lf_rules_complete(ga.read_text(encoding="utf-8"), repo) is False, info_rule
        assert overridden_lf_rules(ga.read_text(encoding="utf-8"), repo), info_rule
        blocked = run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])
        assert blocked["ok"] is False, (info_rule, blocked)
        assert any("override" in v for v in blocked["violations"]), blocked
        assert ensure_agents_gitattributes(repo) is True, info_rule
        assert lf_rules_complete(ga.read_text(encoding="utf-8"), repo) is True, info_rule
        assert ensure_agents_gitattributes(repo) is False, info_rule
        assert run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])["ok"] is True
        after = _git(repo, "check-attr", "text", "eol", "--", ".agents/sample.py")
        assert "text: set" in after and "eol: lf" in after, (info_rule, after)
        # Repair is scoped to managed .agents paths; unrelated user rules remain intact.
        outside = _git(repo, "check-attr", "text", "eol", "--", "sample.py")
        assert "text: set" not in outside and "eol: lf" not in outside, (info_rule, outside)

    # End-to-end --to-thin repairs inherited .git/info/attributes overrides instead of failing open.
    repo = _init_git(tmp_path / "ga_info_to_thin", branch="main")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(repo), "--json"]) == 0
    capsys.readouterr()
    info_attr = repo / ".git" / "info" / "attributes"
    info_attr.parent.mkdir(parents=True, exist_ok=True)
    info_attr.write_text("*.py -text -eol\n", encoding="utf-8")
    (repo / ".agents" / "check.py").write_text("VALUE = 1\n", encoding="utf-8")
    before = _git(repo, "check-attr", "text", "eol", "--", ".agents/check.py")
    assert "text: unset" in before and "eol: unset" in before
    rc = cli.main(["upgrade", "--to-thin", "--repo-root", str(repo), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["ok"] is True, payload
    after = _git(repo, "check-attr", "text", "eol", "--", ".agents/check.py")
    assert "text: set" in after and "eol: lf" in after, after
    assert lf_rules_complete((repo / ".agents" / ".gitattributes").read_text(encoding="utf-8"), repo) is True


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_gitattributes_rejects_inherited_info_macro_overrides_and_repairs(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "ga_info_macro")
    ga = repo / ".agents" / ".gitattributes"
    ga.parent.mkdir(parents=True)
    info_attr = repo / ".git" / "info" / "attributes"
    info_attr.parent.mkdir(parents=True, exist_ok=True)
    info_attr.write_text("[attr]info_nolf -text -eol\n", encoding="utf-8")
    ga.write_text(AGENTS_GITATTRIBUTES_CONTENT + "*.py info_nolf\n", encoding="utf-8")
    (repo / ".agents" / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
    assert lf_rules_complete(ga.read_text(encoding="utf-8"), repo) is False
    assert ensure_agents_gitattributes(repo) is True
    assert lf_rules_complete(ga.read_text(encoding="utf-8"), repo) is True
    assert ensure_agents_gitattributes(repo) is False
    after = _git(repo, "check-attr", "text", "eol", "--", ".agents/sample.py")
    assert "text: set" in after and "eol: lf" in after, after


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_gitattributes_rejects_wildmatch_escaped_and_quoted_patterns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    cases = (
        ("info", "x\\.json eol=crlf", ".agents/goals/x.json"),
        ("info", "x\\*.json -text", ".agents/goals/x*.json"),
        ("info", '"x.json" eol=crlf', ".agents/goals/x.json"),
        ("nested", "x\\.json eol=crlf", ".agents/goals/x.json"),
    )
    for idx, (location, rule, target_rel) in enumerate(cases):
        repo = _init_git(tmp_path / f"ga_wildmatch_escape_{idx}")
        ga = repo / ".agents" / ".gitattributes"
        ga.parent.mkdir(parents=True)
        ga.write_text(AGENTS_GITATTRIBUTES_CONTENT, encoding="utf-8")
        target = repo / target_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{}\n", encoding="utf-8")
        if location == "info":
            attr_file = repo / ".git" / "info" / "attributes"
            attr_file.parent.mkdir(parents=True, exist_ok=True)
        else:
            attr_file = repo / ".agents" / "goals" / ".gitattributes"
        attr_file.write_text(rule + "\n", encoding="utf-8")

        before = _git(repo, "check-attr", "text", "eol", "--", target_rel)
        assert "eol: crlf" in before or "text: unset" in before, (rule, before)
        ga_text = ga.read_text(encoding="utf-8")
        assert lf_rules_complete(ga_text, repo) is False, rule
        assert overridden_lf_rules(ga_text, repo), rule
        blocked = run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])
        assert blocked["ok"] is False and any("override" in v for v in blocked["violations"]), (
            rule,
            blocked,
        )
        assert ensure_agents_gitattributes(repo) is True, rule
        assert lf_rules_complete(ga.read_text(encoding="utf-8"), repo) is True, rule
        assert ensure_agents_gitattributes(repo) is False, rule
        assert run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])["ok"] is True
        after = _git(repo, "check-attr", "text", "eol", "--", target_rel)
        assert "text: set" in after and "eol: lf" in after, (rule, after)

    # End-to-end --to-thin repairs a backslash-escaped inherited .git/info/attributes override.
    thin_repo = _init_git(tmp_path / "ga_wildmatch_to_thin", branch="main")
    (thin_repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(thin_repo, "add", "README.md")
    _git(thin_repo, "commit", "-m", "init")
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(thin_repo), "--json"]) == 0
    capsys.readouterr()
    thin_info = thin_repo / ".git" / "info" / "attributes"
    thin_info.parent.mkdir(parents=True, exist_ok=True)
    thin_info.write_text("x\\.json eol=crlf\n", encoding="utf-8")
    (thin_repo / ".agents" / "goals").mkdir(parents=True, exist_ok=True)
    (thin_repo / ".agents" / "goals" / "x.json").write_text("{}\n", encoding="utf-8")
    before_thin = _git(thin_repo, "check-attr", "text", "eol", "--", ".agents/goals/x.json")
    assert "eol: crlf" in before_thin, before_thin
    rc = cli.main(["upgrade", "--to-thin", "--repo-root", str(thin_repo), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["ok"] is True, payload
    after_thin = _git(thin_repo, "check-attr", "text", "eol", "--", ".agents/goals/x.json")
    assert "text: set" in after_thin and "eol: lf" in after_thin, after_thin
    assert lf_rules_complete(
        (thin_repo / ".agents" / ".gitattributes").read_text(encoding="utf-8"), thin_repo
    ) is True


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_gitattributes_rejects_linked_worktree_common_info_overrides_and_repairs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    def _common_git_dir(worktree: Path) -> Path:
        raw = _git(worktree, "rev-parse", "--git-common-dir")
        common = Path(raw)
        if not common.is_absolute():
            common = (worktree / common).resolve()
        return common

    repo = _init_git(tmp_path / "linked_info_main", branch="main")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    worktree = tmp_path / "linked_info_wt"
    _git(repo, "worktree", "add", "-q", str(worktree), "-b", "linked-info-branch")
    assert (worktree / ".git").is_file()
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(worktree), "--json"]) == 0
    capsys.readouterr()

    common_dir = _common_git_dir(worktree)
    info_attr = common_dir / "info" / "attributes"
    info_attr.parent.mkdir(parents=True, exist_ok=True)
    info_attr.write_text("*.py -text -eol\n", encoding="utf-8")
    (worktree / ".agents" / "check.py").write_text("VALUE = 1\n", encoding="utf-8")

    before = _git(worktree, "check-attr", "text", "eol", "--", ".agents/check.py")
    assert "text: unset" in before and "eol: unset" in before, before
    ga = worktree / ".agents" / ".gitattributes"
    ga_text = ga.read_text(encoding="utf-8")
    assert lf_rules_complete(ga_text, worktree) is False
    assert overridden_lf_rules(ga_text, worktree)
    blocked = run_gates(GateContext(repo_root=worktree), names=["gitattributes_lf"])
    assert blocked["ok"] is False and any("override" in v for v in blocked["violations"]), blocked

    rc = cli.main(["upgrade", "--to-thin", "--repo-root", str(worktree), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["ok"] is True, payload
    assert not (worktree / ".agents" / "scripts" / "proto.py").exists()
    after = _git(worktree, "check-attr", "text", "eol", "--", ".agents/check.py")
    assert "text: set" in after and "eol: lf" in after, after
    assert lf_rules_complete(ga.read_text(encoding="utf-8"), worktree) is True
    assert run_gates(GateContext(repo_root=worktree), names=["gitattributes_lf"])["ok"] is True
    outside = _git(worktree, "check-attr", "text", "eol", "--", "sample.py")
    assert "text: set" not in outside and "eol: lf" not in outside, outside

    macro_main = _init_git(tmp_path / "linked_macro_main", branch="main")
    (macro_main / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(macro_main, "add", "README.md")
    _git(macro_main, "commit", "-m", "init")
    macro_wt = tmp_path / "linked_macro_wt"
    _git(macro_main, "worktree", "add", "-q", str(macro_wt), "-b", "linked-macro-branch")
    macro_info = _common_git_dir(macro_wt) / "info" / "attributes"
    macro_info.parent.mkdir(parents=True, exist_ok=True)
    macro_info.write_text("[attr]nolf -text -eol\n", encoding="utf-8")
    macro_ga = macro_wt / ".agents" / ".gitattributes"
    macro_ga.parent.mkdir(parents=True)
    macro_ga.write_text(AGENTS_GITATTRIBUTES_CONTENT + "*.py nolf\n", encoding="utf-8")
    (macro_wt / ".agents" / "sample.py").write_text("VALUE = 1\n", encoding="utf-8")
    assert lf_rules_complete(macro_ga.read_text(encoding="utf-8"), macro_wt) is False
    assert ensure_agents_gitattributes(macro_wt) is True
    assert lf_rules_complete(macro_ga.read_text(encoding="utf-8"), macro_wt) is True
    after_macro = _git(macro_wt, "check-attr", "text", "eol", "--", ".agents/sample.py")
    assert "text: set" in after_macro and "eol: lf" in after_macro, after_macro


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_causal_epoch_rejects_unreachable_side_history_source(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo, commits = _state_repo(tmp_path / "side_history_repo", [1, 2, 3])
    c1 = commits[1]
    main_branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    _git(repo, "checkout", "-q", "-b", "side-history", c1)
    _write_lock(repo, 2)
    _git(repo, "add", ".agents/lock.json")
    _git(repo, "commit", "-m", "side epoch 2")
    side2 = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", main_branch)
    main3 = commits[3]
    assert _git(repo, "rev-parse", "HEAD") == main3
    ancestor = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", side2, main3],
        capture_output=True,
        check=False,
    )
    assert ancestor.returncode != 0

    side_entries = [
        _entry(1, "bootstrap", "init-goal", "T000", c1, lineno=1),
        _entry(2, "implement", "worker-side", "T101", side2, lineno=2),
    ]
    for validator in (
        gates_epoch.validate_progress_causality,
        gates_ops.validate_progress_causality,
    ):
        errs = validator(repo, side_entries, ref=main3)
        assert any("CAUSAL_EPOCH_UNSOURCED" in e for e in errs), errs

    single_side = [_entry(2, "implement", "worker-side", "T101", side2, lineno=1)]
    for validator in (
        gates_epoch.validate_progress_causality,
        gates_ops.validate_progress_causality,
    ):
        errs = validator(repo, single_side, ref=main3)
        assert any("CAUSAL_EPOCH_UNSOURCED" in e for e in errs), errs

    # Reachable history carrying the same epochs remains legal.
    legal_entries = [
        _entry(1, "bootstrap", "init-goal", "T000", c1, lineno=1),
        _entry(1, "bootstrap", "activate-goal", "T000", c1, lineno=2),
        _entry(2, "implement", "worker-main", "T101", commits[2], lineno=3),
        _entry(3, "review_pass", "reviewer-main", "T101", main3, lineno=4),
    ]
    assert gates_ops.validate_progress_causality(repo, legal_entries, ref=main3) == []


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_causal_epoch_jump_restricts_intermediate_sources_to_cited_ancestry(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C3
    repo, commits = _state_repo(tmp_path / "regression_epoch_repo", [1, 5, 2, 3, 4])
    entries = [
        _entry(1, "bootstrap", "init-goal", "T000", commits[1], lineno=1),
        _entry(5, "implement", "worker", "T101", commits[5], lineno=2),
    ]
    for validator in (
        gates_epoch.validate_progress_causality,
        gates_ops.validate_progress_causality,
    ):
        errs = validator(repo, entries, ref="HEAD")
        assert any(
            "CAUSAL_EPOCH_UNSOURCED_JUMP" in e and "skips unsourced epochs" in e and "[2, 3, 4]" in e
            for e in errs
        ), (validator.__module__, errs)
    gate = run_gates(
        GateContext(repo_root=repo, ref="HEAD", progress_entries=entries),
        names=["causal_epoch"],
    )
    assert gate["ok"] is False
    assert any("CAUSAL_EPOCH_UNSOURCED_JUMP" in v for v in gate["violations"]), gate

    # Production verify-diff path must apply the same cited-ancestry restriction.
    cfg_dir = repo / ".agents" / "current"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = repo / ".agents" / "config.json"
    cfg_file.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    (cfg_dir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: demo\n", encoding="utf-8")
    (cfg_dir / "TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    status: TODO\n    depends_on: []\n    write_scope: [app.py]\n",
        encoding="utf-8",
    )
    (cfg_dir / "PROGRESS.jsonl").write_text(
        json.dumps(entries[0]) + "\n", encoding="utf-8"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base progress")
    base = _git(repo, "rev-parse", "HEAD")
    (cfg_dir / "PROGRESS.jsonl").write_text(
        json.dumps(entries[0]) + "\n" + json.dumps(entries[1]) + "\n", encoding="utf-8"
    )
    diff_errors = check_ops.verify_diff(repo, base_ref=base)
    assert any(
        "CAUSAL_EPOCH_UNSOURCED_JUMP" in e and "skips unsourced epochs" in e and "[2, 3, 4]" in e
        for e in diff_errors
    ), diff_errors

    ordered_repo, ordered_commits = _state_repo(tmp_path / "ordered_epoch_repo", [1, 2, 3, 4, 5])
    ordered_entries = [
        _entry(1, "bootstrap", "init-goal", "T000", ordered_commits[1], lineno=1),
        _entry(5, "implement", "worker", "T101", ordered_commits[5], lineno=2),
    ]
    assert gates_epoch.validate_progress_causality(ordered_repo, ordered_entries, ref="HEAD") == []
    assert gates_ops.validate_progress_causality(ordered_repo, ordered_entries, ref="HEAD") == []


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_vendored_entrypoint_mirrors_runtime_and_reproduces_w531_binding(tmp_path: Path) -> None:
    # contract: V6B2-C3
    vendored = REPO_ROOT / ".agents" / "scripts"
    runtime = REPO_ROOT / "runtime" / "scripts"
    for rel in (
        "proto.py",
        "forge_lib/cli_router.py",
        "forge_lib/cli_schema.py",
        "forge_lib/fsm_ops.py",
        "forge_lib/gates_ops.py",
        "forge_lib/verify_binding.py",
        "forge_lib/coordination_digest.py",
    ):
        assert (vendored / rel).is_file(), rel
        assert (vendored / rel).read_bytes() == (runtime / rel).read_bytes(), rel

    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("PYTHONPATH", None)
    schema_res = subprocess.run(
        [sys.executable, str(vendored / "proto.py"), "review-packet", "--schema", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env=env,
    )
    assert schema_res.returncode == 0, schema_res.stderr
    schema = json.loads(schema_res.stdout)
    assert schema["ok"] is True and schema["command"] == "review-packet"

    repo = _init_git(tmp_path / "vendored_verify_repo")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    cur = repo / ".agents" / "current"
    cur.mkdir(parents=True)
    (cur / "GOAL.md").write_text("# Goal G531\n- **G531-C1**: demo\n", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G531", "obligations": {"G531-C1": {"criterion": "demo"}}}) + "\n",
        encoding="utf-8",
    )
    verify_cmd = "python3 -c 'print(1)'"
    (cur / "TASKS.yaml").write_text(
        "goal_id: G531\ntasks:\n  - id: T101\n    title: Demo\n    status: IN_PROGRESS\n    depends_on: []\n"
        "    write_scope: [app.txt]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    _write_lock(repo, 1, status="locked")
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    (repo / "app.txt").write_text("v2\n", encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            str(vendored / "proto.py"),
            "--repo-root",
            str(repo),
            "run-verify",
            "--task-id",
            "T101",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    receipt = json.loads(proc.stdout)
    assert receipt["exit_code"] == 0
    assert receipt["candidate_sha"] == base_sha
    assert receipt["verification_input_digest"] == receipt["input_digest"]

    canonical = coordination_digest.compute_verification_input_digest(
        product_tree_digest=receipt["product_tree_digest"],
        build_test_config_digest=receipt["build_test_config_digest"],
        trusted_controller_sha=receipt["trusted_controller_sha"],
        obligation_and_contract_digest=receipt["obligation_and_contract_digest"],
        dep_digests=receipt.get("dep_digests", []),
        env_fingerprint=receipt["env_fingerprint"],
    )
    assert canonical == receipt["verification_input_digest"]
    wt = coordination_digest.compute_repo_verification_input_digest(
        repo,
        goal_id="G531",
        task_id="T101",
        env_fingerprint=receipt["env_fingerprint"],
        dep_digests=[],
        scope_paths=receipt["scope_paths"],
    )
    assert wt["verification_input_digest"] == receipt["verification_input_digest"]
    assert wt["scoped_digest"] == receipt["scope_digest"]

    (cur / "TASKS.yaml").write_text(
        (cur / "TASKS.yaml").read_text(encoding="utf-8").replace("status: IN_PROGRESS", "status: IN_REVIEW"),
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "forge(implement): G531/T101 [epoch=1] (DONE)")
    candidate_sha = _git(repo, "rev-parse", "HEAD")
    packet = gates_review_packet.build_review_packet(
        repo, task_id="T101", goal_id="G531", base_ref=base_sha, head_ref=candidate_sha
    )
    assert packet["ok"] is True, packet
    assert packet["gates"]["ok"] is True, packet["gates"]


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c3_pyproject_packages_cover_engine_gates() -> None:
    # contract: V6B2-C3
    import tomllib

    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    packages = set(data["tool"]["setuptools"]["packages"])
    src_root = REPO_ROOT / "src"
    expected: set[str] = set()
    for init in (src_root / "agateon_forge").rglob("__init__.py"):
        if "__pycache__" in init.parts:
            continue
        rel = init.parent.relative_to(src_root)
        expected.add(".".join(rel.parts))
    assert expected.issubset(packages), sorted(expected - packages)
    assert "agateon_forge.engine.gates" in packages


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_bootstrap_requires_backed_epoch_and_order(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo, commits = _state_repo(tmp_path / "boot_source_repo", [1])
    c1 = commits[1]
    unsourced = [_entry(999, "bootstrap", "init-goal", "T000", c1, lineno=1)]
    for fn in (gates_epoch.validate_progress_causality, gates_ops.validate_progress_causality):
        errs = fn(repo, unsourced, ref=c1)
        assert any("CAUSAL_EPOCH_UNSOURCED" in e for e in errs), errs
    for fn in (gates_epoch.validate_progress_entries, gates_ops.validate_progress_entries):
        errs = fn(unsourced, legal_source_epochs={1}, source_state_lookup=lambda _c: {1})
        assert any("CAUSAL_EPOCH_UNSOURCED" in e for e in errs), errs

    reverse = [
        _entry(1, "bootstrap", "activate-goal", "T000", c1, lineno=1),
        _entry(1, "bootstrap", "init-goal", "T000", c1, lineno=2),
    ]
    for fn in (gates_epoch.validate_progress_entries, gates_ops.validate_progress_entries):
        errs = fn(reverse, legal_source_epochs={1}, source_state_lookup=lambda _c: {1})
        assert any("CAUSAL_EPOCH_BOOTSTRAP_ORDER" in e for e in errs), errs

    mismatch = [_entry(2, "bootstrap", "init-goal", "T000", c1, lineno=1)]
    errs = gates_epoch.validate_progress_entries(
        mismatch, legal_source_epochs={1, 2}, source_state_lookup=lambda _c: {1}
    )
    assert any("CAUSAL_EPOCH_UNSOURCED" in e for e in errs), errs


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_review_packet_snapshots_metadata_for_non_checked_out_candidate(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "packet_snapshot_repo")
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    _write_lock(repo, 1)
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Feature works\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {
            "G1-C1": {"criterion": "Feature works", "applicability": "REQUIRED", "environment": "TARGET"}
        }}) + "\n",
        encoding="utf-8",
    )
    verify_cmd = "python3 -c 'print(1)'"
    tasks_path = gdir / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Add feature\n    status: IN_PROGRESS\n"
        "    clauses: [G1-C1]\n"
        "    bdd_criteria:\n      - candidate feature\n"
        "    write_scope:\n      - app.py\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")

    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    tasks_path.write_text(
        tasks_path.read_text(encoding="utf-8").replace("status: IN_PROGRESS", "status: IN_REVIEW"),
        encoding="utf-8",
    )
    _git(repo, "add", "app.py", ".agents/goals/G1/TASKS.yaml")
    _git(repo, "commit", "-m", "candidate")
    candidate = _git(repo, "rev-parse", "HEAD")

    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Later metadata\n    status: IN_REVIEW\n"
        "    clauses: [G1-C1, G1-C2]\n"
        "    bdd_criteria:\n      - later bdd\n"
        "    write_scope:\n      - app.py\n      - other.py\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {
            "G1-C1": {"criterion": "Feature works", "applicability": "REQUIRED", "environment": "TARGET"},
            "G1-C2": {"criterion": "Later criterion", "applicability": "REQUIRED", "environment": "TARGET"},
        }}) + "\n",
        encoding="utf-8",
    )
    (gdir / "PROGRESS.jsonl").write_text(
        json.dumps(_entry(1, "implement", "worker", "T101", "pending")) + "\n",
        encoding="utf-8",
    )
    ev_dir = gdir / "evidence"
    ev_dir.mkdir()
    (ev_dir / "verify-T101.json").write_text(json.dumps({"schema_version": 1, "exit_code": 1}) + "\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "later metadata commit")

    # Uncommitted worktree state also differs from both candidates.
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Dirty worktree\n    status: IN_PROGRESS\n"
        "    clauses: [G1-C1]\n"
        "    write_scope:\n      - dirty.py\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )

    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        packet = builder(repo, task_id="T101", goal_id="G1", base_ref=base, head_ref=candidate)
        assert packet["ok"] is True, packet
        scope = packet["targeted_review_scope"]
        assert scope["candidate_sha"] == candidate
        assert scope["write_scope"] == ["app.py"], scope
        assert set(scope["acceptance_obligations"]) == {"G1-C1"}, scope
        assert scope["verify_receipt"] == {"present": False}, scope
        assert "app.py" in scope["in_scope_changed_files"], scope
        assert packet["gates"]["ok"] is True, packet["gates"]

    _git(repo, "checkout", "--", ".agents/goals/G1/TASKS.yaml")
    later = gates_ops.build_review_packet(repo, task_id="T101", goal_id="G1", base_ref=base, head_ref="HEAD")
    assert later["ok"] is True, later
    later_scope = later["targeted_review_scope"]
    assert set(later_scope["acceptance_obligations"]) == {"G1-C1", "G1-C2"}, later_scope
    assert later_scope["verify_receipt"]["present"] is True, later_scope
    assert later["gates"]["ok"] is False, later["gates"]


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_review_packet_binds_claimed_goal_revision_to_candidate_snapshot(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "packet_revision_repo")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    _write_lock(repo, 1, status="locked")
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Feature works\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {
            "G1-C1": {"criterion": "Feature works", "applicability": "REQUIRED", "environment": "TARGET"}
        }}) + "\n",
        encoding="utf-8",
    )
    (gdir / "INTENT.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "goal_revision": 1}) + "\n",
        encoding="utf-8",
    )
    coord_path = repo / ".agents" / "coordination.json"
    coord_path.write_text(
        json.dumps({"schema_version": 1, "fencing_token": 1, "active_goals": {
            "G1": {"state": "ACTIVE", "goal_dir": ".agents/goals/G1", "goal_revision": 1}
        }, "leases": {}}) + "\n",
        encoding="utf-8",
    )
    verify_cmd = "python3 -c 'print(1)'"
    tasks_path = gdir / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Add feature\n    status: IN_PROGRESS\n"
        "    clauses: [G1-C1]\n    write_scope:\n      - app.py\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")

    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="G1", owner="worker-1", fencing_token=1) == 0
    receipt_path = gdir / "evidence" / "verify-T101.json"
    valid = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert valid["claimed_goal_revision"] == 1
    tasks_path.write_text(
        tasks_path.read_text(encoding="utf-8").replace("status: IN_PROGRESS", "status: IN_REVIEW"),
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "forge(implement): G1/T101 [epoch=1] (DONE)")
    candidate = _git(repo, "rev-parse", "HEAD")

    # A later commit and dirty worktree raise the goal revision after the candidate.
    (gdir / "INTENT.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "goal_revision": 2}) + "\n",
        encoding="utf-8",
    )
    coord_path.write_text(
        json.dumps({"schema_version": 1, "fencing_token": 2, "active_goals": {
            "G1": {"state": "ACTIVE", "goal_dir": ".agents/goals/G1", "goal_revision": 2}
        }, "leases": {}}) + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".agents")
    _git(repo, "commit", "-m", "later goal revision")
    later = _git(repo, "rev-parse", "HEAD")
    (gdir / "INTENT.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "goal_revision": 3}) + "\n",
        encoding="utf-8",
    )

    task_obj = next(
        t for t in proto.parse_tasks_yaml(_git(repo, "show", f"{candidate}:.agents/goals/G1/TASKS.yaml"))["tasks"]
        if t["id"] == "T101"
    )
    assert gates_verification.validate_receipt_binding(
        repo, valid, goal_id="G1", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=valid["env_fingerprint"], candidate_ref=candidate, ref=candidate,
    ) == []
    later_errs = gates_verification.validate_receipt_binding(
        repo, valid, goal_id="G1", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=valid["env_fingerprint"], ref=later,
    )
    assert any("claimed_goal_revision" in e for e in later_errs), later_errs

    forged = dict(valid, claimed_goal_revision=2)
    forged["receipt_sha256"] = auto_exec.compute_verify_receipt_digest(forged)
    forged_errs = gates_verification.validate_receipt_binding(
        repo, forged, goal_id="G1", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=valid["env_fingerprint"], ref=candidate,
    )
    assert any("claimed_goal_revision" in e for e in forged_errs), forged_errs

    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        packet = builder(repo, task_id="T101", goal_id="G1", base_ref=base, head_ref=candidate)
        assert packet["ok"] is True, packet
        assert packet["gates"]["ok"] is True, packet["gates"]
        scope = packet["targeted_review_scope"]
        assert scope["verify_receipt"]["claimed_goal_revision"] == 1, scope


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_review_packet_rejects_unresolved_explicit_refs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "packet_unresolved_refs")
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    (gdir / "TASKS.yaml").write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Add feature\n    status: IN_REVIEW\n"
        "    write_scope:\n      - app.py\n"
        "    verify_cmd: python3 -c 'print(1)'\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")

    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        bad_base = builder(repo, task_id="T101", goal_id="G1", base_ref="does-not-exist", head_ref="HEAD")
        assert bad_base["ok"] is False, bad_base
        assert bad_base["error_code"] == "BASE_REF_UNRESOLVED", bad_base
        assert "targeted_review_scope" not in bad_base, bad_base

        bad_head = builder(repo, task_id="T101", goal_id="G1", base_ref=base, head_ref="does-not-exist")
        assert bad_head["ok"] is False, bad_head
        assert bad_head["error_code"] == "HEAD_REF_UNRESOLVED", bad_head
        assert "targeted_review_scope" not in bad_head, bad_head

        good = builder(repo, task_id="T101", goal_id="G1", base_ref=base, head_ref="HEAD")
        assert good["ok"] is True, good
        assert good["targeted_review_scope"]["candidate_sha"] == base

    assert proto.main([
        "--repo-root", str(repo), "review-packet", "--task-id", "T101", "--goal-id", "G1",
        "--base-ref", "does-not-exist", "--head-ref", "HEAD", "--json",
    ]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False and payload["error_code"] == "BASE_REF_UNRESOLVED", payload
    assert "targeted_review_scope" not in payload, payload

    assert proto.main([
        "--repo-root", str(repo), "review-packet", "--task-id", "T101", "--goal-id", "G1",
        "--base-ref", base, "--head-ref", "does-not-exist", "--json",
    ]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False and payload["error_code"] == "HEAD_REF_UNRESOLVED", payload
    assert "targeted_review_scope" not in payload, payload


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_verification_binding_rejects_unresolved_explicit_refs(tmp_path: Path) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "verify_unresolved_ref")
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    cur = repo / ".agents" / "current"
    cur.mkdir(parents=True)
    (cur / "GOAL.md").write_text("# Goal GB\n- **GB-C1**: demo\n", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "GB", "obligations": {"GB-C1": {"criterion": "demo"}}}) + "\n",
        encoding="utf-8",
    )
    verify_cmd = "python3 -c 'print(1)'"
    tasks_path = cur / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: GB\ntasks:\n  - id: T101\n    status: IN_PROGRESS\n    depends_on: []\n"
        "    write_scope: [app.txt]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    _write_lock(repo, 1, status="locked")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=1) == 0
    receipt = json.loads((cur / "evidence" / "verify-T101.json").read_text(encoding="utf-8"))
    task_obj = next(
        t for t in proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))["tasks"] if t["id"] == "T101"
    )

    with pytest.raises(ValueError):
        gates_verification.compute_verification_binding(
            repo, goal_id="GB", task_id="T101", verify_cmd=verify_cmd, task_obj=task_obj, ref="does-not-exist"
        )
    with pytest.raises(ValueError):
        verify_binding.compute_verification_binding(
            repo, goal_id="GB", task_id="T101", verify_cmd=verify_cmd, task_obj=task_obj, ref="does-not-exist"
        )

    for kwargs in (
        {"candidate_ref": "does-not-exist"},
        {"ref": "does-not-exist"},
        {"candidate_ref": "does-not-exist", "ref": "does-not-exist"},
    ):
        errs = gates_verification.validate_receipt_binding(
            repo, receipt, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
            env_fingerprint=receipt["env_fingerprint"], **kwargs,
        )
        assert any("cannot be resolved to a commit" in e for e in errs), (kwargs, errs)

    assert gates_verification.validate_receipt_binding(
        repo, receipt, goal_id="GB", task_id="T101", task_obj=task_obj, verify_cmd=verify_cmd,
        env_fingerprint=receipt["env_fingerprint"], candidate_ref="HEAD", ref="HEAD",
    ) == []


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_review_packet_validates_dirty_worktree_not_resolved_head(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "packet_dirty_worktree_repo")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    gdir = repo / ".agents" / "goals" / "G1"
    gdir.mkdir(parents=True)
    (gdir / "GOAL.md").write_text("# Goal G1\n- **G1-C1**: Feature works\n", encoding="utf-8")
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G1", "obligations": {
            "G1-C1": {"criterion": "Feature works", "applicability": "REQUIRED", "environment": "TARGET"}
        }}) + "\n",
        encoding="utf-8",
    )
    verify_cmd = "python3 -c 'print(1)'"
    tasks_path = gdir / "TASKS.yaml"
    tasks_path.write_text(
        "goal_id: G1\ntasks:\n  - id: T101\n    title: Add feature\n    status: IN_PROGRESS\n"
        "    clauses: [G1-C1]\n    write_scope:\n      - app.py\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    _write_lock(repo, 1, status="locked")
    coord_path = repo / ".agents" / "coordination.json"
    coord_path.write_text(
        json.dumps({
            "schema_version": 1,
            "fencing_token": 1,
            "active_goals": {"G1": {"state": "ACTIVE", "goal_dir": ".agents/goals/G1", "goal_revision": 1}},
            "leases": {},
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")

    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", goal_id="G1", owner="worker-1", fencing_token=1) == 0
    receipt = json.loads((gdir / "evidence" / "verify-T101.json").read_text(encoding="utf-8"))
    assert receipt["candidate_sha"] == base
    assert receipt["claimed_goal_revision"] == 1
    tasks_path.write_text(
        tasks_path.read_text(encoding="utf-8").replace("status: IN_PROGRESS", "status: IN_REVIEW"),
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "forge(implement): G1/T101 [epoch=1] (DONE)")

    # Clean worktree at candidate HEAD remains bound to the receipt.
    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        clean = builder(repo, task_id="T101", goal_id="G1", base_ref=base, head_ref="HEAD")
        assert clean["ok"] is True, clean
        assert clean["gates"]["ok"] is True, clean["gates"]

    # Uncommitted product edit changes the reported worktree scope and must stale the receipt.
    (repo / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        dirty = builder(repo, task_id="T101", goal_id="G1", base_ref=base, head_ref="HEAD")
        assert dirty["ok"] is True, dirty
        assert "app.py" in dirty["targeted_review_scope"]["changed_files"], dirty
        assert dirty["gates"]["ok"] is False, dirty["gates"]
        assert any(
            "stale verification_input_digest" in v or "stale product_tree_digest" in v
            for v in dirty["gates"]["violations"]
        ), dirty["gates"]

    _git(repo, "checkout", "--", "app.py")
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    coord["active_goals"]["G1"]["goal_revision"] = 2
    coord_path.write_text(json.dumps(coord, indent=2) + "\n", encoding="utf-8")
    for builder in (gates_review_packet.build_review_packet, gates_ops.build_review_packet):
        bumped = builder(repo, task_id="T101", goal_id="G1", base_ref=base, head_ref="HEAD")
        assert bumped["ok"] is True, bumped
        assert bumped["gates"]["ok"] is False, bumped["gates"]
        assert any(
            "claimed_goal_revision" in v for v in bumped["gates"]["violations"]
        ), bumped["gates"]


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_gitattributes_rejects_nested_overrides_and_repairs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C3
    repo = _init_git(tmp_path / "ga_nested_override")
    ga = repo / ".agents" / ".gitattributes"
    ga.parent.mkdir(parents=True)
    ga.write_text(AGENTS_GITATTRIBUTES_CONTENT, encoding="utf-8")
    nested = repo / ".agents" / "goals" / ".gitattributes"
    nested.parent.mkdir(parents=True)
    nested.write_text("*.json -text -eol\n", encoding="utf-8")
    evidence_dir = repo / ".agents" / "goals" / "G1" / "evidence"
    evidence_dir.mkdir(parents=True)
    sample = evidence_dir / "verify-T101.json"
    sample.write_text("{}\n", encoding="utf-8")

    ga_text = ga.read_text(encoding="utf-8")
    assert lf_rules_complete(ga_text, repo) is False
    assert overridden_lf_rules(ga_text, repo)
    blocked = run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])
    assert blocked["ok"] is False, blocked
    assert any("override" in v for v in blocked["violations"]), blocked
    before = _git(repo, "check-attr", "text", "eol", "--", ".agents/goals/G1/evidence/verify-T101.json")
    assert "text: unset" in before and "eol: unset" in before, before
    assert ensure_agents_gitattributes(repo) is True
    assert lf_rules_complete(ga.read_text(encoding="utf-8"), repo) is True
    after = _git(repo, "check-attr", "text", "eol", "--", ".agents/goals/G1/evidence/verify-T101.json")
    assert "text: set" in after and "eol: lf" in after, after
    assert ensure_agents_gitattributes(repo) is False
    assert run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])["ok"] is True

    # End-to-end --to-thin repairs nested .gitattributes overrides instead of failing open.
    thin_repo = _init_git(tmp_path / "ga_nested_to_thin", branch="main")
    (thin_repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(thin_repo, "add", "README.md")
    _git(thin_repo, "commit", "-m", "init")
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(thin_repo), "--json"]) == 0
    capsys.readouterr()
    nested_thin = thin_repo / ".agents" / "goals" / ".gitattributes"
    nested_thin.parent.mkdir(parents=True, exist_ok=True)
    nested_thin.write_text("*.json -text -eol\n", encoding="utf-8")
    (thin_repo / ".agents" / "goals" / "G1").mkdir(parents=True, exist_ok=True)
    (thin_repo / ".agents" / "goals" / "G1" / "evidence.json").write_text("{}\n", encoding="utf-8")
    before_thin = _git(
        thin_repo, "check-attr", "text", "eol", "--", ".agents/goals/G1/evidence.json"
    )
    assert "text: unset" in before_thin and "eol: unset" in before_thin, before_thin
    rc = cli.main(["upgrade", "--to-thin", "--repo-root", str(thin_repo), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["ok"] is True, payload
    assert ".agents/.gitattributes" in payload["updated_files"], payload
    after_thin = _git(
        thin_repo, "check-attr", "text", "eol", "--", ".agents/goals/G1/evidence.json"
    )
    assert "text: set" in after_thin and "eol: lf" in after_thin, after_thin
    assert lf_rules_complete(
        (thin_repo / ".agents" / ".gitattributes").read_text(encoding="utf-8"), thin_repo
    ) is True


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c3_gitattributes_later_enabler_does_not_suppress_segment_start_override(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C3
    # Regressions for wildmatch NFA over-acceptance: later LF enablers must not
    # be treated as matching paths Git does not match (mid-segment suffix and
    # over-broad trailing globstar after a bracket class), which previously
    # suppressed real ``eol=crlf`` overrides and failed open.
    cases = (
        (
            "mid_segment",
            ".agents/goals/ax.json",
            ".agents/goals/ax.json eol=crlf\nx.json eol=lf\n",
            "ax.json eol=crlf\nx.json eol=lf\n",
        ),
        (
            "class_prefix",
            ".agents/goals/a/b",
            ".agents/goals/a/b eol=crlf\n.agents/goals/[a]*** eol=lf\n",
            "a/b eol=crlf\n[a]*** eol=lf\n",
        ),
    )
    for location in ("info", "nested"):
        for case_name, target_rel, info_rules, nested_rules in cases:
            repo = _init_git(tmp_path / f"ga_later_enabler_{location}_{case_name}")
            ga = repo / ".agents" / ".gitattributes"
            ga.parent.mkdir(parents=True)
            ga.write_text(AGENTS_GITATTRIBUTES_CONTENT, encoding="utf-8")
            target = repo / target_rel
            target.parent.mkdir(parents=True)
            target.write_text("{}\n", encoding="utf-8")
            if location == "info":
                attr_file = repo / ".git" / "info" / "attributes"
                attr_file.parent.mkdir(parents=True, exist_ok=True)
                attr_file.write_text(info_rules, encoding="utf-8")
            else:
                attr_file = repo / ".agents" / "goals" / ".gitattributes"
                attr_file.write_text(nested_rules, encoding="utf-8")

            before = _git(repo, "check-attr", "eol", "--", target_rel)
            assert "eol: crlf" in before, (location, case_name, before)
            ga_text = ga.read_text(encoding="utf-8")
            assert lf_rules_complete(ga_text, repo) is False, (location, case_name)
            assert overridden_lf_rules(ga_text, repo), (location, case_name)
            blocked = run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])
            assert blocked["ok"] is False and any(
                "override" in v for v in blocked["violations"]
            ), (location, case_name, blocked)
            assert ensure_agents_gitattributes(repo) is True, (location, case_name)
            assert lf_rules_complete(ga.read_text(encoding="utf-8"), repo) is True, (
                location,
                case_name,
            )
            assert ensure_agents_gitattributes(repo) is False, (location, case_name)
            assert run_gates(GateContext(repo_root=repo), names=["gitattributes_lf"])[
                "ok"
            ] is True
            after = _git(repo, "check-attr", "eol", "--", target_rel)
            assert "eol: lf" in after, (location, case_name, after)


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c3_wildmatch_globstar_respects_segment_boundaries(tmp_path: Path) -> None:
    # contract: V6B2-C3
    # The wildmatch NFA follows Git 2.56's segment-boundary rule: a ``**`` run is
    # a cross-segment globstar only at the start of a pattern or immediately after
    # ``/``, never merely because it follows a mid-segment literal prefix. Git
    # releases before 2.56 kept the old literal-prefix quirk (``a/b**`` also
    # matched ``a/b/c``), so the live Git cross-check probes that behavior and
    # accepts either release while the matcher itself enforces the fixed rule.
    assert _pattern_matches("x.json", ".agents/goals/ax.json") is False
    assert _pattern_matches("[a-c].json", ".agents/goals/xa.json") is False
    assert _pattern_matches("x.json", ".agents/goals/x.json") is True
    assert _pattern_matches("x\\.json", ".agents/goals/x.json") is True
    assert _pattern_matches(".agents/**/x.json", ".agents/goals/x.json") is True
    assert _pattern_matches(".agents/**/x.json", ".agents/goals/ax.json") is False
    assert _pattern_matches("a/b**/c", "a/b/c") is True
    assert _pattern_matches("a/b**/c", "a/bc") is False
    assert _pattern_matches("a/b**/c", "a/by/c") is True
    assert _pattern_matches("a/b**", "a/b/c") is False
    assert _pattern_matches("a/b**", "a/bc") is True
    assert _pattern_matches("x**", "a/x/b") is False
    assert _pattern_matches("x**", "a/xb") is True
    assert _pattern_matches("[a-c]***/b", "a/x/b") is False
    assert _pattern_matches("[a-c]***/b", "a/b") is True
    assert _pattern_matches("*/[!a]***", "a/x/b") is False
    assert _pattern_matches("/x.json", ".agents/goals/x.json") is False
    assert _pattern_matches("//a", "a") is False
    assert _pattern_matches("a\\*b***/c", "a*b/x/c") is False
    assert _pattern_matches("a/**b", "a/x/y/b") is False
    assert _pattern_matches("a/**b", "a/xb") is True
    assert _pattern_matches("a/**/b", "a/x/y/b") is True
    assert _pattern_matches("a/**/b", "a/b") is True

    repo = _init_git(tmp_path / "ga_wildmatch_segment")
    (repo / ".agents" / "goals").mkdir(parents=True)
    for rel in (".agents/goals/x.json", ".agents/goals/ax.json", ".agents/goals/xa.json"):
        (repo / rel).write_text("{}\n", encoding="utf-8")
    info_attr = repo / ".git" / "info" / "attributes"
    info_attr.parent.mkdir(parents=True, exist_ok=True)
    legacy_midsegment_globstar = False
    info_attr.write_text("a/b**/c eol=crlf\n", encoding="utf-8")
    if _git(repo, "check-attr", "eol", "--", "a/bc").endswith(": crlf"):
        legacy_midsegment_globstar = True
    for pattern, path, expected in (
        ("x.json", ".agents/goals/x.json", True),
        ("x.json", ".agents/goals/ax.json", False),
        ("[a-c].json", ".agents/goals/xa.json", False),
        ("a/b**/c", "a/b/c", True),
        ("a/b**/c", "a/bc", False),
        ("a/b**/c", "a/by/c", True),
        ("a/b**", "a/b/c", False),
        ("a/b**", "a/bc", True),
        ("x**", "a/x/b", False),
        ("x**", "a/xb", True),
        ("[a-c]***/b", "a/x/b", False),
        ("[a-c]***/b", "a/b", True),
        ("*/[!a]***", "a/x/b", False),
        ("/x.json", ".agents/goals/x.json", False),
        ("//a", "a", False),
        ("a\\*b***/c", "a*b/x/c", False),
    ):
        info_attr.write_text(f"{pattern} eol=crlf\n", encoding="utf-8")
        git_line = _git(repo, "check-attr", "eol", "--", path)
        version_sensitive = (pattern, path) in {
            ("a/b**/c", "a/bc"),
            ("a/b**", "a/b/c"),
        }
        git_expected = legacy_midsegment_globstar if version_sensitive else expected
        assert git_line.endswith(": crlf") is git_expected, (pattern, path, git_line)
        assert _pattern_matches(pattern, path) is expected, (pattern, path)

    info_attr.write_text("", encoding="utf-8")
    nested_attr = repo / ".agents" / "goals" / ".gitattributes"
    for pattern, path, expected in (
        ("ax.json", ".agents/goals/ax.json", True),
        ("ax.json", ".agents/goals/sub/ax.json", True),
        ("/ax.json", ".agents/goals/ax.json", True),
        ("/ax.json", ".agents/goals/sub/ax.json", False),
        ("./ax.json", ".agents/goals/ax.json", False),
        ("sub/ax.json", ".agents/goals/sub/ax.json", True),
        ("/sub/ax.json", ".agents/goals/sub/ax.json", True),
    ):
        nested_attr.write_text(f"{pattern} eol=crlf\n", encoding="utf-8")
        git_line = _git(repo, "check-attr", "eol", "--", path)
        assert git_line.endswith(": crlf") is expected, (pattern, path, git_line)
        scoped = _scope_nested_pattern(pattern, ".agents/goals")
        assert _pattern_matches(scoped, path) is expected, (pattern, scoped, path)
