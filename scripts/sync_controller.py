#!/usr/bin/env python3
"""Deterministic controller sync, pin, and parity checker for Forge (`runtime/` -> `.agents/`).

Stdlib-only CLI supporting:
- Default sync mode: extract `runtime_assets` from `--from-ref` into `.agents/`, update
  `.agents/controller-version.json` and `.github/workflows/ci.yml` (`TRUSTED_CONTROLLER_SHA`),
  and verify 100% byte-for-byte parity.
- `--pin-only`: verify `.agents/` already matches `git archive <sha> runtime` byte-for-byte,
  then update `controller_sha` in `.agents/controller-version.json` and `TRUSTED_CONTROLLER_SHA`
  in `.github/workflows/ci.yml`.
- `--check`: read-only parity check across `.agents/`, `.agents/controller-version.json`,
  `.github/workflows/ci.yml` `TRUSTED_CONTROLLER_SHA`, and `git archive <controller_sha> runtime`.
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


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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
) -> dict[str, Any]:
    cv_path = repo_root / ".agents" / "controller-version.json"
    ci_path = repo_root / ".github" / "workflows" / "ci.yml"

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
        declared_assets = cv.get("assets") if isinstance(cv.get("assets"), dict) else {}
        if declared_assets != hashes:
            errors.append("ASSET_HASH_MAP_MISMATCH: .agents/controller-version.json assets map differs from manifest archive")
        return {
            "ok": len(errors) == 0,
            "code": "OK" if not errors else "PARITY_FAILED",
            "mode": "check",
            "controller_sha": pinned_sha,
            "controller_version": str(cv.get("controller_version") or ""),
            "asset_count": len(hashes),
            "errors": errors,
        }

    if not from_ref:
        return {"ok": False, "code": "MISSING_FROM_REF", "errors": ["--from-ref is required for sync and --pin-only modes"]}

    target_sha = _resolve_commit_sha(repo_root, from_ref)
    assets = _load_manifest_at_commit(repo_root, target_sha)
    archive_files = _read_archive_runtime_files(repo_root, target_sha)

    if pin_only:
        mismatches, hashes = _verify_parity(repo_root, assets, archive_files)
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
    return {
        "ok": True,
        "code": "SYNCED",
        "mode": "sync",
        "controller_sha": target_sha,
        "controller_version": version,
        "asset_count": synced_count,
        "ci_updated": ci_updated,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic Forge controller sync, pin, and parity checker.")
    parser.add_argument("--repo-root", default=".", help="Repository root path (default: .)")
    parser.add_argument("--from-ref", default="", help="Source commit ref/SHA containing runtime/manifest.json")
    mode_group = parser.add_mutually_exclusive_group()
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
