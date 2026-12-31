#!/usr/bin/env python3
"""Build and smoke-verify Agateon Forge release artifacts (wheel, sdist, offline bundle, SHA256SUMS).

100% Python stdlib-only. Used by `.github/workflows/release.yml` and `.github/workflows/ci.yml`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import venv
from pathlib import Path



def _semver_to_pep440(version: str) -> str:
    """Convert SemVer 2.0.0 prerelease (0.6.0-alpha.1) to PEP 440 (0.6.0a1)."""
    if "-" not in version:
        return version
    base, pre = version.split("-", 1)
    parts = pre.split(".", 1)
    stage_map = {"alpha": "a", "beta": "b", "rc": "rc"}
    if len(parts) == 2 and parts[0] in stage_map and parts[1].isdigit():
        return f"{base}{stage_map[parts[0]]}{int(parts[1])}"
    return version


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_offline_bundle(repo_root: Path, dist_dir: Path, *, ref: str = "") -> Path:
    """Create agateon-forge-<version>-offline.tar.gz with bundle-meta.json and update SHA256SUMS.txt."""
    repo_root = repo_root.resolve()
    dist_dir = dist_dir.resolve()
    dist_dir.mkdir(parents=True, exist_ok=True)

    version = (repo_root / "VERSION").read_text(encoding="utf-8").strip()
    manifest_path = repo_root / "runtime" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tag_ref = ref.strip() or f"v{version}"

    bundle_name = f"agateon-forge-{version}-offline.tar.gz"
    bundle_path = dist_dir / bundle_name

    with tempfile.TemporaryDirectory(prefix="forge-offline-bundle-") as td:
        stage = Path(td) / f"agateon-forge-{version}-offline"
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
        shutil.copytree(repo_root / "runtime", stage / "runtime", ignore=ignore)
        shutil.copytree(repo_root / "templates", stage / "templates", ignore=ignore)
        shutil.copy2(repo_root / "VERSION", stage / "VERSION")

        asset_digests: dict[str, str] = {}
        for item in manifest["runtime_assets"]:
            src_rel = item["src"]
            asset_file = stage / src_rel
            if not asset_file.is_file():
                raise FileNotFoundError(f"Missing runtime asset in bundle stage: {src_rel}")
            asset_digests[src_rel] = sha256_file(asset_file)

        pep440_version = _semver_to_pep440(version)
        bundle_meta = {
            "schema_version": 1,
            "version": version,
            "pep440_version": pep440_version,
            "prerelease": "-" in version,
            "ref": tag_ref,
            "manifest_sha256": sha256_file(stage / "runtime" / "manifest.json"),
            "asset_sha256": asset_digests,
        }
        meta_path = stage / "bundle-meta.json"
        meta_path.write_text(json.dumps(bundle_meta, indent=2) + "\n", encoding="utf-8")

        with tarfile.open(bundle_path, "w:gz") as tf:
            for item_path in sorted(stage.rglob("*")):
                arcname = item_path.relative_to(stage).as_posix()
                tf.add(item_path, arcname=arcname, recursive=False)

    write_sha256sums(dist_dir)
    print(f"[release-artifacts] Built offline bundle: {bundle_path}")
    return bundle_path


def write_sha256sums(dist_dir: Path) -> Path:
    """Write deterministic SHA256SUMS.txt covering all release artifacts in dist_dir."""
    dist_dir = dist_dir.resolve()
    sums_path = dist_dir / "SHA256SUMS.txt"
    entries: list[str] = []
    for p in sorted(dist_dir.iterdir(), key=lambda x: x.name):
        if not p.is_file() or p.name == "SHA256SUMS.txt":
            continue
        entries.append(f"{sha256_file(p)}  {p.name}")
    sums_path.write_text("\n".join(entries) + ("\n" if entries else ""), encoding="utf-8")
    print(f"[release-artifacts] Wrote {sums_path} ({len(entries)} entries)")
    return sums_path


def smoke_verify_wheel(wheel_path: Path, *, work_dir: Path | None = None) -> None:
    """Install wheel with --no-deps into an isolated venv/target and verify forge CLI & namespace hygiene."""
    wheel_path = wheel_path.resolve()
    if not wheel_path.is_file():
        raise FileNotFoundError(f"Wheel not found: {wheel_path}")

    ctx = tempfile.TemporaryDirectory(prefix="forge-wheel-smoke-") if work_dir is None else None
    try:
        base = Path(ctx.name) if ctx is not None else work_dir.resolve()
        base.mkdir(parents=True, exist_ok=True)
        site_dir = base / "site"
        site_dir.mkdir(parents=True, exist_ok=True)

        # Prefer isolated venv if ensurepip is available, otherwise isolated --target directory
        venv_dir = base / "venv"
        venv_ok = False
        try:
            venv.create(venv_dir, with_pip=True)
            vpy = venv_dir / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
            vforge = venv_dir / ("Scripts" if os.name == "nt" else "bin") / ("forge.exe" if os.name == "nt" else "forge")
            if vpy.is_file():
                res = subprocess.run(
                    [str(vpy), "-m", "pip", "install", "--no-deps", "--no-index", str(wheel_path)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if res.returncode == 0 and vforge.is_file():
                    venv_ok = True
                    run_env = dict(os.environ)
                    run_env.pop("PYTHONPATH", None)
                    _assert_cli_and_namespace(vpy, vforge, run_env)
        except (Exception, SystemExit):
            venv_ok = False

        if not venv_ok:
            res = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--no-deps", "--target", str(site_dir), str(wheel_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                raise RuntimeError(f"pip install --target failed:\n{res.stdout}\n{res.stderr}")
            forge_bin = site_dir / "bin" / "forge"
            if not forge_bin.is_file():
                raise RuntimeError(f"Expected console script missing: {forge_bin}")
            run_env = {**os.environ, "PYTHONPATH": str(site_dir)}
            _assert_cli_and_namespace(Path(sys.executable), forge_bin, run_env)

        print(f"[release-artifacts] Wheel smoke check OK: {wheel_path.name}")
    finally:
        if ctx is not None:
            ctx.cleanup()


def _assert_cli_and_namespace(py_bin: Path, forge_bin: Path, env: dict[str, str]) -> None:
    r_help = subprocess.run([str(forge_bin), "--help"], env=env, capture_output=True, text=True, check=False)
    if r_help.returncode != 0 or "guard" not in r_help.stdout or "status" not in r_help.stdout:
        raise RuntimeError(f"forge --help failed (rc={r_help.returncode}):\n{r_help.stdout}\n{r_help.stderr}")

    r_guard = subprocess.run([str(forge_bin), "guard", "--help"], env=env, capture_output=True, text=True, check=False)
    if r_guard.returncode != 0 or "init" not in r_guard.stdout or "verify" not in r_guard.stdout:
        raise RuntimeError(f"forge guard --help failed (rc={r_guard.returncode}):\n{r_guard.stdout}\n{r_guard.stderr}")

    # Confirm zero top-level proto / forge_lib namespace pollution
    probe_code = (
        "import importlib.util, agateon_forge; "
        "assert importlib.util.find_spec('proto') is None, 'top-level proto leaked'; "
        "assert importlib.util.find_spec('forge_lib') is None, 'top-level forge_lib leaked'; "
        "print('NAMESPACE_CLEAN')"
    )
    r_ns = subprocess.run([str(py_bin), "-I" if "PYTHONPATH" not in env else "-c", *([ "-c", probe_code ] if "PYTHONPATH" not in env else [probe_code])], env=env, capture_output=True, text=True, check=False)
    if r_ns.returncode != 0 or "NAMESPACE_CLEAN" not in r_ns.stdout:
        raise RuntimeError(f"Namespace pollution check failed:\n{r_ns.stdout}\n{r_ns.stderr}")


def smoke_build_from_repo(repo_root: Path, *, work_dir: Path | None = None) -> Path:
    """Copy minimal package sources to an isolated temp dir, build wheel without dirtying repo, and smoke-verify."""
    repo_root = repo_root.resolve()
    ctx = tempfile.TemporaryDirectory(prefix="forge-ci-smoke-") if work_dir is None else None
    try:
        base = Path(ctx.name) if ctx is not None else work_dir.resolve()
        pkg_src = base / "pkg_src"
        wheel_dir = base / "wheels"
        pkg_src.mkdir(parents=True, exist_ok=True)
        wheel_dir.mkdir(parents=True, exist_ok=True)

        for fname in ("pyproject.toml", "VERSION", "README.md", "LICENSE"):
            src_f = repo_root / fname
            if src_f.is_file():
                shutil.copy2(src_f, pkg_src / fname)
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info", "build")
        shutil.copytree(repo_root / "src", pkg_src / "src", ignore=ignore)
        shutil.copytree(repo_root / "runtime", pkg_src / "runtime", ignore=ignore)

        res = subprocess.run(
            [sys.executable, "-m", "pip", "wheel", "--no-build-isolation", "--no-deps", str(pkg_src), "-w", str(wheel_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"pip wheel failed:\n{res.stdout}\n{res.stderr}")
        wheels = list(wheel_dir.glob("agateon_forge-*.whl"))
        if len(wheels) != 1:
            raise RuntimeError(f"Expected 1 wheel in {wheel_dir}, found: {wheels}")
        smoke_verify_wheel(wheels[0], work_dir=base / "install")
        return wheels[0]
    finally:
        if ctx is not None:
            ctx.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agateon Forge release artifact builder and smoke verifier")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_off = sub.add_parser("offline-bundle", help="Build offline bundle tarball and SHA256SUMS.txt")
    p_off.add_argument("--repo-root", default=".", help="Repository root path")
    p_off.add_argument("--dist-dir", required=True, help="Output directory containing release artifacts")
    p_off.add_argument("--ref", default="", help="Optional git tag ref (defaults to v<VERSION>)")

    p_sw = sub.add_parser("smoke-wheel", help="Smoke-verify built wheel in dist-dir")
    p_sw.add_argument("--dist-dir", required=True, help="Directory containing built agateon_forge-*.whl")

    p_sb = sub.add_parser("smoke-build", help="Isolated wheel build + install smoke test from repo root")
    p_sb.add_argument("--repo-root", default=".", help="Repository root path")

    args = parser.parse_args(argv)
    if args.cmd == "offline-bundle":
        build_offline_bundle(Path(args.repo_root), Path(args.dist_dir), ref=args.ref)
        return 0
    if args.cmd == "smoke-wheel":
        wheels = sorted(Path(args.dist_dir).glob("agateon_forge-*.whl"))
        if len(wheels) != 1:
            print(f"ERROR: expected 1 wheel in {args.dist_dir}, found {wheels}", file=sys.stderr)
            return 1
        smoke_verify_wheel(wheels[0])
        return 0
    if args.cmd == "smoke-build":
        smoke_build_from_repo(Path(args.repo_root))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
