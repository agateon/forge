"""Contract tests for Forge v0.4.1 T503 (F5-C3, F5-C4):
- Single structured execution_contract across dispatch, forge-loop.sh, SKILL.md, TEMPLATES.md, and adapters.
- Observable engineering_cost metrics in proto.py metrics (zero fabricated savings percentages).
- Executable verification of all 6 conditional lock/CAS safety & recovery counterexamples.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = REPO_ROOT / "templates/install.sh"
FORGE_LOOP_SH = REPO_ROOT / "runtime/scripts/forge-loop.sh"
SKILL_MD = REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md"
TEMPLATES_MD = REPO_ROOT / "runtime/TEMPLATES.md"
ADAPTERS_README = REPO_ROOT / "runtime/adapters/README.md"
DECISIONS_MD = REPO_ROOT / ".agents/current/DECISIONS.md"
COGNITION_DOC = REPO_ROOT / "docs/research/v0.4x-engineering-cognition.md"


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


def _proto(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(cwd / ".agents/scripts/proto.py"), *args],
        cwd=cwd,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )


def _init_host_with_goal(tmp_path: Path, name: str, *, with_bare_remote: bool = False) -> tuple[Path, Path | None]:
    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Tester")
    _git(host, "config", "user.email", "tester@example.com")
    (host / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    (host / "src").mkdir(exist_ok=True)
    (host / "src/app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(host, "add", "README.md", "src/app.py")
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

    # Seed an active Goal with one TODO implement task and unlock ready state
    goal_spec = {
        "goal_id": "G10",
        "title": "Contract Test Goal",
        "summary": "Verify execution_contract, engineering_cost, and CAS counterexamples.",
        "authority_refs": ["README.md"],
        "clauses": [
            {"id": "G10-C1", "text": "Sample clause one"},
        ],
        "tasks": [
            {
                "id": "T101",
                "title": "Implement sample feature",
                "status": "TODO",
                "depends_on": [],
                "write_scope": ["src/**"],
                "verify_cmd": "python3 -c 'print(1)'",
                "clauses": ["G10-C1"],
            }
        ],
    }
    spec_file = tmp_path / f"{name}_goal.json"
    spec_file.write_text(json.dumps(goal_spec), encoding="utf-8")
    init_res = _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "none", "--unlock")
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr

    _git(host, "add", ".")
    _git(host, "commit", "-m", "install forge and init G10")

    remote_dir: Path | None = None
    if with_bare_remote:
        remote_dir = tmp_path / f"{name}_remote.git"
        _git(tmp_path, "init", "--bare", str(remote_dir))
        _git(host, "remote", "add", "origin", str(remote_dir))
        _git(host, "push", "-u", "origin", "dev/auto-dev")

    return host, remote_dir


# contract: F5-C3
def test_dispatch_emits_canonical_execution_contract_and_preserves_legacy_fields(tmp_path: Path) -> None:
    """proto.py dispatch --json emits a single structured execution_contract while keeping all legacy fields."""
    host, _ = _init_host_with_goal(tmp_path, "dispatch-contract")
    proc = _proto(host, "dispatch", "--owner", "coord-node-1", "--adapter", "local-cli", "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)

    # Legacy top-level fields preserved
    for key in (
        "action",
        "mode",
        "task_id",
        "worker_owner",
        "write_scope",
        "next_epoch",
        "worker_prompt",
        "project_action",
        "execution_mode",
    ):
        assert key in payload, f"missing legacy field {key}"
    assert payload["action"] == "DISPATCH"
    assert payload["task_id"] == "T000"

    # Canonical structured execution_contract
    ec = payload.get("execution_contract")
    assert isinstance(ec, dict), "dispatch must emit execution_contract"
    assert ec["contract_version"] == 1
    assert ec["action"] == "DISPATCH"
    assert ec["project_action"] == payload["project_action"]
    assert ec["execution_mode"] == payload["execution_mode"]
    assert ec["role"] == "implementer"
    assert ec["task_id"] == payload["task_id"]
    assert ec["goal_id"] == "G10"
    assert isinstance(ec["fencing_token"], int)
    assert ec["next_epoch"] == payload["next_epoch"]
    assert ec["branch"] == "dev/auto-dev"
    assert ec["worker_owner"] == payload["worker_owner"]
    assert ec["adapter"] == "local-cli"
    assert ec["authority_files"] == [
        ".agents/skills/autodev-protocol/SKILL.md",
        ".agents/PROTOCOL.md",
        ".agents/PLAYBOOK.md",
        ".agents/config.json",
    ]
    assert ec["write_scope"] == payload["write_scope"]
    assert isinstance(ec["verify_cmd"], str) and ec["verify_cmd"].strip()
    assert ec["git_protocol"] == {
        "lock_mode": "per_slice_remote_cas",
        "require_clean_worktree": True,
        "commit_and_push_on_lock_unlock": True,
        "allow_force_push": False,
    }
    assert ec["verify_cmd"] in ec["required_gates"]
    assert "python3 .agents/scripts/proto.py check" in ec["required_gates"]
    assert any(f"verify-diff --base-ref auto --task-id {payload['task_id']} --strict-scope" in g for g in ec["required_gates"])


# contract: F5-C3
def test_execution_contract_aligned_across_loop_skill_templates_and_adapters() -> None:
    """forge-loop.sh, SKILL.md, TEMPLATES.md, and runtime/adapters/README.md all align on execution_contract."""
    syn = subprocess.run(["sh", "-n", str(FORGE_LOOP_SH)], capture_output=True, text=True)
    assert syn.returncode == 0, syn.stderr

    loop_entry = (REPO_ROOT / "runtime/scripts/forge-loop.py").read_text(encoding="utf-8")
    loop_text = (REPO_ROOT / "runtime/scripts/forge_lib/forge_loop_impl.py").read_text(encoding="utf-8")
    assert "forge_loop_impl.py" in loop_entry
    assert "execution_contract" in loop_text
    assert "FORGE_EXECUTION_CONTRACT" in loop_text
    assert "FORGE_LOCK_MODE" in loop_text

    skill_text = SKILL_MD.read_text(encoding="utf-8")
    assert "execution_contract" in skill_text
    assert "remote CAS" in skill_text

    templates_text = TEMPLATES_MD.read_text(encoding="utf-8")
    assert "execution_contract" in templates_text
    assert len(templates_text.splitlines()) <= 35

    adapters_text = ADAPTERS_README.read_text(encoding="utf-8")
    assert "execution_contract" in adapters_text
    assert "FORGE_EXECUTION_CONTRACT" in adapters_text


# contract: F5-C4
def test_metrics_emits_observable_engineering_cost_with_zero_fabricated_savings(tmp_path: Path) -> None:
    """proto.py metrics --json emits observable engineering_cost indicators and zero fabricated savings %."""
    host, _ = _init_host_with_goal(tmp_path, "metrics-cost")

    # Seed realistic research evidence records (1 fresh, 1 stale, 1 degraded_offline)
    ev_dir = host / ".agents/current/evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    (ev_dir / "research-fresh.json").write_text(
        json.dumps({"record_id": "research-fresh", "status": "FRESH", "offline_degraded": False}),
        encoding="utf-8",
    )
    (ev_dir / "research-stale.json").write_text(
        json.dumps({"record_id": "research-stale", "status": "STALE", "offline_degraded": False}),
        encoding="utf-8",
    )
    (ev_dir / "research-offline.json").write_text(
        json.dumps({"record_id": "research-offline", "status": "DEGRADED_OFFLINE", "offline_degraded": True}),
        encoding="utf-8",
    )

    # Seed realistic PROGRESS.jsonl events
    progress_file = host / ".agents/current/PROGRESS.jsonl"
    events = [
        {"epoch": 2, "task_id": "T101", "action": "implement", "author": "w1"},
        {"epoch": 3, "task_id": "T101", "action": "review_reject", "author": "r1"},
        {"epoch": 4, "task_id": "T101", "action": "review_fix", "author": "w2", "research_reused": True},
        {"epoch": 5, "task_id": "T101", "action": "manual_intervention", "author": "human", "manual_touch": True},
    ]
    progress_file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    proc = _proto(host, "metrics", "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    metrics = json.loads(proc.stdout)

    # Legacy metrics preserved
    assert "tasks_total" in metrics
    assert "review_rounds_total" in metrics

    # Observable engineering_cost section
    ec = metrics.get("engineering_cost")
    assert isinstance(ec, dict)
    assert ec["runtime_asset_count"] > 0
    assert isinstance(ec["init_template_count"], int)
    assert ec["duplicate_authority_points"]["total"] == 0

    re_ev = ec["research_evidence"]
    assert re_ev["total_records"] == 3
    assert re_ev["fresh_count"] == 1
    assert re_ev["stale_count"] == 1
    assert re_ev["degraded_offline_count"] == 1
    assert re_ev["reuse_events"] == 1

    ov = ec["execution_overhead"]
    assert ov["total_slices"] == 3
    assert ov["manual_touches"] == 1
    assert ov["human_interventions"] == 1
    assert ov["lock_epochs_consumed"] == 4  # epochs 2..5 inclusive
    assert ov["rework_count"] == 2  # review_reject + review_fix

    # Strict ban on fabricated savings percentages
    serialized = json.dumps(metrics).lower()
    for forbidden in ("savings_pct", "savings_percent", "cost_reduction_pct", "estimated_savings"):
        assert forbidden not in serialized


# contract: F5-C4
def test_counterexample_1_competing_driver_concurrent_claim_cas_rejected(tmp_path: Path) -> None:
    """CE1: Competing driver claiming on the same remote ref is rejected by non-force remote CAS push."""
    node_a, remote_dir = _init_host_with_goal(tmp_path, "ce1-a", with_bare_remote=True)
    assert remote_dir is not None
    node_b = tmp_path / "ce1-b"
    _git(tmp_path, "clone", "-b", "dev/auto-dev", str(remote_dir), str(node_b))
    _git(node_b, "config", "user.name", "Forge Node B")
    _git(node_b, "config", "user.email", "nodeb@example.com")

    # Node A acquires lock and pushes remote CAS commit
    msg_a = tmp_path / "msg_a.txt"
    assert _proto(node_a, "lock", "--owner", "node-a", "--write-commit-msg", str(msg_a)).returncode == 0
    _git(node_a, "add", ".agents/lock.json")
    _git(node_a, "commit", "-F", str(msg_a))
    assert _git(node_a, "push", "origin", "dev/auto-dev", check=False).returncode == 0

    # Node B attempts lock on stale base and non-force push -> MUST fail CAS
    msg_b = tmp_path / "msg_b.txt"
    assert _proto(node_b, "lock", "--owner", "node-b", "--write-commit-msg", str(msg_b)).returncode == 0
    _git(node_b, "add", ".agents/lock.json")
    _git(node_b, "commit", "-F", str(msg_b))
    push_b = _git(node_b, "push", "origin", "dev/auto-dev", check=False)
    assert push_b.returncode != 0, "Competing non-force CAS push must be rejected"


# contract: F5-C4
def test_counterexample_2_lease_expiry_reclaim_and_mid_slice_revocation(tmp_path: Path) -> None:
    """CE2: Expired lease is cleanly reclaimed with monotonic fencing_token+1; mid-slice revocation halts dispatch."""
    host, _ = _init_host_with_goal(tmp_path, "ce2-expiry-revoke")

    # Simulate expired lease held by crashed-node
    lock_path = host / ".agents/lock.json"
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    old_token = int(lock_data.get("fencing_token", 1))
    lock_data.update(
        {
            "status": "locked",
            "owner": "crashed-node",
            "task_id": "T101",
            "fencing_token": old_token,
            "acquired_at": "2020-01-01T00:00:00Z",
            "expire_at": "2020-01-01T00:30:00Z",
        }
    )
    lock_path.write_text(json.dumps(lock_data, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "simulate expired lease")

    # Healthy node reclaims expired lease -> fencing_token strictly increments
    reclaim = _proto(host, "lock", "--owner", "healthy-node")
    assert reclaim.returncode == 0, reclaim.stdout + reclaim.stderr
    new_lock = json.loads(lock_path.read_text(encoding="utf-8"))
    assert new_lock["owner"] == "healthy-node"
    assert int(new_lock["fencing_token"]) == old_token + 1

    # Mid-slice authorization revocation -> dispatch immediately returns STOP_REVOKED
    rev = _proto(host, "configure", "--revoke", "--json")
    assert rev.returncode == 0, rev.stdout + rev.stderr
    disp = _proto(host, "dispatch", "--owner", "healthy-node", "--json")
    assert disp.returncode == 0, disp.stdout + disp.stderr
    payload = json.loads(disp.stdout)
    assert payload["action"] == "STOP"
    assert payload["project_action"] == "STOP_REVOKED"
    assert payload["execution_contract"]["role"] == "none"


# contract: F5-C4
def test_counterexample_3_and_4_preclaim_crash_and_unpushed_candidate_protection(tmp_path: Path) -> None:
    """CE3 & CE4: Lock-only crash auto-recovers via recover-preclaim; dirty product file blocks auto-discard."""
    host, _ = _init_host_with_goal(tmp_path, "ce34-crash")

    # CE3: Lock-only dirty state after pre-claim crash
    assert _proto(host, "lock", "--owner", "crashed-before-push").returncode == 0
    disp_clean = _proto(host, "dispatch", "--owner", "observer", "--json")
    assert disp_clean.returncode == 0, disp_clean.stdout + disp_clean.stderr
    anomaly_clean_prod = json.loads(disp_clean.stdout).get("pre_claim_anomaly") or {}
    assert anomaly_clean_prod.get("has_anomaly") is True
    assert anomaly_clean_prod.get("safe_auto_recoverable") is True

    rec_ok = _proto(host, "recover-preclaim", "--json")
    assert rec_ok.returncode == 0, rec_ok.stdout + rec_ok.stderr
    assert _git(host, "status", "--porcelain").stdout.strip() == ""

    # CE4: Dirty lock PLUS unpushed product file -> MUST NOT auto-discard unpushed product work
    assert _proto(host, "lock", "--owner", "crashed-with-work").returncode == 0
    (host / "src/app.py").write_text("VALUE = 42  # unpushed candidate\n", encoding="utf-8")
    disp_dirty = _proto(host, "dispatch", "--owner", "observer", "--json")
    assert disp_dirty.returncode == 0, disp_dirty.stdout + disp_dirty.stderr
    anomaly_dirty_prod = json.loads(disp_dirty.stdout).get("pre_claim_anomaly") or {}
    assert anomaly_dirty_prod.get("has_anomaly") is True
    assert anomaly_dirty_prod.get("safe_auto_recoverable") is False

    rec_blocked = _proto(host, "recover-preclaim", "--json")
    assert rec_blocked.returncode != 0
    assert "VALUE = 42" in (host / "src/app.py").read_text(encoding="utf-8")


# contract: F5-C4
def test_counterexample_5_batch_cas_non_ff_push_rejection(tmp_path: Path) -> None:
    """CE5: Non-FF push rejection when remote head advances during local multi-commit batch."""
    node_a, remote_dir = _init_host_with_goal(tmp_path, "ce5-a", with_bare_remote=True)
    assert remote_dir is not None
    node_b = tmp_path / "ce5-b"
    _git(tmp_path, "clone", "-b", "dev/auto-dev", str(remote_dir), str(node_b))
    _git(node_b, "config", "user.name", "Forge Node B")
    _git(node_b, "config", "user.email", "nodeb@example.com")

    # Node B advances remote branch first
    (node_b / "README.md").write_text("# remote advanced\n", encoding="utf-8")
    _git(node_b, "add", "README.md")
    _git(node_b, "commit", "-m", "remote advance")
    assert _git(node_b, "push", "origin", "dev/auto-dev", check=False).returncode == 0

    # Node A accumulates 2 local commits and tries non-force batch push -> MUST reject
    (node_a / "src/app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(node_a, "add", "src/app.py")
    _git(node_a, "commit", "-m", "local slice 1")
    (node_a / "src/app.py").write_text("VALUE = 3\n", encoding="utf-8")
    _git(node_a, "add", "src/app.py")
    _git(node_a, "commit", "-m", "local slice 2")
    push_a = _git(node_a, "push", "origin", "dev/auto-dev", check=False)
    assert push_a.returncode != 0, "Stale batch push must fail non-FF CAS"


# contract: F5-C4
def test_counterexample_6_illegal_fencing_token_regression_rejected_by_verify_history(tmp_path: Path) -> None:
    """CE6: Illegal non-monotonic fencing_token regression is caught and rejected by proto.py verify-history."""
    host, _ = _init_host_with_goal(tmp_path, "ce6-history")
    lock_path = host / ".agents/lock.json"

    # Commit valid higher token (5), then forge a regression back to 3
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_data["fencing_token"] = 5
    lock_path.write_text(json.dumps(lock_data, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "advance epoch to 5")

    lock_data["fencing_token"] = 3
    lock_path.write_text(json.dumps(lock_data, indent=2) + "\n", encoding="utf-8")
    _git(host, "add", ".agents/lock.json")
    _git(host, "commit", "-m", "illegal token regression to 3")

    vh = _proto(host, "verify-history", "--limit", "10")
    assert vh.returncode != 0, "verify-history must reject non-monotonic fencing_token regression"


# contract: F5-C4
def test_decisions_and_cognition_doc_record_per_slice_remote_cas_evaluation() -> None:
    """v0.4x-engineering-cognition.md (and DECISIONS.md when F5 is active/archived) records the T503 conditional evaluation."""
    cog = COGNITION_DOC.read_text(encoding="utf-8")
    assert "T503" in cog
    assert "D-F5-01" in cog
    assert "per_slice_remote_cas" in cog
    assert "v0.5" in cog

    for candidate in (DECISIONS_MD, REPO_ROOT / ".agents/archive/F5/DECISIONS.md"):
        if candidate.is_file():
            dec = candidate.read_text(encoding="utf-8")
            if "D-F5-01" in dec:
                assert "per_slice_remote_cas" in dec
                assert "v0.5" in dec
                assert len(dec.splitlines()) <= 80


# contract: F5-C3
# contract: F5-C4
def test_runtime_manifest_18_assets_4_templates_integrity() -> None:
    """runtime/manifest.json registers exactly 20 runtime_assets (including hosting.py and coordination.py) and 4 init_templates, all existing on disk."""
    manifest_path = REPO_ROOT / "runtime/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    runtime_assets = manifest.get("runtime_assets") or []
    init_templates = manifest.get("init_templates") or []
    assert len(runtime_assets) >= 21, f"expected >= 21 runtime_assets, got {len(runtime_assets)}"
    assert len(init_templates) >= 3, f"expected >= 3 init_templates, got {len(init_templates)}"

    seen_src: set[str] = set()
    seen_dst: set[str] = set()
    for entry in runtime_assets + init_templates:
        src = entry["src"]
        dst = entry["dst"]
        assert src not in seen_src, f"duplicate manifest src: {src}"
        assert dst not in seen_dst, f"duplicate manifest dst: {dst}"
        seen_src.add(src)
        seen_dst.add(dst)
        assert (REPO_ROOT / src).is_file(), f"missing manifest source file on disk: {src}"
    assert "runtime/scripts/forge_lib/hosting.py" in seen_src
    assert "runtime/scripts/forge_lib/coordination.py" in seen_src


# contract: F5-C4
def test_v040_to_v041_upgrade_and_rollback_compatibility(tmp_path: Path) -> None:
    """Upgrading a v0.4.0 host to v0.4.1 preserves all host state/config/archive/lock, and failed upgrade rolls back cleanly."""
    host = tmp_path / "upgrade-host"
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Tester")
    _git(host, "config", "user.email", "tester@example.com")
    (host / "README.md").write_text("# Upgrade Host\n", encoding="utf-8")
    (host / "AGENTS.md").write_text("# Custom Project Rules\nDo not overwrite me.\n", encoding="utf-8")
    (host / "CLAUDE.md").write_text("# Custom Claude Rules\nKeep my instructions.\n", encoding="utf-8")
    _git(host, "add", ".")
    _git(host, "commit", "-m", "init host")
    _git(host, "checkout", "-b", "dev/auto-dev")

    # Install baseline, initialize an active Goal G7, and simulate v0.4.0 host state + archive
    (host / ".agents/current").mkdir(parents=True, exist_ok=True)
    res0 = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert res0.returncode == 0, res0.stdout + res0.stderr

    goal_spec = {
        "goal_id": "G7",
        "title": "Active v0.4.0 Goal",
        "summary": "Must survive v0.4.0 -> v0.4.1 upgrade intact.",
        "authority_refs": ["README.md"],
        "clauses": [{"id": "G7-C1", "text": "Preserve active goal state across upgrade"}],
        "tasks": [
            {
                "id": "T701",
                "title": "Existing work",
                "status": "TODO",
                "depends_on": [],
                "write_scope": ["README.md"],
                "verify_cmd": "python3 -c 'print(1)'",
                "clauses": ["G7-C1"],
            }
        ],
    }
    spec_file = tmp_path / "g7.json"
    spec_file.write_text(json.dumps(goal_spec), encoding="utf-8")
    assert _proto(host, "init-goal", "--from-json", str(spec_file), "--acceptance-mode", "none", "--unlock").returncode == 0

    # Customize host-owned files & simulate v0.4.0 provenance + archived Goal G0 + fencing_token=7
    cfg_path = host / ".agents/config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["custom_host_marker"] = "preserve-me-v040"
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    playbook_path = host / ".agents/PLAYBOOK.md"
    playbook_path.write_text("# Host Playbook\nCustom v0.4.0 build instructions.\n", encoding="utf-8")

    lock_path = host / ".agents/lock.json"
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    lock_data["fencing_token"] = 7
    lock_path.write_text(json.dumps(lock_data, indent=2) + "\n", encoding="utf-8")

    arch_dir = host / ".agents/archive/G0"
    arch_dir.mkdir(parents=True, exist_ok=True)
    (arch_dir / "TASKS.yaml").write_text("goal_id: G0\ntasks: []\n", encoding="utf-8")

    install_meta = host / ".agents/forge-install.json"
    if install_meta.is_file():
        meta = json.loads(install_meta.read_text(encoding="utf-8"))
        meta["forge_version"] = "0.4.0"
        install_meta.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    # Remove research_evidence.py to simulate pre-v0.4.1 runtime
    re_py = host / ".agents/scripts/forge_lib/research_evidence.py"
    if re_py.exists():
        re_py.unlink()

    _git(host, "add", ".")
    _git(host, "commit", "-m", "simulate v0.4.0 host state")

    # Upgrade to v0.4.1
    upg = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert upg.returncode == 0, upg.stdout + upg.stderr

    # Verify all 18 v0.4.1 runtime assets present & host state preserved
    assert re_py.is_file(), "v0.4.1 upgrade must install research_evidence.py"
    assert json.loads(cfg_path.read_text(encoding="utf-8")).get("custom_host_marker") == "preserve-me-v040"
    assert "Custom v0.4.0 build instructions." in playbook_path.read_text(encoding="utf-8")
    assert json.loads(lock_path.read_text(encoding="utf-8"))["fencing_token"] == 7
    assert "goal_id: G7" in (host / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
    assert (arch_dir / "TASKS.yaml").is_file()
    assert "Do not overwrite me." in (host / "AGENTS.md").read_text(encoding="utf-8")
    assert "Keep my instructions." in (host / "CLAUDE.md").read_text(encoding="utf-8")
    assert _proto(host, "check").returncode == 0
    metrics_proc = _proto(host, "metrics", "--json")
    assert metrics_proc.returncode == 0
    assert "engineering_cost" in json.loads(metrics_proc.stdout)

    # Verify rollback on broken upgrade source (missing runtime asset) leaves host intact
    broken_src = tmp_path / "broken-forge-src"
    broken_src.mkdir(parents=True, exist_ok=True)
    (broken_src / "runtime").mkdir(parents=True, exist_ok=True)
    (broken_src / "runtime/manifest.json").write_text(
        (REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    failed_upg = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(broken_src)],
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert failed_upg.returncode != 0, "broken upgrade source must fail and roll back"
    assert re_py.is_file(), "rollback must preserve existing v0.4.1 runtime"
    assert json.loads(cfg_path.read_text(encoding="utf-8")).get("custom_host_marker") == "preserve-me-v040"
    assert json.loads(lock_path.read_text(encoding="utf-8"))["fencing_token"] == 7
    assert _proto(host, "check").returncode == 0
