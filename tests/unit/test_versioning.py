"""Unit tests for Agateon Forge SemVer VERSION, CHANGELOG.md, and bump_version.py."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUMP_SCRIPT = REPO_ROOT / "scripts" / "bump_version.py"


def _run_bump(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BUMP_SCRIPT), "--repo-root", str(repo_root), *args],
        capture_output=True,
        text=True,
    )


def test_repo_version_and_changelog_are_valid() -> None:
    res = _run_bump(REPO_ROOT, "check")
    assert res.returncode == 0, res.stderr
    ver = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    tag_res = _run_bump(REPO_ROOT, "check", "--tag", f"v{ver}")
    assert tag_res.returncode == 0, tag_res.stderr
    notes_res = _run_bump(REPO_ROOT, "notes", ver)
    assert notes_res.returncode == 0, notes_res.stderr
    assert "### Added" in notes_res.stdout


def test_check_rejects_mismatched_tag_and_missing_changelog_entry(tmp_path: Path) -> None:
    shutil.copy(REPO_ROOT / "VERSION", tmp_path / "VERSION")
    shutil.copy(REPO_ROOT / "CHANGELOG.md", tmp_path / "CHANGELOG.md")

    bad_tag = _run_bump(tmp_path, "check", "--tag", "v9.9.9")
    assert bad_tag.returncode != 0
    assert "does not match" in bad_tag.stderr

    (tmp_path / "VERSION").write_text("0.2.0\n", encoding="utf-8")
    mismatch = _run_bump(tmp_path, "check")
    assert mismatch.returncode != 0
    assert "missing '## [0.2.0]" in mismatch.stderr


def test_bump_requires_unreleased_notes_and_promotes_cleanly(tmp_path: Path) -> None:
    shutil.copy(REPO_ROOT / "VERSION", tmp_path / "VERSION")
    shutil.copy(REPO_ROOT / "CHANGELOG.md", tmp_path / "CHANGELOG.md")

    # Empty [Unreleased] should be rejected by default
    empty_res = _run_bump(tmp_path, "bump", "patch", "--date", "2026-12-09")
    assert empty_res.returncode != 0
    assert "has no entries" in empty_res.stderr

    # Add an unreleased entry and verify dry-run does not modify files
    cl = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    cl = cl.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n- Fix edge case in CLI.\n", 1)
    (tmp_path / "CHANGELOG.md").write_text(cl, encoding="utf-8")

    dry = _run_bump(tmp_path, "bump", "minor", "--date", "2026-12-09", "--dry-run")
    assert dry.returncode == 0, dry.stderr
    assert (tmp_path / "VERSION").read_text(encoding="utf-8").strip() == "0.1.0"

    # Real bump promotes [Unreleased] into [0.2.0] and updates compare links
    bumped = _run_bump(tmp_path, "bump", "minor", "--date", "2026-12-09")
    assert bumped.returncode == 0, bumped.stderr
    assert (tmp_path / "VERSION").read_text(encoding="utf-8").strip() == "0.2.0"

    updated_cl = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]\n\n## [0.2.0] - 2026-12-09" in updated_cl
    assert "[Unreleased]: https://github.com/agateon/forge/compare/v0.2.0...HEAD" in updated_cl
    assert "[0.2.0]: https://github.com/agateon/forge/compare/v0.1.0...v0.2.0" in updated_cl

    # Post-bump check must pass
    check_after = _run_bump(tmp_path, "check", "--tag", "v0.2.0")
    assert check_after.returncode == 0, check_after.stderr
