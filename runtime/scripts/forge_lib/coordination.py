"""Unified authoritative state, v0.4.8 -> v0.5 migration, six-tuple trusted identity,
and authority obligation-inheritance guards for Forge v0.5+.

100% project-agnostic, Python 3.11+ stdlib-only (zero third-party dependencies).
Implements docs/research/v0.5-unified-product-architecture.md (§3, §5.1, §5.2, §8.1).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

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

    if resolved_gid and cur_dir.is_dir():
        target_goal_dir = root / GOALS_DIR_REL / resolved_gid
        if target_goal_dir.exists():
            raise ValueError(
                f"TARGET_GOAL_DIR_EXISTS: {GOALS_DIR_REL}/{resolved_gid} already exists."
            )
        target_goal_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(cur_dir), str(target_goal_dir))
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
) -> str:
    """Compute the canonical SHA-256 `verification_input_digest` (§5.1).

    H(product_tree_digest, build_test_config_digest, trusted_controller_sha,
      obligation_and_contract_digest, dep_digests, env_fingerprint)
    """
    return _sha256_json({
        "product_tree_digest": str(product_tree_digest).strip(),
        "build_test_config_digest": str(build_test_config_digest).strip(),
        "trusted_controller_sha": str(trusted_controller_sha).strip(),
        "obligation_and_contract_digest": str(obligation_and_contract_digest).strip(),
        "dep_digests": _normalize_dep_digests(dep_digests),
        "env_fingerprint": str(env_fingerprint).strip(),
    })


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


def _git_output(repo_root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else ""


def compute_repo_verification_input_digest(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    task_id: str = "",
    trusted_controller_sha: str = "",
    env_fingerprint: str = "",
    dep_digests: dict[str, str] | list[str] | tuple[str, ...] | str | None = None,
    ref: str = "",
) -> dict[str, Any]:
    """Compute a repository's six-tuple `verification_input_digest` excluding coordination churn."""
    root = Path(repo_root)
    product_entries: list[str] = []
    config_entries: list[str] = []

    if ref:
        raw_tree = _git_output(root, "ls-tree", "-r", ref)
        for line in sorted(raw_tree.splitlines()):
            if "\t" not in line:
                continue
            meta, path = line.split("\t", 1)
            if path.startswith(".agents/"):
                continue
            product_entries.append(f"{meta}\t{path}")
            if Path(path).name in BUILD_TEST_CONFIG_FILENAMES:
                config_entries.append(f"{meta}\t{path}")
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
                if fp.name in BUILD_TEST_CONFIG_FILENAMES:
                    config_entries.append(entry)

    product_tree_digest = _sha256_json(product_entries)
    build_test_config_digest = _sha256_json(config_entries)

    goal_dir = resolve_active_goal_dir(root, goal_id=goal_id)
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

    ctrl_sha = str(trusted_controller_sha or "").strip() or _git_output(root, "rev-parse", "HEAD").strip()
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
    return {
        "schema_version": 1,
        "verification_input_digest": digest,
        "product_tree_digest": product_tree_digest,
        "build_test_config_digest": build_test_config_digest,
        "trusted_controller_sha": ctrl_sha,
        "obligation_and_contract_digest": obligation_and_contract_digest,
        "dep_digests": norm_deps,
        "env_fingerprint": env_fp,
        "goal_dir": resolve_active_goal_rel(root, goal_id=goal_id),
        "task_id": str(task_id or "").strip(),
    }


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
