"""Version resolution for the Agateon Forge distribution."""

from __future__ import annotations

from importlib import metadata as _metadata
from pathlib import Path


def resolve_version() -> str:
    """Resolve the active Forge version from package metadata or ``VERSION``."""
    try:
        return _metadata.version("agateon-forge")
    except _metadata.PackageNotFoundError:
        version_file = Path(__file__).resolve().parents[3] / "VERSION"
        if version_file.is_file():
            return version_file.read_text(encoding="utf-8").strip()
        return "0.0.0"


VERSION = resolve_version()
__version__ = VERSION
