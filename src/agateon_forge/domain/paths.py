"""Repository-root and safe relative-path parsing shared by all layers."""

from __future__ import annotations

import os
from pathlib import Path


def has_repo_root_flag(argv: list[str]) -> bool:
    for tok in argv:
        if tok == "--repo-root" or tok.startswith("--repo-root="):
            return True
    return False


def extract_repo_root_from_argv(argv: list[str], fallback: str | None = None) -> Path:
    """Find ``--repo-root`` anywhere in ``argv`` (or fall back to ``fallback`` / cwd)."""
    for idx, tok in enumerate(argv):
        if tok == "--repo-root" and idx + 1 < len(argv):
            return Path(argv[idx + 1]).resolve()
        if tok.startswith("--repo-root="):
            return Path(tok.split("=", 1)[1]).resolve()
    return Path(fallback or os.getcwd()).resolve()


def extract_leading_repo_root(argv: list[str]) -> tuple[str | None, list[str]]:
    """Strip a leading ``--repo-root`` flag so subcommands work in either flag order."""
    if len(argv) >= 2 and argv[0] == "--repo-root":
        return argv[1], argv[2:]
    if argv and argv[0].startswith("--repo-root="):
        return argv[0].split("=", 1)[1], argv[1:]
    return None, list(argv)


def safe_relative_path(raw: str, label: str) -> str:
    norm = raw.replace("\\", "/").strip()
    if not norm or norm.startswith("/") or ".." in norm.split("/"):
        raise ValueError(f"Unsafe relative path for {label}: {raw!r}")
    return norm
