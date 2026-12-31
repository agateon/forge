# contract: V513-C5
"""Unit & integration tests for Goal V513-C5: Python wheel packaging and offline install.sh parity."""

from __future__ import annotations

import re

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
VERSION_PATH = REPO_ROOT / "VERSION"
MANIFEST_PATH = REPO_ROOT / "runtime" / "manifest.json"
INSTALL_SH_PATH = REPO_ROOT / "templates" / "install.sh"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _build_wheel(tmp_path: Path) -> Path:
    """Build a wheel into tmp_path without modifying the repo working tree."""
    pkg_src = tmp_path / "pkg_src"
    pkg_src.mkdir(parents=True, exist_ok=True)
    for fname in ("pyproject.toml", "VERSION", "README.md", "LICENSE"):
        src_file = REPO_ROOT / fname
        if src_file.is_file():
            shutil.copy2(src_file, pkg_src / fname)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info", "build")
    shutil.copytree(REPO_ROOT / "src", pkg_src / "src", ignore=ignore)
    shutil.copytree(REPO_ROOT / "runtime", pkg_src / "runtime", ignore=ignore)

    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-build-isolation",
            "--no-deps",
            str(pkg_src),
            "-w",
            str(wheel_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"pip wheel failed:\nstdout:\n{res.stdout}\nstderr:\n{res.stderr}"
    wheels = list(wheel_dir.glob("agateon_forge-*.whl"))
    assert len(wheels) == 1, f"Expected 1 wheel, found: {wheels}"
    return wheels[0]


def _install_wheel_isolated(wheel_path: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--target",
            str(target_dir),
            str(wheel_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"pip install --target failed:\n{res.stdout}\n{res.stderr}"


@pytest.mark.fast
@pytest.mark.contract
def test_pyproject_metadata_and_zero_runtime_deps() -> None:
    # contract: V513-C5
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))

    build_sys = data.get("build-system", {})
    assert build_sys.get("build-backend") == "setuptools.build_meta"

    proj = data.get("project", {})
    assert proj.get("name") == "agateon-forge"
    assert proj.get("dependencies") == []
    assert proj.get("requires-python") == ">=3.11"
    assert proj.get("scripts", {}).get("forge") == "agateon_forge.cli:main"

    dyn = data.get("tool", {}).get("setuptools", {}).get("dynamic", {})
    assert dyn.get("version") == {"file": "VERSION"}

    packages = data.get("tool", {}).get("setuptools", {}).get("packages", [])
    assert "agateon_forge" in packages
    assert "proto" not in packages
    assert "forge_lib" not in packages


@pytest.mark.integration
@pytest.mark.contract
def test_wheel_bundles_runtime_without_namespace_pollution(tmp_path: Path) -> None:
    # contract: V513-C5
    wheel_path = _build_wheel(tmp_path)
    expected_version = VERSION_PATH.read_text(encoding="utf-8").strip()
    assert re.sub(r"-(alpha|beta|rc)\.(\d+)$", lambda m: {"alpha": "a", "beta": "b", "rc": "rc"}[m.group(1)] + m.group(2), expected_version) in wheel_path.name

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    with zipfile.ZipFile(wheel_path, "r") as zf:
        names = set(zf.namelist())
        assert "agateon_forge/__init__.py" in names
        assert "agateon_forge/__main__.py" in names
        assert "agateon_forge/cli.py" in names
        assert "agateon_forge/_runtime/manifest.json" in names

        for item in manifest["runtime_assets"]:
            rel = item["src"].removeprefix("runtime/")
            assert f"agateon_forge/_runtime/{rel}" in names, f"Missing bundled asset: {rel}"

        # No bytecode or cache files inside wheel
        assert not any("__pycache__" in n or n.endswith(".pyc") for n in names)

        # No top-level proto or forge_lib pollution
        assert not any(n.startswith("proto") or n.startswith("forge_lib") for n in names)

        expected_pep440 = re.sub(r"-(alpha|beta|rc)\.(\d+)$", lambda m: {"alpha": "a", "beta": "b", "rc": "rc"}[m.group(1)] + m.group(2), expected_version)
        dist_info_prefix = f"agateon_forge-{expected_pep440}.dist-info/"
        top_level = zf.read(f"{dist_info_prefix}top_level.txt").decode("utf-8").strip().splitlines()
        assert top_level == ["agateon_forge"]

        entry_points = zf.read(f"{dist_info_prefix}entry_points.txt").decode("utf-8")
        assert "forge = agateon_forge.cli:main" in entry_points

        metadata = zf.read(f"{dist_info_prefix}METADATA").decode("utf-8")
        assert "Requires-Dist:" not in metadata

    # Install into an isolated target dir and confirm site-packages stays clean
    site_dir = tmp_path / "site"
    _install_wheel_isolated(wheel_path, site_dir)
    top_entries = {p.name for p in site_dir.iterdir()}
    assert "agateon_forge" in top_entries
    assert "proto" not in top_entries
    assert "proto.py" not in top_entries
    assert "forge_lib" not in top_entries


@pytest.mark.integration
@pytest.mark.contract
def test_installed_forge_cli_commands_in_temp_git_repo(tmp_path: Path) -> None:
    # contract: V513-C5
    wheel_path = _build_wheel(tmp_path)
    site_dir = tmp_path / "site"
    _install_wheel_isolated(wheel_path, site_dir)

    forge_bin = site_dir / "bin" / "forge"
    assert forge_bin.is_file()
    env = {**os.environ, "PYTHONPATH": str(site_dir)}

    res_help = subprocess.run([str(forge_bin), "--help"], env=env, capture_output=True, text=True, check=False)
    assert res_help.returncode == 0, res_help.stderr
    assert "guard" in res_help.stdout
    assert "status" in res_help.stdout
    assert "verify" in res_help.stdout

    res_mod = subprocess.run(
        [sys.executable, "-m", "agateon_forge", "--help"], env=env, capture_output=True, text=True, check=False
    )
    assert res_mod.returncode == 0, res_mod.stderr
    assert "guard" in res_mod.stdout

    res_guard_help = subprocess.run(
        [str(forge_bin), "guard", "--help"], env=env, capture_output=True, text=True, check=False
    )
    assert res_guard_help.returncode == 0, res_guard_help.stderr
    assert "init" in res_guard_help.stdout
    assert "verify" in res_guard_help.stdout
    assert "check" in res_guard_help.stdout

    # Run forge guard workflow inside a fresh temp git repo
    temp_repo = tmp_path / "host_repo"
    temp_repo.mkdir()
    subprocess.run(["git", "init"], cwd=temp_repo, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=temp_repo, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=temp_repo, capture_output=True, check=True)
    (temp_repo / "README.md").write_text("# Temp Host\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=temp_repo, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=temp_repo, capture_output=True, check=True)

    r_init = subprocess.run(
        [str(forge_bin), "guard", "init"], cwd=temp_repo, env=env, capture_output=True, text=True, check=False
    )
    assert r_init.returncode == 0, r_init.stderr
    assert (temp_repo / ".forge-guard" / "config.json").is_file()
    assert not (temp_repo / ".agents" / "coordination.json").exists()

    r_ver = subprocess.run(
        [str(forge_bin), "guard", "verify", "--cmd", f"{sys.executable} -c \"print(1)\""],
        cwd=temp_repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ver.returncode == 0, r_ver.stderr

    r_chk = subprocess.run(
        [str(forge_bin), "guard", "check", "--json"],
        cwd=temp_repo,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_chk.returncode == 0, r_chk.stderr
    payload = json.loads(r_chk.stdout)
    assert payload.get("ok") is True

    # Read-only status & verify check against the Forge repo itself
    r_brief = subprocess.run(
        [str(forge_bin), "status", "--brief"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_brief.returncode == 0, r_brief.stderr
    assert "Goal:" in r_brief.stdout

    r_vcheck = subprocess.run(
        [str(forge_bin), "verify", "check", "--json"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_vcheck.returncode == 0, r_vcheck.stderr
    assert json.loads(r_vcheck.stdout).get("ok") is True


@pytest.mark.integration
@pytest.mark.contract
def test_offline_install_sh_split_manifest_dual_anchor_and_rollback(tmp_path: Path) -> None:
    # contract: V513-C5
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    expected_version = VERSION_PATH.read_text(encoding="utf-8").strip()

    # 1. Clean offline install from repo checkout
    target_dir = tmp_path / "offline_host"
    target_dir.mkdir()
    res = subprocess.run(
        ["sh", str(INSTALL_SH_PATH), str(target_dir), "--source-dir", str(REPO_ROOT), "--offline"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"install.sh failed:\n{res.stdout}\n{res.stderr}"

    identity = json.loads((target_dir / ".agents" / "forge-install.json").read_text(encoding="utf-8"))
    assert identity["offline"] is True
    assert identity["version"] == expected_version
    assert len(identity["assets"]) == len(manifest["runtime_assets"])

    for item in manifest["runtime_assets"]:
        dst = target_dir / item["dst"]
        assert dst.is_file(), f"Missing installed asset: {item['dst']}"
        assert identity["assets"][item["dst"]] == _sha256(dst)

    chk = subprocess.run(
        [sys.executable, str(target_dir / ".agents" / "scripts" / "proto.py"), "--repo-root", str(target_dir), "check", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert chk.returncode == 0, chk.stderr
    assert json.loads(chk.stdout)["ok"] is True

    # 2. Air-gapped non-git bundle with bundle-meta.json & dual-anchor SHA check
    bundle_dir = tmp_path / "bundle"
    shutil.copytree(REPO_ROOT / "runtime", bundle_dir / "runtime", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(REPO_ROOT / "templates", bundle_dir / "templates")
    shutil.copy2(REPO_ROOT / "VERSION", bundle_dir / "VERSION")

    asset_digests = {
        item["src"]: _sha256(bundle_dir / item["src"])
        for item in manifest["runtime_assets"]
    }
    manifest_sha = _sha256(bundle_dir / "runtime" / "manifest.json")
    bundle_meta = {
        "schema_version": 1,
        "version": expected_version,
        "ref": f"v{expected_version}",
        "manifest_sha256": manifest_sha,
        "asset_sha256": asset_digests,
    }
    meta_path = bundle_dir / "bundle-meta.json"
    meta_path.write_text(json.dumps(bundle_meta, indent=2) + "\n", encoding="utf-8")
    meta_sha = _sha256(meta_path)

    good_target = tmp_path / "airgap_good"
    good_target.mkdir()
    r_good = subprocess.run(
        [
            "sh",
            str(INSTALL_SH_PATH),
            str(good_target),
            "--source-dir",
            str(bundle_dir),
            "--offline",
            "--expected-manifest-sha256",
            meta_sha,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_good.returncode == 0, f"air-gapped install failed:\n{r_good.stdout}\n{r_good.stderr}"

    # Tamper a split submodule inside the air-gapped bundle -> must reject before touching target
    state_store_copy = bundle_dir / "runtime" / "scripts" / "forge_lib" / "state_store.py"
    state_store_copy.write_text(state_store_copy.read_text(encoding="utf-8") + "\n# TAMPERED\n", encoding="utf-8")
    bad_target = tmp_path / "airgap_bad"
    bad_target.mkdir()
    r_bad = subprocess.run(
        [
            "sh",
            str(INSTALL_SH_PATH),
            str(bad_target),
            "--source-dir",
            str(bundle_dir),
            "--offline",
            "--expected-manifest-sha256",
            meta_sha,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_bad.returncode != 0
    assert "SOURCE_IDENTITY_REJECTED" in r_bad.stderr
    assert not (bad_target / ".agents").exists()

    # 3. Atomic rollback on mid-swap failure
    rb_target = tmp_path / "rollback_host"
    rb_target.mkdir()
    sentinel = rb_target / ".agents" / "sentinel.txt"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text("KEEP_ME\n", encoding="utf-8")
    r_rb = subprocess.run(
        ["sh", str(INSTALL_SH_PATH), str(rb_target), "--source-dir", str(REPO_ROOT), "--offline"],
        env={**os.environ, "FORGE_INSTALL_FAIL_AFTER_N_SWAPS": "5"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_rb.returncode != 0
    assert sentinel.read_text(encoding="utf-8") == "KEEP_ME\n"
    assert not (rb_target / ".agents" / "scripts" / "forge_lib").exists()
