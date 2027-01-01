"""Engine layer: orchestrated install, upgrade, diagnostics, and goal control.

May import ``domain``, ``store``, ``gitops``, and ``runners`` only.
"""

from __future__ import annotations

from .doctor import build_doctor_report
from .installer import install_runtime, install_thin, render_initial_config
from .upgrader import upgrade_repository

__all__ = [
    "build_doctor_report",
    "install_runtime",
    "install_thin",
    "render_initial_config",
    "upgrade_repository",
]
