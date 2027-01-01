"""Install, vendor, doctor, and upgrade command adapters."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from agateon_forge.cli.contracts import ForgeArgumentParser
from agateon_forge.domain.version import __version__
from agateon_forge.engine.doctor import build_doctor_report
from agateon_forge.engine.installer import install_runtime, install_thin
from agateon_forge.engine.upgrader import upgrade_repository


def handle_install(args: list[str], leading_repo_root: str | None, *, runtime_only: bool = False) -> int:
    prog = "forge init runtime" if runtime_only else "forge install"
    command = "init runtime" if runtime_only else "install"
    desc = (
        "Install bundled Forge runtime assets only (vendored, cross-platform, no Bash/WSL required)."
        if runtime_only
        else "Initialize Forge in a repository (Thin-Repo by default; use --mode vendored for air-gapped sandboxes)."
    )
    parser = ForgeArgumentParser(
        prog=prog,
        description=desc,
        json_mode="--json" in args,
        command=command,
    )
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    if not runtime_only:
        parser.add_argument(
            "--mode",
            choices=("thin", "vendored"),
            default="thin",
            help="Install mode: 'thin' (default, 0 scripts vendored) or 'vendored' (copies runtime scripts into .agents/).",
        )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a JSON setup receipt.",
    )
    ns = parser.parse_args(args)
    if runtime_only:
        return install_runtime(Path(ns.repo_root), json_out=bool(ns.json), runtime_only=True)
    if ns.mode == "thin":
        return install_thin(Path(ns.repo_root), json_out=bool(ns.json))
    return install_runtime(Path(ns.repo_root), json_out=bool(ns.json), runtime_only=False)


def handle_vendor(args: list[str], leading_repo_root: str | None) -> int:
    parser = ForgeArgumentParser(
        prog="forge vendor",
        description="Vendor bundled Forge runtime scripts into .agents/ for air-gapped or bare-sandbox repos.",
        json_mode="--json" in args,
        command="vendor",
    )
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    parser.add_argument("--json", action="store_true", help="Emit a JSON receipt.")
    ns = parser.parse_args(args)
    return install_runtime(
        Path(ns.repo_root),
        json_out=bool(ns.json),
        runtime_only=False,
        update_config_mode=True,
    )


def handle_doctor(args: list[str], leading_repo_root: str | None) -> int:
    parser = ForgeArgumentParser(
        prog="forge doctor",
        description="Inspect Forge installation mode, version compatibility, vendored drift, and host health.",
        json_mode="--json" in args,
        command="doctor",
    )
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    ns = parser.parse_args(args)

    target_dir = Path(ns.repo_root).resolve()
    report = build_doctor_report(target_dir)
    if ns.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"[forge doctor] repo={target_dir}")
        print(f"  cli_version:           {__version__}")
        print(
            f"  install_mode:          {report['install_mode']} "
            f"(declared={report['declared_install_mode'] or 'none'})"
        )
        print(f"  project_forge_version: {report['project_forge_version'] or '(unset)'}")
        compat = report["version_compat"]
        print(f"  version_compat:        {compat['level']} ({compat['reason']})")
        print(
            f"  vendored_files_count:  {report['vendored_files_count']} "
            f"(drifted={report['drifted_files_count']})"
        )
        print(f"  archive_present:       {report['archive_present']} (untouched exemption active)")
        recommendations = report["recommendations"]
        if recommendations:
            print("  recommendations:")
            for rec in recommendations:
                print(f"    - {rec}")
    return 0 if report["ok"] else 1


def handle_upgrade(args: list[str], leading_repo_root: str | None) -> int:
    parser = ForgeArgumentParser(
        prog="forge upgrade",
        description="Upgrade Forge project metadata/CI refs, or migrate vendored repos losslessly to Thin-Repo (--to-thin).",
        json_mode="--json" in args,
        command="upgrade",
    )
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    parser.add_argument(
        "--to",
        dest="target_version",
        default="",
        help="Target Forge version to pin in .agents/config.json and CI workflow refs (defaults to active CLI version).",
    )
    parser.add_argument(
        "--to-thin",
        action="store_true",
        help="Migrate a vendored repository to Thin-Repo mode by removing ownership-verified managed runtime files while preserving all project data.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without writing or removing any files.",
    )
    parser.add_argument(
        "--force-remove-modified",
        action="store_true",
        help="Allow --to-thin to remove managed paths whose content was locally modified or lacks a trusted install digest (still backed up first).",
    )
    parser.add_argument(
        "--backup-dir",
        default="",
        help="Optional directory for recoverable pre-migration backup snapshot (defaults to .tmp/forge-migration-backup-<ts>).",
    )
    parser.add_argument("--json", action="store_true", help="Emit a JSON receipt.")
    ns = parser.parse_args(args)

    target_dir = Path(ns.repo_root).resolve()
    rc, payload = upgrade_repository(
        target_dir,
        target_version_raw=ns.target_version,
        to_thin=bool(ns.to_thin),
        dry_run=bool(ns.dry_run),
        force_remove_modified=bool(ns.force_remove_modified),
        backup_dir=ns.backup_dir,
    )
    if rc != 0:
        if ns.json:
            print(json.dumps(payload, indent=2))
        else:
            msg = payload.get("message") or payload.get("error") or "upgrade failed"
            print(f"ERROR: {msg}", file=sys.stderr)
        return rc

    receipt = payload
    if ns.json:
        print(json.dumps(receipt, indent=2))
    else:
        prefix = "[forge upgrade --dry-run]" if ns.dry_run else "[forge upgrade]"
        print(
            f"{prefix} mode: {receipt['previous_mode']} -> {receipt['target_mode']}, "
            f"forge_version={receipt['target_version']}, "
            f"removed={receipt['removed_files_count']}, updated={len(receipt['updated_files'])}"
        )
        if receipt["updated_files"]:
            print(f"{prefix} updated: {', '.join(receipt['updated_files'])}")
        if receipt["removed_files"]:
            print(
                f"{prefix} removed {len(receipt['removed_files'])} ownership-verified managed runtime file(s)."
            )
        if receipt["preserved_host_paths"]:
            print(f"{prefix} preserved untouched: {', '.join(receipt['preserved_host_paths'])}")
    return 0
