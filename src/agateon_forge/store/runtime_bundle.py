"""Access to bundled runtime assets and repository templates."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def get_runtime_dir() -> Path:
    """Return the path to the bundled ``runtime/`` assets directory."""
    bundled = Path(__file__).resolve().parents[1] / "_runtime"
    if (bundled / "manifest.json").is_file():
        return bundled
    repo_runtime = Path(__file__).resolve().parents[3] / "runtime"
    if (repo_runtime / "manifest.json").is_file():
        return repo_runtime
    raise FileNotFoundError(
        f"Agateon Forge runtime assets not found at {bundled} or {repo_runtime}"
    )


def get_scripts_dir() -> Path:
    """Return the path to the bundled ``runtime/scripts/`` directory."""
    return get_runtime_dir() / "scripts"


def load_manifest() -> tuple[dict[str, Any], str]:
    runtime_dir = get_runtime_dir()
    manifest_path = runtime_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Bundled runtime manifest not found at {manifest_path}")
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    return manifest, manifest_sha256


def load_template_text(rel_path: str, fallback: str) -> str:
    """Load template text from a repo checkout if available, otherwise use the bundled default."""
    candidate = Path(__file__).resolve().parents[3] / "templates" / rel_path
    if candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    return fallback
