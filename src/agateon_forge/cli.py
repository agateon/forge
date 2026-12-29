"""Console entrypoint for the ``forge`` CLI (Goal V513-C5, W525-C4).

Loads the bundled ``runtime/scripts/proto.py`` privately without polluting
global ``site-packages`` with top-level ``proto`` or ``forge_lib`` modules,
and provides a pure-Python cross-platform ``forge install`` (alias:
``forge init runtime``) installer that requires zero Bash or WSL on Windows.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__, get_runtime_dir, get_scripts_dir


def _has_repo_root_flag(argv: list[str]) -> bool:
    for tok in argv:
        if tok == "--repo-root" or tok.startswith("--repo-root="):
            return True
    return False


def _extract_leading_repo_root(argv: list[str]) -> tuple[str | None, list[str]]:
    """Strip a leading ``--repo-root`` flag so subcommands work in either flag order."""
    if len(argv) >= 2 and argv[0] == "--repo-root":
        return argv[1], argv[2:]
    if argv and argv[0].startswith("--repo-root="):
        return argv[0].split("=", 1)[1], argv[1:]
    return None, list(argv)


def _safe_rel(raw: str, label: str) -> str:
    norm = raw.replace("\\", "/").strip()
    if not norm or norm.startswith("/") or ".." in norm.split("/"):
        raise ValueError(f"Unsafe relative path for {label}: {raw!r}")
    return norm


def _load_private_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = prev_dont_write


def _default_coordination_payload() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "max_concurrency": 1,
        "fencing_token": 0,
        "plan_revision": 1,
        "plan_revisions": [],
        "active_goals": {},
        "leases": {},
        "resources": {},
        "artifacts": {},
        "frozen_units": {},
        "committed_tx_ids": [],
        "committed_tx_meta": {},
        "integration_queue": [],
        "conflict_history": [],
        "umbrellas": {},
        "goal_commits": {},
    }


def _install_runtime(repo_root: Path, *, json_out: bool = False) -> int:
    """Install bundled Forge runtime assets into ``<repo_root>/.agents/``."""
    target_dir = repo_root.resolve()
    if not target_dir.is_dir():
        msg = f"Target repository root does not exist or is not a directory: {target_dir}"
        if json_out:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    runtime_dir = get_runtime_dir()
    manifest_path = runtime_dir / "manifest.json"
    if not manifest_path.is_file():
        msg = f"Bundled runtime manifest not found at {manifest_path}"
        if json_out:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    manifest_bytes = manifest_path.read_bytes()
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    manifest = json.loads(manifest_bytes.decode("utf-8"))

    runtime_assets = manifest.get("runtime_assets", [])
    if not isinstance(runtime_assets, list) or not runtime_assets:
        raise ValueError("manifest.json contains no runtime_assets entries")

    runtime_digests: dict[str, str] = {}
    for item in runtime_assets:
        src_rel = _safe_rel(str(item.get("src", "")), "runtime_assets.src")
        dst_rel = _safe_rel(str(item.get("dst", "")), "runtime_assets.dst")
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
        runtime_digests[dst_rel] = hashlib.sha256(data).hexdigest()

    # Initialize .agents/config.json only when absent (never clobber host config).
    config_initialized = False
    cfg_path = target_dir / ".agents" / "config.json"
    if not cfg_path.exists():
        cfg_mod_path = target_dir / ".agents" / "scripts" / "forge_lib" / "config_policy.py"
        if cfg_mod_path.is_file():
            cfg_mod = _load_private_module("_agateon_forge_install_cfg", cfg_mod_path)
            default_cfg_json = cfg_mod.render_default_config_json(project_name=target_dir.name or "YourProject")
        else:
            default_cfg_json = json.dumps({"schema_version": 1, "project_name": target_dir.name or "YourProject"}, indent=2) + "\n"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_bytes(default_cfg_json.replace("\r\n", "\n").encode("utf-8"))
        config_initialized = True

    # Initialize unified empty coordination state only when absent and not a legacy v0.4 host.
    coord_initialized = False
    coord_path = target_dir / ".agents" / "coordination.json"
    is_legacy = (target_dir / ".agents" / "lock.json").exists() or (target_dir / ".agents" / "current").exists()
    if not coord_path.exists() and not is_legacy:
        coord_mod_path = target_dir / ".agents" / "scripts" / "forge_lib" / "coordination.py"
        if coord_mod_path.is_file():
            coord_mod = _load_private_module("_agateon_forge_install_coord", coord_mod_path)
            coord_payload = coord_mod._ensure_coord_defaults({})
        else:
            coord_payload = _default_coordination_payload()
        coord_path.parent.mkdir(parents=True, exist_ok=True)
        coord_path.write_bytes((json.dumps(coord_payload, indent=2) + "\n").encode("utf-8"))
        goals_gitkeep = target_dir / ".agents" / "goals" / ".gitkeep"
        if not goals_gitkeep.exists():
            goals_gitkeep.parent.mkdir(parents=True, exist_ok=True)
            goals_gitkeep.write_bytes(b"")
        coord_initialized = True

    identity_rel = ".agents/forge-install.json"
    identity_payload = {
        "schema_version": 1,
        "version": __version__,
        "commit_sha": "",
        "source_ref": f"wheel:{__version__}",
        "source_origin": "agateon-forge",
        "source_dirty": False,
        "offline": True,
        "installed_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "manifest_sha256": manifest_sha256,
        "assets": runtime_digests,
    }
    identity_path = target_dir / identity_rel
    identity_path.parent.mkdir(parents=True, exist_ok=True)
    identity_path.write_bytes((json.dumps(identity_payload, indent=2) + "\n").encode("utf-8"))

    receipt = {
        "ok": True,
        "repo_root": str(target_dir),
        "version": __version__,
        "installed_assets_count": len(runtime_digests),
        "config_initialized": config_initialized,
        "coordination_initialized": coord_initialized,
        "identity_path": identity_rel,
        "manifest_sha256": manifest_sha256,
        "source_origin": "agateon-forge",
    }
    if json_out:
        print(json.dumps(receipt, indent=2))
    else:
        print(
            f"[forge install] Installed {len(runtime_digests)} runtime assets "
            f"(v{__version__}) into {target_dir / '.agents'}"
        )
        print(
            f"[forge install] config_initialized={config_initialized} "
            f"coordination_initialized={coord_initialized} identity={identity_rel}"
        )
    return 0


def _handle_install_command(args: list[str], leading_repo_root: str | None) -> int:
    parser = argparse.ArgumentParser(
        prog="forge install",
        description="Install bundled Forge runtime assets into a repository (cross-platform, no Bash/WSL required).",
    )
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a JSON setup receipt.",
    )
    ns = parser.parse_args(args)
    return _install_runtime(Path(ns.repo_root), json_out=bool(ns.json))


def _load_proto_module() -> Any:
    """Load bundled ``proto.py`` under a private module name."""
    scripts_dir = get_scripts_dir()
    proto_path = scripts_dir / "proto.py"
    if not proto_path.is_file():
        raise FileNotFoundError(f"Bundled proto.py not found at {proto_path}")

    private_name = "_agateon_forge_bundled_proto"
    cached = sys.modules.get(private_name)
    if cached is not None:
        return cached

    # Ensure scripts_dir is temporarily on sys.path so proto.py can resolve its
    # sibling forge_lib package from the bundled runtime tree.
    scripts_str = str(scripts_dir)
    added_path = False
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
        added_path = True

    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location(private_name, proto_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Unable to load spec for bundled proto.py at {proto_path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[private_name] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        sys.modules.pop(private_name, None)
        raise
    finally:
        sys.dont_write_bytecode = prev_dont_write
        if added_path and scripts_str in sys.path:
            # Remove scripts_dir from global sys.path after private loading?
            # Keep it only if proto's lazy imports (like guard_ops/report_ops) need it.
            # Actually proto's submodules load siblings relative to __file__, so
            # we can safely remove scripts_str from sys.path to avoid namespace leaks.
            try:
                sys.path.remove(scripts_str)
            except ValueError:
                pass


def main(argv: list[str] | None = None) -> int:
    """Invoke the bundled Agateon Forge CLI."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    # Pure-Python cross-platform runtime installer:
    #   forge install [--repo-root PATH] [--json]
    #   forge init runtime [--repo-root PATH] [--json]
    leading_root, rest = _extract_leading_repo_root(raw_argv)
    if rest and rest[0] == "install":
        return _handle_install_command(rest[1:], leading_root)
    if len(rest) >= 2 and rest[0] == "init" and rest[1] == "runtime":
        return _handle_install_command(rest[2:], leading_root)

    # When run from a wheel outside a Forge checkout, default --repo-root to cwd
    # instead of site-packages/agateon_forge/.
    effective_argv = list(raw_argv)
    if not _has_repo_root_flag(effective_argv):
        if effective_argv and effective_argv[0] in ("-h", "--help", "--help-all"):
            pass
        elif not effective_argv:
            pass
        else:
            effective_argv = ["--repo-root", os.getcwd(), *effective_argv]

    proto_mod = _load_proto_module()
    return int(proto_mod.main(effective_argv))


if __name__ == "__main__":
    raise SystemExit(main())
