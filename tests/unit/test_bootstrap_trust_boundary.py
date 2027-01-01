"""Bootstrap trust-boundary and self-hosting separation tests (F3-C6).

Verifies:
1. Root `.agents/` controller assets match `.agents/controller-version.json` SHA-256 digests.
2. `runtime/manifest.json` stays aligned with `runtime/` files and `templates/install.sh`.
3. Ordinary leased candidate turns CANNOT modify root `.agents/` controller files,
   `.agents/config.json`, or `.github/workflows/**` (enforced by stable `proto.py verify-diff`).
4. Ordinary leased candidate turns CAN modify `runtime/**` within their task `write_scope`.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


# contract: F1-C6
# contract: F3-C6
def test_controller_identity_matches_root_agents_assets() -> None:
    ident_path = REPO_ROOT / ".agents" / "controller-version.json"
    assert ident_path.is_file(), "Missing .agents/controller-version.json"
    ident = json.loads(ident_path.read_text(encoding="utf-8"))
    assert ident["schema_version"] == 1
    assert ident["controller_version"]
    assert len(ident["controller_sha"]) == 40
    assert ident["assets"], "controller-version.json must list generic controller assets"
    for rel, expected_sha in ident["assets"].items():
        p = REPO_ROOT / rel
        assert p.is_file(), f"Missing controller asset {rel}"
        actual_sha = hashlib.sha256(p.read_bytes()).hexdigest()
        assert actual_sha == expected_sha, f"Controller asset {rel} drifted from controller-version.json"


# contract: F1-C6
# contract: F3-C6
def test_runtime_manifest_matches_runtime_tree_and_installer() -> None:
    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 1
    install_text = (REPO_ROOT / "templates" / "install.sh").read_text(encoding="utf-8")
    assert "runtime/manifest.json" in install_text, "templates/install.sh must consume runtime/manifest.json"

    manifest_srcs = set()
    for item in manifest["runtime_assets"]:
        src = item["src"]
        dst = item["dst"]
        assert src.startswith("runtime/"), f"Runtime manifest src must live under runtime/: {src}"
        assert dst.startswith(".agents/"), f"Runtime manifest dst must target .agents/: {dst}"
        assert (REPO_ROOT / src).is_file(), f"Missing runtime asset declared in manifest: {src}"
        manifest_srcs.add(src)

    for item in manifest.get("init_templates", []):
        assert (REPO_ROOT / item["src"]).is_file(), f"Missing init template declared in manifest: {item['src']}"
    for group in ("with_ci", "with_auto_pr"):
        for item in manifest.get("optional_ci_templates", {}).get(group, []):
            assert (REPO_ROOT / item["src"]).is_file(), f"Missing optional CI template declared in manifest: {item['src']}"

    # Ensure no stray unmapped files exist in runtime/ (except manifest.json itself)
    actual_runtime_files = {
        str(p.relative_to(REPO_ROOT).as_posix())
        for p in (REPO_ROOT / "runtime").rglob("*")
        if p.is_file() and p.name != "manifest.json" and "__pycache__" not in p.parts
    }
    assert actual_runtime_files == manifest_srcs


# contract: F1-C6
# contract: F3-C6
def test_ordinary_candidate_turn_cannot_tamper_root_controller_or_ci(tmp_path: Path) -> None:
    """Negative + positive test proving stable v0.2.2 verify-diff blocks root .agents/ & CI edits."""
    repo = tmp_path / "forge-selfhost"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "dev/auto-dev", str(repo)], check=True, capture_output=True)
    _git(repo, "config", "user.name", "worker")
    _git(repo, "config", "user.email", "worker@example.com")

    # Install stable controller into repo/.agents and candidate product into repo/runtime
    shutil.copytree(REPO_ROOT / ".agents", repo / ".agents")
    shutil.copytree(REPO_ROOT / "runtime", repo / "runtime")
    (repo / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / ".github/workflows/ci.yml", repo / ".github/workflows/ci.yml")

    # Clean copied live-Goal state (both unified and legacy) so the minimal dummy Goal F1 is isolated
    for unified_path in (repo / ".agents/coordination.json",):
        if unified_path.exists():
            unified_path.unlink()
    if (repo / ".agents/goals").exists():
        shutil.rmtree(repo / ".agents/goals")
    (repo / ".agents/current").mkdir(parents=True, exist_ok=True)
    for stale_name in ("ACCEPTANCE.json", "RELEASE.json"):
        stale_file = repo / ".agents/current" / stale_name
        if stale_file.exists():
            stale_file.unlink()
    stale_ev = repo / ".agents/current/evidence"
    if stale_ev.exists():
        shutil.rmtree(stale_ev)

    # Set up active Goal F1 with task T101 scoped to runtime/**
    (repo / ".agents/current/GOAL.md").write_text("# Goal F1\n- F1-C1 [P1] runtime change\n", encoding="utf-8")
    (repo / ".agents/current/TASKS.yaml").write_text(
        "goal_id: F1\n"
        "tasks:\n"
        "  - id: T101\n"
        "    title: Update candidate runtime\n"
        "    phase: P1\n"
        "    status: TODO\n"
        "    depends_on: []\n"
        "    write_scope: [runtime/**]\n"
        "    verify_cmd: python3 -c 'print(1)'\n"
        "    fail_count: 0\n"
        "    review_rounds: 0\n"
        "    last_error: null\n",
        encoding="utf-8",
    )
    (repo / ".agents/lock.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "status": "unlocked",
                "owner": None,
                "task_id": None,
                "fencing_token": 1,
                "acquired_at": None,
                "heartbeat_at": None,
                "expire_at": None,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (repo / ".agents/current/PROGRESS.jsonl").write_text(
        json.dumps(
            {
                "ts": "2026-12-10T00:00:00Z",
                "node": "boot",
                "epoch": 1,
                "task_id": "T000",
                "action": "bootstrap",
                "commit": "init",
                "verify_exit": 0,
                "summary": "init",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "bootstrap base")

    # Acquire lease via stable controller
    subprocess.run(
        ["python3", ".agents/scripts/proto.py", "lock", "--owner", "worker-1"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    _git(repo, "add", ".agents/lock.json")
    _git(repo, "commit", "-m", "claim T101")
    claim_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

    # Helper to prepare valid T101 -> REVIEW_PENDING transition
    def _mark_review_pending() -> None:
        ty = (repo / ".agents/current/TASKS.yaml").read_text(encoding="utf-8")
        (repo / ".agents/current/TASKS.yaml").write_text(ty.replace("status: TODO", "status: REVIEW_PENDING"), encoding="utf-8")
        with (repo / ".agents/current/PROGRESS.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "ts": "2026-12-10T00:05:00Z",
                        "node": "worker-1",
                        "epoch": 2,
                        "task_id": "T101",
                        "action": "implement",
                        "commit": claim_sha,
                        "verify_exit": 0,
                        "summary": "edited",
                    }
                )
                + "\n"
            )

    # Positive check: editing runtime/PROTOCOL.md passes stable verify-diff
    _mark_review_pending()
    (repo / "runtime/PROTOCOL.md").write_text(
        (repo / "runtime/PROTOCOL.md").read_text(encoding="utf-8") + "\n<!-- candidate edit -->\n",
        encoding="utf-8",
    )
    ok_res = subprocess.run(
        ["python3", ".agents/scripts/proto.py", "verify-diff", "--base-ref", claim_sha, "--task", "T101", "--strict-scope"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert ok_res.returncode == 0, f"Expected runtime edit to pass verify-diff:\n{ok_res.stdout}\n{ok_res.stderr}"

    # Negative checks: tampering with root .agents/scripts/proto.py, .agents/config.json, or .github/workflows/ci.yml MUST FAIL
    for forbidden_rel in [
        ".agents/scripts/proto.py",
        ".agents/PROTOCOL.md",
        ".agents/config.json",
        ".github/workflows/ci.yml",
    ]:
        target_p = repo / forbidden_rel
        orig = target_p.read_text(encoding="utf-8")
        try:
            if forbidden_rel.endswith(".json"):
                data = json.loads(orig)
                data["project_name"] = "Tampered"
                target_p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            else:
                target_p.write_text(orig + "\n# tamper\n", encoding="utf-8")
            bad_res = subprocess.run(
                ["python3", ".agents/scripts/proto.py", "verify-diff", "--base-ref", claim_sha, "--task", "T101", "--strict-scope"],
                cwd=repo,
                capture_output=True,
                text=True,
            )
            assert bad_res.returncode != 0, f"Expected tamper of {forbidden_rel} to be blocked!"
            assert forbidden_rel in (bad_res.stdout + bad_res.stderr)
        finally:
            target_p.write_text(orig, encoding="utf-8")
