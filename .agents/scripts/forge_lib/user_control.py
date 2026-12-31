"""Unified user entrypoint and control surface for Forge v0.6.0-beta.1 (V6B1-C3: M1 + M2).

Provides:
- `run_user_goal`: one-command natural-language or `--input` file entrypoint (`forge run`),
  auto-detecting available harnesses, autonomously initializing a Goal when no ACTIVE Goal
  exists, supporting optional `--detach` background execution, and enforcing honest status
  semantics (never reporting `NO_ACTIVE_GOAL`, `WAIT`, or a dead subprocess as success).
- `get_user_status`: unified status inspection (`forge status`) including active Goal,
  task progress, `goal_revision`, `fencing_token`, control state, detached PID liveness,
  and manual Git change detection.
- `pause_or_stop_goal`: lease/fencing invalidation + best-effort subprocess tree cancellation
  (`forge pause` / `forge stop`) leaving the repo ready for native Git takeover.
- `resume_goal`: detects manual Git commits and uncommitted edits since pause/stop,
  flags stale evidence, and transitions control state cleanly back to `RUNNING`.
- `revise_user_goal`: user-facing wrapper over `intent_control.revise_goal_intent` keeping
  `CONTROL.json`, `INTENT.json`, and `coordination.json` synchronized.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import coordination, intent_control, loop_helpers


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
            if path_part and not path_part.startswith(".tmp/"):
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


def resolve_active_goal_id(repo_root: Path, requested_goal_id: str | None = None) -> str:
    """Resolve explicit (if already registered) or sole active Goal ID from coordination.json."""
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
    active_ids = [
        gid
        for gid, meta in active.items()
        if isinstance(meta, dict) and str(meta.get("status", "ACTIVE")).upper() == "ACTIVE"
    ]
    if active_ids:
        return active_ids[0]
    return ""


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
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _auto_goal_id(repo_root: Path) -> str:
    base = datetime.now(UTC).strftime("G%y%m%d%H%M")
    candidate = base
    idx = 1
    while (repo_root / ".agents" / "goals" / candidate).exists():
        candidate = f"{base}_{idx}"
        idx += 1
    return candidate


def _sanitize_title(raw_text: str) -> str:
    first_line = next((ln.strip() for ln in raw_text.splitlines() if ln.strip()), "Autonomous Goal")
    cleaned = re.sub(r"\s+", " ", first_line).strip("# -*")
    return cleaned[:100] or "Autonomous Goal"


def _bootstrap_autonomous_goal(
    repo_root: Path,
    *,
    raw_intent: str,
    goal_id: str = "",
    sensitive: bool = False,
    source_type: str = "natural_language",
    controlled_ref: str = "",
) -> dict[str, Any]:
    """Autonomously create a minimal valid ACTIVE Goal when no ACTIVE Goal exists."""
    gid = str(goal_id or "").strip() or _auto_goal_id(repo_root)
    title = _sanitize_title(raw_intent) if not sensitive else f"Goal {gid} (controlled intent)"
    now = _utc_now()

    goal_dir = repo_root / ".agents" / "goals" / gid
    goal_dir.mkdir(parents=True, exist_ok=True)
    (goal_dir / "evidence").mkdir(parents=True, exist_ok=True)

    # Ensure project-local LF .gitattributes for evidence digest fidelity
    ga_path = repo_root / ".agents" / ".gitattributes"
    if not ga_path.is_file():
        ga_path.parent.mkdir(parents=True, exist_ok=True)
        ga_path.write_bytes(b"* text=auto eol=lf\n*.json text eol=lf\n*.jsonl text eol=lf\n*.yaml text eol=lf\n*.md text eol=lf\n")

    goal_md_body = (
        f"# Goal {gid}: {title}\n\n"
        f"- **Created**: {now}\n"
        f"- **Source**: `{source_type}`\n"
        f"- **Intent Record**: `.agents/goals/{gid}/INTENT.json`\n\n"
        "## Original Request\n\n"
        + (f"(Stored via controlled reference `{controlled_ref or 'controlled-local-intent'}`; sensitive raw input omitted.)\n" if sensitive else f"{raw_intent.strip()}\n")
    )
    (goal_dir / "GOAL.md").write_bytes(goal_md_body.encode("utf-8"))

    tasks_yaml = (
        f"goal_id: {gid}\n"
        f"title: {json.dumps(title, ensure_ascii=False)}\n"
        "tasks:\n"
        "  - id: T001\n"
        "    title: Kickoff specification and acceptance contract\n"
        "    status: TODO\n"
        "    depends_on: []\n"
        "  - id: T101\n"
        "    title: Execute primary user goal implementation\n"
        "    status: TODO\n"
        "    depends_on: [T001]\n"
        "  - id: T999\n"
        "    title: Final verification and goal closure\n"
        "    status: TODO\n"
        "    depends_on: [T101]\n"
    )
    (goal_dir / "TASKS.yaml").write_bytes(tasks_yaml.encode("utf-8"))

    coord_p = repo_root / ".agents" / "coordination.json"
    if coord_p.is_file():
        coord = coordination.load_coordination(repo_root)
    else:
        coord = coordination._ensure_coord_defaults({})
    coord.setdefault("active_goals", {})[gid] = {
        "goal_id": gid,
        "title": title,
        "status": "ACTIVE",
        "goal_revision": 1,
        "created_at": now,
    }
    coordination.save_coordination(repo_root, coord)

    intent_payload = intent_control.record_original_intent(
        repo_root,
        gid,
        raw_intent=raw_intent,
        controlled_ref=controlled_ref,
        sensitive=sensitive,
        source_type=source_type,
    )

    ctrl = {
        "schema_version": 1,
        "goal_id": gid,
        "state": "RUNNING",
        "goal_revision": 1,
        "fencing_token": int(coord.get("fencing_token", 0) or 0),
        "head_sha_at_start": _git_head_sha(repo_root),
        "head_sha_at_pause": "",
        "reason": "",
        "updated_at": now,
    }
    _write_json_dict(control_path(repo_root, gid), ctrl)
    return {
        "goal_id": gid,
        "title": title,
        "intent": intent_payload,
        "control": ctrl,
    }


def get_user_status(repo_root: Path, *, goal_id: str | None = None) -> dict[str, Any]:
    """Return unified, honest status for the active or requested Goal."""
    gid = resolve_active_goal_id(repo_root, goal_id)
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
    leases = {
        k: v for k, v in (coord.get("leases") or {}).items()
        if isinstance(v, dict) and str(v.get("goal_id", "")) == gid
    }
    goal_rev = intent_control.get_current_goal_revision(repo_root, gid)
    ctrl = _load_json_dict(control_path(repo_root, gid))
    ctrl_state = str(ctrl.get("state") or "RUNNING").upper()
    detached_meta = _load_json_dict(detached_meta_path(repo_root, gid))
    det_pid = detached_meta.get("pid")
    det_alive = _is_pid_alive(int(det_pid)) if isinstance(det_pid, int) else False

    dirty_files = _git_dirty_files(repo_root)
    commits_since_pause = _git_commits_since(repo_root, str(ctrl.get("head_sha_at_pause") or ""))

    effective_status = ctrl_state
    ok = ctrl_state in ("RUNNING", "PAUSED", "COMPLETED")
    remediation = ""
    if ctrl_state == "RUNNING" and isinstance(det_pid, int) and not det_alive:
        effective_status = "DETACHED_DEAD"
        ok = False
        remediation = (
            f"Detached runner PID {det_pid} exited unexpectedly. "
            f"Inspect {detached_meta.get('log_file', '.tmp/')} and run 'forge resume' or 'forge run'."
        )
    elif ctrl_state == "PAUSED":
        remediation = "Goal is paused. Edit freely with Git or run 'forge resume' to continue."
    elif ctrl_state == "STOPPED":
        ok = False
        remediation = "Goal is stopped. Run 'forge resume' to restart or 'forge run' with a new goal."

    return {
        "ok": ok,
        "status": effective_status,
        "goal_id": gid,
        "control_state": ctrl_state,
        "goal_revision": goal_rev,
        "fencing_token": fencing,
        "active_leases": list(leases.keys()),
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
    """Pause or stop an active Goal: fence leases, terminate detached tree, record HEAD for takeover."""
    norm_mode = "stop" if str(mode).strip().lower() == "stop" else "pause"
    target_state = "STOPPED" if norm_mode == "stop" else "PAUSED"
    gid = resolve_active_goal_id(repo_root, goal_id)
    if not gid:
        return {
            "ok": False,
            "status": "NO_ACTIVE_GOAL",
            "error": "No ACTIVE Goal found to pause/stop.",
        }

    # Fence in-flight work by incrementing fencing_token and releasing Goal leases
    coord_p = repo_root / ".agents" / "coordination.json"
    new_fencing = 0
    released_leases: list[str] = []
    if coord_p.is_file():
        coord = coordination.load_coordination(repo_root)
        new_fencing = int(coord.get("fencing_token", 0) or 0) + 1
        coord["fencing_token"] = new_fencing
        leases = coord.get("leases")
        if isinstance(leases, dict):
            for lk in list(leases.keys()):
                lv = leases.get(lk)
                if isinstance(lv, dict) and str(lv.get("goal_id", "")) == gid:
                    released_leases.append(lk)
                    del leases[lk]
        coordination.save_coordination(repo_root, coord)

    # Best-effort subprocess tree cancellation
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
            "state": target_state,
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
        "status": target_state if term_ok else f"{target_state}_INCOMPLETE",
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
) -> dict[str, Any]:
    """Resume a paused/stopped/dead-detached Goal, detecting manual Git changes and stale evidence."""
    gid = resolve_active_goal_id(repo_root, goal_id)
    if not gid:
        return {
            "ok": False,
            "status": "NO_ACTIVE_GOAL",
            "error": "No ACTIVE Goal found to resume.",
        }

    ctrl = _load_json_dict(control_path(repo_root, gid))
    prev_state = str(ctrl.get("state") or "RUNNING").upper()
    head_at_pause = str(ctrl.get("head_sha_at_pause") or "")
    commits_since = _git_commits_since(repo_root, head_at_pause)
    dirty_files = _git_dirty_files(repo_root)
    manual_changes = bool(commits_since or dirty_files)

    now = _utc_now()
    ctrl.update(
        {
            "schema_version": 1,
            "goal_id": gid,
            "state": "RUNNING",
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

    return {
        "ok": True,
        "status": "RUNNING",
        "previous_state": prev_state,
        "goal_id": gid,
        "manual_changes_detected": manual_changes,
        "commits_since_pause": commits_since,
        "dirty_files": dirty_files,
        "stale_evidence_flag": manual_changes,
    }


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
    gid = resolve_active_goal_id(repo_root, goal_id)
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
            "state": str(ctrl.get("state") or "RUNNING").upper(),
            "goal_revision": result["goal_revision"],
            "fencing_token": result["fencing_token"],
            "updated_at": _utc_now(),
        }
    )
    _write_json_dict(control_path(repo_root, gid), ctrl)
    return result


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
    runner_cmd: list[str] | None = None,
    loop_script: Path | None = None,
) -> dict[str, Any]:
    """Unified `forge run` entrypoint with honest status semantics and optional `--detach`."""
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

    active_gid = resolve_active_goal_id(repo_root, goal_id or None)
    bootstrapped = False

    if not active_gid:
        if not raw_intent:
            return {
                "ok": False,
                "status": "NO_ACTIVE_GOAL",
                "exit_code": 2,
                "error": 'No ACTIVE Goal exists. Provide a natural-language request or --input <file> to initialize and run one.',
            }
        boot = _bootstrap_autonomous_goal(
            repo_root,
            raw_intent=raw_intent,
            goal_id=goal_id,
            sensitive=sensitive,
            source_type=source_type,
            controlled_ref=controlled_ref,
        )
        active_gid = boot["goal_id"]
        bootstrapped = True
    else:
        ctrl = _load_json_dict(control_path(repo_root, active_gid))
        cstate = str(ctrl.get("state") or "RUNNING").upper()
        if cstate in ("PAUSED", "STOPPED"):
            return {
                "ok": False,
                "status": cstate,
                "exit_code": 2,
                "goal_id": active_gid,
                "error": f"Goal '{active_gid}' is currently {cstate}. Run 'forge resume' first.",
            }
        if raw_intent:
            # Record original intent if absent; otherwise tell user to use `forge revise`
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
        lp = loop_script or (Path(__file__).resolve().parents[1] / "forge-loop.py")
        exec_cmd = [sys.executable, str(lp), "--once"]
        if selected_harness:
            exec_cmd.extend(["--harness", selected_harness])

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

        time.sleep(0.1)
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

        if rc is not None and rc != 0:
            return {
                "ok": False,
                "status": "DETACHED_FAILED",
                "exit_code": rc,
                "goal_id": active_gid,
                "pid": proc.pid,
                "log_file": meta["log_file"],
                "error": f"Detached runner exited immediately with code {rc}.",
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

    # Foreground execution with honest status semantics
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
    honest_ok = proc.returncode == 0
    status = "COMPLETED" if honest_ok else "FAILED"
    exit_code = proc.returncode

    _non_progress_markers = (
        "NO_ACTIVE_GOAL",
        '"action": "WAIT"',
        '"decision": "WAIT"',
        "decision=WAIT",
        "WAIT_FOR_WORK",
        "WAIT_ACTIVE_LEASE",
        "BLOCKED_GOAL",
        "STOP_REVOKED",
    )
    if honest_ok and any(marker in combined for marker in _non_progress_markers):
        honest_ok = False
        status = "WAIT_OR_NO_PROGRESS"
        exit_code = 2

    return {
        "ok": honest_ok,
        "status": status,
        "exit_code": exit_code,
        "goal_id": active_gid,
        "bootstrapped": bootstrapped,
        "harness": selected_harness or "none",
        "stdout": (proc.stdout or "")[-2000:],
        "stderr": (proc.stderr or "")[-2000:],
    }
