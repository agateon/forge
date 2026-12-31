"""Original user intent preservation and fail-closed goal_revision concurrency guard (M3 + M4 / V6B1R1-C3).

Implements:
- Binds original user intent (raw natural language or controlled ref for sensitive inputs)
  to `.agents/goals/<gid>/INTENT.json` and exposes concise on-demand summaries for
  Workers and independent Reviewers.
- Atomically updates `coordination.json` (`goal_revision += 1`, `fencing_token += 1`,
  revokes in-flight active leases, records `invalidated_evidence`), `INTENT.json`,
  `TASKS.yaml` (reopens affected `DONE`/`IN_REVIEW`/`IN_PROGRESS` tasks back to `TODO`
  while preserving unaffected `DONE` tasks), and quarantines invalidated evidence files
  so stale receipts cannot satisfy `check --require-release` or verify-proof reuse.
- Fail-closed `check_revision_currency`: rejects stale (`<`), future (`>`), and missing
  (`None` when `require_explicit=True`) revisions.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import coordination


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def intent_path(repo_root: Path, goal_id: str) -> Path:
    return repo_root / ".agents" / "goals" / goal_id / "INTENT.json"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def record_original_intent(
    repo_root: Path,
    goal_id: str,
    *,
    raw_intent: str = "",
    controlled_ref: str = "",
    sensitive: bool = False,
    source_type: str = "natural_language",
    authorization_boundary: str = "",
    must_preserve: list[str] | None = None,
    delegated_decisions: list[str] | None = None,
) -> dict[str, Any]:
    """Persist original user intent for `goal_id` at revision 1 (never storing sensitive raw text in Git)."""
    gid = str(goal_id or "").strip()
    if not gid:
        raise ValueError("goal_id is required")

    stored_raw = "" if sensitive else str(raw_intent or "").strip()
    stored_ref = str(controlled_ref or "").strip()
    if sensitive and not stored_ref:
        digest = hashlib.sha256(str(raw_intent or "").encode("utf-8")).hexdigest()[:16]
        stored_ref = f"controlled-local-intent:sha256:{digest}"

    payload: dict[str, Any] = {
        "schema_version": 1,
        "goal_id": gid,
        "goal_revision": 1,
        "source_type": str(source_type or "natural_language").strip(),
        "sensitive": bool(sensitive),
        "original_intent": stored_raw,
        "controlled_ref": stored_ref,
        "authorization_boundary": str(authorization_boundary or "").strip(),
        "must_preserve": [str(x).strip() for x in (must_preserve or []) if str(x).strip()],
        "delegated_decisions": [str(x).strip() for x in (delegated_decisions or []) if str(x).strip()],
        "revisions": [],
        "invalidated_evidence": [],
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
    }
    p = intent_path(repo_root, gid)
    _atomic_write_text(p, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

    coord_p = repo_root / ".agents" / "coordination.json"
    if coord_p.is_file():
        coord = coordination.load_coordination(repo_root)
        active = coord.get("active_goals")
        if isinstance(active, dict) and gid in active and isinstance(active[gid], dict):
            active[gid]["goal_revision"] = 1
            if authorization_boundary:
                active[gid]["authorization_boundary"] = str(authorization_boundary).strip()
            coordination.save_coordination(repo_root, coord)
    return payload


def load_goal_intent(repo_root: Path, goal_id: str) -> dict[str, Any]:
    """Load INTENT.json for `goal_id`, falling back cleanly for legacy goals without INTENT.json."""
    gid = str(goal_id or "").strip()
    if not gid:
        return {}
    p = intent_path(repo_root, gid)
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {
        "schema_version": 1,
        "goal_id": gid,
        "goal_revision": get_current_goal_revision(repo_root, gid),
        "original_intent": "",
        "controlled_ref": "",
        "sensitive": False,
        "revisions": [],
        "invalidated_evidence": [],
    }


def get_current_goal_revision(repo_root: Path, goal_id: str) -> int:
    """Return authoritative current goal_revision (>= 1) from coordination.json and INTENT.json."""
    gid = str(goal_id or "").strip()
    if not gid:
        return 1
    rev = 1
    coord_p = repo_root / ".agents" / "coordination.json"
    if coord_p.is_file():
        try:
            coord = coordination.load_coordination(repo_root)
            entry = (coord.get("active_goals") or {}).get(gid)
            if isinstance(entry, dict):
                rev = max(rev, int(entry.get("goal_revision", 1) or 1))
        except Exception:
            pass
    p = intent_path(repo_root, gid)
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                rev = max(rev, int(data.get("goal_revision", 1) or 1))
        except Exception:
            pass
    return rev


def render_intent_brief(repo_root: Path, goal_id: str, *, max_chars: int = 700) -> str:
    """Render a compact on-demand brief of original user intent + latest correction for Workers/Reviewers."""
    data = load_goal_intent(repo_root, goal_id)
    if not data:
        return ""
    rev = int(data.get("goal_revision", 1) or 1)
    parts: list[str] = [f"rev={rev}"]
    raw = str(data.get("original_intent") or "").strip()
    ref = str(data.get("controlled_ref") or "").strip()
    if raw:
        parts.append(f"original={raw}")
    elif ref:
        parts.append(f"controlled_ref={ref}")
    auth = str(data.get("authorization_boundary") or "").strip()
    if auth:
        parts.append(f"auth={auth}")
    revs = data.get("revisions") or []
    if isinstance(revs, list) and revs:
        latest = revs[-1]
        if isinstance(latest, dict) and latest.get("correction"):
            parts.append(f"latest_correction(r{latest.get('revision', rev)})={latest['correction']}")
    if len(parts) <= 1:
        return ""
    text = " | ".join(parts)
    if len(text) > max_chars:
        text = text[: max_chars - 3].rstrip() + "..."
    return text


_INFER_STOPWORDS = {
    "the", "and", "for", "with", "from", "into", "that", "this", "mode", "turn",
    "use", "using", "add", "update", "change", "switch", "make", "set", "keep",
    "only", "also", "all", "new", "old", "now", "task", "goal", "file", "files",
    "to", "on", "in", "of", "at", "by", "as", "an", "or", "be", "is", "it",
}


def _extract_descriptive_tokens(text: str) -> set[str]:
    """Extract whole-word semantic tokens (ASCII >=2 non-stopword, or CJK >=2 chars)."""
    raw_words = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}", text.lower())
    out: set[str] = set()
    for w in raw_words:
        if w in _INFER_STOPWORDS:
            continue
        if len(w) >= 2:
            out.add(w)
    return out


def _infer_affected_tasks_from_yaml(tasks_text: str, correction: str) -> list[str]:
    """Deterministically infer affected non-meta task IDs from natural-language correction text."""
    blocks = re.split(r"(?m)(?=^\s*-\s+id:\s*)", tasks_text)
    corr_tokens = _extract_descriptive_tokens(correction)
    matched: list[str] = []
    non_done: list[str] = []
    all_feature: list[str] = []
    _desc_keys = {"title", "context_files", "write_scope", "bdd_criteria", "notes", "description"}
    for blk in blocks:
        m_id = re.search(r"^\s*-\s+id:\s*([A-Za-z0-9_-]+)", blk, re.MULTILINE)
        if not m_id:
            continue
        tid = m_id.group(1).strip()
        if tid in {"T000", "T001", "T998", "T999"}:
            continue
        all_feature.append(tid)
        m_st = re.search(r"^\s*status:\s*([A-Z_]+)", blk, re.MULTILINE)
        st = m_st.group(1).strip() if m_st else "TODO"
        if st not in {"DONE", "DEFERRED"}:
            non_done.append(tid)
        desc_parts: list[str] = []
        active_key = ""
        for line in blk.splitlines():
            m_kv = re.match(r"^\s*(?:-\s+)?([a-zA-Z0-9_]+):\s*(.*)$", line)
            if m_kv:
                active_key = m_kv.group(1).strip().lower()
                val = m_kv.group(2).strip()
                if active_key in _desc_keys and val:
                    desc_parts.append(val)
            elif active_key in _desc_keys:
                stripped = line.strip().lstrip("-").strip()
                if stripped:
                    desc_parts.append(stripped)
        task_tokens = _extract_descriptive_tokens(" ".join(desc_parts))
        if corr_tokens and (corr_tokens & task_tokens):
            matched.append(tid)
    if matched:
        return matched
    if non_done:
        return non_done
    return all_feature[-1:] if all_feature else []


def _reopen_tasks_in_yaml(tasks_text: str, target_ids: set[str]) -> tuple[str, list[str]]:
    """Reopen target tasks (and T998/T999 if previously DONE) back to TODO while preserving unaffected tasks."""
    if not target_ids:
        return tasks_text, []
    reopen_set = set(target_ids) | {"T998", "T999"}
    blocks = re.split(r"(?m)(?=^\s*-\s+id:\s*)", tasks_text)
    reopened: list[str] = []
    out_blocks: list[str] = []
    for blk in blocks:
        m_id = re.search(r"^\s*-\s+id:\s*([A-Za-z0-9_-]+)", blk, re.MULTILINE)
        if not m_id:
            out_blocks.append(blk)
            continue
        tid = m_id.group(1).strip()
        if tid in reopen_set:
            m_st = re.search(r"^(\s*status:\s*)(DONE|IN_REVIEW|IN_PROGRESS)\b", blk, re.MULTILINE)
            if m_st:
                blk = re.sub(
                    r"^(\s*status:\s*)(DONE|IN_REVIEW|IN_PROGRESS)\b",
                    r"\1TODO",
                    blk,
                    count=1,
                    flags=re.MULTILINE,
                )
                reopened.append(tid)
        out_blocks.append(blk)
    return "".join(out_blocks), reopened


def revise_goal_intent(
    repo_root: Path,
    goal_id: str,
    *,
    correction: str,
    actor: str = "user",
    affected_tasks: list[str] | None = None,
    invalidate_evidence: list[str] | None = None,
    authorization_change: str = "",
) -> dict[str, Any]:
    """Atomically apply a user correction: bump revision+fencing, revoke leases, reopen affected tasks, invalidate evidence."""
    gid = str(goal_id or "").strip()
    corr = str(correction or "").strip()
    if not gid:
        raise ValueError("goal_id is required")
    if not corr:
        raise ValueError("correction text is required")

    goal_dir = repo_root / ".agents" / "goals" / gid
    p_intent = intent_path(repo_root, gid)
    coord_p = repo_root / ".agents" / "coordination.json"
    tasks_p = goal_dir / "TASKS.yaml"

    # Snapshot all authoritative files for atomic rollback on failure
    snap_intent = p_intent.read_bytes() if p_intent.is_file() else None
    snap_coord = coord_p.read_bytes() if coord_p.is_file() else None
    snap_tasks = tasks_p.read_bytes() if tasks_p.is_file() else None
    moved_evidence: list[tuple[Path, Path]] = []

    try:
        data = load_goal_intent(repo_root, gid)
        old_rev = get_current_goal_revision(repo_root, gid)
        new_rev = old_rev + 1
        now = _utc_now()

        # Resolve affected tasks (explicit OR inferred from natural-language correction)
        aff = [str(t).strip() for t in (affected_tasks or []) if str(t).strip()]
        tasks_text = tasks_p.read_text(encoding="utf-8") if tasks_p.is_file() else ""
        if not aff and tasks_text:
            aff = _infer_affected_tasks_from_yaml(tasks_text, corr)

        # Reopen affected tasks in TASKS.yaml (preserving unaffected DONE tasks)
        reopened_tasks: list[str] = []
        if tasks_p.is_file() and aff:
            new_tasks_text, reopened_tasks = _reopen_tasks_in_yaml(tasks_text, set(aff))
            if new_tasks_text != tasks_text:
                _atomic_write_text(tasks_p, new_tasks_text)

        # Build evidence invalidation patterns: explicit patterns + verify-<tid>.json for affected/reopened tasks
        patterns = [str(p).strip() for p in (invalidate_evidence or []) if str(p).strip()]
        for tid in sorted(set(aff) | set(reopened_tasks)):
            vname = f"verify-{tid}.json"
            if vname not in patterns:
                patterns.append(vname)

        ev_dir = goal_dir / "evidence"
        quarantine_dir = ev_dir / ".invalidated"
        invalidated_records: list[dict[str, Any]] = []
        if ev_dir.is_dir() and patterns:
            for ev_file in sorted(ev_dir.rglob("*")):
                if not ev_file.is_file():
                    continue
                if ".invalidated" in ev_file.relative_to(ev_dir).parts:
                    continue
                rel = ev_file.relative_to(repo_root).as_posix()
                name = ev_file.name
                if any(pat in rel or pat == name for pat in patterns):
                    digest = _sha256_file(ev_file)
                    quarantine_dir.mkdir(parents=True, exist_ok=True)
                    dest = quarantine_dir / f"{name}.rev{new_rev}"
                    ev_file.replace(dest)
                    moved_evidence.append((dest, ev_file))
                    invalidated_records.append(
                        {
                            "path": rel,
                            "sha256": digest,
                            "quarantined_path": dest.relative_to(repo_root).as_posix(),
                            "invalidated_at_revision": new_rev,
                            "reason": corr[:160],
                        }
                    )

        rev_entry = {
            "revision": new_rev,
            "ts": now,
            "actor": str(actor or "user").strip(),
            "correction": corr,
            "affected_tasks": aff,
            "reopened_tasks": reopened_tasks,
            "invalidated_evidence": [r["path"] for r in invalidated_records],
            "authorization_change": str(authorization_change or "").strip(),
        }

        data["goal_id"] = gid
        data["goal_revision"] = new_rev
        data.setdefault("revisions", []).append(rev_entry)
        data.setdefault("invalidated_evidence", []).extend(invalidated_records)
        if authorization_change:
            data["authorization_boundary"] = str(authorization_change).strip()
        data["updated_at"] = now

        _atomic_write_text(p_intent, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

        # Atomically update coordination.json: bump goal_revision & fencing_token, revoke in-flight leases, record invalidations
        new_fencing = 0
        revoked_leases: list[str] = []
        if coord_p.is_file():
            coord = coordination.load_coordination(repo_root)
            active = coord.get("active_goals")
            if isinstance(active, dict) and gid in active and isinstance(active[gid], dict):
                active[gid]["goal_revision"] = new_rev
                active[gid]["last_revised_at"] = now
                if authorization_change:
                    active[gid]["authorization_boundary"] = str(authorization_change).strip()
                inv_list = active[gid].setdefault("invalidated_evidence", [])
                if isinstance(inv_list, list):
                    inv_list.extend(invalidated_records)
            for uk, lv in list((coord.get("leases") or {}).items()):
                if not isinstance(lv, dict):
                    continue
                lgid = str(lv.get("goal_id") or (uk.split("/", 1)[0] if "/" in uk else "")).strip()
                if lgid == gid and str(lv.get("state", "ACTIVE")).strip().upper() in {"ACTIVE", "LOCKED", "RELEASING"}:
                    lv["state"] = "REVOKED"
                    lv["revoked_at"] = now
                    lv["revoke_reason"] = f"goal_revised_to_rev_{new_rev}"
                    revoked_leases.append(uk)
            new_fencing = int(coord.get("fencing_token", 0) or 0) + 1
            coord["fencing_token"] = new_fencing
            coordination.save_coordination(repo_root, coord)

        return {
            "ok": True,
            "goal_id": gid,
            "previous_revision": old_rev,
            "goal_revision": new_rev,
            "fencing_token": new_fencing,
            "affected_tasks": aff,
            "reopened_tasks": reopened_tasks,
            "revoked_leases": revoked_leases,
            "invalidated_evidence": invalidated_records,
            "intent_file": p_intent.relative_to(repo_root).as_posix(),
        }
    except Exception:
        # Roll back all files and quarantined evidence on any failure
        for dest, orig in reversed(moved_evidence):
            if dest.is_file() and not orig.exists():
                dest.replace(orig)
        if snap_tasks is not None:
            tasks_p.write_bytes(snap_tasks)
        if snap_intent is not None:
            p_intent.write_bytes(snap_intent)
        elif p_intent.exists():
            p_intent.unlink(missing_ok=True)
        if snap_coord is not None:
            coord_p.write_bytes(snap_coord)
        raise


def check_revision_currency(
    repo_root: Path,
    goal_id: str,
    *,
    claimed_revision: int | None,
    require_explicit: bool = True,
) -> tuple[bool, str, dict[str, Any]]:
    """Fail-closed verification that claimed_revision strictly matches the live Goal revision."""
    current = get_current_goal_revision(repo_root, goal_id)
    if claimed_revision is None:
        if require_explicit:
            return (
                False,
                f"MISSING_GOAL_REVISION: delivery omitted goal_revision while live Goal '{goal_id}' "
                f"is at goal_revision={current}. Claims under v0.6+ require explicit program-bound revision.",
                {"current_goal_revision": current, "claimed_goal_revision": None, "error_code": "MISSING_GOAL_REVISION"},
            )
        return True, "", {"current_goal_revision": current, "claimed_goal_revision": None}

    if isinstance(claimed_revision, bool):
        return (
            False,
            f"INVALID_GOAL_REVISION: non-integer goal_revision={claimed_revision!r} for Goal '{goal_id}'.",
            {"current_goal_revision": current, "claimed_goal_revision": claimed_revision, "error_code": "INVALID_GOAL_REVISION"},
        )
    claimed = int(claimed_revision)
    if claimed < current:
        return (
            False,
            f"STALE_GOAL_REVISION: task was claimed under goal_revision={claimed}, "
            f"but live Goal '{goal_id}' is now at goal_revision={current}. "
            "In-flight work must be re-evaluated against the latest user correction before settlement.",
            {"current_goal_revision": current, "claimed_goal_revision": claimed, "error_code": "STALE_GOAL_REVISION"},
        )
    if claimed > current:
        return (
            False,
            f"FUTURE_GOAL_REVISION: claimed goal_revision={claimed} exceeds live Goal '{goal_id}' "
            f"revision={current}. Forged or out-of-band future revisions are rejected.",
            {"current_goal_revision": current, "claimed_goal_revision": claimed, "error_code": "FUTURE_GOAL_REVISION"},
        )
    return True, "", {"current_goal_revision": current, "claimed_goal_revision": claimed}


def check_invalidated_evidence(
    repo_root: Path,
    goal_id: str,
    *,
    artifact_rel: str,
    artifact_sha256: str = "",
) -> tuple[bool, str]:
    """Return (False, reason) if artifact_sha256 matches an invalidated evidence digest for goal_id."""
    gid = str(goal_id or "").strip()
    if not gid:
        return True, ""
    records: list[dict[str, Any]] = []
    coord_p = repo_root / ".agents" / "coordination.json"
    if coord_p.is_file():
        try:
            coord = coordination.load_coordination(repo_root)
            entry = (coord.get("active_goals") or {}).get(gid)
            if isinstance(entry, dict) and isinstance(entry.get("invalidated_evidence"), list):
                records.extend(r for r in entry["invalidated_evidence"] if isinstance(r, dict))
        except Exception:
            pass
    intent_data = load_goal_intent(repo_root, gid)
    if isinstance(intent_data.get("invalidated_evidence"), list):
        records.extend(r for r in intent_data["invalidated_evidence"] if isinstance(r, dict))

    norm_rel = str(artifact_rel or "").replace("\\", "/").strip()
    norm_sha = str(artifact_sha256 or "").strip().lower()
    for rec in records:
        rec_sha = str(rec.get("sha256") or "").strip().lower()
        rec_path = str(rec.get("path") or "").replace("\\", "/").strip()
        rev = rec.get("invalidated_at_revision")
        if norm_sha and rec_sha and norm_sha == rec_sha:
            return (
                False,
                f"INVALIDATED_EVIDENCE: artifact '{norm_rel}' (sha256={norm_sha[:12]}) "
                f"was invalidated at goal_revision={rev} and cannot be used for release acceptance.",
            )
        if not norm_sha and norm_rel and rec_path and norm_rel == rec_path:
            return (
                False,
                f"INVALIDATED_EVIDENCE: artifact '{norm_rel}' was invalidated at goal_revision={rev}.",
            )
    return True, ""
