"""Schema compatibility, SemVer/PEP 440 version comparison, and archive-exemption helpers.

Introduced in Forge v0.6.0 (Goal W532-C2/C3) to support Thin-Repo program/data separation:
- Lazy backward-compatible normalization for `.agents/config.json` and `.agents/coordination.json`
  (read-only in memory; never forces disk rewrites on untouched host state).
- Canonical SemVer 2.0.0 + PEP 440 prerelease parsing and startup CLI compatibility checks.
- Untouched exemption helper for `.agents/archive/` historical records.

Stdlib-only, zero external dependencies.
"""

from __future__ import annotations

import copy
import re
from typing import Any

# Accepts SemVer 2.0.0 (e.g. 0.6.0, 0.6.0-alpha.1, 0.6.0-beta.2, 0.6.0-rc.1)
# and PEP 440 wheel forms (e.g. 0.6.0a1, 0.6.0b2, 0.6.0rc1), with optional leading 'v'.
VERSION_RE = re.compile(
    r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-(alpha|beta|rc)\.(0|[1-9]\d*)|(a|b|rc)(0|[1-9]\d*))?$"
)

_PEP440_TO_SEMVER_TAG = {
    "a": "alpha",
    "b": "beta",
    "rc": "rc",
}

_PRE_ORDER = {
    "alpha": 0,
    "beta": 1,
    "rc": 2,
    None: 3,
}

VALID_INSTALL_MODES = {"thin", "vendored"}


def parse_version(raw: str) -> tuple[int, int, int, str | None, int | None]:
    """Parse a SemVer 2.0.0 or PEP 440 version string into a 5-tuple.

    Returns ``(major, minor, patch, pre_tag, pre_num)`` where ``pre_tag`` is one of
    ``'alpha'``, ``'beta'``, ``'rc'``, or ``None`` for a stable release.
    """
    text = str(raw or "").strip()
    m = VERSION_RE.fullmatch(text)
    if not m:
        raise ValueError(f"Unsupported version format: {raw!r}")
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if m.group(4) is not None:
        return major, minor, patch, m.group(4), int(m.group(5))
    if m.group(6) is not None:
        return major, minor, patch, _PEP440_TO_SEMVER_TAG[m.group(6)], int(m.group(7))
    return major, minor, patch, None, None


def format_canonical_semver(raw: str) -> str:
    """Normalize a SemVer or PEP 440 version string into canonical SemVer 2.0.0."""
    major, minor, patch, pre_tag, pre_num = parse_version(raw)
    base = f"{major}.{minor}.{patch}"
    if pre_tag is None:
        return base
    return f"{base}-{pre_tag}.{pre_num}"


def version_sort_key(raw: str) -> tuple[int, int, int, int, int]:
    """Return a total-order comparison key obeying SemVer 2.0.0 precedence."""
    major, minor, patch, pre_tag, pre_num = parse_version(raw)
    return (major, minor, patch, _PRE_ORDER[pre_tag], 0 if pre_num is None else pre_num)


def check_forge_version_compat(cli_version: str, required_version: str) -> dict[str, Any]:
    """Check whether the active ``forge`` CLI version satisfies a project's ``forge_version``.

    Compatibility rules (fail-closed):
    - Empty ``required_version``: always compatible (legacy pre-v0.6 repo).
    - Major version mismatch (e.g. CLI 1.x vs project 0.x, or CLI 0.x vs project 1.x):
      incompatible (error).
    - ``cli_version < required_version``: incompatible (error) so an older CLI never
      misinterprets newer project state schemas.
    - ``cli_version >= required_version`` within the same major version: compatible (ok).
    """
    req = str(required_version or "").strip()
    cli = str(cli_version or "").strip()
    if not req:
        return {
            "ok": True,
            "level": "ok",
            "reason": "no_required_version_declared",
            "cli_version": cli,
            "required_version": "",
            "remediation": "",
        }
    try:
        cli_parsed = parse_version(cli)
        req_parsed = parse_version(req)
    except ValueError as exc:
        return {
            "ok": True,
            "level": "warn",
            "reason": f"unparseable_version: {exc}",
            "cli_version": cli,
            "required_version": req,
            "remediation": "",
        }

    cli_canon = format_canonical_semver(cli)
    req_canon = format_canonical_semver(req)

    if cli_parsed[0] != req_parsed[0]:
        return {
            "ok": False,
            "level": "error",
            "reason": (
                f"Major version mismatch: local forge CLI is {cli_canon}, "
                f"but this repository requires forge_version {req_canon}."
            ),
            "cli_version": cli_canon,
            "required_version": req_canon,
            "remediation": (
                f"Run with matching version: uvx --from 'agateon-forge=={req_canon}' forge ... "
                f"or install agateon-forge=={req_canon}."
            ),
        }

    if version_sort_key(cli_canon) < version_sort_key(req_canon):
        return {
            "ok": False,
            "level": "error",
            "reason": (
                f"Local forge CLI ({cli_canon}) is older than repository required "
                f"forge_version ({req_canon})."
            ),
            "cli_version": cli_canon,
            "required_version": req_canon,
            "remediation": (
                f"Upgrade your CLI: pip install --upgrade agateon-forge "
                f"(or run via uvx --from 'agateon-forge>={req_canon}' forge ...)."
            ),
        }

    return {
        "ok": True,
        "level": "ok",
        "reason": "compatible",
        "cli_version": cli_canon,
        "required_version": req_canon,
        "remediation": "",
    }


def normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Return a lazily normalized copy of `.agents/config.json` without touching disk.

    Old v0.4/v0.5 configs missing `install_mode` or `forge_version` remain 100% valid.
    """
    data = copy.deepcopy(raw) if isinstance(raw, dict) else {}
    try:
        sv = int(data.get("schema_version", 1))
    except (TypeError, ValueError):
        sv = 1
    data["schema_version"] = max(1, sv)

    raw_mode = str(data.get("install_mode") or "").strip().lower()
    if raw_mode in VALID_INSTALL_MODES:
        data["install_mode"] = raw_mode
    elif "install_mode" in data and raw_mode:
        # Unknown mode falls back safely to vendored for backward compatibility.
        data["install_mode"] = "vendored"

    if "forge_version" in data:
        data["forge_version"] = str(data.get("forge_version") or "").strip()

    return data


def normalize_coordination(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Return a lazily normalized copy of `.agents/coordination.json` without touching disk."""
    data = copy.deepcopy(raw) if isinstance(raw, dict) else {}
    defaults: dict[str, Any] = {
        "schema_version": 1,
        "max_concurrency": 1,
        "fencing_token": 0,
        "plan_revision": 1,
        "plan_revisions": [],
        "active_goals": {},
        "leases": {},
        "resources": {},
        "artifacts": {},
        "frozen_units": {},
        "committed_tx_ids": [],
        "committed_tx_meta": {},
        "integration_queue": [],
        "conflict_history": [],
        "umbrellas": {},
        "goal_commits": {},
    }
    for key, default_val in defaults.items():
        if key not in data or data[key] is None:
            data[key] = copy.deepcopy(default_val)
    try:
        data["schema_version"] = max(1, int(data.get("schema_version", 1)))
    except (TypeError, ValueError):
        data["schema_version"] = 1
    return data


def is_archived_path(rel_path: str) -> bool:
    """Return True when ``rel_path`` lies under `.agents/archive/` (untouched exemption)."""
    norm = str(rel_path or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    return norm == ".agents/archive" or norm.startswith(".agents/archive/")
