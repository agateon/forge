"""Lossless Thin-Repo/Vendored upgrade and migration service."""

from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Any

from agateon_forge.domain.entrypoints import (
    DEFAULT_THIN_HOST_ENTRYPOINT_MD,
    PRUNABLE_MANAGED_DIRS,
    merge_forge_pointer_block,
)
from agateon_forge.domain.version import __version__
from agateon_forge.gitops.attributes import ensure_agents_gitattributes
from agateon_forge.gitops.repository import detect_repo_mode
from agateon_forge.gitops.workflows import update_ci_workflow_refs
from agateon_forge.runners.bridge import load_schema_compat
from agateon_forge.store.config_store import config_path
from agateon_forge.store.coordination_store import (
    CoordinationCorruptError,
    find_active_goals_for_migration,
)
from agateon_forge.store.runtime_bundle import load_manifest

from .installer import install_runtime, render_initial_config


def upgrade_repository(
    target_dir: Path,
    *,
    target_version_raw: str = "",
    to_thin: bool = False,
    dry_run: bool = False,
    force_remove_modified: bool = False,
    backup_dir: str = "",
) -> tuple[int, dict[str, Any]]:
    if not target_dir.is_dir():
        msg = f"Target repository root does not exist or is not a directory: {target_dir}"
        return 2, {"ok": False, "error": msg}

    sc_mod = load_schema_compat()
    target_ver_raw = str(target_version_raw or __version__).strip().lstrip("v")
    try:
        target_ver = sc_mod.format_canonical_semver(target_ver_raw)
    except ValueError as exc:
        return 2, {"ok": False, "error": str(exc)}

    manifest, _ = load_manifest()
    info = detect_repo_mode(target_dir, manifest)
    cfg_path = config_path(target_dir)

    preserved_list: list[str] = []
    for p in manifest.get("preserved_host_paths", []):
        rel = str(p).replace("\\", "/")
        if (target_dir / rel.rstrip("/")).exists():
            preserved_list.append(rel)

    removed_files: list[str] = []
    updated_files: list[str] = []
    backup_dir_str = ""

    if to_thin:
        try:
            active_goals = find_active_goals_for_migration(target_dir)
        except CoordinationCorruptError as exc:
            return 2, {
                "ok": False,
                "error": "coordination_corrupt",
                "error_code": "COORDINATION_CORRUPT",
                "message": f"Refusing --to-thin: {exc}",
                "repo_root": str(target_dir),
                "active_goals": [],
                "preserved_host_paths": preserved_list,
            }
        if active_goals:
            msg = (
                f"Refusing --to-thin while active Goal(s) exist ({', '.join(active_goals)}). "
                "Complete and archive the active Goal first (`forge archive` / `proto.py archive`) "
                "so in-flight tasks do not lose vendored script paths mid-Goal."
            )
            return 2, {
                "ok": False,
                "error": "active_goal_in_progress",
                "message": msg,
                "repo_root": str(target_dir),
                "active_goals": active_goals,
                "preserved_host_paths": preserved_list,
            }

        unverified = [r for r in info["unverified_managed"] if not sc_mod.is_archived_path(r)]
        if unverified and not force_remove_modified:
            msg = (
                f"Refusing --to-thin: {len(unverified)} managed path(s) have local modifications "
                f"or lack a verified Forge install digest ({', '.join(unverified[:5])}). "
                "Inspect/preserve your customizations, or re-run with --force-remove-modified "
                "(a recoverable backup snapshot will still be written)."
            )
            return 2, {
                "ok": False,
                "error": "unverified_or_modified_managed_files",
                "message": msg,
                "repo_root": str(target_dir),
                "unverified_or_modified_files": unverified,
                "verified_files_count": len(info["verified_managed"]),
                "preserved_host_paths": preserved_list,
            }

        candidates = [r for r in info["present_managed"] if not sc_mod.is_archived_path(r)]

        # Write recoverable backup snapshot before deleting any file.
        if not dry_run and candidates:
            ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup_root = (
                Path(backup_dir).resolve()
                if backup_dir
                else (target_dir / ".tmp" / f"forge-migration-backup-{ts}")
            )
            backup_root.mkdir(parents=True, exist_ok=True)
            for rel in candidates + [".agents/config.json", "AGENTS.md", "CLAUDE.md"]:
                src_p = target_dir / rel
                if src_p.is_file():
                    dst_p = backup_root / rel
                    dst_p.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_p, dst_p)
            backup_dir_str = str(backup_root)

        for rel in candidates:
            removed_files.append(rel)
            if not dry_run:
                fp = target_dir / rel
                if fp.is_file():
                    fp.unlink()

        if not dry_run:
            for d_rel in PRUNABLE_MANAGED_DIRS:
                dp = target_dir / d_rel
                if dp.is_dir():
                    try:
                        # Only remove if completely empty (never deletes user files).
                        next(dp.iterdir())
                    except StopIteration:
                        dp.rmdir()

        # Update config.json -> install_mode="thin", forge_version=target_ver
        if cfg_path.is_file():
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
        else:
            cfg_data = json.loads(
                render_initial_config(
                    target_dir.name or "YourProject",
                    install_mode="thin",
                    forge_version=target_ver,
                )
            )
        cfg_data["install_mode"] = "thin"
        cfg_data["forge_version"] = target_ver
        updated_files.append(".agents/config.json")
        if not dry_run:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_bytes((json.dumps(cfg_data, indent=2) + "\n").encode("utf-8"))

        # Ensure deterministic LF line endings for .agents/ evidence & state files
        if ensure_agents_gitattributes(target_dir, dry_run=dry_run):
            updated_files.append(".agents/.gitattributes")

        # Update AGENTS.md / CLAUDE.md pointer blocks to Thin-Repo pointers
        # (including legacy un-delimited vendored files without losing custom user prose)
        for doc_rel in ("AGENTS.md", "CLAUDE.md"):
            doc_path = target_dir / doc_rel
            if doc_path.is_file():
                existing = doc_path.read_text(encoding="utf-8")
                merged = merge_forge_pointer_block(
                    existing,
                    DEFAULT_THIN_HOST_ENTRYPOINT_MD,
                    force_update_existing=True,
                    prepend_on_legacy=True,
                )
                if merged != existing:
                    updated_files.append(doc_rel)
                    if not dry_run:
                        doc_path.write_bytes(merged.replace("\r\n", "\n").encode("utf-8"))

        updated_files.extend(update_ci_workflow_refs(target_dir, target_ver, dry_run=dry_run))
        target_mode = "thin"
    elif info["inferred_mode"] == "vendored":
        # Vendored -> Vendored upgrade
        target_mode = "vendored"
        if not dry_run:
            install_runtime(
                target_dir,
                json_out=False,
                runtime_only=True,
                update_config_mode=False,
                emit_output=False,
            )
        if cfg_path.is_file():
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg_data["install_mode"] = "vendored"
            cfg_data["forge_version"] = target_ver
            updated_files.append(".agents/config.json")
            if not dry_run:
                cfg_path.write_bytes((json.dumps(cfg_data, indent=2) + "\n").encode("utf-8"))
        updated_files.extend(update_ci_workflow_refs(target_dir, target_ver, dry_run=dry_run))
    else:
        # Thin -> Thin upgrade (minimal 2-line diff: config.json forge_version + CI ref)
        target_mode = "thin"
        if cfg_path.is_file():
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
        else:
            cfg_data = json.loads(
                render_initial_config(
                    target_dir.name or "YourProject",
                    install_mode="thin",
                    forge_version=target_ver,
                )
            )
        cfg_data["install_mode"] = "thin"
        cfg_data["forge_version"] = target_ver
        updated_files.append(".agents/config.json")
        if not dry_run:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_bytes((json.dumps(cfg_data, indent=2) + "\n").encode("utf-8"))
        updated_files.extend(update_ci_workflow_refs(target_dir, target_ver, dry_run=dry_run))

    receipt: dict[str, Any] = {
        "ok": True,
        "dry_run": bool(dry_run),
        "repo_root": str(target_dir),
        "previous_mode": info["inferred_mode"],
        "target_mode": target_mode,
        "target_version": target_ver,
        "removed_files_count": len(removed_files),
        "removed_files": removed_files,
        "updated_files": updated_files,
        "preserved_host_paths": preserved_list,
        "backup_dir": backup_dir_str,
    }
    return 0, receipt
