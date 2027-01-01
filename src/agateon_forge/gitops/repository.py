"""Determine whether a host repository is Thin-Repo, Vendored, Hybrid, or uninitialized."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agateon_forge.store.config_store import config_path, load_config_dict
from agateon_forge.store.installation import (
    collect_managed_runtime_paths,
    is_verified_managed_file,
    load_install_receipt_assets,
)
from agateon_forge.store.runtime_bundle import get_runtime_dir


def detect_repo_mode(target_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Inspect a repository to determine its install_mode, vendored files, ownership, and drift."""
    managed, src_by_dst = collect_managed_runtime_paths(manifest)
    runtime_dir = get_runtime_dir()
    receipt_assets = load_install_receipt_assets(target_dir)
    present_managed: list[str] = []
    verified_managed: list[str] = []
    unverified_managed: list[str] = []
    drifted_files: list[str] = []
    for rel in managed:
        p = target_dir / rel
        if p.is_file():
            present_managed.append(rel)
            verified, matches_bundle = is_verified_managed_file(
                target_dir, rel, src_by_dst, runtime_dir, receipt_assets
            )
            if verified:
                verified_managed.append(rel)
            else:
                unverified_managed.append(rel)
            if not matches_bundle and rel in src_by_dst:
                drifted_files.append(rel)

    cfg_file = config_path(target_dir)
    cfg_data = load_config_dict(target_dir)
    declared_mode = str(cfg_data.get("install_mode") or "").strip().lower()
    has_scripts = (target_dir / ".agents" / "scripts" / "proto.py").is_file()
    if not cfg_file.is_file() and not present_managed:
        inferred_mode = "uninitialized"
    elif has_scripts and declared_mode == "thin":
        inferred_mode = "hybrid"
    elif has_scripts or len(present_managed) > 0:
        inferred_mode = "vendored"
    else:
        inferred_mode = "thin"

    return {
        "inferred_mode": inferred_mode,
        "declared_mode": declared_mode or None,
        "config": cfg_data,
        "present_managed": present_managed,
        "verified_managed": verified_managed,
        "unverified_managed": unverified_managed,
        "drifted_files": drifted_files,
    }
