"""Unit tests for Goal W532-C2 & W532-C3: unified `forge` CLI, Thin-Repo default install,
and startup `forge_version` compatibility enforcement.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agateon_forge import __version__, cli


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Forge Test"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True, capture_output=True)


def test_version_skill_protocol_and_setup_host(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # contract: W532-C2
    assert cli.main(["--version"]) == 0
    assert f"agateon-forge {__version__}" in capsys.readouterr().out

    assert cli.main(["skill", "--json"]) == 0
    skill_payload = json.loads(capsys.readouterr().out)
    assert skill_payload["ok"] is True
    assert skill_payload["bytes"] > 1000
    assert "autodev-protocol" in skill_payload["path"]

    assert cli.main(["protocol", "--list", "--json"]) == 0
    topics_payload = json.loads(capsys.readouterr().out)
    assert "protocol" in topics_payload["topics"]
    assert "release-acceptance" in topics_payload["topics"]

    assert cli.main(["protocol", "--topic", "release-acceptance", "--path"]) == 0
    assert "RELEASE-ACCEPTANCE.md" in capsys.readouterr().out

    assert cli.main(["protocol", "--topic", "does-not-exist", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False

    fake_home = tmp_path / "home"
    assert cli.main(["setup-host", "--home", str(fake_home), "--json"]) == 0
    sh_payload = json.loads(capsys.readouterr().out)
    assert sh_payload["ok"] is True
    assert len(sh_payload["installed_skills"]) == 2
    assert (fake_home / ".claude" / "skills" / "autodev-protocol" / "SKILL.md").is_file()
    assert (fake_home / ".codex" / "skills" / "autodev-protocol" / "SKILL.md").is_file()


def test_thin_install_is_default_and_runs_proto_and_hygiene_without_scripts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "thin_host"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "README.md").write_text("# Thin Host\n", encoding="utf-8")

    # contract: W532-C3
    rc = cli.main(["install", "--repo-root", str(repo), "--json"])
    assert rc == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is True
    assert receipt["mode"] == "thin"
    assert receipt["install_mode"] == "thin"
    assert receipt["installed_assets_count"] == 0

    # Zero scripts vendored into host repo
    assert not (repo / ".agents" / "scripts").exists()
    assert not (repo / ".agents" / "PROTOCOL.md").exists()
    assert not (repo / ".agents" / "skills").exists()

    # Project data files created cleanly
    cfg = json.loads((repo / ".agents" / "config.json").read_text(encoding="utf-8"))
    assert cfg["install_mode"] == "thin"
    assert cfg["forge_version"] == __version__
    assert (repo / ".agents" / "coordination.json").is_file()
    assert (repo / ".agents" / "PLAYBOOK.md").is_file()
    assert "forge project-decide --json" in (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "forge skill" in (repo / "CLAUDE.md").read_text(encoding="utf-8")

    # Unified CLI subcommands operate directly on Thin-Repo without any vendored scripts
    assert cli.main(["proto", "--repo-root", str(repo), "check"]) == 0
    capsys.readouterr()
    assert cli.main(["--repo-root", str(repo), "hygiene"]) == 0
    capsys.readouterr()
    assert cli.main(["doctor", "--repo-root", str(repo), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True
    assert doc["install_mode"] == "thin"
    assert doc["vendored_files_count"] == 0


def test_vendored_install_and_vendor_command_preserve_airgapped_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "vendored_host"
    repo.mkdir()
    _init_git_repo(repo)

    rc = cli.main(["install", "--mode", "vendored", "--repo-root", str(repo), "--json"])
    assert rc == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is True
    assert receipt["install_mode"] == "vendored"
    assert receipt["installed_assets_count"] > 20
    assert (repo / ".agents" / "scripts" / "proto.py").is_file()
    assert (repo / ".agents" / "scripts" / "forge_lib" / "schema_compat.py").is_file()
    cfg = json.loads((repo / ".agents" / "config.json").read_text(encoding="utf-8"))
    assert cfg["install_mode"] == "vendored"


def test_startup_forge_version_compat_guard_fail_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "version_guard_host"
    repo.mkdir()
    _init_git_repo(repo)
    assert cli.main(["install", "--repo-root", str(repo), "--json"]) == 0
    capsys.readouterr()

    # Require a newer version than current CLI -> fail-closed rc=2
    cfg_path = repo / ".agents" / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["forge_version"] = "0.99.0"
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    rc = cli.main(["proto", "--repo-root", str(repo), "status", "--json"])
    assert rc == 2
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert err["error"] == "forge_version_incompatible"
    assert "0.99.0" in err["reason"]

    # Major mismatch -> fail-closed rc=2
    cfg["forge_version"] = "1.0.0"
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    rc_major = cli.main(["--repo-root", str(repo), "hygiene"])
    assert rc_major == 2
    assert "Major version mismatch" in capsys.readouterr().err

    # Doctor & upgrade still run so user can diagnose/fix
    rc_doc = cli.main(["doctor", "--repo-root", str(repo), "--json"])
    assert rc_doc == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["version_compat"]["ok"] is False

    # Escape hatch FORGE_SKIP_VERSION_CHECK=1 bypasses guard
    monkeypatch.setenv("FORGE_SKIP_VERSION_CHECK", "1")
    assert cli.main(["proto", "--repo-root", str(repo), "check"]) == 0
    capsys.readouterr()


def test_w532_c4_thin_repo_ci_gate_and_template() -> None:
    # contract: W532-C4
    gate_yml = (REPO_ROOT / ".github" / "workflows" / "protocol-gate.yml").read_text(encoding="utf-8")
    assert "use_packaged_cli:" in gate_yml
    assert "forge proto" in gate_yml
    assert "forge hygiene" in gate_yml
    assert "agateon/forge" in gate_yml
    ci_thin = (REPO_ROOT / "templates" / ".github" / "workflows" / "ci-thin.yml").read_text(encoding="utf-8")
    assert "protocol-gate.yml@" in ci_thin
    assert "use_packaged_cli: true" in ci_thin


def test_w532_c5_runtime_and_controller_in_sync_and_skill_within_budget() -> None:
    # contract: W532-C5
    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    assert any(a.get("src") == "runtime/scripts/forge_lib/schema_compat.py" for a in manifest["runtime_assets"])
    skill_bytes = len((REPO_ROOT / "runtime" / "skills" / "autodev-protocol" / "SKILL.md").read_bytes())
    assert skill_bytes <= 12089


def test_w532_thin_repo_probe_capabilities_and_autonomous_loop_dry_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression for 0jjs7w Finding #2: Thin-Repo probe_capabilities & real autonomous loop/dispatch."""
    scripts_dir = str(REPO_ROOT / "runtime" / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from forge_lib import config_policy

    repo = tmp_path / "thin_auto_host"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "README.md").write_text("# Thin Auto\n", encoding="utf-8")
    assert cli.main(["install", "--repo-root", str(repo), "--json"]) == 0
    capsys.readouterr()
    assert not (repo / ".agents" / "scripts").exists()

    # Controlled external-tool simulation with `forge`, `git`, `codex`, `crontab` present
    sim_bins = {"git": "/usr/bin/git", "codex": "/usr/bin/codex", "crontab": "/usr/bin/crontab", "forge": "/usr/bin/forge"}
    probe = config_policy.probe_capabilities(repo, check_remote=False, which_fn=lambda name: sim_bins.get(name))
    assert probe["forge_protocol_ready"] is True
    assert probe["highest_supported_tier"] == "tier_2"
    assert "forge-loop.py|forge-loop.sh" not in probe["missing_capabilities"]

    # Real Thin-Repo autonomous entrypoint (`project-decide --json` + `forge loop --once --dry-run`)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init thin repo"], cwd=repo, check=True, capture_output=True)
    assert cli.main(["proto", "--repo-root", str(repo), "project-decide", "--json"]) == 0
    decide_out = json.loads(capsys.readouterr().out)
    assert "next_action" in decide_out
    assert ".agents/scripts/proto.py" not in json.dumps(decide_out.get("next_action", {}))

    rc_loop = cli.main(["--repo-root", str(repo), "loop", "--once", "--dry-run"])
    assert rc_loop == 0
    capsys.readouterr()


def test_w532_thin_ci_split_privilege_trusted_delivery_parity(tmp_path: Path) -> None:
    """Regression for 0jjs7w Finding #3 & xbxwod: Thin CI pins called workflow identity and syncs gate/seal/writeback refs."""
    gate_yml = (REPO_ROOT / ".github" / "workflows" / "protocol-gate.yml").read_text(encoding="utf-8")
    assert "CONNECTOR_CMD=forge connector" in gate_yml
    assert "Prepare Connector claim" in gate_yml
    assert "Verify Connector work candidate" in gate_yml
    assert "WORKFLOW_REF: ${{ job.workflow_ref }}" in gate_yml
    assert "WORKFLOW_SHA: ${{ job.workflow_sha }}" in gate_yml
    assert "${{ github.workflow_ref }}" not in gate_yml

    ci_thin = (REPO_ROOT / "templates" / ".github" / "workflows" / "ci-thin.yml").read_text(encoding="utf-8")
    ver_tag = f"v{(REPO_ROOT / 'VERSION').read_text(encoding='utf-8').strip()}"
    for required_token in (
        "forge/connector/claim/**",
        "forge/connector/work/**",
        "workflow_call:",
        "candidate_sha:",
        "project-tests:",
        "connector-seal:",
        "trusted-tx-writeback:",
        f"FORGE_REF: {ver_tag}",
        f"forge_ref: {ver_tag}",
        f"protocol-gate.yml@{ver_tag}",
        "forge connector seal",
        "forge connector apply-cas",
    ):
        assert required_token in ci_thin, f"Missing {required_token!r} in templates/.github/workflows/ci-thin.yml"

    # Replay the exact ref-resolution shell logic against a caller Connector work branch
    # to confirm job.workflow_ref (never caller github.workflow_ref) determines forge_ref.
    out_file = tmp_path / "github_output.txt"
    env_file = tmp_path / "github_env.txt"
    script = """
    set -eu
    FORCE_PACKAGED=true
    INPUT_FORGE_REF=""
    WORKFLOW_REF="agateon/forge/.github/workflows/protocol-gate.yml@refs/tags/v0.6.0-alpha.2"
    WORKFLOW_SHA="2a014dd3109543fd0980324f76d9ee65b4a3239f"
    GITHUB_OUTPUT="$1"
    GITHUB_ENV="$2"
    if [ "$FORCE_PACKAGED" = "true" ] || [ ! -f .agents/scripts/proto.py ]; then
      RESOLVED_REF="$INPUT_FORGE_REF"
      if [ -z "$RESOLVED_REF" ]; then
        case "$WORKFLOW_REF" in
          *@*)
            RESOLVED_REF="${WORKFLOW_REF##*@}"
            RESOLVED_REF="${RESOLVED_REF#refs/tags/}"
            RESOLVED_REF="${RESOLVED_REF#refs/heads/}"
            ;;
        esac
      fi
      if [ -z "$RESOLVED_REF" ]; then
        RESOLVED_REF="$WORKFLOW_SHA"
      fi
      echo "forge_ref=${RESOLVED_REF}" >> "$GITHUB_OUTPUT"
    fi
    """
    res = subprocess.run(
        ["bash", "-c", script, "bash", str(out_file), str(env_file)],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert "forge_ref=v0.6.0-alpha.2" in out_file.read_text(encoding="utf-8").splitlines()
