"""Fail-closed startup compatibility guard for project ``forge_version`` requirements."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from agateon_forge.domain.version import __version__
from agateon_forge.store.config_store import load_config_dict

from .bridge import load_schema_compat


def enforce_project_version_compat(repo_root: Path, argv: list[str]) -> int | None:
    """Fail-closed if the repository's ``.agents/config.json`` requires a newer/incompatible CLI."""
    if os.environ.get("FORGE_SKIP_VERSION_CHECK", "").strip() in ("1", "true", "yes"):
        return None
    if any(tok in ("-h", "--help", "--help-all") for tok in argv):
        return None
    cfg_path = repo_root / ".agents" / "config.json"
    if not cfg_path.is_file():
        return None
    cfg_data = load_config_dict(repo_root)
    req_ver = str(cfg_data.get("forge_version") or "").strip()
    if not req_ver:
        return None
    sc_mod = load_schema_compat()
    compat = sc_mod.check_forge_version_compat(__version__, req_ver)
    if compat["ok"]:
        return None

    if "--json" in argv:
        print(json.dumps({"ok": False, "error": "forge_version_incompatible", **compat}, indent=2))
    else:
        print(f"ERROR: {compat['reason']}", file=sys.stderr)
        if compat.get("remediation"):
            print(f"HINT:  {compat['remediation']}", file=sys.stderr)
    return 2
