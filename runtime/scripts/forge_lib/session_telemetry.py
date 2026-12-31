"""Automatic main/child session telemetry for Forge v0.6.0-beta.1 (V6B1-C4: M6).

Appends normalized JSONL records to `.agents/goals/<gid>/telemetry.jsonl` covering:
`run_id`, `goal_id`, `task_id`, `role`, `session_kind` (`main`|`child`), `session_id`,
`harness`, `model`, `provider`, `failure_type`, `elapsed_ms`, `settle_status`,
`tokens_input`, `tokens_output`, `tokens_total`, and `cost`.

Any metric not emitted by the underlying harness is explicitly recorded as `"UNKNOWN"`
rather than fabricated or guessed.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

UNKNOWN = "UNKNOWN"


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def telemetry_path(repo_root: Path, goal_id: str) -> Path:
    return repo_root / ".agents" / "goals" / goal_id / "telemetry.jsonl"


def _clean_str_or_unknown(val: Any) -> str:
    s = str(val or "").strip()
    return s if s else UNKNOWN


def _clean_num_or_unknown(val: Any) -> int | float | str:
    if val is None or val == "" or val == UNKNOWN:
        return UNKNOWN
    if isinstance(val, bool):
        return UNKNOWN
    if isinstance(val, (int, float)):
        return val
    try:
        f = float(str(val).strip())
        return int(f) if f.is_integer() else f
    except ValueError:
        return UNKNOWN


def parse_harness_usage(raw_output: str) -> dict[str, Any]:
    """Extract real token/cost/session metadata from JSONL harness output (e.g. opencode --format json).

    Missing fields are explicitly returned as `"UNKNOWN"`.
    """
    session_id: str = UNKNOWN
    model: str = UNKNOWN
    provider: str = UNKNOWN
    tokens_in = 0
    tokens_out = 0
    tokens_total = 0
    has_in = False
    has_out = False
    has_total = False
    cost_sum = 0.0
    has_cost = False

    for line in (raw_output or "").splitlines():
        s = line.strip()
        if not s or not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue

        sid = obj.get("sessionID") or obj.get("session_id")
        if sid and session_id == UNKNOWN:
            session_id = str(sid).strip()

        part = obj.get("part") if isinstance(obj.get("part"), dict) else obj
        if isinstance(part, dict):
            if part.get("model") and model == UNKNOWN:
                model = str(part["model"]).strip()
            if part.get("provider") and provider == UNKNOWN:
                provider = str(part["provider"]).strip()
            tok = part.get("tokens")
            if isinstance(tok, dict):
                ti = tok.get("input")
                to = tok.get("output")
                tt = tok.get("total")
                if isinstance(ti, (int, float)) and not isinstance(ti, bool):
                    has_in = True
                    tokens_in += int(ti)
                if isinstance(to, (int, float)) and not isinstance(to, bool):
                    has_out = True
                    tokens_out += int(to)
                if isinstance(tt, (int, float)) and not isinstance(tt, bool):
                    has_total = True
                    tokens_total += int(tt)
                elif has_in and has_out:
                    has_total = True
                    tokens_total = tokens_in + tokens_out
            c = part.get("cost")
            if isinstance(c, (int, float)) and not isinstance(c, bool):
                has_cost = True
                cost_sum += float(c)

    return {
        "session_id": session_id,
        "model": model,
        "provider": provider,
        "tokens_input": tokens_in if has_in else UNKNOWN,
        "tokens_output": tokens_out if has_out else UNKNOWN,
        "tokens_total": tokens_total if has_total else UNKNOWN,
        "cost": round(cost_sum, 6) if has_cost else UNKNOWN,
    }


def record_session_telemetry(
    repo_root: Path,
    *,
    goal_id: str,
    harness: str,
    elapsed_ms: int,
    settle_status: str,
    run_id: str = "",
    task_id: str = "",
    role: str = "worker",
    session_kind: str = "child",
    session_id: str = "",
    model: str = "",
    provider: str = "",
    failure_type: str = "NONE",
    tokens_input: Any = UNKNOWN,
    tokens_output: Any = UNKNOWN,
    tokens_total: Any = UNKNOWN,
    cost: Any = UNKNOWN,
    raw_harness_output: str = "",
) -> dict[str, Any]:
    """Append one normalized telemetry event to `.agents/goals/<gid>/telemetry.jsonl`."""
    gid = str(goal_id or "").strip()
    if not gid:
        raise ValueError("goal_id is required")

    parsed = parse_harness_usage(raw_harness_output) if raw_harness_output else {}
    kind = "main" if str(session_kind).strip().lower() == "main" else "child"

    record: dict[str, Any] = {
        "schema_version": 1,
        "ts": _utc_now(),
        "run_id": str(run_id or "").strip() or f"run-{uuid.uuid4().hex[:10]}",
        "goal_id": gid,
        "task_id": str(task_id or "").strip() or UNKNOWN,
        "role": str(role or "worker").strip(),
        "session_kind": kind,
        "session_id": _clean_str_or_unknown(session_id or parsed.get("session_id")),
        "harness": _clean_str_or_unknown(harness),
        "model": _clean_str_or_unknown(model or parsed.get("model")),
        "provider": _clean_str_or_unknown(provider or parsed.get("provider")),
        "failure_type": _clean_str_or_unknown(failure_type or "NONE"),
        "elapsed_ms": max(0, int(elapsed_ms)),
        "settle_status": _clean_str_or_unknown(settle_status),
        "tokens_input": _clean_num_or_unknown(
            tokens_input if tokens_input != UNKNOWN else parsed.get("tokens_input", UNKNOWN)
        ),
        "tokens_output": _clean_num_or_unknown(
            tokens_output if tokens_output != UNKNOWN else parsed.get("tokens_output", UNKNOWN)
        ),
        "tokens_total": _clean_num_or_unknown(
            tokens_total if tokens_total != UNKNOWN else parsed.get("tokens_total", UNKNOWN)
        ),
        "cost": _clean_num_or_unknown(cost if cost != UNKNOWN else parsed.get("cost", UNKNOWN)),
    }

    out_path = telemetry_path(repo_root, gid)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def summarize_goal_telemetry(repo_root: Path, goal_id: str) -> dict[str, Any]:
    """Summarize main/child session telemetry for `goal_id`, keeping UNKNOWN fields explicit."""
    p = telemetry_path(repo_root, goal_id)
    if not p.is_file():
        return {
            "goal_id": goal_id,
            "total_sessions": 0,
            "main_sessions": 0,
            "child_sessions": 0,
            "total_elapsed_ms": 0,
            "known_tokens_total": 0,
            "unknown_token_sessions": 0,
            "known_cost_total": 0.0,
            "unknown_cost_sessions": 0,
            "by_settle_status": {},
            "by_failure_type": {},
        }

    records: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                records.append(obj)
        except ValueError:
            continue

    main_cnt = sum(1 for r in records if r.get("session_kind") == "main")
    child_cnt = sum(1 for r in records if r.get("session_kind") == "child")
    elapsed = sum(int(r.get("elapsed_ms", 0) or 0) for r in records)
    known_tok = 0
    unknown_tok = 0
    known_cost = 0.0
    unknown_cost = 0
    by_settle: dict[str, int] = {}
    by_fail: dict[str, int] = {}

    for r in records:
        tt = r.get("tokens_total", UNKNOWN)
        if isinstance(tt, (int, float)) and not isinstance(tt, bool):
            known_tok += int(tt)
        else:
            unknown_tok += 1
        c = r.get("cost", UNKNOWN)
        if isinstance(c, (int, float)) and not isinstance(c, bool):
            known_cost += float(c)
        else:
            unknown_cost += 1
        st = str(r.get("settle_status") or UNKNOWN)
        by_settle[st] = by_settle.get(st, 0) + 1
        ft = str(r.get("failure_type") or UNKNOWN)
        by_fail[ft] = by_fail.get(ft, 0) + 1

    return {
        "goal_id": goal_id,
        "total_sessions": len(records),
        "main_sessions": main_cnt,
        "child_sessions": child_cnt,
        "total_elapsed_ms": elapsed,
        "known_tokens_total": known_tok,
        "unknown_token_sessions": unknown_tok,
        "known_cost_total": round(known_cost, 6),
        "unknown_cost_sessions": unknown_cost,
        "by_settle_status": by_settle,
        "by_failure_type": by_fail,
    }
