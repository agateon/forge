"""Unified authoritative state, v0.4.8 -> v0.5 migration, six-tuple trusted identity,
and authority obligation-inheritance guards for Forge v0.5+.

100% project-agnostic, Python 3.11+ stdlib-only (zero third-party dependencies).
Implements docs/research/v0.5-unified-product-architecture.md (§3, §5.1, §5.2, §8.1).
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

COORDINATION_REL = ".agents/coordination.json"
GOALS_DIR_REL = ".agents/goals"
LEGACY_CURRENT_REL = ".agents/current"
LEGACY_LOCK_REL = ".agents/lock.json"

AUTHORITATIVE_GOAL_FILENAMES = frozenset({
    "TASKS.yaml",
    "PROGRESS.jsonl",
    "HANDOFF.md",
    "RELEASE.json",
})

UNIFIED_GOAL_AUTHORITATIVE_RE = re.compile(
    r"^\.agents/goals/[^/]+/(?:TASKS\.yaml|PROGRESS\.jsonl|HANDOFF\.md|RELEASE\.json)$"
)

EXPERIENTIAL_OBLIGATION_KINDS = frozenset({
    "visual",
    "interactive",
    "performance",
    "model_behavior",
    "experiential",
    "non_deterministic",
})

ALLOWED_REUSE_CHANGE_KINDS = frozenset({
    "coordination_only",
    "unrelated_coordination",
    "none",
})

OBLIGATION_ID_RE = re.compile(r"\b([A-Z][A-Z0-9]*\d+-C\d+)\b")
EXACT_OBLIGATION_ID_RE = re.compile(r"^[A-Z][A-Z0-9]*\d+-C\d+$")

BUILD_TEST_CONFIG_FILENAMES = frozenset({
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "pytest.ini",
    "tox.ini",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "tsconfig.json",
    "Makefile",
    "Cargo.toml",
    "Cargo.lock",
    "go.mod",
    "go.sum",
    "requirements.txt",
})

DEFAULT_SHARED_CONTRACT_PATHS: tuple[str, ...] = (
    "VERSION",
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "pytest.ini",
    "tox.ini",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "tsconfig.json",
    "Cargo.toml",
    "Cargo.lock",
    "go.mod",
    "go.sum",
    "requirements.txt",
    "Makefile",
    "runtime/scripts/forge_lib/coordination.py",
    "runtime/scripts/proto.py",
    ".agents/config.json",
    ".agents/goals/*/GOAL.md",
    ".agents/goals/*/ACCEPTANCE.json",
    ".agents/current/GOAL.md",
    ".agents/current/ACCEPTANCE.json",
)


def _scope_glob_to_regex(pattern: str) -> re.Pattern[str]:
    i = 0
    n = len(pattern)
    out: list[str] = ["^"]
    while i < n:
        if pattern[i : i + 3] == "**/":
            out.append("(?:.*/)?")
            i += 3
        elif pattern[i : i + 2] == "**":
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def _scope_path_matches(rel_path: str, pattern: str) -> bool:
    p = _normalize_rel_path(rel_path)
    raw_pat = str(pattern or "").replace("\\", "/").strip()
    while raw_pat.startswith("./"):
        raw_pat = raw_pat[2:]
    if not p or not raw_pat:
        return False
    if raw_pat.endswith("/"):
        return p == raw_pat.rstrip("/") or p.startswith(raw_pat)
    norm_pat = raw_pat.rstrip("/")
    if p == norm_pat:
        return True
    if "*" not in norm_pat and "?" not in norm_pat and p.startswith(norm_pat + "/"):
        return True
    return bool(_scope_glob_to_regex(norm_pat).match(p))


def _path_matches_any_scope(rel_path: str, patterns: list[str] | tuple[str, ...] | None) -> bool:
    if not patterns:
        return False
    return any(_scope_path_matches(rel_path, pat) for pat in patterns if str(pat or "").strip())


def _sha256_json(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _normalize_rel_path(rel_path: str) -> str:
    norm = str(rel_path or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.rstrip("/")


def is_unified_state(repo_root: Path) -> bool:
    """Return True when the repository uses unified v0.5 state (.agents/coordination.json)."""
    return (Path(repo_root) / COORDINATION_REL).is_file()


def load_coordination(repo_root: Path) -> dict[str, Any]:
    """Load `.agents/coordination.json` if present; otherwise return an empty dict."""
    coord_path = Path(repo_root) / COORDINATION_REL
    if not coord_path.is_file():
        return {}
    try:
        data = json.loads(coord_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def resolve_active_goal_dir(repo_root: Path, goal_id: str | None = None) -> Path:
    """Resolve the active goal directory across v0.5 unified and v0.4.8 legacy layouts.

    - Post-migration (`.agents/coordination.json` present): returns `.agents/goals/<goal_id>/`.
    - Pre-migration (legacy v0.4.8): returns `.agents/current/`.
    """
    root = Path(repo_root)
    if not is_unified_state(root):
        return root / LEGACY_CURRENT_REL

    coord = load_coordination(root)
    active_goals = coord.get("active_goals")
    if isinstance(active_goals, dict) and active_goals:
        if goal_id:
            entry = active_goals.get(goal_id)
            if isinstance(entry, dict) and entry.get("goal_dir"):
                return root / _normalize_rel_path(str(entry["goal_dir"]))
            return root / GOALS_DIR_REL / goal_id

        # Prefer first ACTIVE goal (deterministic sorted order), else first registered goal.
        for gid in sorted(active_goals):
            entry = active_goals.get(gid)
            if isinstance(entry, dict) and str(entry.get("status", "")).upper() == "ACTIVE":
                goal_dir = entry.get("goal_dir") or f"{GOALS_DIR_REL}/{gid}"
                return root / _normalize_rel_path(str(goal_dir))
        first_gid = sorted(active_goals)[0]
        first_entry = active_goals.get(first_gid)
        if isinstance(first_entry, dict) and first_entry.get("goal_dir"):
            return root / _normalize_rel_path(str(first_entry["goal_dir"]))
        return root / GOALS_DIR_REL / first_gid

    if goal_id:
        return root / GOALS_DIR_REL / goal_id

    goals_root = root / GOALS_DIR_REL
    if goals_root.is_dir():
        subdirs = sorted(p for p in goals_root.iterdir() if p.is_dir())
        if len(subdirs) == 1:
            return subdirs[0]
    return goals_root


def resolve_active_goal_rel(repo_root: Path, goal_id: str | None = None) -> str:
    """Return the repo-relative POSIX path of the active goal directory."""
    root = Path(repo_root).resolve()
    target = resolve_active_goal_dir(root, goal_id=goal_id).resolve()
    try:
        return target.relative_to(root).as_posix()
    except ValueError:
        return LEGACY_CURRENT_REL


def is_authoritative_state_path(rel_path: str) -> bool:
    """Return True if `rel_path` is a Driver-owned authoritative protocol state file.

    Covers both legacy v0.4.8 (`.agents/lock.json`, `.agents/current/{TASKS.yaml,
    PROGRESS.jsonl,HANDOFF.md,RELEASE.json}`) and unified v0.5 (`.agents/coordination.json`,
    `.agents/goals/<goal_id>/{TASKS.yaml,PROGRESS.jsonl,HANDOFF.md,RELEASE.json}`).
    """
    norm = _normalize_rel_path(rel_path)
    if norm in {LEGACY_LOCK_REL, COORDINATION_REL}:
        return True
    if norm.startswith(f"{LEGACY_CURRENT_REL}/"):
        name = norm[len(LEGACY_CURRENT_REL) + 1 :]
        return "/" not in name and name in AUTHORITATIVE_GOAL_FILENAMES
    return bool(UNIFIED_GOAL_AUTHORITATIVE_RE.match(norm))


def _detect_legacy_goal_id(cur_dir: Path) -> str:
    """Detect goal_id from legacy `.agents/current/TASKS.yaml` or `GOAL.md`."""
    tasks_file = cur_dir / "TASKS.yaml"
    if tasks_file.is_file():
        for line in tasks_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r"^\s*goal_id\s*:\s*['\"]?([A-Za-z0-9_.-]+)['\"]?\s*(?:#.*)?$", line)
            if m and m.group(1):
                return m.group(1).strip()

    goal_file = cur_dir / "GOAL.md"
    if goal_file.is_file():
        for line in goal_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r"^#\s+Goal\s+([A-Z][A-Z0-9]*\d+)\b", line.strip())
            if m:
                return m.group(1).strip()

    return ""


_MD_LINK_RE = re.compile(r"(!?\[[^\]]*\]\()([^)]+)(\))")


def _adjust_migrated_markdown_links(repo_root: Path, target_goal_dir: Path) -> list[str]:
    """Adjust repo-root-relative Markdown links when moving .agents/current/*.md to .agents/goals/<id>/*.md."""
    resolved_root = repo_root.resolve()
    adjusted: list[str] = []
    for fname in ("GOAL.md", "DECISIONS.md", "HANDOFF.md"):
        md_path = target_goal_dir / fname
        if not md_path.is_file():
            continue
        original = md_path.read_text(encoding="utf-8")
        lines = original.splitlines(keepends=True)
        in_fence = False
        out_lines: list[str] = []
        changed = False
        for line in lines:
            stripped = line.lstrip()
            if stripped.startswith(("```", "~~~")):
                in_fence = not in_fence
                out_lines.append(line)
                continue
            if in_fence:
                out_lines.append(line)
                continue

            def _repl(match: re.Match[str]) -> str:
                nonlocal changed
                prefix, raw_inside, suffix = match.group(1), match.group(2), match.group(3)
                s = raw_inside.strip()
                if not s or s.startswith(("#", "http://", "https://", "mailto:")):
                    return match.group(0)
                wrapped = s.startswith("<") and ">" in s
                if wrapped:
                    target = s[1 : s.index(">")].strip()
                    rest = s[s.index(">") + 1 :]
                else:
                    parts = s.split(None, 1)
                    target = parts[0]
                    rest = (" " + parts[1]) if len(parts) > 1 else ""
                if not target.startswith("../"):
                    return match.group(0)
                target_no_anchor, *anchor_parts = target.split("#", 1)
                if not target_no_anchor:
                    return match.group(0)
                try:
                    cur_resolved = (md_path.parent / target_no_anchor).resolve()
                    adj_target_no_anchor = "../" + target_no_anchor
                    adj_resolved = (md_path.parent / adj_target_no_anchor).resolve()
                except OSError:
                    return match.group(0)
                if not cur_resolved.exists() and adj_resolved.exists() and adj_resolved.is_relative_to(resolved_root):
                    new_target = adj_target_no_anchor + (f"#{anchor_parts[0]}" if anchor_parts else "")
                    changed = True
                    if wrapped:
                        return f"{prefix}<{new_target}>{rest}{suffix}"
                    return f"{prefix}{new_target}{rest}{suffix}"
                return match.group(0)

            out_lines.append(_MD_LINK_RE.sub(_repl, line))
        if changed:
            md_path.write_text("".join(out_lines), encoding="utf-8")
            adjusted.append(md_path.relative_to(repo_root).as_posix())
    return adjusted


def migrate_v048_to_v05(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """One-time idempotent migration from v0.4.8 (`.agents/current/` + `.agents/lock.json`)
    to unified v0.5 state (`.agents/coordination.json` + `.agents/goals/<goal_id>/`).

    Preserves all files under `.agents/current/` (including `evidence/`) and monotonic
    `fencing_token`, then removes `.agents/current/` and `.agents/lock.json` cleanly so
    ZERO dual state remains. Re-running on an already-migrated repo is a clean no-op.
    """
    root = Path(repo_root)
    coord_file = root / COORDINATION_REL
    cur_dir = root / LEGACY_CURRENT_REL
    lock_file = root / LEGACY_LOCK_REL

    has_coord = coord_file.is_file()
    has_legacy = cur_dir.exists() or lock_file.exists()

    if has_coord and not has_legacy:
        existing = load_coordination(root)
        active = existing.get("active_goals") or {}
        first_gid = sorted(active)[0] if isinstance(active, dict) and active else ""
        return {
            "status": "already_migrated",
            "migrated": False,
            "dual_state_detected": False,
            "goal_id": first_gid,
            "goal_dir": f"{GOALS_DIR_REL}/{first_gid}" if first_gid else "",
            "fencing_token": int(existing.get("fencing_token", 0) or 0),
            "coordination_path": COORDINATION_REL,
            "coordination": existing,
        }

    if has_coord and has_legacy:
        raise ValueError(
            "DUAL_STATE_DETECTED: both .agents/coordination.json and legacy "
            ".agents/current or .agents/lock.json exist; resolve dual state before migrating."
        )

    old_lock: dict[str, Any] = {}
    if lock_file.is_file():
        parsed = json.loads(lock_file.read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
            old_lock = parsed

    fencing_token = int(old_lock.get("fencing_token", old_lock.get("epoch", 0)) or 0)
    legacy_status = str(old_lock.get("status", "halted")).strip().lower()

    resolved_gid = (goal_id or "").strip() or (_detect_legacy_goal_id(cur_dir) if cur_dir.is_dir() else "")

    active_goals: dict[str, dict[str, Any]] = {}
    leases: dict[str, dict[str, Any]] = {}

    if resolved_gid:
        goal_status = "COMPLETED" if legacy_status == "completed" else "ACTIVE"
        active_goals[resolved_gid] = {
            "status": goal_status,
            "umbrella_ref": None,
            "goal_dir": f"{GOALS_DIR_REL}/{resolved_gid}",
        }
        if legacy_status in {"locked", "releasing"} and old_lock.get("task_id"):
            unit_key = f"{resolved_gid}/{old_lock['task_id']}"
            leases[unit_key] = {
                "owner": str(old_lock.get("owner", "")),
                "lease_epoch": fencing_token,
                "base_sha": str(old_lock.get("base_sha", "")),
                "plan_revision": 1,
                "resources": [],
                "acquired_at": str(old_lock.get("acquired_at", "")),
                "heartbeat_at": str(old_lock.get("heartbeat_at", "")),
                "expires_at": str(old_lock.get("expire_at", "")),
            }

    coord: dict[str, Any] = {
        "schema_version": 1,
        "max_concurrency": 1,
        "fencing_token": fencing_token,
        "active_goals": active_goals,
        "leases": leases,
        "resources": {},
        "committed_tx_ids": [],
    }

    if dry_run:
        return {
            "status": "dry_run",
            "migrated": False,
            "dual_state_detected": False,
            "goal_id": resolved_gid,
            "goal_dir": f"{GOALS_DIR_REL}/{resolved_gid}" if resolved_gid else "",
            "fencing_token": fencing_token,
            "coordination_path": COORDINATION_REL,
            "coordination": coord,
        }

    (root / ".agents").mkdir(parents=True, exist_ok=True)
    adjusted_link_files: list[str] = []

    if resolved_gid and cur_dir.is_dir():
        target_goal_dir = root / GOALS_DIR_REL / resolved_gid
        if target_goal_dir.exists():
            raise ValueError(
                f"TARGET_GOAL_DIR_EXISTS: {GOALS_DIR_REL}/{resolved_gid} already exists."
            )
        target_goal_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(cur_dir), str(target_goal_dir))
        adjusted_link_files = _adjust_migrated_markdown_links(root, target_goal_dir)
    elif cur_dir.exists():
        # Dormant repo with no active goal: remove empty/dormant .agents/current
        if cur_dir.is_dir():
            shutil.rmtree(cur_dir)
        else:
            cur_dir.unlink()

    coord_file.write_text(
        json.dumps(coord, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    if lock_file.exists():
        lock_file.unlink()

    return {
        "status": "migrated",
        "migrated": True,
        "dual_state_detected": False,
        "goal_id": resolved_gid,
        "goal_dir": f"{GOALS_DIR_REL}/{resolved_gid}" if resolved_gid else "",
        "fencing_token": fencing_token,
        "adjusted_link_files": adjusted_link_files,
        "coordination_path": COORDINATION_REL,
        "coordination": coord,
    }


def build_trusted_identity(
    *,
    candidate_sha: str,
    parent_base_sha: str,
    product_tree_digest: str,
    goal_id: str,
    task_id: str,
    plan_revision: int,
    goal_obligation_digest: str,
    owner: str,
    lease_epoch: int,
    authority_scope: list[str] | tuple[str, ...],
    artifact_deps: list[dict[str, Any]] | None = None,
    env_fingerprint: str = "",
    source_provider: str = "local",
    workflow_ref: str = "",
    run_id: str = "",
    run_attempt: int = 1,
    build_test_config_digest: str = "",
    trusted_controller_sha: str = "",
    obligation_and_contract_digest: str = "",
    dep_digests: dict[str, str] | list[str] | tuple[str, ...] | str = (),
) -> dict[str, Any]:
    """Construct the six-tuple trusted identity record (v0.5 architecture §5.1)."""
    vid = compute_verification_input_digest(
        product_tree_digest=product_tree_digest,
        build_test_config_digest=build_test_config_digest,
        trusted_controller_sha=trusted_controller_sha,
        obligation_and_contract_digest=obligation_and_contract_digest or goal_obligation_digest,
        dep_digests=dep_digests,
        env_fingerprint=env_fingerprint,
    )
    return {
        "schema_version": 1,
        "candidate_identity": {
            "candidate_sha": str(candidate_sha).strip(),
            "parent_base_sha": str(parent_base_sha).strip(),
            "product_tree_digest": str(product_tree_digest).strip(),
        },
        "plan_obligation_identity": {
            "goal_id": str(goal_id).strip(),
            "task_id": str(task_id).strip(),
            "plan_revision": int(plan_revision),
            "goal_obligation_digest": str(goal_obligation_digest).strip(),
        },
        "lease_identity": {
            "owner": str(owner).strip(),
            "lease_epoch": int(lease_epoch),
            "authority_scope": sorted(str(x).strip() for x in authority_scope if str(x).strip()),
        },
        "artifact_dep_identity": list(artifact_deps or []),
        "environment_source_identity": {
            "env_fingerprint": str(env_fingerprint).strip(),
            "source_provider": str(source_provider).strip(),
            "workflow_ref": str(workflow_ref).strip(),
            "run_id": str(run_id).strip(),
            "run_attempt": int(run_attempt),
        },
        "verification_input_identity": {
            "verification_input_digest": vid,
            "product_tree_digest": str(product_tree_digest).strip(),
            "build_test_config_digest": str(build_test_config_digest).strip(),
            "trusted_controller_sha": str(trusted_controller_sha).strip(),
            "obligation_and_contract_digest": str(obligation_and_contract_digest or goal_obligation_digest).strip(),
            "dep_digests": _normalize_dep_digests(dep_digests),
            "env_fingerprint": str(env_fingerprint).strip(),
        },
    }


def _normalize_dep_digests(
    dep_digests: dict[str, str] | list[str] | tuple[str, ...] | str | None,
) -> Any:
    if dep_digests is None:
        return []
    if isinstance(dep_digests, dict):
        return {str(k).strip(): str(v).strip() for k, v in sorted(dep_digests.items())}
    if isinstance(dep_digests, (list, tuple, set)):
        return sorted(str(x).strip() for x in dep_digests)
    return str(dep_digests).strip()


def compute_verification_input_digest(
    product_tree_digest: str,
    build_test_config_digest: str,
    trusted_controller_sha: str,
    obligation_and_contract_digest: str,
    dep_digests: dict[str, str] | list[str] | tuple[str, ...] | str,
    env_fingerprint: str,
    *,
    scope_paths: list[str] | tuple[str, ...] | None = None,
    shared_contract_paths: list[str] | tuple[str, ...] | None = None,
) -> str:
    """Compute the canonical SHA-256 `verification_input_digest` (§5.1).

    H(product_tree_digest, build_test_config_digest, trusted_controller_sha,
      obligation_and_contract_digest, dep_digests, env_fingerprint)

    When `scope_paths` or `shared_contract_paths` are provided, binds the digest
    canonically to those normalized scope/contract paths while keeping the legacy
    six-tuple digest bit-identical when both are omitted.
    """
    payload: dict[str, Any] = {
        "product_tree_digest": str(product_tree_digest).strip(),
        "build_test_config_digest": str(build_test_config_digest).strip(),
        "trusted_controller_sha": str(trusted_controller_sha).strip(),
        "obligation_and_contract_digest": str(obligation_and_contract_digest).strip(),
        "dep_digests": _normalize_dep_digests(dep_digests),
        "env_fingerprint": str(env_fingerprint).strip(),
    }
    if scope_paths is not None or shared_contract_paths is not None:
        payload["scope_paths"] = sorted(
            {_normalize_rel_path(str(p)) for p in (scope_paths or []) if _normalize_rel_path(str(p))}
        )
        payload["shared_contract_paths"] = sorted(
            {_normalize_rel_path(str(p)) for p in (shared_contract_paths or []) if _normalize_rel_path(str(p))}
        )
    return _sha256_json(payload)


def check_evidence_reuse_eligibility(
    prior_digest: str,
    current_digest: str,
    *,
    change_kind: str = "coordination_only",
    obligation_kind: str = "deterministic",
    obligation_kinds: list[str] | tuple[str, ...] | set[str] | None = None,
) -> dict[str, Any]:
    """Determine whether prior verification evidence may be reused (§5.2).

    - Allows deterministic reuse ONLY when `prior_digest == current_digest` byte-for-byte,
      `change_kind` is unrelated coordination churn, AND all obligations are deterministic.
    - Mandates fresh observation on any digest drift, unproven equivalence, or any
      non-deterministic/experiential obligation (`visual`, `interactive`, `performance`,
      `model_behavior`, `experiential`, `non_deterministic`).
    """
    kinds: set[str] = set()
    if obligation_kind:
        kinds.add(str(obligation_kind).strip().lower())
    if obligation_kinds:
        for k in obligation_kinds:
            if str(k).strip():
                kinds.add(str(k).strip().lower())

    blocked_kinds = sorted(kinds & EXPERIENTIAL_OBLIGATION_KINDS)
    if blocked_kinds:
        return {
            "reusable": False,
            "requires_fresh_observation": True,
            "reason": "NON_DETERMINISTIC_OR_EXPERIENTIAL_OBLIGATION",
            "blocked_kinds": blocked_kinds,
        }

    p_dig = str(prior_digest or "").strip()
    c_dig = str(current_digest or "").strip()
    if not p_dig or not c_dig or p_dig != c_dig:
        return {
            "reusable": False,
            "requires_fresh_observation": True,
            "reason": "VERIFICATION_INPUT_DRIFT",
            "prior_digest": p_dig,
            "current_digest": c_dig,
        }

    norm_change = str(change_kind or "").strip().lower()
    if norm_change not in ALLOWED_REUSE_CHANGE_KINDS:
        return {
            "reusable": False,
            "requires_fresh_observation": True,
            "reason": "UNPROVEN_EQUIVALENCE",
            "change_kind": norm_change,
        }

    return {
        "reusable": True,
        "requires_fresh_observation": False,
        "reason": "DETERMINISTIC_DIGEST_MATCH",
        "digest": c_dig,
    }



_JS_TS_EXTS = (".js", ".mjs", ".cjs", ".ts", ".tsx")
_JS_RESOLVE_EXTS = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json")
_SHARED_HARNESS_FILENAMES = ("__init__.py", "conftest.py", "package.json")
_JS_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"]((?:\.\.?)/[^'"]+)['"]"""
    r"""|require\(\s*['"]((?:\.\.?)/[^'"]+)['"]\s*\)""",
    re.MULTILINE,
)


def _list_repo_files_at_ref(repo_root: Path, ref: str) -> set[str]:
    root = Path(repo_root)
    norm_ref = str(ref or "").strip()
    if norm_ref:
        raw = _git_output(root, "ls-tree", "-r", "--name-only", norm_ref)
        files = {_normalize_rel_path(line) for line in raw.splitlines() if _normalize_rel_path(line)}
        if files:
            return files
    head_raw = _git_output(root, "ls-tree", "-r", "--name-only", "HEAD")
    files = {_normalize_rel_path(line) for line in head_raw.splitlines() if _normalize_rel_path(line)}
    if files:
        return files
    # Fallback to working tree for non-git or uncommitted test fixtures
    found: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {".git", ".tmp", "__pycache__", "node_modules", ".venv"}]
        for fn in filenames:
            rel = Path(dirpath, fn).relative_to(root).as_posix()
            norm = _normalize_rel_path(rel)
            if norm:
                found.add(norm)
    return found


def _read_repo_file_at_ref(repo_root: Path, ref: str, rel_path: str) -> str:
    root = Path(repo_root)
    norm_ref = str(ref or "").strip()
    norm_path = _normalize_rel_path(rel_path)
    if norm_ref:
        proc = subprocess.run(
            ["git", "-C", str(root), "show", f"{norm_ref}:{norm_path}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout
    local_fp = root / norm_path
    if local_fp.is_file():
        try:
            return local_fp.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
    if not norm_ref:
        proc = subprocess.run(
            ["git", "-C", str(root), "show", f"HEAD:{norm_path}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout
    return ""


def _build_python_module_index(all_files: set[str]) -> dict[str, set[str]]:
    index: dict[str, set[str]] = {}
    for p in all_files:
        if not p.endswith(".py"):
            continue
        parts = p[:-3].split("/")
        if not parts:
            continue
        if parts[-1] == "__init__":
            mod_parts = parts[:-1]
        else:
            mod_parts = parts
        if not mod_parts:
            continue
        dotted = ".".join(mod_parts)
        index.setdefault(dotted, set()).add(p)
        if len(mod_parts) >= 2 and mod_parts[0] in {"src", "lib"}:
            index.setdefault(".".join(mod_parts[1:]), set()).add(p)
    return index


_PY_FALLBACK_IMPORT_RE = re.compile(r"(?m)^\s*import\s+([A-Za-z0-9_.,\s]+)")
_PY_FALLBACK_FROM_RE = re.compile(r"(?m)^\s*from\s+(\.*[A-Za-z0-9_.]*)\s+import\s+([A-Za-z0-9_.*,\s()]+)")


def _resolve_python_imports(
    source_text: str,
    cur_path: str,
    all_files: set[str],
    py_index: dict[str, set[str]],
) -> set[str]:
    resolved: set[str] = set()
    cur_dir_parts = cur_path.split("/")[:-1]

    def _add_dotted(mod_name: str) -> None:
        if not mod_name:
            return
        if mod_name in py_index:
            resolved.update(py_index[mod_name])
        parts = mod_name.split(".")
        for i in range(len(parts) - 1, 0, -1):
            prefix = ".".join(parts[:i])
            if prefix in py_index:
                resolved.update(py_index[prefix])

    def _add_rel_parts(parts: list[str]) -> None:
        if not parts:
            return
        joined = "/".join(parts)
        for cand in (f"{joined}.py", f"{joined}/__init__.py"):
            if cand in all_files:
                resolved.add(cand)

    try:
        tree = ast.parse(source_text, filename=cur_path)
    except (SyntaxError, ValueError):
        # Conservative regex fallback so unparseable/syntax-error/null-byte Python files
        # never silently bypass cross-module dependency checks.
        cleaned = source_text.replace("\x00", "")
        for m in _PY_FALLBACK_IMPORT_RE.finditer(cleaned):
            for chunk in m.group(1).split(","):
                name = chunk.strip().split()[0] if chunk.strip() else ""
                _add_dotted(name)
        for m in _PY_FALLBACK_FROM_RE.finditer(cleaned):
            raw_mod = m.group(1).strip()
            names_raw = m.group(2).replace("(", " ").replace(")", " ")
            aliases = [c.strip().split()[0] for c in names_raw.split(",") if c.strip()]
            level = len(raw_mod) - len(raw_mod.lstrip("."))
            mod = raw_mod.lstrip(".")
            if level > 0:
                up = level - 1
                if up <= len(cur_dir_parts):
                    base_parts = cur_dir_parts[: len(cur_dir_parts) - up] if up > 0 else list(cur_dir_parts)
                    target_parts = base_parts + ([p for p in mod.split(".") if p] if mod else [])
                    _add_rel_parts(target_parts)
                    for aname in aliases:
                        if aname and aname != "*":
                            _add_rel_parts(target_parts + [aname])
            elif mod:
                _add_dotted(mod)
                for aname in aliases:
                    if aname and aname != "*":
                        _add_dotted(f"{mod}.{aname}")
        return resolved

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _add_dotted(str(alias.name or "").strip())
        elif isinstance(node, ast.ImportFrom):
            level = int(getattr(node, "level", 0) or 0)
            mod = str(node.module or "").strip()
            if level > 0:
                up = level - 1
                if up > len(cur_dir_parts):
                    continue
                base_parts = cur_dir_parts[: len(cur_dir_parts) - up] if up > 0 else list(cur_dir_parts)
                target_parts = base_parts + ([p for p in mod.split(".") if p] if mod else [])
                _add_rel_parts(target_parts)
                for alias in node.names:
                    aname = str(alias.name or "").strip()
                    if aname and aname != "*":
                        _add_rel_parts(target_parts + [aname])
            else:
                if mod:
                    _add_dotted(mod)
                    for alias in node.names:
                        aname = str(alias.name or "").strip()
                        if aname and aname != "*":
                            _add_dotted(f"{mod}.{aname}")
    return resolved


def _resolve_js_ts_imports(
    source_text: str,
    cur_path: str,
    all_files: set[str],
) -> set[str]:
    resolved: set[str] = set()
    cur_dir = posixpath.dirname(cur_path)
    for m in _JS_IMPORT_RE.finditer(source_text):
        spec = (m.group(1) or m.group(2) or "").strip()
        if not spec:
            continue
        joined = posixpath.normpath(posixpath.join(cur_dir, spec)) if cur_dir else posixpath.normpath(spec)
        if joined.startswith("../") or joined == "..":
            continue
        cand_list = [joined]
        for ext in _JS_RESOLVE_EXTS:
            cand_list.append(joined + ext)
            cand_list.append(posixpath.join(joined, "index" + ext))
        if joined.endswith(".js"):
            stem = joined[:-3]
            for ts_ext in (".ts", ".tsx", ".mjs", ".cjs"):
                cand_list.append(stem + ts_ext)
        for cand in cand_list:
            norm_c = _normalize_rel_path(cand)
            if norm_c in all_files:
                resolved.add(norm_c)
    return resolved


def _collect_ancestor_shared_files(paths: set[str], all_files: set[str]) -> set[str]:
    shared: set[str] = set()
    dirs_to_check: set[str] = set()
    for p in paths:
        d = posixpath.dirname(p)
        while True:
            dirs_to_check.add(d)
            if not d:
                break
            parent = posixpath.dirname(d)
            if parent == d:
                break
            d = parent
    for d in dirs_to_check:
        for fname in _SHARED_HARNESS_FILENAMES:
            cand = f"{d}/{fname}" if d else fname
            if cand in all_files:
                shared.add(cand)
    return shared


def extract_static_import_dependencies(
    repo_root: Path,
    ref: str,
    scope_paths: list[str] | tuple[str, ...],
) -> set[str]:
    """100% stdlib static cross-module dependency analyzer (U6M1-C2).

    Expands `scope_paths` against repo files at `ref`, transitively resolves static
    Python (`ast.parse`) and JS/TS (`import`/`require` relative paths) imports, and
    includes shared package/test-harness files (`__init__.py`, `conftest.py`,
    `package.json`) in the same or ancestor directories.
    """
    norm_scope = [_normalize_rel_path(str(p)) for p in (scope_paths or []) if _normalize_rel_path(str(p))]
    if not norm_scope:
        return set()
    all_files = _list_repo_files_at_ref(repo_root, ref)
    if not all_files:
        return set()

    seed_files = {p for p in all_files if _path_matches_any_scope(p, norm_scope)}
    if not seed_files:
        return set()

    py_index = _build_python_module_index(all_files)
    visited: set[str] = set()
    deps: set[str] = set(seed_files)
    queue: deque[str] = deque(sorted(seed_files))

    while queue:
        cur = queue.popleft()
        if cur in visited:
            continue
        visited.add(cur)
        if cur.endswith(".py"):
            src = _read_repo_file_at_ref(repo_root, ref, cur)
            if src:
                for nxt in _resolve_python_imports(src, cur, all_files, py_index):
                    if nxt not in deps:
                        deps.add(nxt)
                        queue.append(nxt)
        elif cur.endswith(_JS_TS_EXTS):
            src = _read_repo_file_at_ref(repo_root, ref, cur)
            if src:
                for nxt in _resolve_js_ts_imports(src, cur, all_files):
                    if nxt not in deps:
                        deps.add(nxt)
                        queue.append(nxt)

    deps.update(_collect_ancestor_shared_files(deps, all_files))
    return deps


def _git_output(repo_root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else ""


_CONTROLLER_TREE_EXACT = frozenset({
    ".agents/PROTOCOL.md",
    ".agents/RELEASE-ACCEPTANCE.md",
    ".agents/controller-version.json",
})


def compute_repo_verification_input_digest(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    task_id: str = "",
    trusted_controller_sha: str = "",
    env_fingerprint: str = "",
    dep_digests: dict[str, str] | list[str] | tuple[str, ...] | str | None = None,
    ref: str = "",
    scope_paths: list[str] | tuple[str, ...] | None = None,
    shared_contract_paths: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Compute a repository's six-tuple `verification_input_digest` excluding coordination churn.

    When `scope_paths` is provided, also computes a scoped digest restricted to `scope_paths`
    plus `shared_contract_paths` (defaulting to `DEFAULT_SHARED_CONTRACT_PATHS`).
    """
    root = Path(repo_root)
    product_entries: list[str] = []
    product_pairs: list[tuple[str, str]] = []
    config_entries: list[str] = []
    ctrl_tree_lines: list[str] = []

    if ref:
        raw_tree = _git_output(root, "ls-tree", "-r", ref)
        for line in sorted(raw_tree.splitlines()):
            if "\t" not in line:
                continue
            meta, path = line.split("\t", 1)
            if path.startswith(".agents/"):
                if path.startswith(".agents/scripts/") or path in _CONTROLLER_TREE_EXACT:
                    ctrl_tree_lines.append(line)
                continue
            entry = f"{meta}\t{path}"
            product_entries.append(entry)
            product_pairs.append((path, entry))
            if Path(path).name in BUILD_TEST_CONFIG_FILENAMES:
                config_entries.append(entry)
    else:
        raw_ls = _git_output(root, "ls-files", "-s")
        for line in sorted(raw_ls.splitlines()):
            if "\t" not in line:
                continue
            meta, path = line.split("\t", 1)
            if path.startswith(".agents/"):
                continue
            fp = root / path
            if fp.is_file():
                blob_sha = hashlib.sha256(fp.read_bytes()).hexdigest()
                entry = f"{path}:{blob_sha}"
                product_entries.append(entry)
                product_pairs.append((path, entry))
                if fp.name in BUILD_TEST_CONFIG_FILENAMES:
                    config_entries.append(entry)

    product_tree_digest = _sha256_json(product_entries)
    build_test_config_digest = _sha256_json(config_entries)

    goal_dir = resolve_active_goal_dir(root, goal_id=goal_id)
    goal_rel = resolve_active_goal_rel(root, goal_id=goal_id)
    if ref:
        goal_md_text = _git_output(root, "show", f"{ref}:{goal_rel}/GOAL.md")
        if not goal_md_text and (goal_dir / "GOAL.md").is_file():
            goal_md_text = (goal_dir / "GOAL.md").read_text(encoding="utf-8")
        acceptance_text = _git_output(root, "show", f"{ref}:{goal_rel}/ACCEPTANCE.json")
        if not acceptance_text and (goal_dir / "ACCEPTANCE.json").is_file():
            acceptance_text = (goal_dir / "ACCEPTANCE.json").read_text(encoding="utf-8")
    else:
        goal_md_text = (goal_dir / "GOAL.md").read_text(encoding="utf-8") if (goal_dir / "GOAL.md").is_file() else ""
        acceptance_text = (
            (goal_dir / "ACCEPTANCE.json").read_text(encoding="utf-8")
            if (goal_dir / "ACCEPTANCE.json").is_file()
            else ""
        )
    obligation_and_contract_digest = _sha256_json({
        "goal_id": goal_id or goal_dir.name,
        "task_id": str(task_id or "").strip(),
        "goal_md_sha256": hashlib.sha256(goal_md_text.encode("utf-8")).hexdigest(),
        "acceptance_sha256": hashlib.sha256(acceptance_text.encode("utf-8")).hexdigest(),
    })

    ctrl_sha = str(trusted_controller_sha or "").strip()
    if not ctrl_sha:
        if ref:
            ctrl_sha = _sha256_json(sorted(ctrl_tree_lines)) if ctrl_tree_lines else "controller-none"
        else:
            ctrl_sha = _git_output(root, "rev-parse", "HEAD").strip()
    env_fp = str(env_fingerprint or "").strip()
    norm_deps = _normalize_dep_digests(dep_digests)
    digest = compute_verification_input_digest(
        product_tree_digest=product_tree_digest,
        build_test_config_digest=build_test_config_digest,
        trusted_controller_sha=ctrl_sha,
        obligation_and_contract_digest=obligation_and_contract_digest,
        dep_digests=norm_deps,
        env_fingerprint=env_fp,
    )
    result: dict[str, Any] = {
        "schema_version": 1,
        "verification_input_digest": digest,
        "product_tree_digest": product_tree_digest,
        "build_test_config_digest": build_test_config_digest,
        "trusted_controller_sha": ctrl_sha,
        "obligation_and_contract_digest": obligation_and_contract_digest,
        "dep_digests": norm_deps,
        "env_fingerprint": env_fp,
        "goal_dir": goal_rel,
        "task_id": str(task_id or "").strip(),
    }

    norm_scope = sorted(
        {_normalize_rel_path(str(p)) for p in (scope_paths or []) if _normalize_rel_path(str(p))}
    )
    if norm_scope:
        eff_shared = (
            list(shared_contract_paths)
            if shared_contract_paths is not None
            else list(DEFAULT_SHARED_CONTRACT_PATHS)
        )
        norm_shared = sorted(
            {_normalize_rel_path(str(p)) for p in eff_shared if _normalize_rel_path(str(p))}
        )
        scoped_entries = [
            entry
            for path, entry in product_pairs
            if _path_matches_any_scope(path, norm_scope) or _path_matches_any_scope(path, norm_shared)
        ]
        scoped_tree_digest = _sha256_json(scoped_entries)
        scoped_digest = compute_verification_input_digest(
            product_tree_digest=scoped_tree_digest,
            build_test_config_digest=build_test_config_digest,
            trusted_controller_sha=ctrl_sha,
            obligation_and_contract_digest=obligation_and_contract_digest,
            dep_digests=norm_deps,
            env_fingerprint=env_fp,
            scope_paths=norm_scope,
            shared_contract_paths=norm_shared,
        )
        result["scoped_digest"] = scoped_digest
        result["scoped_product_tree_digest"] = scoped_tree_digest
        result["scope_paths"] = norm_scope
        result["shared_contract_paths"] = norm_shared
    return result


def compute_goal_obligation_digest(clauses: list[dict[str, Any]]) -> str:
    """Compute a deterministic SHA-256 digest of a Goal's formal acceptance clauses."""
    canonical: list[dict[str, Any]] = []
    for item in clauses:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id", "")).strip()
        auth_id = str(item.get("authority_obligation_id", "")).strip()
        text = str(item.get("text", "")).strip()
        applicability = str(item.get("applicability") or "REQUIRED").strip().upper()
        environment = str(item.get("environment") or "TARGET").strip().upper()
        entry: dict[str, Any] = {
            "id": cid,
            "text": text,
            "applicability": applicability,
            "environment": environment,
        }
        if auth_id:
            entry["authority_obligation_id"] = auth_id
        canonical.append(entry)
    canonical.sort(key=lambda x: (x["id"], x.get("authority_obligation_id", ""), x["text"]))
    return _sha256_json(canonical)


def extract_authority_obligation_ids(repo_root: Path, authority_refs: list[str]) -> dict[str, list[str]]:
    """Extract formal obligation IDs (`[A-Z][A-Z0-9]*\\d+-C\\d+`) declared in `authority_refs`."""
    root = Path(repo_root)
    found: dict[str, list[str]] = {}
    for ref in authority_refs:
        ref_str = _normalize_rel_path(str(ref))
        if not ref_str:
            continue
        fp = root / ref_str
        if not fp.is_file():
            continue
        text = fp.read_text(encoding="utf-8", errors="ignore")
        ids = sorted(set(OBLIGATION_ID_RE.findall(text)))
        if ids:
            found[ref_str] = ids
    return found


def verify_authority_obligation_inheritance(
    repo_root: Path,
    authority_refs: list[str],
    clauses: list[dict[str, Any]],
) -> dict[str, Any]:
    """L0 deterministic guard for authority obligation inheritance (Counterexample B).

    - Computes deterministic `goal_obligation_digest`.
    - Allows native authority obligation IDs (e.g. `U5-C1`) or explicit `authority_obligation_id`.
    - Detects if an explicitly bound `authority_obligation_id` is missing from `authority_refs`,
      or if formal authority obligations in `authority_refs` were stripped/paraphrased without
      inheritance.
    """
    digest = compute_goal_obligation_digest(clauses)
    ref_map = extract_authority_obligation_ids(repo_root, authority_refs)
    discovered_ids = sorted({oid for ids in ref_map.values() for oid in ids})
    discovered_set = set(discovered_ids)

    bound_ids: set[str] = set()
    errors: list[str] = []

    for item in clauses:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id", "")).strip()
        auth_id = str(item.get("authority_obligation_id", "")).strip()
        if auth_id:
            if not EXACT_OBLIGATION_ID_RE.fullmatch(auth_id):
                errors.append(
                    f"INVALID_AUTHORITY_OBLIGATION_ID: clause {cid!r} has invalid authority_obligation_id {auth_id!r}."
                )
            elif discovered_set and auth_id not in discovered_set:
                errors.append(
                    f"MISSING_AUTHORITY_OBLIGATION_ID: clause {cid!r} binds authority_obligation_id "
                    f"{auth_id!r}, which was not found in authority_refs {authority_refs}."
                )
            else:
                bound_ids.add(auth_id)
        if cid in discovered_set:
            bound_ids.add(cid)

    bound_prefixes = {oid.split("-C", 1)[0] for oid in bound_ids if "-C" in oid}
    if bound_prefixes:
        relevant_discovered = {
            oid for oid in discovered_set if oid.split("-C", 1)[0] in bound_prefixes
        }
    else:
        relevant_discovered = set(discovered_set)
    missing_authority_ids = sorted(relevant_discovered - bound_ids)
    if relevant_discovered and missing_authority_ids:
        errors.append(
            "AUTHORITY_OBLIGATION_STRIPPED_OR_MISSING: authority_refs declare formal obligation IDs "
            f"{missing_authority_ids} not inherited by Goal clauses (use native IDs or explicit "
            "`authority_obligation_id`)."
        )

    return {
        "ok": len(errors) == 0,
        "goal_obligation_digest": digest,
        "discovered_authority_ids": discovered_ids,
        "bound_authority_ids": sorted(bound_ids),
        "missing_authority_ids": missing_authority_ids,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# v0.5.0 T502: Multi-party capability ensemble admission (§4.1),
# dual-phase external artifact verification (§5.2),
# isolated exploration Run Handles (§3 / §4.1),
# and progress-aware adaptive circuit breaker (§4.2).
# ---------------------------------------------------------------------------

CAPABILITY_PREDICATE_DIMENSIONS = (
    "intelligence",
    "execution_env",
    "observation_channels",
    "permissions_and_resources",
)

VALID_PROBE_STATUSES = frozenset({
    "required",
    "discovered",
    "configured",
    "verified_available",
    "blocked",
})

VALID_HANDOFF_CHANNELS = frozenset({
    "immutable_commit",
    "run_handle",
    "artifact_digest",
    "trusted_tx_boundary",
})

RUN_HANDLES_DIR_REL = ".agents/research/run-handles"

FORBIDDEN_AUTO_PR_BRANCH_PREFIXES = (
    "feat/",
    "fix/",
    "chore/",
    "refactor/",
    "docs/",
)

ALLOWED_EXPLORATION_BRANCH_PREFIXES = (
    "research/",
    "probe/",
    "exp/",
)

UNRECOVERABLE_BLOCK_CATEGORIES = frozenset({
    "capability_missing",
    "auth_revoked",
    "authorization_revoked",
    "permission",
    "env_unreachable",
})

_HEX_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_participant_probes(participant: dict[str, Any]) -> dict[str, str]:
    """Normalize a participant's live probe facts into `{predicate: status}`."""
    probe_map: dict[str, str] = {}
    raw_probes = participant.get("probes")
    if isinstance(raw_probes, dict):
        for k, v in raw_probes.items():
            if isinstance(v, dict):
                # Dimension-keyed dict: {dimension: {predicate: status}}
                for pred, status in v.items():
                    p_str = str(pred).strip()
                    if p_str:
                        probe_map[p_str] = str(status or "").strip().lower()
            else:
                p_str = str(k).strip()
                if p_str:
                    probe_map[p_str] = str(v or "").strip().lower()
    elif isinstance(raw_probes, list):
        for entry in raw_probes:
            if not isinstance(entry, dict):
                continue
            p_str = str(entry.get("predicate") or entry.get("capability") or "").strip()
            if p_str:
                probe_map[p_str] = str(entry.get("status") or "").strip().lower()

    # Optional shorthand: capabilities + probe_status
    raw_caps = participant.get("capabilities")
    if isinstance(raw_caps, (list, tuple, set)):
        default_status = str(participant.get("probe_status") or "").strip().lower()
        for cap in raw_caps:
            p_str = str(cap).strip()
            if p_str and p_str not in probe_map:
                probe_map[p_str] = default_status
    elif isinstance(raw_caps, dict):
        for pred, status in raw_caps.items():
            p_str = str(pred).strip()
            if p_str and p_str not in probe_map:
                probe_map[p_str] = str(status or "").strip().lower()

    return probe_map


def _normalize_required_predicates(
    required_predicates: dict[str, Any] | list[str] | tuple[str, ...] | set[str],
) -> tuple[dict[str, list[str]], list[str], list[str]]:
    """Normalize required predicates across the 4 dimensions.

    Returns `(by_dimension, flat_unique_predicates, invalid_dimensions)`.
    """
    by_dim: dict[str, list[str]] = {d: [] for d in CAPABILITY_PREDICATE_DIMENSIONS}
    invalid_dims: list[str] = []
    flat: list[str] = []
    seen: set[str] = set()

    if isinstance(required_predicates, dict):
        for raw_dim, raw_preds in required_predicates.items():
            dim = str(raw_dim).strip()
            if dim not in by_dim:
                invalid_dims.append(dim)
                continue
            if isinstance(raw_preds, (list, tuple, set)):
                items = raw_preds
            elif isinstance(raw_preds, str) and raw_preds.strip():
                items = [raw_preds]
            else:
                items = []
            for item in items:
                pred = str(item).strip()
                if pred and pred not in by_dim[dim]:
                    by_dim[dim].append(pred)
                if pred and pred not in seen:
                    seen.add(pred)
                    flat.append(pred)
    elif isinstance(required_predicates, (list, tuple, set)):
        for item in required_predicates:
            pred = str(item).strip()
            if not pred or pred in seen:
                continue
            seen.add(pred)
            flat.append(pred)
            if pred.startswith("resource:") or pred.startswith("trusted_tx"):
                by_dim["permissions_and_resources"].append(pred)
            elif pred.startswith(("os:", "browser:")) or pred == "gpu":
                by_dim["execution_env"].append(pred)
            elif "screenshot" in pred or "trace" in pred or "observe" in pred:
                by_dim["observation_channels"].append(pred)
            else:
                by_dim["intelligence"].append(pred)
    else:
        invalid_dims.append(type(required_predicates).__name__)

    return by_dim, flat, invalid_dims


def admit_capability_ensemble(
    required_predicates: dict[str, Any] | list[str] | tuple[str, ...] | set[str],
    participants: list[dict[str, Any]],
    handoff_edges: list[dict[str, Any] | tuple[str, str, str]] | None = None,
    *,
    held_resources: dict[str, str] | list[str] | tuple[str, ...] | set[str] | None = None,
    requester_owner: str = "",
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Evaluate multi-party capability ensemble admission across 4 predicate dimensions (§4.1).

    Checks:
    1. Union coverage of all required predicates using ONLY authorized participants whose
       live probe status is `verified_available` (strictly rejecting `discovered`,
       `configured`, and `blocked` probes).
    2. Mutex resource availability for `resource:*` predicates against `held_resources`
       (and `.agents/coordination.json` `resources` when `repo_root` is provided).
    3. Legal handoff connectivity (BFS over valid channels: `immutable_commit`,
       `run_handle`, `artifact_digest`, `trusted_tx_boundary`) spanning all selected
       participants.
    """
    by_dim, flat_required, invalid_dims = _normalize_required_predicates(required_predicates)
    if invalid_dims:
        return {
            "schema_version": 1,
            "admitted": False,
            "status": "REJECTED",
            "reason": "INVALID_SPEC",
            "reasons": [f"INVALID_PREDICATE_DIMENSION:{','.join(sorted(invalid_dims))}"],
            "required_by_dimension": by_dim,
            "covered": {},
            "missing_capabilities": [],
            "unverified_probes": [],
            "unavailable_resources": [],
            "used_participants": [],
            "handoff_connected": False,
            "disconnected_participants": [],
            "rejected_handoff_edges": [],
        }

    # Build participant index
    participant_index: dict[str, dict[str, Any]] = {}
    participant_probes: dict[str, dict[str, str]] = {}
    ordered_ids: list[str] = []
    for p in participants or []:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id") or "").strip()
        if not pid:
            continue
        participant_index[pid] = p
        participant_probes[pid] = _extract_participant_probes(p)
        if pid not in ordered_ids:
            ordered_ids.append(pid)

    # Build legal handoff adjacency graph
    adj: dict[str, set[str]] = {pid: set() for pid in ordered_ids}
    rejected_edges: list[dict[str, Any]] = []
    for raw_edge in handoff_edges or []:
        src = ""
        dst = ""
        channel = ""
        verified = True
        if isinstance(raw_edge, dict):
            src = str(raw_edge.get("from") or raw_edge.get("source") or "").strip()
            dst = str(raw_edge.get("to") or raw_edge.get("target") or "").strip()
            channel = str(raw_edge.get("channel") or "").strip().lower()
            verified = bool(raw_edge.get("verified", True))
        elif isinstance(raw_edge, (list, tuple)) and len(raw_edge) >= 3:
            src = str(raw_edge[0]).strip()
            dst = str(raw_edge[1]).strip()
            channel = str(raw_edge[2]).strip().lower()
        else:
            rejected_edges.append({"edge": repr(raw_edge), "reason": "INVALID_EDGE_FORMAT"})
            continue

        if not src or not dst:
            rejected_edges.append({"from": src, "to": dst, "channel": channel, "reason": "MISSING_ENDPOINT"})
            continue
        if channel not in VALID_HANDOFF_CHANNELS:
            rejected_edges.append({"from": src, "to": dst, "channel": channel, "reason": "ILLEGAL_HANDOFF_CHANNEL"})
            continue
        if not verified:
            rejected_edges.append({"from": src, "to": dst, "channel": channel, "reason": "UNVERIFIED_HANDOFF_EDGE"})
            continue
        adj.setdefault(src, set()).add(dst)
        adj.setdefault(dst, set()).add(src)

    # Merge mutex resource locks from held_resources + optional coordination.json
    active_locks: dict[str, str] = {}
    if repo_root is not None and is_unified_state(repo_root):
        coord_res = load_coordination(repo_root).get("resources")
        if isinstance(coord_res, dict):
            for rname, holder in coord_res.items():
                r_key = str(rname).strip()
                if r_key:
                    active_locks[r_key] = str(holder or "locked").strip()
    if isinstance(held_resources, dict):
        for rname, holder in held_resources.items():
            r_key = str(rname).strip()
            if r_key:
                active_locks[r_key] = str(holder or "locked").strip()
    elif isinstance(held_resources, (list, tuple, set)):
        for rname in held_resources:
            r_key = str(rname).strip()
            if r_key:
                active_locks[r_key] = "locked"

    # Evaluate union coverage across required predicates
    covered: dict[str, str] = {}
    missing_capabilities: list[str] = []
    unverified_probes: list[dict[str, Any]] = []
    unavailable_resources: list[dict[str, Any]] = []
    selected_set: set[str] = set()

    for pred in flat_required:
        # Check mutex resource availability if predicate represents a mutex resource
        if pred.startswith("resource:"):
            res_short = pred[len("resource:") :].strip()
            holder = active_locks.get(pred) or active_locks.get(res_short)
            if holder and (not requester_owner or holder != requester_owner):
                unavailable_resources.append({
                    "resource": pred,
                    "held_by": holder,
                })

        # Candidate authorized participants with verified_available probe
        candidates: list[str] = []
        non_verified_hits: list[dict[str, Any]] = []
        for pid in ordered_ids:
            p = participant_index[pid]
            probes = participant_probes[pid]
            if pred not in probes:
                continue
            status = probes[pred]
            if p.get("authorized", True) is not True:
                non_verified_hits.append({
                    "predicate": pred,
                    "participant_id": pid,
                    "status": "unauthorized",
                })
                continue
            if status == "verified_available":
                candidates.append(pid)
            else:
                non_verified_hits.append({
                    "predicate": pred,
                    "participant_id": pid,
                    "status": status or "unknown",
                })

        if candidates:
            # Prefer an already-selected participant, else one connected to selected_set
            chosen = ""
            for cid in candidates:
                if cid in selected_set:
                    chosen = cid
                    break
            if not chosen and selected_set:
                for cid in candidates:
                    if adj.get(cid, set()) & selected_set:
                        chosen = cid
                        break
            if not chosen:
                chosen = candidates[0]
            covered[pred] = chosen
            selected_set.add(chosen)
        else:
            missing_capabilities.append(pred)
            unverified_probes.extend(non_verified_hits)

    used_participants = sorted(selected_set)

    # BFS handoff connectivity check across all used participants
    disconnected_participants: list[str] = []
    handoff_connected = True
    if len(used_participants) > 1:
        start = used_participants[0]
        visited: set[str] = {start}
        queue: deque[str] = deque([start])
        while queue:
            cur = queue.popleft()
            for nxt in sorted(adj.get(cur, set())):
                if nxt not in visited:
                    # Only traverse through authorized participants (or known endpoints)
                    p_info = participant_index.get(nxt)
                    if p_info is not None and p_info.get("authorized", True) is not True:
                        continue
                    visited.add(nxt)
                    queue.append(nxt)
        disconnected_participants = [pid for pid in used_participants if pid not in visited]
        handoff_connected = len(disconnected_participants) == 0

    reasons: list[str] = []
    if missing_capabilities:
        unverified_preds = {u["predicate"] for u in unverified_probes}
        if all(m in unverified_preds for m in missing_capabilities):
            reasons.append("UNVERIFIED_OR_BLOCKED_PROBE")
        else:
            reasons.append("MISSING_CAPABILITY")
            if unverified_probes:
                reasons.append("UNVERIFIED_OR_BLOCKED_PROBE")
    if unavailable_resources:
        reasons.append("MUTEX_RESOURCE_UNAVAILABLE")
    if not handoff_connected:
        reasons.append("BROKEN_HANDOFF_CONNECTIVITY")

    admitted = len(reasons) == 0
    primary_reason = "ENSEMBLE_ADMITTED" if admitted else reasons[0]

    return {
        "schema_version": 1,
        "admitted": admitted,
        "status": "ADMITTED" if admitted else "REJECTED",
        "reason": primary_reason,
        "reasons": reasons,
        "required_by_dimension": by_dim,
        "covered": covered,
        "missing_capabilities": missing_capabilities,
        "unverified_probes": unverified_probes,
        "unavailable_resources": unavailable_resources,
        "used_participants": used_participants,
        "handoff_connected": handoff_connected,
        "disconnected_participants": disconnected_participants,
        "rejected_handoff_edges": rejected_edges,
    }


def _resolve_external_artifact_path(repo_root: Path, ext: dict[str, Any]) -> Path | None:
    local_path = str(ext.get("local_path") or "").strip()
    if local_path:
        p = Path(local_path)
        return p if p.is_absolute() else (Path(repo_root) / p)
    uri = str(ext.get("uri") or "").strip()
    if uri.lower().startswith("file://"):
        parsed = urlparse(uri)
        decoded = unquote(parsed.path)
        if decoded:
            return Path(decoded)
    return None


def verify_evidence_artifact(
    repo_root: Path,
    evidence: dict[str, Any],
    *,
    phase: str = "acceptance",
    expected_candidate_sha: str = "",
    expected_run_id: str = "",
    expected_run_attempt: int | None = None,
    expected_env_fingerprint: str = "",
    sealed: bool | None = None,
) -> dict[str, Any]:
    """Dual-phase verification for controlled local files and external large artifacts (§5.2).

    - `phase="acceptance"`: reads actual bytes and verifies `sha256`, `candidate_sha`,
      `run_id`/`run_attempt`, and `env_fingerprint`; rejects tampered/expired/unreadable/
      wrong-env artifacts as `FAIL` or `UNKNOWN`.
    - `phase="archive"`: once sealed into immutable `ACCEPTANCE.json`/`RELEASE.json`,
      remote temporary artifact expiry does not retroactively invalidate archived evidence,
      while reusing an expired artifact for a different/new candidate is strictly forbidden.
    """
    norm_phase = str(phase or "acceptance").strip().lower()
    if norm_phase not in {"acceptance", "archive"}:
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "unknown",
            "reason": "INVALID_PHASE",
            "detail": f"Unsupported verification phase {phase!r}; expected 'acceptance' or 'archive'.",
        }

    if not isinstance(evidence, dict):
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "unknown",
            "reason": "INVALID_EVIDENCE_OBJECT",
            "detail": "Evidence payload must be a JSON object.",
        }

    root = Path(repo_root).resolve()
    ext_obj = evidence.get("external_artifact")
    is_external = isinstance(ext_obj, dict) or (
        "artifact" not in evidence
        and any(k in evidence for k in ("uri", "local_path", "run_id", "env_fingerprint", "candidate_sha"))
    )

    if not is_external:
        relpath = evidence.get("artifact")
        digest = evidence.get("sha256")
        if not isinstance(relpath, str) or not isinstance(digest, str) or not _HEX_SHA256_RE.fullmatch(digest.strip()):
            return {
                "schema_version": 1,
                "ok": False,
                "verdict": "FAIL",
                "phase": norm_phase,
                "artifact_kind": "local",
                "reason": "INVALID_LOCAL_ARTIFACT_SPEC",
                "detail": "Local artifact requires repo-relative `artifact` path and 64-hex `sha256`.",
            }
        rel = Path(relpath)
        if rel.is_absolute() or ".." in rel.parts:
            return {
                "schema_version": 1,
                "ok": False,
                "verdict": "FAIL",
                "phase": norm_phase,
                "artifact_kind": "local",
                "reason": "OUT_OF_SCOPE_ARTIFACT_PATH",
                "detail": f"Artifact path must be repo-relative without traversal: {relpath!r}",
            }
        path = root / rel
        allowed_roots: list[Path] = []
        if is_unified_state(root):
            allowed_roots.append(resolve_active_goal_dir(root) / "evidence")
        allowed_roots.append(root / ".agents/current/evidence")

        in_scope = False
        try:
            resolved_target = path.resolve()
            has_symlink_parent = any(
                parent.is_symlink()
                for parent in path.parents
                if parent != root and parent.is_relative_to(root)
            )
            for ev_root in allowed_roots:
                if (
                    ev_root.exists()
                    and not has_symlink_parent
                    and ev_root.resolve() == ev_root
                    and resolved_target.is_relative_to(ev_root)
                ):
                    in_scope = True
                    break
            if not in_scope:
                return {
                    "schema_version": 1,
                    "ok": False,
                    "verdict": "FAIL",
                    "phase": norm_phase,
                    "artifact_kind": "local",
                    "reason": "OUT_OF_SCOPE_ARTIFACT_PATH",
                    "detail": f"Local artifact {relpath!r} is outside controlled evidence directory.",
                }
            if path.is_symlink() or not path.is_file():
                return {
                    "schema_version": 1,
                    "ok": False,
                    "verdict": "FAIL",
                    "phase": norm_phase,
                    "artifact_kind": "local",
                    "reason": "MISSING_OR_SYMLINK_ARTIFACT",
                    "detail": f"Local artifact {relpath!r} is missing or is a symlink.",
                }
            with path.open("rb") as stream:
                actual_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        except (OSError, ValueError, RuntimeError) as exc:
            return {
                "schema_version": 1,
                "ok": False,
                "verdict": "UNKNOWN",
                "phase": norm_phase,
                "artifact_kind": "local",
                "reason": "UNREADABLE_LOCAL_ARTIFACT",
                "detail": str(exc),
            }

        if actual_digest != digest.strip().lower():
            return {
                "schema_version": 1,
                "ok": False,
                "verdict": "FAIL",
                "phase": norm_phase,
                "artifact_kind": "local",
                "reason": "ARTIFACT_SHA256_MISMATCH",
                "expected_sha256": digest.strip().lower(),
                "actual_sha256": actual_digest,
                "detail": f"Local artifact {relpath!r} digest mismatch.",
            }
        if norm_phase == "acceptance":
            local_cand = str(evidence.get("candidate_sha") or "").strip()
            exp_cand = str(expected_candidate_sha or "").strip()
            if not exp_cand and local_cand:
                exp_cand = _git_output(root, "rev-parse", "HEAD").strip()
            if local_cand and exp_cand and local_cand != exp_cand:
                return {
                    "schema_version": 1,
                    "ok": False,
                    "verdict": "FAIL",
                    "phase": norm_phase,
                    "artifact_kind": "local",
                    "reason": "CANDIDATE_SHA_MISMATCH",
                    "candidate_sha": local_cand,
                    "expected_candidate_sha": exp_cand,
                    "detail": f"Local artifact candidate_sha {local_cand!r} != expected {exp_cand!r}.",
                }
            local_vid = str(evidence.get("verification_input_digest") or "").strip()
            if local_vid:
                ref_for_vid = exp_cand or _git_output(root, "rev-parse", "HEAD").strip()
                actual_vid = str(
                    compute_repo_verification_input_digest(
                        root,
                        goal_id=str(evidence.get("goal_id") or "").strip() or None,
                        task_id=str(evidence.get("producer_task") or evidence.get("task_id") or "").strip(),
                        ref=ref_for_vid if ref_for_vid else "",
                    ).get("verification_input_digest")
                    or ""
                )
                if actual_vid and local_vid != actual_vid:
                    return {
                        "schema_version": 1,
                        "ok": False,
                        "verdict": "FAIL",
                        "phase": norm_phase,
                        "artifact_kind": "local",
                        "reason": "VERIFICATION_INPUT_DIGEST_MISMATCH",
                        "verification_input_digest": local_vid,
                        "actual_verification_input_digest": actual_vid,
                        "detail": "Local artifact verification_input_digest does not match current Git repository state.",
                    }
        return {
            "schema_version": 1,
            "ok": True,
            "verdict": "PASS",
            "phase": norm_phase,
            "artifact_kind": "local",
            "reason": "LOCAL_ARTIFACT_VERIFIED",
            "artifact": relpath,
            "sha256": actual_digest,
        }

    # External large artifact verification
    ext: dict[str, Any] = ext_obj if isinstance(ext_obj, dict) else evidence
    uri = str(ext.get("uri") or "").strip()
    local_path = str(ext.get("local_path") or "").strip()
    declared_sha = str(ext.get("sha256") or evidence.get("sha256") or "").strip().lower()
    cand_sha = str(ext.get("candidate_sha") or evidence.get("candidate_sha") or "").strip()
    run_id = str(ext.get("run_id") or evidence.get("run_id") or "").strip()
    raw_attempt = ext.get("run_attempt", evidence.get("run_attempt"))
    env_fp = str(ext.get("env_fingerprint") or evidence.get("env_fingerprint") or "").strip()
    expired = bool(ext.get("expired", evidence.get("expired", False)))

    if not (uri or local_path):
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "MISSING_EXTERNAL_LOCATOR",
            "detail": "External artifact requires `uri` or `local_path`.",
        }
    if not _HEX_SHA256_RE.fullmatch(declared_sha):
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "INVALID_ARTIFACT_SHA256",
            "detail": "External artifact requires a valid 64-hex `sha256` digest.",
        }
    if not cand_sha or not run_id or not env_fp or type(raw_attempt) is not int or raw_attempt < 1:
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "INCOMPLETE_EXTERNAL_IDENTITY",
            "detail": "External artifact requires `candidate_sha`, `run_id`, positive integer `run_attempt`, and `env_fingerprint`.",
        }

    exp_cand = str(expected_candidate_sha or "").strip()
    if not exp_cand and norm_phase == "acceptance" and cand_sha:
        head_sha = _git_output(root, "rev-parse", "HEAD").strip()
        if head_sha:
            exp_cand = head_sha
    if exp_cand and cand_sha != exp_cand:
        reason = "EXPIRED_ARTIFACT_REUSE_FORBIDDEN" if expired else "CANDIDATE_SHA_MISMATCH"
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": reason,
            "candidate_sha": cand_sha,
            "expected_candidate_sha": exp_cand,
            "detail": (
                "Reusing an expired external artifact for a new candidate is strictly forbidden."
                if expired
                else f"External artifact candidate_sha {cand_sha!r} != expected {exp_cand!r}."
            ),
        }

    exp_run = str(expected_run_id or "").strip()
    if (exp_run and run_id != exp_run) or (expected_run_attempt is not None and raw_attempt != expected_run_attempt):
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "RUN_IDENTITY_MISMATCH",
            "run_id": run_id,
            "run_attempt": raw_attempt,
            "detail": "External artifact run_id/run_attempt does not match expected run identity.",
        }

    exp_env = str(expected_env_fingerprint or "").strip()
    if exp_env and env_fp != exp_env:
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "ENV_FINGERPRINT_MISMATCH",
            "env_fingerprint": env_fp,
            "expected_env_fingerprint": exp_env,
            "detail": f"External artifact env_fingerprint {env_fp!r} != expected {exp_env!r}.",
        }

    if norm_phase == "archive":
        is_sealed = bool(sealed) if sealed is not None else bool(ext.get("sealed", evidence.get("sealed", False)))
        if not is_sealed:
            return {
                "schema_version": 1,
                "ok": False,
                "verdict": "FAIL",
                "phase": norm_phase,
                "artifact_kind": "external",
                "reason": "UNSEALED_EXPIRED_ARTIFACT" if expired else "ARCHIVE_NOT_SEALED",
                "detail": "Archive-phase exemption applies only to artifacts sealed into immutable ACCEPTANCE.json/RELEASE.json.",
            }
        return {
            "schema_version": 1,
            "ok": True,
            "verdict": "PASS",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "ARCHIVED_SEALED_ARTIFACT_VALID",
            "sealed": True,
            "remote_expired": expired,
            "sha256": declared_sha,
            "candidate_sha": cand_sha,
            "run_id": run_id,
            "run_attempt": raw_attempt,
            "env_fingerprint": env_fp,
        }

    # Acceptance phase: must not be expired, must read actual bytes, must match sha256
    if expired:
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "EXTERNAL_ARTIFACT_EXPIRED",
            "detail": "Expired external artifact cannot be accepted in acceptance phase.",
        }

    byte_path = _resolve_external_artifact_path(root, ext)
    if byte_path is None:
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "UNKNOWN",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "EXTERNAL_ARTIFACT_UNREADABLE",
            "detail": "External artifact has no readable local byte source for acceptance-phase digest check.",
        }
    try:
        if byte_path.is_symlink() or not byte_path.is_file():
            return {
                "schema_version": 1,
                "ok": False,
                "verdict": "UNKNOWN",
                "phase": norm_phase,
                "artifact_kind": "external",
                "reason": "EXTERNAL_ARTIFACT_UNREADABLE",
                "detail": f"External artifact path {str(byte_path)!r} is missing, unreadable, or a symlink.",
            }
        with byte_path.open("rb") as stream:
            actual_sha = hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, ValueError, RuntimeError) as exc:
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "UNKNOWN",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "EXTERNAL_ARTIFACT_UNREADABLE",
            "detail": str(exc),
        }

    if actual_sha != declared_sha:
        return {
            "schema_version": 1,
            "ok": False,
            "verdict": "FAIL",
            "phase": norm_phase,
            "artifact_kind": "external",
            "reason": "ARTIFACT_SHA256_MISMATCH",
            "expected_sha256": declared_sha,
            "actual_sha256": actual_sha,
            "detail": "External artifact bytes do not match declared sha256 (tampered or corrupted).",
        }

    declared_vid = str(ext.get("verification_input_digest") or evidence.get("verification_input_digest") or "").strip()
    if declared_vid:
        ref_for_vid = exp_cand or _git_output(root, "rev-parse", "HEAD").strip()
        actual_vid = str(
            compute_repo_verification_input_digest(
                root,
                goal_id=str(ext.get("goal_id") or evidence.get("goal_id") or "").strip() or None,
                task_id=str(ext.get("producer_task") or ext.get("task_id") or evidence.get("producer_task") or evidence.get("task_id") or "").strip(),
                ref=ref_for_vid if ref_for_vid else "",
            ).get("verification_input_digest")
            or ""
        )
        if actual_vid and declared_vid != actual_vid:
            return {
                "schema_version": 1,
                "ok": False,
                "verdict": "FAIL",
                "phase": norm_phase,
                "artifact_kind": "external",
                "reason": "VERIFICATION_INPUT_DIGEST_MISMATCH",
                "verification_input_digest": declared_vid,
                "actual_verification_input_digest": actual_vid,
                "detail": "External artifact verification_input_digest does not match current Git repository state.",
            }

    return {
        "schema_version": 1,
        "ok": True,
        "verdict": "PASS",
        "phase": norm_phase,
        "artifact_kind": "external",
        "reason": "EXTERNAL_ARTIFACT_VERIFIED",
        "sha256": actual_sha,
        "candidate_sha": cand_sha,
        "run_id": run_id,
        "run_attempt": raw_attempt,
        "env_fingerprint": env_fp,
        "uri": uri,
        "local_path": local_path,
    }


def _safe_handle_id(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw).strip()).strip("-.")
    if not cleaned or ".." in cleaned:
        raise ValueError(f"INVALID_HANDLE_ID: {raw!r}")
    return cleaned


def validate_exploration_branch(branch: str) -> tuple[bool, str]:
    """Validate that an isolated exploration branch uses an exploration prefix and never an auto-PR prefix."""
    norm = str(branch or "").strip()
    if not norm:
        return False, "MISSING_EXPLORATION_BRANCH"
    lower = norm.lower()
    for forbidden in FORBIDDEN_AUTO_PR_BRANCH_PREFIXES:
        if lower.startswith(forbidden):
            return False, f"FORBIDDEN_AUTO_PR_BRANCH_PREFIX:{forbidden}"
    for allowed in ALLOWED_EXPLORATION_BRANCH_PREFIXES:
        if lower.startswith(allowed) and len(norm) > len(allowed):
            return True, "ALLOWED_EXPLORATION_BRANCH"
    return False, f"INVALID_EXPLORATION_BRANCH_PREFIX:{norm}"


def record_run_handle(
    repo_root: Path,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Persist an isolated exploration native Run Handle under `.agents/research/run-handles/`.

    Requires NO write lease and NEVER mutates authoritative coordination or goal state.
    Rejects auto-PR branch prefixes (`feat/`, `fix/`, `chore/`, `refactor/`, `docs/`),
    allowing only isolated exploration prefixes (`research/`, `probe/`, `exp/`).
    """
    if not isinstance(payload, dict):
        raise ValueError("INVALID_RUN_HANDLE_PAYLOAD: payload must be a JSON object.")

    branch = str(payload.get("branch") or "").strip()
    branch_ok, branch_reason = validate_exploration_branch(branch)
    if not branch_ok:
        raise ValueError(f"{branch_reason}: isolated Run Handle branch {branch!r} rejected.")

    commit_sha = str(payload.get("commit_sha") or "").strip()
    if not _HEX_COMMIT_RE.fullmatch(commit_sha):
        raise ValueError(f"INVALID_COMMIT_SHA: expected immutable commit SHA, got {commit_sha!r}.")

    run_id = str(payload.get("run_id") or "").strip()
    if not run_id:
        raise ValueError("MISSING_RUN_ID: Run Handle requires non-empty `run_id`.")

    raw_attempt = payload.get("run_attempt", 1)
    if type(raw_attempt) is not int or raw_attempt < 1:
        raise ValueError(f"INVALID_RUN_ATTEMPT: expected positive integer, got {raw_attempt!r}.")

    provider = str(payload.get("source_provider") or payload.get("provider") or "ci_runner").strip()
    if not provider:
        raise ValueError("MISSING_SOURCE_PROVIDER: Run Handle requires non-empty `source_provider`.")

    raw_hid = str(payload.get("handle_id") or f"rh-{run_id}-a{raw_attempt}").strip()
    handle_id = _safe_handle_id(raw_hid)

    artifact_digests = payload.get("artifact_digests")
    if artifact_digests is None:
        norm_digests: dict[str, str] | list[str] = {}
    elif isinstance(artifact_digests, dict):
        norm_digests = {str(k).strip(): str(v).strip() for k, v in sorted(artifact_digests.items()) if str(k).strip()}
    elif isinstance(artifact_digests, list):
        norm_digests = [str(x).strip() for x in artifact_digests if str(x).strip()]
    else:
        raise ValueError("INVALID_ARTIFACT_DIGESTS: expected dict or list.")

    record: dict[str, Any] = {
        "schema_version": 1,
        "handle_id": handle_id,
        "branch": branch,
        "commit_sha": commit_sha,
        "source_provider": provider,
        "run_id": run_id,
        "run_attempt": raw_attempt,
        "workflow_ref": str(payload.get("workflow_ref") or "").strip(),
        "env_fingerprint": str(payload.get("env_fingerprint") or "").strip(),
        "artifact_digests": norm_digests,
        "goal_id": str(payload.get("goal_id") or "").strip(),
        "task_id": str(payload.get("task_id") or "").strip(),
        "summary": str(payload.get("summary") or "").strip(),
        "recorded_at": str(payload.get("recorded_at") or _utc_now_iso()).strip(),
        "requires_write_lease": False,
        "mutates_authoritative_state": False,
    }

    root = Path(repo_root)
    handles_dir = root / RUN_HANDLES_DIR_REL
    handles_dir.mkdir(parents=True, exist_ok=True)
    target = handles_dir / f"{handle_id}.json"
    target.write_text(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return {
        "ok": True,
        "handle_id": handle_id,
        "path": f"{RUN_HANDLES_DIR_REL}/{handle_id}.json",
        "requires_write_lease": False,
        "mutates_authoritative_state": False,
        "handle": record,
    }


def load_run_handles(
    repo_root: Path,
    *,
    handle_id: str | None = None,
    branch: str | None = None,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    """Load persisted Run Handles from `.agents/research/run-handles/`."""
    handles_dir = Path(repo_root) / RUN_HANDLES_DIR_REL
    if not handles_dir.is_dir():
        return []

    if handle_id:
        safe_id = _safe_handle_id(handle_id)
        fp = handles_dir / f"{safe_id}.json"
        if not fp.is_file():
            return []
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [data] if isinstance(data, dict) else []

    results: list[dict[str, Any]] = []
    for fp in sorted(handles_dir.glob("*.json")):
        if not fp.is_file():
            continue
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if branch and str(data.get("branch", "")).strip() != branch.strip():
            continue
        if run_id and str(data.get("run_id", "")).strip() != run_id.strip():
            continue
        results.append(data)
    return results


def evaluate_adaptive_circuit_breaker(
    attempts: list[dict[str, Any]],
    *,
    budgets: dict[str, float | int] | None = None,
    max_cost_units: float | int | None = None,
    max_wall_seconds: float | int | None = None,
) -> dict[str, Any]:
    """Progress-aware adaptive circuit breaker with NO fixed rework round cap (§4.2).

    Allows arbitrary multi-round convergence (4+ rounds) while verified progress is
    observed within configured resource budgets. Immediately trips/degrades on:
    1. Unrecoverable capability / authorization / environment block.
    2. Explicit resource or budget exhaustion.
    3. Repeated identical failure root-cause signature with zero verified progress.
    """
    merged_budgets: dict[str, float] = {}
    for k, v in (budgets or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            merged_budgets[str(k).strip()] = float(v)
    if max_cost_units is not None and not isinstance(max_cost_units, bool) and max_cost_units > 0:
        merged_budgets["cost_units"] = float(max_cost_units)
    if max_wall_seconds is not None and not isinstance(max_wall_seconds, bool) and max_wall_seconds > 0:
        merged_budgets["wall_seconds"] = float(max_wall_seconds)

    totals: dict[str, float] = {k: 0.0 for k in merged_budgets}
    prev_failure_sig: str | None = None
    prev_open_defects: int | None = None
    progress_rounds = 0

    for idx, att in enumerate(attempts or [], start=1):
        if not isinstance(att, dict):
            continue

        # 1. Unrecoverable capability / auth / environment block
        fcat = str(att.get("failure_category") or "").strip().lower()
        if bool(att.get("unrecoverable_block", False)) or fcat in UNRECOVERABLE_BLOCK_CATEGORIES:
            return {
                "schema_version": 1,
                "status": "TRIPPED",
                "tripped": True,
                "action": "BLOCK_OR_ESCALATE",
                "reason": "UNRECOVERABLE_CAPABILITY_OR_AUTH_BLOCK",
                "round": idx,
                "fixed_round_cap": None,
                "failure_category": fcat or "unrecoverable_block",
                "block_detail": str(att.get("block_reason") or att.get("failure_signature") or "").strip(),
                "totals": totals,
                "budgets": merged_budgets,
                "progress_rounds": progress_rounds,
            }

        # 2. Accumulate resource usage and check explicit budgets
        if "cost_units" in att or "cost" in att:
            val = att.get("cost_units", att.get("cost", 0))
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                totals["cost_units"] = totals.get("cost_units", 0.0) + float(val)
        if "wall_seconds" in att:
            val = att.get("wall_seconds", 0)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                totals["wall_seconds"] = totals.get("wall_seconds", 0.0) + float(val)
        raw_usage = att.get("usage")
        if isinstance(raw_usage, dict):
            for uk, uv in raw_usage.items():
                if isinstance(uv, (int, float)) and not isinstance(uv, bool):
                    uk_str = str(uk).strip()
                    totals[uk_str] = totals.get(uk_str, 0.0) + float(uv)

        exceeded: list[dict[str, Any]] = []
        for bkey, blimit in merged_budgets.items():
            used = totals.get(bkey, 0.0)
            if used > blimit:
                exceeded.append({"budget": bkey, "used": used, "limit": blimit})
        if exceeded:
            return {
                "schema_version": 1,
                "status": "TRIPPED",
                "tripped": True,
                "action": "DEGRADE_OR_HALT",
                "reason": "RESOURCE_BUDGET_EXCEEDED",
                "round": idx,
                "fixed_round_cap": None,
                "exceeded_budgets": exceeded,
                "totals": totals,
                "budgets": merged_budgets,
                "progress_rounds": progress_rounds,
            }

        # Check convergence
        open_defects = att.get("open_defects")
        if (isinstance(open_defects, int) and not isinstance(open_defects, bool) and open_defects == 0) or bool(
            att.get("converged", False)
        ):
            progress_rounds += 1
            return {
                "schema_version": 1,
                "status": "CONVERGED",
                "tripped": False,
                "action": "COMPLETE",
                "reason": "OBLIGATIONS_SATISFIED",
                "round": idx,
                "fixed_round_cap": None,
                "totals": totals,
                "budgets": merged_budgets,
                "progress_rounds": progress_rounds,
            }

        # 3. Repeated identical failure root-cause signature with zero verified progress
        sig = str(att.get("failure_signature") or "").strip()
        same_cause = bool(sig) and prev_failure_sig is not None and sig == prev_failure_sig

        cur_defects: int | None = (
            open_defects if isinstance(open_defects, int) and not isinstance(open_defects, bool) else None
        )
        explicit_progress = att.get("verified_progress")
        if cur_defects is not None and prev_open_defects is not None:
            made_progress = (cur_defects < prev_open_defects) or (explicit_progress is True and cur_defects <= prev_open_defects)
        elif explicit_progress is not None:
            made_progress = bool(explicit_progress)
        else:
            made_progress = not same_cause

        if same_cause and not made_progress:
            return {
                "schema_version": 1,
                "status": "TRIPPED",
                "tripped": True,
                "action": "DEGRADE_SERIAL_OR_REPLAN",
                "reason": "NO_PROGRESS_REPEAT_FAILURE",
                "round": idx,
                "fixed_round_cap": None,
                "repeated_failure_signature": sig,
                "open_defects": cur_defects,
                "totals": totals,
                "budgets": merged_budgets,
                "progress_rounds": progress_rounds,
            }

        if idx == 1 or made_progress:
            progress_rounds += 1
        prev_failure_sig = sig
        prev_open_defects = cur_defects

    return {
        "schema_version": 1,
        "status": "CONTINUE",
        "tripped": False,
        "action": "CONTINUE",
        "reason": "VERIFIED_PROGRESS_WITHIN_BUDGET",
        "round": len(attempts or []),
        "fixed_round_cap": None,
        "totals": totals,
        "budgets": merged_budgets,
        "progress_rounds": progress_rounds,
    }
# ---------------------------------------------------------------------------
# v0.5.1 T505: Unified lock adapter, bounded same-goal concurrency (per-work-unit
# lease CLI), artifact-driven DAG early release / cycle rejection / invalidation
# freeze, and controlled plan-revision transactions (§3, §5.1, §5.3).
# ---------------------------------------------------------------------------


def _parse_iso_utc(raw: str) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    normalized = str(raw).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _format_iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_coord_defaults(coord: dict[str, Any]) -> dict[str, Any]:
    out = dict(coord)
    out.setdefault("schema_version", 1)
    max_conc = out.get("max_concurrency", 1)
    if not isinstance(max_conc, int) or isinstance(max_conc, bool) or max_conc < 1:
        max_conc = 1
    out["max_concurrency"] = max_conc
    ft = out.get("fencing_token", 0)
    if not isinstance(ft, int) or isinstance(ft, bool) or ft < 0:
        ft = 0
    out["fencing_token"] = ft
    pr = out.get("plan_revision", 1)
    if not isinstance(pr, int) or isinstance(pr, bool) or pr < 1:
        pr = 1
    out["plan_revision"] = pr
    if not isinstance(out.get("plan_revisions"), list):
        out["plan_revisions"] = []
    if not isinstance(out.get("active_goals"), dict):
        out["active_goals"] = {}
    if not isinstance(out.get("leases"), dict):
        out["leases"] = {}
    if not isinstance(out.get("resources"), dict):
        out["resources"] = {}
    if not isinstance(out.get("artifacts"), dict):
        out["artifacts"] = {}
    if not isinstance(out.get("frozen_units"), dict):
        out["frozen_units"] = {}
    if not isinstance(out.get("committed_tx_ids"), list):
        out["committed_tx_ids"] = []
    if not isinstance(out.get("committed_tx_meta"), dict):
        out["committed_tx_meta"] = {}
    if not isinstance(out.get("integration_queue"), list):
        out["integration_queue"] = []
    if not isinstance(out.get("conflict_history"), list):
        out["conflict_history"] = []
    if not isinstance(out.get("umbrellas"), dict):
        out["umbrellas"] = {}
    if not isinstance(out.get("goal_commits"), dict):
        out["goal_commits"] = {}
    return out


def save_coordination(repo_root: Path, coord: dict[str, Any]) -> Path:
    """Persist `.agents/coordination.json` deterministically."""
    root = Path(repo_root)
    coord_path = root / COORDINATION_REL
    coord_path.parent.mkdir(parents=True, exist_ok=True)
    coord_path.write_text(
        json.dumps(coord, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return coord_path


def _lease_state(lease: dict[str, Any]) -> str:
    return str(lease.get("state") or "ACTIVE").strip().upper()


def _lease_expires_at(lease: dict[str, Any]) -> str:
    return str(lease.get("expires_at") or lease.get("expire_at") or "").strip()


def _is_lease_expired(lease: dict[str, Any], now_utc: datetime) -> bool:
    exp_dt = _parse_iso_utc(_lease_expires_at(lease))
    return exp_dt is None or now_utc >= exp_dt


def _is_lease_active(lease: dict[str, Any], now_utc: datetime) -> bool:
    if not isinstance(lease, dict):
        return False
    if _lease_state(lease) not in {"ACTIVE", "LOCKED", "RELEASING"}:
        return False
    return not _is_lease_expired(lease, now_utc)


def _prune_expired_resources(coord: dict[str, Any], now_utc: datetime) -> None:
    leases = coord.get("leases") or {}
    active_res_owners: dict[str, str] = {}
    for unit_key, lease in leases.items():
        if not isinstance(lease, dict):
            continue
        if _is_lease_active(lease, now_utc):
            for res in lease.get("resources") or []:
                r = str(res).strip()
                if r:
                    active_res_owners[r] = str(lease.get("owner") or unit_key).strip()
    existing_res = coord.get("resources") or {}
    # Preserve any manually injected resource locks that do not belong to an expired lease,
    # while dropping resources belonging to expired/non-active leases.
    inactive_res: set[str] = set()
    for lease in leases.values():
        if isinstance(lease, dict) and not _is_lease_active(lease, now_utc):
            for res in lease.get("resources") or []:
                r = str(res).strip()
                if r:
                    inactive_res.add(r)
    new_res: dict[str, str] = {}
    for r, holder in existing_res.items():
        r_key = str(r).strip()
        if not r_key:
            continue
        if r_key in active_res_owners:
            new_res[r_key] = active_res_owners[r_key]
        elif r_key not in inactive_res:
            new_res[r_key] = str(holder).strip()
    for r, holder in active_res_owners.items():
        new_res[r] = holder
    coord["resources"] = new_res


def _resolve_default_goal_id(coord: dict[str, Any], goal_id: str | None = None) -> str:
    if goal_id and str(goal_id).strip():
        return str(goal_id).strip()
    active_goals = coord.get("active_goals") or {}
    if isinstance(active_goals, dict) and active_goals:
        for gid in sorted(active_goals):
            entry = active_goals.get(gid)
            if isinstance(entry, dict) and str(entry.get("status", "")).upper() == "ACTIVE":
                return gid
        return sorted(active_goals)[0]
    return ""


def read_lock_view(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], bool]:
    """Return `(lock_dict, is_unified)` across legacy `.agents/lock.json` and unified `.agents/coordination.json`."""
    root = Path(repo_root)
    if not is_unified_state(root):
        lock_path = root / LEGACY_LOCK_REL
        if not lock_path.is_file():
            return {}, False
        try:
            data = json.loads(lock_path.read_text(encoding="utf-8"))
            return (data if isinstance(data, dict) else {}), False
        except (OSError, ValueError):
            return {}, False

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = _ensure_coord_defaults(load_coordination(root))
    gid = _resolve_default_goal_id(coord, goal_id=goal_id)
    token = int(coord.get("fencing_token", 0) or 0)
    max_conc = int(coord.get("max_concurrency", 1) or 1)
    active_goals = coord.get("active_goals") or {}
    goal_entry = active_goals.get(gid) if isinstance(active_goals, dict) and gid else None
    goal_status = str(goal_entry.get("status", "ACTIVE")).strip().upper() if isinstance(goal_entry, dict) else "HALTED"

    leases = coord.get("leases") or {}
    active_leases: list[tuple[str, dict[str, Any]]] = []
    expired_active_leases: list[tuple[str, dict[str, Any]]] = []
    for unit_key in sorted(leases):
        lease = leases.get(unit_key)
        if not isinstance(lease, dict):
            continue
        l_state = _lease_state(lease)
        if l_state not in {"ACTIVE", "LOCKED", "RELEASING"}:
            continue
        if _is_lease_expired(lease, now_utc):
            expired_active_leases.append((unit_key, lease))
        else:
            active_leases.append((unit_key, lease))

    base_view: dict[str, Any] = {
        "schema_version": 2,
        "status": "unlocked",
        "owner": "",
        "task_id": "",
        "goal_id": gid,
        "fencing_token": token,
        "acquired_at": "",
        "heartbeat_at": "",
        "expire_at": "",
        "base_sha": "",
        "max_concurrency": max_conc,
        "active_lease_count": len(active_leases),
        "plan_revision": int(coord.get("plan_revision", 1) or 1),
    }

    if goal_status == "COMPLETED":
        base_view["status"] = "completed"
        return base_view, True
    if goal_status == "HALTED" and not active_leases:
        base_view["status"] = "halted"
        return base_view, True

    chosen: tuple[str, dict[str, Any]] | None = None
    if active_leases:
        # Prefer a lease belonging to the resolved goal_id
        for item in active_leases:
            uk, lobj = item
            if gid and (str(lobj.get("goal_id") or "") == gid or uk.startswith(f"{gid}/")):
                chosen = item
                break
        if chosen is None:
            chosen = active_leases[0]
        uk, lobj = chosen
        tid = str(lobj.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)).strip()
        l_st = "releasing" if _lease_state(lobj) == "RELEASING" else "locked"
        base_view.update({
            "status": l_st,
            "owner": str(lobj.get("owner") or "").strip(),
            "task_id": tid,
            "acquired_at": str(lobj.get("acquired_at") or "").strip(),
            "heartbeat_at": str(lobj.get("heartbeat_at") or "").strip(),
            "expire_at": _lease_expires_at(lobj),
            "base_sha": str(lobj.get("base_sha") or "").strip(),
            "lease_epoch": int(lobj.get("lease_epoch", token) or token),
        })
        return base_view, True

    if expired_active_leases:
        uk, lobj = expired_active_leases[0]
        tid = str(lobj.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)).strip()
        l_st = "releasing" if _lease_state(lobj) == "RELEASING" else "locked"
        base_view.update({
            "status": l_st,
            "owner": str(lobj.get("owner") or "").strip(),
            "task_id": tid,
            "acquired_at": str(lobj.get("acquired_at") or "").strip(),
            "heartbeat_at": str(lobj.get("heartbeat_at") or "").strip(),
            "expire_at": _lease_expires_at(lobj),
            "base_sha": str(lobj.get("base_sha") or "").strip(),
            "lease_epoch": int(lobj.get("lease_epoch", token) or token),
        })
        return base_view, True

    return base_view, True


def write_unified_lock(
    repo_root: Path,
    *,
    status: str,
    owner: str = "",
    task_id: str = "",
    goal_id: str = "",
    fencing_token: int | None = None,
    base_sha: str = "",
    acquired_at: str = "",
    heartbeat_at: str = "",
    expire_at: str = "",
) -> dict[str, Any]:
    """Update `.agents/coordination.json` for `lock`/`unlock` transitions without ever creating `.agents/lock.json`."""
    root = Path(repo_root)
    coord = _ensure_coord_defaults(load_coordination(root))
    gid = _resolve_default_goal_id(coord, goal_id=goal_id)
    cur_token = int(coord.get("fencing_token", 0) or 0)
    new_token = max(cur_token, int(fencing_token)) if fencing_token is not None else cur_token
    coord["fencing_token"] = new_token

    norm_status = str(status or "unlocked").strip().lower()
    leases = coord["leases"]
    resources = coord["resources"]

    def _release_lease_resources(lobj: dict[str, Any]) -> None:
        for res in lobj.get("resources") or []:
            r_key = str(res).strip()
            if r_key and r_key in resources:
                del resources[r_key]

    if norm_status in {"locked", "releasing"} and task_id:
        if gid and gid not in coord["active_goals"]:
            coord["active_goals"][gid] = {
                "status": "ACTIVE",
                "umbrella_ref": None,
                "goal_dir": f"{GOALS_DIR_REL}/{gid}",
            }
        unit_key = f"{gid}/{task_id}" if gid else task_id
        # Clear any stale expired leases on the same unit or (when max_concurrency == 1) other units
        if int(coord.get("max_concurrency", 1) or 1) == 1:
            for uk in list(leases.keys()):
                if uk != unit_key and _lease_state(leases[uk]) in {"ACTIVE", "LOCKED", "RELEASING"}:
                    _release_lease_resources(leases[uk])
                    del leases[uk]
        leases[unit_key] = {
            "goal_id": gid,
            "task_id": task_id,
            "owner": owner,
            "lease_epoch": new_token,
            "state": "RELEASING" if norm_status == "releasing" else "ACTIVE",
            "base_sha": base_sha,
            "plan_revision": int(coord.get("plan_revision", 1) or 1),
            "resources": [],
            "acquired_at": acquired_at,
            "heartbeat_at": heartbeat_at,
            "expires_at": expire_at,
        }
    elif norm_status == "unlocked":
        if task_id:
            unit_key = f"{gid}/{task_id}" if gid else task_id
            if unit_key in leases:
                _release_lease_resources(leases[unit_key])
                del leases[unit_key]
        else:
            for uk in list(leases.keys()):
                lobj = leases[uk]
                if not isinstance(lobj, dict):
                    continue
                if _lease_state(lobj) in {"ACTIVE", "LOCKED", "RELEASING"}:
                    if not gid or str(lobj.get("goal_id") or "") == gid or uk.startswith(f"{gid}/"):
                        _release_lease_resources(lobj)
                        del leases[uk]
    elif norm_status in {"completed", "halted"}:
        if gid and gid in coord["active_goals"]:
            coord["active_goals"][gid]["status"] = norm_status.upper()
        for uk in list(leases.keys()):
            lobj = leases[uk]
            if isinstance(lobj, dict) and (not gid or str(lobj.get("goal_id") or "") == gid or uk.startswith(f"{gid}/")):
                _release_lease_resources(lobj)
                del leases[uk]

    save_coordination(root, coord)
    return coord


def normalize_artifact_deps(raw_deps: Any) -> list[dict[str, str]]:
    """Normalize `artifact_deps` from list of `{producer_task, artifact_id}` dicts or `producer_task:artifact_id` strings."""
    if not raw_deps:
        return []
    items = raw_deps if isinstance(raw_deps, (list, tuple)) else [raw_deps]
    normalized: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        producer = ""
        art_id = ""
        if isinstance(item, dict):
            producer = str(item.get("producer_task") or item.get("producer") or item.get("task_id") or "").strip()
            art_id = str(item.get("artifact_id") or item.get("artifact") or item.get("id") or "").strip()
        elif isinstance(item, str):
            s = item.strip()
            if ":" in s:
                left, right = s.split(":", 1)
                producer = left.strip()
                art_id = right.strip()
        if producer and art_id and (producer, art_id) not in seen:
            seen.add((producer, art_id))
            normalized.append({"producer_task": producer, "artifact_id": art_id})
    return normalized


def artifact_registry_key(goal_id: str, producer_task: str, artifact_id: str) -> str:
    return f"{str(goal_id).strip()}:{str(producer_task).strip()}:{str(artifact_id).strip()}"


def detect_dag_cycles(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Detect dependency cycles across the combined `depends_on` + `artifact_deps` graph."""
    task_map: dict[str, dict[str, Any]] = {}
    for t in tasks or []:
        if isinstance(t, dict):
            tid = str(t.get("id") or "").strip()
            if tid:
                task_map[tid] = t

    adj: dict[str, list[str]] = {}
    unknown_deps: list[dict[str, str]] = []
    for tid, t in task_map.items():
        edges: list[str] = []
        seen_e: set[str] = set()
        for dep in t.get("depends_on") or []:
            d = str(dep).strip()
            if not d:
                continue
            if d not in task_map:
                unknown_deps.append({"task_id": tid, "dep": d, "edge_type": "depends_on"})
            elif d not in seen_e:
                seen_e.add(d)
                edges.append(d)
        for adep in normalize_artifact_deps(t.get("artifact_deps")):
            p = adep["producer_task"]
            if p not in task_map:
                unknown_deps.append({"task_id": tid, "dep": p, "edge_type": "artifact_deps"})
            elif p not in seen_e:
                seen_e.add(p)
                edges.append(p)
        adj[tid] = edges

    color: dict[str, int] = {}
    stack: list[str] = []
    cycle_path: list[str] = []

    def _dfs(node: str) -> bool:
        nonlocal cycle_path
        color[node] = 1
        stack.append(node)
        for nxt in adj.get(node, []):
            c = color.get(nxt, 0)
            if c == 1:
                idx = stack.index(nxt)
                cycle_path = stack[idx:] + [nxt]
                return True
            if c == 0 and _dfs(nxt):
                return True
        stack.pop()
        color[node] = 2
        return False

    for tid in task_map:
        if color.get(tid, 0) == 0 and _dfs(tid):
            return {
                "ok": False,
                "has_cycle": True,
                "code": "DAG_CYCLE_DETECTED",
                "cycle": cycle_path,
                "unknown_deps": unknown_deps,
            }

    return {
        "ok": True,
        "has_cycle": False,
        "code": "OK",
        "cycle": [],
        "unknown_deps": unknown_deps,
    }


def _load_goal_tasks_lightweight(repo_root: Path, goal_id: str | None = None) -> list[dict[str, Any]]:
    """Minimal stdlib YAML reader for TASKS.yaml (`id`, `status`, `depends_on`, `artifact_deps`)."""
    goal_dir = resolve_active_goal_dir(repo_root, goal_id=goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    if not tasks_path.is_file():
        return []
    text = tasks_path.read_text(encoding="utf-8", errors="ignore")
    tasks: list[dict[str, Any]] = []
    cur_task: dict[str, Any] | None = None
    cur_list_key: str | None = None
    cur_dict_item: dict[str, Any] | None = None
    in_tasks = False
    item_indent: int | None = None
    key_indent: int | None = None

    def _strip_val(v: str) -> str:
        s = v.strip()
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
            return s[1:-1]
        return s

    def _parse_inline(v: str) -> Any:
        s = v.strip()
        if s == "[]":
            return []
        if s.startswith("[") and s.endswith("]"):
            inner = s[1:-1].strip()
            if not inner:
                return []
            if "{" in inner:
                try:
                    return json.loads(s)
                except ValueError:
                    pass
            return [_strip_val(part) for part in inner.split(",") if part.strip()]
        return _strip_val(s)

    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        stripped = raw.strip()
        if indent == 0 and not (in_tasks and stripped.startswith("- ")):
            if stripped == "tasks:":
                in_tasks = True
            else:
                in_tasks = False
            cur_task = None
            cur_list_key = None
            cur_dict_item = None
            item_indent = None
            key_indent = None
            continue
        if not in_tasks:
            continue
        if cur_task is not None and cur_list_key is not None and key_indent is not None:
            if indent >= key_indent and stripped.startswith("- "):
                rest = stripped[2:].strip()
                lst = cur_task.setdefault(cur_list_key, [])
                if (
                    not rest.startswith(('"', "'"))
                    and re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*:\s*", rest)
                    and (": " in rest or rest.endswith(":"))
                ):
                    dk, dv = rest.split(":", 1)
                    cur_dict_item = {dk.strip(): _parse_inline(dv)}
                    lst.append(cur_dict_item)
                else:
                    cur_dict_item = None
                    lst.append(_parse_inline(rest))
                continue
            if cur_dict_item is not None and indent > key_indent and ":" in stripped and not stripped.startswith("- "):
                dk, dv = stripped.split(":", 1)
                cur_dict_item[dk.strip()] = _parse_inline(dv)
                continue
        if stripped.startswith("- ") and (item_indent is None or indent == item_indent):
            item_indent = indent
            key_indent = indent + 2
            cur_task = {}
            tasks.append(cur_task)
            cur_list_key = None
            cur_dict_item = None
            rest = stripped[2:].strip()
            if ":" in rest:
                k, v = rest.split(":", 1)
                key = k.strip()
                vs = v.strip()
                if vs == "":
                    cur_task[key] = []
                    cur_list_key = key
                else:
                    cur_task[key] = _parse_inline(vs)
            continue
        if cur_task is not None and item_indent is not None and indent > item_indent and ":" in stripped:
            if key_indent is None or indent < key_indent:
                key_indent = indent
            if indent == key_indent:
                cur_dict_item = None
                k, v = stripped.split(":", 1)
                key = k.strip()
                vs = v.strip()
                if vs == "":
                    cur_task[key] = []
                    cur_list_key = key
                else:
                    cur_task[key] = _parse_inline(vs)
                    cur_list_key = None
    return tasks


def check_artifact_deps_ready(
    coord: dict[str, Any],
    goal_id: str,
    task: dict[str, Any],
) -> tuple[bool, str, list[str]]:
    """Check whether a task's `artifact_deps` are all authoritatively VERIFIED and not frozen."""
    tid = str(task.get("id") or "").strip()
    unit_key = f"{goal_id}/{tid}" if goal_id else tid
    frozen_units = coord.get("frozen_units") or {}
    if unit_key in frozen_units:
        return False, "UPSTREAM_ARTIFACT_INVALIDATED", [unit_key]

    artifacts = coord.get("artifacts") or {}
    missing_or_unverified: list[str] = []
    invalidated: list[str] = []
    for dep in normalize_artifact_deps(task.get("artifact_deps")):
        key = artifact_registry_key(goal_id, dep["producer_task"], dep["artifact_id"])
        entry = artifacts.get(key)
        if isinstance(entry, dict) and str(entry.get("status") or "").strip().upper() == "INVALIDATED":
            invalidated.append(key)
        elif (
            not isinstance(entry, dict)
            or str(entry.get("status") or "").strip().upper() != "VERIFIED"
            or not str(entry.get("artifact_digest") or "").strip()
        ):
            missing_or_unverified.append(key)

    if invalidated:
        return False, "UPSTREAM_ARTIFACT_INVALIDATED", invalidated
    if missing_or_unverified:
        return False, "ARTIFACT_NOT_VERIFIED", missing_or_unverified
    return True, "OK", []


def publish_artifact(
    repo_root: Path,
    *,
    goal_id: str,
    producer_task: str,
    artifact_id: str,
    artifact_digest: str = "",
    artifact_path: str | Path | None = None,
    verified_by: str = "",
    metadata: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record an authoritatively VERIFIED producer artifact in `.agents/coordination.json`.

    When `artifact_path` is provided, Forge itself reads the real file bytes, computes
    its SHA-256 (rejecting missing/empty/symlink files or explicit digest mismatch),
    binds `candidate_sha = git rev-parse HEAD`, and computes `verification_input_digest`
    directly from the real Git tree.
    """
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for publish-artifact.",
        }
    gid = str(goal_id or "").strip()
    ptask = str(producer_task or "").strip()
    aid = str(artifact_id or "").strip()
    digest = str(artifact_digest or "").strip()
    raw_path = str(artifact_path or "").strip() if artifact_path is not None else ""

    if not gid or not ptask or not aid or (not digest and not raw_path):
        return {
            "ok": False,
            "code": "INVALID_ARTIFACT_PARAMS",
            "error": "goal_id, producer_task, artifact_id, and either artifact_digest or artifact_path must be non-empty.",
        }

    bound_candidate_sha = ""
    bound_verification_digest = ""
    stored_artifact_path = ""
    size_bytes: int | None = None

    if raw_path:
        resolved_root = root.resolve()
        raw_p = Path(raw_path)
        if ".." in raw_p.parts:
            return {
                "ok": False,
                "code": "INVALID_ARTIFACT_FILE",
                "error": f"Artifact path must not contain parent traversal ('..'): {raw_path}",
            }
        if raw_p.is_absolute():
            try:
                rel_p = raw_p.relative_to(root)
                walk_base = root
            except ValueError:
                try:
                    rel_p = raw_p.relative_to(resolved_root)
                    walk_base = resolved_root
                except ValueError:
                    return {
                        "ok": False,
                        "code": "INVALID_ARTIFACT_FILE",
                        "error": f"Artifact path is outside repository root: {raw_path}",
                    }
        else:
            rel_p = raw_p
            walk_base = root

        cur = walk_base
        for part in rel_p.parts:
            cur = cur / part
            if cur.is_symlink():
                return {
                    "ok": False,
                    "code": "INVALID_ARTIFACT_FILE",
                    "error": f"Artifact path traverses a symlink ({cur}): {raw_path}",
                }
        ap = cur
        if not ap.is_file():
            return {
                "ok": False,
                "code": "INVALID_ARTIFACT_FILE",
                "error": f"Artifact file is missing or not a regular file: {raw_path}",
            }
        try:
            stored_artifact_path = ap.resolve().relative_to(resolved_root).as_posix()
        except ValueError:
            return {
                "ok": False,
                "code": "INVALID_ARTIFACT_FILE",
                "error": f"Artifact path resolves outside repository root: {raw_path}",
            }
        try:
            st = ap.stat()
            if st.st_size <= 0:
                return {
                    "ok": False,
                    "code": "EMPTY_ARTIFACT_FILE",
                    "error": f"Artifact file is empty (0 bytes): {raw_path}",
                }
            size_bytes = int(st.st_size)
            with ap.open("rb") as stream:
                computed_sha = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError as exc:
            return {
                "ok": False,
                "code": "UNREADABLE_ARTIFACT_FILE",
                "error": f"Failed to read artifact file {raw_path}: {exc}",
            }
        if digest and digest.lower() != computed_sha:
            return {
                "ok": False,
                "code": "ARTIFACT_DIGEST_MISMATCH",
                "expected_digest": digest.lower(),
                "actual_digest": computed_sha,
                "error": f"Provided artifact_digest ({digest}) does not match real file SHA-256 ({computed_sha}).",
            }
        digest = computed_sha
        bound_candidate_sha = _git_output(root, "rev-parse", "HEAD").strip()
        vid_info = compute_repo_verification_input_digest(
            root,
            goal_id=gid,
            task_id=ptask,
            ref=bound_candidate_sha,
        )
        bound_verification_digest = str(vid_info.get("verification_input_digest") or "")

    now_iso = _format_iso_utc(now or datetime.now(UTC))
    coord = _ensure_coord_defaults(load_coordination(root))
    key = artifact_registry_key(gid, ptask, aid)
    entry: dict[str, Any] = {
        "goal_id": gid,
        "producer_task": ptask,
        "artifact_id": aid,
        "artifact_digest": digest,
        "status": "VERIFIED",
        "verified_by": str(verified_by or "").strip(),
        "plan_revision": int(coord.get("plan_revision", 1) or 1),
        "published_at": now_iso,
        "metadata": dict(metadata) if isinstance(metadata, dict) else {},
    }
    if stored_artifact_path:
        entry["artifact_path"] = stored_artifact_path
    if size_bytes is not None:
        entry["size_bytes"] = size_bytes
    if bound_candidate_sha:
        entry["candidate_sha"] = bound_candidate_sha
    if bound_verification_digest:
        entry["verification_input_digest"] = bound_verification_digest
    coord["artifacts"][key] = entry

    # Unfreeze downstream units whose invalidated_artifacts list is cleared by re-verification.
    unfrozen: list[str] = []
    frozen_units = coord["frozen_units"]
    for uk in list(frozen_units.keys()):
        finfo = frozen_units.get(uk)
        if not isinstance(finfo, dict):
            continue
        inv_list = [str(x) for x in (finfo.get("invalidated_artifacts") or []) if str(x) != key]
        if key in (finfo.get("invalidated_artifacts") or []):
            if not inv_list:
                del frozen_units[uk]
                unfrozen.append(uk)
            else:
                finfo["invalidated_artifacts"] = inv_list

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "ARTIFACT_PUBLISHED",
        "key": key,
        "artifact": entry,
        "unfrozen_units": sorted(unfrozen),
    }


def invalidate_artifact(
    repo_root: Path,
    *,
    goal_id: str,
    producer_task: str,
    artifact_id: str,
    reason: str = "",
    tasks: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Mark a producer artifact INVALIDATED and atomically freeze all downstream `artifact_deps` tasks."""
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for invalidate-artifact.",
        }
    gid = str(goal_id or "").strip()
    ptask = str(producer_task or "").strip()
    aid = str(artifact_id or "").strip()
    if not gid or not ptask or not aid:
        return {
            "ok": False,
            "code": "INVALID_ARTIFACT_PARAMS",
            "error": "goal_id, producer_task, and artifact_id must be non-empty.",
        }

    now_iso = _format_iso_utc(now or datetime.now(UTC))
    coord = _ensure_coord_defaults(load_coordination(root))
    key = artifact_registry_key(gid, ptask, aid)

    existing = coord["artifacts"].get(key)
    art_entry = dict(existing) if isinstance(existing, dict) else {
        "goal_id": gid,
        "producer_task": ptask,
        "artifact_id": aid,
        "artifact_digest": "",
    }
    art_entry["status"] = "INVALIDATED"
    art_entry["invalidated_at"] = now_iso
    art_entry["invalidation_reason"] = str(reason or "upstream artifact invalidated").strip()
    coord["artifacts"][key] = art_entry

    goal_tasks = tasks if tasks is not None else _load_goal_tasks_lightweight(root, goal_id=gid)

    # Direct downstream consumers of (producer_task, artifact_id) + transitive dependents
    direct_downstream: set[str] = set()
    dependents_map: dict[str, set[str]] = {}
    for t in goal_tasks:
        if not isinstance(t, dict):
            continue
        tid = str(t.get("id") or "").strip()
        if not tid:
            continue
        for dep in t.get("depends_on") or []:
            d = str(dep).strip()
            if d:
                dependents_map.setdefault(d, set()).add(tid)
        for adep in normalize_artifact_deps(t.get("artifact_deps")):
            dependents_map.setdefault(adep["producer_task"], set()).add(tid)
            if adep["producer_task"] == ptask and adep["artifact_id"] == aid:
                direct_downstream.add(tid)

    affected: set[str] = set(direct_downstream)
    queue: deque[str] = deque(sorted(direct_downstream))
    while queue:
        cur = queue.popleft()
        for nxt in sorted(dependents_map.get(cur, set())):
            if nxt not in affected:
                affected.add(nxt)
                queue.append(nxt)

    frozen_unit_keys: list[str] = []
    frozen_lease_keys: list[str] = []
    resources = coord["resources"]

    for dtid in sorted(affected):
        unit_key = f"{gid}/{dtid}"
        prev_f = coord["frozen_units"].get(unit_key)
        inv_arts = list(prev_f.get("invalidated_artifacts") or []) if isinstance(prev_f, dict) else []
        if key not in inv_arts:
            inv_arts.append(key)
        coord["frozen_units"][unit_key] = {
            "goal_id": gid,
            "task_id": dtid,
            "reason": "UPSTREAM_ARTIFACT_INVALIDATED",
            "invalidated_artifacts": inv_arts,
            "frozen_at": now_iso,
            "detail": art_entry["invalidation_reason"],
        }
        frozen_unit_keys.append(unit_key)

        lease = coord["leases"].get(unit_key)
        if isinstance(lease, dict):
            lease["state"] = "FROZEN"
            lease["frozen_reason"] = "UPSTREAM_ARTIFACT_INVALIDATED"
            lease["frozen_by"] = key
            lease["frozen_at"] = now_iso
            for res in lease.get("resources") or []:
                r_key = str(res).strip()
                if r_key and r_key in resources:
                    del resources[r_key]
            frozen_lease_keys.append(unit_key)

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "ARTIFACT_INVALIDATED",
        "key": key,
        "status": "INVALIDATED",
        "reason": art_entry["invalidation_reason"],
        "frozen_units": sorted(frozen_unit_keys),
        "frozen_leases": sorted(frozen_lease_keys),
    }


def _git_run(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _git_ensure_identity(wt_dir: Path, owner: str = "forge") -> None:
    existing = _git_output(wt_dir, "config", "--get-regexp", r"^user\.(name|email)$")
    has_name = False
    has_email = False
    for line in existing.splitlines():
        if line.startswith("user.name ") and line.split(" ", 1)[1].strip():
            has_name = True
        elif line.startswith("user.email ") and line.split(" ", 1)[1].strip():
            has_email = True
    if not has_name:
        _git_run(wt_dir, "config", "user.name", owner or "forge")
    if not has_email:
        _git_run(wt_dir, "config", "user.email", f"{owner or 'forge'}@forge.local")


def _sync_local_after_remote_cas(
    repo_root: Path,
    remote: str,
    branch: str,
    *,
    target_sha: str = "",
) -> bool:
    """Fast-forward local repo_root to <remote>/<branch> if clean and checked out on <branch>."""
    cur_branch = _git_output(repo_root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if cur_branch != branch:
        return False
    status = _git_output(repo_root, "status", "--porcelain").strip()
    if status:
        return False
    if target_sha:
        if _git_run(repo_root, "merge", "--ff-only", target_sha).returncode == 0:
            return True
    if _git_run(repo_root, "fetch", "--no-tags", remote, f"refs/heads/{branch}").returncode != 0:
        return False
    return _git_run(repo_root, "merge", "--ff-only", "FETCH_HEAD").returncode == 0


def claim_work_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    ttl_minutes: int = 30,
    resources: list[str] | tuple[str, ...] | None = None,
    expected_fencing_token: int | None = None,
    tasks: list[dict[str, Any]] | None = None,
    base_sha: str = "",
    remote: str = "",
    branch: str = "",
    max_cas_retries: int = 5,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Claim a per-work-unit lease in `.agents/coordination.json` enforcing bounded concurrency,
    single-winner isolation, mutex resources, DAG acyclicity, and `artifact_deps` verification.

    When `remote` and `branch` are provided, Forge itself fetches `<remote>/<branch>`,
    updates `.agents/coordination.json` on the fetched tip in an isolated worktree,
    commits, and performs atomic non-force CAS `git push <remote> HEAD:refs/heads/<branch>`
    (retrying cleanly on benign sibling contention and hard-rejecting same-unit races
    with `UNIT_ALREADY_LEASED`).
    """
    root = Path(repo_root)
    norm_remote = str(remote or "").strip()
    norm_branch = str(branch or "").strip()
    if norm_remote and norm_branch:
        attempts = max(1, int(max_cas_retries or 1))
        last_push_err = ""
        for attempt in range(1, attempts + 1):
            fetch_proc = _git_run(root, "fetch", "--no-tags", norm_remote, f"refs/heads/{norm_branch}")
            if fetch_proc.returncode != 0:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "error": (fetch_proc.stderr or fetch_proc.stdout).strip() or f"git fetch {norm_remote} {norm_branch} failed",
                }
            remote_tip = _git_output(root, "rev-parse", "FETCH_HEAD").strip()
            if not remote_tip:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "error": f"Could not resolve FETCH_HEAD for {norm_remote}/{norm_branch}.",
                }
            tmp_dir = Path(tempfile.mkdtemp(prefix="forge-claim-cas-"))
            wt_dir = tmp_dir / "wt"
            try:
                wt_add = _git_run(root, "worktree", "add", "--detach", str(wt_dir), remote_tip)
                if wt_add.returncode != 0:
                    return {
                        "ok": False,
                        "code": "WORKTREE_CREATE_FAILED",
                        "error": (wt_add.stderr or wt_add.stdout).strip(),
                    }
                res = claim_work_unit(
                    wt_dir,
                    goal_id=goal_id,
                    task_id=task_id,
                    owner=owner,
                    ttl_minutes=ttl_minutes,
                    resources=resources,
                    expected_fencing_token=expected_fencing_token,
                    tasks=tasks,
                    base_sha=base_sha or remote_tip,
                    now=now,
                )
                if not res.get("ok"):
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["cas_attempts"] = attempt
                    return res

                _git_ensure_identity(wt_dir, owner=str(owner or "forge"))
                _git_run(wt_dir, "add", COORDINATION_REL)
                commit_msg = f"forge(claim): {res['unit_key']} by {res['owner']} [epoch={res['lease_epoch']}]"
                c_proc = _git_run(wt_dir, "commit", "-m", commit_msg)
                if c_proc.returncode != 0:
                    return {
                        "ok": False,
                        "code": "CLAIM_COMMIT_FAILED",
                        "error": (c_proc.stderr or c_proc.stdout).strip(),
                    }
                claim_sha = _git_output(wt_dir, "rev-parse", "HEAD").strip()
                push_proc = _git_run(wt_dir, "push", norm_remote, f"HEAD:refs/heads/{norm_branch}")
                if push_proc.returncode == 0:
                    _sync_local_after_remote_cas(root, norm_remote, norm_branch, target_sha=claim_sha)
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["commit_sha"] = claim_sha
                    res["base_sha"] = remote_tip
                    res["cas_attempts"] = attempt
                    return res
                last_push_err = (push_proc.stderr or push_proc.stdout).strip()
            finally:
                _git_run(root, "worktree", "remove", "--force", str(wt_dir))
                shutil.rmtree(tmp_dir, ignore_errors=True)
        return {
            "ok": False,
            "code": "CAS_PUSH_FAILED",
            "remote": norm_remote,
            "branch": norm_branch,
            "cas_attempts": attempts,
            "error": f"Non-force CAS push failed after {attempts} attempts: {last_push_err}",
        }
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for claim-unit.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    if not gid or not tid or not own:
        return {
            "ok": False,
            "code": "INVALID_CLAIM_PARAMS",
            "error": "goal_id, task_id, and owner must be non-empty.",
        }
    if ttl_minutes < 1:
        return {
            "ok": False,
            "code": "INVALID_TTL",
            "error": "ttl_minutes must be >= 1.",
        }

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = _ensure_coord_defaults(load_coordination(root))
    _prune_expired_resources(coord, now_utc)

    cur_token = int(coord.get("fencing_token", 0) or 0)
    if expected_fencing_token is not None and cur_token != int(expected_fencing_token):
        return {
            "ok": False,
            "code": "FENCING_TOKEN_MISMATCH",
            "expected_fencing_token": int(expected_fencing_token),
            "actual_fencing_token": cur_token,
            "error": f"Expected fencing_token {expected_fencing_token}, actual {cur_token}.",
        }

    unit_key = f"{gid}/{tid}"
    if unit_key in (coord.get("frozen_units") or {}):
        return {
            "ok": False,
            "code": "UPSTREAM_ARTIFACT_INVALIDATED",
            "unit_key": unit_key,
            "frozen": coord["frozen_units"][unit_key],
            "error": f"Work unit {unit_key} is frozen due to invalidated upstream artifact.",
        }

    goal_tasks = tasks if tasks is not None else _load_goal_tasks_lightweight(root, goal_id=gid)
    if goal_tasks:
        dag_check = detect_dag_cycles(goal_tasks)
        if not dag_check["ok"]:
            return {
                "ok": False,
                "code": "DAG_CYCLE_DETECTED",
                "cycle": dag_check["cycle"],
                "error": f"Dependency cycle detected across depends_on/artifact_deps: {dag_check['cycle']}",
            }
        task_map = {str(t.get("id") or "").strip(): t for t in goal_tasks if isinstance(t, dict) and str(t.get("id") or "").strip()}
        if tid in task_map:
            t_obj = task_map[tid]
            done_ids = {
                k for k, v in task_map.items()
                if str(v.get("status") or "").strip().upper() in {"DONE", "DEFERRED"}
            }
            unmet_deps = [
                str(d).strip() for d in (t_obj.get("depends_on") or [])
                if str(d).strip() and str(d).strip() not in done_ids
            ]
            if unmet_deps:
                return {
                    "ok": False,
                    "code": "DEPENDENCY_NOT_MET",
                    "unit_key": unit_key,
                    "unmet_dependencies": unmet_deps,
                    "error": f"Work unit {unit_key} has unfinished depends_on: {unmet_deps}",
                }
            art_ok, art_code, art_details = check_artifact_deps_ready(coord, gid, t_obj)
            if not art_ok:
                return {
                    "ok": False,
                    "code": art_code,
                    "unit_key": unit_key,
                    "artifacts": art_details,
                    "error": f"Work unit {unit_key} blocked by artifact_deps ({art_code}): {art_details}",
                }

    leases = coord["leases"]
    existing = leases.get(unit_key)
    if isinstance(existing, dict):
        if _lease_state(existing) == "FROZEN":
            return {
                "ok": False,
                "code": "UPSTREAM_ARTIFACT_INVALIDATED",
                "unit_key": unit_key,
                "error": f"Work unit {unit_key} lease is FROZEN.",
            }
        if _is_lease_active(existing, now_utc):
            return {
                "ok": False,
                "code": "UNIT_ALREADY_LEASED",
                "unit_key": unit_key,
                "current_owner": existing.get("owner", ""),
                "lease_epoch": existing.get("lease_epoch", 0),
                "error": f"Work unit {unit_key} is already leased by {existing.get('owner', '')}.",
            }

    active_leases = [
        (uk, lobj) for uk, lobj in leases.items()
        if isinstance(lobj, dict) and _is_lease_active(lobj, now_utc)
    ]
    max_conc = int(coord.get("max_concurrency", 1) or 1)
    if len(active_leases) >= max_conc:
        return {
            "ok": False,
            "code": "CONCURRENCY_LIMIT_REACHED",
            "max_concurrency": max_conc,
            "active_leases": len(active_leases),
            "error": f"Active leases ({len(active_leases)}) reached max_concurrency ({max_conc}).",
        }

    norm_resources = sorted({str(r).strip() for r in (resources or []) if str(r).strip()})
    if norm_resources:
        # Check against both active leases and coordination.json resources map
        held_by_unit: dict[str, str] = {}
        for uk, lobj in active_leases:
            if uk == unit_key:
                continue
            for r in lobj.get("resources") or []:
                rs = str(r).strip()
                if rs:
                    held_by_unit[rs] = uk
        for r in norm_resources:
            if r in held_by_unit:
                return {
                    "ok": False,
                    "code": "RESOURCE_LOCKED",
                    "resource": r,
                    "held_by": held_by_unit[r],
                    "error": f"Resource {r!r} is locked by active lease {held_by_unit[r]}.",
                }
            if r in coord["resources"]:
                return {
                    "ok": False,
                    "code": "RESOURCE_LOCKED",
                    "resource": r,
                    "held_by": coord["resources"][r],
                    "error": f"Resource {r!r} is locked by {coord['resources'][r]}.",
                }

    new_token = cur_token + 1
    coord["fencing_token"] = new_token
    if gid not in coord["active_goals"]:
        coord["active_goals"][gid] = {
            "status": "ACTIVE",
            "umbrella_ref": None,
            "goal_dir": f"{GOALS_DIR_REL}/{gid}",
        }

    now_iso = _format_iso_utc(now_utc)
    expire_iso = _format_iso_utc(now_utc + timedelta(minutes=int(ttl_minutes)))
    plan_rev = int(coord.get("plan_revision", 1) or 1)
    head_sha = str(base_sha or "").strip() or _git_output(root, "rev-parse", "HEAD").strip()

    lease_rec: dict[str, Any] = {
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": new_token,
        "state": "ACTIVE",
        "base_sha": head_sha,
        "plan_revision": plan_rev,
        "resources": norm_resources,
        "acquired_at": now_iso,
        "heartbeat_at": now_iso,
        "expires_at": expire_iso,
    }
    leases[unit_key] = lease_rec
    for r in norm_resources:
        coord["resources"][r] = own

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "CLAIMED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": new_token,
        "fencing_token": new_token,
        "plan_revision": plan_rev,
        "resources": norm_resources,
        "expires_at": expire_iso,
        "lease": lease_rec,
    }


def release_work_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int | None = None,
    reason: str = "",
    remote: str = "",
    branch: str = "",
    max_cas_retries: int = 5,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Release a claimed per-work-unit lease in `.agents/coordination.json`.

    Idempotent if the lease is already absent or released. When `remote` and `branch`
    are provided, fetches `<remote>/<branch>`, releases the lease in an isolated
    worktree, commits, and performs non-force CAS `git push` with bounded retries.
    """
    root = Path(repo_root)
    norm_remote = str(remote or "").strip()
    norm_branch = str(branch or "").strip()
    if norm_remote and norm_branch:
        attempts = max(1, int(max_cas_retries or 1))
        last_push_err = ""
        for attempt in range(1, attempts + 1):
            fetch_proc = _git_run(root, "fetch", "--no-tags", norm_remote, f"refs/heads/{norm_branch}")
            if fetch_proc.returncode != 0:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "error": (fetch_proc.stderr or fetch_proc.stdout).strip()
                    or f"git fetch {norm_remote} {norm_branch} failed",
                }
            remote_tip = _git_output(root, "rev-parse", "FETCH_HEAD").strip()
            if not remote_tip:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "error": f"Could not resolve FETCH_HEAD for {norm_remote}/{norm_branch}.",
                }
            tmp_dir = Path(tempfile.mkdtemp(prefix="forge-release-cas-"))
            wt_dir = tmp_dir / "wt"
            try:
                wt_add = _git_run(root, "worktree", "add", "--detach", str(wt_dir), remote_tip)
                if wt_add.returncode != 0:
                    return {
                        "ok": False,
                        "code": "WORKTREE_CREATE_FAILED",
                        "error": (wt_add.stderr or wt_add.stdout).strip(),
                    }
                res = release_work_unit(
                    wt_dir,
                    goal_id=goal_id,
                    task_id=task_id,
                    owner=owner,
                    lease_epoch=lease_epoch,
                    reason=reason,
                    now=now,
                )
                if not res.get("ok"):
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["cas_attempts"] = attempt
                    return res
                if res.get("code") == "ALREADY_RELEASED":
                    _sync_local_after_remote_cas(root, norm_remote, norm_branch, target_sha=remote_tip)
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["commit_sha"] = remote_tip
                    res["cas_attempts"] = attempt
                    return res

                _git_ensure_identity(wt_dir, owner=str(owner or "forge"))
                _git_run(wt_dir, "add", COORDINATION_REL)
                rsn_suffix = f" ({res['reason']})" if res.get("reason") else ""
                commit_msg = (
                    f"forge(release): {res['unit_key']} by {res['owner']} "
                    f"[epoch={res['lease_epoch']}]{rsn_suffix}"
                )
                c_proc = _git_run(wt_dir, "commit", "-m", commit_msg)
                if c_proc.returncode != 0:
                    return {
                        "ok": False,
                        "code": "RELEASE_COMMIT_FAILED",
                        "error": (c_proc.stderr or c_proc.stdout).strip(),
                    }
                release_sha = _git_output(wt_dir, "rev-parse", "HEAD").strip()
                push_proc = _git_run(wt_dir, "push", norm_remote, f"HEAD:refs/heads/{norm_branch}")
                if push_proc.returncode == 0:
                    _sync_local_after_remote_cas(root, norm_remote, norm_branch, target_sha=release_sha)
                    res["remote"] = norm_remote
                    res["branch"] = norm_branch
                    res["commit_sha"] = release_sha
                    res["base_sha"] = remote_tip
                    res["cas_attempts"] = attempt
                    return res
                last_push_err = (push_proc.stderr or push_proc.stdout).strip()
            finally:
                _git_run(root, "worktree", "remove", "--force", str(wt_dir))
                shutil.rmtree(tmp_dir, ignore_errors=True)
        return {
            "ok": False,
            "code": "CAS_PUSH_FAILED",
            "remote": norm_remote,
            "branch": norm_branch,
            "cas_attempts": attempts,
            "error": f"Non-force CAS push failed after {attempts} attempts: {last_push_err}",
        }

    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for release-unit.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    rsn = str(reason or "").strip()
    if not gid or not tid or not own:
        return {
            "ok": False,
            "code": "INVALID_RELEASE_PARAMS",
            "error": "goal_id, task_id, and owner must be non-empty.",
        }

    coord = _ensure_coord_defaults(load_coordination(root))
    unit_key = f"{gid}/{tid}"
    leases = coord["leases"]
    existing = leases.get(unit_key)
    if not isinstance(existing, dict) or _lease_state(existing) in {"RELEASED", "INTEGRATED"}:
        return {
            "ok": True,
            "code": "ALREADY_RELEASED",
            "unit_key": unit_key,
            "goal_id": gid,
            "task_id": tid,
            "owner": own,
            "lease_epoch": int(lease_epoch or 0),
            "released": False,
            "reason": rsn,
        }

    cur_owner = str(existing.get("owner") or "").strip()
    cur_epoch = int(existing.get("lease_epoch", 0) or 0)
    if cur_owner != own:
        return {
            "ok": False,
            "code": "LEASE_OWNER_MISMATCH",
            "unit_key": unit_key,
            "current_owner": cur_owner,
            "requested_owner": own,
            "error": f"Work unit {unit_key} is leased by {cur_owner!r}, not {own!r}.",
        }
    if lease_epoch is not None and cur_epoch != int(lease_epoch):
        return {
            "ok": False,
            "code": "LEASE_EPOCH_MISMATCH",
            "unit_key": unit_key,
            "current_epoch": cur_epoch,
            "requested_epoch": int(lease_epoch),
            "error": f"Work unit {unit_key} lease_epoch is {cur_epoch}, not {int(lease_epoch)}.",
        }

    for r in existing.get("resources") or []:
        r_key = str(r).strip()
        if r_key and coord["resources"].get(r_key) == cur_owner:
            del coord["resources"][r_key]
    del leases[unit_key]
    _remove_queue_entry(coord["integration_queue"], unit_key)
    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "RELEASED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": cur_epoch,
        "released": True,
        "reason": rsn,
    }


def renew_work_unit_lease(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int,
    ttl_minutes: int = 30,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Renew an active per-work-unit lease after validating owner and `lease_epoch`."""
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for renew-lease.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    unit_key = f"{gid}/{tid}"
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = _ensure_coord_defaults(load_coordination(root))

    lease = coord["leases"].get(unit_key)
    if not isinstance(lease, dict):
        return {
            "ok": False,
            "code": "LEASE_NOT_FOUND",
            "unit_key": unit_key,
            "error": f"No lease found for {unit_key}.",
        }
    if _lease_state(lease) == "FROZEN" or unit_key in coord["frozen_units"]:
        return {
            "ok": False,
            "code": "UPSTREAM_ARTIFACT_INVALIDATED",
            "unit_key": unit_key,
            "error": f"Lease {unit_key} is FROZEN due to invalidated upstream artifact.",
        }
    if int(lease.get("lease_epoch", 0) or 0) != int(lease_epoch):
        return {
            "ok": False,
            "code": "STALE_LEASE_EPOCH",
            "unit_key": unit_key,
            "expected_lease_epoch": int(lease.get("lease_epoch", 0) or 0),
            "provided_lease_epoch": int(lease_epoch),
            "error": f"Stale lease_epoch {lease_epoch} (active is {lease.get('lease_epoch')}).",
        }
    if str(lease.get("owner") or "").strip() != own:
        return {
            "ok": False,
            "code": "LEASE_OWNER_MISMATCH",
            "unit_key": unit_key,
            "expected_owner": str(lease.get("owner") or "").strip(),
            "provided_owner": own,
            "error": f"Lease owner mismatch for {unit_key}.",
        }
    if _lease_state(lease) != "ACTIVE":
        return {
            "ok": False,
            "code": "LEASE_NOT_ACTIVE",
            "unit_key": unit_key,
            "state": _lease_state(lease),
            "error": f"Lease {unit_key} is not ACTIVE (state={_lease_state(lease)}).",
        }
    if _is_lease_expired(lease, now_utc):
        return {
            "ok": False,
            "code": "LEASE_EXPIRED",
            "unit_key": unit_key,
            "error": f"Lease {unit_key} already expired at {_lease_expires_at(lease)}.",
        }

    now_iso = _format_iso_utc(now_utc)
    new_expire = _format_iso_utc(now_utc + timedelta(minutes=int(ttl_minutes)))
    lease["heartbeat_at"] = now_iso
    lease["expires_at"] = new_expire
    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "RENEWED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": int(lease_epoch),
        "expires_at": new_expire,
        "lease": lease,
    }


def seal_work_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int,
    artifact_id: str = "",
    artifact_digest: str = "",
    verification_digest: str = "",
    plan_revision: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Seal an active per-work-unit lease, validating `lease_epoch`, `plan_revision`, and upstream freeze state."""
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for seal-unit.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    unit_key = f"{gid}/{tid}"
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = _ensure_coord_defaults(load_coordination(root))

    lease = coord["leases"].get(unit_key)
    if unit_key in coord["frozen_units"] or (isinstance(lease, dict) and _lease_state(lease) == "FROZEN"):
        return {
            "ok": False,
            "code": "UPSTREAM_ARTIFACT_INVALIDATED",
            "unit_key": unit_key,
            "error": f"Cannot seal frozen work unit {unit_key} (upstream artifact invalidated).",
        }
    if not isinstance(lease, dict):
        return {
            "ok": False,
            "code": "LEASE_NOT_FOUND",
            "unit_key": unit_key,
            "error": f"No lease found for {unit_key}.",
        }
    if int(lease.get("lease_epoch", 0) or 0) != int(lease_epoch):
        return {
            "ok": False,
            "code": "STALE_LEASE_EPOCH",
            "unit_key": unit_key,
            "expected_lease_epoch": int(lease.get("lease_epoch", 0) or 0),
            "provided_lease_epoch": int(lease_epoch),
            "error": f"Stale lease_epoch {lease_epoch} (active is {lease.get('lease_epoch')}).",
        }
    if str(lease.get("owner") or "").strip() != own:
        return {
            "ok": False,
            "code": "LEASE_OWNER_MISMATCH",
            "unit_key": unit_key,
            "expected_owner": str(lease.get("owner") or "").strip(),
            "provided_owner": own,
            "error": f"Lease owner mismatch for {unit_key}.",
        }

    current_rev = int(coord.get("plan_revision", 1) or 1)
    lease_rev = int(lease.get("plan_revision", 1) or 1)
    provided_rev = int(plan_revision) if plan_revision is not None else lease_rev
    if _lease_state(lease) == "NEEDS_REVERIFY" or lease_rev < current_rev or provided_rev < current_rev:
        return {
            "ok": False,
            "code": "STALE_PLAN_REVISION",
            "unit_key": unit_key,
            "current_plan_revision": current_rev,
            "lease_plan_revision": lease_rev,
            "provided_plan_revision": provided_rev,
            "error": (
                f"Stale plan_revision for {unit_key}: current={current_rev}, "
                f"lease={lease_rev}, provided={provided_rev}; re-verification required."
            ),
        }

    if _lease_state(lease) != "ACTIVE":
        return {
            "ok": False,
            "code": "LEASE_NOT_ACTIVE",
            "unit_key": unit_key,
            "state": _lease_state(lease),
            "error": f"Lease {unit_key} is not ACTIVE (state={_lease_state(lease)}).",
        }
    if _is_lease_expired(lease, now_utc):
        return {
            "ok": False,
            "code": "LEASE_EXPIRED",
            "unit_key": unit_key,
            "error": f"Lease {unit_key} expired at {_lease_expires_at(lease)}.",
        }

    now_iso = _format_iso_utc(now_utc)
    released_resources = list(lease.get("resources") or [])
    for res in released_resources:
        r_key = str(res).strip()
        if r_key and r_key in coord["resources"]:
            del coord["resources"][r_key]

    lease["state"] = "SEALED"
    lease["sealed_at"] = now_iso
    lease["heartbeat_at"] = now_iso
    lease["verification_input_digest"] = str(verification_digest or "").strip()
    lease["plan_revision"] = current_rev
    lease["resources"] = []
    lease["released_resources"] = released_resources

    art_id = str(artifact_id or "").strip()
    art_dig = str(artifact_digest or "").strip()
    published_key = ""
    if art_id and art_dig:
        published_key = artifact_registry_key(gid, tid, art_id)
        art_meta = {
            "goal_id": gid,
            "producer_task": tid,
            "artifact_id": art_id,
            "artifact_digest": art_dig,
            "status": "VERIFIED",
            "verified_by": own,
            "plan_revision": current_rev,
            "published_at": now_iso,
        }
        lease["artifact"] = art_meta
        coord["artifacts"][published_key] = art_meta

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "SEALED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": int(lease_epoch),
        "plan_revision": current_rev,
        "verification_input_digest": lease["verification_input_digest"],
        "released_resources": released_resources,
        "published_artifact_key": published_key,
        "lease": lease,
    }


def bump_plan_revision(
    repo_root: Path,
    *,
    goal_id: str,
    reason: str,
    expected_revision: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically increment `plan_revision` in `.agents/coordination.json` and flag older SEALED leases as NEEDS_REVERIFY."""
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for plan-revision.",
        }
    gid = str(goal_id or "").strip()
    rsn = str(reason or "").strip()
    if not gid or not rsn:
        return {
            "ok": False,
            "code": "INVALID_PLAN_REVISION_PARAMS",
            "error": "goal_id and reason must be non-empty.",
        }

    now_iso = _format_iso_utc(now or datetime.now(UTC))
    coord = _ensure_coord_defaults(load_coordination(root))
    cur_rev = int(coord.get("plan_revision", 1) or 1)
    if expected_revision is not None and cur_rev != int(expected_revision):
        return {
            "ok": False,
            "code": "PLAN_REVISION_MISMATCH",
            "expected_revision": int(expected_revision),
            "actual_revision": cur_rev,
            "error": f"Expected plan_revision {expected_revision}, actual {cur_rev}.",
        }

    new_rev = cur_rev + 1
    coord["plan_revision"] = new_rev
    coord["plan_revisions"].append({
        "revision": new_rev,
        "previous_revision": cur_rev,
        "goal_id": gid,
        "reason": rsn,
        "recorded_at": now_iso,
    })

    flagged_leases: list[str] = []
    for uk, lease in coord["leases"].items():
        if not isinstance(lease, dict):
            continue
        same_goal = str(lease.get("goal_id") or "") == gid or uk.startswith(f"{gid}/")
        if not same_goal:
            continue
        l_rev = int(lease.get("plan_revision", 1) or 1)
        if l_rev < new_rev and _lease_state(lease) == "SEALED":
            lease["state"] = "NEEDS_REVERIFY"
            lease["reverify_reason"] = "STALE_PLAN_REVISION"
            lease["invalidated_by_revision"] = new_rev
            flagged_leases.append(uk)

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "PLAN_REVISION_BUMPED",
        "goal_id": gid,
        "previous_revision": cur_rev,
        "plan_revision": new_rev,
        "reason": rsn,
        "flagged_leases": sorted(flagged_leases),
    }


# ---------------------------------------------------------------------------
# v0.5.1 T506: Optimistic Prepare + verification_input_digest Equivalence CAS,
# Bounded Fair Ordering, committed_tx_ids Crash Recovery & Conflict
# Classification / Automatic Serial Degradation (U5-C4).
# ---------------------------------------------------------------------------

_COORDINATION_CHURN_RE = re.compile(
    r"^(?:\.agents/coordination\.json|\.agents/lock\.json|"
    r"\.agents/current/(?:PROGRESS\.jsonl|HANDOFF\.md)|"
    r"\.agents/goals/[^/]+/(?:PROGRESS\.jsonl|HANDOFF\.md))$"
)

DEFAULT_PRIORITY_AFTER_RETRIES = 2
DEFAULT_DEGRADATION_THRESHOLD = 2


def _is_coordination_churn_path(path: str) -> bool:
    norm = _normalize_rel_path(path)
    return bool(norm and _COORDINATION_CHURN_RE.match(norm))


def _normalize_str_list(items: list[str] | tuple[str, ...] | set[str] | None, *, as_paths: bool = False) -> list[str]:
    if not items:
        return []
    out: set[str] = set()
    for raw in items:
        val = _normalize_rel_path(str(raw)) if as_paths else str(raw or "").strip()
        if val:
            out.add(val)
    return sorted(out)


def classify_integration_conflict(
    *,
    unit_changed_files: list[str] | tuple[str, ...] | None = None,
    sibling_changed_files: list[str] | tuple[str, ...] | None = None,
    unit_shared_contracts: list[str] | tuple[str, ...] | None = None,
    sibling_shared_contracts: list[str] | tuple[str, ...] | None = None,
    contract_changed_files: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Classify an integration candidate's overlap against sibling changes (§5.3, U5-C4).

    Categories:
    - `FILE_OVERLAP_CONFLICT`: direct overlap on non-coordination modified files.
    - `SHARED_CONTRACT_SEMANTIC_CONFLICT`: disjoint files that touch overlapping
      `shared_contracts` identifiers.
    - `COORDINATION_CHURN_NON_CONFLICT`: only `.agents/coordination.json` / unrelated
      sibling coordination state changed -> benign, eligible for verification reuse.
    - `DISJOINT_PRODUCT_CHANGE`: disjoint non-coordination files with no shared-contract
      overlap (no direct conflict, though digest drift still requires re-verification).
    """
    unit_files = _normalize_str_list(
        list(unit_changed_files or []) + list(contract_changed_files or []),
        as_paths=True,
    )
    sib_files = _normalize_str_list(sibling_changed_files, as_paths=True)
    unit_contracts = _normalize_str_list(unit_shared_contracts, as_paths=False)
    sib_contracts = _normalize_str_list(sibling_shared_contracts, as_paths=False)

    unit_prod = sorted(p for p in unit_files if not _is_coordination_churn_path(p))
    sib_prod = sorted(p for p in sib_files if not _is_coordination_churn_path(p))

    overlapping_files = sorted(set(unit_prod) & set(sib_prod))
    overlapping_contracts = sorted(set(unit_contracts) & set(sib_contracts))

    if overlapping_files:
        cause_key = f"FILE_OVERLAP_CONFLICT:{','.join(overlapping_files)}"
        return {
            "ok": False,
            "category": "FILE_OVERLAP_CONFLICT",
            "code": "FILE_OVERLAP_CONFLICT",
            "is_conflict": True,
            "disjoint_files": False,
            "eligible_for_reuse": False,
            "overlapping_files": overlapping_files,
            "overlapping_contracts": overlapping_contracts,
            "unit_product_files": unit_prod,
            "sibling_product_files": sib_prod,
            "cause_key": cause_key,
            "error": f"Direct file overlap conflict on: {overlapping_files}",
        }

    if overlapping_contracts:
        cause_key = f"SHARED_CONTRACT_SEMANTIC_CONFLICT:{','.join(overlapping_contracts)}"
        return {
            "ok": False,
            "category": "SHARED_CONTRACT_SEMANTIC_CONFLICT",
            "code": "SHARED_CONTRACT_SEMANTIC_CONFLICT",
            "is_conflict": True,
            "disjoint_files": True,
            "eligible_for_reuse": False,
            "overlapping_files": [],
            "overlapping_contracts": overlapping_contracts,
            "unit_product_files": unit_prod,
            "sibling_product_files": sib_prod,
            "cause_key": cause_key,
            "error": (
                "Disjoint files touch overlapping shared contracts "
                f"({overlapping_contracts}); semantic conflict rejected."
            ),
        }

    if not sib_prod and not _normalize_str_list(contract_changed_files, as_paths=True):
        return {
            "ok": True,
            "category": "COORDINATION_CHURN_NON_CONFLICT",
            "code": "COORDINATION_CHURN_NON_CONFLICT",
            "is_conflict": False,
            "disjoint_files": True,
            "eligible_for_reuse": True,
            "overlapping_files": [],
            "overlapping_contracts": [],
            "unit_product_files": unit_prod,
            "sibling_product_files": sib_prod,
            "cause_key": "",
        }

    return {
        "ok": True,
        "category": "DISJOINT_PRODUCT_CHANGE",
        "code": "DISJOINT_PRODUCT_CHANGE",
        "is_conflict": False,
        "disjoint_files": True,
        "eligible_for_reuse": False,
        "overlapping_files": [],
        "overlapping_contracts": [],
        "unit_product_files": unit_prod,
        "sibling_product_files": sib_prod,
        "cause_key": "",
    }


def _record_conflict_and_maybe_degrade(
    coord: dict[str, Any],
    *,
    unit_key: str,
    goal_id: str,
    task_id: str,
    owner: str,
    classification: dict[str, Any],
    degradation_threshold: int = DEFAULT_DEGRADATION_THRESHOLD,
    now_iso: str = "",
) -> dict[str, Any]:
    """Append a conflict to `coord['conflict_history']` and auto-degrade to serial on repeated identical causes."""
    cause_key = str(classification.get("cause_key") or "").strip()
    is_conflict = bool(classification.get("is_conflict"))
    cur_max = int(coord.get("max_concurrency", 1) or 1)
    if not is_conflict or not cause_key:
        return {
            "degraded_to_serial": bool(coord.get("degraded_to_serial", False)),
            "degradation_reason": str(coord.get("degradation_reason") or ""),
            "max_concurrency": cur_max,
            "consecutive_identical_conflicts": 0,
            "cause_key": cause_key,
        }

    ts = now_iso or _format_iso_utc(datetime.now(UTC))
    history = coord.setdefault("conflict_history", [])
    if not isinstance(history, list):
        history = []
        coord["conflict_history"] = history

    history.append({
        "unit_key": unit_key,
        "goal_id": goal_id,
        "task_id": task_id,
        "owner": owner,
        "category": str(classification.get("category") or ""),
        "cause_key": cause_key,
        "overlapping_files": list(classification.get("overlapping_files") or []),
        "overlapping_contracts": list(classification.get("overlapping_contracts") or []),
        "recorded_at": ts,
    })

    consecutive = 0
    for item in reversed(history):
        if isinstance(item, dict) and str(item.get("cause_key") or "").strip() == cause_key:
            consecutive += 1
        else:
            break

    threshold = max(1, int(degradation_threshold))
    degraded = bool(coord.get("degraded_to_serial", False))
    degradation_reason = str(coord.get("degradation_reason") or "")
    if consecutive >= threshold:
        coord["max_concurrency"] = 1
        coord["degraded_to_serial"] = True
        coord["degradation_reason"] = "REPEATED_IDENTICAL_CONFLICT"
        coord["degraded_at"] = ts
        degraded = True
        degradation_reason = "REPEATED_IDENTICAL_CONFLICT"

    return {
        "degraded_to_serial": degraded,
        "degradation_reason": degradation_reason,
        "max_concurrency": int(coord.get("max_concurrency", 1) or 1),
        "consecutive_identical_conflicts": consecutive,
        "cause_key": cause_key,
        "conflict_history_len": len(history),
    }


def record_integration_conflict(
    repo_root: Path,
    *,
    classification: dict[str, Any],
    goal_id: str = "",
    task_id: str = "",
    owner: str = "",
    degradation_threshold: int = DEFAULT_DEGRADATION_THRESHOLD,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Persist a classified integration conflict into `.agents/coordination.json` and apply serial degradation."""
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required to record integration conflicts.",
        }
    coord = _ensure_coord_defaults(load_coordination(root))
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    unit_key = f"{gid}/{tid}" if gid and tid else (tid or gid)
    now_iso = _format_iso_utc(now or datetime.now(UTC))
    deg = _record_conflict_and_maybe_degrade(
        coord,
        unit_key=unit_key,
        goal_id=gid,
        task_id=tid,
        owner=str(owner or "").strip(),
        classification=classification,
        degradation_threshold=degradation_threshold,
        now_iso=now_iso,
    )
    save_coordination(root, coord)
    return {"ok": True, **deg}


def _find_queue_index(queue: list[dict[str, Any]], unit_key: str) -> int:
    for idx, entry in enumerate(queue):
        if isinstance(entry, dict) and str(entry.get("unit_key") or "").strip() == unit_key:
            return idx
    return -1


def _upsert_queue_entry(
    queue: list[dict[str, Any]],
    *,
    unit_key: str,
    goal_id: str,
    task_id: str,
    owner: str,
    tx_id: str,
    priority_after_retries: int,
    now_iso: str,
) -> tuple[dict[str, Any], int]:
    threshold = max(1, int(priority_after_retries))
    idx = _find_queue_index(queue, unit_key)
    if idx >= 0:
        entry = queue[idx]
        retries = int(entry.get("retries", 0) or 0) + 1
        entry["retries"] = retries
        entry["owner"] = owner or str(entry.get("owner") or "")
        if tx_id:
            entry["tx_id"] = tx_id
        entry["last_attempt_at"] = now_iso
        entry["priority_promoted"] = bool(entry.get("priority_promoted", False)) or (retries >= threshold)
        return entry, idx

    entry = {
        "unit_key": unit_key,
        "goal_id": goal_id,
        "task_id": task_id,
        "owner": owner,
        "tx_id": tx_id,
        "retries": 1,
        "enqueued_at": now_iso,
        "last_attempt_at": now_iso,
        "priority_promoted": 1 >= threshold,
    }
    queue.append(entry)
    return entry, len(queue) - 1


def _remove_queue_entry(queue: list[dict[str, Any]], unit_key: str) -> bool:
    idx = _find_queue_index(queue, unit_key)
    if idx >= 0:
        queue.pop(idx)
        return True
    return False


def check_fair_cas_turn(
    coord: dict[str, Any],
    unit_key: str,
    *,
    priority_after_retries: int = DEFAULT_PRIORITY_AFTER_RETRIES,
) -> tuple[bool, dict[str, Any] | None]:
    """Return `(allowed, head_priority_waiter)` for bounded fair CAS ordering."""
    threshold = max(1, int(priority_after_retries))
    queue = coord.get("integration_queue") or []
    head_waiter: dict[str, Any] | None = None
    for entry in queue:
        if not isinstance(entry, dict):
            continue
        retries = int(entry.get("retries", 0) or 0)
        promoted = bool(entry.get("priority_promoted", False)) or (retries >= threshold)
        if promoted:
            head_waiter = entry
            break
    if head_waiter is not None and str(head_waiter.get("unit_key") or "").strip() != unit_key:
        return False, head_waiter
    return True, head_waiter


def enqueue_fair_cas_waiter(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    tx_id: str = "",
    priority_after_retries: int = DEFAULT_PRIORITY_AFTER_RETRIES,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record CAS contention for a work unit in the bounded fair `integration_queue`."""
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required for fair CAS queue.",
        }
    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    if not gid or not tid or not own:
        return {
            "ok": False,
            "code": "INVALID_QUEUE_PARAMS",
            "error": "goal_id, task_id, and owner must be non-empty.",
        }
    unit_key = f"{gid}/{tid}"
    now_iso = _format_iso_utc(now or datetime.now(UTC))
    coord = _ensure_coord_defaults(load_coordination(root))
    queue = coord["integration_queue"]
    entry, pos = _upsert_queue_entry(
        queue,
        unit_key=unit_key,
        goal_id=gid,
        task_id=tid,
        owner=own,
        tx_id=str(tx_id or "").strip(),
        priority_after_retries=priority_after_retries,
        now_iso=now_iso,
    )
    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "ENQUEUED",
        "unit_key": unit_key,
        "retries": entry["retries"],
        "priority_promoted": entry["priority_promoted"],
        "priority_after_retries": max(1, int(priority_after_retries)),
        "queue_position": pos,
        "queue_length": len(queue),
        "entry": entry,
    }


def _reconcile_committed_tx_lease(
    coord: dict[str, Any],
    *,
    tx_id: str,
    unit_key: str = "",
    now_iso: str = "",
) -> tuple[str, bool]:
    """Reconcile any lingering in-flight lease for an already-committed `tx_id` to `INTEGRATED`."""
    ts = now_iso or _format_iso_utc(datetime.now(UTC))
    meta = coord.get("committed_tx_meta") or {}
    target_uk = str(unit_key or "").strip()
    if not target_uk and isinstance(meta.get(tx_id), dict):
        target_uk = str(meta[tx_id].get("unit_key") or "").strip()

    leases = coord.get("leases") or {}
    if not target_uk:
        for uk, lobj in leases.items():
            if isinstance(lobj, dict) and str(lobj.get("tx_id") or "").strip() == tx_id:
                target_uk = uk
                break

    reconciled = False
    if target_uk and isinstance(leases.get(target_uk), dict):
        lease = leases[target_uk]
        if _lease_state(lease) != "INTEGRATED" or str(lease.get("tx_id") or "").strip() != tx_id:
            for res in lease.get("resources") or []:
                r_key = str(res).strip()
                if r_key and r_key in coord["resources"]:
                    del coord["resources"][r_key]
            lease["state"] = "INTEGRATED"
            lease["tx_id"] = tx_id
            lease["resources"] = []
            lease["reconciled_at"] = ts
            lease.setdefault("integrated_at", ts)
            reconciled = True
        if _remove_queue_entry(coord["integration_queue"], target_uk):
            reconciled = True

    return target_uk, reconciled


def confirm_committed_tx(
    repo_root: Path,
    *,
    tx_id: str,
    goal_id: str = "",
    task_id: str = "",
    remote: str = "",
    branch: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Idempotent crash recovery via `committed_tx_ids` (§5.3, U5-C4).

    - When `remote` and `branch` are provided, Forge itself fetches `<remote>/<branch>`,
      reads `.agents/coordination.json` directly from `<remote>/<branch>` via `git show`,
      verifies `tx_id in committed_tx_ids`, and idempotently reconciles local state after
      a lost-confirmation crash with zero duplicate merges.
    - If `tx_id` is in `committed_tx_ids`: returns `ok: True, status: "ALREADY_COMMITTED",
      idempotent_replay: True, duplicate_merge_prevented: True` and reconciles any lingering
      in-flight lease cleanly to `INTEGRATED` with zero duplicate merges.
    - If `tx_id` is NOT in `committed_tx_ids`: returns `ok: False, status: "NOT_COMMITTED",
      error_code: "TX_NOT_FOUND"` so the caller knows it is safe to retry.
    """
    root = Path(repo_root)
    tx = str(tx_id or "").strip()
    if not tx:
        return {
            "ok": False,
            "code": "INVALID_TX_ID",
            "error_code": "INVALID_TX_ID",
            "status": "ERROR",
            "error": "tx_id must be non-empty.",
        }

    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    unit_key = f"{gid}/{tid}" if gid and tid else ""
    now_iso = _format_iso_utc(now or datetime.now(UTC))

    norm_remote = str(remote or "").strip()
    norm_branch = str(branch or "").strip()
    if norm_remote and norm_branch:
        fetch_proc = _git_run(root, "fetch", "--no-tags", norm_remote, f"refs/heads/{norm_branch}")
        if fetch_proc.returncode != 0:
            return {
                "ok": False,
                "code": "REMOTE_FETCH_FAILED",
                "error_code": "REMOTE_FETCH_FAILED",
                "status": "ERROR",
                "remote": norm_remote,
                "branch": norm_branch,
                "error": (fetch_proc.stderr or fetch_proc.stdout).strip() or f"git fetch {norm_remote} {norm_branch} failed",
            }
        remote_tip = _git_output(root, "rev-parse", "FETCH_HEAD").strip()
        raw_remote_coord = _git_output(root, "show", f"{remote_tip}:{COORDINATION_REL}")
        if not raw_remote_coord.strip():
            return {
                "ok": False,
                "code": "UNIFIED_STATE_REQUIRED",
                "error_code": "UNIFIED_STATE_REQUIRED",
                "status": "ERROR",
                "remote": norm_remote,
                "branch": norm_branch,
                "remote_head": remote_tip,
                "error": f"Remote {norm_remote}/{norm_branch} does not contain {COORDINATION_REL}.",
            }
        remote_coord = _ensure_coord_defaults(json.loads(raw_remote_coord))
        if tx in remote_coord["committed_tx_ids"]:
            synced = _sync_local_after_remote_cas(root, norm_remote, norm_branch)
            reconciled_uk = unit_key
            changed = synced
            if is_unified_state(root):
                local_coord = _ensure_coord_defaults(load_coordination(root))
                if tx not in local_coord["committed_tx_ids"]:
                    local_coord["committed_tx_ids"].append(tx)
                    changed = True
                if tx in remote_coord.get("committed_tx_meta", {}):
                    local_coord["committed_tx_meta"][tx] = dict(remote_coord["committed_tx_meta"][tx])
                reconciled_uk, lease_changed = _reconcile_committed_tx_lease(
                    local_coord, tx_id=tx, unit_key=unit_key, now_iso=now_iso
                )
                if lease_changed or changed:
                    save_coordination(root, local_coord)
                    changed = True
            else:
                meta = remote_coord.get("committed_tx_meta", {}).get(tx)
                if isinstance(meta, dict) and not reconciled_uk:
                    reconciled_uk = str(meta.get("unit_key") or "")
            return {
                "ok": True,
                "code": "ALREADY_COMMITTED",
                "status": "ALREADY_COMMITTED",
                "tx_id": tx,
                "unit_key": reconciled_uk,
                "remote": norm_remote,
                "branch": norm_branch,
                "remote_head": remote_tip,
                "local_synced": synced,
                "idempotent_replay": True,
                "duplicate_merge_prevented": True,
                "lease_reconciled": changed,
            }
        return {
            "ok": False,
            "code": "TX_NOT_FOUND",
            "error_code": "TX_NOT_FOUND",
            "status": "NOT_COMMITTED",
            "tx_id": tx,
            "unit_key": unit_key,
            "remote": norm_remote,
            "branch": norm_branch,
            "remote_head": remote_tip,
            "idempotent_replay": False,
            "duplicate_merge_prevented": False,
            "error": f"Transaction {tx!r} not found in {norm_remote}/{norm_branch} committed_tx_ids; safe to retry.",
        }

    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "status": "ERROR",
            "error": "Unified state (.agents/coordination.json) is required for confirm-tx.",
        }
    coord = _ensure_coord_defaults(load_coordination(root))

    if tx in coord["committed_tx_ids"]:
        reconciled_uk, changed = _reconcile_committed_tx_lease(
            coord, tx_id=tx, unit_key=unit_key, now_iso=now_iso
        )
        if changed:
            save_coordination(root, coord)
        return {
            "ok": True,
            "code": "ALREADY_COMMITTED",
            "status": "ALREADY_COMMITTED",
            "tx_id": tx,
            "unit_key": reconciled_uk,
            "idempotent_replay": True,
            "duplicate_merge_prevented": True,
            "lease_reconciled": changed,
        }

    return {
        "ok": False,
        "code": "TX_NOT_FOUND",
        "error_code": "TX_NOT_FOUND",
        "status": "NOT_COMMITTED",
        "tx_id": tx,
        "unit_key": unit_key,
        "idempotent_replay": False,
        "duplicate_merge_prevented": False,
        "error": f"Transaction {tx!r} not found in committed_tx_ids; safe to retry.",
    }


def integrate_work_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int,
    tx_id: str,
    base_digest: str = "",
    current_digest: str = "",
    worktree: str | Path | None = None,
    remote: str = "",
    branch: str = "",
    worker_commit: str = "",
    product_changed_files: list[str] | tuple[str, ...] | None = None,
    contract_changed_files: list[str] | tuple[str, ...] | None = None,
    shared_contracts: list[str] | tuple[str, ...] | None = None,
    sibling_changed_files: list[str] | tuple[str, ...] | None = None,
    sibling_shared_contracts: list[str] | tuple[str, ...] | None = None,
    max_cas_retries: int = DEFAULT_PRIORITY_AFTER_RETRIES,
    priority_after_retries: int | None = None,
    expected_fencing_token: int | None = None,
    cas_contention: bool = False,
    plan_revision: int | None = None,
    degradation_threshold: int = DEFAULT_DEGRADATION_THRESHOLD,
    scope_paths: list[str] | tuple[str, ...] | None = None,
    shared_contract_paths: list[str] | tuple[str, ...] | None = None,
    base_scoped_digest: str = "",
    current_scoped_digest: str = "",
    verified_base_sha: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Optimistic prepare + `verification_input_digest` equivalence CAS integration (§5.2–§5.3, U5-C4).

    Enforces:
    1. Idempotent replay check against `committed_tx_ids` (`ALREADY_COMMITTED`).
    2. Upstream artifact freeze (`UPSTREAM_ARTIFACT_INVALIDATED`), stale `lease_epoch`
       (`STALE_LEASE_EPOCH`), owner match (`LEASE_OWNER_MISMATCH`), and stale `plan_revision`
       (`STALE_PLAN_REVISION`).
    3. Bounded fair CAS ordering (`FAIRNESS_YIELD` / `CAS_CONTENTION` with aging promotion).
    4. Conflict classification (`FILE_OVERLAP_CONFLICT`, `SHARED_CONTRACT_SEMANTIC_CONFLICT`,
       `COORDINATION_CHURN_NON_CONFLICT`) + automatic serial degradation (`max_concurrency=1`)
       on repeated identical-cause conflicts.
    5. Verification digest equivalence CAS:
       - Unrelated coordination churn with `base_digest == current_digest` -> deterministic reuse
         (`verification_reused: True`), preserving sibling leases, recording `tx_id` in
         `committed_tx_ids`, and marking unit `INTEGRATED`.
       - Digest mismatch or product/contract drift -> reject with `VERIFICATION_DIGEST_DRIFT`
         (`verification_reused: False`, `requires_reverify: True`) without losing sibling state.
    """
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "verification_reused": False,
            "error": "Unified state (.agents/coordination.json) is required for integrate-unit.",
        }

    gid = str(goal_id or "").strip()
    tid = str(task_id or "").strip()
    own = str(owner or "").strip()
    tx = str(tx_id or "").strip()
    if not gid or not tid or not own or not tx:
        return {
            "ok": False,
            "code": "INVALID_INTEGRATE_PARAMS",
            "verification_reused": False,
            "error": "goal_id, task_id, owner, and tx_id must be non-empty.",
        }

    unit_key = f"{gid}/{tid}"
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    now_iso = _format_iso_utc(now_utc)

    norm_remote = str(remote or "").strip()
    norm_branch = str(branch or "").strip()
    if norm_remote and norm_branch:
        wt_src = Path(worktree).resolve() if worktree is not None and str(worktree).strip() else root
        target_worker_sha = str(worker_commit or "").strip() or _git_output(wt_src, "rev-parse", "HEAD").strip()
        if not target_worker_sha:
            return {
                "ok": False,
                "code": "INVALID_WORKER_COMMIT",
                "unit_key": unit_key,
                "verification_reused": False,
                "error": f"Could not resolve worker commit from worktree {wt_src}.",
            }
        # Ensure worker_sha object is reachable in root's object database (if wt_src is a separate clone)
        if _git_run(root, "cat-file", "-e", f"{target_worker_sha}^{{commit}}").returncode != 0:
            _git_run(root, "fetch", "--no-tags", str(wt_src), target_worker_sha)
        if _git_run(root, "cat-file", "-e", f"{target_worker_sha}^{{commit}}").returncode != 0:
            return {
                "ok": False,
                "code": "WORKER_COMMIT_NOT_FOUND",
                "unit_key": unit_key,
                "worker_commit": target_worker_sha,
                "verification_reused": False,
                "error": f"Worker commit {target_worker_sha} is not reachable in repository.",
            }

        attempts = max(1, int(max_cas_retries or 3))
        last_push_err = ""
        for attempt in range(1, attempts + 1):
            fetch_proc = _git_run(root, "fetch", "--no-tags", norm_remote, f"refs/heads/{norm_branch}")
            if fetch_proc.returncode != 0:
                return {
                    "ok": False,
                    "code": "REMOTE_FETCH_FAILED",
                    "unit_key": unit_key,
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "verification_reused": False,
                    "error": (fetch_proc.stderr or fetch_proc.stdout).strip(),
                }
            remote_tip = _git_output(root, "rev-parse", "FETCH_HEAD").strip()
            raw_remote_coord = _git_output(root, "show", f"{remote_tip}:{COORDINATION_REL}")
            if not raw_remote_coord.strip():
                return {
                    "ok": False,
                    "code": "UNIFIED_STATE_REQUIRED",
                    "unit_key": unit_key,
                    "verification_reused": False,
                    "error": f"Remote {norm_remote}/{norm_branch} does not contain {COORDINATION_REL}.",
                }
            remote_coord = _ensure_coord_defaults(json.loads(raw_remote_coord))
            if tx in remote_coord["committed_tx_ids"]:
                _sync_local_after_remote_cas(root, norm_remote, norm_branch)
                return {
                    "ok": True,
                    "code": "ALREADY_COMMITTED",
                    "status": "ALREADY_COMMITTED",
                    "tx_id": tx,
                    "unit_key": unit_key,
                    "goal_id": gid,
                    "task_id": tid,
                    "owner": own,
                    "remote": norm_remote,
                    "branch": norm_branch,
                    "remote_head": remote_tip,
                    "idempotent_replay": True,
                    "duplicate_merge_prevented": True,
                    "verification_reused": False,
                }

            lease = remote_coord["leases"].get(unit_key)
            if not isinstance(lease, dict):
                return {
                    "ok": False,
                    "code": "LEASE_NOT_FOUND",
                    "unit_key": unit_key,
                    "verification_reused": False,
                    "error": f"No lease found for {unit_key} on {norm_remote}/{norm_branch}.",
                }

            explicit_base = str(verified_base_sha or "").strip()
            lease_base = explicit_base or str(lease.get("base_sha") or "").strip()
            if lease_base == remote_tip:
                worker_base_sha = remote_tip
            elif lease_base and _git_run(root, "cat-file", "-e", f"{lease_base}^{{commit}}").returncode == 0:
                worker_base_sha = lease_base
            else:
                worker_base_sha = _git_output(root, "merge-base", target_worker_sha, remote_tip).strip()
            if not worker_base_sha:
                worker_base_sha = _git_output(root, "rev-parse", f"{target_worker_sha}~1").strip()

            norm_scope_git = _normalize_str_list(scope_paths, as_paths=True)
            eff_shared_git = (
                _normalize_str_list(shared_contract_paths, as_paths=True)
                if shared_contract_paths is not None
                else list(DEFAULT_SHARED_CONTRACT_PATHS)
            )
            base_dig_info = compute_repo_verification_input_digest(
                root,
                goal_id=gid,
                task_id=tid,
                ref=worker_base_sha,
                scope_paths=norm_scope_git or None,
                shared_contract_paths=eff_shared_git if norm_scope_git else None,
            )
            if worker_base_sha == remote_tip:
                cur_dig_info = base_dig_info
                remote_changed: list[str] = []
            else:
                cur_dig_info = compute_repo_verification_input_digest(
                    root,
                    goal_id=gid,
                    task_id=tid,
                    ref=remote_tip,
                    scope_paths=norm_scope_git or None,
                    shared_contract_paths=eff_shared_git if norm_scope_git else None,
                )
                remote_changed = [
                    p.strip()
                    for p in _git_output(root, "diff", "--name-only", f"{worker_base_sha}..{remote_tip}").splitlines()
                    if p.strip()
                ]
            computed_base_digest = str(base_dig_info.get("verification_input_digest") or "")
            computed_current_digest = str(cur_dig_info.get("verification_input_digest") or "")
            computed_base_scoped = str(base_dig_info.get("scoped_digest") or "")
            computed_cur_scoped = str(cur_dig_info.get("scoped_digest") or "")
            remote_non_coord = [p for p in remote_changed if not _is_coordination_churn_path(p)]

            worker_changed = [
                p.strip()
                for p in _git_output(root, "diff", "--name-only", f"{worker_base_sha}..{target_worker_sha}").splitlines()
                if p.strip()
            ]
            worker_product = [p for p in worker_changed if not _is_coordination_churn_path(p)]

            tmp_dir = Path(tempfile.mkdtemp(prefix="forge-integrate-cas-"))
            wt_dir = tmp_dir / "wt"
            try:
                wt_add = _git_run(root, "worktree", "add", "--detach", str(wt_dir), remote_tip)
                if wt_add.returncode != 0:
                    return {
                        "ok": False,
                        "code": "WORKTREE_CREATE_FAILED",
                        "unit_key": unit_key,
                        "verification_reused": False,
                        "error": (wt_add.stderr or wt_add.stdout).strip(),
                    }

                # Run Forge's authoritative state-machine checks on the fetched remote tip
                eval_res = integrate_work_unit(
                    wt_dir,
                    goal_id=gid,
                    task_id=tid,
                    owner=own,
                    lease_epoch=lease_epoch,
                    tx_id=tx,
                    base_digest=base_digest or computed_base_digest,
                    current_digest=current_digest or computed_current_digest,
                    product_changed_files=product_changed_files if product_changed_files is not None else [],
                    contract_changed_files=contract_changed_files if contract_changed_files is not None else [],
                    shared_contracts=shared_contracts,
                    sibling_changed_files=sibling_changed_files if sibling_changed_files is not None else remote_non_coord,
                    sibling_shared_contracts=sibling_shared_contracts,
                    max_cas_retries=max_cas_retries,
                    priority_after_retries=priority_after_retries,
                    expected_fencing_token=expected_fencing_token,
                    cas_contention=cas_contention,
                    plan_revision=plan_revision,
                    degradation_threshold=degradation_threshold,
                    scope_paths=norm_scope_git or None,
                    shared_contract_paths=eff_shared_git if norm_scope_git else shared_contract_paths,
                    base_scoped_digest=base_scoped_digest or computed_base_scoped,
                    current_scoped_digest=current_scoped_digest or computed_cur_scoped,
                    verified_base_sha=worker_base_sha,
                    now=now_utc,
                )
                if not eval_res.get("ok"):
                    eval_res["remote"] = norm_remote
                    eval_res["branch"] = norm_branch
                    eval_res["remote_head"] = remote_tip
                    eval_res["worker_base_sha"] = worker_base_sha
                    eval_res["worker_commit"] = target_worker_sha
                    eval_res["computed_base_digest"] = computed_base_digest
                    eval_res["computed_current_digest"] = computed_current_digest
                    return eval_res

                # Save updated coordination.json produced by integrate_work_unit before cherry-picking,
                # merging any newly published artifacts produced by this unit in target_worker_sha.
                updated_coord_obj = _ensure_coord_defaults(
                    json.loads((wt_dir / COORDINATION_REL).read_text(encoding="utf-8"))
                )
                raw_worker_coord = _git_output(root, "show", f"{target_worker_sha}:{COORDINATION_REL}")
                if raw_worker_coord.strip():
                    try:
                        worker_coord_obj = _ensure_coord_defaults(json.loads(raw_worker_coord))
                        for a_key, a_val in (worker_coord_obj.get("artifacts") or {}).items():
                            if not isinstance(a_val, dict):
                                continue
                            if (
                                str(a_val.get("goal_id") or a_val.get("producer_goal") or "").strip() == gid
                                and str(a_val.get("producer_task") or "").strip() == tid
                                and a_key not in updated_coord_obj["artifacts"]
                            ):
                                updated_coord_obj["artifacts"][a_key] = a_val
                    except ValueError:
                        pass
                updated_coord_bytes = (
                    json.dumps(updated_coord_obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
                ).encode("utf-8")
                _git_run(wt_dir, "checkout", "--", COORDINATION_REL)

                # Cherry-pick worker product commit(s) onto remote_tip without committing yet
                rev_list_out = _git_output(
                    root, "rev-list", "--reverse", "--first-parent", f"{worker_base_sha}..{target_worker_sha}"
                ).splitlines()
                commits_to_pick = [c.strip() for c in rev_list_out if c.strip()]
                picked_any = False
                for csha in commits_to_pick:
                    if len(commits_to_pick) == 1 and worker_product:
                        c_files = worker_product
                    else:
                        c_files = [
                            f.strip()
                            for f in _git_output(root, "diff-tree", "--no-commit-id", "--name-only", "-r", csha).splitlines()
                            if f.strip()
                        ]
                    if not c_files or all(_is_coordination_churn_path(f) for f in c_files):
                        continue
                    cp_proc = _git_run(wt_dir, "cherry-pick", "--no-commit", csha)
                    if cp_proc.returncode != 0:
                        unmerged = [
                            u.strip()
                            for u in _git_output(wt_dir, "diff", "--name-only", "--diff-filter=U").splitlines()
                            if u.strip()
                        ]
                        if unmerged and all(u == COORDINATION_REL for u in unmerged):
                            (wt_dir / COORDINATION_REL).write_bytes(updated_coord_bytes)
                            _git_run(wt_dir, "add", COORDINATION_REL)
                        else:
                            _git_run(wt_dir, "cherry-pick", "--abort")
                            return {
                                "ok": False,
                                "code": "GIT_CHERRY_PICK_CONFLICT",
                                "unit_key": unit_key,
                                "failed_commit": csha,
                                "verification_reused": False,
                                "requires_reverify": True,
                                "error": f"Cherry-pick conflict for {csha}: {(cp_proc.stderr or cp_proc.stdout).strip()}",
                            }
                    picked_any = True

                # Restore our authoritative merged coordination.json (preserving sibling leases + committed_tx_ids + unit artifacts)
                (wt_dir / COORDINATION_REL).write_bytes(updated_coord_bytes)
                _git_ensure_identity(wt_dir, owner=own)
                _git_run(wt_dir, "add", "-A")
                c_msg = f"forge(integrate): {unit_key} tx={tx} [reused={eval_res.get('verification_reused')}]"
                commit_proc = _git_run(wt_dir, "commit", "-m", c_msg)
                if commit_proc.returncode != 0:
                    return {
                        "ok": False,
                        "code": "INTEGRATE_COMMIT_FAILED",
                        "unit_key": unit_key,
                        "verification_reused": False,
                        "error": (commit_proc.stderr or commit_proc.stdout).strip(),
                    }
                integrated_sha = _git_output(wt_dir, "rev-parse", "HEAD").strip()
                push_proc = _git_run(wt_dir, "push", norm_remote, f"HEAD:refs/heads/{norm_branch}")
                if push_proc.returncode == 0:
                    _sync_local_after_remote_cas(root, norm_remote, norm_branch, target_sha=integrated_sha)
                    eval_res["remote"] = norm_remote
                    eval_res["branch"] = norm_branch
                    eval_res["commit_sha"] = integrated_sha
                    eval_res["worker_base_sha"] = worker_base_sha
                    eval_res["worker_commit"] = target_worker_sha
                    eval_res["worker_product_files"] = worker_product
                    eval_res["picked_worker_commits"] = picked_any
                    eval_res["cas_attempts"] = attempt
                    return eval_res
                last_push_err = (push_proc.stderr or push_proc.stdout).strip()
            finally:
                _git_run(root, "worktree", "remove", "--force", str(wt_dir))
                shutil.rmtree(tmp_dir, ignore_errors=True)
        return {
            "ok": False,
            "code": "CAS_PUSH_FAILED",
            "unit_key": unit_key,
            "remote": norm_remote,
            "branch": norm_branch,
            "cas_attempts": attempts,
            "verification_reused": False,
            "error": f"Non-force CAS push failed after {attempts} attempts: {last_push_err}",
        }

    coord = _ensure_coord_defaults(load_coordination(root))

    # 1. Idempotent replay check against committed_tx_ids FIRST
    if tx in coord["committed_tx_ids"]:
        reconciled_uk, changed = _reconcile_committed_tx_lease(
            coord, tx_id=tx, unit_key=unit_key, now_iso=now_iso
        )
        if changed:
            save_coordination(root, coord)
        return {
            "ok": True,
            "code": "ALREADY_COMMITTED",
            "status": "ALREADY_COMMITTED",
            "tx_id": tx,
            "unit_key": reconciled_uk or unit_key,
            "goal_id": gid,
            "task_id": tid,
            "owner": own,
            "idempotent_replay": True,
            "duplicate_merge_prevented": True,
            "lease_reconciled": changed,
            "verification_reused": False,
        }

    # 2. Upstream freeze & lease validation
    lease = coord["leases"].get(unit_key)
    if unit_key in coord["frozen_units"] or (isinstance(lease, dict) and _lease_state(lease) == "FROZEN"):
        return {
            "ok": False,
            "code": "UPSTREAM_ARTIFACT_INVALIDATED",
            "unit_key": unit_key,
            "verification_reused": False,
            "requires_reverify": True,
            "error": f"Cannot integrate frozen work unit {unit_key} (upstream artifact invalidated).",
        }
    if not isinstance(lease, dict):
        return {
            "ok": False,
            "code": "LEASE_NOT_FOUND",
            "unit_key": unit_key,
            "verification_reused": False,
            "error": f"No lease found for {unit_key}.",
        }
    if int(lease.get("lease_epoch", 0) or 0) != int(lease_epoch):
        return {
            "ok": False,
            "code": "STALE_LEASE_EPOCH",
            "unit_key": unit_key,
            "expected_lease_epoch": int(lease.get("lease_epoch", 0) or 0),
            "provided_lease_epoch": int(lease_epoch),
            "verification_reused": False,
            "error": f"Stale lease_epoch {lease_epoch} (active is {lease.get('lease_epoch')}).",
        }
    if str(lease.get("owner") or "").strip() != own:
        return {
            "ok": False,
            "code": "LEASE_OWNER_MISMATCH",
            "unit_key": unit_key,
            "expected_owner": str(lease.get("owner") or "").strip(),
            "provided_owner": own,
            "verification_reused": False,
            "error": f"Lease owner mismatch for {unit_key}.",
        }

    current_rev = int(coord.get("plan_revision", 1) or 1)
    lease_rev = int(lease.get("plan_revision", 1) or 1)
    provided_rev = int(plan_revision) if plan_revision is not None else lease_rev
    if _lease_state(lease) == "NEEDS_REVERIFY" or lease_rev < current_rev or provided_rev < current_rev:
        return {
            "ok": False,
            "code": "STALE_PLAN_REVISION",
            "unit_key": unit_key,
            "current_plan_revision": current_rev,
            "lease_plan_revision": lease_rev,
            "provided_plan_revision": provided_rev,
            "verification_reused": False,
            "requires_reverify": True,
            "error": (
                f"Stale plan_revision for {unit_key}: current={current_rev}, "
                f"lease={lease_rev}, provided={provided_rev}; re-verification required."
            ),
        }

    l_state = _lease_state(lease)
    if l_state not in {"ACTIVE", "SEALED"}:
        return {
            "ok": False,
            "code": "LEASE_NOT_INTEGRATABLE",
            "unit_key": unit_key,
            "state": l_state,
            "verification_reused": False,
            "error": f"Lease {unit_key} cannot be integrated from state={l_state}.",
        }
    if l_state == "ACTIVE" and _is_lease_expired(lease, now_utc):
        return {
            "ok": False,
            "code": "LEASE_EXPIRED",
            "unit_key": unit_key,
            "verification_reused": False,
            "error": f"Lease {unit_key} expired at {_lease_expires_at(lease)}.",
        }

    # 3. Bounded fair CAS ordering check
    fair_threshold = (
        max(1, int(priority_after_retries))
        if priority_after_retries is not None
        else max(1, int(max_cas_retries))
    )
    allowed, head_waiter = check_fair_cas_turn(coord, unit_key, priority_after_retries=fair_threshold)
    if not allowed and head_waiter is not None:
        entry, pos = _upsert_queue_entry(
            coord["integration_queue"],
            unit_key=unit_key,
            goal_id=gid,
            task_id=tid,
            owner=own,
            tx_id=tx,
            priority_after_retries=fair_threshold,
            now_iso=now_iso,
        )
        save_coordination(root, coord)
        return {
            "ok": False,
            "code": "FAIRNESS_YIELD",
            "unit_key": unit_key,
            "priority_unit_key": str(head_waiter.get("unit_key") or ""),
            "priority_owner": str(head_waiter.get("owner") or ""),
            "retries": entry["retries"],
            "priority_promoted": entry["priority_promoted"],
            "queue_position": pos,
            "queue_length": len(coord["integration_queue"]),
            "verification_reused": False,
            "error": (
                f"Yielding to aged head-of-line priority waiter {head_waiter.get('unit_key')} "
                f"(retries={head_waiter.get('retries')})."
            ),
        }

    cur_token = int(coord.get("fencing_token", 0) or 0)
    if cas_contention or (expected_fencing_token is not None and cur_token != int(expected_fencing_token)):
        entry, pos = _upsert_queue_entry(
            coord["integration_queue"],
            unit_key=unit_key,
            goal_id=gid,
            task_id=tid,
            owner=own,
            tx_id=tx,
            priority_after_retries=fair_threshold,
            now_iso=now_iso,
        )
        save_coordination(root, coord)
        return {
            "ok": False,
            "code": "CAS_CONTENTION",
            "unit_key": unit_key,
            "expected_fencing_token": expected_fencing_token,
            "actual_fencing_token": cur_token,
            "retries": entry["retries"],
            "priority_promoted": entry["priority_promoted"],
            "priority_after_retries": fair_threshold,
            "queue_position": pos,
            "queue_length": len(coord["integration_queue"]),
            "verification_reused": False,
            "error": (
                f"CAS contention for {unit_key} (retries={entry['retries']}, "
                f"priority_promoted={entry['priority_promoted']})."
            ),
        }

    # 4. Conflict classification & auto-degradation to serial
    classification = classify_integration_conflict(
        unit_changed_files=product_changed_files,
        sibling_changed_files=sibling_changed_files,
        unit_shared_contracts=shared_contracts,
        sibling_shared_contracts=sibling_shared_contracts,
        contract_changed_files=contract_changed_files,
    )
    if classification["is_conflict"]:
        deg = _record_conflict_and_maybe_degrade(
            coord,
            unit_key=unit_key,
            goal_id=gid,
            task_id=tid,
            owner=own,
            classification=classification,
            degradation_threshold=degradation_threshold,
            now_iso=now_iso,
        )
        save_coordination(root, coord)
        return {
            "ok": False,
            "code": classification["category"],
            "category": classification["category"],
            "unit_key": unit_key,
            "verification_reused": False,
            "requires_reverify": True,
            "conflict": classification,
            "cause_key": deg["cause_key"],
            "consecutive_identical_conflicts": deg["consecutive_identical_conflicts"],
            "degraded_to_serial": deg["degraded_to_serial"],
            "degradation_reason": deg["degradation_reason"],
            "max_concurrency": deg["max_concurrency"],
            "error": classification.get("error") or f"Integration conflict: {classification['category']}",
        }

    # 5. Verification digest & product/contract drift check (with U6-C4 scoped disjoint reuse)
    b_dig = str(base_digest or "").strip()
    c_dig = str(current_digest or "").strip()
    prod_drift = [p for p in _normalize_str_list(product_changed_files, as_paths=True) if not _is_coordination_churn_path(p)]
    contract_drift = [p for p in _normalize_str_list(contract_changed_files, as_paths=True) if not _is_coordination_churn_path(p)]
    sib_prod_drift = [p for p in _normalize_str_list(sibling_changed_files, as_paths=True) if not _is_coordination_churn_path(p)]

    verification_reuse_mode = "full_digest_match"
    full_match_ok = bool(
        b_dig and c_dig and b_dig == c_dig and not prod_drift and not contract_drift and not sib_prod_drift
    )
    if not full_match_ok:
        norm_scope = _normalize_str_list(scope_paths, as_paths=True)
        eff_shared = (
            _normalize_str_list(shared_contract_paths, as_paths=True)
            if shared_contract_paths is not None
            else list(DEFAULT_SHARED_CONTRACT_PATHS)
        )
        b_scoped = str(base_scoped_digest or "").strip()
        c_scoped = str(current_scoped_digest or "").strip()
        drift_files = sorted(set(sib_prod_drift) | set(prod_drift))
        overlapping_scope = [p for p in drift_files if _path_matches_any_scope(p, norm_scope)]
        overlapping_shared = [p for p in drift_files if _path_matches_any_scope(p, eff_shared)]
        cross_module_overlap: list[str] = []
        if norm_scope and drift_files:
            current_base_sha = _git_output(root, "rev-parse", "HEAD").strip()
            semantic_deps = extract_static_import_dependencies(root, current_base_sha, norm_scope)
            if verified_base_sha and verified_base_sha != current_base_sha:
                semantic_deps |= extract_static_import_dependencies(root, verified_base_sha, norm_scope)
            cross_module_overlap = sorted(set(drift_files) & semantic_deps)
            if cross_module_overlap:
                return {
                    "ok": False,
                    "code": "VERIFICATION_DIGEST_DRIFT",
                    "reason": "CROSS_MODULE_DEPENDENCY_DRIFT",
                    "unit_key": unit_key,
                    "base_digest": b_dig,
                    "current_digest": c_dig,
                    "base_scoped_digest": b_scoped,
                    "current_scoped_digest": c_scoped,
                    "product_changed_files": prod_drift,
                    "contract_changed_files": contract_drift,
                    "sibling_changed_files": sib_prod_drift,
                    "overlapping_scope_files": overlapping_scope,
                    "overlapping_shared_contract_files": overlapping_shared,
                    "cross_module_dependency_drift": cross_module_overlap,
                    "verification_reused": False,
                    "verification_reuse": "rejected",
                    "requires_reverify": True,
                    "error": (
                        f"Verification reuse rejected due to cross-module static dependency drift "
                        f"({', '.join(cross_module_overlap)}); fresh re-verification required."
                    ),
                }
        scoped_disjoint_ok = bool(
            norm_scope
            and not contract_drift
            and b_scoped
            and c_scoped
            and b_scoped == c_scoped
            and not overlapping_scope
            and not overlapping_shared
            and not cross_module_overlap
        )
        if scoped_disjoint_ok:
            verification_reuse_mode = "scoped_disjoint"
        else:
            return {
                "ok": False,
                "code": "VERIFICATION_DIGEST_DRIFT",
                "unit_key": unit_key,
                "base_digest": b_dig,
                "current_digest": c_dig,
                "base_scoped_digest": b_scoped,
                "current_scoped_digest": c_scoped,
                "product_changed_files": prod_drift,
                "contract_changed_files": contract_drift,
                "sibling_changed_files": sib_prod_drift,
                "overlapping_scope_files": overlapping_scope,
                "overlapping_shared_contract_files": overlapping_shared,
                "cross_module_dependency_drift": cross_module_overlap,
                "verification_reused": False,
                "verification_reuse": "rejected",
                "requires_reverify": True,
                "error": (
                    "Verification reuse rejected due to digest or product/contract drift; "
                    "fresh re-verification required."
                ),
            }

    # 6. Deterministic verification reuse & commit (preserving all sibling leases/state)
    released_resources = list(lease.get("resources") or [])
    for res in released_resources:
        r_key = str(res).strip()
        if r_key and r_key in coord["resources"]:
            del coord["resources"][r_key]

    lease["state"] = "INTEGRATED"
    lease["integrated_at"] = now_iso
    lease["heartbeat_at"] = now_iso
    lease["tx_id"] = tx
    lease["verification_input_digest"] = c_dig
    lease["verification_reused"] = True
    lease["verification_reuse"] = verification_reuse_mode
    lease["resources"] = []
    if released_resources:
        lease["released_resources"] = released_resources

    if tx not in coord["committed_tx_ids"]:
        coord["committed_tx_ids"].append(tx)
    coord["committed_tx_meta"][tx] = {
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": int(lease_epoch),
        "verification_input_digest": c_dig,
        "verification_reused": True,
        "verification_reuse": verification_reuse_mode,
        "committed_at": now_iso,
    }
    _remove_queue_entry(coord["integration_queue"], unit_key)
    coord["fencing_token"] = cur_token + 1

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "INTEGRATED",
        "status": "INTEGRATED",
        "unit_key": unit_key,
        "goal_id": gid,
        "task_id": tid,
        "owner": own,
        "lease_epoch": int(lease_epoch),
        "tx_id": tx,
        "fencing_token": coord["fencing_token"],
        "plan_revision": current_rev,
        "verification_input_digest": c_dig,
        "verification_reused": True,
        "verification_reuse": verification_reuse_mode,
        "requires_reverify": False,
        "idempotent_replay": False,
        "duplicate_merge_prevented": False,
        "conflict_category": classification["category"],
        "released_resources": released_resources,
        "lease": lease,
    }


# ---------------------------------------------------------------------------
# v0.5.3 U6-C4: Smart Concurrency Admission (`recommend_execution_mode`)
# ---------------------------------------------------------------------------

def _scopes_overlap(scope_a: list[str] | tuple[str, ...], scope_b: list[str] | tuple[str, ...]) -> bool:
    norm_a = [_normalize_rel_path(str(p)) for p in scope_a if _normalize_rel_path(str(p))]
    norm_b = [_normalize_rel_path(str(p)) for p in scope_b if _normalize_rel_path(str(p))]
    if not norm_a or not norm_b:
        return True
    for pa in norm_a:
        for pb in norm_b:
            if _scope_path_matches(pa, pb) or _scope_path_matches(pb, pa):
                return True
            a_base = pa.split("*", 1)[0].rstrip("/")
            b_base = pb.split("*", 1)[0].rstrip("/")
            if a_base and b_base and (
                a_base == b_base or a_base.startswith(b_base + "/") or b_base.startswith(a_base + "/")
            ):
                return True
    return False


def are_task_scopes_disjoint(tasks: list[dict[str, Any]]) -> bool:
    """Return True when all provided runnable tasks declare pairwise disjoint write_scope patterns."""
    if len(tasks) <= 1:
        return True
    scopes = [list(t.get("write_scope") or []) for t in tasks]
    for i in range(len(scopes)):
        if not scopes[i]:
            return False
        for j in range(i + 1, len(scopes)):
            if _scopes_overlap(scopes[i], scopes[j]):
                return False
    return True


def recommend_execution_mode(
    *,
    runnable_count: int,
    scopes_disjoint: bool = True,
    cpu_count: int | None = None,
    avg_verify_seconds: float | None = None,
    max_parallel: int = 4,
) -> dict[str, Any]:
    """Smart concurrency admission policy (U6-C4).

    Recommends:
      - `serial` (`max_workers=1`) when `runnable_count <= 1`, `not scopes_disjoint`,
        `max_parallel <= 1`, or (`cpu_count <= 2` and `avg_verify_seconds < 5.0`),
        avoiding CPU/CAS contention penalty on short CPU-bound tasks.
      - bounded `parallel` (`max_workers = min(runnable_count, max_parallel, max(2, cpu_count // 2))`)
        when `runnable_count >= 2`, `scopes_disjoint`, `max_parallel >= 2`, and
        (`cpu_count >= 4` or `avg_verify_seconds >= 5.0`).
    """
    eff_runnable = max(0, int(runnable_count))
    eff_cpu = max(1, int(cpu_count if cpu_count is not None else (os.cpu_count() or 1)))
    eff_max_parallel = max(1, int(max_parallel or 1))
    eff_avg_verify = float(avg_verify_seconds) if avg_verify_seconds is not None else 0.0

    factors = {
        "runnable_count": eff_runnable,
        "scopes_disjoint": bool(scopes_disjoint),
        "cpu_count": eff_cpu,
        "avg_verify_seconds": round(float(avg_verify_seconds), 4) if avg_verify_seconds is not None else None,
        "max_parallel": eff_max_parallel,
    }

    if eff_runnable <= 1:
        return {
            "mode": "serial",
            "max_workers": 1,
            "reason": "Only 0 or 1 runnable work unit available; serial avoids unnecessary CAS overhead.",
            "factors": factors,
        }
    if not scopes_disjoint:
        return {
            "mode": "serial",
            "max_workers": 1,
            "reason": "Runnable work units have overlapping or undeclared write_scope; serial prevents merge conflicts.",
            "factors": factors,
        }
    if eff_max_parallel <= 1:
        return {
            "mode": "serial",
            "max_workers": 1,
            "reason": "Configured max_parallel <= 1; enforcing serial execution.",
            "factors": factors,
        }
    if eff_cpu <= 2 and eff_avg_verify < 5.0:
        return {
            "mode": "serial",
            "max_workers": 1,
            "reason": (
                f"Low vCPU host (cpu_count={eff_cpu}) with short verification "
                f"(avg_verify_seconds={eff_avg_verify:.2f}s < 5.0s); serial avoids CPU/CAS contention."
            ),
            "factors": factors,
        }
    if eff_cpu >= 4 or eff_avg_verify >= 5.0:
        workers = min(eff_runnable, eff_max_parallel, max(2, eff_cpu // 2))
        return {
            "mode": "parallel",
            "max_workers": max(2, workers),
            "reason": (
                f"{eff_runnable} disjoint runnable units on cpu_count={eff_cpu} "
                f"(avg_verify_seconds={eff_avg_verify:.2f}s); bounded parallel with {max(2, workers)} workers."
            ),
            "factors": factors,
        }
    return {
        "mode": "serial",
        "max_workers": 1,
        "reason": (
            f"Moderate vCPU host (cpu_count={eff_cpu}) with short verification "
            f"(avg_verify_seconds={eff_avg_verify:.2f}s < 5.0s); defaulting to serial."
        ),
        "factors": factors,
    }


# ---------------------------------------------------------------------------
# v0.5.2 T508: Multi-Independent-Goal & Shared umbrella_ref Auto-Continuation,
# Umbrella Top-Level Acceptance Gate, and Anti-Piggyback Release Gate
# (UNACCEPTED_GOAL_PIGGYBACK + Independent Clean Release Candidate)
# Implements docs/research/v0.5-unified-product-architecture.md (§3, §5.3, §8.1).
# ---------------------------------------------------------------------------

VALID_GOAL_STATUSES = frozenset({
    "ACTIVE",
    "ACCEPTED",
    "COMPLETED",
    "HALTED",
    "PAUSED",
    "ARCHIVED",
})

ACCEPTED_RELEASE_VERDICTS = frozenset({
    "PASS",
    "PASSED",
    "ACCEPTED",
    "RELEASED",
    "OBSERVED",
})

FAILED_RELEASE_VERDICTS = frozenset({
    "FAIL",
    "FAILED",
    "REJECTED",
    "UNKNOWN",
    "PENDING",
    "UNOBSERVED",
    "BLOCKED",
})


def _dedupe_str_list(items: list[str] | tuple[str, ...] | set[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items or []:
        val = str(raw or "").strip()
        if val and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def register_goal(
    repo_root: Path,
    *,
    goal_id: str,
    umbrella_ref: str | None = None,
    status: str = "ACTIVE",
    obligations_required: list[str] | tuple[str, ...] | None = None,
    obligations_accepted: list[str] | tuple[str, ...] | None = None,
    goal_dir: str | None = None,
    goal_commits: list[str] | tuple[str, ...] | None = None,
    init_dir: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Register or update a Goal in `.agents/coordination.json` with zero state migration (U5-C3).

    Supports multiple concurrent independent Goals and Goals grouped under a shared
    `umbrella_ref` on the unified v0.5 layout (`.agents/coordination.json` + `.agents/goals/<id>/`).
    """
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required to register goals.",
        }

    gid = str(goal_id or "").strip()
    if not gid or "/" in gid or "\\" in gid or gid in {".", ".."}:
        return {
            "ok": False,
            "code": "INVALID_GOAL_ID",
            "error_code": "INVALID_GOAL_ID",
            "error": f"Invalid goal_id: {goal_id!r}.",
        }

    norm_status = str(status or "ACTIVE").strip().upper()
    if norm_status not in VALID_GOAL_STATUSES:
        return {
            "ok": False,
            "code": "INVALID_GOAL_STATUS",
            "error_code": "INVALID_GOAL_STATUS",
            "error": f"Invalid goal status {status!r}; expected one of {sorted(VALID_GOAL_STATUSES)}.",
        }

    now_iso = _format_iso_utc(now or datetime.now(UTC))
    coord = _ensure_coord_defaults(load_coordination(root))
    existing = coord["active_goals"].get(gid)
    existing_dict = existing if isinstance(existing, dict) else {}

    if umbrella_ref is None:
        norm_umbrella = existing_dict.get("umbrella_ref")
        if norm_umbrella is not None:
            norm_umbrella = str(norm_umbrella).strip() or None
    else:
        norm_umbrella = str(umbrella_ref).strip() or None

    rel_goal_dir = (
        _normalize_rel_path(goal_dir)
        if goal_dir
        else str(existing_dict.get("goal_dir") or f"{GOALS_DIR_REL}/{gid}")
    )

    if obligations_required is not None:
        norm_req = _dedupe_str_list(obligations_required)
    else:
        norm_req = _dedupe_str_list(existing_dict.get("obligations_required"))

    if obligations_accepted is not None:
        norm_acc = _dedupe_str_list(obligations_accepted)
    else:
        norm_acc = _dedupe_str_list(existing_dict.get("obligations_accepted"))

    entry: dict[str, Any] = {
        **existing_dict,
        "status": norm_status,
        "umbrella_ref": norm_umbrella,
        "goal_dir": rel_goal_dir,
        "obligations_required": norm_req,
        "obligations_accepted": norm_acc,
        "registered_at": str(existing_dict.get("registered_at") or now_iso),
        "updated_at": now_iso,
    }
    coord["active_goals"][gid] = entry

    if norm_umbrella:
        umb_rec = coord["umbrellas"].get(norm_umbrella)
        if not isinstance(umb_rec, dict):
            umb_rec = {
                "umbrella_ref": norm_umbrella,
                "member_goals": [],
                "integrated_candidate_accepted": False,
                "candidate_sha": "",
                "created_at": now_iso,
            }
        members = set(_dedupe_str_list(umb_rec.get("member_goals")))
        members.add(gid)
        umb_rec["member_goals"] = sorted(members)
        umb_rec["updated_at"] = now_iso
        coord["umbrellas"][norm_umbrella] = umb_rec

    if goal_commits is not None:
        coord["goal_commits"][gid] = _dedupe_str_list(goal_commits)

    if init_dir:
        gdir_path = root / rel_goal_dir
        gdir_path.mkdir(parents=True, exist_ok=True)
        if not (gdir_path / "PROGRESS.jsonl").exists():
            (gdir_path / "PROGRESS.jsonl").write_text("", encoding="utf-8")
        if not (gdir_path / "HANDOFF.md").exists():
            (gdir_path / "HANDOFF.md").write_text(f"# Handoff — Goal {gid}\n", encoding="utf-8")

    save_coordination(root, coord)
    return {
        "ok": True,
        "code": "GOAL_REGISTERED",
        "goal_id": gid,
        "umbrella_ref": norm_umbrella,
        "status": norm_status,
        "goal_dir": rel_goal_dir,
        "obligations_required": norm_req,
        "obligations_accepted": norm_acc,
        "goal_commits": list(coord["goal_commits"].get(gid) or []),
        "active_goals_count": len(coord["active_goals"]),
        "goal": entry,
    }


def record_umbrella_acceptance(
    repo_root: Path,
    *,
    umbrella_ref: str,
    candidate_sha: str,
    integrated_candidate_accepted: bool = True,
    verified_by: str = "",
    notes: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record top-level integrated candidate acceptance for a shared `umbrella_ref` (U5-C3)."""
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required.",
        }

    umb = str(umbrella_ref or "").strip()
    sha = str(candidate_sha or "").strip()
    if not umb:
        return {
            "ok": False,
            "code": "INVALID_UMBRELLA_REF",
            "error_code": "INVALID_UMBRELLA_REF",
            "error": "umbrella_ref must be non-empty.",
        }
    if integrated_candidate_accepted and (not sha or not _HEX_COMMIT_RE.fullmatch(sha)):
        return {
            "ok": False,
            "code": "INVALID_CANDIDATE_SHA",
            "error_code": "INVALID_CANDIDATE_SHA",
            "error": f"candidate_sha must be a valid hex commit SHA; got {candidate_sha!r}.",
        }

    now_iso = _format_iso_utc(now or datetime.now(UTC))
    coord = _ensure_coord_defaults(load_coordination(root))
    member_goals = sorted(
        gid
        for gid, entry in coord["active_goals"].items()
        if isinstance(entry, dict) and str(entry.get("umbrella_ref") or "").strip() == umb
    )
    existing = coord["umbrellas"].get(umb)
    rec = dict(existing) if isinstance(existing, dict) else {"umbrella_ref": umb, "created_at": now_iso}
    rec["umbrella_ref"] = umb
    rec["member_goals"] = member_goals
    rec["integrated_candidate_accepted"] = bool(integrated_candidate_accepted)
    rec["candidate_sha"] = sha
    if verified_by:
        rec["verified_by"] = str(verified_by).strip()
    if notes:
        rec["notes"] = str(notes).strip()
    rec["accepted_at"] = now_iso if integrated_candidate_accepted else ""
    rec["updated_at"] = now_iso
    coord["umbrellas"][umb] = rec
    save_coordination(root, coord)

    return {
        "ok": True,
        "code": "UMBRELLA_CANDIDATE_RECORDED",
        "umbrella_ref": umb,
        "candidate_sha": sha,
        "integrated_candidate_accepted": bool(integrated_candidate_accepted),
        "member_goals": member_goals,
        "umbrella": rec,
    }


def decide_next_multigoal(
    repo_root: Path,
    *,
    umbrella_ref: str | None = None,
    capabilities: set[str] | list[str] | tuple[str, ...] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate all ACTIVE goals in `.agents/coordination.json` for multi-goal auto-continuation (U5-C3).

    - Evaluates both independent Goals and Goals grouped under a shared `umbrella_ref`.
    - Auto-continues across ready tasks in remaining active Goals when one Goal completes or waits.
    - Respects `max_concurrency`, active non-expired `leases`, `depends_on`, `artifact_deps`,
      `frozen_units`, and optional `node_requirement` capabilities with zero state migration.
    """
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "decision": "ERROR",
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "reason": "Unified state (.agents/coordination.json) is required for multi-goal scheduling.",
        }

    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    coord = _ensure_coord_defaults(load_coordination(root))
    max_conc = int(coord.get("max_concurrency", 1) or 1)
    fencing_token = int(coord.get("fencing_token", 0) or 0)
    filter_umb = str(umbrella_ref or "").strip() or None
    cap_set = {str(c).strip() for c in (capabilities or []) if str(c).strip()}

    active_leases: dict[str, dict[str, Any]] = {
        uk: lobj
        for uk, lobj in coord["leases"].items()
        if isinstance(lobj, dict) and _is_lease_active(lobj, now_utc)
    }
    active_lease_count = len(active_leases)
    active_leased_units = set(active_leases.keys())
    frozen_units = coord.get("frozen_units") or {}

    evaluated_goals: list[str] = []
    for gid in sorted(coord["active_goals"]):
        entry = coord["active_goals"].get(gid)
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "").strip().upper() != "ACTIVE":
            continue
        entry_umb = str(entry.get("umbrella_ref") or "").strip() or None
        if filter_umb is not None and entry_umb != filter_umb:
            continue
        evaluated_goals.append(gid)

    if active_lease_count >= max_conc:
        return {
            "ok": True,
            "decision": "SKIP",
            "code": "MAX_CONCURRENCY_REACHED",
            "reason": f"max_concurrency={max_conc} reached ({active_lease_count} active leases).",
            "available_slots": 0,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": evaluated_goals,
            "ready_candidates": [],
            "ready_to_release_goals": [],
            "waiting_goals": [],
            "goal_summaries": {},
        }

    ready_candidates: list[dict[str, Any]] = []
    ready_to_release_goals: list[str] = []
    waiting_goals: list[str] = []
    capability_blocked: list[dict[str, Any]] = []
    goal_summaries: dict[str, dict[str, Any]] = {}

    for gid in evaluated_goals:
        entry = coord["active_goals"][gid]
        entry_umb = str(entry.get("umbrella_ref") or "").strip() or None
        tasks = _load_goal_tasks_lightweight(root, goal_id=gid)
        if not tasks:
            goal_summaries[gid] = {
                "status": "NO_TASKS",
                "umbrella_ref": entry_umb,
                "ready_count": 0,
                "remaining_count": 0,
            }
            continue

        done_ids = {
            str(t.get("id") or "").strip()
            for t in tasks
            if str(t.get("status") or "").strip().upper() in {"DONE", "DEFERRED"}
        }
        remaining = [
            t
            for t in tasks
            if str(t.get("status") or "").strip().upper() not in {"DONE", "DEFERRED"}
        ]
        if not remaining:
            ready_to_release_goals.append(gid)
            goal_summaries[gid] = {
                "status": "READY_TO_RELEASE",
                "umbrella_ref": entry_umb,
                "ready_count": 0,
                "remaining_count": 0,
            }
            continue

        goal_ready = 0
        goal_waiting = 0
        goal_cap_blocked = 0
        for idx, t in enumerate(remaining):
            tid = str(t.get("id") or "").strip()
            t_status = str(t.get("status") or "").strip().upper()
            if not tid or t_status not in {"TODO", "IN_PROGRESS", "IN_REVIEW"}:
                continue
            unit_key = f"{gid}/{tid}"
            if unit_key in active_leased_units:
                goal_waiting += 1
                continue
            if unit_key in frozen_units:
                goal_waiting += 1
                continue
            deps = [str(d).strip() for d in (t.get("depends_on") or []) if str(d).strip()]
            if not all(d in done_ids for d in deps):
                goal_waiting += 1
                continue
            art_ok, _, _ = check_artifact_deps_ready(coord, gid, t)
            if not art_ok:
                goal_waiting += 1
                continue
            node_req = str(t.get("node_requirement") or "").strip()
            if node_req and node_req not in cap_set:
                goal_cap_blocked += 1
                capability_blocked.append({
                    "goal_id": gid,
                    "task_id": tid,
                    "unit_key": unit_key,
                    "missing_capability": node_req,
                })
                continue

            try:
                rev_rounds = int(t.get("review_rounds", 0) or 0)
            except (TypeError, ValueError):
                rev_rounds = 0
            if t_status == "IN_REVIEW":
                prio, mode = 0, "REVIEW"
            elif t_status == "IN_PROGRESS" or rev_rounds > 0:
                prio, mode = 1, "REWORK"
            else:
                prio, mode = 2, "IMPLEMENT"

            goal_ready += 1
            ready_candidates.append({
                "_prio": prio,
                "_idx": idx,
                "goal_id": gid,
                "umbrella_ref": entry_umb,
                "task_id": tid,
                "unit_key": unit_key,
                "mode": mode,
                "status": t_status,
                "title": str(t.get("title") or ""),
                "write_scope": [str(x).strip() for x in (t.get("write_scope") or []) if str(x).strip()],
                "artifact_deps": list(t.get("artifact_deps") or []),
                "verify_cmd": str(t.get("verify_cmd") or ""),
            })

        if goal_ready > 0:
            g_state = "HAS_READY_TASKS"
        elif goal_waiting > 0:
            g_state = "WAITING"
            waiting_goals.append(gid)
        elif goal_cap_blocked > 0:
            g_state = "CAPABILITY_BLOCKED"
        else:
            g_state = "BLOCKED"
        goal_summaries[gid] = {
            "status": g_state,
            "umbrella_ref": entry_umb,
            "ready_count": goal_ready,
            "remaining_count": len(remaining),
            "waiting_count": goal_waiting,
        }

    available_slots = max(0, max_conc - active_lease_count)
    if ready_candidates:
        ready_candidates.sort(key=lambda c: (c["_prio"], c["goal_id"], c["_idx"]))
        clean_candidates = [
            {k: v for k, v in c.items() if not k.startswith("_")}
            for c in ready_candidates
        ]
        chosen = clean_candidates[0]
        return {
            "ok": True,
            "decision": "CLAIM",
            "code": "CLAIM",
            "goal_id": chosen["goal_id"],
            "umbrella_ref": chosen["umbrella_ref"],
            "task_id": chosen["task_id"],
            "unit_key": chosen["unit_key"],
            "mode": chosen["mode"],
            "status": chosen["status"],
            "title": chosen["title"],
            "ready_candidates": clean_candidates,
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "next_epoch": fencing_token + 1,
            "evaluated_goals": evaluated_goals,
            "ready_to_release_goals": ready_to_release_goals,
            "waiting_goals": waiting_goals,
            "goal_summaries": goal_summaries,
        }

    if not evaluated_goals:
        return {
            "ok": True,
            "decision": "IDLE",
            "code": "NO_ACTIVE_GOALS",
            "reason": "No ACTIVE goals matching filter in .agents/coordination.json.",
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": [],
            "ready_candidates": [],
            "ready_to_release_goals": [],
            "waiting_goals": [],
            "goal_summaries": {},
        }

    if ready_to_release_goals and len(ready_to_release_goals) == len(evaluated_goals):
        return {
            "ok": True,
            "decision": "READY_TO_RELEASE",
            "code": "READY_TO_RELEASE",
            "reason": f"All evaluated active goals are ready to release: {ready_to_release_goals}.",
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": evaluated_goals,
            "ready_candidates": [],
            "ready_to_release_goals": ready_to_release_goals,
            "waiting_goals": [],
            "goal_summaries": goal_summaries,
        }

    if capability_blocked:
        return {
            "ok": True,
            "decision": "SKIP_CAPABILITY",
            "code": "SKIP_CAPABILITY",
            "reason": "Remaining ready tasks across active goals require local capabilities.",
            "blocked_units": capability_blocked,
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": evaluated_goals,
            "ready_candidates": [],
            "ready_to_release_goals": ready_to_release_goals,
            "waiting_goals": waiting_goals,
            "goal_summaries": goal_summaries,
        }

    if waiting_goals or active_lease_count > 0:
        return {
            "ok": True,
            "decision": "WAIT",
            "code": "WAITING_ON_DEPENDENCIES_OR_LEASES",
            "reason": "Active goals are waiting on leases, frozen units, or dependencies.",
            "available_slots": available_slots,
            "active_lease_count": active_lease_count,
            "max_concurrency": max_conc,
            "fencing_token": fencing_token,
            "umbrella_ref": filter_umb,
            "evaluated_goals": evaluated_goals,
            "ready_candidates": [],
            "ready_to_release_goals": ready_to_release_goals,
            "waiting_goals": waiting_goals,
            "goal_summaries": goal_summaries,
        }

    return {
        "ok": True,
        "decision": "BLOCKED_ALL",
        "code": "BLOCKED_ALL",
        "reason": "No executable tasks remaining across evaluated active goals.",
        "available_slots": available_slots,
        "active_lease_count": active_lease_count,
        "max_concurrency": max_conc,
        "fencing_token": fencing_token,
        "umbrella_ref": filter_umb,
        "evaluated_goals": evaluated_goals,
        "ready_candidates": [],
        "ready_to_release_goals": ready_to_release_goals,
        "waiting_goals": waiting_goals,
        "goal_summaries": goal_summaries,
    }


select_next_multigoal_work = decide_next_multigoal


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError):
        return None


def _inspect_goal_acceptance(
    repo_root: Path,
    coord: dict[str, Any],
    goal_id: str,
) -> dict[str, Any]:
    """Inspect a Goal's acceptance status and REQUIRED obligations across coordination.json,
    ACCEPTANCE.json, and RELEASE.json.
    """
    gid = str(goal_id or "").strip()
    active_goals = coord.get("active_goals") or {}
    entry = active_goals.get(gid)
    entry_dict = entry if isinstance(entry, dict) else {}
    goal_status = str(entry_dict.get("status") or "").strip().upper()
    goal_dir_rel = str(entry_dict.get("goal_dir") or f"{GOALS_DIR_REL}/{gid}")
    goal_dir = Path(repo_root) / _normalize_rel_path(goal_dir_rel)

    required_obs: set[str] = set(_dedupe_str_list(entry_dict.get("obligations_required")))
    acc_doc = _read_json_dict(goal_dir / "ACCEPTANCE.json")
    if acc_doc:
        raw_obs = acc_doc.get("obligations")
        if isinstance(raw_obs, dict):
            for oid, meta in raw_obs.items():
                app = "REQUIRED"
                if isinstance(meta, dict):
                    app = str(meta.get("applicability") or "REQUIRED").strip().upper()
                if app == "REQUIRED" and str(oid).strip():
                    required_obs.add(str(oid).strip())
        raw_clauses = acc_doc.get("clauses")
        if isinstance(raw_clauses, list):
            for clause in raw_clauses:
                if not isinstance(clause, dict):
                    continue
                cid = str(clause.get("id") or "").strip()
                app = str(clause.get("applicability") or "REQUIRED").strip().upper()
                if cid and app == "REQUIRED":
                    required_obs.add(cid)

    accepted_obs: set[str] = set(_dedupe_str_list(entry_dict.get("obligations_accepted")))
    rel_doc = _read_json_dict(goal_dir / "RELEASE.json")
    has_release_json = rel_doc is not None
    release_accepted = False
    has_failed_obligation = False
    release_candidate_sha = ""

    if rel_doc is not None:
        release_candidate_sha = str(
            rel_doc.get("candidate_sha") or rel_doc.get("candidate") or ""
        ).strip()
        top_verdict = str(rel_doc.get("verdict") or rel_doc.get("status") or "").strip().upper()
        if rel_doc.get("accepted") is True or top_verdict in ACCEPTED_RELEASE_VERDICTS:
            release_accepted = True
        if top_verdict in FAILED_RELEASE_VERDICTS or rel_doc.get("accepted") is False:
            release_accepted = False

        for oid in _dedupe_str_list(rel_doc.get("accepted_obligations")):
            accepted_obs.add(oid)

        rel_obs = rel_doc.get("obligations")
        if isinstance(rel_obs, dict):
            for oid, meta in rel_obs.items():
                oid_s = str(oid).strip()
                if not oid_s:
                    continue
                if isinstance(meta, dict):
                    v = str(meta.get("verdict") or meta.get("status") or "").strip().upper()
                    if meta.get("accepted") is True or v in ACCEPTED_RELEASE_VERDICTS:
                        accepted_obs.add(oid_s)
                    elif meta.get("accepted") is False or v in FAILED_RELEASE_VERDICTS:
                        has_failed_obligation = True
                        accepted_obs.discard(oid_s)
                elif isinstance(meta, str):
                    v = meta.strip().upper()
                    if v in ACCEPTED_RELEASE_VERDICTS:
                        accepted_obs.add(oid_s)
                    elif v in FAILED_RELEASE_VERDICTS:
                        has_failed_obligation = True
                        accepted_obs.discard(oid_s)
                elif meta is True:
                    accepted_obs.add(oid_s)
                elif meta is False:
                    has_failed_obligation = True
                    accepted_obs.discard(oid_s)

        rel_clauses = rel_doc.get("clauses")
        if isinstance(rel_clauses, list):
            for clause in rel_clauses:
                if not isinstance(clause, dict):
                    continue
                cid = str(clause.get("id") or "").strip()
                if not cid:
                    continue
                v = str(clause.get("verdict") or clause.get("status") or "").strip().upper()
                if clause.get("accepted") is True or v in ACCEPTED_RELEASE_VERDICTS:
                    accepted_obs.add(cid)
                elif clause.get("accepted") is False or v in FAILED_RELEASE_VERDICTS:
                    has_failed_obligation = True
                    accepted_obs.discard(cid)

    missing_obs = sorted(required_obs - accepted_obs)
    is_accepted = (
        goal_status == "ACCEPTED"
        and has_release_json
        and release_accepted
        and not has_failed_obligation
        and len(missing_obs) == 0
    )

    return {
        "goal_id": gid,
        "registered": gid in active_goals,
        "status": goal_status,
        "has_release_json": has_release_json,
        "release_accepted": release_accepted,
        "has_failed_obligation": has_failed_obligation,
        "required_obligations": sorted(required_obs),
        "accepted_obligations": sorted(accepted_obs),
        "missing_obligations": missing_obs,
        "is_accepted": is_accepted,
        "release_candidate_sha": release_candidate_sha,
    }


def _sha_matches(expected: str, actual: str) -> bool:
    exp = str(expected or "").strip().lower()
    act = str(actual or "").strip().lower()
    if not exp:
        return True
    if not act:
        return False
    return act.startswith(exp) or exp.startswith(act)


def evaluate_umbrella_acceptance(
    repo_root: Path,
    *,
    umbrella_ref: str,
    candidate_sha: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate top-level acceptance for a shared `umbrella_ref` (U5-C3).

    Enforces two mandatory invariants:
    1. EVERY `REQUIRED` obligation across ALL member goals under `umbrella_ref` is `ACCEPTED`
       (rejecting with `UMBRELLA_OBLIGATION_INCOMPLETE` if any member goal or required clause
       is unaccepted/incomplete).
    2. An integrated candidate acceptance record (`integrated_candidate_accepted: true` with
       verified `candidate_sha`) exists for the umbrella (rejecting with
       `UMBRELLA_INTEGRATED_CANDIDATE_MISSING` if absent or mismatched).
    """
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "umbrella_accepted": False,
            "error": "Unified state (.agents/coordination.json) is required for check-umbrella.",
        }

    umb = str(umbrella_ref or "").strip()
    if not umb:
        return {
            "ok": False,
            "code": "INVALID_UMBRELLA_REF",
            "error_code": "INVALID_UMBRELLA_REF",
            "umbrella_accepted": False,
            "error": "umbrella_ref must be non-empty.",
        }

    coord = _ensure_coord_defaults(load_coordination(root))
    member_goals = sorted(
        gid
        for gid, entry in coord["active_goals"].items()
        if isinstance(entry, dict) and str(entry.get("umbrella_ref") or "").strip() == umb
    )
    if not member_goals:
        return {
            "ok": False,
            "code": "UMBRELLA_NO_MEMBER_GOALS",
            "error_code": "UMBRELLA_NO_MEMBER_GOALS",
            "umbrella_ref": umb,
            "member_goals": [],
            "incomplete_goals": [],
            "missing_obligations": [],
            "integrated_candidate_accepted": False,
            "umbrella_accepted": False,
            "error": f"No member goals registered under umbrella_ref={umb!r}.",
        }

    incomplete_goals: list[str] = []
    missing_obligations: list[dict[str, str]] = []
    accepted_obligations: list[dict[str, str]] = []
    goal_reports: dict[str, dict[str, Any]] = {}

    for gid in member_goals:
        info = _inspect_goal_acceptance(root, coord, gid)
        goal_reports[gid] = info
        for oid in info["accepted_obligations"]:
            accepted_obligations.append({"goal_id": gid, "obligation_id": oid})
        for oid in info["missing_obligations"]:
            missing_obligations.append({"goal_id": gid, "obligation_id": oid})
        if not info["is_accepted"]:
            incomplete_goals.append(gid)

    umb_rec = coord["umbrellas"].get(umb)
    umb_dict = dict(umb_rec) if isinstance(umb_rec, dict) else {}
    file_umb_rel = _read_json_dict(root / ".agents" / "umbrellas" / umb / "RELEASE.json")
    if file_umb_rel:
        if file_umb_rel.get("integrated_candidate_accepted") is True:
            umb_dict["integrated_candidate_accepted"] = True
        if file_umb_rel.get("candidate_sha") and not umb_dict.get("candidate_sha"):
            umb_dict["candidate_sha"] = str(file_umb_rel["candidate_sha"]).strip()

    recorded_integrated = bool(umb_dict.get("integrated_candidate_accepted"))
    recorded_sha = str(umb_dict.get("candidate_sha") or "").strip()
    expected_sha = str(candidate_sha or "").strip()
    sha_valid = bool(recorded_sha and _HEX_COMMIT_RE.fullmatch(recorded_sha))
    sha_ok = sha_valid and _sha_matches(expected_sha, recorded_sha)
    integrated_ok = recorded_integrated and sha_ok

    if incomplete_goals or missing_obligations:
        return {
            "ok": False,
            "code": "UMBRELLA_OBLIGATION_INCOMPLETE",
            "error_code": "UMBRELLA_OBLIGATION_INCOMPLETE",
            "umbrella_ref": umb,
            "member_goals": member_goals,
            "incomplete_goals": incomplete_goals,
            "missing_obligations": missing_obligations,
            "accepted_obligations": accepted_obligations,
            "integrated_candidate_accepted": integrated_ok,
            "candidate_sha": recorded_sha,
            "umbrella_accepted": False,
            "goal_reports": goal_reports,
            "error": (
                f"UMBRELLA_OBLIGATION_INCOMPLETE: umbrella {umb!r} has unaccepted member "
                f"goals {incomplete_goals} or missing required obligations {missing_obligations}."
            ),
        }

    if not integrated_ok:
        return {
            "ok": False,
            "code": "UMBRELLA_INTEGRATED_CANDIDATE_MISSING",
            "error_code": "UMBRELLA_INTEGRATED_CANDIDATE_MISSING",
            "umbrella_ref": umb,
            "member_goals": member_goals,
            "incomplete_goals": [],
            "missing_obligations": [],
            "accepted_obligations": accepted_obligations,
            "integrated_candidate_accepted": False,
            "candidate_sha": recorded_sha,
            "expected_candidate_sha": expected_sha,
            "umbrella_accepted": False,
            "goal_reports": goal_reports,
            "error": (
                f"UMBRELLA_INTEGRATED_CANDIDATE_MISSING: umbrella {umb!r} requires a verified "
                f"integrated candidate acceptance record (integrated_candidate_accepted=true, "
                f"valid candidate_sha)."
            ),
        }

    return {
        "ok": True,
        "code": "UMBRELLA_ACCEPTED",
        "error_code": "",
        "umbrella_ref": umb,
        "member_goals": member_goals,
        "incomplete_goals": [],
        "missing_obligations": [],
        "accepted_obligations": accepted_obligations,
        "integrated_candidate_accepted": True,
        "candidate_sha": recorded_sha,
        "umbrella_accepted": True,
        "goal_reports": goal_reports,
    }


def _git_is_ancestor(repo_root: Path, ancestor_sha: str, descendant_ref: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "merge-base", "--is-ancestor", ancestor_sha, descendant_ref],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def check_release_piggyback(
    repo_root: Path,
    *,
    target_goals: list[str] | tuple[str, ...],
    branch_goals: list[str] | tuple[str, ...] | None = None,
    candidate_sha: str = "",
    candidate_reverified: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Anti-piggyback release gate (`UNACCEPTED_GOAL_PIGGYBACK`, §5.3, U5-C4).

    Inspects all goals whose commits/changes are present on the release candidate branch
    (`branch_goals`, or inferred from `coordination.json` `active_goals` / `goal_commits`
    reachable from `candidate_sha`).
    - If ANY non-target goal present on the branch is NOT `ACCEPTED` (status != ACCEPTED or
      missing valid `RELEASE.json` acceptance) while releasing `target_goals`, hard-rejects
      with `error_code: "UNACCEPTED_GOAL_PIGGYBACK"`, `piggyback_detected: True`, and
      `unaccepted_goals`.
    - If an independent clean candidate excludes unaccepted goals, requires
      `candidate_reverified: True` before allowing release (`ok: True`, `release_allowed: True`).
    """
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "piggyback_detected": False,
            "release_allowed": False,
            "error": "Unified state (.agents/coordination.json) is required for check-release-gate.",
        }

    norm_targets = _dedupe_str_list(target_goals)
    if not norm_targets:
        return {
            "ok": False,
            "code": "INVALID_TARGET_GOALS",
            "error_code": "INVALID_TARGET_GOALS",
            "piggyback_detected": False,
            "release_allowed": False,
            "error": "target_goals must contain at least one goal_id.",
        }

    coord = _ensure_coord_defaults(load_coordination(root))
    norm_sha = str(candidate_sha or "").strip()

    explicit_branch = _dedupe_str_list(branch_goals)
    if explicit_branch:
        effective_branch_goals = _dedupe_str_list([*explicit_branch, *norm_targets])
    else:
        inferred: list[str] = []
        goal_commits = coord.get("goal_commits") or {}
        inspect_ref = norm_sha or _git_output(root, "rev-parse", "HEAD").strip()

        # Discover goals from both coordination.json active_goals AND actual .agents/goals/*/ files
        discovered_gids: list[str] = []
        for gid in sorted(coord["active_goals"]):
            entry = coord["active_goals"][gid]
            if isinstance(entry, dict) and str(entry.get("status") or "").strip().upper() != "ARCHIVED":
                discovered_gids.append(gid)

        goals_root = root / GOALS_DIR_REL
        if not norm_sha and goals_root.is_dir():
            for gpath in sorted(goals_root.iterdir()):
                if gpath.is_dir() and ((gpath / "TASKS.yaml").is_file() or (gpath / "RELEASE.json").is_file() or (gpath / "GOAL.md").is_file()):
                    if gpath.name not in discovered_gids:
                        entry = coord["active_goals"].get(gpath.name)
                        if not (isinstance(entry, dict) and str(entry.get("status") or "").strip().upper() == "ARCHIVED"):
                            discovered_gids.append(gpath.name)
        elif inspect_ref:
            tree_goals = _git_output(root, "ls-tree", "-r", "--name-only", inspect_ref, "--", GOALS_DIR_REL)
            for rel_p in tree_goals.splitlines():
                parts = rel_p.strip().split("/")
                if len(parts) >= 4 and parts[0] == ".agents" and parts[1] == "goals":
                    gid = parts[2]
                    if gid and gid not in discovered_gids:
                        entry = coord["active_goals"].get(gid)
                        if not (isinstance(entry, dict) and str(entry.get("status") or "").strip().upper() == "ARCHIVED"):
                            discovered_gids.append(gid)

        if norm_sha and isinstance(goal_commits, dict) and goal_commits:
            for gid in discovered_gids:
                commits = _dedupe_str_list(goal_commits.get(gid))
                if commits:
                    if any(_git_is_ancestor(root, c, norm_sha) for c in commits):
                        inferred.append(gid)
                else:
                    # Check if goal directory exists in candidate_sha tree
                    if _git_output(root, "ls-tree", "-r", "--name-only", norm_sha, "--", f"{GOALS_DIR_REL}/{gid}").strip():
                        inferred.append(gid)
        else:
            inferred.extend(discovered_gids)
        effective_branch_goals = _dedupe_str_list([*inferred, *norm_targets])

    target_set = set(norm_targets)
    branch_set = set(effective_branch_goals)
    goal_reports: dict[str, dict[str, Any]] = {}
    unaccepted_goals: list[str] = []
    piggyback_goals: list[str] = []

    for gid in effective_branch_goals:
        info = _inspect_goal_acceptance(root, coord, gid)
        goal_reports[gid] = info
        if not info["is_accepted"]:
            unaccepted_goals.append(gid)
            if gid not in target_set:
                piggyback_goals.append(gid)

    if piggyback_goals:
        return {
            "ok": False,
            "code": "UNACCEPTED_GOAL_PIGGYBACK",
            "error_code": "UNACCEPTED_GOAL_PIGGYBACK",
            "piggyback_detected": True,
            "release_allowed": False,
            "target_goals": norm_targets,
            "branch_goals": effective_branch_goals,
            "unaccepted_goals": unaccepted_goals,
            "piggyback_goals": piggyback_goals,
            "candidate_sha": norm_sha,
            "candidate_reverified": bool(candidate_reverified),
            "goal_reports": goal_reports,
            "error": (
                f"UNACCEPTED_GOAL_PIGGYBACK: release candidate carries unaccepted goal(s) "
                f"{piggyback_goals} alongside target goal(s) {norm_targets}."
            ),
        }

    if unaccepted_goals:
        return {
            "ok": False,
            "code": "TARGET_GOAL_NOT_ACCEPTED",
            "error_code": "TARGET_GOAL_NOT_ACCEPTED",
            "piggyback_detected": False,
            "release_allowed": False,
            "target_goals": norm_targets,
            "branch_goals": effective_branch_goals,
            "unaccepted_goals": unaccepted_goals,
            "piggyback_goals": [],
            "candidate_sha": norm_sha,
            "candidate_reverified": bool(candidate_reverified),
            "goal_reports": goal_reports,
            "error": (
                f"TARGET_GOAL_NOT_ACCEPTED: target goal(s) {unaccepted_goals} are not yet "
                "accepted with valid RELEASE.json."
            ),
        }

    excluded_unaccepted_goals: list[str] = []
    for gid in sorted(coord["active_goals"]):
        if gid in branch_set:
            continue
        entry = coord["active_goals"][gid]
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "").strip().upper() == "ARCHIVED":
            continue
        if not _inspect_goal_acceptance(root, coord, gid)["is_accepted"]:
            excluded_unaccepted_goals.append(gid)

    if excluded_unaccepted_goals and not candidate_reverified:
        return {
            "ok": False,
            "code": "CANDIDATE_REVERIFICATION_REQUIRED",
            "error_code": "CANDIDATE_REVERIFICATION_REQUIRED",
            "piggyback_detected": False,
            "release_allowed": False,
            "target_goals": norm_targets,
            "branch_goals": effective_branch_goals,
            "unaccepted_goals": [],
            "piggyback_goals": [],
            "excluded_unaccepted_goals": excluded_unaccepted_goals,
            "candidate_sha": norm_sha,
            "candidate_reverified": False,
            "goal_reports": goal_reports,
            "error": (
                f"Independent release candidate excludes unaccepted goal(s) "
                f"{excluded_unaccepted_goals}; full re-verification (--candidate-reverified) "
                "is required before release."
            ),
        }

    return {
        "ok": True,
        "code": "RELEASE_GATE_PASSED",
        "error_code": "",
        "piggyback_detected": False,
        "release_allowed": True,
        "target_goals": norm_targets,
        "branch_goals": effective_branch_goals,
        "unaccepted_goals": [],
        "piggyback_goals": [],
        "excluded_unaccepted_goals": excluded_unaccepted_goals,
        "candidate_sha": norm_sha,
        "candidate_reverified": bool(candidate_reverified),
        "goal_reports": goal_reports,
    }


def prepare_clean_release_candidate(
    repo_root: Path,
    *,
    target_goals: list[str] | tuple[str, ...],
    base_ref: str = "main",
    candidate_branch: str = "",
    goal_commits: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Create an independent clean release candidate branch excluding unaccepted goals (U5-C4).

    Uses an isolated temporary `git worktree` rooted at `base_ref` and cherry-picks ONLY
    the commits belonging to accepted `target_goals`, leaving the caller's working tree
    untouched. The resulting `candidate_sha` MUST undergo full re-verification before
    passing `check_release_piggyback(..., candidate_reverified=True)`.
    """
    root = Path(repo_root)
    if not is_unified_state(root):
        return {
            "ok": False,
            "code": "UNIFIED_STATE_REQUIRED",
            "error_code": "UNIFIED_STATE_REQUIRED",
            "error": "Unified state (.agents/coordination.json) is required.",
        }

    norm_targets = _dedupe_str_list(target_goals)
    if not norm_targets:
        return {
            "ok": False,
            "code": "INVALID_TARGET_GOALS",
            "error_code": "INVALID_TARGET_GOALS",
            "error": "target_goals must contain at least one goal_id.",
        }

    coord = _ensure_coord_defaults(load_coordination(root))
    unaccepted_targets = [
        gid for gid in norm_targets if not _inspect_goal_acceptance(root, coord, gid)["is_accepted"]
    ]
    if unaccepted_targets:
        return {
            "ok": False,
            "code": "TARGET_GOAL_NOT_ACCEPTED",
            "error_code": "TARGET_GOAL_NOT_ACCEPTED",
            "unaccepted_goals": unaccepted_targets,
            "error": f"Cannot prepare clean candidate for unaccepted target goal(s): {unaccepted_targets}.",
        }

    commits_map = goal_commits if goal_commits is not None else (coord.get("goal_commits") or {})
    picked_commits: list[str] = []
    for gid in norm_targets:
        for sha in _dedupe_str_list(commits_map.get(gid)):
            if sha not in picked_commits:
                picked_commits.append(sha)

    if not picked_commits:
        # Auto-discover target goal commits from git log base_ref..HEAD
        non_target_gids = {
            g for g in coord["active_goals"] if g not in set(norm_targets)
        }
        revs = [
            r.strip()
            for r in _git_output(root, "rev-list", "--reverse", "--first-parent", f"{base_ref}..HEAD").splitlines()
            if r.strip()
        ]
        for rev in revs:
            c_files = [
                f.strip()
                for f in _git_output(root, "diff-tree", "--no-commit-id", "--name-only", "-r", rev).splitlines()
                if f.strip()
            ]
            subj = _git_output(root, "show", "-s", "--format=%s", rev).strip()
            touches_non_target = any(
                any(f.startswith(f"{GOALS_DIR_REL}/{ng}/") for ng in non_target_gids)
                for f in c_files
            ) or any(re.search(rf"\b{re.escape(ng)}\b", subj) for ng in non_target_gids)
            touches_target = any(
                any(f.startswith(f"{GOALS_DIR_REL}/{tg}/") for tg in norm_targets)
                for f in c_files
            ) or any(re.search(rf"\b{re.escape(tg)}\b", subj) for tg in norm_targets)
            if touches_target and not touches_non_target and rev not in picked_commits:
                picked_commits.append(rev)

    if not picked_commits:
        return {
            "ok": False,
            "code": "NO_GOAL_COMMITS",
            "error_code": "NO_GOAL_COMMITS",
            "target_goals": norm_targets,
            "error": f"No commits registered for target goal(s) {norm_targets}.",
        }

    target_set = set(norm_targets)
    excluded_goals = sorted(
        gid
        for gid in coord["active_goals"]
        if gid not in target_set
        and str(coord["active_goals"][gid].get("status") or "").strip().upper() != "ARCHIVED"
    )
    branch_name = str(candidate_branch or "").strip() or f"release/clean-{'-'.join(norm_targets)}"

    tmp_dir = Path(tempfile.mkdtemp(prefix="forge-clean-cand-"))
    wt_dir = tmp_dir / "wt"
    try:
        add_proc = subprocess.run(
            ["git", "-C", str(root), "worktree", "add", "--detach", str(wt_dir), base_ref],
            capture_output=True,
            text=True,
            check=False,
        )
        if add_proc.returncode != 0:
            return {
                "ok": False,
                "code": "WORKTREE_CREATE_FAILED",
                "error_code": "WORKTREE_CREATE_FAILED",
                "error": (add_proc.stderr or add_proc.stdout).strip(),
            }

        for sha in picked_commits:
            cp_proc = subprocess.run(
                ["git", "-C", str(wt_dir), "cherry-pick", sha],
                capture_output=True,
                text=True,
                check=False,
            )
            if cp_proc.returncode != 0:
                subprocess.run(
                    ["git", "-C", str(wt_dir), "cherry-pick", "--abort"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                return {
                    "ok": False,
                    "code": "CLEAN_CANDIDATE_CONFLICT",
                    "error_code": "CLEAN_CANDIDATE_CONFLICT",
                    "failed_commit": sha,
                    "error": f"Cherry-pick conflict for {sha}: {(cp_proc.stderr or cp_proc.stdout).strip()}",
                }

        rev_proc = subprocess.run(
            ["git", "-C", str(wt_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        new_sha = rev_proc.stdout.strip()
        branch_proc = subprocess.run(
            ["git", "-C", str(root), "branch", "-f", branch_name, new_sha],
            capture_output=True,
            text=True,
            check=False,
        )
        if branch_proc.returncode != 0:
            return {
                "ok": False,
                "code": "BRANCH_UPDATE_FAILED",
                "error_code": "BRANCH_UPDATE_FAILED",
                "error": (branch_proc.stderr or branch_proc.stdout).strip(),
            }
        return {
            "ok": True,
            "code": "CLEAN_CANDIDATE_PREPARED",
            "candidate_branch": branch_name,
            "candidate_sha": new_sha,
            "base_ref": base_ref,
            "included_goals": norm_targets,
            "excluded_goals": excluded_goals,
            "picked_commits": picked_commits,
            "requires_reverification": True,
        }
    finally:
        subprocess.run(
            ["git", "-C", str(root), "worktree", "remove", "--force", str(wt_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        shutil.rmtree(tmp_dir, ignore_errors=True)
