"""Unit tests for Agateon Forge SemVer VERSION, CHANGELOG.md, and bump_version.py."""

from __future__ import annotations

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


def _write_fixture_repo(root: Path, version: str = "1.2.3", unreleased: str = "") -> None:
    """Create a self-contained synthetic VERSION + CHANGELOG.md fixture."""
    (root / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    unrel_block = f"\n{unreleased.strip()}\n" if unreleased.strip() else ""
    changelog = (
        "# Changelog\n\n"
        "## [Unreleased]\n"
        f"{unrel_block}\n"
        f"## [{version}] - 2026-01-01\n\n"
        "### Changed\n"
        "- Baseline fixture entry.\n\n"
        f"[Unreleased]: https://github.com/agateon/forge/compare/v{version}...HEAD\n"
        f"[{version}]: https://github.com/agateon/forge/releases/tag/v{version}\n"
    )
    (root / "CHANGELOG.md").write_text(changelog, encoding="utf-8")


def test_repo_version_and_changelog_are_valid() -> None:
    """Version-agnostic check against live repository VERSION and CHANGELOG.md."""
    res = _run_bump(REPO_ROOT, "check")
    assert res.returncode == 0, res.stderr

    ver = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    tag_res = _run_bump(REPO_ROOT, "check", "--tag", f"v{ver}")
    assert tag_res.returncode == 0, tag_res.stderr

    notes_res = _run_bump(REPO_ROOT, "notes", ver)
    assert notes_res.returncode == 0, notes_res.stderr
    notes = notes_res.stdout.strip()
    assert notes, f"Expected non-empty release notes for {ver}"
    assert "### " in notes, f"Expected Keep a Changelog subsection heading in release notes for {ver}"


def test_check_rejects_mismatched_tag_and_missing_changelog_entry(tmp_path: Path) -> None:
    _write_fixture_repo(tmp_path, version="1.2.3")

    bad_tag = _run_bump(tmp_path, "check", "--tag", "v9.9.9")
    assert bad_tag.returncode != 0
    assert "does not match" in bad_tag.stderr

    (tmp_path / "VERSION").write_text("1.3.0\n", encoding="utf-8")
    mismatch = _run_bump(tmp_path, "check")
    assert mismatch.returncode != 0
    assert "missing '## [1.3.0]" in mismatch.stderr


def test_bump_requires_unreleased_notes_and_promotes_cleanly(tmp_path: Path) -> None:
    _write_fixture_repo(tmp_path, version="1.2.3")

    # Empty [Unreleased] should be rejected by default
    empty_res = _run_bump(tmp_path, "bump", "patch", "--date", "2026-12-09")
    assert empty_res.returncode != 0
    assert "has no entries" in empty_res.stderr

    # Populate [Unreleased] and verify dry-run does not modify files
    _write_fixture_repo(tmp_path, version="1.2.3", unreleased="### Fixed\n- Fix edge case in CLI.")
    dry = _run_bump(tmp_path, "bump", "minor", "--date", "2026-12-09", "--dry-run")
    assert dry.returncode == 0, dry.stderr
    assert (tmp_path / "VERSION").read_text(encoding="utf-8").strip() == "1.2.3"

    # Real bump promotes [Unreleased] into [1.3.0] and updates compare links
    bumped = _run_bump(tmp_path, "bump", "minor", "--date", "2026-12-09")
    assert bumped.returncode == 0, bumped.stderr
    assert (tmp_path / "VERSION").read_text(encoding="utf-8").strip() == "1.3.0"

    updated_cl = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]\n\n## [1.3.0] - 2026-12-09" in updated_cl
    assert "[Unreleased]: https://github.com/agateon/forge/compare/v1.3.0...HEAD" in updated_cl
    assert "[1.3.0]: https://github.com/agateon/forge/compare/v1.2.3...v1.3.0" in updated_cl

    # Post-bump check and notes extraction must succeed
    check_after = _run_bump(tmp_path, "check", "--tag", "v1.3.0")
    assert check_after.returncode == 0, check_after.stderr
    notes_after = _run_bump(tmp_path, "notes", "1.3.0")
    assert notes_after.returncode == 0, notes_after.stderr
    assert "Fix edge case in CLI." in notes_after.stdout


def test_release_workflow_verifies_default_branch_ancestry() -> None:
    wf = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "compare/${DEFAULT_BRANCH}...${GITHUB_SHA}" in wf
    assert "identical|behind" in wf
