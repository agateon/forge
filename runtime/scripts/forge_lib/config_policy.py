"""Configuration, project policy, and minimal project-state persistence helpers.

Extracted incrementally from `runtime/scripts/proto.py` (Forge v0.4.0 §10.1).
Stdlib-only, zero external dependencies.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "protocol": {
        "lease_minutes": 45,
        "max_fail_count": 3,
        "max_review_rounds": 2,
        "max_decisions_lines": 80,
        "doc_only_globs": ["*.md", "docs/**/*.md"],
        "protected_docs": [
            ".agents/current/GOAL.md",
            ".agents/current/ACCEPTANCE.json",
            ".agents/config.json",
            ".agents/project-state.json",
        ],
        "state_files_prefix": ".agents/current/",
    },
    "project_policy": {
        "mode": "single_goal",
        "authorization_revoked": False,
        "explicit_stop": False,
        "authorization_ref": "",
        "allowed_sources": ["design_doc", "github_issue", "pr_review"],
        "input_sources": {
            "design_globs": [],
            "external_feed": "",
            "writeback_sink": "",
        },
    },
}

VALID_PROJECT_MODES = {"single_goal", "bounded_continuous"}
VALID_SOURCE_DISPOSITIONS = {
    "accepted_current",
    "queued_next",
    "rejected_duplicate",
    "rejected_invalid",
    "out_of_scope",
    "resolved",
}
VALID_WRITEBACK_STATES = {"pending", "completed", "failed"}
VALID_DELIVERY_STATES = {"merged", "released", "deployed"}


def load_config(repo_root: Path) -> dict[str, Any]:
    """Load `.agents/config.json` merged with safe `DEFAULT_CONFIG` defaults."""
    cfg_path = repo_root / ".agents/config.json"
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    if cfg_path.is_file():
        user_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        for k, v in user_cfg.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k].update(v)
            else:
                merged[k] = v
    return merged


def load_project_state(repo_root: Path) -> dict[str, Any]:
    """Load minimal `.agents/project-state.json` index (never duplicates full Issues/Tasks/locks)."""
    ps_path = repo_root / ".agents/project-state.json"
    default: dict[str, Any] = {
        "schema_version": 1,
        "authorization_ref": "",
        "last_completed_goal": "",
        "last_archived_goal": "",
        "sources": {},
        "pending_writebacks": [],
    }
    if not ps_path.is_file():
        return default
    raw = json.loads(ps_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return default
    merged = dict(default)
    merged.update(raw)
    if not isinstance(merged.get("sources"), dict):
        merged["sources"] = {}
    if not isinstance(merged.get("pending_writebacks"), list):
        merged["pending_writebacks"] = []
    return merged


def save_project_state(repo_root: Path, state: dict[str, Any]) -> Path:
    """Persist minimal `.agents/project-state.json` index."""
    ps_path = repo_root / ".agents/project-state.json"
    ps_path.parent.mkdir(parents=True, exist_ok=True)
    ps_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return ps_path


def load_project_policy(repo_root: Path) -> dict[str, Any]:
    """Load and normalize `project_policy` from `.agents/config.json`."""
    cfg = load_config(repo_root)
    raw = cfg.get("project_policy") or {}
    base = json.loads(json.dumps(DEFAULT_CONFIG["project_policy"]))
    if isinstance(raw, dict):
        for k, v in raw.items():
            if k == "input_sources" and isinstance(v, dict) and isinstance(base.get("input_sources"), dict):
                base["input_sources"].update(v)
            else:
                base[k] = v
    mode = str(base.get("mode", "single_goal")).strip()
    if mode not in VALID_PROJECT_MODES:
        mode = "single_goal"
    base["mode"] = mode
    base["authorization_revoked"] = bool(base.get("authorization_revoked", False))
    base["explicit_stop"] = bool(base.get("explicit_stop", False))
    base["authorization_ref"] = str(base.get("authorization_ref", "")).strip()
    allowed = base.get("allowed_sources")
    base["allowed_sources"] = [str(x).strip() for x in allowed if str(x).strip()] if isinstance(allowed, list) else []
    raw_sources = base.get("input_sources")
    merged_sources: dict[str, Any] = {
        "design_globs": [],
        "external_feed": "",
        "writeback_sink": "",
    }
    if isinstance(raw_sources, dict):
        merged_sources.update(raw_sources)
    raw_globs = merged_sources.get("design_globs")
    merged_sources["design_globs"] = (
        [str(x).strip() for x in raw_globs if str(x).strip()]
        if isinstance(raw_globs, list)
        else []
    )
    merged_sources["external_feed"] = str(merged_sources.get("external_feed") or "").strip()
    merged_sources["writeback_sink"] = str(merged_sources.get("writeback_sink") or "").strip()
    base["input_sources"] = merged_sources
    return base
