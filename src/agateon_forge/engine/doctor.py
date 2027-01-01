"""Installation health and compatibility diagnostics."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agateon_forge.domain.version import __version__
from agateon_forge.gitops.repository import detect_repo_mode
from agateon_forge.runners.bridge import load_schema_compat
from agateon_forge.store.runtime_bundle import load_manifest


def build_doctor_report(target_dir: Path) -> dict[str, Any]:
    manifest, _ = load_manifest()
    sc_mod = load_schema_compat()
    info = detect_repo_mode(target_dir, manifest)
    cfg = info["config"]
    req_ver = str(cfg.get("forge_version") or "").strip()
    compat = sc_mod.check_forge_version_compat(__version__, req_ver)

    host_files = {
        rel: (target_dir / rel).is_file()
        for rel in (
            ".agents/config.json",
            ".agents/coordination.json",
            ".agents/PLAYBOOK.md",
            "AGENTS.md",
            "CLAUDE.md",
        )
    }
    archive_present = (target_dir / ".agents" / "archive").is_dir()

    recommendations: list[str] = []
    if info["inferred_mode"] == "uninitialized":
        recommendations.append("Run 'forge install' to initialize Thin-Repo Forge project files.")
    elif info["inferred_mode"] == "vendored":
        recommendations.append(
            "Repository uses vendored scripts. Run 'forge upgrade --to-thin --dry-run' to preview lossless migration to Thin-Repo mode."
        )
    elif info["inferred_mode"] == "hybrid":
        recommendations.append(
            "Config declares install_mode='thin' but vendored scripts remain. Run 'forge upgrade --to-thin' to clean managed runtime files."
        )
    if not compat["ok"]:
        recommendations.append(compat["remediation"])
    if info["drifted_files"]:
        recommendations.append(
            f"{len(info['drifted_files'])} vendored runtime file(s) differ from CLI v{__version__}; run 'forge upgrade' or 'forge upgrade --to-thin'."
        )

    return {
        "ok": bool(compat["ok"]) and info["inferred_mode"] != "uninitialized",
        "repo_root": str(target_dir),
        "cli_version": __version__,
        "install_mode": info["inferred_mode"],
        "declared_install_mode": info["declared_mode"],
        "project_forge_version": req_ver,
        "version_compat": compat,
        "vendored_files_count": len(info["present_managed"]),
        "drifted_files_count": len(info["drifted_files"]),
        "drifted_files": info["drifted_files"],
        "archive_present": archive_present,
        "host_files": host_files,
        "recommendations": recommendations,
    }
