"""Unified state constants, v0.4.8->v0.5 migration, trusted identity, and verification input digests."""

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

if __package__:
    from . import state_store
else:
    import importlib.util as _importlib_util
    from pathlib import Path as _Path

    def _load_sibling(_name: str):
        _p = _Path(__file__).resolve().with_name(f'{_name}.py')
        _spec = _importlib_util.spec_from_file_location(f'forge_lib_{_name}', _p)
        if _spec is None or _spec.loader is None:
            raise ImportError(f'Unable to load {_name} from {_p}')
        _mod = _importlib_util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod

    state_store = _load_sibling('state_store')

_COORD: Any = None


def bind_facade(facade: Any) -> None:
    global _COORD
    _COORD = facade


def _f(name: str) -> Any:
    if _COORD is None:
        raise RuntimeError(f"{__name__} facade not bound before accessing {name}")
    return getattr(_COORD, name)


COORDINATION_REL = state_store.COORDINATION_REL

GOALS_DIR_REL = state_store.GOALS_DIR_REL

LEGACY_CURRENT_REL = state_store.LEGACY_CURRENT_REL

LEGACY_LOCK_REL = state_store.LEGACY_LOCK_REL

AUTHORITATIVE_GOAL_FILENAMES = state_store.AUTHORITATIVE_GOAL_FILENAMES

UNIFIED_GOAL_AUTHORITATIVE_RE = state_store.UNIFIED_GOAL_AUTHORITATIVE_RE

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

# contract: V518-C1
_BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico",
    ".pdf", ".zip", ".gz", ".tar", ".whl", ".pyc", ".so", ".dll", ".exe",
})

def normalize_lf_bytes(data: bytes, *, path: str | Path | None = None) -> bytes:
    """Normalize CRLF/CR line endings to LF for non-binary content."""
    if path is not None and Path(path).suffix.lower() in _BINARY_EXTENSIONS:
        return data
    if b"\x00" in data:
        return data
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")

def normalize_lf_text(text: str) -> str:
    """Normalize CRLF/CR line endings to LF in text strings."""
    return text.replace("\r\n", "\n").replace("\r", "\n")

def _normalize_rel_path(rel_path: str) -> str:
    norm = str(rel_path or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.rstrip("/")

is_unified_state = state_store.is_unified_state

load_coordination = state_store.load_coordination

resolve_active_goal_dir = state_store.resolve_goal_dir

resolve_active_goal_rel = state_store.resolve_goal_rel

is_authoritative_state_path = state_store.is_authoritative_state_path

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
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else ""


def _resolve_goal_rel_at_ref(repo_root: Path, ref: str, goal_id: str | None = None) -> str:
    """Resolve the active Goal directory layout as it existed at `ref`.

    Verification receipts are bound to the layout of the candidate commit in
    which they were produced (legacy `.agents/current` or unified
    `.agents/goals/<gid>`).  Reading the layout from the current worktree
    breaks cross-layout `verify-history`, where the worktree may already be
    migrated or rolled back relative to the audited commit.
    """
    coord_exists = subprocess.run(
        ["git", "-C", str(repo_root), "cat-file", "-e", f"{ref}:{COORDINATION_REL}"],
        capture_output=True,
        check=False,
    ).returncode == 0
    if not coord_exists:
        return LEGACY_CURRENT_REL
    coordination_raw = _git_output(repo_root, "show", f"{ref}:{COORDINATION_REL}")
    coord: dict[str, Any] = {}
    if coordination_raw:
        try:
            loaded = json.loads(coordination_raw)
            if isinstance(loaded, dict):
                coord = loaded
        except ValueError:
            coord = {}
    active_goals = coord.get("active_goals")
    active_goals = active_goals if isinstance(active_goals, dict) else {}

    def _goal_entry_rel(gid: str) -> str:
        entry = active_goals.get(gid)
        if isinstance(entry, dict) and entry.get("goal_dir"):
            normalized = _normalize_rel_path(str(entry["goal_dir"]))
            if (
                normalized
                and not normalized.startswith("/")
                and ".." not in normalized.split("/")
            ):
                return normalized
        return f"{GOALS_DIR_REL}/{gid}"

    explicit_gid = str(goal_id or "").strip()
    if explicit_gid:
        return _goal_entry_rel(explicit_gid)
    current_gids = [
        str(gid).strip()
        for gid, entry in sorted(active_goals.items())
        if isinstance(entry, dict)
        and str(entry.get("status", "")).strip().upper() in {"ACTIVE", "ACCEPTED", "COMPLETED"}
    ]
    if len(current_gids) == 1:
        return _goal_entry_rel(current_gids[0])
    return GOALS_DIR_REL

_CONTROLLER_TREE_EXACT = frozenset({
    ".agents/PROTOCOL.md",
    ".agents/RELEASE-ACCEPTANCE.md",
    ".agents/controller-version.json",
})

def _excluded_product_prefixes(repo_root: Path) -> tuple[str, ...]:
    """Return normalized prefixes excluded from product tree digests (mirrors auto_exec)."""
    prefixes: list[str] = [".agents", ".tmp"]
    cfg_path = repo_root / ".agents" / "config.json"
    if cfg_path.is_file():
        try:
            raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw_cfg, dict):
                paths_cfg = raw_cfg.get("paths")
                custom = (
                    (paths_cfg.get("local_tmp_dir") if isinstance(paths_cfg, dict) else None)
                    or raw_cfg.get("local_tmp_dir")
                )
                if isinstance(custom, str):
                    raw_custom = custom.strip().replace("\\", "/")
                    if raw_custom and not raw_custom.startswith("/") and not re.match(r"^[A-Za-z]:", raw_custom):
                        norm = re.sub(r"^(?:\./)+", "", raw_custom).rstrip("/")
                        parts = [seg for seg in norm.split("/") if seg]
                        if (
                            norm
                            and norm not in {".", ".git"}
                            and ".." not in parts
                            and parts[0] != ".git"
                            and norm not in prefixes
                        ):
                            prefixes.append(norm)
        except (OSError, ValueError):
            pass
    return tuple(prefixes)


def _is_excluded_product_path(rel: str, prefixes: tuple[str, ...]) -> bool:
    norm = re.sub(r"^(?:\./)+", "", rel.replace("\\", "/"))
    for prefix in prefixes:
        if norm == prefix or norm.startswith(prefix + "/"):
            return True
    return False


def _normalized_content_hash(data: bytes, rel: str) -> str:
    return hashlib.sha256(normalize_lf_bytes(data, path=rel)).hexdigest()


def _product_file_hashes(repo_root: Path, ref: str = "") -> dict[str, str]:
    """Content-addressed non-.agents product file hashes, identical for worktree and commit refs."""
    root = Path(repo_root)
    prefixes = _excluded_product_prefixes(root)
    raw_ref = str(ref or "").strip()
    out: dict[str, str] = {}
    if raw_ref and raw_ref.upper() != "WORKTREE":
        ls = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "-z", raw_ref],
            capture_output=True,
            check=False,
        )
        if ls.returncode != 0:
            return out
        entries: list[tuple[str, str, str]] = []
        for raw in ls.stdout.split(b"\0"):
            if not raw or b"\t" not in raw:
                continue
            meta_raw, path_raw = raw.split(b"\t", 1)
            meta = meta_raw.decode("ascii", errors="replace").split(" ")
            if len(meta) != 3 or meta[1] != "blob":
                continue
            rel = os.fsdecode(path_raw).replace("\\", "/")
            if _is_excluded_product_path(rel, prefixes):
                continue
            entries.append((rel, meta[2], meta[0]))
        entries.sort(key=lambda item: item[0])
        if not entries:
            return out
        batch_in = ("\n".join(sha for _, sha, _ in entries) + "\n").encode("ascii")
        cat = subprocess.run(
            ["git", "-C", str(root), "cat-file", "--batch"],
            input=batch_in,
            capture_output=True,
            check=False,
        )
        if cat.returncode != 0:
            return out
        buf = cat.stdout
        pos = 0
        for rel, _sha, mode in entries:
            nl = buf.find(b"\n", pos)
            if nl == -1:
                break
            header = buf[pos:nl].decode("ascii", errors="replace").split(" ")
            pos = nl + 1
            if len(header) != 3 or header[1] == "missing":
                break
            size = int(header[2])
            content = buf[pos : pos + size]
            pos += size + 1
            if mode == "120000":
                out[rel] = hashlib.sha256(content).hexdigest()
            else:
                out[rel] = _normalized_content_hash(content, rel)
        return out

    paths: set[str] = set()
    for args in (("ls-files", "-z"), ("ls-files", "--others", "--exclude-standard", "-z")):
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            for raw in proc.stdout.split(b"\0"):
                if not raw:
                    continue
                rel = os.fsdecode(raw).replace("\\", "/")
                if not _is_excluded_product_path(rel, prefixes):
                    paths.add(rel)
    for rel in sorted(paths):
        fp = root / rel
        if fp.is_symlink():
            try:
                out[rel] = hashlib.sha256(os.readlink(fp).encode("utf-8")).hexdigest()
            except OSError:
                continue
        elif fp.is_file():
            try:
                out[rel] = _normalized_content_hash(fp.read_bytes(), rel)
            except OSError:
                continue
    return out


def _canonical_product_tree_digest(repo_root: Path, ref: str = "") -> str:
    """Use the canonical auto_exec product-tree digest (content-addressed across worktree/ref)."""
    raw_ref = str(ref or "").strip()
    ref_arg = raw_ref if raw_ref and raw_ref.upper() != "WORKTREE" else None
    try:
        from . import auto_exec as _auto_exec
    except Exception:
        import importlib.util as _importlib_util
        import sys as _sys

        mod_name = "forge_lib_auto_exec"
        _auto_exec = _sys.modules.get(mod_name)
        if _auto_exec is None:
            spec = _importlib_util.spec_from_file_location(
                mod_name, Path(__file__).resolve().with_name("auto_exec.py")
            )
            if spec is None or spec.loader is None:
                raise
            _auto_exec = _importlib_util.module_from_spec(spec)
            _sys.modules[mod_name] = _auto_exec
            spec.loader.exec_module(_auto_exec)
    return _auto_exec.compute_product_tree_digest(repo_root, ref=ref_arg)


def _controller_content_digest(repo_root: Path, ref: str = "") -> str:
    """Content-addressed controller asset digest, identical for worktree and commit refs."""
    root = Path(repo_root)
    raw_ref = str(ref or "").strip()
    entries: list[str] = []
    if raw_ref and raw_ref.upper() != "WORKTREE":
        ls = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "-z", raw_ref],
            capture_output=True,
            check=False,
        )
        if ls.returncode != 0:
            return "controller-none"
        selected: list[tuple[str, str, str]] = []
        for raw in ls.stdout.split(b"\0"):
            if not raw or b"\t" not in raw:
                continue
            meta_raw, path_raw = raw.split(b"\t", 1)
            meta = meta_raw.decode("ascii", errors="replace").split(" ")
            if len(meta) != 3 or meta[1] != "blob":
                continue
            rel = os.fsdecode(path_raw).replace("\\", "/")
            if "__pycache__" in rel.split("/"):
                continue
            if rel in _CONTROLLER_TREE_EXACT or rel.startswith(".agents/scripts/"):
                selected.append((rel, meta[2], meta[0]))
        selected.sort(key=lambda item: item[0])
        if not selected:
            return "controller-none"
        batch_in = ("\n".join(sha for _, sha, _ in selected) + "\n").encode("ascii")
        cat = subprocess.run(
            ["git", "-C", str(root), "cat-file", "--batch"],
            input=batch_in,
            capture_output=True,
            check=False,
        )
        if cat.returncode != 0:
            return "controller-none"
        buf = cat.stdout
        pos = 0
        for rel, _sha, _mode in selected:
            nl = buf.find(b"\n", pos)
            if nl == -1:
                break
            header = buf[pos:nl].decode("ascii", errors="replace").split(" ")
            pos = nl + 1
            if len(header) != 3 or header[1] == "missing":
                break
            size = int(header[2])
            content = buf[pos : pos + size]
            pos += size + 1
            entries.append(f"{rel}:{_normalized_content_hash(content, rel)}")
    else:
        paths: list[Path] = []
        for rel in _CONTROLLER_TREE_EXACT:
            fp = root / rel
            if fp.is_file():
                paths.append(fp)
        scripts_dir = root / ".agents" / "scripts"
        if scripts_dir.is_dir():
            paths.extend(
                p for p in scripts_dir.rglob("*") if p.is_file() and "__pycache__" not in p.parts
            )
        seen: set[str] = set()
        for fp in sorted(paths, key=lambda p: p.relative_to(root).as_posix()):
            rel = fp.relative_to(root).as_posix()
            if rel in seen:
                continue
            seen.add(rel)
            try:
                entries.append(f"{rel}:{_normalized_content_hash(fp.read_bytes(), rel)}")
            except OSError:
                continue
    if not entries:
        return "controller-none"
    return _sha256_json(sorted(entries))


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

    Product/config/controller/obligation inputs are content-addressed so the same
    tree yields the identical digest from a worktree and from a Git commit ref.
    When `scope_paths` is provided, also computes a scoped digest restricted to
    `scope_paths` plus `shared_contract_paths` (defaulting to
    `DEFAULT_SHARED_CONTRACT_PATHS`).
    """
    root = Path(repo_root)
    raw_ref = str(ref or "").strip()
    effective_ref = raw_ref if raw_ref and raw_ref.upper() != "WORKTREE" else ""
    product_hashes = _product_file_hashes(root, effective_ref)
    product_tree_digest = _canonical_product_tree_digest(root, effective_ref)
    config_entries = [
        f"{path}:{digest}"
        for path, digest in sorted(product_hashes.items())
        if Path(path).name in BUILD_TEST_CONFIG_FILENAMES
    ]
    build_test_config_digest = _sha256_json(config_entries)

    if effective_ref:
        goal_rel = _resolve_goal_rel_at_ref(root, effective_ref, goal_id=goal_id)
        goal_dir = root / goal_rel
        goal_md_text = _git_output(root, "show", f"{effective_ref}:{goal_rel}/GOAL.md")
        acceptance_text = _git_output(root, "show", f"{effective_ref}:{goal_rel}/ACCEPTANCE.json")
    else:
        goal_dir = resolve_active_goal_dir(root, goal_id=goal_id)
        goal_rel = resolve_active_goal_rel(root, goal_id=goal_id)
        goal_md_text = (goal_dir / "GOAL.md").read_text(encoding="utf-8") if (goal_dir / "GOAL.md").is_file() else ""
        acceptance_text = (
            (goal_dir / "ACCEPTANCE.json").read_text(encoding="utf-8")
            if (goal_dir / "ACCEPTANCE.json").is_file()
            else ""
        )
    obligation_and_contract_digest = _sha256_json({
        "goal_id": goal_id or goal_dir.name,
        "task_id": str(task_id or "").strip(),
        "goal_md_sha256": hashlib.sha256(normalize_lf_text(goal_md_text).encode("utf-8")).hexdigest(),
        "acceptance_sha256": hashlib.sha256(normalize_lf_text(acceptance_text).encode("utf-8")).hexdigest(),
    })

    ctrl_sha = str(trusted_controller_sha or "").strip()
    if not ctrl_sha:
        ctrl_sha = _controller_content_digest(root, effective_ref)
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

    if scope_paths is not None or shared_contract_paths is not None:
        norm_scope = sorted(
            {_normalize_rel_path(str(p)) for p in (scope_paths or []) if _normalize_rel_path(str(p))}
        )
        eff_shared = (
            list(shared_contract_paths)
            if shared_contract_paths is not None
            else list(DEFAULT_SHARED_CONTRACT_PATHS)
        )
        norm_shared = sorted(
            {_normalize_rel_path(str(p)) for p in eff_shared if _normalize_rel_path(str(p))}
        )
        scoped_entries = [
            f"{path}:{digest}"
            for path, digest in sorted(product_hashes.items())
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
