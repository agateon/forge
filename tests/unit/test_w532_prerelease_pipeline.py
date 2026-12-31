"""W532-C1 unit & integration tests: Canonical SemVer 2.0.0 + PEP 440 prerelease pipeline."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import build_release_artifacts  # noqa: E402
import bump_version  # noqa: E402


@pytest.mark.fast
@pytest.mark.contract
def test_w532_c1_semver_prerelease_parsing_ordering_and_pep440() -> None:
    # contract: W532-C1
    ordered = [
        "0.5.28",
        "0.6.0-alpha.1",
        "0.6.0-alpha.2",
        "0.6.0-beta.1",
        "0.6.0-beta.10",
        "0.6.0-rc.1",
        "0.6.0",
        "0.6.1-alpha.1",
        "0.6.1",
    ]
    keys = [bump_version.semver_sort_key(v) for v in ordered]
    assert keys == sorted(keys) and len(set(keys)) == len(keys)

    assert bump_version.semver_to_pep440("0.6.0-alpha.1") == "0.6.0a1"
    assert bump_version.semver_to_pep440("0.6.0-beta.2") == "0.6.0b2"
    assert bump_version.semver_to_pep440("0.6.0-rc.3") == "0.6.0rc3"
    assert bump_version.semver_to_pep440("0.6.0") == "0.6.0"

    assert bump_version.is_prerelease("0.6.0-alpha.1") is True
    assert bump_version.is_prerelease("0.6.0-beta.1") is True
    assert bump_version.is_prerelease("0.6.0-rc.1") is True
    assert bump_version.is_prerelease("0.6.0") is False

    for bad in ("0.6.0-alpha.0", "0.6.0-alpha.01", "0.6.0-dev.1", "0.6.0a1", "0.6.0-alpha"):
        with pytest.raises(ValueError):
            bump_version.parse_semver_full(bad)


@pytest.mark.fast
@pytest.mark.contract
def test_w532_c1_compute_next_version_and_changelog_bump(tmp_path: Path) -> None:
    # contract: W532-C1
    assert bump_version.compute_next_version("0.5.28", "0.6.0-alpha.1") == "0.6.0-alpha.1"
    assert bump_version.compute_next_version("0.6.0-alpha.1", "0.6.0-beta.1") == "0.6.0-beta.1"
    assert bump_version.compute_next_version("0.6.0-beta.1", "0.6.0-rc.1") == "0.6.0-rc.1"
    assert bump_version.compute_next_version("0.6.0-rc.1", "0.6.0") == "0.6.0"
    assert bump_version.compute_next_version("0.6.0-alpha.1", "patch") == "0.6.0"

    with pytest.raises(ValueError):
        bump_version.compute_next_version("0.6.0", "0.6.0-rc.1")
    with pytest.raises(ValueError):
        bump_version.compute_next_version("0.6.0-beta.1", "0.6.0-alpha.2")

    (tmp_path / "VERSION").write_text("0.5.28\n", encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [Unreleased]\n\n### Added\n- Thin-Repo alpha.\n\n"
        "## [0.5.28] - 2026-12-31\n\n### Fixed\n- Governance.\n\n"
        "[Unreleased]: https://github.com/agateon/forge/compare/v0.5.28...HEAD\n"
        "[0.5.28]: https://github.com/agateon/forge/releases/tag/v0.5.28\n",
        encoding="utf-8",
    )
    rc = bump_version.main(["--repo-root", str(tmp_path), "bump", "0.6.0-alpha.1", "--date", "2026-12-31"])
    assert rc == 0
    assert (tmp_path / "VERSION").read_text(encoding="utf-8").strip() == "0.6.0-alpha.1"
    assert bump_version.validate_repo(tmp_path, expected_tag="v0.6.0-alpha.1") == []


@pytest.mark.integration
@pytest.mark.contract
def test_w532_c1_prerelease_wheel_pep440_and_offline_bundle(tmp_path: Path) -> None:
    # contract: W532-C1
    pkg_repo = tmp_path / "repo"
    pkg_repo.mkdir()
    for fname in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(REPO_ROOT / fname, pkg_repo / fname)
    (pkg_repo / "VERSION").write_text("0.6.0-alpha.1\n", encoding="utf-8")
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info", "build")
    shutil.copytree(REPO_ROOT / "src", pkg_repo / "src", ignore=ignore)
    shutil.copytree(REPO_ROOT / "runtime", pkg_repo / "runtime", ignore=ignore)
    shutil.copytree(REPO_ROOT / "templates", pkg_repo / "templates", ignore=ignore)

    wheel_dir = tmp_path / "dist"
    wheel_dir.mkdir()
    res = subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-build-isolation", "--no-deps", str(pkg_repo), "-w", str(wheel_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"pip wheel failed:\n{res.stdout}\n{res.stderr}"
    wheels = list(wheel_dir.glob("agateon_forge-*.whl"))
    assert len(wheels) == 1
    assert "0.6.0a1" in wheels[0].name, f"Expected PEP 440 wheel name with 0.6.0a1, got {wheels[0].name}"

    bundle = build_release_artifacts.build_offline_bundle(pkg_repo, wheel_dir, ref="v0.6.0-alpha.1")
    assert bundle.name == "agateon-forge-0.6.0-alpha.1-offline.tar.gz"
    with tarfile.open(bundle, "r:gz") as tf:
        meta = json.loads(tf.extractfile("bundle-meta.json").read().decode("utf-8"))
    assert meta["version"] == "0.6.0-alpha.1"
    assert meta["pep440_version"] == "0.6.0a1"
    assert meta["prerelease"] is True
    assert meta["ref"] == "v0.6.0-alpha.1"


@pytest.mark.fast
@pytest.mark.contract
def test_w532_c1_release_workflow_marks_prerelease_tags() -> None:
    # contract: W532-C1
    text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "--prerelease" in text
    assert '[[ "$TAG" == *-* ]]' in text
