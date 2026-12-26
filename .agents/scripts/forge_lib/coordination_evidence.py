"""Capability ensemble admission, evidence artifact verification, run handles, and adaptive circuit breaker."""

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
    if repo_root is not None and _COORD.is_unified_state(repo_root):
        coord_res = _COORD.load_coordination(repo_root).get("resources")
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
        if _COORD.is_unified_state(root):
            allowed_roots.append(_COORD.resolve_active_goal_dir(root) / "evidence")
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
                exp_cand = _COORD._git_output(root, "rev-parse", "HEAD").strip()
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
                ref_for_vid = exp_cand or _COORD._git_output(root, "rev-parse", "HEAD").strip()
                actual_vid = str(
                    _COORD.compute_repo_verification_input_digest(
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
        head_sha = _COORD._git_output(root, "rev-parse", "HEAD").strip()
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
        ref_for_vid = exp_cand or _COORD._git_output(root, "rev-parse", "HEAD").strip()
        actual_vid = str(
            _COORD.compute_repo_verification_input_digest(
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
