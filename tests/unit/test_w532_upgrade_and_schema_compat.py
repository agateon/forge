"""Unit tests for Goal W532-C3: schema_compat lazy normalization, archive untouched exemption,
and ownership-verified `forge upgrade [--to-thin] [--dry-run]` migration.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
SCRIPTS_DIR = REPO_ROOT / "runtime" / "scripts"
for _p in (str(SRC_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agateon_forge import cli
from forge_lib import config_policy, schema_compat


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Forge Test"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True, capture_output=True)


def test_schema_compat_semver_and_pep440_parsing_and_ordering() -> None:
    # contract: W532-C3
    assert schema_compat.parse_version("0.6.0-alpha.1") == (0, 6, 0, "alpha", 1)
    assert schema_compat.parse_version("0.6.0a1") == (0, 6, 0, "alpha", 1)
    assert schema_compat.parse_version("v0.6.0-beta.2") == (0, 6, 0, "beta", 2)
    assert schema_compat.parse_version("0.6.0rc1") == (0, 6, 0, "rc", 1)
    assert schema_compat.format_canonical_semver("0.6.0a1") == "0.6.0-alpha.1"

    ordered = [
        "0.5.28",
        "0.6.0-alpha.1",
        "0.6.0-alpha.2",
        "0.6.0-beta.1",
        "0.6.0-rc.1",
        "0.6.0",
        "1.0.0",
    ]
    keys = [schema_compat.version_sort_key(v) for v in ordered]
    assert keys == sorted(keys)

    # PEP 440 CLI vs SemVer project requirement
    assert schema_compat.check_forge_version_compat("0.6.0a1", "0.6.0-alpha.1")["ok"] is True
    assert schema_compat.check_forge_version_compat("0.6.0-alpha.1", "0.6.0-alpha.2")["ok"] is False
    assert schema_compat.check_forge_version_compat("0.6.0", "0.6.0-rc.1")["ok"] is True
    assert schema_compat.check_forge_version_compat("1.0.0", "0.6.0")["ok"] is False


def test_schema_compat_lazy_config_and_archive_exemption(tmp_path: Path) -> None:
    # Old v0.5 config missing install_mode and forge_version loads cleanly without writing disk
    cfg_dir = tmp_path / ".agents"
    cfg_dir.mkdir(parents=True)
    cfg_path = cfg_dir / "config.json"
    old_raw = '{"project_name": "LegacyApp", "default_branch": "main"}\n'
    cfg_path.write_text(old_raw, encoding="utf-8")

    loaded = config_policy.load_config(tmp_path)
    assert loaded["project_name"] == "LegacyApp"
    assert loaded["schema_version"] == 1
    assert cfg_path.read_text(encoding="utf-8") == old_raw  # never mutated on read

    assert schema_compat.is_archived_path(".agents/archive/W500/GOAL.md") is True
    assert schema_compat.is_archived_path(".agents/goals/W532/GOAL.md") is False


def test_upgrade_to_thin_dry_run_and_lossless_migration(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "migrate_host"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "AGENTS.md").write_text("# My Repo Rules\nKeep custom header.\n", encoding="utf-8")

    # 1. Start from a full vendored installation
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(repo), "--json"]) == 0
    capsys.readouterr()

    # Add project data, archived goal, user-owned custom file, and CI workflow ref
    goal_file = repo / ".agents" / "goals" / "G1" / "GOAL.md"
    goal_file.parent.mkdir(parents=True, exist_ok=True)
    goal_file.write_text("# Goal G1\n", encoding="utf-8")

    archive_file = repo / ".agents" / "archive" / "G0" / "GOAL.md"
    archive_file.parent.mkdir(parents=True, exist_ok=True)
    archive_bytes = b"# Historical Goal G0 (must remain untouched)\n"
    archive_file.write_bytes(archive_bytes)

    custom_file = repo / ".agents" / "custom-user-note.md"
    custom_file.write_text("User owned file\n", encoding="utf-8")

    ci_yml = repo / ".github" / "workflows" / "ci.yml"
    ci_yml.parent.mkdir(parents=True, exist_ok=True)
    ci_yml.write_text(
        "jobs:\n  gate:\n    uses: agateon/forge/.github/workflows/protocol-gate.yml@v0.5.28\n",
        encoding="utf-8",
    )

    # 2. Dry-run must not delete or modify anything
    rc_dry = cli.main(
        ["upgrade", "--to", "0.6.0-alpha.1", "--to-thin", "--dry-run", "--repo-root", str(repo), "--json"]
    )
    assert rc_dry == 0
    dry_receipt = json.loads(capsys.readouterr().out)
    assert dry_receipt["dry_run"] is True
    assert dry_receipt["removed_files_count"] > 20
    assert (repo / ".agents" / "scripts" / "proto.py").is_file()
    assert "@v0.5.28" in ci_yml.read_text(encoding="utf-8")

    # 3. Execute real --to-thin migration
    rc_real = cli.main(
        ["upgrade", "--to", "0.6.0-alpha.1", "--to-thin", "--repo-root", str(repo), "--json"]
    )
    assert rc_real == 0
    real_receipt = json.loads(capsys.readouterr().out)
    assert real_receipt["ok"] is True
    assert real_receipt["previous_mode"] == "vendored"
    assert real_receipt["target_mode"] == "thin"
    assert real_receipt["target_version"] == "0.6.0-alpha.1"
    assert real_receipt["removed_files_count"] > 20

    # Managed scripts & metadata removed
    assert not (repo / ".agents" / "scripts").exists()
    assert not (repo / ".agents" / "forge-install.json").exists()
    assert not (repo / ".agents" / "controller-version.json").exists()
    assert not (repo / ".claude" / "skills" / "autodev-protocol" / "SKILL.md").exists()

    # All project data, archive, and user custom files preserved untouched
    assert goal_file.read_text(encoding="utf-8") == "# Goal G1\n"
    assert archive_file.read_bytes() == archive_bytes
    assert custom_file.read_text(encoding="utf-8") == "User owned file\n"
    assert (repo / ".agents" / "PLAYBOOK.md").is_file()
    assert (repo / ".agents" / "coordination.json").is_file()

    # Config, AGENTS.md pointer block, and CI ref updated
    cfg = json.loads((repo / ".agents" / "config.json").read_text(encoding="utf-8"))
    assert cfg["install_mode"] == "thin"
    assert cfg["forge_version"] == "0.6.0-alpha.1"
    agents_md = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "Keep custom header." in agents_md
    assert "forge project-decide --json" in agents_md
    assert "@v0.6.0-alpha.1" in ci_yml.read_text(encoding="utf-8")

    # 4. Subsequent thin -> thin upgrade is a minimal 2-file update
    rc_bump = cli.main(["upgrade", "--to", "0.6.0-alpha.2", "--repo-root", str(repo), "--json"])
    assert rc_bump == 0
    bump_receipt = json.loads(capsys.readouterr().out)
    assert bump_receipt["removed_files_count"] == 0
    assert set(bump_receipt["updated_files"]) == {".agents/config.json", ".github/workflows/ci.yml"}
    assert "@v0.6.0-alpha.2" in ci_yml.read_text(encoding="utf-8")


def test_upgrade_to_thin_refuses_silently_deleting_unverified_or_modified_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Regression for 0jjs7w Finding #1: custom/modified managed path must fail-closed, never silently deleted."""
    repo = tmp_path / "custom_proto_host"
    repo.mkdir()
    _init_git_repo(repo)
    assert cli.main(["install", "--repo-root", str(repo), "--json"]) == 0
    capsys.readouterr()

    # Create a custom project-modified .agents/scripts/proto.py (no matching install digest)
    custom_proto = repo / ".agents" / "scripts" / "proto.py"
    custom_proto.parent.mkdir(parents=True, exist_ok=True)
    custom_body = "# custom project script - MUST NOT BE DELETED\nprint('custom')\n"
    custom_proto.write_text(custom_body, encoding="utf-8")

    # Default --to-thin MUST fail-closed (rc=2) and keep custom_proto intact
    rc = cli.main(["upgrade", "--to-thin", "--repo-root", str(repo), "--json"])
    assert rc == 2
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert err["error"] == "unverified_or_modified_managed_files"
    assert ".agents/scripts/proto.py" in err["unverified_or_modified_files"]
    assert custom_proto.is_file()
    assert custom_proto.read_text(encoding="utf-8") == custom_body

    # Explicit --force-remove-modified succeeds AND saves a recoverable backup snapshot
    backup_dir = tmp_path / "recovery_backup"
    rc_force = cli.main([
        "upgrade", "--to-thin", "--force-remove-modified",
        "--backup-dir", str(backup_dir), "--repo-root", str(repo), "--json",
    ])
    assert rc_force == 0
    ok_res = json.loads(capsys.readouterr().out)
    assert ok_res["ok"] is True
    assert ok_res["backup_dir"] == str(backup_dir.resolve())
    assert (backup_dir / ".agents" / "scripts" / "proto.py").read_text(encoding="utf-8") == custom_body
