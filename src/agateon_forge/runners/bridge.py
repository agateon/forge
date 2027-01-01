"""Load and invoke bundled runtime scripts under private module names."""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from typing import Any

from agateon_forge.store.runtime_bundle import get_scripts_dir


def load_private_module(name: str, path: Path, *, with_scripts_path: bool = False) -> Any:
    scripts_str = str(get_scripts_dir())
    added_path = False
    if with_scripts_path and scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
        added_path = True

    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        if added_path and scripts_str in sys.path:
            sys.path.remove(scripts_str)
        raise ImportError(f"Unable to load spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = prev_dont_write
        if added_path and scripts_str in sys.path:
            try:
                sys.path.remove(scripts_str)
            except ValueError:
                pass


def load_schema_compat() -> Any:
    sc_path = get_scripts_dir() / "forge_lib" / "schema_compat.py"
    return load_private_module("_agateon_forge_schema_compat", sc_path)


def render_initial_config_json(repo_name: str, *, install_mode: str, forge_version: str) -> str | None:
    """Render the authoritative default config via bundled config_policy when available."""
    cfg_mod_path = get_scripts_dir() / "forge_lib" / "config_policy.py"
    if not cfg_mod_path.is_file():
        return None
    cfg_mod = load_private_module("_agateon_forge_install_cfg", cfg_mod_path)
    return str(
        cfg_mod.render_default_config_json(
            project_name=repo_name or "YourProject",
            install_mode=install_mode,
            forge_version=forge_version,
        )
    )


def load_proto_module() -> Any:
    """Load bundled ``proto.py`` under a private module name."""
    scripts_dir = get_scripts_dir()
    proto_path = scripts_dir / "proto.py"
    if not proto_path.is_file():
        raise FileNotFoundError(f"Bundled proto.py not found at {proto_path}")

    private_name = "_agateon_forge_bundled_proto"
    cached = sys.modules.get(private_name)
    if cached is not None:
        return cached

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
            try:
                sys.path.remove(scripts_str)
            except ValueError:
                pass


def load_user_control_module() -> Any:
    scripts_dir = get_scripts_dir()
    scripts_str = str(scripts_dir)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    return importlib.import_module("forge_lib.user_control")


def run_bundled_proto(proto_args: list[str]) -> int:
    proto_mod = load_proto_module()
    return int(proto_mod.main(proto_args))


def run_bundled_hygiene(effective_args: list[str]) -> int:
    hygiene_path = get_scripts_dir() / "hygiene_check.py"
    mod = load_private_module("_agateon_forge_bundled_hygiene", hygiene_path, with_scripts_path=True)
    return int(mod.main(effective_args))


def run_bundled_loop(repo_root: Path, args: list[str]) -> int:
    loop_path = get_scripts_dir() / "forge-loop.py"
    mod = load_private_module("_agateon_forge_bundled_loop", loop_path, with_scripts_path=True)
    if hasattr(mod, "REPO_ROOT"):
        mod.REPO_ROOT = repo_root
    return int(mod.main(args))


def run_bundled_connector(effective_args: list[str]) -> int:
    conn_path = get_scripts_dir() / "connector_turn.py"
    mod = load_private_module("_agateon_forge_bundled_connector", conn_path, with_scripts_path=True)
    prev_argv = sys.argv
    sys.argv = ["forge connector", *effective_args]
    try:
        return int(mod.main())
    finally:
        sys.argv = prev_argv
