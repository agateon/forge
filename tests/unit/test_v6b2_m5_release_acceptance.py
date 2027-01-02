# contract: V6B2-C5
"""Contract tests for Goal V6B2 / T105 (M5 real self-bootstrap acceptance, quality targets, beta.2 pre-release)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tarfile
import tomllib
from datetime import datetime
from pathlib import Path
from statistics import median

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
for _path in (str(SRC_DIR), str(RUNTIME_SCRIPTS)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import proto  # noqa: E402
from forge_lib import fsm_ops, verify_binding  # noqa: E402

RESEARCH_DOC = REPO_ROOT / "docs" / "research" / "v0.6-beta2-self-bootstrap-acceptance.md"
QUALITY_TARGETS_SCRIPT = REPO_ROOT / "scripts" / "quality_targets.py"
QUALITY_TARGETS_BASELINE = REPO_ROOT / "docs" / "research" / "v0.6-beta2-quality-targets.json"


@pytest.fixture(autouse=True)
def _clean_forge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("FORGE_"):
            monkeypatch.delenv(key, raising=False)


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_") and k != "BASH_ENV"}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update(extra)
    return env


def _run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, env=env or _env(), capture_output=True, text=True, check=False)


def _git(repo: Path, *args: str) -> str:
    proc = _run(["git", "-C", str(repo), *args], cwd=repo)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout.strip()


def _init_host(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "dev/auto-dev")
    _git(path, "config", "user.name", "Forge Test")
    _git(path, "config", "user.email", "test@example.com")
    (path / "README.md").write_text("# Acceptance Host\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-q", "-m", "init")


def _goal_spec(path: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                "goal_id": "G1",
                "title": "Acceptance Goal",
                "clauses": [{"id": "G1-C1", "text": "Demo clause"}],
                "tasks": [
                    {
                        "id": "T010",
                        "title": "Demo task",
                        "clauses": ["G1-C1"],
                        "write_scope": ["app.py"],
                        "verify_cmd": "true",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_real_thin_repo_self_bootstrap_zero_manual_ledger_edits(tmp_path: Path) -> None:
    # contract: V6B2-C5
    repo = tmp_path / "thin_host"
    _init_host(repo)
    cli_env = _env({"PYTHONPATH": str(SRC_DIR)})
    invocation_log: list[tuple[list[str], int, str]] = []

    def forge_cli(*args: str) -> subprocess.CompletedProcess[str]:
        proc = _run([sys.executable, "-m", "agateon_forge", "--repo-root", str(repo), *args], cwd=REPO_ROOT, env=cli_env)
        invocation_log.append((list(args), proc.returncode, proc.stdout + proc.stderr))
        return proc

    install = forge_cli("install", "--json")
    assert install.returncode == 0, install.stdout + install.stderr
    install_doc = json.loads(install.stdout)
    assert install_doc["ok"] is True
    assert install_doc["install_mode"] == "thin"
    assert install_doc["installed_assets_count"] == 0
    assert not (repo / ".agents" / "scripts").exists()

    coord_path = repo / ".agents" / "coordination.json"
    assert coord_path.is_file()
    before_bytes = coord_path.read_bytes()

    boot1 = forge_cli("bootstrap", "--json")
    boot2 = forge_cli("bootstrap", "--json")
    assert boot1.returncode == 0 and boot2.returncode == 0, boot1.stderr + boot2.stderr
    boot1_doc = json.loads(boot1.stdout)
    boot2_doc = json.loads(boot2.stdout)
    assert boot1_doc["ok"] is True and boot2_doc["ok"] is True
    assert boot2_doc["idempotent_replay"] is True
    assert coord_path.read_bytes() == before_bytes, "bootstrap replay must leave the authoritative ledger byte-identical"

    spec = _goal_spec(tmp_path / "goal_spec.json")
    init = forge_cli(
        "proto", "init-goal", "--from-json", str(spec), "--acceptance-mode", "bootstrap", "--unlock", "--json"
    )
    assert init.returncode == 0, init.stdout + init.stderr
    assert (repo / ".agents" / "goals" / "G1" / "TASKS.yaml").is_file()
    assert (repo / ".agents" / "goals" / "G1" / "PROGRESS.jsonl").is_file()
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    assert "G1" in coord["active_goals"]

    check = forge_cli("proto", "check")
    assert check.returncode == 0, check.stdout + check.stderr

    # Zero command-argument trial-and-error: every CLI invocation in the real flow succeeded on first attempt.
    assert invocation_log, "expected real CLI invocations"
    failed = [(args, rc, out[:200]) for args, rc, out in invocation_log if rc != 0]
    assert failed == [], f"CLI trial-and-error detected: {failed}"
    assert not any("--help" in args or "-h" in args for args, _, _ in invocation_log)


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_real_vendored_offline_self_bootstrap(tmp_path: Path) -> None:
    # contract: V6B2-C5
    dist = tmp_path / "dist"
    build = _run(
        [
            sys.executable,
            "scripts/build_release_artifacts.py",
            "offline-bundle",
            "--repo-root",
            str(REPO_ROOT),
            "--dist-dir",
            str(dist),
            "--ref",
            "v0.6.0-beta.2",
        ],
        cwd=REPO_ROOT,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    bundles = sorted(dist.glob("agateon-forge-0.6.0-beta.2-offline.tar.gz"))
    assert len(bundles) == 1
    extracted = tmp_path / "bundle"
    extracted.mkdir()
    with tarfile.open(bundles[0], "r:gz") as tf:
        tf.extractall(extracted)
    meta_path = extracted / "bundle-meta.json"
    assert meta_path.is_file()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["version"] == "0.6.0-beta.2"
    assert meta["prerelease"] is True
    meta_sha = hashlib.sha256(meta_path.read_bytes()).hexdigest()

    host = tmp_path / "vendored_host"
    _init_host(host)
    install = _run(
        [
            "sh",
            str(REPO_ROOT / "templates" / "install.sh"),
            str(host),
            "--source-dir",
            str(extracted),
            "--offline",
            "--expected-manifest-sha256",
            meta_sha,
        ],
        cwd=REPO_ROOT,
    )
    assert install.returncode == 0, install.stdout + install.stderr
    assert (host / ".agents" / "scripts" / "proto.py").is_file()
    assert (host / ".agents" / "coordination.json").is_file()
    vendored_env = _env({"PYTHONPATH": ""})
    # Installed vendored runtime itself satisfies strict-contracts hygiene before any Goal work is claimed.
    hygiene = _run([sys.executable, ".agents/scripts/hygiene_check.py", "--strict-contracts"], cwd=host, env=vendored_env)
    assert hygiene.returncode == 0, hygiene.stdout + hygiene.stderr

    spec = _goal_spec(tmp_path / "vendored_goal_spec.json")
    init = _run(
        [
            sys.executable,
            ".agents/scripts/proto.py",
            "init-goal",
            "--from-json",
            str(spec),
            "--acceptance-mode",
            "bootstrap",
            "--unlock",
            "--json",
        ],
        cwd=host,
        env=vendored_env,
    )
    assert init.returncode == 0, init.stdout + init.stderr
    check = _run([sys.executable, ".agents/scripts/proto.py", "check"], cwd=host, env=vendored_env)
    assert check.returncode == 0, check.stdout + check.stderr
    coord = json.loads((host / ".agents" / "coordination.json").read_text(encoding="utf-8"))
    assert "G1" in coord["active_goals"]


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_zero_redundant_review_round_verification_reruns(tmp_path: Path) -> None:
    # contract: V6B2-C5
    repo = tmp_path / "reuse_repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "dev/auto-dev")
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    cfg = repo / ".agents" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps({"protocol": {"integration_branch": "dev/auto-dev", "release_branch": "main"}}) + "\n",
        encoding="utf-8",
    )
    cur = repo / ".agents" / "current"
    cur.mkdir(parents=True)
    (cur / "GOAL.md").write_text("# Goal G105\n- **G105-C1**: demo\n", encoding="utf-8")
    (cur / "ACCEPTANCE.json").write_text(
        json.dumps({"schema_version": 1, "goal_id": "G105", "obligations": {"G105-C1": {"criterion": "demo"}}}) + "\n",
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
        "goal_id: G105\ntasks:\n  - id: T101\n    status: IN_REVIEW\n    depends_on: []\n"
        "    write_scope: [app.txt]\n"
        f"    verify_cmd: {json.dumps(verify_cmd)}\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "lock.json").write_text(
        json.dumps({"schema_version": 2, "status": "locked", "owner": "worker-1", "task_id": "T101", "fencing_token": 1})
        + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init reuse repo")
    receipt_path = cur / "evidence" / "verify-T101.json"

    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="worker-1", fencing_token=1) == 0
    assert int(counter.read_text(encoding="utf-8")) == 1
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    for key in (
        "verify_cmd_digest",
        "verification_input_digest",
        "scope_digest",
        "scope_paths",
        "candidate_sha",
        "claimed_goal_revision",
    ):
        assert receipt.get(key) not in (None, ""), f"missing W531 binding field {key}"

    # Independent review round reuses the bound receipt instead of rerunning verify_cmd.
    assert fsm_ops.cmd_run_verify(repo, task_id="T101", owner="reviewer-2", fencing_token=2) == 0
    reused = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert int(counter.read_text(encoding="utf-8")) == 1, "review round must not rerun verify_cmd on identical bound inputs"
    assert reused.get("reused_same_task") is True
    assert reused.get("verification_input_digest") == receipt["verification_input_digest"]

    task_obj = next(t for t in proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))["tasks"] if t["id"] == "T101")
    assert verify_binding.reuse_binding_errors(
        repo,
        reused,
        goal_id="G105",
        task_id="T101",
        task_obj=task_obj,
        verify_cmd=verify_cmd,
        env_fingerprint=reused.get("env_fingerprint", ""),
    ) == []
    assert verify_binding.validate_receipt_binding(
        repo,
        reused,
        goal_id="G105",
        task_id="T101",
        task_obj=task_obj,
        verify_cmd=verify_cmd,
        env_fingerprint=reused.get("env_fingerprint", ""),
    ) == []


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_quality_targets_tracked_without_quality_loss() -> None:
    # contract: V6B2-C5
    src_root = REPO_ROOT / "src" / "agateon_forge"
    all_src_files = sorted(src_root.rglob("*.py"))
    # Byte-identical migrated runtime modules under engine/forge_lib are tracked once
    # under runtime_file_count; the source-band distribution tracks hand-authored
    # source modules while the hard redline still applies to every src file.
    migrated_root = src_root / "engine" / "forge_lib"
    src_files = [p for p in all_src_files if migrated_root not in p.parents]
    runtime_files = sorted((REPO_ROOT / "runtime" / "scripts").rglob("*.py"))
    assert len(all_src_files) > len(src_files) > 20 and len(runtime_files) > 10

    all_src_line_counts = [len(p.read_text(encoding="utf-8").splitlines()) for p in all_src_files]
    src_line_counts = [len(p.read_text(encoding="utf-8").splitlines()) for p in src_files]
    runtime_line_counts = [len(p.read_text(encoding="utf-8").splitlines()) for p in runtime_files]
    tracked = {
        "in_target_band": sum(1 for n in src_line_counts if 300 <= n <= 600),
        "below_target": sum(1 for n in src_line_counts if n < 300),
        "above_target": sum(1 for n in src_line_counts if n > 600),
        "total_files": len(src_line_counts),
    }
    # Hard redline retained; 300-600 band remains a tracked optimization target, not a mechanical split rule.
    assert max(all_src_line_counts) <= 2000
    assert max(runtime_line_counts) <= 2000

    # Independent review turnaround observation parsed from real Goal PROGRESS records (upper bound incl. queue/claim).
    progress_path = REPO_ROOT / ".agents" / "goals" / "V6B2" / "PROGRESS.jsonl"
    entries = []
    if progress_path.is_file():
        for line in progress_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))
    gaps: list[float] = []
    previous_ts: dict[str, datetime] = {}
    for entry in entries:
        task_id = str(entry.get("task_id") or "")
        raw_ts = str(entry.get("ts") or "").replace("Z", "+00:00")
        try:
            ts = datetime.fromisoformat(raw_ts)
        except ValueError:
            continue
        if entry.get("action") in {"review_pass", "review_reject"} and task_id in previous_ts:
            gaps.append(max(0.0, (ts - previous_ts[task_id]).total_seconds()))
        previous_ts[task_id] = ts

    # The tracker CLI must emit live tracked metrics matching an independent recomputation.
    proc = _run(
        [sys.executable, str(QUALITY_TARGETS_SCRIPT), "--repo-root", str(REPO_ROOT), "--json"],
        cwd=REPO_ROOT,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    envelope = json.loads(proc.stdout)
    assert envelope["ok"] is True
    report = envelope["report"]
    assert report["targets"] == {
        "file_size_target_lines": [300, 600],
        "file_size_hard_redline_lines": 2000,
        "review_latency_target_seconds": 35.0,
        "enforcement": "optimization_target_not_mechanical_gate",
    }
    observed = report["observed"]
    assert observed["src_file_count"] == len(src_files)
    assert observed["runtime_file_count"] == len(runtime_files)
    assert observed["file_size_distribution"] == tracked
    assert observed["max_src_lines"] == max(src_line_counts)
    assert observed["max_runtime_lines"] == max(runtime_line_counts)
    latency = observed["review_latency"]
    assert latency["samples"] == len(gaps)
    if gaps:
        assert latency["median_seconds"] == pytest.approx(float(median(gaps)))
        assert latency["target_met"] is (median(gaps) <= 35.0)
    else:
        assert latency["median_seconds"] is None and latency["target_met"] is None

    # The committed baseline must match stable live metrics and pin the optimization thresholds so
    # drift is falsifiable rather than a tautology.
    assert QUALITY_TARGETS_BASELINE.is_file(), "quality-target tracking baseline must be committed"
    baseline = json.loads(QUALITY_TARGETS_BASELINE.read_text(encoding="utf-8"))
    assert baseline["targets"] == report["targets"]
    assert baseline["observed"]["file_size_distribution"] == tracked
    assert baseline["observed"]["max_src_lines"] == max(src_line_counts)
    assert baseline["observed"]["max_runtime_lines"] == max(runtime_line_counts)
    base_latency = baseline["observed"]["review_latency"]
    assert base_latency["target_seconds"] == 35.0
    assert base_latency["samples"] > 0 and isinstance(base_latency["median_seconds"], float)
    assert base_latency["median_seconds"] > 0.0
    assert base_latency["target_met"] is (base_latency["median_seconds"] <= 35.0)
    assert latency["samples"] >= base_latency["samples"]
    if latency["samples"] == base_latency["samples"]:
        assert latency["median_seconds"] == pytest.approx(base_latency["median_seconds"])

    baseline_check = _run(
        [
            sys.executable,
            str(QUALITY_TARGETS_SCRIPT),
            "--repo-root",
            str(REPO_ROOT),
            "--check-baseline",
            "--json",
        ],
        cwd=REPO_ROOT,
    )
    assert baseline_check.returncode == 0, baseline_check.stdout + baseline_check.stderr
    baseline_envelope = json.loads(baseline_check.stdout)
    assert baseline_envelope["ok"] is True and baseline_envelope["errors"] == []

    assert RESEARCH_DOC.is_file(), "quality-target evidence document must exist"
    doc_text = RESEARCH_DOC.read_text(encoding="utf-8")
    for token in (
        "300-600",
        "35",
        "median",
        "optimization target",
        "scripts/quality_targets.py",
        "v0.6-beta2-quality-targets.json",
    ):
        assert token in doc_text, token


def _load_quality_targets_module():
    spec = importlib.util.spec_from_file_location("forge_quality_targets", QUALITY_TARGETS_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_quality_target_tracker_boundaries_are_falsifiable() -> None:
    # contract: V6B2-C5
    mod = _load_quality_targets_module()
    assert (mod.FILE_SIZE_TARGET_MIN, mod.FILE_SIZE_TARGET_MAX) == (300, 600)
    assert mod.HARD_REDLINE_LINES == 2000
    assert mod.REVIEW_LATENCY_TARGET_SECONDS == 35.0
    assert mod.classify_line_counts([299, 300, 600, 601, 601]) == {
        "in_target_band": 2,
        "below_target": 1,
        "above_target": 2,
        "total_files": 5,
    }
    assert mod.compute_review_latency([10.0, 20.0, 30.0]) == {
        "samples": 3,
        "median_seconds": 20.0,
        "target_seconds": 35.0,
        "target_met": True,
    }
    over = mod.compute_review_latency([10.0, 36.0, 100.0])
    assert over["median_seconds"] == 36.0 and over["target_met"] is False
    assert mod.compute_review_latency([]) == {
        "samples": 0,
        "median_seconds": None,
        "target_seconds": 35.0,
        "target_met": None,
    }
    baseline = {
        "schema_version": 1,
        "goal_id": "V6B2",
        "targets": {
            "file_size_target_lines": [300, 600],
            "file_size_hard_redline_lines": 2000,
            "review_latency_target_seconds": 35.0,
            "enforcement": "optimization_target_not_mechanical_gate",
        },
        "observed": {
            "src_file_count": 1,
            "runtime_file_count": 1,
            "file_size_distribution": {
                "in_target_band": 1,
                "below_target": 0,
                "above_target": 0,
                "total_files": 1,
            },
            "max_src_lines": 400,
            "max_runtime_lines": 400,
            "review_latency": {
                "samples": 1,
                "median_seconds": 20.0,
                "target_seconds": 35.0,
                "target_met": True,
            },
        },
    }
    assert mod.compare_with_baseline(baseline, baseline) == []
    distribution_drift = json.loads(json.dumps(baseline))
    distribution_drift["observed"]["file_size_distribution"]["above_target"] = 1
    assert mod.compare_with_baseline(baseline, distribution_drift) != []
    threshold_drift = json.loads(json.dumps(baseline))
    threshold_drift["targets"]["review_latency_target_seconds"] = 350.0
    assert mod.compare_with_baseline(baseline, threshold_drift) != []
    dishonest_claim = json.loads(json.dumps(baseline))
    dishonest_claim["observed"]["review_latency"]["target_met"] = False
    assert mod.compare_with_baseline(baseline, dishonest_claim) != []


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c5_release_version_prerelease_closure_and_zero_third_party_deps() -> None:
    # contract: V6B2-C5
    version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert version == "0.6.0-beta.2"
    tag = f"v{version}"
    pep440_version = "0.6.0b2"
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [0.6.0-beta.2] - 2027-01-02" in changelog
    assert "[0.6.0-beta.2]: https://github.com/agateon/forge/compare/v0.6.0-beta.1...v0.6.0-beta.2" in changelog
    assert "[Unreleased]: https://github.com/agateon/forge/compare/v0.6.0-beta.2...HEAD" in changelog

    show = _run([sys.executable, "scripts/bump_version.py", "show"], cwd=REPO_ROOT)
    assert show.returncode == 0, show.stdout + show.stderr
    assert f"version={version}" in show.stdout
    assert f"tag={tag}" in show.stdout
    assert f"pep440={pep440_version}" in show.stdout
    assert "prerelease=true" in show.stdout
    check = _run([sys.executable, "scripts/bump_version.py", "check", "--tag", "v0.6.0-beta.2"], cwd=REPO_ROOT)
    assert check.returncode == 0, check.stdout + check.stderr
    notes = _run([sys.executable, "scripts/bump_version.py", "notes", "0.6.0-beta.2"], cwd=REPO_ROOT)
    assert notes.returncode == 0 and "### Added" in notes.stdout, notes.stdout + notes.stderr

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject.get("project", {})
    assert project.get("dependencies") == []
    assert project.get("requires-python") == ">=3.11"
    assert pyproject.get("tool", {}).get("setuptools", {}).get("dynamic", {}).get("version") == {"file": "VERSION"}
    scanned = sorted((REPO_ROOT / "src" / "agateon_forge").rglob("*.py")) + sorted(
        (REPO_ROOT / "runtime" / "scripts").rglob("*.py")
    )
    for py_file in scanned:
        assert not py_file.is_dir()
        text = py_file.read_text(encoding="utf-8", errors="replace")
        assert "import sqlite3" not in text and "from sqlite3" not in text, py_file

    ci_thin = (REPO_ROOT / "templates" / ".github" / "workflows" / "ci-thin.yml").read_text(encoding="utf-8")
    assert tag in ci_thin and "v0.6.0-beta.1" not in ci_thin
    for rel in ("README.md", "README.zh-CN.md", "docs/ADOPTION-GUIDE.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert tag in text and pep440_version in text, rel
        assert "v0.6.0-beta.1" not in text and "0.6.0b1" not in text, rel

    # Pre-release authorization under RELEASE_POLICY closure ordering.
    policy = (REPO_ROOT / "RELEASE_POLICY.md").read_text(encoding="utf-8")
    assert "Pre-Releases (`alpha` / `beta` / `rc`)" in policy
    assert "MUST NEVER claim formal acceptance completion" in policy
    assert "prematurely close/archive a Goal" in policy
    closure = policy.split("closure in this exact order:", 1)[1]
    ordered_steps = [
        '**Quality acceptance**: `T999` PASS with `RELEASE.json` `"verdict": "PASS"`',
        "**`main` integration (`--no-archive`)**",
        "**Actual release verification**",
        "**Final trusted archive**",
    ]
    positions = [closure.find(step) for step in ordered_steps]
    assert all(position >= 0 for position in positions), positions
    assert positions == sorted(positions), positions
    assert "only after live release verification succeeds" in closure
