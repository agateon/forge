"""Deterministic project configuration (``.agents/config.json``) persistence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def config_path(repo_root: Path) -> Path:
    return Path(repo_root) / ".agents" / "config.json"


def load_config_dict(repo_root: Path) -> dict[str, Any]:
    """Load ``.agents/config.json``; return an empty dict when absent or unreadable."""
    path = config_path(repo_root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_config_json(repo_root: Path, data: dict[str, Any]) -> Path:
    path = config_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))
    return path


def default_config_fallback_json(
    repo_name: str,
    *,
    install_mode: str,
    forge_version: str,
) -> str:
    """Minimal fallback when the bundled config policy module is unavailable."""
    return (
        json.dumps(
            {
                "schema_version": 1,
                "project_name": repo_name or "YourProject",
                "install_mode": install_mode,
                "forge_version": forge_version,
            },
            indent=2,
        )
        + "\n"
    )
