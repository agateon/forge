"""Install-receipt digests and ownership verification for managed runtime files."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agateon_forge.domain.entrypoints import MANAGED_EXTRA_FILES, safe_relative_path


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def collect_managed_runtime_paths(manifest: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    """Return (all_managed_rel_paths, asset_src_by_dst) verified against manifest.json."""
    preserved = {
        str(p).replace("\\", "/").rstrip("/")
        for p in manifest.get("preserved_host_paths", [])
    }
    managed: list[str] = []
    src_by_dst: dict[str, str] = {}
    for item in manifest.get("runtime_assets", []):
        dst = safe_relative_path(str(item.get("dst", "")), "runtime_assets.dst")
        src = safe_relative_path(str(item.get("src", "")), "runtime_assets.src")
        if dst in preserved or any(dst.startswith(p + "/") for p in preserved):
            continue
        managed.append(dst)
        src_by_dst[dst] = src
    for extra in MANAGED_EXTRA_FILES:
        if extra not in managed:
            managed.append(extra)
    return managed, src_by_dst


def load_install_receipt_assets(target_dir: Path) -> dict[str, str]:
    """Load verified per-asset SHA-256 digests from `.agents/forge-install.json` if present."""
    receipt_path = target_dir / ".agents" / "forge-install.json"
    if not receipt_path.is_file():
        return {}
    try:
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    assets = data.get("assets")
    if not isinstance(assets, dict):
        return {}
    return {
        str(k).replace("\\", "/"): str(v).strip().lower()
        for k, v in assets.items()
        if isinstance(v, str) and len(v.strip()) == 64
    }


def is_verified_managed_file(
    target_dir: Path,
    rel: str,
    src_by_dst: dict[str, str],
    runtime_dir: Path,
    receipt_assets: dict[str, str],
) -> tuple[bool, bool]:
    """Return ``(ownership_verified, matches_current_bundle)`` for an existing managed path.

    A file is ownership-verified ONLY if its SHA-256 matches either:
    1. the current bundled runtime asset digest, OR
    2. the digest recorded in `.agents/forge-install.json` at install time (for older versions).
    Metadata JSON files (forge-install.json, controller-version.json) are verified structurally.
    """
    fp = target_dir / rel
    raw = fp.read_bytes()
    actual_sha = sha256_bytes(raw)

    if rel in (".agents/forge-install.json", ".agents/controller-version.json"):
        try:
            meta = json.loads(raw.decode("utf-8"))
            ok_meta = (
                isinstance(meta, dict)
                and meta.get("schema_version") == 1
                and ("manifest_sha256" in meta or meta.get("source_origin") == "agateon-forge")
            )
            return ok_meta, ok_meta
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False, False

    if rel == ".claude/skills/autodev-protocol/SKILL.md":
        bundled_skill = runtime_dir / "skills" / "autodev-protocol" / "SKILL.md"
        bundled_sha = sha256_file(bundled_skill) if bundled_skill.is_file() else ""
        recorded_sha = receipt_assets.get(".agents/skills/autodev-protocol/SKILL.md", "")
        matches_bundle = bool(bundled_sha and actual_sha == bundled_sha)
        verified = matches_bundle or bool(recorded_sha and actual_sha == recorded_sha)
        return verified, matches_bundle

    src_rel = src_by_dst.get(rel)
    bundled_sha = ""
    if src_rel:
        src_p = runtime_dir / src_rel.removeprefix("runtime/")
        if src_p.is_file():
            bundled_sha = sha256_file(src_p)
    recorded_sha = receipt_assets.get(rel, "")
    matches_bundle = bool(bundled_sha and actual_sha == bundled_sha)
    verified = matches_bundle or bool(recorded_sha and actual_sha == recorded_sha)
    return verified, matches_bundle


__all__ = [
    "collect_managed_runtime_paths",
    "is_verified_managed_file",
    "load_install_receipt_assets",
    "sha256_bytes",
    "sha256_file",
]
