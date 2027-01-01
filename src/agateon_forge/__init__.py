"""Agateon Forge thin Python package wrapper (Goal V513-C5, V6B2-C1).

Exposes the bundled runtime assets under ``agateon_forge._runtime`` and the
``forge`` console entrypoint without polluting top-level ``site-packages``
namespaces (e.g. ``proto`` or ``forge_lib``). Source authority is organized in
six unidirectional layers: domain, store, gitops, runners, engine, cli.
"""

from __future__ import annotations

from .domain.version import __version__
from .store.runtime_bundle import get_runtime_dir, get_scripts_dir

__all__ = ["__version__", "get_runtime_dir", "get_scripts_dir"]
