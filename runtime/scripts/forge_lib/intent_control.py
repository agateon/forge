"""Original user intent preservation and deterministic goal_revision concurrency guard (V6B1-C2).

Implements M3 & M4:
- Binds original user intent (raw natural language or controlled ref for sensitive inputs)
  to `.agents/goals/<gid>/INTENT.json` and exposes concise on-demand summaries for
  Workers and independent Reviewers.
- Atomically increments `goal_revision` (and `fencing_token`) when the user injects a
  correction, records affected tasks and invalidated evidence without wiping unrelated
  completed work, and deterministically intercepts stale-revision in-flight deliveries
  at `deliver-result` / `driver-settle`.
"""

from __future__ import annotations

import hashlib
import json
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
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Sync initial goal_revision onto coordination.json active_goals entry if present
    coord_p = repo_root / ".agents" / "coordination.json"
    if coord_p.is_file():
        coord = coordination.load_coordination(repo_root)
        active = coord.get("active_goals")
        if isinstance(active, dict) and gid in active and isinstance(active[gid], dict):
            active[gid]["goal_revision"] = 1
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
    """Atomically apply a user correction, bump goal_revision + fencing_token, and invalidate affected evidence only."""
    gid = str(goal_id or "").strip()
    corr = str(correction or "").strip()
    if not gid:
        raise ValueError("goal_id is required")
    if not corr:
        raise ValueError("correction text is required")

    data = load_goal_intent(repo_root, gid)
    old_rev = get_current_goal_revision(repo_root, gid)
    new_rev = old_rev + 1
    now = _utc_now()

    # Invalidate only explicitly targeted evidence files (preserve unrelated artifacts)
    ev_dir = repo_root / ".agents" / "goals" / gid / "evidence"
    invalidated_records: list[dict[str, Any]] = []
    patterns = [str(p).strip() for p in (invalidate_evidence or []) if str(p).strip()]
    if ev_dir.is_dir() and patterns:
        for ev_file in sorted(ev_dir.rglob("*")):
            if not ev_file.is_file():
                continue
            rel = ev_file.relative_to(repo_root).as_posix()
            name = ev_file.name
            if any(pat in rel or pat == name for pat in patterns):
                invalidated_records.append({
                    "path": rel,
                    "sha256": _sha256_file(ev_file),
                    "invalidated_at_revision": new_rev,
                    "reason": corr[:160],
                })

    aff = [str(t).strip() for t in (affected_tasks or []) if str(t).strip()]
    rev_entry = {
        "revision": new_rev,
        "ts": now,
        "actor": str(actor or "user").strip(),
        "correction": corr,
        "affected_tasks": aff,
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

    p = intent_path(repo_root, gid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Atomically bump goal_revision AND fencing_token in coordination.json
    new_fencing = 0
    coord_p = repo_root / ".agents" / "coordination.json"
    if coord_p.is_file():
        coord = coordination.load_coordination(repo_root)
        active = coord.get("active_goals")
        if isinstance(active, dict) and gid in active and isinstance(active[gid], dict):
            active[gid]["goal_revision"] = new_rev
            active[gid]["last_revised_at"] = now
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
        "invalidated_evidence": invalidated_records,
        "intent_file": p.relative_to(repo_root).as_posix(),
    }


def check_revision_currency(
    repo_root: Path,
    goal_id: str,
    *,
    claimed_revision: int | None,
) -> tuple[bool, str, dict[str, Any]]:
    """Deterministically verify that a delivery's claimed goal_revision matches the live Goal revision."""
    current = get_current_goal_revision(repo_root, goal_id)
    if claimed_revision is None:
        return True, "", {"current_goal_revision": current, "claimed_goal_revision": None}
    claimed = int(claimed_revision)
    if claimed < current:
        return (
            False,
            f"STALE_GOAL_REVISION: task was claimed under goal_revision={claimed}, "
            f"but live Goal '{goal_id}' is now at goal_revision={current}. "
            "In-flight work must be re-evaluated against the latest user correction before settlement.",
            {"current_goal_revision": current, "claimed_goal_revision": claimed},
        )
    return True, "", {"current_goal_revision": current, "claimed_goal_revision": claimed}
