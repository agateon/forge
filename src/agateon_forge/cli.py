"""Console entrypoint for the ``forge`` CLI (Goal V513-C5).

Loads the bundled ``runtime/scripts/proto.py`` privately without polluting
global ``site-packages`` with top-level ``proto`` or ``forge_lib`` modules.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

from . import get_scripts_dir


def _has_repo_root_flag(argv: list[str]) -> bool:
    for tok in argv:
        if tok == "--repo-root" or tok.startswith("--repo-root="):
            return True
    return False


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
