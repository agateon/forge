#!/usr/bin/env python3
"""Deterministic source/controller sync, pin, and parity checker for Forge.

Stdlib-only CLI supporting:
- `--sync-source`: deterministically generate `runtime/scripts/forge_lib/*.py` from
  the sole source authority `src/agateon_forge/engine/forge_lib/*.py` and mirror the
  same bytes to `.agents/scripts/forge_lib/*.py` (removing stale runtime copies).
- Default sync mode: extract `runtime_assets` from `--from-ref` into `.agents/`, update
  `.agents/controller-version.json` and `.github/workflows/ci.yml` (`TRUSTED_CONTROLLER_SHA`),
  and verify 100% byte-for-byte parity.
- `--pin-only`: verify `.agents/` already matches `git archive <sha> runtime` byte-for-byte,
  then update `controller_sha` in `.agents/controller-version.json` and `TRUSTED_CONTROLLER_SHA`
  in `.github/workflows/ci.yml`.
- `--check`: read-only parity check across `.agents/`, `.agents/controller-version.json`,
  `.github/workflows/ci.yml` `TRUSTED_CONTROLLER_SHA`, `git archive <controller_sha> runtime`,
  and (when the source tree is present) source-to-runtime and runtime-to-`.agents` parity
  for `forge_lib/*.py`.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

TRUSTED_SHA_RE = re.compile(r'(TRUSTED_CONTROLLER_SHA:\s*")([0-9a-f]{40})(")')
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")

SOURCE_PACKAGE_REL = Path("src") / "agateon_forge"
SOURCE_FORGE_LIB_REL = SOURCE_PACKAGE_REL / "engine" / "forge_lib"
RUNTIME_FORGE_LIB_REL = Path("runtime") / "scripts" / "forge_lib"
AGENTS_SCRIPTS_REL = Path(".agents") / "scripts"
AGENTS_FORGE_LIB_REL = AGENTS_SCRIPTS_REL / "forge_lib"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _has_source_tree(repo_root: Path) -> bool:
    return (repo_root / SOURCE_PACKAGE_REL).is_dir()


def _forge_lib_py_files(directory: Path) -> dict[str, Path]:
    if not directory.is_dir():
        return {}
    return {path.name: path for path in sorted(directory.glob("*.py")) if path.is_file()}


def check_source_parity(repo_root: Path) -> list[str]:
    """Return source->runtime and source->.agents forge_lib parity errors.

    Legacy controller repositories without a ``src/agateon_forge`` tree are skipped so
    the archived runtime-asset sync contract remains backward compatible.
    """
    if not _has_source_tree(repo_root):
        return []
    src_dir = repo_root / SOURCE_FORGE_LIB_REL
    if not src_dir.is_dir():
        return [f"MISSING_SOURCE_FORGE_LIB: {SOURCE_FORGE_LIB_REL.as_posix()}"]
    src_files = _forge_lib_py_files(src_dir)
    if not src_files:
        return [f"EMPTY_SOURCE_FORGE_LIB: {SOURCE_FORGE_LIB_REL.as_posix()}"]
    errors: list[str] = []

    runtime_dir = repo_root / RUNTIME_FORGE_LIB_REL
    if not runtime_dir.is_dir():
        errors.append(f"MISSING_RUNTIME_FORGE_LIB: {RUNTIME_FORGE_LIB_REL.as_posix()}")
    else:
        runtime_files = _forge_lib_py_files(runtime_dir)
        for name in sorted(set(src_files) - set(runtime_files)):
            errors.append(
                f"SOURCE_RUNTIME_MISSING: {(RUNTIME_FORGE_LIB_REL / name).as_posix()}"
            )
        for name in sorted(set(runtime_files) - set(src_files)):
            errors.append(
                f"SOURCE_RUNTIME_EXTRA: {(RUNTIME_FORGE_LIB_REL / name).as_posix()}"
            )
        for name in sorted(set(src_files) & set(runtime_files)):
            if runtime_files[name].read_bytes() != src_files[name].read_bytes():
                errors.append(
                    "SOURCE_RUNTIME_CONTENT_MISMATCH: "
                    f"{(RUNTIME_FORGE_LIB_REL / name).as_posix()} != "
                    f"{(SOURCE_FORGE_LIB_REL / name).as_posix()}"
                )

    agents_dir = repo_root / AGENTS_FORGE_LIB_REL
    if agents_dir.is_dir() or (repo_root / AGENTS_SCRIPTS_REL).is_dir():
        if not agents_dir.is_dir():
            errors.append(
                f"MISSING_AGENTS_FORGE_LIB: {AGENTS_FORGE_LIB_REL.as_posix()}"
            )
        else:
            agents_files = _forge_lib_py_files(agents_dir)
            for name in sorted(set(src_files) - set(agents_files)):
                errors.append(
                    f"SOURCE_AGENTS_MISSING: {(AGENTS_FORGE_LIB_REL / name).as_posix()}"
                )
            for name in sorted(set(agents_files) - set(src_files)):
                errors.append(
                    f"SOURCE_AGENTS_EXTRA: {(AGENTS_FORGE_LIB_REL / name).as_posix()}"
                )
            for name in sorted(set(src_files) & set(agents_files)):
                if agents_files[name].read_bytes() != src_files[name].read_bytes():
                    errors.append(
                        "SOURCE_AGENTS_CONTENT_MISMATCH: "
                        f"{(AGENTS_FORGE_LIB_REL / name).as_posix()} != "
                        f"{(SOURCE_FORGE_LIB_REL / name).as_posix()}"
                    )
    return errors


def sync_source_to_runtime(repo_root: Path) -> dict[str, Any]:
    """Deterministically generate runtime and .agents forge_lib copies from source."""
    src_dir = repo_root / SOURCE_FORGE_LIB_REL
    if not src_dir.is_dir():
        return {
            "ok": False,
            "code": "MISSING_SOURCE_FORGE_LIB",
            "mode": "sync-source",
            "errors": [f"MISSING_SOURCE_FORGE_LIB: {SOURCE_FORGE_LIB_REL.as_posix()}"],
        }
    src_files = _forge_lib_py_files(src_dir)
    if not src_files:
        return {
            "ok": False,
            "code": "EMPTY_SOURCE_FORGE_LIB",
            "mode": "sync-source",
            "errors": [f"EMPTY_SOURCE_FORGE_LIB: {SOURCE_FORGE_LIB_REL.as_posix()}"],
        }
    changed: list[str] = []
    removed: list[str] = []
    for target_dir in (
        repo_root / RUNTIME_FORGE_LIB_REL,
        repo_root / AGENTS_FORGE_LIB_REL,
    ):
        target_dir.mkdir(parents=True, exist_ok=True)
        existing = _forge_lib_py_files(target_dir)
        for name, src_path in sorted(src_files.items()):
            data = src_path.read_bytes()
            dst_path = target_dir / name
            if not dst_path.is_file() or dst_path.read_bytes() != data:
                dst_path.write_bytes(data)
                changed.append(dst_path.relative_to(repo_root).as_posix())
            mode = stat.S_IMODE(src_path.stat().st_mode)
            if stat.S_IMODE(dst_path.stat().st_mode) != mode:
                os.chmod(dst_path, mode)
        for name in sorted(set(existing) - set(src_files)):
            stale = existing[name]
            stale.unlink()
            removed.append(stale.relative_to(repo_root).as_posix())
    errors = check_source_parity(repo_root)
    result: dict[str, Any] = {
        "ok": not errors,
        "code": "SOURCE_SYNCED" if not errors else "SOURCE_PARITY_FAILED",
        "mode": "sync-source",
        "source_count": len(src_files),
        "runtime_count": len(src_files),
        "agents_count": len(src_files),
        "changed": sorted(changed),
        "removed": sorted(removed),
        "errors": errors,
    }
    return result


def _git_bytes(repo_root: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(args)} failed (exit={proc.returncode}): {err}")
    return proc.stdout


def _resolve_commit_sha(repo_root: Path, ref: str) -> str:
    raw = _git_bytes(repo_root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    sha = raw.decode("utf-8", errors="replace").strip()
    if not HEX40_RE.fullmatch(sha):
        raise RuntimeError(f"Resolved ref {ref!r} is not a 40-char commit SHA: {sha!r}")
    return sha


def _load_manifest_at_commit(repo_root: Path, sha: str) -> list[dict[str, Any]]:
    raw = _git_bytes(repo_root, "show", f"{sha}:runtime/manifest.json")
    manifest = json.loads(raw.decode("utf-8"))
    assets = manifest.get("runtime_assets")
    if not isinstance(assets, list) or not assets:
        raise RuntimeError("runtime/manifest.json missing non-empty runtime_assets list")
    return [item for item in assets if isinstance(item, dict) and item.get("src") and item.get("dst")]


def _read_archive_runtime_files(repo_root: Path, sha: str) -> dict[str, bytes]:
    archive_bytes = _git_bytes(repo_root, "archive", "--format=tar", sha, "runtime")
    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            fobj = tf.extractfile(member)
            if fobj is None:
                continue
            rel = member.name.lstrip("./").replace("\\", "/")
            files[rel] = fobj.read()
    return files


def _read_version_at_commit(repo_root: Path, sha: str, fallback_version: str = "") -> str:
    try:
        raw = _git_bytes(repo_root, "show", f"{sha}:VERSION")
        ver = raw.decode("utf-8", errors="replace").strip()
        if ver:
            return ver
    except RuntimeError:
        pass
    ver_file = repo_root / "VERSION"
    if ver_file.is_file():
        ver = ver_file.read_text(encoding="utf-8").strip()
        if ver:
            return ver
    return fallback_version


def _verify_parity(
    repo_root: Path,
    assets: list[dict[str, Any]],
    archive_files: dict[str, bytes],
) -> tuple[list[str], dict[str, str]]:
    mismatches: list[str] = []
    hashes: dict[str, str] = {}
    for entry in assets:
        src = str(entry["src"]).replace("\\", "/")
        dst = str(entry["dst"]).replace("\\", "/")
        if src not in archive_files:
            mismatches.append(f"MISSING_IN_ARCHIVE: {src}")
            continue
        expected = archive_files[src]
        expected_hash = _sha256_bytes(expected)
        hashes[dst] = expected_hash
        dst_path = repo_root / dst
        if not dst_path.is_file():
            mismatches.append(f"MISSING_DST: {dst}")
            continue
        actual = dst_path.read_bytes()
        if actual != expected:
            mismatches.append(f"CONTENT_MISMATCH: {dst} != {src}")
    return mismatches, hashes


def _read_ci_trusted_sha(ci_path: Path) -> str:
    if not ci_path.is_file():
        return ""
    text = ci_path.read_text(encoding="utf-8")
    m = TRUSTED_SHA_RE.search(text)
    return m.group(2) if m else ""


def _update_ci_trusted_sha(ci_path: Path, sha: str) -> bool:
    if not ci_path.is_file():
        return False
    text = ci_path.read_text(encoding="utf-8")
    new_text, count = TRUSTED_SHA_RE.subn(rf"\g<1>{sha}\g<3>", text, count=1)
    if count != 1:
        raise RuntimeError(f"Could not locate TRUSTED_CONTROLLER_SHA pin in {ci_path}")
    if new_text != text:
        ci_path.write_bytes(new_text.encode("utf-8"))
        return True
    return False


def _update_controller_version(
    cv_path: Path,
    *,
    sha: str,
    version: str,
    asset_hashes: dict[str, str],
) -> None:
    existing: dict[str, Any] = {}
    if cv_path.is_file():
        try:
            loaded = json.loads(cv_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError):
            existing = {}
    payload: dict[str, Any] = dict(existing)
    payload["schema_version"] = int(payload.get("schema_version") or 1)
    payload["controller_sha"] = sha
    if version:
        payload["controller_version"] = version
    payload["assets"] = dict(sorted(asset_hashes.items()))
    cv_path.parent.mkdir(parents=True, exist_ok=True)
    cv_path.write_bytes((json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def run_sync(
    repo_root: Path,
    *,
    from_ref: str = "",
    pin_only: bool = False,
    check_only: bool = False,
    sync_source: bool = False,
) -> dict[str, Any]:
    if sync_source:
        return sync_source_to_runtime(repo_root)

    cv_path = repo_root / ".agents" / "controller-version.json"
    ci_path = repo_root / ".github" / "workflows" / "ci.yml"
    source_tree_present = _has_source_tree(repo_root)

    if check_only:
        if not cv_path.is_file():
            return {"ok": False, "code": "MISSING_CONTROLLER_VERSION", "errors": ["Missing .agents/controller-version.json"]}
        cv = json.loads(cv_path.read_text(encoding="utf-8"))
        pinned_sha = str(cv.get("controller_sha") or "").strip()
        if not HEX40_RE.fullmatch(pinned_sha):
            return {"ok": False, "code": "INVALID_CONTROLLER_SHA", "errors": [f"Invalid controller_sha: {pinned_sha!r}"]}
        errors: list[str] = []
        if ci_path.is_file():
            ci_sha = _read_ci_trusted_sha(ci_path)
            if ci_sha and ci_sha != pinned_sha:
                errors.append(f"CI_SHA_MISMATCH: ci.yml={ci_sha} controller-version.json={pinned_sha}")
        assets = _load_manifest_at_commit(repo_root, pinned_sha)
        archive_files = _read_archive_runtime_files(repo_root, pinned_sha)
        mismatches, hashes = _verify_parity(repo_root, assets, archive_files)
        errors.extend(mismatches)
        if source_tree_present:
            errors.extend(check_source_parity(repo_root))
        declared_assets = cv.get("assets") if isinstance(cv.get("assets"), dict) else {}
        if declared_assets != hashes:
            errors.append("ASSET_HASH_MAP_MISMATCH: .agents/controller-version.json assets map differs from manifest archive")
        result: dict[str, Any] = {
            "ok": len(errors) == 0,
            "code": "OK" if not errors else "PARITY_FAILED",
            "mode": "check",
            "controller_sha": pinned_sha,
            "controller_version": str(cv.get("controller_version") or ""),
            "asset_count": len(hashes),
            "errors": errors,
        }
        if source_tree_present:
            result["source_count"] = len(
                _forge_lib_py_files(repo_root / SOURCE_FORGE_LIB_REL)
            )
        return result

    if not from_ref:
        return {"ok": False, "code": "MISSING_FROM_REF", "errors": ["--from-ref is required for sync and --pin-only modes"]}

    target_sha = _resolve_commit_sha(repo_root, from_ref)
    assets = _load_manifest_at_commit(repo_root, target_sha)
    archive_files = _read_archive_runtime_files(repo_root, target_sha)

    if pin_only:
        mismatches, hashes = _verify_parity(repo_root, assets, archive_files)
        if source_tree_present:
            mismatches.extend(check_source_parity(repo_root))
        if mismatches:
            return {
                "ok": False,
                "code": "PARITY_FAILED",
                "mode": "pin-only",
                "controller_sha": target_sha,
                "errors": mismatches,
            }
        version = _read_version_at_commit(repo_root, target_sha)
        _update_controller_version(cv_path, sha=target_sha, version=version, asset_hashes=hashes)
        ci_updated = _update_ci_trusted_sha(ci_path, target_sha)
        return {
            "ok": True,
            "code": "PINNED",
            "mode": "pin-only",
            "controller_sha": target_sha,
            "controller_version": version,
            "asset_count": len(hashes),
            "ci_updated": ci_updated,
        }

    # Default sync mode: extract runtime_assets deterministically into .agents/
    if source_tree_present:
        source_result = sync_source_to_runtime(repo_root)
        if not source_result.get("ok"):
            return {
                "ok": False,
                "code": str(source_result.get("code") or "SOURCE_PARITY_FAILED"),
                "mode": "sync",
                "controller_sha": target_sha,
                "errors": list(source_result.get("errors") or []),
            }
    hashes: dict[str, str] = {}
    synced_count = 0
    for entry in assets:
        src = str(entry["src"]).replace("\\", "/")
        dst = str(entry["dst"]).replace("\\", "/")
        if src not in archive_files:
            return {
                "ok": False,
                "code": "MISSING_IN_ARCHIVE",
                "mode": "sync",
                "controller_sha": target_sha,
                "errors": [f"MISSING_IN_ARCHIVE: {src}"],
            }
        data = archive_files[src]
        dst_path = repo_root / dst
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        dst_path.write_bytes(data)
        mode = dst_path.stat().st_mode
        if bool(entry.get("executable")):
            os.chmod(dst_path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        else:
            os.chmod(dst_path, mode & ~(stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))
        hashes[dst] = _sha256_bytes(data)
        synced_count += 1

    mismatches, verified_hashes = _verify_parity(repo_root, assets, archive_files)
    if source_tree_present:
        mismatches.extend(check_source_parity(repo_root))
    if mismatches:
        return {
            "ok": False,
            "code": "POST_SYNC_PARITY_FAILED",
            "mode": "sync",
            "controller_sha": target_sha,
            "errors": mismatches,
        }

    version = _read_version_at_commit(repo_root, target_sha)
    _update_controller_version(cv_path, sha=target_sha, version=version, asset_hashes=verified_hashes)
    ci_updated = _update_ci_trusted_sha(ci_path, target_sha)
    result = {
        "ok": True,
        "code": "SYNCED",
        "mode": "sync",
        "controller_sha": target_sha,
        "controller_version": version,
        "asset_count": synced_count,
        "ci_updated": ci_updated,
    }
    if source_tree_present:
        result["source_count"] = len(_forge_lib_py_files(repo_root / SOURCE_FORGE_LIB_REL))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic Forge controller sync, pin, and parity checker.")
    parser.add_argument("--repo-root", default=".", help="Repository root path (default: .)")
    parser.add_argument("--from-ref", default="", help="Source commit ref/SHA containing runtime/manifest.json")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--sync-source",
        action="store_true",
        help="Deterministically generate runtime/scripts/forge_lib and .agents/scripts/forge_lib from src/agateon_forge/engine/forge_lib",
    )
    mode_group.add_argument("--pin-only", action="store_true", help="Verify parity and pin controller SHA only")
    mode_group.add_argument("--check", action="store_true", help="Read-only parity check against pinned controller SHA")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    try:
        result = run_sync(
            repo_root,
            from_ref=str(args.from_ref or "").strip(),
            pin_only=bool(args.pin_only),
            check_only=bool(args.check),
            sync_source=bool(args.sync_source),
        )
    except Exception as exc:
        result = {"ok": False, "code": "ERROR", "errors": [str(exc)]}

    if args.as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        status = "OK" if result.get("ok") else "FAIL"
        code = result.get("code", "")
        sha = str(result.get("controller_sha") or "")[:12]
        detail = f" sha={sha}" if sha else ""
        if result.get("errors"):
            print(f"[sync-controller] {status} ({code}){detail}: {'; '.join(result['errors'])}")
        else:
            print(f"[sync-controller] {status} ({code}){detail} assets={result.get('asset_count', 0)}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
