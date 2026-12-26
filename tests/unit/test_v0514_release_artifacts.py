# contract: V514-C3
"""Contract tests for Goal V514-C3: release wheel/sdist/offline-bundle/SHA256SUMS and CI smoke checks."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILDER_SCRIPT = REPO_ROOT / "scripts" / "build_release_artifacts.py"
INSTALL_SH = REPO_ROOT / "templates" / "install.sh"
VERSION_FILE = REPO_ROOT / "VERSION"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.integration
@pytest.mark.contract
def test_offline_bundle_builder_and_sha256sums_install_parity(tmp_path: Path) -> None:
    # contract: V514-C3
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    # Seed a dummy wheel/sdist to verify SHA256SUMS covers all dist artifacts
    (dist_dir / "agateon_forge-0.0.0-py3-none-any.whl").write_bytes(b"wheel-bytes")

    version = VERSION_FILE.read_text(encoding="utf-8").strip()
    res = subprocess.run(
        [
            sys.executable,
            str(BUILDER_SCRIPT),
            "offline-bundle",
            "--repo-root",
            str(REPO_ROOT),
            "--dist-dir",
            str(dist_dir),
            "--ref",
            f"v{version}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + "\n" + res.stderr

    bundle_path = dist_dir / f"agateon-forge-{version}-offline.tar.gz"
    sums_path = dist_dir / "SHA256SUMS.txt"
    assert bundle_path.is_file()
    assert sums_path.is_file()

    # Verify SHA256SUMS.txt matches every artifact in dist_dir
    sums_lines = [line for line in sums_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    parsed = {line.split("  ", 1)[1]: line.split("  ", 1)[0] for line in sums_lines}
    assert bundle_path.name in parsed
    assert "agateon_forge-0.0.0-py3-none-any.whl" in parsed
    assert parsed[bundle_path.name] == _sha256(bundle_path)
    assert parsed["agateon_forge-0.0.0-py3-none-any.whl"] == _sha256(dist_dir / "agateon_forge-0.0.0-py3-none-any.whl")

    # Extract bundle and install offline with dual-anchor --expected-manifest-sha256 verification
    extracted = tmp_path / "extracted"
    extracted.mkdir()
    with tarfile.open(bundle_path, "r:gz") as tf:
        tf.extractall(extracted)

    meta_path = extracted / "bundle-meta.json"
    assert meta_path.is_file()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["version"] == version
    assert meta["ref"] == f"v{version}"
    assert len(meta["asset_sha256"]) >= 39

    target = tmp_path / "offline_target"
    target.mkdir()
    r_inst = subprocess.run(
        [
            "sh",
            str(extracted / "templates" / "install.sh"),
            str(target),
            "--source-dir",
            str(extracted),
            "--offline",
            "--expected-manifest-sha256",
            _sha256(meta_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_inst.returncode == 0, r_inst.stdout + "\n" + r_inst.stderr
    assert (target / ".agents" / "scripts" / "proto.py").is_file()


@pytest.mark.integration
@pytest.mark.contract
def test_ci_smoke_build_isolated_wheel_and_zero_repo_pollution() -> None:
    # contract: V514-C3
    res = subprocess.run(
        [sys.executable, str(BUILDER_SCRIPT), "smoke-build", "--repo-root", str(REPO_ROOT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + "\n" + res.stderr
    assert "Wheel smoke check OK" in res.stdout
    assert not (REPO_ROOT / "build").exists()
    assert not (REPO_ROOT / "src" / "agateon_forge.egg-info").exists()


@pytest.mark.fast
@pytest.mark.contract
def test_release_and_ci_workflows_wire_artifacts_and_smoke_checks() -> None:
    # contract: V514-C3
    release_yml = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "python3 -m build" in release_yml
    assert "scripts/build_release_artifacts.py smoke-wheel" in release_yml
    assert "scripts/build_release_artifacts.py offline-bundle" in release_yml
    assert "/tmp/forge-dist/*" in release_yml
    assert "gh release create" in release_yml
    assert "gh release upload" in release_yml

    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "scripts/build_release_artifacts.py smoke-build" in ci_yml
