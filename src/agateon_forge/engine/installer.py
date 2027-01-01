"""Install bundled Forge runtime assets or initialize Thin-Repo project data."""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

from agateon_forge.domain.entrypoints import (
    DEFAULT_HOST_ENTRYPOINT_MD,
    DEFAULT_PLAYBOOK_MD,
    DEFAULT_THIN_HOST_ENTRYPOINT_MD,
    HOST_ENTRYPOINT_PATHS,
    build_pointer_block,
    merge_forge_pointer_block,
    safe_relative_path,
)
from agateon_forge.domain.version import __version__
from agateon_forge.gitops.attributes import ensure_agents_gitattributes
from agateon_forge.runners.bridge import render_initial_config_json
from agateon_forge.store.config_store import default_config_fallback_json
from agateon_forge.store.coordination_store import init_coordination_if_absent
from agateon_forge.store.installation import sha256_bytes
from agateon_forge.store.runtime_bundle import (
    get_runtime_dir,
    load_manifest,
    load_template_text,
)


def render_initial_config(repo_name: str, *, install_mode: str, forge_version: str) -> str:
    rendered = render_initial_config_json(
        repo_name,
        install_mode=install_mode,
        forge_version=forge_version,
    )
    if rendered is not None:
        return rendered
    return default_config_fallback_json(
        repo_name,
        install_mode=install_mode,
        forge_version=forge_version,
    )


def install_thin(repo_root: Path, *, json_out: bool = False) -> int:
    """Install Forge in Thin-Repo mode (0 scripts vendored; project data only)."""
    target_dir = repo_root.resolve()
    if not target_dir.is_dir():
        msg = f"Target repository root does not exist or is not a directory: {target_dir}"
        if json_out:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    coord_initialized = init_coordination_if_absent(target_dir)
    ensure_agents_gitattributes(target_dir)
    preserved_existing: list[str] = []
    config_initialized = False
    playbook_initialized = False

    # Non-destructively create or merge AGENTS.md and CLAUDE.md thin pointer blocks.
    for doc_rel in ("AGENTS.md", "CLAUDE.md"):
        doc_path = target_dir / doc_rel
        if doc_path.is_file():
            existing = doc_path.read_text(encoding="utf-8")
            merged = merge_forge_pointer_block(existing, DEFAULT_THIN_HOST_ENTRYPOINT_MD)
            preserved_existing.append(doc_rel)
            if merged != existing:
                doc_path.write_bytes(merged.replace("\r\n", "\n").encode("utf-8"))
        else:
            doc_path.write_bytes(
                build_pointer_block(DEFAULT_THIN_HOST_ENTRYPOINT_MD).replace("\r\n", "\n").encode("utf-8")
            )

    # Initialize .agents/PLAYBOOK.md only when absent.
    playbook_path = target_dir / ".agents" / "PLAYBOOK.md"
    if playbook_path.is_file():
        preserved_existing.append(".agents/PLAYBOOK.md")
    else:
        pb_tmpl = load_template_text(".agents/PLAYBOOK.md", DEFAULT_PLAYBOOK_MD)
        playbook_path.parent.mkdir(parents=True, exist_ok=True)
        playbook_path.write_bytes(pb_tmpl.replace("\r\n", "\n").encode("utf-8"))
        playbook_initialized = True

    # Initialize .agents/config.json only when absent (never clobber host config).
    cfg_path = target_dir / ".agents" / "config.json"
    if cfg_path.is_file():
        preserved_existing.append(".agents/config.json")
    else:
        default_cfg_json = render_initial_config(
            target_dir.name or "YourProject",
            install_mode="thin",
            forge_version=__version__,
        )
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_bytes(default_cfg_json.replace("\r\n", "\n").encode("utf-8"))
        config_initialized = True

    next_steps = [
        "Edit .agents/PLAYBOOK.md with your tech stack and test command.",
        "Configure policy and probe capabilities: forge configure --mode single_goal --json && forge probe-capabilities --json",
        "Optional: run 'forge setup-host' once on this machine to register global agent skills (~/.claude/skills, ~/.codex/skills).",
        "Commit installed Forge project files and create your integration branch (e.g. git checkout -b dev/auto-dev && git push -u origin dev/auto-dev).",
        "Check readiness with 'forge doctor' or 'forge status --brief'.",
    ]
    receipt: dict[str, Any] = {
        "ok": True,
        "mode": "thin",
        "install_mode": "thin",
        "repo_root": str(target_dir),
        "version": __version__,
        "installed_assets_count": 0,
        "runtime_assets_count": 0,
        "config_initialized": config_initialized,
        "coordination_initialized": coord_initialized,
        "playbook_initialized": playbook_initialized,
        "host_entrypoints": list(HOST_ENTRYPOINT_PATHS),
        "preserved_existing": preserved_existing,
        "source_origin": "agateon-forge",
        "next_steps": next_steps,
    }
    if json_out:
        print(json.dumps(receipt, indent=2))
    else:
        print(
            f"[forge install] mode=thin (0 scripts vendored, v{__version__}) "
            f"initialized project data in {target_dir / '.agents'}"
        )
        print(
            f"[forge install] config_initialized={config_initialized} "
            f"playbook_initialized={playbook_initialized} "
            f"coordination_initialized={coord_initialized}"
        )
        print("[forge install] Next steps:")
        for idx, step in enumerate(next_steps, start=1):
            print(f"  {idx}. {step}")
    return 0


def install_runtime(
    repo_root: Path,
    *,
    json_out: bool = False,
    runtime_only: bool = False,
    update_config_mode: bool = False,
    emit_output: bool = True,
) -> int:
    """Install bundled Forge runtime assets (vendored mode) into ``<repo_root>``."""
    target_dir = repo_root.resolve()
    if not target_dir.is_dir():
        msg = f"Target repository root does not exist or is not a directory: {target_dir}"
        if json_out:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    runtime_dir = get_runtime_dir()
    try:
        manifest, manifest_sha256 = load_manifest()
    except FileNotFoundError as exc:
        if json_out:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    runtime_assets = manifest.get("runtime_assets", [])
    if not isinstance(runtime_assets, list) or not runtime_assets:
        raise ValueError("manifest.json contains no runtime_assets entries")

    runtime_digests: dict[str, str] = {}
    for item in runtime_assets:
        src_rel = safe_relative_path(str(item.get("src", "")), "runtime_assets.src")
        dst_rel = safe_relative_path(str(item.get("dst", "")), "runtime_assets.dst")
        if not src_rel.startswith("runtime/"):
            raise ValueError(f"runtime_assets src must start with runtime/: {src_rel}")
        if not dst_rel.startswith(".agents/"):
            raise ValueError(f"runtime_assets dst must stay under .agents/: {dst_rel}")
        if dst_rel in {".agents/config.json", ".agents/coordination.json"} or dst_rel.startswith(".agents/goals/"):
            raise ValueError(f"runtime_assets dst must not target preserved host state: {dst_rel}")

        src_path = runtime_dir / src_rel.removeprefix("runtime/")
        if not src_path.is_file():
            raise FileNotFoundError(f"Bundled runtime asset missing: {src_path}")

        data = src_path.read_bytes()
        if len(data) == 0:
            raise ValueError(f"Bundled runtime asset is empty: {src_rel}")
        if dst_rel.endswith(".py"):
            compile(data.decode("utf-8"), dst_rel, "exec")

        dst_path = target_dir / dst_rel
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        # Write raw bytes to preserve UTF-8/LF identically across Windows and POSIX.
        dst_path.write_bytes(data)
        if item.get("executable") and os.name != "nt":
            dst_path.chmod(0o755)
        runtime_digests[dst_rel] = sha256_bytes(data)

    coord_initialized = init_coordination_if_absent(target_dir)
    ensure_agents_gitattributes(target_dir)

    installed_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    controller_rel = ".agents/controller-version.json"
    controller_payload = {
        "schema_version": 1,
        "version": __version__,
        "manifest_sha256": manifest_sha256,
        "source_origin": "agateon-forge",
        "installed_at": installed_at,
        "assets_count": len(runtime_digests),
    }
    controller_path = target_dir / controller_rel
    controller_path.parent.mkdir(parents=True, exist_ok=True)
    controller_path.write_bytes((json.dumps(controller_payload, indent=2) + "\n").encode("utf-8"))

    identity_rel = ".agents/forge-install.json"
    identity_payload = {
        "schema_version": 1,
        "version": __version__,
        "commit_sha": "",
        "source_ref": f"source:{__version__}",
        "source_origin": "agateon-forge",
        "source_dirty": False,
        "offline": True,
        "installed_at": installed_at,
        "manifest_sha256": manifest_sha256,
        "mode": "runtime_only" if runtime_only else "full",
        "assets": runtime_digests,
    }
    identity_path = target_dir / identity_rel
    identity_path.parent.mkdir(parents=True, exist_ok=True)
    identity_path.write_bytes((json.dumps(identity_payload, indent=2) + "\n").encode("utf-8"))

    config_initialized = False
    playbook_initialized = False
    preserved_existing: list[str] = []
    missing_host_entrypoints: list[str] = []
    next_steps: list[str] = []

    if runtime_only:
        missing_host_entrypoints = [rel for rel in HOST_ENTRYPOINT_PATHS if not (target_dir / rel).is_file()]
        if missing_host_entrypoints:
            next_steps.append(
                "Run 'forge install' to add agent-discoverable host entrypoints "
                f"({', '.join(missing_host_entrypoints)})."
            )
    else:
        # Non-destructively create or merge AGENTS.md and CLAUDE.md pointer blocks.
        for doc_rel in ("AGENTS.md", "CLAUDE.md"):
            tmpl = load_template_text(doc_rel, DEFAULT_HOST_ENTRYPOINT_MD)
            doc_path = target_dir / doc_rel
            if doc_path.is_file():
                existing = doc_path.read_text(encoding="utf-8")
                merged = merge_forge_pointer_block(existing, tmpl)
                preserved_existing.append(doc_rel)
                if merged != existing:
                    doc_path.write_bytes(merged.replace("\r\n", "\n").encode("utf-8"))
            else:
                doc_path.write_bytes(build_pointer_block(tmpl).replace("\r\n", "\n").encode("utf-8"))

        # Mirror SKILL.md into .claude/skills/ for Claude Code auto-discovery.
        src_skill = target_dir / ".agents" / "skills" / "autodev-protocol" / "SKILL.md"
        if src_skill.is_file():
            claude_skill = target_dir / ".claude" / "skills" / "autodev-protocol" / "SKILL.md"
            claude_skill.parent.mkdir(parents=True, exist_ok=True)
            claude_skill.write_bytes(src_skill.read_bytes())

        # Initialize .agents/PLAYBOOK.md only when absent.
        playbook_path = target_dir / ".agents" / "PLAYBOOK.md"
        if playbook_path.is_file():
            preserved_existing.append(".agents/PLAYBOOK.md")
        else:
            pb_tmpl = load_template_text(".agents/PLAYBOOK.md", DEFAULT_PLAYBOOK_MD)
            playbook_path.parent.mkdir(parents=True, exist_ok=True)
            playbook_path.write_bytes(pb_tmpl.replace("\r\n", "\n").encode("utf-8"))
            playbook_initialized = True

        # Initialize .agents/config.json only when absent (never clobber host config).
        cfg_path = target_dir / ".agents" / "config.json"
        if cfg_path.is_file():
            preserved_existing.append(".agents/config.json")
        else:
            default_cfg_json = render_initial_config(
                target_dir.name or "YourProject",
                install_mode="vendored",
                forge_version=__version__,
            )
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_bytes(default_cfg_json.replace("\r\n", "\n").encode("utf-8"))
            config_initialized = True

    if update_config_mode:
        cfg_path = target_dir / ".agents" / "config.json"
        if cfg_path.is_file():
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg_data["install_mode"] = "vendored"
            cfg_data["forge_version"] = __version__
            cfg_path.write_bytes((json.dumps(cfg_data, indent=2) + "\n").encode("utf-8"))

    mode = "runtime_only" if runtime_only else "full"
    receipt: dict[str, Any] = {
        "ok": True,
        "mode": mode,
        "install_mode": "vendored",
        "repo_root": str(target_dir),
        "version": __version__,
        "installed_assets_count": len(runtime_digests),
        "runtime_assets_count": len(runtime_digests),
        "config_initialized": config_initialized,
        "coordination_initialized": coord_initialized,
        "playbook_initialized": playbook_initialized,
        "identity_path": identity_rel,
        "controller_version_path": controller_rel,
        "manifest_sha256": manifest_sha256,
        "source_origin": "agateon-forge",
    }
    if runtime_only:
        receipt["missing_host_entrypoints"] = missing_host_entrypoints
        receipt["next_steps"] = next_steps
    else:
        full_next_steps = [
            "Edit .agents/PLAYBOOK.md with your tech stack and test command.",
            "Configure policy and probe capabilities: python3 .agents/scripts/proto.py configure --mode single_goal --json && python3 .agents/scripts/proto.py probe-capabilities --json",
            "Commit installed Forge files and create your integration branch (e.g. git checkout -b dev/auto-dev && git push -u origin dev/auto-dev).",
            "Check readiness with 'forge status --brief' (or ask your AI agent to start your first Goal).",
        ]
        receipt["host_entrypoints"] = list(HOST_ENTRYPOINT_PATHS)
        receipt["preserved_existing"] = preserved_existing
        receipt["next_steps"] = full_next_steps

    if not emit_output:
        return 0
    if json_out:
        print(json.dumps(receipt, indent=2))
    else:
        print(
            f"[forge install] mode={mode} installed {len(runtime_digests)} runtime assets "
            f"(v{__version__}) into {target_dir / '.agents'}"
        )
        if runtime_only and next_steps:
            for step in next_steps:
                print(f"[forge init runtime] next_step: {step}")
        else:
            print(
                f"[forge install] config_initialized={config_initialized} "
                f"playbook_initialized={playbook_initialized} "
                f"coordination_initialized={coord_initialized} identity={identity_rel}"
            )
            print("[forge install] Next steps:")
            for idx, step in enumerate(receipt["next_steps"], start=1):
                print(f"  {idx}. {step}")
    return 0
