"""Agateon Forge thin Python package wrapper (Goal V513-C5).

Exposes the bundled runtime assets under ``agateon_forge._runtime`` and the
``forge`` console entrypoint without polluting top-level ``site-packages``
namespaces (e.g. ``proto`` or ``forge_lib``).
"""

from __future__ import annotations

from importlib import metadata as _metadata
from pathlib import Path

__all__ = ["__version__", "get_runtime_dir", "get_scripts_dir"]


def _resolve_version() -> str:
    try:
        return _metadata.version("agateon-forge")
    except _metadata.PackageNotFoundError:
        version_file = Path(__file__).resolve().parents[2] / "VERSION"
        if version_file.is_file():
            return version_file.read_text(encoding="utf-8").strip()
        return "0.0.0"


__version__ = _resolve_version()


def get_runtime_dir() -> Path:
    """Return the path to the bundled ``runtime/`` assets directory."""
    bundled = Path(__file__).resolve().parent / "_runtime"
    if (bundled / "manifest.json").is_file():
        return bundled
    repo_runtime = Path(__file__).resolve().parents[2] / "runtime"
    if (repo_runtime / "manifest.json").is_file():
        return repo_runtime
    raise FileNotFoundError(
        f"Agateon Forge runtime assets not found at {bundled} or {repo_runtime}"
    )


def get_scripts_dir() -> Path:
    """Return the path to the bundled ``runtime/scripts/`` directory."""
    return get_runtime_dir() / "scripts"
