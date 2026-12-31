"""Unified user entrypoint and control surface for Forge v0.6.0-beta.1 (M1 + M2 / V6B1R1-C1 + C2).

Reuses authoritative Forge mechanisms (zero second control plane):
- `run_user_goal`: invokes the trusted target-repo `forge loop --driver-managed` continuously
  (never `--once` against the installed script root), bootstraps new Goals via `proto.cmd_init_goal`
  + `proto.cmd_activate_goal`, enforces single-branch single-ACTIVE-Goal conflict checks even under
  `--dry-run`, and reports honest completion/incomplete/no-progress/detached status derived from
  authoritative `coordination.json` + `TASKS.yaml` + live process state.
- `get_user_status`: derives effective status directly from authoritative `coordination.json`,
  live detached PID, active leases, and manual Git changes (never reporting `RUNNING` when idle).
- `pause_or_stop_goal`: delegates to `coordination_goals.pause_goal` (`PAUSED` or `HALTED`) so
  `project-decide`, `forge loop`, and `claim-unit` immediately refuse claims and fence old leases,
  terminates detached process tree, and only sets `native_git_takeover_ready=True` when settled.
- `resume_goal`: delegates to `coordination_goals.resume_goal`, detects manual Git commits and
  dirty edits since pause/stop, flags stale evidence on authoritative state, and returns honest
  `READY` status (or spawns the real runner when `run_now=True`).
- `revise_user_goal`: delegates to `intent_control.revise_goal_intent` and keeps control metadata
  synchronized.
"""

from __future__ import annotations

import contextlib
import io
import importlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import coordination, coordination_goals, intent_control, loop_helpers


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def control_path(repo_root: Path, goal_id: str) -> Path:
    return repo_root / ".agents" / "goals" / goal_id / "CONTROL.json"


def detached_meta_path(repo_root: Path, goal_id: str) -> Path:
    return repo_root / ".tmp" / f"forge-run-{goal_id}.json"


def _git_stdout(repo_root: Path, args: list[str]) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _git_head_sha(repo_root: Path) -> str:
    return _git_stdout(repo_root, ["rev-parse", "HEAD"])


def _git_current_branch(repo_root: Path) -> str:
    return _git_stdout(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"])


def _git_dirty_files(repo_root: Path) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        out = proc.stdout if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        out = ""
    if not out:
        return []
    files: list[str] = []
    for line in out.splitlines():
        if len(line) >= 4:
            path_part = line[3:].strip()
            if " -> " in path_part:
                path_part = path_part.split(" -> ", 1)[1].strip()
            if path_part and not path_part.startswith(".tmp/") and not path_part.startswith(".agents/"):
                files.append(path_part)
    return files


def _git_commits_since(repo_root: Path, base_sha: str) -> list[str]:
    if not base_sha:
        return []
    head = _git_head_sha(repo_root)
    if not head or head == base_sha:
        return []
    out = _git_stdout(repo_root, ["log", "--oneline", f"{base_sha}..HEAD"])
    return [line.strip() for line in out.splitlines() if line.strip()]


def _is_pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                check=False,
            )
            return str(pid) in (proc.stdout or "")
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _terminate_process_tree(pid: int | None, pgid: int | None = None) -> dict[str, Any]:
    """Best-effort termination of a detached Forge subprocess tree."""
    if not pid or pid <= 0:
        return {"status": "none", "pid": None}
    if not _is_pid_alive(pid):
        return {"status": "already_exited", "pid": pid}

    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
            return {"status": "terminated", "pid": pid, "method": "taskkill"}
        except (OSError, subprocess.SubprocessError) as exc:
            return {"status": "error", "pid": pid, "error": str(exc)}

    target_pgid = pgid if (pgid and pgid > 0) else None
    try:
        if target_pgid and target_pgid != os.getpgrp():
            os.killpg(target_pgid, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return {"status": "already_exited", "pid": pid}
    except OSError as exc:
        return {"status": "error", "pid": pid, "error": str(exc)}

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if not _is_pid_alive(pid):
            return {"status": "terminated", "pid": pid, "signal": "SIGTERM"}
        time.sleep(0.05)

    try:
        if target_pgid and target_pgid != os.getpgrp():
            os.killpg(target_pgid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return {"status": "terminated", "pid": pid, "signal": "SIGTERM"}
    except OSError as exc:
        return {"status": "error", "pid": pid, "error": str(exc)}
    return {"status": "terminated", "pid": pid, "signal": "SIGKILL"}


def detect_available_harnesses() -> list[dict[str, str]]:
    """Auto-detect installed native harnesses on this machine."""
    found: list[dict[str, str]] = []
    for name in ("opencode", "codex", "claude", "gemini", "dsh"):
        resolved = loop_helpers.discover_harness_binary(name)
        if resolved:
            found.append({"harness": name, "binary": resolved})
    return found


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json_dict(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _list_branch_goals(repo_root: Path, *, statuses: set[str] | None = None) -> list[tuple[str, dict[str, Any]]]:
    """Return registered goals in coordination.json matching optional status filter."""
    coord_p = repo_root / ".agents" / "coordination.json"
    if not coord_p.is_file():
        return []
    try:
        coord = coordination.load_coordination(repo_root)
    except Exception:
        return []
    active = coord.get("active_goals") or {}
    if not isinstance(active, dict):
        return []
    out: list[tuple[str, dict[str, Any]]] = []
    for gid, meta in sorted(active.items()):
        if not isinstance(meta, dict):
            continue
        st = str(meta.get("status", "ACTIVE")).strip().upper()
        if statuses is None or st in statuses:
            out.append((str(gid), meta))
    return out


def resolve_active_goal_id(
    repo_root: Path,
    requested_goal_id: str | None = None,
    *,
    include_paused: bool = False,
) -> str:
    """Resolve explicit (if registered) or current Goal ID from authoritative coordination.json."""
    coord_p = repo_root / ".agents" / "coordination.json"
    if not coord_p.is_file():
        return ""
    try:
        coord = coordination.load_coordination(repo_root)
    except Exception:
        return ""
    active = coord.get("active_goals") or {}
    if not isinstance(active, dict):
        return ""
    if requested_goal_id and str(requested_goal_id).strip():
        req = str(requested_goal_id).strip()
        if req in active and isinstance(active[req], dict):
            return req
        return ""
    for gid, meta in sorted(active.items()):
        if isinstance(meta, dict) and str(meta.get("status", "ACTIVE")).strip().upper() == "ACTIVE":
            return str(gid)
    if include_paused:
        for gid, meta in sorted(active.items()):
            if isinstance(meta, dict) and str(meta.get("status", "")).strip().upper() in {"PAUSED", "HALTED", "ACCEPTED", "COMPLETED"}:
                return str(gid)
    return ""


def _inspect_goal_completion(repo_root: Path, goal_id: str) -> dict[str, Any]:
    """Check authoritative Goal completion from coordination.json, TASKS.yaml, and archive."""
    gid = str(goal_id or "").strip()
    if not gid:
        return {"completed": False, "goal_status": "NONE", "remaining_tasks": [], "total_tasks": 0}
    if (repo_root / ".agents" / "archive" / gid).is_dir():
        return {"completed": True, "goal_status": "ARCHIVED", "remaining_tasks": [], "total_tasks": 0}

    coord = coordination.load_coordination(repo_root) if (repo_root / ".agents" / "coordination.json").is_file() else {}
    entry = (coord.get("active_goals") or {}).get(gid)
    gstatus = str(entry.get("status", "")).strip().upper() if isinstance(entry, dict) else "NONE"
    if gstatus in {"ACCEPTED", "COMPLETED"}:
        return {"completed": True, "goal_status": gstatus, "remaining_tasks": [], "total_tasks": 0}

    tasks_path = repo_root / ".agents" / "goals" / gid / "TASKS.yaml"
    remaining: list[str] = []
    total = 0
    if tasks_path.is_file():
        try:
            scripts_dir = str(Path(__file__).resolve().parents[1])
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            proto = importlib.import_module("proto")

            parsed = proto.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
            tasks = parsed.get("tasks") or []
            total = len(tasks)
            remaining = [
                str(t.get("id", ""))
                for t in tasks
                if str(t.get("status", "")).strip().upper() not in {"DONE", "DEFERRED"}
            ]
        except Exception:
            remaining = ["UNKNOWN"]
    is_done = total > 0 and len(remaining) == 0 and gstatus == "ACTIVE"
    return {
        "completed": is_done,
        "goal_status": gstatus,
        "remaining_tasks": remaining,
        "total_tasks": total,
    }


def _auto_goal_id(repo_root: Path) -> str:
    base = datetime.now(UTC).strftime("G%y%m%d%H%M")
    candidate = base
    idx = 1
    while (repo_root / ".agents" / "goals" / candidate).exists():
        candidate = f"{base}X{idx}"
        idx += 1
    return candidate


def _sanitize_title(raw_text: str) -> str:
    first_line = next((ln.strip() for ln in raw_text.splitlines() if ln.strip()), "Autonomous Goal")
    cleaned = re.sub(r"\s+", " ", first_line).strip("# -*")
    return cleaned[:100] or "Autonomous Goal"


def _ensure_minimal_project_config(repo_root: Path) -> None:
    """Ensure .agents/config.json and .agents/.gitattributes exist before init-goal."""
    agents_dir = repo_root / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    ga_path = agents_dir / ".gitattributes"
    if not ga_path.is_file():
        ga_path.write_bytes(
            b"* text=auto eol=lf\n*.json text eol=lf\n*.jsonl text eol=lf\n"
            b"*.yaml text eol=lf\n*.md text eol=lf\n"
        )
    cfg_path = agents_dir / "config.json"
    if not cfg_path.is_file():
        cur_branch = _git_current_branch(repo_root)
        if not cur_branch or cur_branch == "HEAD":
            cur_branch = "dev/auto-dev"
        cfg = {
            "schema_version": 1,
            "default_branch": "main",
            "integration_branch": cur_branch,
        }
        _write_json_dict(cfg_path, cfg)
    coord_path = agents_dir / "coordination.json"
    if not coord_path.is_file():
        coordination.save_coordination(repo_root, coordination._ensure_coord_defaults({}))


def _bootstrap_autonomous_goal(
    repo_root: Path,
    *,
    raw_intent: str,
    goal_id: str = "",
    sensitive: bool = False,
    source_type: str = "natural_language",
    controlled_ref: str = "",
) -> dict[str, Any]:
    """Initialize and activate a new Goal via authoritative `proto.cmd_init_goal` + `activate_goal`."""
    gid = str(goal_id or "").strip() or _auto_goal_id(repo_root)
    title = _sanitize_title(raw_intent) if not sensitive else f"Goal {gid} (controlled intent)"
    now = _utc_now()

    _ensure_minimal_project_config(repo_root)

    scripts_dir = str(Path(__file__).resolve().parents[1])
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    proto = importlib.import_module("proto")

    clause_text = (
        f"Satisfy controlled intent ref {controlled_ref or 'controlled-local-intent'} with verified evidence"
        if sensitive
        else f"Deliver and verify user goal: {title}"
    )
    spec = {
        "goal_id": gid,
        "title": title,
        "summary": (
            f"Controlled intent goal ({controlled_ref or 'controlled-local-intent'})"
            if sensitive
            else raw_intent.strip()[:400]
        ),
        "original_intent": raw_intent,
        "intent_ref": controlled_ref,
        "intent_sensitive": bool(sensitive),
        "intent_source_type": source_type,
        "acceptance_mode": "task",
        "clauses": [{"id": f"{gid}-C1", "text": clause_text}],
        "tasks": [
            {
                "id": "T101",
                "milestone": gid,
                "title": f"Implement and verify: {title[:80]}",
                "clauses": [f"{gid}-C1"],
                "bdd_criteria": [clause_text],
                "verify_cmd": "python3 -c \"print('ok')\"",
            }
        ],
    }
    tmp_dir = repo_root / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".json",
        prefix=f"init-{gid}-",
        dir=str(tmp_dir),
        encoding="utf-8",
        delete=False,
    ) as tf:
        json.dump(spec, tf, indent=2, ensure_ascii=False)
        spec_path = Path(tf.name)

    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = proto.cmd_init_goal(repo_root, from_json=spec_path, scaffold_acceptance=True)
            if rc != 0:
                raise RuntimeError(f"proto init-goal failed (rc={rc}): {buf.getvalue().strip()}")
            proto.cmd_activate_goal(repo_root, goal_id=gid)
    finally:
        spec_path.unlink(missing_ok=True)

    # Ensure INTENT.json matches sensitive/controlled_ref contract
    intent_payload = intent_control.record_original_intent(
        repo_root,
        gid,
        raw_intent=raw_intent,
        controlled_ref=controlled_ref,
        sensitive=sensitive,
        source_type=source_type,
    )
    coord = coordination.load_coordination(repo_root)
    ctrl = {
        "schema_version": 1,
        "goal_id": gid,
        "state": "READY",
        "goal_revision": intent_control.get_current_goal_revision(repo_root, gid),
        "fencing_token": int(coord.get("fencing_token", 0) or 0),
        "head_sha_at_start": _git_head_sha(repo_root),
        "head_sha_at_pause": "",
        "reason": "",
        "updated_at": now,
    }
    _write_json_dict(control_path(repo_root, gid), ctrl)

    # Commit initialized Goal metadata when inside a Git repo so forge-loop sees a clean tree
    if (repo_root / ".git").exists():
        subprocess.run(["git", "add", ".agents"], cwd=str(repo_root), capture_output=True, check=False)
        subprocess.run(
            ["git", "commit", "-m", f"chore: initialize Goal {gid} via forge run"],
            cwd=str(repo_root),
            capture_output=True,
            check=False,
        )

    return {
        "goal_id": gid,
        "title": title,
        "intent": intent_payload,
        "control": ctrl,
    }


def get_user_status(repo_root: Path, *, goal_id: str | None = None) -> dict[str, Any]:
    """Return unified, honest status derived from authoritative coordination.json and live process state."""
    gid = resolve_active_goal_id(repo_root, goal_id, include_paused=True)
    harnesses = detect_available_harnesses()
    if not gid:
        return {
            "ok": False,
            "status": "NO_ACTIVE_GOAL",
            "goal_id": "",
            "control_state": "NONE",
            "goal_revision": 0,
            "fencing_token": 0,
            "detached": {"active": False, "alive": False, "pid": None},
            "manual_git_changes": {
                "dirty_files": _git_dirty_files(repo_root),
                "commits_since_pause": [],
            },
            "available_harnesses": harnesses,
            "remediation": 'Start a goal with: forge run "<your request>" (or forge run --input spec.md).',
        }

    coord = coordination.load_coordination(repo_root) if (repo_root / ".agents" / "coordination.json").is_file() else {}
    fencing = int(coord.get("fencing_token", 0) or 0)
    goal_entry = (coord.get("active_goals") or {}).get(gid) or {}
    auth_status = str(goal_entry.get("status") or "ACTIVE").strip().upper()

    active_leases = [
        k
        for k, v in (coord.get("leases") or {}).items()
        if isinstance(v, dict)
        and str(v.get("goal_id", "")) == gid
        and str(v.get("state", "ACTIVE")).strip().upper() in {"ACTIVE", "LOCKED", "RELEASING"}
    ]
    goal_rev = intent_control.get_current_goal_revision(repo_root, gid)
    ctrl = _load_json_dict(control_path(repo_root, gid))
    detached_meta = _load_json_dict(detached_meta_path(repo_root, gid))
    det_pid = detached_meta.get("pid")
    det_alive = _is_pid_alive(int(det_pid)) if isinstance(det_pid, int) else False

    dirty_files = _git_dirty_files(repo_root)
    commits_since_pause = _git_commits_since(repo_root, str(ctrl.get("head_sha_at_pause") or ""))
    comp = _inspect_goal_completion(repo_root, gid)

    remediation = ""
    if auth_status == "PAUSED":
        effective_status = "PAUSED"
        ok = True
        remediation = "Goal is paused. Edit freely with Git or run 'forge resume' to continue."
    elif auth_status in {"HALTED", "STOPPED"}:
        effective_status = "STOPPED"
        ok = False
        remediation = "Goal is stopped. Run 'forge resume' to reactivate or archive it before starting a new goal."
    elif comp["completed"]:
        effective_status = "COMPLETED"
        ok = True
    elif isinstance(det_pid, int):
        if det_alive:
            effective_status = "RUNNING_DETACHED"
            ok = True
        else:
            effective_status = "DETACHED_DEAD"
            ok = False
            remediation = (
                f"Detached runner PID {det_pid} exited before Goal completion. "
                f"Inspect {detached_meta.get('log_file', '.tmp/')} and run 'forge resume' or 'forge run'."
            )
    elif active_leases:
        effective_status = "RUNNING"
        ok = True
    else:
        effective_status = "READY"
        ok = True
        remediation = "Goal is ACTIVE and idle (no active runner or lease). Run 'forge run' to continue execution."

    return {
        "ok": ok,
        "status": effective_status,
        "goal_id": gid,
        "authoritative_goal_status": auth_status,
        "control_state": effective_status,
        "goal_revision": goal_rev,
        "fencing_token": fencing,
        "active_leases": active_leases,
        "remaining_tasks": comp["remaining_tasks"],
        "detached": {
            "active": bool(det_pid),
            "alive": det_alive,
            "pid": det_pid,
            "log_file": detached_meta.get("log_file", ""),
        },
        "manual_git_changes": {
            "dirty_files": dirty_files,
            "commits_since_pause": commits_since_pause,
            "detected": bool(dirty_files or commits_since_pause),
        },
        "intent_brief": intent_control.render_intent_brief(repo_root, gid),
        "available_harnesses": harnesses,
        "remediation": remediation,
    }


def pause_or_stop_goal(
    repo_root: Path,
    *,
    mode: str = "pause",
    goal_id: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Pause or stop an active Goal via authoritative coordination_goals.pause_goal + process cancellation."""
    norm_mode = "stop" if str(mode).strip().lower() == "stop" else "pause"
    target_auth_status = "HALTED" if norm_mode == "stop" else "PAUSED"
    target_user_status = "STOPPED" if norm_mode == "stop" else "PAUSED"

    gid = resolve_active_goal_id(repo_root, goal_id, include_paused=(norm_mode == "stop"))
    if not gid:
        return {
            "ok": False,
            "status": "NO_ACTIVE_GOAL",
            "error": "No ACTIVE Goal found to pause/stop.",
        }

    # 1. Authoritative pause/halt in coordination.json (revokes leases + bumps fencing_token)
    auth_res = coordination_goals.pause_goal(
        repo_root,
        goal_id=gid,
        reason=reason,
        target_status=target_auth_status,
    )
    if not auth_res.get("ok"):
        return {
            "ok": False,
            "status": f"{target_user_status}_FAILED",
            "goal_id": gid,
            "native_git_takeover_ready": False,
            "error": auth_res.get("error", "Failed to transition authoritative Goal state."),
        }

    new_fencing = int(auth_res.get("fencing_token", 0) or 0)
    released_leases = list(auth_res.get("revoked_leases") or [])

    # 2. Subprocess tree cancellation
    det_path = detached_meta_path(repo_root, gid)
    det_meta = _load_json_dict(det_path)
    term_result = _terminate_process_tree(
        det_meta.get("pid") if isinstance(det_meta.get("pid"), int) else None,
        det_meta.get("pgid") if isinstance(det_meta.get("pgid"), int) else None,
    )
    if det_path.is_file():
        det_meta["terminated_at"] = _utc_now()
        det_meta["termination"] = term_result
        _write_json_dict(det_path, det_meta)

    head_sha = _git_head_sha(repo_root)
    now = _utc_now()
    ctrl = _load_json_dict(control_path(repo_root, gid))
    ctrl.update(
        {
            "schema_version": 1,
            "goal_id": gid,
            "state": target_user_status,
            "authoritative_goal_status": target_auth_status,
            "goal_revision": intent_control.get_current_goal_revision(repo_root, gid),
            "fencing_token": new_fencing,
            "head_sha_at_pause": head_sha,
            "reason": str(reason or "").strip(),
            "updated_at": now,
        }
    )
    _write_json_dict(control_path(repo_root, gid), ctrl)

    det_pid_int = det_meta.get("pid") if isinstance(det_meta.get("pid"), int) else None
    still_alive = _is_pid_alive(det_pid_int) if det_pid_int else False
    term_ok = term_result.get("status") != "error" and not still_alive
    out: dict[str, Any] = {
        "ok": term_ok,
        "status": target_user_status if term_ok else f"{target_user_status}_INCOMPLETE",
        "authoritative_goal_status": target_auth_status,
        "goal_id": gid,
        "fencing_token": new_fencing,
        "released_leases": released_leases,
        "process_termination": term_result,
        "head_sha_at_pause": head_sha,
        "native_git_takeover_ready": term_ok,
    }
    if not term_ok:
        out["error"] = (
            f"Leases were fenced (fencing_token={new_fencing}), but detached PID {det_pid_int} "
            f"could not be confirmed terminated ({term_result.get('status')})."
        )
    return out


def resume_goal(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    run_now: bool = False,
    detach: bool = False,
    harness: str = "",
    runner_cmd: list[str] | None = None,
) -> dict[str, Any]:
    """Resume a paused/stopped Goal via authoritative coordination_goals.resume_goal with honest state."""
    gid = resolve_active_goal_id(repo_root, goal_id, include_paused=True)
    if not gid:
        return {
            "ok": False,
            "status": "NO_ACTIVE_GOAL",
            "error": "No Goal found to resume.",
        }

    coord = coordination.load_coordination(repo_root) if (repo_root / ".agents" / "coordination.json").is_file() else {}
    entry = (coord.get("active_goals") or {}).get(gid) or {}
    prev_auth = str(entry.get("status") or "ACTIVE").strip().upper()

    if prev_auth in {"PAUSED", "HALTED"}:
        res_auth = coordination_goals.resume_goal(repo_root, goal_id=gid)
        if not res_auth.get("ok"):
            return {
                "ok": False,
                "status": "RESUME_BLOCKED",
                "goal_id": gid,
                "error": res_auth.get("error", "Unable to resume Goal."),
            }

    ctrl = _load_json_dict(control_path(repo_root, gid))
    head_at_pause = str(ctrl.get("head_sha_at_pause") or "")
    commits_since = _git_commits_since(repo_root, head_at_pause)
    dirty_files = _git_dirty_files(repo_root)
    manual_changes = bool(commits_since or dirty_files)

    now = _utc_now()
    # Record manual-change & stale-evidence flag onto authoritative coordination.json as well
    if (repo_root / ".agents" / "coordination.json").is_file():
        coord = coordination.load_coordination(repo_root)
        g_entry = (coord.get("active_goals") or {}).get(gid)
        if isinstance(g_entry, dict):
            g_entry["manual_changes_on_resume"] = {
                "detected": manual_changes,
                "commits_since_pause": commits_since,
                "dirty_files": dirty_files,
                "stale_evidence_flag": manual_changes,
                "resumed_at": now,
            }
            coordination.save_coordination(repo_root, coord)

    ctrl.update(
        {
            "schema_version": 1,
            "goal_id": gid,
            "state": "READY",
            "authoritative_goal_status": "ACTIVE",
            "goal_revision": intent_control.get_current_goal_revision(repo_root, gid),
            "resumed_at": now,
            "manual_changes_on_resume": {
                "detected": manual_changes,
                "commits_since_pause": commits_since,
                "dirty_files": dirty_files,
                "stale_evidence_flag": manual_changes,
            },
            "updated_at": now,
        }
    )
    _write_json_dict(control_path(repo_root, gid), ctrl)

    # Clear stale dead detached metadata so status doesn't stay DETACHED_DEAD
    det_path = detached_meta_path(repo_root, gid)
    if det_path.is_file():
        det_meta = _load_json_dict(det_path)
        if not _is_pid_alive(det_meta.get("pid") if isinstance(det_meta.get("pid"), int) else None):
            det_path.unlink(missing_ok=True)

    result: dict[str, Any] = {
        "ok": True,
        "status": "READY",
        "authoritative_goal_status": "ACTIVE",
        "previous_state": prev_auth,
        "goal_id": gid,
        "manual_changes_detected": manual_changes,
        "commits_since_pause": commits_since,
        "dirty_files": dirty_files,
        "stale_evidence_flag": manual_changes,
        "next_command": "forge run",
    }
    if run_now or detach:
        run_res = run_user_goal(
            repo_root,
            goal_id=gid,
            harness=harness,
            detach=detach,
            runner_cmd=runner_cmd,
        )
        result["run_result"] = run_res
        result["status"] = run_res.get("status", "READY")
        result["ok"] = bool(run_res.get("ok"))
    return result


def revise_user_goal(
    repo_root: Path,
    *,
    correction: str,
    goal_id: str | None = None,
    affected_tasks: list[str] | None = None,
    invalidate_evidence: list[str] | None = None,
    authorization_change: str = "",
) -> dict[str, Any]:
    """Apply a user correction to the active Goal and synchronize CONTROL.json."""
    gid = resolve_active_goal_id(repo_root, goal_id, include_paused=True)
    if not gid:
        return {
            "ok": False,
            "status": "NO_ACTIVE_GOAL",
            "error": "No ACTIVE Goal found to revise.",
        }
    result = intent_control.revise_goal_intent(
        repo_root,
        gid,
        correction=correction,
        affected_tasks=affected_tasks,
        invalidate_evidence=invalidate_evidence,
        authorization_change=authorization_change,
    )
    ctrl = _load_json_dict(control_path(repo_root, gid))
    ctrl.update(
        {
            "schema_version": 1,
            "goal_id": gid,
            "state": str(ctrl.get("state") or "READY").upper(),
            "goal_revision": result["goal_revision"],
            "fencing_token": result["fencing_token"],
            "updated_at": _utc_now(),
        }
    )
    _write_json_dict(control_path(repo_root, gid), ctrl)
    return result


def _build_trusted_loop_cmd(
    repo_root: Path,
    *,
    selected_harness: str = "",
    max_rounds: int | None = None,
    loop_script: Path | None = None,
) -> list[str]:
    """Build the trusted continuous target-repo program loop command (`--driver-managed`, never `--once`)."""
    cmd: list[str]
    try:
        importlib.import_module("agateon_forge.cli")

        cmd = [sys.executable, "-m", "agateon_forge.cli", "--repo-root", str(repo_root), "loop", "--driver-managed"]
    except ImportError:
        lp = loop_script or (Path(__file__).resolve().parents[1] / "forge-loop.py")
        cmd = [sys.executable, str(lp), "--repo-root", str(repo_root), "--driver-managed"]

    if selected_harness:
        cmd.extend(["--harness", selected_harness])
    if max_rounds is not None and int(max_rounds) > 0:
        cmd.extend(["--max-rounds", str(int(max_rounds))])
    return cmd


def run_user_goal(
    repo_root: Path,
    *,
    prompt: str = "",
    input_file: str = "",
    goal_id: str = "",
    harness: str = "",
    detach: bool = False,
    sensitive: bool = False,
    dry_run: bool = False,
    max_rounds: int | None = None,
    runner_cmd: list[str] | None = None,
    loop_script: Path | None = None,
) -> dict[str, Any]:
    """Unified `forge run` entrypoint with single-branch conflict guard and honest status semantics."""
    raw_intent = str(prompt or "").strip()
    source_type = "natural_language"
    controlled_ref = ""
    if input_file:
        p = Path(input_file)
        if not p.is_absolute():
            p = (repo_root / p).resolve()
        if not p.is_file():
            return {
                "ok": False,
                "status": "INPUT_NOT_FOUND",
                "exit_code": 2,
                "error": f"Input file not found: {input_file}",
            }
        raw_intent = p.read_text(encoding="utf-8", errors="replace").strip()
        source_type = "input_file"
        controlled_ref = f"input-file:{p.name}"

    req_gid = str(goal_id or "").strip()
    existing_active = _list_branch_goals(repo_root, statuses={"ACTIVE"})
    existing_paused = _list_branch_goals(repo_root, statuses={"PAUSED", "HALTED"})

    # Single-branch single-ACTIVE-Goal conflict guard (applies even under --dry-run!)
    if existing_active:
        sole_gid = existing_active[0][0]
        if req_gid and req_gid != sole_gid:
            return {
                "ok": False,
                "status": "ACTIVE_GOAL_CONFLICT",
                "exit_code": 2,
                "goal_id": sole_gid,
                "requested_goal_id": req_gid,
                "error": (
                    f"Cannot start Goal '{req_gid}' while Goal '{sole_gid}' is already ACTIVE on this branch. "
                    "Finish/archive or pause the active Goal first, or use a dedicated dev/goal/<id> branch."
                ),
            }
        active_gid = sole_gid
    elif existing_paused:
        paused_gid, paused_meta = existing_paused[0]
        paused_st = str(paused_meta.get("status", "PAUSED")).upper()
        if not req_gid or req_gid == paused_gid:
            return {
                "ok": False,
                "status": "STOPPED" if paused_st == "HALTED" else "PAUSED",
                "exit_code": 2,
                "goal_id": paused_gid,
                "error": f"Goal '{paused_gid}' is currently {paused_st}. Run 'forge resume' first.",
            }
        return {
            "ok": False,
            "status": "ACTIVE_GOAL_CONFLICT",
            "exit_code": 2,
            "goal_id": paused_gid,
            "requested_goal_id": req_gid,
            "error": (
                f"Cannot start Goal '{req_gid}' while Goal '{paused_gid}' is {paused_st} on this branch. "
                "Resume/archive it first or use a dedicated dev/goal/<id> branch."
            ),
        }
    else:
        active_gid = ""

    bootstrapped = False
    if not active_gid:
        if not raw_intent:
            return {
                "ok": False,
                "status": "NO_ACTIVE_GOAL",
                "exit_code": 2,
                "error": 'No ACTIVE Goal exists. Provide a natural-language request or --input <file> to initialize and run one.',
            }
        try:
            boot = _bootstrap_autonomous_goal(
                repo_root,
                raw_intent=raw_intent,
                goal_id=req_gid,
                sensitive=sensitive,
                source_type=source_type,
                controlled_ref=controlled_ref,
            )
        except Exception as exc:
            return {
                "ok": False,
                "status": "INIT_GOAL_FAILED",
                "exit_code": 2,
                "error": str(exc),
            }
        active_gid = boot["goal_id"]
        bootstrapped = True
    else:
        # Prevent duplicate concurrent detached launch on the same Goal
        det_meta = _load_json_dict(detached_meta_path(repo_root, active_gid))
        det_pid = det_meta.get("pid")
        if isinstance(det_pid, int) and _is_pid_alive(det_pid):
            return {
                "ok": False,
                "status": "DETACHED_ALREADY_RUNNING",
                "exit_code": 2,
                "goal_id": active_gid,
                "pid": det_pid,
                "error": f"Goal '{active_gid}' already has a live detached runner (PID {det_pid}). Use 'forge status' or 'forge pause'.",
            }
        if raw_intent:
            if not intent_control.intent_path(repo_root, active_gid).is_file():
                intent_control.record_original_intent(
                    repo_root,
                    active_gid,
                    raw_intent=raw_intent,
                    controlled_ref=controlled_ref,
                    sensitive=sensitive,
                    source_type=source_type,
                )
            else:
                return {
                    "ok": False,
                    "status": "ACTIVE_GOAL_EXISTS",
                    "exit_code": 2,
                    "goal_id": active_gid,
                    "error": f"Goal '{active_gid}' is already ACTIVE. Use 'forge revise \"...\"' to inject a correction.",
                }

    available = detect_available_harnesses()
    selected_harness = str(harness or "").strip()
    if not selected_harness and available:
        selected_harness = available[0]["harness"]

    if runner_cmd:
        exec_cmd = list(runner_cmd)
    else:
        exec_cmd = _build_trusted_loop_cmd(
            repo_root,
            selected_harness=selected_harness,
            max_rounds=max_rounds,
            loop_script=loop_script,
        )

    if dry_run:
        return {
            "ok": True,
            "status": "DRY_RUN",
            "exit_code": 0,
            "goal_id": active_gid,
            "bootstrapped": bootstrapped,
            "harness": selected_harness or "none",
            "available_harnesses": available,
            "command": exec_cmd,
            "detach": bool(detach),
        }

    if detach:
        log_dir = repo_root / ".tmp"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / f"forge-run-{active_gid}.log"
        popen_kwargs: dict[str, Any] = {
            "cwd": str(repo_root),
            "stdin": subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen_kwargs["start_new_session"] = True

        with log_file.open("wb") as lf:
            popen_kwargs["stdout"] = lf
            popen_kwargs["stderr"] = subprocess.STDOUT
            try:
                proc = subprocess.Popen(exec_cmd, **popen_kwargs)
            except OSError as exc:
                return {
                    "ok": False,
                    "status": "DETACHED_FAILED",
                    "exit_code": 1,
                    "goal_id": active_gid,
                    "error": f"Failed to spawn detached runner: {exc}",
                }

        time.sleep(0.15)
        rc = proc.poll()
        pgid = None
        if os.name != "nt":
            try:
                pgid = os.getpgid(proc.pid)
            except OSError:
                pgid = None

        meta = {
            "goal_id": active_gid,
            "pid": proc.pid,
            "pgid": pgid,
            "command": exec_cmd,
            "log_file": log_file.relative_to(repo_root).as_posix(),
            "started_at": _utc_now(),
        }
        _write_json_dict(detached_meta_path(repo_root, active_gid), meta)

        if rc is not None:
            comp = _inspect_goal_completion(repo_root, active_gid)
            if rc != 0:
                return {
                    "ok": False,
                    "status": "DETACHED_FAILED",
                    "exit_code": rc,
                    "goal_id": active_gid,
                    "pid": proc.pid,
                    "log_file": meta["log_file"],
                    "error": f"Detached runner exited immediately with code {rc}.",
                }
            if comp["completed"]:
                return {
                    "ok": True,
                    "status": "COMPLETED",
                    "exit_code": 0,
                    "goal_id": active_gid,
                    "bootstrapped": bootstrapped,
                    "harness": selected_harness or "none",
                    "pid": proc.pid,
                    "log_file": meta["log_file"],
                }
            return {
                "ok": False,
                "status": "DETACHED_EXITED_INCOMPLETE",
                "exit_code": 2,
                "goal_id": active_gid,
                "pid": proc.pid,
                "remaining_tasks": comp["remaining_tasks"],
                "log_file": meta["log_file"],
                "error": (
                    f"Detached runner PID {proc.pid} exited with code 0, "
                    f"but Goal '{active_gid}' is still {comp['goal_status']} (remaining: {comp['remaining_tasks']})."
                ),
            }

        return {
            "ok": True,
            "status": "RUNNING_DETACHED",
            "exit_code": 0,
            "goal_id": active_gid,
            "bootstrapped": bootstrapped,
            "harness": selected_harness or "none",
            "pid": proc.pid,
            "pgid": pgid,
            "log_file": meta["log_file"],
        }

    # Foreground execution: derive honest completion strictly from authoritative Goal state
    try:
        proc = subprocess.run(
            exec_cmd,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        return {
            "ok": False,
            "status": "EXEC_ERROR",
            "exit_code": 1,
            "goal_id": active_gid,
            "error": str(exc),
        }

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    comp = _inspect_goal_completion(repo_root, active_gid)
    _non_progress_markers = (
        "NO_ACTIVE_GOAL",
        '"action": "WAIT"',
        '"decision": "WAIT"',
        "decision=WAIT",
        "WAIT_FOR_WORK",
        "WAIT_ACTIVE_LEASE",
        "BLOCKED_GOAL",
        "STOP_REVOKED",
        "CROSS_ROUND_STALL_STOP",
    )

    if proc.returncode != 0:
        honest_ok = False
        status = "FAILED"
        exit_code = proc.returncode
    elif comp["completed"]:
        honest_ok = True
        status = "COMPLETED"
        exit_code = 0
    elif any(marker in combined for marker in _non_progress_markers):
        honest_ok = False
        status = "WAIT_OR_NO_PROGRESS"
        exit_code = 2
    elif "MAX_ROUNDS" in combined or "max_rounds" in combined.lower():
        honest_ok = False
        status = "MAX_ROUNDS_REACHED"
        exit_code = 2
    elif comp["goal_status"] in {"PAUSED", "HALTED"}:
        honest_ok = False
        status = "STOPPED" if comp["goal_status"] == "HALTED" else "PAUSED"
        exit_code = 2
    else:
        honest_ok = False
        status = "INCOMPLETE"
        exit_code = 2

    return {
        "ok": honest_ok,
        "status": status,
        "exit_code": exit_code,
        "goal_id": active_gid,
        "authoritative_goal_status": comp["goal_status"],
        "remaining_tasks": comp["remaining_tasks"],
        "bootstrapped": bootstrapped,
        "harness": selected_harness or "none",
        "stdout": (proc.stdout or "")[-2000:],
        "stderr": (proc.stderr or "")[-2000:],
    }
